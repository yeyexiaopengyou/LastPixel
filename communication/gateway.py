"""Unified External API Gateway (VLM / ASR / TTS) with timeout & graceful fallback."""

from __future__ import annotations

import asyncio
import base64
import importlib
import logging
import re
import time
from typing import Any

import httpx

from communication.config import GatewaySettings

logger = logging.getLogger(__name__)

_SAFE_LABEL = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def speech_failure_reason(exc: BaseException) -> str:
    """Map a speech-provider failure to a short, secret-free log label.

    Only whitelisted local labels are returned — never the raw exception
    message, which could carry credentials, endpoints with tokens, or
    server text. Safe for Render Logs one-second triage.
    """
    if isinstance(exc, ModuleNotFoundError):
        name = exc.name or ""
        if "websocket" in name:
            return "websocket_client_missing"
        if "edge_tts" in name or "edge-tts" in name:
            return "edge_tts_missing"
        return "missing_dependency"
    if isinstance(exc, PermissionError):
        return "authentication_failed"
    if isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutException":
        return "timeout"
    if isinstance(exc, ConnectionError):
        return "connection_failed"
    if type(exc).__name__ == "ProviderError" and exc.args and isinstance(exc.args[0], str) \
            and _SAFE_LABEL.match(exc.args[0]):
        return "provider_" + exc.args[0]
    if isinstance(exc, ValueError):
        msg = str(exc)
        if _SAFE_LABEL.match(msg):
            return msg
        if "missing" in msg and ("ASR_" in msg or "TTS_" in msg):
            return "speech_not_configured"
        if "endpoint or credentials" in msg or "DashScope" in msg:
            return "invalid_speech_config"
        return "invalid_audio_or_config"
    return "provider_error"


DOMAIN_HOTWORDS: tuple[str, ...] = (
    "万用表",
    "示波器",
    "电流表",
    "电压表",
    "仪表",
    "直流",
    "交流",
    "电压",
    "电流",
    "伏特",
    "毫安",
    "额定功率",
    "主控芯片",
    "铭牌",
    "开关",
    "压力表",
    "KB",
)


def _try_import(module_name: str) -> Any | None:
    try:
        return importlib.import_module(module_name)
    except Exception:
        return None


_TTS_ACRONYMS = frozenset({
    "AC", "DC", "IC", "LED", "LCD", "OLED", "USB", "RS", "CH", "SW", "HV", "LV",
    "AUX", "PCB", "CPU", "MCU", "GPU", "PWM", "RMS", "CV", "CC", "OCP", "OVP",
    "OTP", "UVP", "VA", "KVA", "RPM", "KB", "MB", "GB", "HZ", "KHZ", "MHZ",
    "ID", "IO", "IP", "UI", "AI", "OK", "NO", "NC", "COM", "GND", "VCC", "VDD",
})
_TTS_SHORT_WORDS = frozenset({
    "ON", "OFF", "OUT", "LOW", "MAX", "MIN", "BUS", "FAN", "RUN", "SET", "KEY", "BOX", "LAB", "TOP", "END", "BAR",
})


def humanize_english_for_tts(text: str) -> str:
    """Convert ALL-CAPS English nameplate words into Title Case so Chinese TTS pronounces
    whole words ('Breaker and Relay Panel, Rack-B') instead of spelling B-R-E-A-K-E-R,
    while keeping genuine technical acronyms (DC, AC, LED, SW, CH, RMS...) uppercase."""
    if not text:
        return text
    out = re.sub(r"(?<=[A-Za-z])\s*&\s*(?=[A-Za-z])", " and ", text)
    out = re.sub(r"(?<=[A-Za-z0-9])\s*[·•∙⋅]\s*(?=[A-Za-z0-9])", ", ", out)

    def _word_case(match: re.Match[str]) -> str:
        w = match.group(0)
        if w in _TTS_ACRONYMS:
            return w
        if len(w) >= 4 or w in _TTS_SHORT_WORDS:
            return w[0] + w[1:].lower()
        return w

    return re.sub(r"(?<![A-Za-z0-9])[A-Z]{2,}(?![A-Za-z0-9])", _word_case, out)


def fallback_normalize_spoken_text(text: str) -> str:
    """Spoken text normalization fallback (`12.36V` -> `12.36 伏`, `STM32F103` spaced)."""
    out = re.sub(r"(\d+(?:\.\d+)?)\s*[Vv]\b", lambda m: f"{m.group(1)} 伏", text)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*[Aa]\b", lambda m: f"{m.group(1)} 安", out)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*[Ww]\b", lambda m: f"{m.group(1)} 瓦", out)
    out = re.sub(r"\b([A-Z]{2,}[0-9][A-Z0-9]{3,})\b", lambda m: " ".join(m.group(1)), out)
    return out


