"""Zero-dependency .env loader aligned with repository root `.env.example`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from receiver.speech.adapters import CloudConfig
from pathlib import Path


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def _env(key: str, default: str, file_vars: dict[str, str]) -> str:
    val = os.environ.get(key) or file_vars.get(key) or default
    if val.startswith("your_") and val.endswith("_here"):
        return ""
    return val


@dataclass(frozen=True)
class GatewaySettings:
    speech: CloudConfig | None = field(default=None, repr=False)
    host: str = "0.0.0.0"
    port: int = 8000
    default_budget_bytes: int = 10240
    thumbnail_target_bytes: int = 1216

    vlm_provider: str = "qwen-vl"
    vlm_api_key: str = field(default="", repr=False)
    vlm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    vlm_model_name: str = "qwen-vl-max"
    vlm_timeout_seconds: float = 20.0

    asr_provider: str = "faster-whisper"
    asr_api_key: str = field(default="", repr=False)
    asr_base_url: str = ""
    asr_timeout_seconds: float = 12.0

    tts_provider: str = "edge-tts"
    tts_api_key: str = field(default="", repr=False)
    tts_base_url: str = ""
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_timeout_seconds: float = 10.0
    # True only for the LASTPIXEL_OFFLINE=1 safe mode (load_settings) and the
    # deterministic offline demo. Bare GatewaySettings() defaults to online-capable
    # so direct construction with tts_provider="edge-tts" works without extra flags.
    offline: bool = False

    @property
    def has_vlm_key(self) -> bool:
        return bool(self.vlm_api_key.strip())

    @property
    def has_asr_key(self) -> bool:
        return bool(self.asr_api_key.strip())

    @property
    def has_tts_key(self) -> bool:
        return bool(self.tts_api_key.strip())

    @property
    def tts_is_edge_tts(self) -> bool:
        """Free Microsoft edge-tts needs no key/base URL (non-offline only)."""
        return self.tts_provider.strip().lower() == "edge-tts"

    @property
    def tts_configured(self) -> bool:
        if self.offline:
            return False
        if self.speech is not None or self.tts_is_edge_tts:
            return True
        return self.has_tts_key

    def public_status(self) -> dict[str, object]:
        """Safe health summary — NEVER leaks secret keys."""
        return {
            "default_budget_bytes": self.default_budget_bytes,
            "thumbnail_target_bytes": self.thumbnail_target_bytes,
            "vlm_provider": self.vlm_provider,
            "vlm_model_name": self.vlm_model_name,
            "vlm_configured": self.has_vlm_key,
            "asr_provider": self.asr_provider.strip(),
            "asr_configured": self.has_asr_key,
            "tts_provider": self.tts_provider.strip().lower(),
            "tts_configured": self.tts_configured,
        }


def load_settings(project_root: Path | None = None) -> GatewaySettings:
    if os.getenv("LASTPIXEL_OFFLINE") == "1":
        return GatewaySettings(offline=True)
    root = project_root or Path(__file__).resolve().parent.parent
    file_vars: dict[str, str] = {}
    for candidate in (root / ".env", root / "communication" / ".env"):
        file_vars.update(_parse_env_file(candidate))

    speech = None
    endpoints = [_env(k + "_ENDPOINT", "", file_vars) for k in ("ASR", "TTS")]
    bases = [_env(k + "_BASE_URL", "", file_vars) for k in ("ASR", "TTS")]
    if any(b and not b.startswith("https://") for b in bases):
        raise ValueError("HTTP speech providers require HTTPS *_BASE_URL")
    if any(endpoints):
        if any(bases):
            raise ValueError("Choose WebSocket *_ENDPOINT or HTTP *_BASE_URL")
        from receiver.speech.dashscope_adapter import ENDPOINT
        if endpoints != [ENDPOINT, ENDPOINT]:
            raise ValueError("Invalid DashScope WebSocket configuration")
        speech = CloudConfig.from_env(file_vars)
    return GatewaySettings(
        speech=speech,
        host=_env("HOST", "0.0.0.0", file_vars),
        port=int(_env("PORT", "8000", file_vars)),
        default_budget_bytes=int(_env("DEFAULT_BUDGET_BYTES", "10240", file_vars)),
        thumbnail_target_bytes=int(_env("THUMBNAIL_TARGET_BYTES", "1216", file_vars)),
        vlm_provider=_env("VLM_PROVIDER", "qwen-vl", file_vars),
        vlm_api_key=_env("VLM_API_KEY", "", file_vars),
        vlm_base_url=_env("VLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1", file_vars),
        vlm_model_name=_env("VLM_MODEL_NAME", "qwen-vl-max", file_vars),
        vlm_timeout_seconds=float(_env("VLM_TIMEOUT_SECONDS", "20", file_vars)),
        asr_provider="dashscope" if speech else (_env("ASR_PROVIDER", "faster-whisper", file_vars).strip() or "faster-whisper"),
        asr_api_key=_env("ASR_API_KEY", "", file_vars),
        asr_base_url=_env("ASR_BASE_URL", "", file_vars),
        asr_timeout_seconds=float(_env("ASR_TIMEOUT_SECONDS", "12", file_vars)),
        tts_provider="dashscope" if speech else (_env("TTS_PROVIDER", "edge-tts", file_vars).strip().lower() or "edge-tts"),
        tts_api_key=_env("TTS_API_KEY", "", file_vars),
        tts_base_url=_env("TTS_BASE_URL", "", file_vars),
        tts_voice=_env("TTS_VOICE", "zh-CN-XiaoxiaoNeural", file_vars).strip() or "zh-CN-XiaoxiaoNeural",
        tts_timeout_seconds=float(_env("TTS_TIMEOUT_SECONDS", "10", file_vars)),
        offline=False,
    )
