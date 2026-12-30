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


_SPATIAL_GUARD_BOXES: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("从右往左第一", (0.62, 0.02, 0.98, 0.46)),
    ("从右到左第一", (0.62, 0.02, 0.98, 0.46)),
    ("从右往左第1", (0.62, 0.02, 0.98, 0.46)),
    ("从右到左第1", (0.62, 0.02, 0.98, 0.46)),
    ("从右往左数第一", (0.62, 0.02, 0.98, 0.46)),
    ("从右往左数第1", (0.62, 0.02, 0.98, 0.46)),
    ("倒数第一", (0.62, 0.02, 0.98, 0.46)),
    ("倒数第1", (0.62, 0.02, 0.98, 0.46)),
    ("最后", (0.62, 0.02, 0.98, 0.46)),
    ("上方中间", (0.30, 0.02, 0.70, 0.44)),
    ("上面中间", (0.30, 0.02, 0.70, 0.44)),
    ("上方正中", (0.30, 0.02, 0.70, 0.44)),
    ("上排中间", (0.30, 0.02, 0.70, 0.44)),
    ("第一排中间", (0.30, 0.02, 0.70, 0.44)),
    ("顶部中间", (0.30, 0.02, 0.70, 0.44)),
    ("中上", (0.30, 0.02, 0.70, 0.44)),
    ("正上方", (0.30, 0.02, 0.70, 0.44)),
    ("top-middle", (0.30, 0.02, 0.70, 0.44)),
    ("top middle", (0.30, 0.02, 0.70, 0.44)),
    ("top-center", (0.30, 0.02, 0.70, 0.44)),
    ("top center", (0.30, 0.02, 0.70, 0.44)),
    ("下方中间", (0.30, 0.56, 0.70, 0.98)),
    ("下面中间", (0.30, 0.56, 0.70, 0.98)),
    ("下方正中", (0.30, 0.56, 0.70, 0.98)),
    ("下排中间", (0.30, 0.56, 0.70, 0.98)),
    ("第二排中间", (0.30, 0.56, 0.70, 0.98)),
    ("底部中间", (0.30, 0.56, 0.70, 0.98)),
    ("中下", (0.30, 0.56, 0.70, 0.98)),
    ("正下方", (0.30, 0.56, 0.70, 0.98)),
    ("左上", (0.02, 0.02, 0.38, 0.44)),
    ("top-left", (0.02, 0.02, 0.38, 0.44)),
    ("top left", (0.02, 0.02, 0.38, 0.44)),
    ("右上", (0.62, 0.02, 0.98, 0.44)),
    ("top-right", (0.62, 0.02, 0.98, 0.44)),
    ("top right", (0.62, 0.02, 0.98, 0.44)),
    ("左下", (0.02, 0.56, 0.38, 0.98)),
    ("bottom-left", (0.02, 0.56, 0.38, 0.98)),
    ("bottom left", (0.02, 0.56, 0.38, 0.98)),
    ("右下", (0.62, 0.56, 0.98, 0.98)),
    ("bottom-right", (0.62, 0.56, 0.98, 0.98)),
    ("bottom right", (0.62, 0.56, 0.98, 0.98)),
    ("第一", (0.02, 0.02, 0.38, 0.46)),
    ("第1", (0.02, 0.02, 0.38, 0.46)),
    ("头一", (0.02, 0.02, 0.38, 0.46)),
    ("first", (0.02, 0.02, 0.38, 0.46)),
    ("第二", (0.30, 0.02, 0.70, 0.46)),
    ("第2", (0.30, 0.02, 0.70, 0.46)),
    ("second", (0.30, 0.02, 0.70, 0.46)),
    ("第三", (0.62, 0.02, 0.98, 0.46)),
    ("第3", (0.62, 0.02, 0.98, 0.46)),
    ("third", (0.62, 0.02, 0.98, 0.46)),
    ("最左", (0.02, 0.08, 0.36, 0.92)),
    ("leftmost", (0.02, 0.08, 0.36, 0.92)),
    ("左侧", (0.02, 0.08, 0.42, 0.92)),
    ("左边", (0.02, 0.08, 0.42, 0.92)),
    ("左面", (0.02, 0.08, 0.42, 0.92)),
    ("最右", (0.64, 0.08, 0.98, 0.92)),
    ("rightmost", (0.64, 0.08, 0.98, 0.92)),
    ("右侧", (0.58, 0.08, 0.98, 0.92)),
    ("右边", (0.58, 0.08, 0.98, 0.92)),
    ("右面", (0.58, 0.08, 0.98, 0.92)),
)


def _pad_and_calibrate_bbox(
    bbox: Sequence[float],
    spatial_description: Optional[str],
    pad: float = 0.05,
) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = (float(c) for c in bbox)
    # Large overview boxes already span most of the frame; leave them untouched.
    if (x2 - x1) >= 0.55 and (y2 - y1) >= 0.55:
        return (x1, y1, x2, y2)
    cx = (x1 + x2) * 0.5
    cy = (y1 + y2) * 0.5
    if spatial_description:
        lowered = spatial_description.lower()
        for marker, guard in _SPATIAL_GUARD_BOXES:
            if marker in lowered:
                gx1, gy1, gx2, gy2 = guard
                if not (gx1 <= cx <= gx2 and gy1 <= cy <= gy2):
                    return guard
                break
    return (
        round(max(0.0, x1 - pad), 4),
        round(max(0.0, y1 - pad), 4),
        round(min(1.0, x2 + pad), 4),
        round(min(1.0, y2 + pad), 4),
    )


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
                    return _pad_and_calibrate_bbox(bbox, spatial_description)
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
            return _pad_and_calibrate_bbox(bbox, spatial_description) if (self._use_grid and vlm is not None) else bbox
        # A localization-only bbox can survive fusion conflict even when no
        # answer is confirmed; use the VLM observation as a conservative fallback.
        vlm_obs = getattr(result, "vlm", None)
        vlm_bbox = getattr(vlm_obs, "bbox_norm", None) if vlm_obs is not None else None
        vlm_confidence = float(getattr(vlm_obs, "confidence", 0.0) or 0.0) if vlm_obs is not None else 0.0
        if vlm_bbox is not None and vlm_confidence >= self._min_confidence:
            return _pad_and_calibrate_bbox(vlm_bbox, spatial_description) if (self._use_grid and vlm is not None) else vlm_bbox
        return None
