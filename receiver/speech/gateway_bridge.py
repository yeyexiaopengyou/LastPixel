"""In-process speech v1. One bridge per asyncio loop, scoped to session lifetime.

Call handle(event) for immediate replies and drain(session_id, turn_id) for
subsequent output. wait() is a convenience for finite streams. Invalid input
raises ValueError before opening a turn. Transport framing/encoding is external.
seq identifies a turn version (fixed at 1 in v1), revision an ASR hypothesis,
and chunk_seq a strictly increasing index independent in each audio direction.
"""
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass

from .adapters import StreamingASR, StreamingTTS
from .turns import Key, Turns

VERSION = 1
PCM_FORMAT = "pcm_s16le_16000_mono"
# Local v1 admission limits at 32,000 bytes/s. A full queue permits retry.
MAX_CHUNK_BYTES = 32_000
MAX_TURN_BYTES = 60 * MAX_CHUNK_BYTES
MAX_QUEUED_CHUNKS = 128


@dataclass
class _Stream:
    key: Key
    incoming: asyncio.Queue | None = None
    last_input: int = -1
    next_output: int = 0
    final_input: bool = False
    final_consumed: bool = False
    input_bytes: int = 0
    speaking: bool = False
    closed: bool = False

    def event(self, kind, **payload):
        return dict(version=VERSION, type=kind, session_id=self.key.session_id,
                    turn_id=self.key.turn_id, seq=self.key.seq, **payload)


def _string(event, field):
    value = event.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(field)
    return value


def _validate(event):
    if not isinstance(event, Mapping):
        raise ValueError("event must be a mapping")
    version = event.get("version", VERSION)
    if type(version) is not int or version != VERSION:
        raise ValueError("version")
    pair = (_string(event, "session_id"), _string(event, "turn_id"))
    kind = _string(event, "type")
    if kind == "audio_chunk":
        if type(event.get("chunk_seq")) is not int or event["chunk_seq"] < 0:
            raise ValueError("chunk_seq")
        if event.get("format") != PCM_FORMAT:
            raise ValueError("format")
        data = event.get("audio_bytes")
        if not isinstance(data, bytes) or not data or len(data) % 2 or len(data) > MAX_CHUNK_BYTES:
            raise ValueError("audio_bytes")
        if type(event.get("is_final")) is not bool:
            raise ValueError("is_final")
    elif kind in ("manual_edit", "tts_request", "cancel"):
        _string(event, {"manual_edit": "text", "tts_request": "raw_text", "cancel": "reason"}[kind])
    else:
        raise ValueError("type")
    return pair, kind


async def _chunks(queue, stream):
    while True:
        data, final = await queue.get()
        # Mark delivery before yield: an engine need not request another item
        # after reading the final chunk.
        stream.final_consumed = final
        yield data
        if final:
            return


def _map_output(stream, event):
    emit = stream.event
    if event.kind == "transcript":
        t = event.payload
        return [emit("asr_partial" if t.state == "partial" else "asr_final",
                     revision=t.revision, raw_text=t.raw, corrected_text=t.corrected,
                     text=t.text, is_corrected=t.was_corrected, confidence=t.confidence,
                     audio_duration_ms=t.duration_ms, is_manual_edit=t.manually_edited)]
    if event.kind == "audio":
        index = stream.next_output
        stream.next_output += 1
        return [emit("tts_audio_chunk", chunk_seq=index, is_first_chunk=index == 0,
                     audio_format=PCM_FORMAT, audio_bytes=event.payload)]
    stream.closed = True
    stream.incoming = None
    if event.kind == "done":
        return [emit("turn_completed")]
    stage = "after_first_chunk" if event.kind == "interrupted" else "before_first_chunk"
    replies = [emit("turn_error", error_code=event.error, failure_stage=stage,
                    operation="asr" if event.kind == "asr_error" else "tts")]
    if event.kind == "browser_fallback":
        replies.append(emit("browser_fallback_required", text=event.payload))
    return replies


class GatewayBridge:
    def __init__(self, asr: StreamingASR, tts: StreamingTTS, timeout_ms=5000):
        self.asr, self.tts = asr, tts
        self._turns = Turns(timeout_ms)
        self._streams = {}
        self._current = {}
        self._tasks = set()

    def _start(self, coro):
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def handle(self, event: Mapping) -> list[dict]:
        pair, kind = _validate(event)
        stream = self._streams.get(pair)
        if stream is None:
            if kind == "cancel":
                return []
            stream = _Stream(Key(*pair, 1))
            self._turns.begin(stream.key)
            previous = self._current.get(pair[0])
            if previous:
                previous.closed = True
                previous.incoming = None
            self._current[pair[0]] = self._streams[pair] = stream
        if stream.closed:
            return []
        key = stream.key
        transcript = self._turns.transcript(key)
        if kind == "cancel":
            # A local completion may still have unsent audio or fallback queued.
            # Cancel before draining so neither reaches the gateway after a stop.
            self._turns.cancel(*pair)
            stream.closed = True
            stream.incoming = None
            return [stream.event("cancel_ack", reason=event["reason"])]
        if kind == "manual_edit":
            if not stream.speaking and self._turns.confirm(key, event["text"]):
                stream.incoming = None
        elif kind == "audio_chunk":
            if stream.speaking or transcript.state in ("confirmed", "failed", "final"):
                return self.drain(*pair)
            if event["chunk_seq"] <= stream.last_input:
                raise ValueError("chunk_seq")
            if stream.final_input:
                raise ValueError("audio after is_final")
            size = len(event["audio_bytes"])
            if stream.input_bytes + size > MAX_TURN_BYTES:
                raise ValueError("turn audio limit")
            if stream.incoming is None:
                stream.incoming = asyncio.Queue(maxsize=MAX_QUEUED_CHUNKS)
                self._start(self._turns.listen_pcm(
                    key, _chunks(stream.incoming, stream), self.asr,
                    final_consumed=lambda: stream.final_consumed))
            if stream.incoming.full():
                raise ValueError("audio queue full")
            stream.incoming.put_nowait((event["audio_bytes"], event["is_final"]))
            stream.input_bytes += size
            stream.last_input = event["chunk_seq"]
            stream.final_input = event["is_final"]
        elif not stream.speaking:
            if transcript.state == "failed":
                return self.drain(*pair)
            if stream.incoming is not None and transcript.state != "final":
                raise ValueError("ASR pending")
            stream.speaking = True
            self._start(self._turns.speak(key, event["raw_text"], self.tts))
        return self.drain(*pair)

    def drain(self, session_id, turn_id) -> list[dict]:
        stream = self._streams.get((session_id, turn_id))
        replies = []
        if stream and not stream.closed:
            while (event := self._turns.pop(stream.key)) is not None:
                replies.extend(_map_output(stream, event))
        return replies

    async def wait(self):
        """Wait for current workers across sessions, then call drain per turn."""
        if self._tasks:
            # Cancelling an observer must not cancel any session's workers.
            done, _ = await asyncio.wait(tuple(self._tasks))
            for task in done:
                task.result()
