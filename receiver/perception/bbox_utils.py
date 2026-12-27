"""Bounding box validation and coordinate mapping utilities."""
from __future__ import annotations

import math
from collections.abc import Sequence

BBox = tuple[float, float, float, float]


def validate_bbox_norm(value: Sequence[float], *, name: str = "bbox_norm") -> BBox:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 4:
        raise ValueError(f"{name} must contain exactly four numbers")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value):
        raise ValueError(f"{name} coordinates must be numbers")
    coords = tuple(float(v) for v in value)
    if not all(math.isfinite(v) for v in coords):
        raise ValueError(f"{name} must contain finite numbers")
    x1, y1, x2, y2 = coords
    if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
        raise ValueError(f"{name} must be ordered and within [0, 1]")
    return coords  # type: ignore[return-value]


def contains_bbox(outer: Sequence[float], inner: Sequence[float], *, tolerance: float = 1e-6) -> bool:
    ox1, oy1, ox2, oy2 = validate_bbox_norm(outer, name="outer bbox")
    ix1, iy1, ix2, iy2 = validate_bbox_norm(inner, name="inner bbox")
    return ox1 - tolerance <= ix1 and oy1 - tolerance <= iy1 and ox2 + tolerance >= ix2 and oy2 + tolerance >= iy2


def map_bbox_to_frame(local_bbox: Sequence[float], frame_bbox: Sequence[float]) -> BBox:
    """Map crop-relative normalized coordinates to whole-thumbnail coordinates."""
    lx1, ly1, lx2, ly2 = validate_bbox_norm(local_bbox, name="local bbox")
    fx1, fy1, fx2, fy2 = validate_bbox_norm(frame_bbox, name="frame bbox")
    fw, fh = fx2 - fx1, fy2 - fy1
    return (fx1 + lx1 * fw, fy1 + ly1 * fh, fx1 + lx2 * fw, fy1 + ly2 * fh)


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ax1, ay1, ax2, ay2 = validate_bbox_norm(a)
    bx1, by1, bx2, by2 = validate_bbox_norm(b)
    iw, ih = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / union if union else 0.0
