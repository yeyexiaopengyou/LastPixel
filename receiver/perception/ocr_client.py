"""OCR clients: protocol, local RapidOCR backend and a VLM-backed OCR backend.

RapidOCR runs fully offline (ONNX, CPU) and is the independent second opinion
for the VLM/OCR cross-check. ``OpenAICompatibleOCRClient`` uses an
OpenAI-compatible vision endpoint with an OCR-only prompt, useful when the
local OCR package is unavailable or the target uses segmented displays.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Protocol

from .schemas import Observation, VisualInput
from .vlm_client import (
    OCR_SYSTEM_PROMPT,
    OpenAICompatibleVLMClient,
    VLMClientError,
    parse_observation,
)


class OCRClientError(RuntimeError):
    """The OCR engine is unavailable or failed on the submitted image."""


class OCRClient(Protocol):
    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        """Return recognized text/value, normalized line/word box and confidence."""
        ...


class NullOCRClient:
    """Explicit unavailable implementation used for deterministic offline operation."""

    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        raise RuntimeError("OCR client is not configured")


# Units that answer each requested attribute. Keys are matched as substrings of
# the question/target hint; values are normalized unit tokens.
_ATTRIBUTE_UNITS: dict[str, set[str]] = {
    "电压": {"v", "mv", "kv"},
    "电流": {"a", "ma", "ua", "μa", "µa"},
    "电阻": {"ω", "kω", "mω", "ohm"},
    "温度": {"°c", "℃", "°f", "c"},
    "频率": {"hz", "khz", "mhz"},
    "功率": {"w", "kw", "mw"},
    "容量": {"f", "nf", "uf", "pf"},
    "电量": {"wh", "kwh"},
}
_UNIT_PATTERN = r"(?:m?V|kV|µA|uA|mA|A|M?k?Ω|ohm|k?Hz|MHz|°C|℃|°F|%|k?W|kWh|Wh|m?F|µF|uF|pF|nF)?"
_READING_RE = re.compile(rf"[-+]?\d+(?:\.\d+)?\s*{_UNIT_PATTERN}", re.IGNORECASE)
_NUMERIC_QUESTION_HINTS = ("读数", "数值", "多少", "显示", "电压", "电流", "电阻", "温度", "频率", "功率", "容量", "电量", "值")


@dataclass(frozen=True)
class _Line:
    text: str
    score: float
    bbox: tuple[float, float, float, float] | None


def _normalize_box(points: Any, width: int, height: int) -> tuple[float, float, float, float] | None:
    """Convert OCR polygon/pixel box to a validated crop-relative bbox."""
    if points is None:
        return None
    try:
        if hasattr(points, "tolist"):
            points = points.tolist()
        if not isinstance(points, (list, tuple)) or not points:
            return None
        if len(points) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in points):
            x1, y1, x2, y2 = (float(v) for v in points)
            xs, ys = (x1, x2), (y1, y2)
        else:
            coordinates = []
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    return None
                coordinates.append((float(point[0]), float(point[1])))
            xs, ys = zip(*coordinates)
        left, right = max(0.0, min(xs) / width), min(1.0, max(xs) / width)
        top, bottom = max(0.0, min(ys) / height), min(1.0, max(ys) / height)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if width <= 0 or height <= 0 or not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        return None
    return (round(left, 6), round(top, 6), round(right, 6), round(bottom, 6))


def _attribute(hint: str) -> str | None:
    lowered = (hint or "").lower()
    for attribute in _ATTRIBUTE_UNITS:
        if attribute in hint:
            return attribute
    if any(token in lowered for token in ("状态", "模式", "直流", "交流", "开关", "state")):
        return "state"
    if any(token in lowered for token in ("型号", "名称", "品牌", "厂家", "model")):
        return "model"
    if any(token in lowered for token in ("文字", "标识", "标签", "铭牌", "面板", "标题", "内容", "写了什么", "写着", "text", "nameplate", "label", "panel")):
        return "text"
    if any(token in hint for token in _NUMERIC_QUESTION_HINTS):
        return "numeric"
    return None


def _readings(text: str) -> list[str]:
    return [match.group(0).strip() for match in _READING_RE.finditer(text)]


def _unit_of(reading: str) -> str:
    match = re.search(
        r"(m?V|kV|µA|uA|mA|A|M?k?Ω|ohm|k?Hz|MHz|°C|℃|°F|%|k?W|kWh|Wh|m?F|µF|uF|pF|nF)\s*$",
        reading,
        re.IGNORECASE,
    )
    return match.group(1).lower().replace("µ", "u") if match else ""


def _candidate_key(text: str, score: float, attribute: str | None) -> tuple:
    readings = _readings(text)
    units = {_unit_of(reading) for reading in readings if _unit_of(reading)}
    has_digit = bool(re.search(r"\d", text))
    has_alpha = bool(re.search(r"[A-Za-z\u4e00-\u9fff]", text))
    if attribute == "state":
        return (not has_digit, has_alpha, score)
    if attribute == "model":
        return (has_alpha and has_digit, has_alpha, score)
    if attribute == "text":
        return (has_alpha, score)
    # For instrument readings prefer the most precise numeric token (e.g.
    # 12.36V over a nearby "5 V" rating label), then the OCR score.
    precision = min(6, max((sum(ch.isdigit() for ch in reading) for reading in readings), default=0))
    wanted = _ATTRIBUTE_UNITS.get(attribute or "")
    if wanted:
        return (bool(units & wanted), precision, bool(readings), bool(units), score)
    return (bool(readings), precision, bool(units), score)


def _answer_text(line: str, attribute: str | None) -> str:
    """Return the short reading for numeric questions, else the full line."""
    if attribute in {"state", "text", "model"}:
        return line.strip()
    readings = _readings(line)
    if not readings:
        return line.strip()
    with_unit = [reading for reading in readings if _unit_of(reading)]
    return (with_unit or readings)[0].strip()


def _select(lines: list[_Line], hint: str) -> tuple[_Line, str] | None:
    if not lines:
        return None
    attribute = _attribute(hint)
    best = max(lines, key=lambda line: _candidate_key(line.text, line.score, attribute))
    return best, _answer_text(best.text, attribute)


def _load_image(image: VisualInput):
    """Decode validated bytes into a BGR array plus W/H (no filesystem access)."""
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(image.image_bytes)) as opened:
            rgb = opened.convert("RGB")
            width, height = rgb.size
            array = __import__("numpy").asarray(rgb, dtype="uint8")[:, :, ::-1].copy()
    except ImportError as exc:
        raise OCRClientError("RapidOCR 需要 Pillow 与 numpy：pip install pillow numpy") from exc
    except Exception as exc:
        raise OCRClientError(f"无法解码待 OCR 的图像: {exc}") from exc
    if width <= 0 or height <= 0:
        raise OCRClientError("待 OCR 的图像尺寸非法")
    return array, width, height


class _RapidOCRRunner:
    """Normalize RapidOCR v1 (rapidocr-onnxruntime) and v3 (rapidocr) outputs."""

    def __init__(self) -> None:
        engine = None
        try:
            from rapidocr import RapidOCR as RapidOCRV3  # type: ignore[import-not-found]

            engine = RapidOCRV3()
            self._version = 3
        except ImportError:
            engine = None
        if engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR as RapidOCRV1  # type: ignore[import-not-found]

                engine = RapidOCRV1()
                self._version = 1
            except ImportError as exc:
                raise OCRClientError(
                    "未安装 RapidOCR。请执行 pip install rapidocr onnxruntime，"
                    "或将 OCR_PROVIDER 设为 ollama/openai-compatible。"
                ) from exc
        self._engine = engine

    def __call__(self, bgr_array: Any) -> list[tuple[Any, str, float]]:
        try:
            raw = self._engine(bgr_array)
        except Exception as exc:
            raise OCRClientError(f"RapidOCR 识别失败: {exc}") from exc
        if self._version == 3:
            boxes = _field(raw, "boxes")
            texts = _field(raw, "txts")
            scores = _field(raw, "scores")
            if texts is None:
                return []
            boxes = list(boxes) if boxes is not None else [None] * len(texts)
            scores = list(scores) if scores is not None else [0.0] * len(texts)
            return [(box, str(text), float(score)) for box, text, score in zip(boxes, texts, scores) if text is not None]
        payload = raw[0] if isinstance(raw, tuple) and len(raw) == 2 else raw
        lines: list[tuple[Any, str, float]] = []
        for item in payload or []:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                lines.append((item[0], str(item[1]), float(item[2])))
        return lines


def _field(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


class RapidOCRClient:
    """Offline OCR using RapidOCR; no network, no credentials."""

    def __init__(self, *, min_score: float = 0.3, runner: Any | None = None) -> None:
        if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or not 0 <= float(min_score) <= 1:
            raise ValueError("min_score must be within [0, 1]")
        self._min_score = float(min_score)
        self._runner = runner

    def _get_runner(self) -> _RapidOCRRunner:
        if self._runner is None:
            self._runner = _RapidOCRRunner()
        return self._runner

    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        if not isinstance(image, VisualInput):
            raise TypeError("image must be a validated VisualInput")
        bgr, width, height = _load_image(image)
        return self._read(bgr, width, height, question, target_hint)

    def read_region(self, image: VisualInput, bbox, question: str) -> Observation:
        """Re-read only the already received pixels. Coordinates remain crop-relative."""
        from PIL import Image
        import numpy as np
        from .bbox_utils import validate_bbox_norm, map_bbox_to_frame
        from math import ceil

        x, y, r, b = validate_bbox_norm(bbox)
        pixels, w, h = _load_image(image)
        dx, dy = (r-x)*.12, (b-y)*.18
        left, top = max(0, int((x-dx)*w)), max(0, int((y-dy)*h))
        right, bottom = min(w, ceil((r+dx)*w)), min(h, ceil((b+dy)*h))
        region = pixels[top:bottom, left:right].copy()
        height, width = region.shape[:2]
        scale = min(4, 1024 // max(width, height), max(1, 96 // height))
        if scale > 1:
            width, height = width*scale, height*scale
            region = np.asarray(Image.fromarray(region).resize((width, height), Image.Resampling.LANCZOS)).copy()
        obs = self._read(region, width, height, question, None)
        if obs.bbox_norm is None:
            return obs
        frame = (left/w, top/h, right/w, bottom/h)
        return replace(obs, bbox_norm=map_bbox_to_frame(obs.bbox_norm, frame), alternatives=())

    def _read(self, bgr, width, height, question, target_hint):
        raw_lines = self._get_runner()(bgr)
        lines: list[_Line] = []
        for box, text, score in raw_lines:
            cleaned = (text or "").strip()
            if not cleaned or score < self._min_score:
                continue
            lines.append(_Line(cleaned, max(0.0, min(1.0, score)), _normalize_box(box, width, height)))
        selected = _select(lines, f"{question} {target_hint or ''}")
        if selected is None:
            return Observation(
                target=None,
                answer=None,
                text=None,
                bbox_norm=None,
                confidence=0.0,
                evidence_text="OCR 未识别到可辨认文字",
            )
        best, answer = selected
        alternatives = tuple(
            dict.fromkeys(
                _answer_text(line.text, _attribute(f"{question} {target_hint or ''}"))
                for line in lines
                if line.text != best.text
            )
        )[:5]
        all_text = "\n".join(line.text for line in lines)[:4000]
        return Observation(
            target=None,
            answer=answer or None,
            text=all_text or None,
            bbox_norm=best.bbox,
            confidence=round(best.score, 4),
            evidence_text=best.text,
            alternatives=alternatives,
        )


class OpenAICompatibleOCRClient(OpenAICompatibleVLMClient):
    """OCR prompt over an OpenAI-compatible vision endpoint (e.g. local Qwen3-VL)."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("system_prompt", OCR_SYSTEM_PROMPT)
        super().__init__(**kwargs)

    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        if not isinstance(image, VisualInput):
            raise TypeError("image must be a validated VisualInput")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question must be a non-empty string")
        content = self._chat(self._messages(image, question, target_hint))
        try:
            # Keep target=None like PaddleOCRClient so free-form Chinese target synonyms
            # from an LLM-backed OCR endpoint never falsely conflict with VLM's target label.
            return replace(parse_observation(content), target=None)
        except VLMClientError as exc:
            raise OCRClientError(f"VLM-OCR 返回结果非法: {exc}") from exc
