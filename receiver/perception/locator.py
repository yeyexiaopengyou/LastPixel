"""VLM-based candidate localization on the already-transferred thumbnail.

Decision's ``CandidateLocator`` asks "where should we look?" before any extra
visual bytes are requested. This locator uses the same perception clients on the
already-paid thumbnail, so the first RegionRequest can be a tight ROI instead of
a full-frame re-fetch.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from .input_validation import validate_thumbnail
from .schemas import PerceptionRequest


class ThumbnailVLMLocator:
    """Locate target_text on the thumbnail and return a full-frame normalized bbox."""

    def __init__(self, perception: Any, *, min_confidence: float = 0.25) -> None:
        if isinstance(min_confidence, bool) or not isinstance(min_confidence, (int, float)) or not 0 <= float(min_confidence) <= 1:
            raise ValueError("min_confidence must be within [0, 1]")
        self._perception = perception
        self._min_confidence = float(min_confidence)

    def locate(
        self,
        session_id: str,
        target_text: str,
        attribute: Optional[str],
        spatial_description: Optional[str],
        thumbnail: Optional[Mapping[str, Any]],
    ) -> Optional[Sequence[float]]:
        if not isinstance(target_text, str) or not target_text.strip():
            return None
        try:
            visual = validate_thumbnail(thumbnail)
        except (TypeError, ValueError):
            return None
        question = f"在整张画面中定位“{target_text.strip()}”"
        if attribute:
            question += f"（关注{attribute}）"
        if spatial_description:
            question += f"（位置描述：{spatial_description}）"
        request = PerceptionRequest(
            question=question,
            visual=visual,
            target_hint=target_text.strip(),
            requested_attribute=attribute,
        )
        try:
            result = self._perception.perceive(request)
        except Exception:
            return None
        bbox = getattr(result, "bbox_norm", None)
        confidence = float(getattr(result, "confidence", 0.0) or 0.0)
        status = getattr(result, "status", "")
        if bbox is not None and (status == "answered" or confidence >= self._min_confidence):
            return bbox
        # A localization-only bbox can survive fusion conflict even when no
        # answer is confirmed; use the VLM observation as a conservative fallback.
        vlm = getattr(result, "vlm", None)
        vlm_bbox = getattr(vlm, "bbox_norm", None) if vlm is not None else None
        vlm_confidence = float(getattr(vlm, "confidence", 0.0) or 0.0) if vlm is not None else 0.0
        if vlm_bbox is not None and vlm_confidence >= self._min_confidence:
            return vlm_bbox
        return None
