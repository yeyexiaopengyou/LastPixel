"""Provider contracts only. No default provider or network calls."""
import io
import os
import struct
import wave
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol



@dataclass(frozen=True)
class CloudConfig:
    asr_api_key: str = field(repr=False)
    asr_endpoint: str = field(repr=False)
    asr_model: str
    tts_api_key: str = field(repr=False)
    tts_endpoint: str = field(repr=False)
    tts_voice: str
    timeout_ms: int

    @classmethod
    def from_env(cls, defaults=None):
        defaults = defaults or {}
        names = ("ASR_API_KEY", "ASR_ENDPOINT", "ASR_MODEL",
                 "TTS_API_KEY", "TTS_ENDPOINT", "TTS_VOICE")
        values = [(os.getenv(name) or defaults.get(name, "")).strip() for name in names]
        missing = [name for name, value in zip(names, values) if not value]
        if missing:
            raise ValueError("missing " + ", ".join(missing))
        try:
            timeout = int(os.getenv("SPEECH_TIMEOUT_MS") or defaults.get("SPEECH_TIMEOUT_MS", "5000"))
            if timeout <= 0:
                raise ValueError
        except ValueError:
            raise ValueError("invalid SPEECH_TIMEOUT_MS") from None
        return cls(*values, timeout)


@dataclass(frozen=True)
class Hypothesis:
    revision: int
    text: str
    final: bool = False
    confidence: float | None = None


class StreamingASR(Protocol):
    def recognize(self, pcm: AsyncIterator[bytes], hotwords: tuple[str, ...]
                  ) -> AsyncGenerator[Hypothesis, None]: ...


class StreamingTTS(Protocol):
    def synthesize(self, text: str) -> AsyncGenerator[bytes, None]: ...


class AudioError(ValueError):
    pass


def _check_fmt(data):
    # wave rounds bit depth up to whole bytes and ignores byte_rate and block_align.
    pos = 12
    seen_fmt = seen_data = False
    while pos + 8 <= len(data):
        tag, size = struct.unpack_from("<4sI", data, pos)
        pos += 8
        if pos + size > len(data):
            raise AudioError("corrupt")
        if tag == b"data":
            if not seen_fmt or seen_data or size % 2:
                raise AudioError("corrupt")
            seen_data = True
        if tag == b"fmt ":
            if seen_fmt or size < 16:
                raise AudioError("corrupt")
            if size != 16:
                raise AudioError("format")
            code, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", data, pos)
            if ((code, channels, rate, bits) != (1, 1, 16000, 16)
                    or align != channels * (bits // 8) or byte_rate != rate * align):
                raise AudioError("format")
            seen_fmt = True
        pos += size + (size & 1)
    if pos != len(data) or not seen_data:
        raise AudioError("corrupt")


def decode_wav(data: bytes) -> bytes:
    """Offline fixture boundary. Only complete 16 kHz mono PCM16 WAV."""
    if not data:
        raise AudioError("empty")
    if len(data) < 12 or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise AudioError("corrupt")
    _check_fmt(data)
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            if (source.getframerate(), source.getsampwidth(), source.getnchannels()) != (16000, 2, 1):
                raise AudioError("format")
            frames = source.getnframes()
            pcm = source.readframes(frames + 1)
            if len(pcm) != frames * 2:
                raise AudioError("corrupt")
    except (wave.Error, EOFError, RuntimeError):
        raise AudioError("corrupt") from None
    if not pcm:
        raise AudioError("empty")
    if not any(pcm):
        raise AudioError("silence")
    return pcm


async def pcm_chunks(pcm: bytes):
    for offset in range(0, len(pcm), 640):
        yield pcm[offset:offset + 640]
