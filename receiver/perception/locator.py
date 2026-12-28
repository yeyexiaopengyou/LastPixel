"""VLM-based candidate localization on the already-transferred thumbnail.

Decision's ``CandidateLocator`` asks "where should we look?" before any extra
visual bytes are requested. This locator uses the same perception clients on the
already-paid thumbnail, so the first RegionRequest can be a tight ROI instead of
a full-frame re-fetch.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from .grid import overlay_numbered_grid
from .input_validation import validate_thumbnail
from .schemas import PerceptionRequest, VisualInput


class ThumbnailVLMLocator:
    """Locate target_text on the thumbnail and return a full-frame normalized bbox."""

    def __init__(self, perception: Any, *, min_confidence: float = 0.25,
                 use_grid: bool = True, grid_size: int = 3) -> None:
        if isinstance(min_confidence, bool) or not isinstance(min_confidence, (int, float)) or not 0 <= float(min_confidence) <= 1:
            raise ValueError("min_confidence must be within [0, 1]")
        if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not 2 <= grid_size <= 6:
            raise ValueError("grid_size must be an integer within [2, 6]")
        self._perception = perception
        self._min_confidence = float(min_confidence)
        self._use_grid = bool(use_grid)
        self._grid_size = grid_size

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

        # Localization-only VLM call on a numbered-grid overlay. The overlay has
        # the same pixel dimensions, so bbox_norm still maps to the original
        # thumbnail. Reader calls never see the grid.
        vlm = getattr(self._perception, "vlm_client", None)
        if self._use_grid and vlm is not None:
            try:
                grid_bytes = overlay_numbered_grid(visual.image_bytes, grid_size=self._grid_size)
                grid_visual = VisualInput(grid_bytes, "thumbnail", mime_type="image/png")
                grid_question = (
                    f"{question} 图像上叠加了 {self._grid_size}x{self._grid_size} 编号网格，"
                    "仅用于定位参考；bbox_norm 仍须使用原始图像 0-1 归一化坐标。"
                )
                observation = vlm.analyze(grid_visual, question=grid_question, target_hint=target_text.strip())
                bbox = getattr(observation, "bbox_norm", None)
                confidence = float(getattr(observation, "confidence", 0.0) or 0.0)
                if bbox is not None and confidence >= self._min_confidence:
                    return bbox
            except Exception:
                pass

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