def fallback_route_voice_intent(text: str) -> str:
    t = text.strip()
    if not t:
        return "unknown"
    control_kws = ("预算", "切换", "模式", "重播", "重新播报", "静音", "重置", "暂停")
    copilot_kws = ("左边", "右边", "旁边", "确认", "跳过", "追加", "放大", "清晰度", "交给你", "我来")
    if any(k in t for k in control_kws):
        return "system_control"
    if any(k in t for k in copilot_kws):
        return "spatial_copilot"
    return "visual_qa"


def match_domain_hotwords(text: str) -> list[str]:
    return [kw for kw in DOMAIN_HOTWORDS if kw in text]


class ExternalModelGateway:
    """Single gateway for VLM / ASR / TTS calls with auto-discovery of teammate modules."""

    def __init__(self, settings: GatewaySettings) -> None:
        self.settings = settings
        self._speech_mod = _try_import("receiver.speech")
        self._decision_mod = _try_import("receiver.decision")

    def module_status(self) -> dict[str, bool]:
        asr_http_ready = bool(self.settings.has_asr_key and self.settings.asr_base_url)
        edge_ready = bool(
            getattr(self.settings, "tts_is_edge_tts", False)
            and not getattr(self.settings, "offline", False)
        )
        http_tts_ready = bool(self.settings.has_tts_key and self.settings.tts_base_url)
        tts_ready = bool(self.settings.speech or edge_ready or http_tts_ready)
        return {
            "receiver_speech_loaded": self._speech_mod is not None,
            "asr_ready": bool(self.settings.speech or asr_http_ready),
            "tts_ready": tts_ready,
            "normalization_ready": True,
            "offline": not (self.settings.speech or asr_http_ready or tts_ready),
            "receiver_decision_loaded": self._decision_mod is not None,
        }

    def normalize_spoken_text(self, text: str) -> str:
        if self._speech_mod and hasattr(self._speech_mod, "normalize_spoken_text"):
            try:
                return str(self._speech_mod.normalize_spoken_text(text))
            except Exception:
                pass
        return fallback_normalize_spoken_text(text)

    def classify_intent(self, text: str, session_state: dict[str, Any] | None = None) -> str:
        if self._decision_mod and hasattr(self._decision_mod, "route_voice_intent"):
            try:
                res = self._decision_mod.route_voice_intent(text, session_state or {})
                if isinstance(res, dict) and res.get("intent_type"):
                    return str(res["intent_type"])
                if isinstance(res, str):
                    return res
            except Exception:
                pass
        return fallback_route_voice_intent(text)

    async def transcribe(
        self,
        audio_base64: str | None = None,
        mime_type: str = "audio/webm",
        text_fallback: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        raw_audio = base64.b64decode(audio_base64, validate=True) if audio_base64 is not None else b""
        # DashScope duplex requires strict 16kHz mono PCM16 WAV. Generic HTTP ASR
        # (e.g. Groq Whisper) accepts the uploaded container as-is, so only
        # validate/decode on the DashScope path.
        if audio_base64 is not None and self.settings.speech:
            from receiver.speech.adapters import decode_wav
            if mime_type.split(";")[0] not in ("audio/wav", "audio/x-wav"):
                raise ValueError("Expected PCM16 WAV")
            pcm = decode_wav(raw_audio)
            from receiver.speech.adapters import pcm_chunks
            from receiver.speech.dashscope_adapter import DashScopeASR
            from receiver.speech.wording import correct, HOTWORDS
            engine = DashScopeASR(self.settings.speech)
            try:
                async for result in engine.recognize(pcm_chunks(pcm), HOTWORDS):
                    if result.final and result.text and result.text.strip():
                        fixed = correct(result.text)
                        return dict(input_source="audio_asr", text=fixed, raw_asr_text=result.text, confidence=result.confidence,
                                    hotword_corrected=fixed != result.text, audio_bytes=len(raw_audio),
                                    asr_latency_ms=int((time.perf_counter()-t0)*1000))
            except Exception as exc:
                logger.warning("speech_asr_dashscope_failed reason=%s", speech_failure_reason(exc))
                if not (text_fallback and text_fallback.strip()):
                    raise ValueError("ASR unavailable") from None
        audio_bytes = len(raw_audio)

        if text_fallback and text_fallback.strip():
            cleaned = text_fallback.strip()
            matched = match_domain_hotwords(cleaned)
            return {
                "text": cleaned,
                "input_source": "text",
                "raw_asr_text": cleaned,
                "confidence": None,
                "hotword_corrected": bool(matched),
                "audio_bytes": 0,
                "asr_latency_ms": None,
            }

        if raw_audio and self._speech_mod and hasattr(self._speech_mod, "transcribe_audio"):
            try:
                res = self._speech_mod.transcribe_audio(
                    raw_audio, mime_type=mime_type, hotwords=list(DOMAIN_HOTWORDS)
                )
                if hasattr(res, "__await__"):
                    res = await res
                text = str(res.get("text", "")).strip()
                raw_txt = str(res.get("raw_asr_text", res.get("raw_text", text)))
                return {
                    "text": text,
                    "raw_asr_text": raw_txt,
                    "input_source": "audio_asr",
                    "confidence": res.get("confidence"),
                    "hotword_corrected": bool(res.get("hotword_corrected", text != raw_txt)),
                    "audio_bytes": audio_bytes,
                    "asr_latency_ms": int((time.perf_counter() - t0) * 1000),
                }
            except Exception as exc:
                logger.warning("speech_asr_module_failed reason=%s", speech_failure_reason(exc))

        if raw_audio and self.settings.has_asr_key and self.settings.asr_base_url:
            try:
                clean_mime = mime_type.split(";")[0].strip().lower()
                ext_by_mime = {
                    "audio/wav": "wav", "audio/x-wav": "wav",
                    "audio/webm": "webm", "audio/ogg": "ogg",
                    "audio/mpeg": "mp3", "audio/mp3": "mp3",
                    "audio/mp4": "m4a", "audio/x-m4a": "m4a",
                    "audio/flac": "flac",
                }
                upload_name = "audio." + ext_by_mime.get(clean_mime, "wav")
                async with httpx.AsyncClient(timeout=self.settings.asr_timeout_seconds) as client:
                    resp = await client.post(
                        f"{self.settings.asr_base_url.rstrip('/')}/audio/transcriptions",
                        headers={"Authorization": f"Bearer {self.settings.asr_api_key}"},
                        files={"file": (upload_name, raw_audio, clean_mime or mime_type)},
                        data={"model": self.settings.asr_provider, "language": "zh"},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    text = str(payload.get("text", "")).strip()
                    if text:
                        fixed = text
                        try:
                            from receiver.speech.wording import correct as _correct

                            fixed = _correct(text)
                        except Exception:
                            pass
                        return {
                            "text": fixed,
                            "raw_asr_text": text,
                            "input_source": "audio_asr",
                            "confidence": payload.get("confidence"),
                            "hotword_corrected": bool(fixed != text or match_domain_hotwords(text)),
                            "audio_bytes": audio_bytes,
                            "asr_latency_ms": int((time.perf_counter() - t0) * 1000),
                        }
            except Exception as exc:
                logger.warning("speech_asr_http_failed reason=%s", speech_failure_reason(exc))

        raise ValueError("ASR unavailable or no valid input")

    async def synthesize(
        self,
        text: str,
        voice_mode: str = "full",
        normalize: bool = True,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        spoken = self.normalize_spoken_text(text) if normalize else text

        if voice_mode == "mute" or not spoken.strip():
            return {
                "spoken_script": spoken,
                "audio_base64": None,
                "ttfa_ms": None,
                "audio_bytes": 0,
                "provider": "mute",
            }

        if self.settings.speech:
            from receiver.speech.dashscope_adapter import DashScopeTTS
            from receiver.speech.wording import spoken as reading
            audio = bytearray()
            tts_input = humanize_english_for_tts(reading(text))
            try:
                async for chunk in DashScopeTTS(self.settings.speech, "mp3").synthesize(tts_input):
                    audio.extend(chunk)
            except Exception as exc:
                logger.warning(
                    "speech_tts_dashscope_failed reason=%s fallback=browser_speech_synthesis",
                    speech_failure_reason(exc),
                )
                audio.clear()
            if audio:
                return dict(spoken_script=spoken, audio_base64=base64.b64encode(audio).decode(),
                            audio_bytes=len(audio), ttfa_ms=None, provider="dashscope")
        if (
            not getattr(self.settings, "offline", False)
            and self.settings.speech is None
            and getattr(self.settings, "tts_is_edge_tts", False)
        ):
            # Free Microsoft neural TTS: no API key / base URL needed. Any
            # failure (missing package, timeout, network) logs a safe label
            # and falls through to the browser SpeechSynthesis fallback.
            try:
                import edge_tts

                edge_voice = (self.settings.tts_voice or "").strip() or "zh-CN-XiaoxiaoNeural"
                edge_audio = bytearray()
                edge_ttfa_ms: int | None = None

                async def _collect() -> None:
                    nonlocal edge_ttfa_ms
                    async for chunk in edge_tts.Communicate(humanize_english_for_tts(spoken), voice=edge_voice).stream():
                        if not isinstance(chunk, dict) or chunk.get("type") != "audio":
                            continue
                        data = chunk.get("data")
                        if not isinstance(data, (bytes, bytearray)) or not data:
                            continue
                        if edge_ttfa_ms is None:
                            edge_ttfa_ms = int((time.perf_counter() - t0) * 1000)
                        edge_audio.extend(data)

                await asyncio.wait_for(_collect(), timeout=self.settings.tts_timeout_seconds)
                if edge_audio:
                    return {
                        "spoken_script": spoken,
                        "audio_base64": base64.b64encode(bytes(edge_audio)).decode("ascii"),
                        "ttfa_ms": edge_ttfa_ms,
                        "audio_bytes": len(edge_audio),
                        "provider": "edge-tts",
                    }
                logger.warning(
                    "speech_tts_edge_failed reason=empty_audio fallback=browser_speech_synthesis"
                )
            except Exception as exc:
                logger.warning(
                    "speech_tts_edge_failed reason=%s fallback=browser_speech_synthesis",
                    speech_failure_reason(exc),
                )
        if self._speech_mod and hasattr(self._speech_mod, "synthesize_speech"):
            try:
                res = self._speech_mod.synthesize_speech(spoken, voice_mode=voice_mode)
                if hasattr(res, "__await__"):
                    res = await res
                audio_b64 = res.get("audio_base64", res.get("audio_b64"))
                audio_bytes = int(res.get("audio_bytes", 0))
                if audio_b64 and not audio_bytes:
                    audio_bytes = len(base64.b64decode(audio_b64))
                return {
                    "spoken_script": spoken,
                    "audio_base64": audio_b64,
                    "ttfa_ms": None,
                    "audio_bytes": audio_bytes,
                    "provider": str(res.get("provider", "receiver_speech")),
                }
            except Exception as exc:
                logger.warning("speech_tts_module_failed reason=%s fallback=browser_speech_synthesis", speech_failure_reason(exc))

        if self.settings.has_tts_key and self.settings.tts_base_url:
            try:
                async with httpx.AsyncClient(timeout=self.settings.tts_timeout_seconds) as client:
                    resp = await client.post(
                        f"{self.settings.tts_base_url.rstrip('/')}/audio/speech",
                        headers={"Authorization": f"Bearer {self.settings.tts_api_key}"},
                        json={
                            "model": self.settings.tts_provider,
                            "voice": self.settings.tts_voice,
                            "input": spoken,
                        },
                    )
                    resp.raise_for_status()
                    raw = resp.content
                    return {
                        "spoken_script": spoken,
                        "audio_base64": base64.b64encode(raw).decode("ascii"),
                        "ttfa_ms": None,
                        "audio_bytes": len(raw),
                        "provider": self.settings.tts_provider,
                    }
            except Exception as exc:
                logger.warning("speech_tts_http_failed reason=%s fallback=browser_speech_synthesis", speech_failure_reason(exc))

        # Browser SpeechSynthesis fallback (frontend/voice-controller.js plays spoken_script when audio_base64 is null)
        return {
            "spoken_script": spoken,
            "audio_base64": None,
            "ttfa_ms": None,
            "audio_bytes": 0,
            "provider": "browser_speech_synthesis",
        }

    async def call_vlm(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int = 512,
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        """Unified OpenAI-compatible VLM proxy for Role #4 (keys remain server-side)."""
        if not self.settings.has_vlm_key or not self.settings.vlm_base_url:
            return {
                "ok": False,
                "fallback": True,
                "error": "VLM_API_KEY not configured in backend .env",
                "content": None,
            }
        try:
            async with httpx.AsyncClient(timeout=self.settings.vlm_timeout_seconds) as client:
                resp = await client.post(
                    f"{self.settings.vlm_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.vlm_api_key}"},
                    json={
                        "model": self.settings.vlm_model_name,
                        "messages": messages,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                return {
                    "ok": True,
                    "fallback": False,
                    "content": data["choices"][0]["message"]["content"],
                    "usage": data.get("usage"),
                }
        except Exception as exc:
            return {"ok": False, "fallback": True, "error": str(exc), "content": None}
