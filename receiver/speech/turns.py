"""One manager per asyncio event loop. All state transitions are synchronous."""
import asyncio
from collections import deque
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from time import monotonic_ns

from .adapters import AudioError, Hypothesis, StreamingASR, StreamingTTS, decode_wav, pcm_chunks
from .wording import HOTWORDS, correct, spoken


@dataclass(frozen=True)
class Key:
    session_id: str
    turn_id: str
    seq: int


@dataclass(frozen=True)
class VoiceTranscript:
    state: str = "idle"
    revision: int = -1
    raw: str = ""
    corrected: str = ""
    text: str = ""
    confidence: float | None = None
    duration_ms: float | None = None
    manually_edited: bool = False

    @property
    def was_corrected(self):
        return self.corrected != self.raw


@dataclass(frozen=True)
class Event:
    key: Key
    kind: str
    payload: bytes | str | VoiceTranscript = ""
    error: str | None = None


@dataclass
class _Turn:
    key: Key
    transcript: VoiceTranscript = field(default_factory=VoiceTranscript)
    queue: deque[Event] = field(default_factory=deque)
    tasks: dict[str, asyncio.Task] = field(default_factory=dict)
    state: str = "idle"
    first_ms: float | None = None
    discarded: bool = False

    def emit(self, kind, payload="", error=None):
        self.queue.append(Event(self.key, kind, payload, error))


def _reason(exc):
    if isinstance(exc, AudioError):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, ConnectionError):
        return "disconnected"
    return "provider_error"


