"""Where-to-look planner with injected memory and candidate providers."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol, Sequence

from .intent_router import pointer_bbox
from .models import ValidationError, validate_bbox


class RegionMemory(Protocol):
    """Reference-resolution surface implemented by MemoryEngine and test doubles."""

    def resolve_reference(self, session_id: str, text: str, *, pointer_hint: Optional[Sequence[float]] = None) -> Mapping[str, Any]: ...


_AMBIGUOUS_RULES = {"ambiguous_pointer", "ambiguous_adjacent", "ambiguous_label"}


def _resolve_reference(memory: RegionMemory, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], pointer_hint: Optional[tuple[float, float]], source_text: Optional[str] = None) -> Optional[Mapping[str, Any]]:
    """Translate parsed intent into MemoryEngine's reference API.

    Reference resolution receives the parsed target phrase plus pointer hint.
    The original transcript is also included so clarification replies that name
    a remembered label (e.g. "电压表A") are not truncated by target parsing.
    """
    query = " ".join(part for part in (source_text or "", target_text, attribute or "", spatial_description or "") if part)
    return memory.resolve_reference(session_id, query, pointer_hint=pointer_hint)


class CandidateLocator(Protocol):
    def locate(self, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], thumbnail: Optional[Mapping[str, Any]]) -> Optional[Sequence[float]]: ...


class SpatialPlanner:
    def __init__(self, memory: Optional[RegionMemory] = None, locator: Optional[CandidateLocator] = None):
        self.memory = memory
        self.locator = locator

    def plan(self, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], pointer_hint: Optional[tuple[float, float]], thumbnail: Optional[Mapping[str, Any]], round_index: int, last_packet: Optional[Mapping[str, Any]], source_text: Optional[str] = None) -> tuple[Optional[tuple[float, float, float, float]], bool, str, Optional[Mapping[str, Any]]]:
        """Return (bbox, remembered, reason, memory_resolution).

        ``memory_resolution`` is passed through so the engine can surface an
        ambiguous pointer/adjacent reference as a clarification instead of
        guessing a region. A cache lookup needs a concrete bbox and is only
        attempted after a reference resolves to a remembered object.
        """
        resolution: Optional[Mapping[str, Any]] = None
        if self.memory is not None:
            try:
                resolution = _resolve_reference(self.memory, session_id, target_text, attribute, spatial_description, pointer_hint, source_text)
                if isinstance(resolution, Mapping) and resolution.get("resolved") is True and resolution.get("bbox_norm") is not None:
                    # Memory is only a region hint; gateway cache_hit remains authoritative.
                    return validate_bbox(resolution["bbox_norm"]), True, "基于会话记忆定位区域", resolution
                if isinstance(resolution, Mapping) and resolution.get("rule") in _AMBIGUOUS_RULES:
                    return None, False, "记忆中的目标指代存在歧义，需要用户澄清", resolution
            except Exception:
                # An uninitialized or unavailable memory session is a cache miss.
                resolution = None
        if pointer_hint is not None:
            return pointer_bbox(pointer_hint), False, "根据用户画布点击位置请求局部区域", resolution
        if self.locator is not None:
            candidate = self.locator.locate(session_id, source_text or target_text, attribute, spatial_description, thumbnail)
            if candidate is not None:
                return validate_bbox(candidate), False, "根据注入的缩略图定位器规划目标区域", resolution
        if spatial_description:
            direction = spatial_description.lower()
            boxes = (
                ("从右往左第一", (0.62, 0.02, 0.98, 0.48)), ("从右到左第一", (0.62, 0.02, 0.98, 0.48)),
                ("从右往左第1", (0.62, 0.02, 0.98, 0.48)), ("从右到左第1", (0.62, 0.02, 0.98, 0.48)),
                ("从右往左数第一", (0.62, 0.02, 0.98, 0.48)), ("从右往左数第1", (0.62, 0.02, 0.98, 0.48)),
                ("倒数第一", (0.62, 0.02, 0.98, 0.48)), ("倒数第1", (0.62, 0.02, 0.98, 0.48)),
                ("最后", (0.62, 0.02, 0.98, 0.48)),
                ("上方中间", (0.30, 0.0, 0.70, 0.44)), ("上面中间", (0.30, 0.0, 0.70, 0.44)),
                ("上方正中", (0.30, 0.0, 0.70, 0.44)), ("上排中间", (0.30, 0.0, 0.70, 0.44)),
                ("第一排中间", (0.30, 0.0, 0.70, 0.44)), ("顶部中间", (0.30, 0.0, 0.70, 0.44)),
                ("中上", (0.30, 0.0, 0.70, 0.44)), ("正上方", (0.30, 0.0, 0.70, 0.44)),
                ("top-middle", (0.30, 0.0, 0.70, 0.44)), ("top middle", (0.30, 0.0, 0.70, 0.44)),
                ("top-center", (0.30, 0.0, 0.70, 0.44)), ("top center", (0.30, 0.0, 0.70, 0.44)),
                ("下方中间", (0.30, 0.56, 0.70, 1.0)), ("下面中间", (0.30, 0.56, 0.70, 1.0)),
                ("下方正中", (0.30, 0.56, 0.70, 1.0)), ("下排中间", (0.30, 0.56, 0.70, 1.0)),
                ("第二排中间", (0.30, 0.56, 0.70, 1.0)), ("底部中间", (0.30, 0.56, 0.70, 1.0)),
                ("中下", (0.30, 0.56, 0.70, 1.0)), ("正下方", (0.30, 0.56, 0.70, 1.0)),
                ("左上", (0.0, 0.0, 0.38, 0.42)), ("top-left", (0.0, 0.0, 0.38, 0.42)), ("top left", (0.0, 0.0, 0.38, 0.42)),
                ("右上", (0.62, 0.0, 1.0, 0.42)), ("top-right", (0.62, 0.0, 1.0, 0.42)), ("top right", (0.62, 0.0, 1.0, 0.42)),
                ("左下", (0.0, 0.58, 0.38, 1.0)), ("bottom-left", (0.0, 0.58, 0.38, 1.0)), ("bottom left", (0.0, 0.58, 0.38, 1.0)),
                ("右下", (0.62, 0.58, 1.0, 1.0)), ("bottom-right", (0.62, 0.58, 1.0, 1.0)), ("bottom right", (0.62, 0.58, 1.0, 1.0)),
                ("第一", (0.0, 0.0, 0.38, 0.48)), ("第1", (0.0, 0.0, 0.38, 0.48)), ("头一", (0.0, 0.0, 0.38, 0.48)), ("first", (0.0, 0.0, 0.38, 0.48)),
                ("第二", (0.30, 0.0, 0.70, 0.48)), ("第2", (0.30, 0.0, 0.70, 0.48)), ("second", (0.30, 0.0, 0.70, 0.48)),
                ("第三", (0.62, 0.0, 1.0, 0.48)), ("第3", (0.62, 0.0, 1.0, 0.48)), ("third", (0.62, 0.0, 1.0, 0.48)),
                ("最左", (0.0, 0.08, 0.36, 0.92)), ("leftmost", (0.0, 0.08, 0.36, 0.92)),
                ("最右", (0.64, 0.08, 1.0, 0.92)), ("rightmost", (0.64, 0.08, 1.0, 0.92)),
                ("左侧", (0.0, 0.12, 0.42, 0.88)), ("左边", (0.0, 0.12, 0.42, 0.88)), ("左面", (0.0, 0.12, 0.42, 0.88)),
                ("右侧", (0.58, 0.12, 1.0, 0.88)), ("右边", (0.58, 0.12, 1.0, 0.88)), ("右面", (0.58, 0.12, 1.0, 0.88)),
                ("上方", (0.15, 0.0, 0.85, 0.44)), ("上面", (0.15, 0.0, 0.85, 0.44)), ("顶部", (0.15, 0.0, 0.85, 0.44)),
                ("下方", (0.15, 0.56, 0.85, 1.0)), ("下面", (0.15, 0.56, 0.85, 1.0)), ("底部", (0.15, 0.56, 0.85, 1.0)),
                ("中间", (0.28, 0.24, 0.72, 0.76)), ("中央", (0.28, 0.24, 0.72, 0.76)),
                ("中心", (0.28, 0.24, 0.72, 0.76)), ("正中", (0.28, 0.24, 0.72, 0.76)),
                ("middle", (0.28, 0.24, 0.72, 0.76)), ("center", (0.28, 0.24, 0.72, 0.76)),
            )
            for marker, bbox in boxes:
                if marker in direction:
                    return bbox, False, f"按用户空间描述“{spatial_description}”搜索目标", resolution
        # Full-frame first look is deterministic and safe when no usable locator exists.
        if round_index == 1:
            return (0.0, 0.0, 1.0, 1.0), False, "缺少明确空间定位信息，先请求全局定位区域", resolution
        if last_packet and last_packet.get("accepted"):
            prior = last_packet.get("bbox_norm")
            if prior is not None:
                return validate_bbox(prior), False, "基于上一轮已接受区域进行局部复核", resolution
        return None, False, "无法从当前输入和可用记忆安全确定目标区域", resolution
