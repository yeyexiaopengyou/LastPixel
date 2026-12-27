"""Where-to-look planner with injected memory and candidate providers."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol, Sequence

from .intent_router import pointer_bbox
from .models import ValidationError, validate_bbox


class RegionMemory(Protocol):
    """Reference-resolution surface implemented by MemoryEngine and test doubles."""

    def resolve_reference(self, session_id: str, text: str, *, pointer_hint: Optional[Sequence[float]] = None) -> Mapping[str, Any]: ...


def _memory_bbox(memory: RegionMemory, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], pointer_hint: Optional[tuple[float, float]]) -> Optional[tuple[float, float, float, float]]:
    """Translate parsed intent into MemoryEngine's reference and cache APIs.

    Reference resolution receives the original target phrase plus pointer hint.
    Cached-region lookup needs a bbox, so it is attempted only after a reference
    resolves to a remembered object. Attribute/spatial qualifiers remain in the
    reference text to avoid falsely matching a different remembered target.
    """
    query = " ".join(part for part in (target_text, attribute or "", spatial_description or "") if part)
    resolved = memory.resolve_reference(session_id, query, pointer_hint=pointer_hint)
    if isinstance(resolved, Mapping) and resolved.get("resolved") is True and resolved.get("bbox_norm") is not None:
        return validate_bbox(resolved["bbox_norm"])
    # A cache lookup requires a concrete requested bbox. Do not use the full
    # frame as a semantic placeholder, because that can select an unrelated
    # cached region. The caller may fall back to locator or spatial planning.
    return None


class CandidateLocator(Protocol):
    def locate(self, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], thumbnail: Optional[Mapping[str, Any]]) -> Optional[Sequence[float]]: ...


class SpatialPlanner:
    def __init__(self, memory: Optional[RegionMemory] = None, locator: Optional[CandidateLocator] = None):
        self.memory = memory
        self.locator = locator

    def plan(self, session_id: str, target_text: str, attribute: Optional[str], spatial_description: Optional[str], pointer_hint: Optional[tuple[float, float]], thumbnail: Optional[Mapping[str, Any]], round_index: int, last_packet: Optional[Mapping[str, Any]]) -> tuple[Optional[tuple[float, float, float, float]], bool, str]:
        if self.memory is not None:
            try:
                bbox = _memory_bbox(self.memory, session_id, target_text, attribute, spatial_description, pointer_hint)
            except Exception:
                # An uninitialized or unavailable memory session is a cache miss.
                bbox = None
            if bbox is not None:
                # Memory is only a region hint; gateway cache_hit remains authoritative.
                return bbox, True, "基于会话记忆定位区域"
        if pointer_hint is not None:
            return pointer_bbox(pointer_hint), False, "根据用户画布点击位置请求局部区域"
        if self.locator is not None:
            candidate = self.locator.locate(session_id, target_text, attribute, spatial_description, thumbnail)
            if candidate is not None:
                return validate_bbox(candidate), False, "根据注入的缩略图定位器规划目标区域"
        if spatial_description:
            direction = spatial_description
            boxes = {
                "左上角": (0.0, 0.0, 0.38, 0.38), "右上角": (0.62, 0.0, 1.0, 0.38),
                "左下角": (0.0, 0.62, 0.38, 1.0), "右下角": (0.62, 0.62, 1.0, 1.0),
                "左侧": (0.0, 0.15, 0.42, 0.85), "右侧": (0.58, 0.15, 1.0, 0.85),
                "上方": (0.15, 0.0, 0.85, 0.42), "下方": (0.15, 0.58, 0.85, 1.0),
                "中间": (0.28, 0.28, 0.72, 0.72), "中心": (0.28, 0.28, 0.72, 0.72),
            }
            for marker, bbox in boxes.items():
                if marker in direction:
                    return bbox, False, f"按用户空间描述“{direction}”搜索目标"
        # Full-frame first look is deterministic and safe when no usable locator exists.
        if round_index == 1:
            return (0.0, 0.0, 1.0, 1.0), False, "缺少明确空间定位信息，先请求全局定位区域"
        if last_packet and last_packet.get("accepted"):
            prior = last_packet.get("bbox_norm")
            if prior is not None:
                return validate_bbox(prior), False, "基于上一轮已接受区域进行局部复核"
        return None, False, "无法从当前输入和可用记忆安全确定目标区域"