class Turns:
    def __init__(self, timeout_ms=5000):
        if timeout_ms <= 0:
            raise ValueError("timeout_ms")
        self.timeout = timeout_ms / 1000
        self._turns = {}
        self._current = {}
        self._workers = set()

    def begin(self, key: Key):
        pair = (key.session_id, key.turn_id)
        previous = self._turns.get(pair)
        if previous and (previous.discarded or previous.state in ("done", "failed", "cancelled")
                         or previous.transcript.manually_edited or key.seq <= previous.key.seq):
            return False
        current = self._current.get(key.session_id)
        if current:
            self._stop(current)
        self._current[key.session_id] = self._turns[pair] = _Turn(key)
        return True

    @staticmethod
    def _stop(turn):
        # Discarding queued output after completion must not change the outcome.
        if turn.state not in ("done", "failed"):
            turn.state = "cancelled"
        turn.discarded = True
        turn.queue.clear()
        for task in turn.tasks.values():
            task.cancel()
        turn.tasks.clear()

    def cancel(self, session_id, turn_id):
        turn = self._turns.get((session_id, turn_id))
        if not turn or turn.discarded:
            return False
        self._stop(turn)
        return True

    def _active(self, key):
        turn = self._turns.get((key.session_id, key.turn_id))
        if turn and turn.key == key and not turn.discarded:
            return turn
        return None

    def pop(self, key):
        turn = self._active(key)
        return turn.queue.popleft() if turn and turn.queue else None

    def transcript(self, key):
        turn = self._active(key)
        return turn.transcript if turn else None

    def first_audio_ms(self, key):
        turn = self._active(key)
        return turn.first_ms if turn else None

    def accept(self, key: Key, result: Hypothesis):
        turn = self._active(key)
        if not turn or turn.state != "idle":
            return False
        old = turn.transcript
        if old.state not in ("idle", "listening", "partial") or result.revision <= old.revision:
            return False
        if not result.text.strip():
            return False
        fixed = correct(result.text)
        turn.transcript = VoiceTranscript(
            "final" if result.final else "partial", result.revision, result.text,
            fixed, fixed, result.confidence, old.duration_ms)
        turn.emit("transcript", turn.transcript)
        return True

    def confirm(self, key, text):
        turn = self._active(key)
        if not turn or turn.state != "idle" or turn.transcript.manually_edited or not text.strip():
            return False
        turn.transcript = replace(turn.transcript, state="confirmed", text=text,
                                  revision=turn.transcript.revision + 1,
                                  manually_edited=True, confidence=None)
        turn.queue.clear()
        turn.emit("transcript", turn.transcript)
        if "asr" in turn.tasks:
            turn.tasks["asr"].cancel()
        return True

    def _reap(self, task):
        self._workers.discard(task)
        if not task.cancelled():
            task.exception()

    async def _run(self, turn, kind, consume):
        # A provider can swallow cancellation, including during aclose().
        # Keep the caller's deadline independent of the provider task.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout

        def check():
            if loop.time() >= deadline:
                raise TimeoutError
            if turn.discarded or turn.state == "failed" or (kind == "asr" and turn.transcript.manually_edited):
                raise asyncio.CancelledError

        turn.tasks[kind] = asyncio.current_task()
        worker = asyncio.create_task(consume(check))
        self._workers.add(worker)
        worker.add_done_callback(self._reap)
        try:
            done, _ = await asyncio.wait({worker}, timeout=deadline - loop.time())
            check()
            if not done:
                raise TimeoutError
            # The parent is still active. Only the provider task was cancelled.
            if worker.cancelled():
                raise AudioError("provider_cancelled")
            return worker.result()
        except asyncio.CancelledError:
            if not turn.discarded and not (kind == "asr" and turn.transcript.manually_edited):
                turn.tasks.pop(kind, None)
                self._stop(turn)
                raise
        finally:
            turn.tasks.pop(kind, None)
            if not worker.done():
                worker.cancel()
                # Interrupt a stalled finally block after a short cleanup grace period.
                timer = loop.call_later(min(self.timeout, .1), worker.cancel)
                worker.add_done_callback(lambda _: timer.cancel())

    async def listen(self, key, wav: bytes, engine: StreamingASR):
        def source(turn):
            pcm = decode_wav(wav)
            turn.transcript = replace(turn.transcript, duration_ms=len(pcm) / 32)
            return pcm_chunks(pcm)

        await self._listen(key, source, engine)

    async def listen_pcm(self, key, chunks, engine: StreamingASR, *, final_consumed=None):
        """Stream gateway-validated PCM16 mono at 16 kHz under the same ASR deadline."""
        exhausted = False

        async def source(turn):
            nonlocal exhausted
            size = 0
            async for chunk in chunks:
                size += len(chunk)
                turn.transcript = replace(turn.transcript, duration_ms=size / 32)
                yield chunk
            exhausted = size > 0

        await self._listen(key, source, engine, final_consumed or (lambda: exhausted))

    async def _listen(self, key, source, engine, final_consumed=None):
        turn = self._active(key)
        if not turn or turn.transcript.state != "idle" or turn.state != "idle":
            return
        turn.transcript = VoiceTranscript(state="listening")

        async def consume(check):
            check()
            async with aclosing(engine.recognize(source(turn), HOTWORDS)) as stream:
                while True:
                    check()
                    result = await anext(stream, None)
                    check()
                    if result is None:
                        raise AudioError("missing_final")
                    if result.final:
                        if final_consumed is not None and not final_consumed():
                            raise AudioError("premature_final")
                        if result.revision > turn.transcript.revision and result.text.strip():
                            return result
                    else:
                        self.accept(key, result)

        try:
            final = await self._run(turn, "asr", consume)
            if final is not None:
                self.accept(key, final)
        except Exception as exc:
            if not turn.discarded and turn.transcript.state in ("listening", "partial"):
                turn.state = "failed"
                turn.transcript = replace(turn.transcript, state="failed")
                turn.emit("asr_error", error=_reason(exc))

    async def speak(self, key, answer: str, engine: StreamingTTS):
        turn = self._active(key)
        if not turn or turn.state != "idle" or turn.transcript.state in ("listening", "partial"):
            return
        if not answer.strip():
            raise ValueError("empty answer")
        reading = spoken(answer)
        turn.state = "streaming"
        start = monotonic_ns()

        async def consume(check):
            check()
            async with aclosing(engine.synthesize(reading)) as stream:
                while True:
                    check()
                    chunk = await anext(stream, None)
                    check()
                    if chunk is None:
                        break
                    if not isinstance(chunk, bytes) or not chunk or len(chunk) % 2:
                        raise AudioError("invalid_pcm")
                    if turn.first_ms is None:
                        if not any(chunk):
                            continue
                        check()
                        turn.first_ms = (monotonic_ns() - start) / 1_000_000
                    turn.emit("audio", chunk)
            if turn.first_ms is None:
                raise AudioError("no_audio")

        try:
            await self._run(turn, "tts", consume)
        except Exception as exc:
            if not turn.discarded:
                turn.state = "failed"
                if turn.first_ms is None:
                    turn.emit("browser_fallback", reading, _reason(exc))
                else:
                    turn.emit("interrupted", error=_reason(exc))
        else:
            if not turn.discarded:
                turn.state = "done"
                turn.emit("done")
