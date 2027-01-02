"""VLM clients: dependency-injected protocol plus a real OpenAI-compatible implementation.

``OpenAICompatibleVLMClient`` talks to any ``/chat/completions`` vision endpoint:
local Ollama (``http://127.0.0.1:11434/v1`` with ``qwen3-vl:*``), Qwen-VL
DashScope compatible mode, OpenAI or Gemini's OpenAI compatibility layer.
Credentials are never bundled here; :mod:`receiver.perception.bootstrap` reads
them from the server-side ``.env`` and injects a configured client.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from .schemas import Observation, VisualInput

ChatTransport = Callable[[str, Mapping[str, str], Mapping[str, Any], float], Mapping[str, Any]]

_MIME_BY_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)
_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_THINK_TAIL_RE = re.compile(r"^.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)

VLM_SYSTEM_PROMPT = """你是电子实验室与工业控制面板场景的视觉读数助手。你只能依据用户提供的图像回答，禁止猜测、禁止用常识补全图中看不到的信息。
只返回一个 JSON 对象，不要输出 Markdown 代码块或额外解释。JSON 必须包含以下字段：
{"target": "目标名称或null", "answer": "最简洁的答案值（例如 12.36V、DC、STM32F103C8T6）或null", "text": "图中与该问题相关的全部可见文字", "bbox_norm": [x1, y1, x2, y2] 或 null, "confidence": 0.0到1.0, "evidence_text": "支持答案的可见证据短语", "alternatives": ["其他可能读数"]}
规则：
1. bbox_norm 是答案/读数在【你收到的这张图】内的归一化坐标：[0,0] 为左上角，[1,1] 为右下角，顺序固定为 [x1, y1, x2, y2] 且 x1 < x2、y1 < y2。框必须完整包住数字、文字及单位的上下左右边界（宁可四周留 4%–6% 余量，切勿偏高或切掉字符边缘）。
2. 如果图中看不清、被遮挡、存在歧义、或图中没有所问信息：answer 设为 null，confidence 不高于 0.3；不要把犹豫的猜测当作确定答案。
3. confidence 必须依据图像清晰度与证据一致性诚实校准（0 到 1 的小数），不要默认给高分。
4. answer 只给出读数/值本身并带上图中可见的单位；若图中还能清楚看到该读数的工作模式/状态（如 DC/AC），用中文逗号附在读数后，例如“12.36V，DC 模式”；不要写“大约”“可能”等修饰，不要复述整个问题；看不清模式就不要猜。
5. 如果问题询问状态、型号或文字，answer 给出对应的可见文本（例如 DC、AC、STM32F103）。
6. alternatives 仅在存在其他合理候选时填写，否则为空数组 []。"""

OCR_SYSTEM_PROMPT = """你是高精度 OCR 引擎。请逐字识别用户提供的这张图像中所有清晰可见的文字、数字与单位，禁止猜测被遮挡或模糊的内容。
只返回一个 JSON 对象，不要输出 Markdown 代码块或额外解释。JSON 必须包含以下字段：
{"target": "文字所属对象或null", "answer": "与问题最相关的那一条读数/文字（含图中可见单位）或null", "text": "图中全部可辨认文字，按行用\\n连接", "bbox_norm": [x1, y1, x2, y2] 或 null, "confidence": 0.0到1.0, "evidence_text": "所选读数所在的整行原文", "alternatives": ["其他候选读数"]}
规则：
1. bbox_norm 是所选读数在【你收到的这张图】内的归一化坐标，[0,0] 左上、[1,1] 右下，顺序 [x1, y1, x2, y2]，x1 < x2、y1 < y2，须完整包住字符上下左右边缘（四周留少量余量）。
2. 只转录你真正看清的文字；看不清的字符用 ? 表示。若图中没有可辨认文字：answer 设为 null，text 设为 ""，confidence 为 0。
3. confidence 依据清晰度校准为 0 到 1 的小数。
4. answer 保留原样大小写与小数点，不要换算单位、不要四舍五入。
5. 不要依据问题推测数字；OCR 只报告像素中可见的字符。"""


class VLMClientError(RuntimeError):
    """The configured VLM endpoint is unavailable or returned unusable output."""


class VLMClient(Protocol):
    def analyze(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        """Return target, answer/text, normalized evidence box and confidence."""
        ...


class NullVLMClient:
    """Explicit unavailable implementation used for deterministic offline operation."""

    def analyze(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        raise RuntimeError("VLM client is not configured")


def image_mime(image: VisualInput) -> str:
    """Trust validated mime_type, otherwise detect from the first bytes."""
    if image.mime_type:
        return image.mime_type
    for magic, mime in _MIME_BY_MAGIC:
        if image.image_bytes.startswith(magic):
            return mime
    if image.image_bytes[:4] == b"RIFF" and image.image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def image_data_url(image: VisualInput) -> str:
    encoded = base64.b64encode(image.image_bytes).decode("ascii")
    return f"data:{image_mime(image)};base64,{encoded}"


def image_dimensions(image: VisualInput) -> tuple[int, int] | None:
    """Best-effort pixel size used only to disambiguate normalized coordinates."""
    if image.width and image.height:
        return image.width, image.height
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(image.image_bytes)) as opened:
            return opened.size
    except Exception:
        return None


def _post_json(url: str, headers: Mapping[str, str], payload: Mapping[str, Any], timeout_s: float) -> Mapping[str, Any]:
    """Minimal stdlib JSON POST; never place credentials in error messages."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    for name, value in headers.items():
        request.add_header(name, value)
    try:
        # Local Ollama must never be routed through a system HTTP proxy.
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "::1"}:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            response = opener.open(request, timeout=timeout_s)
        else:
            response = urllib.request.urlopen(request, timeout=timeout_s)
        with response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(400).decode("utf-8", "replace").strip()
        except Exception:
            detail = ""
        raise VLMClientError(f"VLM 服务返回 HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise VLMClientError(f"无法连接 VLM 服务 {url}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VLMClientError(f"VLM 请求超时（{timeout_s}s）") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VLMClientError("VLM 服务返回了非 JSON 响应") from exc
    if not isinstance(parsed, dict):
        raise VLMClientError("VLM 服务响应不是 JSON 对象")
    return parsed


def _strip_thinking(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", text)
    if "</think>" in cleaned.lower():
        cleaned = _THINK_TAIL_RE.sub("", cleaned)
    return cleaned.strip()


def _balanced_json_objects(text: str):
    """Yield top-level {...} candidates, respecting strings and escapes."""
    start = None
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                yield text[start : index + 1]
                start = None


def extract_json_object(content: str) -> dict[str, Any]:
    """Parse the first JSON object from model text (fences/thinking tolerated)."""
    if not isinstance(content, str) or not content.strip():
        raise VLMClientError("VLM 返回了空内容")
    candidates = [_strip_thinking(content)]
    candidates.extend(match.group(1).strip() for match in _FENCE_RE.finditer(candidates[0]))
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    for candidate in _balanced_json_objects(candidates[0]):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise VLMClientError("VLM 返回内容中没有可解析的 JSON 对象")


def extract_message_content(response: Mapping[str, Any]) -> str:
    """Read choices[0].message.content; supports string and content-part arrays."""
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise VLMClientError("VLM 响应缺少 choices")
    first = choices[0]
    message = first.get("message") if isinstance(first, Mapping) else None
    if not isinstance(message, Mapping):
        raise VLMClientError("VLM 响应缺少 message")
    content = message.get("content")
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, Mapping):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(part, str):
                parts.append(part)
        content = "\n".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise VLMClientError("VLM 响应 content 为空")
    return content


def _optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    raise VLMClientError(f"VLM 字段 {name} 必须是字符串或 null")


def _parse_confidence(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool):
        raise VLMClientError("VLM 字段 confidence 不能是布尔值")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise VLMClientError("VLM 字段 confidence 不是数字") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise VLMClientError("VLM 字段 confidence 不是有限数字")
    if 1.0 < number <= 100.0:  # tolerate models that report percentages
        number /= 100.0
    if not 0.0 <= number <= 1.0:
        raise VLMClientError("VLM 字段 confidence 必须位于 [0, 1]")
    return number


def _parse_bbox(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise VLMClientError("VLM 字段 bbox_norm 不是合法坐标") from exc
    if isinstance(value, list) and len(value) == 4:
        return tuple(value)
    raise VLMClientError("VLM 字段 bbox_norm 必须是 [x1, y1, x2, y2] 或 null")


def _parse_alternatives(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value.strip() else ()
    if isinstance(value, list):
        return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    raise VLMClientError("VLM 字段 alternatives 必须是字符串数组")


def parse_observation(content: str) -> Observation:
    """Validate the model JSON and build the internal Observation."""
    data = extract_json_object(content)
    try:
        return Observation(
            target=_optional_str(data.get("target"), "target"),
            answer=_optional_str(data.get("answer"), "answer"),
            text=_optional_str(data.get("text"), "text"),
            bbox_norm=_parse_bbox(data.get("bbox_norm")),
            confidence=_parse_confidence(data.get("confidence")),
            evidence_text=_optional_str(data.get("evidence_text"), "evidence_text"),
            alternatives=_parse_alternatives(data.get("alternatives")),
        )
    except (TypeError, ValueError) as exc:
        raise VLMClientError(f"VLM 返回的 Observation 非法: {exc}") from exc


def ollama_native_root(base_url: str) -> str:
    """Derive the Ollama native API root from an OpenAI-compatible base URL."""
    root = (base_url or "").strip().rstrip("/")
    if root.endswith("/chat/completions"):
        root = root[: -len("/chat/completions")]
    if root.endswith("/v1"):
        root = root[:-3]
    return root.rstrip("/")


def check_ollama_vision(
    base_url: str,
    model: str,
    *,
    timeout_s: float = 5.0,
    transport: ChatTransport | None = None,
) -> None:
    """Fail fast when an Ollama model exists but cannot see images.

    Qwen3-8B is text-only. Without this guard a text model would silently ignore
    the image and hallucinate an answer, which violates the honest-abstain rule.
    Older Ollama versions that do not report capabilities are allowed through.
    """
    if not model or not model.strip():
        raise VLMClientError("未配置 VLM_MODEL_NAME")
    root = ollama_native_root(base_url)
    send = transport or _post_json
    try:
        data = send(f"{root}/api/show", {}, {"model": model}, timeout_s)
    except VLMClientError as exc:
        raise VLMClientError(f"无法确认 Ollama 模型 '{model}' 是否可用: {exc}") from exc
    capabilities = data.get("capabilities")
    if isinstance(capabilities, list) and capabilities and "vision" not in capabilities:
        raise VLMClientError(
            f"Ollama 模型 '{model}' 不具备视觉能力（capabilities={capabilities}）。"
            "纯文本模型（例如 qwen3:8b）不能作为 VLM；请改用 qwen3-vl:8b-instruct、"
            "qwen3-vl:4b-instruct 或 qwen2.5vl:7b。"
        )


class OpenAICompatibleVLMClient:
    """Real VLM over an OpenAI-compatible chat-completions endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_s: float = 30.0,
        max_tokens: int = 600,
        temperature: float = 0.0,
        provider: str = "openai-compatible",
        json_mode: bool = False,
        system_prompt: str | None = None,
        transport: ChatTransport | None = None,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.strip().startswith(("http://", "https://")):
            raise VLMClientError("VLM_BASE_URL 必须是 http(s) 地址")
        if not isinstance(model, str) or not model.strip():
            raise VLMClientError("VLM_MODEL_NAME 不能为空")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise VLMClientError("VLM_TIMEOUT_SECONDS 必须是正数")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
            raise VLMClientError("VLM_MAX_TOKENS 必须是正整数")
        self.base_url = base_url.strip().rstrip("/")
        self.model = model.strip()
        self.provider = provider
        self.timeout_s = float(timeout_s)
        self.max_tokens = max_tokens
        self.temperature = float(temperature)
        self.json_mode = bool(json_mode)
        self.system_prompt = system_prompt or VLM_SYSTEM_PROMPT
        self._api_key = api_key or None
        self._transport = transport or _post_json

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def described(self) -> dict[str, Any]:
        """Safe diagnostics: never includes the API key."""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_key_configured": bool(self._api_key),
            "timeout_s": self.timeout_s,
        }

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _messages(self, image: VisualInput, question: str, target_hint: str | None) -> list[dict[str, Any]]:
        hint = (target_hint or "").strip() or "无"
        size = image_dimensions(image)
        size_line = ""
        if size:
            size_line = (
                f"图像尺寸：{size[0]}x{size[1]} 像素。bbox_norm 必须是 0-1 归一化坐标"
                "（不是像素坐标，也不是 0-1000）。\n"
            )
        prompt = f"用户问题：{question.strip()}\n目标提示：{hint}\n{size_line}请分析这张图像并只返回 JSON。"
        return [
            {"role": "system", "content": self.system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_data_url(image)}},
                ],
            },
        ]

    def _chat(self, messages: list[dict[str, Any]]) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = self._transport(self.endpoint, self._headers(), payload, self.timeout_s)
        except VLMClientError:
            raise
        except Exception as exc:  # injected transports must not leak credentials
            raise VLMClientError(f"VLM 请求失败: {exc}") from exc
        if not isinstance(data, Mapping):
            raise VLMClientError("VLM 响应不是 JSON 对象")
        error = data.get("error")
        if error:
            raise VLMClientError(f"VLM 服务返回错误: {str(error)[:300]}")
        return extract_message_content(data)

    def analyze(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        if not isinstance(image, VisualInput):
            raise TypeError("image must be a validated VisualInput")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question must be a non-empty string")
        content = self._chat(self._messages(image, question, target_hint))
        return parse_observation(content)
