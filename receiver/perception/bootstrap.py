"""Environment-driven wiring for the real VLM/OCR clients.

The perception package itself stays dependency-injected. This module is the only
place that reads ``.env``/environment variables and builds network clients, so
credentials remain server-side and never enter public JSON or logs.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .engine import PerceptionEngine
from .ocr_client import NullOCRClient, OCRClient, OpenAICompatibleOCRClient, RapidOCRClient
from .vlm_client import (
    NullVLMClient,
    OpenAICompatibleVLMClient,
    VLMClient,
    VLMClientError,
    check_ollama_vision,
)

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PLACEHOLDERS = {
    "",
    "none",
    "null",
    "your_vlm_api_key_here",
    "your_asr_api_key_here",
    "your_tts_api_key_here",
    "your_api_key_here",
    "your_key_here",
    "changeme",
    "change_me",
    "xxx",
}
_DEFAULT_BASE_URLS = {
    "ollama": "http://127.0.0.1:11434/v1",
    "qwen-vl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}
_DEFAULT_OLLAMA_MODEL = "qwen3-vl:8b-instruct"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class PerceptionConfigError(RuntimeError):
    """The perception environment is incomplete or points to an unusable model."""


def _clean(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_real(value: Any) -> bool:
    text = _clean(value)
    if text.lower() in _PLACEHOLDERS:
        return False
    if text.startswith("your_") and text.endswith("_here"):
        return False
    if text.startswith("<") and text.endswith(">"):
        return False
    return True


def parse_env_file(path: str | os.PathLike[str]) -> dict[str, str]:
    """Parse simple KEY=VALUE lines (comments, export prefix, quotes)."""
    parsed: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        raise PerceptionConfigError(f"无法读取环境文件 {path}: {exc}") from exc
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not _ENV_NAME_RE.match(key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        parsed[key] = value
    return parsed


def _env_file_candidates(explicit: str | os.PathLike[str] | None) -> list[Path]:
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise PerceptionConfigError(f"环境文件不存在: {path}")
        return [path]
    override = _clean(os.environ.get("PERCEPTION_ENV_FILE"))
    if override:
        path = Path(override)
        if not path.is_file():
            raise PerceptionConfigError(f"PERCEPTION_ENV_FILE 指向的文件不存在: {path}")
        return [path]
    repo_root = Path(__file__).resolve().parents[2]
    return [repo_root / ".env", Path.cwd() / ".env"]


def load_environment(
    env: Mapping[str, str] | None = None,
    *,
    env_file: str | os.PathLike[str] | None = None,
) -> dict[str, str]:
    """Process environment wins; missing keys are filled from the nearest .env."""
    if env is not None:
        if env_file is None:
            return {str(key): str(value) for key, value in env.items()}
        values = {str(key): str(value) for key, value in env.items()}
        for key, value in parse_env_file(env_file).items():
            values.setdefault(key, value)
        return values
    values = dict(os.environ)
    for path in _env_file_candidates(env_file):
        if not path.is_file():
            continue
        for key, value in parse_env_file(path).items():
            values.setdefault(key, value)
    return values


def _provider(values: Mapping[str, str], prefix: str) -> str:
    return _clean(values.get(f"{prefix}_PROVIDER")).lower()


def _number(values: Mapping[str, str], name: str, default: float, *, integer: bool) -> float | int:
    raw = _clean(values.get(name))
    if not raw:
        return int(default) if integer else float(default)
    try:
        parsed: float = int(raw) if integer else float(raw)
    except ValueError as exc:
        raise PerceptionConfigError(f"{name} 必须是数字，实际为 {raw!r}") from exc
    if parsed <= 0:
        raise PerceptionConfigError(f"{name} 必须大于 0")
    return int(parsed) if integer else float(parsed)


def _float_value(values: Mapping[str, str], name: str, default: float) -> float:
    raw = _clean(values.get(name))
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise PerceptionConfigError(f"{name} 必须是数字，实际为 {raw!r}") from exc


def _flag(values: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = _clean(values.get(name)).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _ollama_base(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    if normalized.endswith("/chat/completions") or normalized.endswith("/v1"):
        return normalized
    return f"{normalized}/v1"


def _resolve_provider(provider: str, *, prefix: str, values: Mapping[str, str]) -> str:
    if provider:
        return provider
    # A real key means an OpenAI-compatible remote endpoint was configured even
    # if the provider name was omitted.
    if _is_real(values.get(f"{prefix}_API_KEY")):
        return "openai-compatible"
    return "none"


def _vlm_endpoint(values: Mapping[str, str], provider: str, *, prefix: str = "VLM") -> tuple[str, str, str | None]:
    """Resolve (base_url, model, api_key) for a provider; OCR_* falls back to VLM_* only when it reuses the same provider."""
    allow_fallback = prefix == "VLM"
    if not allow_fallback:
        vlm_provider = _resolve_provider(_provider(values, "VLM"), prefix="VLM", values=values)
        allow_fallback = provider == vlm_provider
    base_raw = _clean(values.get(f"{prefix}_BASE_URL"))
    model_raw = _clean(values.get(f"{prefix}_MODEL_NAME"))
    key_raw = _clean(values.get(f"{prefix}_API_KEY"))
    if not base_raw and allow_fallback:
        base_raw = _clean(values.get("VLM_BASE_URL"))
    if not model_raw and allow_fallback:
        model_raw = _clean(values.get("VLM_MODEL_NAME"))
    if not key_raw and allow_fallback:
        key_raw = _clean(values.get("VLM_API_KEY"))
    api_key = key_raw if _is_real(key_raw) else None

    if provider == "ollama":
        base = _ollama_base(base_raw or _DEFAULT_BASE_URLS["ollama"])
        model = model_raw or _DEFAULT_OLLAMA_MODEL
        return base, model, api_key
    if provider in {"qwen-vl", "qwen", "dashscope"}:
        base = base_raw or _DEFAULT_BASE_URLS["qwen-vl"]
        model = model_raw or "qwen-vl-max"
        if api_key is None:
            raise PerceptionConfigError(f"{prefix}_API_KEY 未配置；远程 VLM 需要有效的 API Key")
        return base, model, api_key
    if provider in {"gemini", "google"}:
        base = base_raw or _DEFAULT_BASE_URLS["gemini"]
        model = model_raw or "gemini-2.5-flash"
        if api_key is None:
            raise PerceptionConfigError(f"{prefix}_API_KEY 未配置；远程 VLM 需要有效的 API Key")
        return base, model, api_key
    if provider in {"openai", "openai-compatible", "compatible", "openrouter", "siliconflow"}:
        if provider == "openai":
            base = base_raw or _DEFAULT_BASE_URLS["openai"]
        else:
            if not base_raw:
                raise PerceptionConfigError(f"{prefix}_BASE_URL 未配置；OpenAI 兼容端点必须提供地址")
            base = base_raw
        if not model_raw:
            raise PerceptionConfigError(f"{prefix}_MODEL_NAME 未配置")
        if provider == "openai" and api_key is None:
            raise PerceptionConfigError(f"{prefix}_API_KEY 未配置；远程 VLM 需要有效的 API Key")
        return base, model_raw, api_key
    raise PerceptionConfigError(
        f"不支持的 {prefix}_PROVIDER={provider!r}；可选 ollama / qwen-vl / openai / "
        "openai-compatible / gemini / none"
    )


def create_vlm_client(values: Mapping[str, str], *, verify: bool = True) -> VLMClient:
    provider = _resolve_provider(_provider(values, "VLM"), prefix="VLM", values=values)
    if provider in {"none", "off", "disabled", "null"}:
        return NullVLMClient()
    base, model, api_key = _vlm_endpoint(values, provider, prefix="VLM")
    timeout = _number(values, "VLM_TIMEOUT_SECONDS", 60.0, integer=False)
    if verify and provider == "ollama":
        try:
            check_ollama_vision(base, model, timeout_s=min(float(timeout), 8.0))
        except VLMClientError as exc:
            raise PerceptionConfigError(str(exc)) from exc
    try:
        return OpenAICompatibleVLMClient(
            base_url=base,
            model=model,
            api_key=api_key,
            timeout_s=timeout,
            max_tokens=int(_number(values, "VLM_MAX_TOKENS", 600, integer=True)),
            temperature=_float_value(values, "VLM_TEMPERATURE", 0.0),
            provider=provider,
            json_mode=_flag(values, "VLM_JSON_MODE"),
        )
    except VLMClientError as exc:
        raise PerceptionConfigError(str(exc)) from exc


def create_ocr_client(values: Mapping[str, str], *, verify: bool = True) -> OCRClient:
    provider = _resolve_provider(_provider(values, "OCR"), prefix="OCR", values=values)
    if provider in {"none", "off", "disabled", "null"}:
        return NullOCRClient()
    if provider in {"rapidocr", "rapid", "local", "paddle"}:
        min_score = _float_value(values, "OCR_MIN_SCORE", 0.3)
        try:
            return RapidOCRClient(min_score=min_score)
        except ValueError as exc:
            raise PerceptionConfigError(f"OCR_MIN_SCORE 非法: {exc}") from exc
    if provider == "vlm":
        provider = _resolve_provider(_provider(values, "VLM"), prefix="VLM", values=values)
        if provider in {"none", "off", "disabled", "null"}:
            raise PerceptionConfigError("OCR_PROVIDER=vlm 需要先配置 VLM_PROVIDER")
    base, model, api_key = _vlm_endpoint(values, provider, prefix="OCR")
    timeout = _number(values, "OCR_TIMEOUT_SECONDS", 60.0, integer=False)
    if verify and provider == "ollama":
        try:
            check_ollama_vision(base, model, timeout_s=min(float(timeout), 8.0))
        except VLMClientError as exc:
            raise PerceptionConfigError(str(exc)) from exc
    try:
        return OpenAICompatibleOCRClient(
            base_url=base,
            model=model,
            api_key=api_key,
            timeout_s=timeout,
            max_tokens=int(_number(values, "OCR_MAX_TOKENS", 600, integer=True)),
            temperature=_float_value(values, "OCR_TEMPERATURE", 0.0),
            provider=provider,
            json_mode=_flag(values, "OCR_JSON_MODE"),
        )
    except VLMClientError as exc:
        raise PerceptionConfigError(str(exc)) from exc


def describe_perception_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Safe summary for health endpoints: never returns API keys."""
    values = load_environment(env)
    summary: dict[str, Any] = {"vlm": None, "ocr": None}
    for name, prefix, factory in (("vlm", "VLM", create_vlm_client), ("ocr", "OCR", create_ocr_client)):
        provider = _resolve_provider(_provider(values, prefix), prefix=prefix, values=values)
        if provider in {"none", "off", "disabled", "null"}:
            summary[name] = {"provider": "none", "configured": False}
            continue
        try:
            client = factory(values, verify=False)
        except PerceptionConfigError as exc:
            summary[name] = {"provider": provider, "configured": False, "error": str(exc)}
            continue
        description = client.described() if hasattr(client, "described") else {"provider": provider}
        summary[name] = {**description, "configured": True}
    return summary


def build_perception_engine(
    env: Mapping[str, str] | None = None,
    *,
    env_file: str | os.PathLike[str] | None = None,
    verify: bool = True,
) -> PerceptionEngine:
    """Build an engine with real clients from the environment.

    Raises :class:`PerceptionConfigError` for explicit misconfiguration such as a
    remote provider without a key, or an Ollama model that exists but lacks the
    ``vision`` capability (e.g. text-only qwen3:8b).
    """
    values = load_environment(env, env_file=env_file)
    try:
        vlm = create_vlm_client(values, verify=verify)
        ocr = create_ocr_client(values, verify=verify)
    except PerceptionConfigError:
        raise
    except Exception as exc:  # defensive: config errors must stay actionable
        raise PerceptionConfigError(f"构建 Perception 客户端失败: {exc}") from exc
    return PerceptionEngine(vlm_client=vlm, ocr_client=ocr)
