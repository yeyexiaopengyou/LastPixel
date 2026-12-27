"""Phase-2 lightweight edge/text hotspot candidate detector for Smart Sender."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

try:
    import cv2  # type: ignore

    HAS_OPENCV = True
except Exception:
    cv2 = None
    HAS_OPENCV = False


@dataclass(frozen=True)
class HotspotCandidate:
    hotspot_id: str
    bbox_norm: tuple[float, float, float, float]
    score: float
    estimated_bytes: int
    hint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "hotspot_id": self.hotspot_id,
            "bbox_norm": list(self.bbox_norm),
            "score": round(self.score, 3),
            "estimated_bytes": self.estimated_bytes,
            "hint": self.hint,
        }


def _estimate_patch_bytes(bbox: tuple[float, float, float, float]) -> int:
    area = max(0.005, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
    return int(max(1100, min(3200, round(1000 + area * 9500))))


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1e-6, area_a + area_b - inter)


def _detect_with_opencv(img: Image.Image, max_candidates: int) -> list[HotspotCandidate]:
    rgb = np.array(img.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    scale = min(1.0, 640.0 / max(w, h))
    small = cv2.resize(gray, (max(32, int(w * scale)), max(32, int(h * scale))))
    sh, sw = small.shape

    edges = cv2.Canny(small, 70, 180)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 9))
    dilated = cv2.dilate(edges, kernel, iterations=2)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    raw_boxes: list[tuple[float, tuple[float, float, float, float]]] = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        area_ratio = (cw * ch) / float(sw * sh)
        if area_ratio < 0.008 or area_ratio > 0.42:
            continue
        roi_edges = edges[y : y + ch, x : x + cw]
        density = float(np.mean(roi_edges > 0))
        score = min(1.0, density * 3.5 + min(0.3, area_ratio * 2.0))
        bbox = (
            round(max(0.0, x / sw), 4),
            round(max(0.0, y / sh), 4),
            round(min(1.0, (x + cw) / sw), 4),
            round(min(1.0, (y + ch) / sh), 4),
        )
        raw_boxes.append((score, bbox))

    raw_boxes.sort(key=lambda item: item[0], reverse=True)
    kept: list[HotspotCandidate] = []
    for score, bbox in raw_boxes:
        if any(_iou(bbox, c.bbox_norm) > 0.45 for c in kept):
            continue
        kept.append(
            HotspotCandidate(
                hotspot_id=f"hs_{len(kept) + 1:02d}",
                bbox_norm=bbox,
                score=score,
                estimated_bytes=_estimate_patch_bytes(bbox),
                hint="high_edge_density_region",
            )
        )
        if len(kept) >= max_candidates:
            break
    return kept


def _detect_with_numpy(img: Image.Image, max_candidates: int) -> list[HotspotCandidate]:
    gray = np.asarray(img.convert("L").resize((320, 180), Image.Resampling.BILINEAR), dtype=np.float32)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    grad = gx + gy

    rows, cols = 6, 8
    h, w = grad.shape
    cell_h, cell_w = h / rows, w / cols

    windows: list[tuple[float, tuple[float, float, float, float]]] = []
    for r in range(rows - 1):
        for c in range(cols - 1):
            y1, y2 = int(r * cell_h), int((r + 2) * cell_h)
            x1, x2 = int(c * cell_w), int((c + 2) * cell_w)
            edge_energy = float(np.mean(grad[y1:y2, x1:x2] > 28.0))
            contrast = float(np.std(gray[y1:y2, x1:x2])) / 128.0
            score = min(1.0, edge_energy * 2.2 + contrast * 0.45)
            if score < 0.12:
                continue
            bbox = (round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4))
            windows.append((score, bbox))

    windows.sort(key=lambda item: item[0], reverse=True)
    kept: list[HotspotCandidate] = []
    for score, bbox in windows:
        if any(_iou(bbox, k.bbox_norm) > 0.35 for k in kept):
            continue
        kept.append(
            HotspotCandidate(
                hotspot_id=f"hs_{len(kept) + 1:02d}",
                bbox_norm=bbox,
                score=score,
                estimated_bytes=_estimate_patch_bytes(bbox),
                hint="edge_text_candidate",
            )
        )
        if len(kept) >= max_candidates:
            break
    return kept


def detect_hotspots(img: Image.Image, max_candidates: int = 5) -> list[HotspotCandidate]:
    """Detect lightweight candidate regions on the sender side."""
    if HAS_OPENCV:
        return _detect_with_opencv(img, max_candidates=max_candidates)
    return _detect_with_numpy(img, max_candidates=max_candidates)
