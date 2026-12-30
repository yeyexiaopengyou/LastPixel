"""DashScope duplex inference. Python 3.11+, websocket-client for live calls only."""
import asyncio
import json
import logging
import os
import threading
import uuid
from contextlib import aclosing, suppress

from .adapters import AudioError, CloudConfig, Hypothesis, decode_wav

ENDPOINT = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"


class ProviderError(Exception):
    """Only local error labels are exposed. Never forward server messages."""


class _Secret(str):
    def __repr__(self):
        return "<redacted>"


class _MuteHandshake(logging.Filter):
    """Suppress websocket-client dumps on this worker even if trace changes."""
    def __init__(self):
        super().__init__()
        self.local = threading.local()

    def filter(self, record):
        return not getattr(self.local, "active", False)


_mute = _MuteHandshake()


class _Socket:
    """Blocking websocket-client calls run off-loop. Interrupt both directions on exit."""
    def __init__(self):
        try:
            import websocket
        except ModuleNotFoundError:
            raise ProviderError("websocket_client_missing") from None
        if websocket.isEnabledForTrace():
            raise ProviderError("disable websocket tracing")
        self.lib = websocket
        self.ws = websocket.WebSocket(enable_multithread=True)
        self.closed = False

    def close(self):
        self.closed = True
        with suppress(OSError, AttributeError):
            self.ws.abort()
        with suppress(OSError, AttributeError):
            self.ws.shutdown()

    def _open(self, key, timeout):
        if self.closed:
            return
        # A shared filter avoids removing another worker's protection mid-dump.
        logging.getLogger("websocket").addFilter(_mute)
        _mute.local.active = True
        try:
            if self.lib.isEnabledForTrace():
                return ConnectionError("trace enabled")
            self.ws.connect(ENDPOINT, header={"Authorization": _Secret("Bearer " + key)},
                            timeout=timeout, redirect_limit=0)
            if self.ws.getstatus() != 101:
                return ConnectionError("handshake")
        except self.lib.WebSocketBadStatusException as exc:
            if exc.status_code in (401, 403):
                return PermissionError("authentication")
            return ConnectionError("handshake")
        except (TimeoutError, self.lib.WebSocketTimeoutException):
            return TimeoutError("timeout")
        except Exception:
            return ConnectionError("disconnected")
        finally:
            _mute.local.active = False
            # DNS or TLS may complete after the asyncio caller was cancelled.
            if self.closed:
                self.close()

    async def _call(self, fn, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except (TimeoutError, self.lib.WebSocketTimeoutException):
            error = TimeoutError("timeout")
        except Exception:
            error = ConnectionError("disconnected")
        raise error

    async def open(self, key, timeout):
        key = _Secret(key)
        error = await asyncio.to_thread(self._open, key, timeout)
        if error:
            raise error

    async def send(self, data):
        await self._call(self.ws.send_binary if isinstance(data, bytes) else self.ws.send, data)

    async def recv(self):
        return await self._call(self.ws.recv)


def _command(task_id, action, **payload):
    return json.dumps({"header": {"action": action, "task_id": task_id, "streaming": "duplex"},
                       "payload": {"input": {}, **payload}}, ensure_ascii=False)


async def _receive(ws, task_id, sender=None):
    frame = await ws.recv()
    if frame == "" or frame is None:
        raise ConnectionError("disconnected")
    if isinstance(frame, bytes):
        return "audio", frame
    try:
        message = json.loads(frame)
        header = message["header"]
        if header["task_id"] != task_id:
            raise ProviderError("task_id")
        event = header["event"]
        if event == "task-finished" and sender is not None and not sender.done():
            sender.cancel()
            raise ProviderError("early_finish")
        if event == "task-failed":
            if header.get("error_code") in ("InvalidApiKey", "Unauthorized", "AccessDenied",
                                             "AuthenticationFailed", "Forbidden"):
                raise PermissionError("authentication")
            raise ProviderError("task_failed")
        return event, message.get("payload", {})
    except (ValueError, KeyError, TypeError):
        raise ProviderError("invalid_event") from None


async def _upload(ws, task_id, pcm):
    sent = False
    async for chunk in pcm:
        if not isinstance(chunk, bytes) or not chunk or len(chunk) % 2:
            raise AudioError("invalid_pcm")
        await ws.send(chunk)
        sent = True
    if not sent:
        raise AudioError("empty")
    await ws.send(_command(task_id, "finish-task"))


async def _cleanup(ws, pending, deadline):
    loop = asyncio.get_running_loop()
    closed = loop.create_future()

    def close():
        with suppress(Exception):
            ws.close()
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(closed.set_result, None)

    for task in pending:
        task.cancel()
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
    threading.Thread(target=close, daemon=True).start()
    await asyncio.wait([closed, *pending], timeout=max(0, min(.01, deadline - loop.time())))


async def _events(cfg, task, model, parameters, *, pcm=None, text=None):
    endpoint = cfg.asr_endpoint if task == "asr" else cfg.tts_endpoint
    key = _Secret(cfg.asr_api_key if task == "asr" else cfg.tts_api_key)
    if endpoint != ENDPOINT or not key.strip() or "\r" in key or "\n" in key:
        raise ValueError("invalid DashScope endpoint or credentials")
    task_id = uuid.uuid4().hex
    timeout = cfg.timeout_ms / 1000
    deadline = asyncio.get_running_loop().time() + timeout
    ws = _Socket()
    sender = reader = None
    try:
        async with asyncio.timeout_at(deadline):
            await ws.open(key, timeout)
            await ws.send(_command(task_id, "run-task", task_group="audio", task=task,
                                   function="recognition" if task == "asr" else "SpeechSynthesizer",
                                   model=model, parameters=parameters))
            if (await _receive(ws, task_id))[0] != "task-started":
                raise ProviderError("expected_task_started")
            if task == "asr":
                sender = asyncio.create_task(_upload(ws, task_id, pcm))
            else:
                await ws.send(_command(task_id, "continue-task", input={"text": text}))
                await ws.send(_command(task_id, "finish-task"))
        while True:
            # Don't leave a timeout armed on the consumer while suspended at yield.
            async with asyncio.timeout_at(deadline):
                reader = asyncio.create_task(_receive(ws, task_id, sender))
                if sender is not None:
                    await asyncio.wait((sender, reader), return_when=asyncio.FIRST_COMPLETED)
                    if reader.done() and not reader.cancelled() and reader.exception():
                        reader.result()
                    if sender.done():
                        sender.result()
                        sender = None
                event, data = await reader
                if event == "task-finished":
                    return
                if event != "result-generated" and not (task == "tts" and event == "audio"):
                    raise ProviderError("unexpected_event")
            yield event, data
    finally:
        pending = [t for t in (sender, reader) if t is not None]
        await _cleanup(ws, pending, deadline)


class DashScopeASR:
    def __init__(self, config: CloudConfig):
        self.config = config
        self.vocabulary = os.getenv("ASR_VOCABULARY_ID", "").strip()

    async def recognize(self, pcm, hotwords: tuple[str, ...]):
        # Paraformer expects an existing vocabulary ID, never inline hotword strings.
        params = {"format": "pcm", "sample_rate": 16000}
        if self.vocabulary:
            params["vocabulary_id"] = self.vocabulary
        committed = ""
        completed_ids = {}
        completed_intervals = set()
        final_by_span = {}
        completed_starts = set()
        sequences = []
        partials = []
        revision = 0
        unfinished = False
        async with aclosing(_events(self.config, "asr", self.config.asr_model,
                                     params, pcm=pcm)) as events:
            async for _, payload in events:
                try:
                    sentence = payload["output"]["sentence"]
                    heartbeat = sentence.get("heartbeat", False)
                    if type(heartbeat) is not bool:
                        raise TypeError
                    if heartbeat:
                        continue
                    sid = sentence.get("sentence_id")
                    if sid is not None and type(sid) not in (int, str):
                        raise TypeError
                    begin, finish = sentence.get("begin_time"), sentence.get("end_time")
                    if any(t is not None and type(t) not in (int, float) for t in (begin, finish)):
                        raise TypeError
                    text = sentence["text"]
                    end = sentence["sentence_end"]
                    if not isinstance(text, str) or not isinstance(end, bool):
                        raise TypeError
                except (KeyError, TypeError, AttributeError):
                    raise ProviderError("invalid_sentence") from None
                if not text.strip():
                    continue
                duplicate_span = False
                if end and begin is not None and finish is not None:
                    span = (begin, finish)
                    duplicate_span = span in final_by_span
                    if final_by_span.setdefault(span, text) != text:
                        raise ProviderError("conflicting_sentence")
                if sid in completed_ids:
                    if end and completed_ids[sid] != text:
                        raise ProviderError("conflicting_sentence")
                    continue
                # Without IDs, identical complete frame sequences are treated as
                # replay within this stream. Distinct timing or partials survive.
                if sid is None and begin in completed_starts and not end:
                    continue
                if not end:
                    partials.append(sentence)
                    unfinished = True
                    if sid is None and any(partials == old[:len(partials)] for old, _ in sequences):
                        continue
                else:
                    sequence = (partials, sentence)
                    interval = (begin, finish, text)
                    if duplicate_span or (sid is None and (sequence in sequences or interval in completed_intervals)):
                        if sid is not None:
                            completed_ids[sid] = text
                        # A replayed final must not swallow a different unfinished utterance.
                        matches = partials and finish is not None and all(
                            p.get("sentence_id") in (None, sid) and p.get("begin_time") in (None, begin)
                            and (p.get("end_time") == finish or
                                 (p.get("end_time") is None and text.startswith(p["text"])))
                            for p in partials)
                        if sequence in sequences or matches:
                            partials = []
                            unfinished = False
                        continue
                    if sid is None:
                        sequences.append(sequence)
                        if begin is not None or finish is not None:
                            completed_intervals.add(interval)
                        if begin is not None:
                            completed_starts.add(begin)
                    partials = []
                current = committed + text
                unfinished = not end
                if end:
                    if sid is not None:
                        completed_ids[sid] = text
                    committed = current
                revision += 1
                yield Hypothesis(revision, current)
        if unfinished or not committed:
            raise AudioError("missing_final")
        yield Hypothesis(revision + 1, committed, True)


def _validate_mp3(data):
    """Check complete MPEG-2 Layer III frames at the requested 16 kHz."""
    pos = 0
    if data.startswith(b"ID3"):
        if len(data) < 10 or any(b & 128 for b in data[6:10]):
            raise AudioError("invalid_mp3")
        for b in data[6:10]:
            pos = pos * 128 + b
        pos += 10
    rates = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
    if pos >= len(data):
        raise AudioError("invalid_mp3")
    while pos < len(data):
        header = data[pos:pos + 4]
        if (len(header) != 4 or header[0] != 255 or header[1] & 254 != 242
                or header[2] & 12 != 8 or header[3] & 3 == 2):
            raise AudioError("invalid_mp3")
        index = header[2] >> 4
        if not 0 < index < len(rates):
            raise AudioError("invalid_mp3")
        pos += 72000 * rates[index] // 16000 + ((header[2] >> 1) & 1)
        if pos > len(data):
            raise AudioError("invalid_mp3")


class DashScopeTTS:
    """Use PCM with Turns. MP3/WAV are for standalone streams or files."""
    def __init__(self, config: CloudConfig, audio_format="pcm"):
        if audio_format not in ("pcm", "mp3", "wav"):
            raise ValueError("invalid audio format")
        self.config = config
        self.model = os.getenv("TTS_MODEL", "").strip() or "cosyvoice-v2"
        self.format = audio_format

    async def synthesize(self, text: str):
        if not text.strip():
            raise ValueError("empty text")
        if len(text) > 20000:
            raise ValueError("text exceeds 20000 characters")
        params = {"text_type": "PlainText", "voice": self.config.tts_voice,
                  "format": self.format, "sample_rate": 16000}
        tail = b""
        audible = False
        pending = False
        container = []
        async with aclosing(_events(self.config, "tts", self.model, params, text=text)) as events:
            async for event, chunk in events:
                if event != "audio":
                    if pending:
                        raise AudioError("missing_audio_frame")
                    pending = chunk.get("output", {}).get("type") == "sentence-synthesis"
                    continue
                if not isinstance(chunk, bytes) or not chunk:
                    raise AudioError("missing_audio_frame")
                pending = False
                if self.format != "pcm":
                    container.append(chunk)
                    continue
                chunk = tail + chunk
                split = len(chunk) & ~1
                chunk, tail = chunk[:split], chunk[split:]
                if not chunk:
                    continue
                audible = audible or any(chunk)
                yield chunk
        if pending:
            raise AudioError("missing_audio_frame")
        if container:
            data = b"".join(container)
            if self.format == "wav":
                decode_wav(data)
            else:
                _validate_mp3(data)
            for chunk in container:
                yield chunk
            return
        if tail:
            raise AudioError("invalid_pcm")
        if not audible:
            raise AudioError("no_audio")
