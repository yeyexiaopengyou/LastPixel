"""Phase-2 lightweight nonlinear-complexity hotspot detector for LastPixel Smart Sender.

Combines:
  1. Sarkar-Chaudhuri 3D Differential Box-Counting (DBC) grayscale surface fractal
     dimension D_DBC in [2.0, 3.0] — separates steep structured digit/text surfaces
     from flat walls and smooth specular glare.
  2. Gradient Orientation Shannon Entropy H_theta in [0.0, 1.0] — suppresses
     single-direction straight-line clutter (cooling fins, tiles, cabinet bezels)
     while highlighting multi-angle instrument digits, dials, and switches.
  3. Local edge energy & luminance contrast.

Runs in pure NumPy (~6-10 ms/image on CPU, zero GPU/VLM dependency) and keeps
`HotspotCandidate.to_dict()` compact so the 10KB visual budget incurs zero extra
metadata overhead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image

DetectorMethod = Literal["dbc_orient", "baseline"]


@dataclass(frozen=True)
class HotspotCandidate:
    hotspot_id: str
    bbox_norm: tuple[float, float, float, float]
    score: float
    estimated_bytes: int
    hint: str
    fractal_dim: float = 2.0
    orientation_entropy: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Compact wire representation strictly metered against the 10KB budget."""
        return {
            "hotspot_id": self.hotspot_id,
            "bbox_norm": list(self.bbox_norm),
            "score": round(self.score, 3),
            "estimated_bytes": self.estimated_bytes,
            "hint": self.hint,
        }

    def to_diagnostic_dict(self) -> dict[str, Any]:
        """Extended local-only metrics for RQ4 ablation & benchmark analysis (not sent on wire)."""
        return {
            **self.to_dict(),
            "fractal_dim": round(self.fractal_dim, 3),
            "orientation_entropy": round(self.orientation_entropy, 3),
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


def compute_dbc_fractal_dimension(gray_patch: np.ndarray) -> float:
    """Sarkar-Chaudhuri 3D grayscale surface Differential Box-Counting dimension D_DBC in [2.0, 3.0]."""
    h, w = gray_patch.shape
    scales: list[float] = []
    counts: list[float] = []
    max_side = float(max(h, w, 1))
    for s in (4, 8, 16):
        gh, gw = h // s, w // s
        if gh < 2 or gw < 2:
            continue
        sub = gray_patch[: gh * s, : gw * s].reshape(gh, s, gw, s)
        z_max = sub.max(axis=(1, 3))
        z_min = sub.min(axis=(1, 3))
        hz = max(4.0, 256.0 * s / max_side)
        n_r = np.floor(z_max / hz) - np.floor(z_min / hz) + 1.0
        total_n = float(np.sum(n_r))
        if total_n > 0.0:
            scales.append(float(np.log(1.0 / s)))
            counts.append(float(np.log(total_n)))
    if len(scales) < 2:
        return 2.0
    x = np.asarray(scales, dtype=np.float64)
    y = np.asarray(counts, dtype=np.float64)
    xm = x - x.mean()
    ym = y - y.mean()
    denom = float(np.dot(xm, xm))
    if denom <= 1e-12:
        return 2.0
    return float(np.clip(np.dot(xm, ym) / denom, 2.0, 3.0))


def compute_orientation_entropy(bin_patch: np.ndarray) -> float:
    """Normalized 8-bin Shannon entropy of gradient directions in [0.0, 1.0].

    `bin_patch` holds values 0..7 for active edge pixels and -1 for non-edge pixels.
    """
    active = bin_patch[bin_patch >= 0]
    if active.size < 25:
        return 0.0
    hist = np.bincount(active, minlength=8).astype(np.float64)
    probs = hist[hist > 0] / float(active.size)
    return float(np.clip(-np.sum(probs * np.log2(probs)) / 3.0, 0.0, 1.0))


def _detect_baseline(img: Image.Image, max_candidates: int) -> list[HotspotCandidate]:
    """Original Phase-2 coarse edge+contrast baseline (retained for RQ4 ablation)."""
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


def _detect_dbc_orient(img: Image.Image, max_candidates: int) -> list[HotspotCandidate]:
    """Fine-grid 3D DBC surface fractal dimension + gradient orientation entropy detector."""
    gray = np.asarray(img.convert("L").resize((320, 180), Image.Resampling.BILINEAR), dtype=np.float32)
    gx_s = np.diff(gray, axis=1, prepend=gray[:, :1])
    gy_s = np.diff(gray, axis=0, prepend=gray[:1, :])
    grad = np.abs(gx_s) + np.abs(gy_s)
    edges = grad > 28.0

    # Precompute 8-bin gradient orientation map once for the whole frame (fast vectorized)
    orient_bins = np.full(gray.shape, -1, dtype=np.int8)
    active_mask = grad > 20.0
    if np.any(active_mask):
        angles = np.arctan2(gy_s[active_mask], gx_s[active_mask])
        bins = np.clip(((angles + np.pi) / (2.0 * np.pi) * 8.0).astype(np.int8), 0, 7)
        orient_bins[active_mask] = bins

    rows, cols = 8, 12
    h, w = gray.shape
    cell_h, cell_w = h / rows, w / cols

    windows: list[tuple[float, tuple[float, float, float, float], float, float]] = []
    for span_r, span_c in ((3, 4), (3, 3)):
        for r in range(rows - span_r + 1):
            for c in range(cols - span_c + 1):
                y1, y2 = int(r * cell_h), int((r + span_r) * cell_h)
                x1, x2 = int(c * cell_w), int((c + span_c) * cell_w)
                g_p = gray[y1:y2, x1:x2]
                e_p = edges[y1:y2, x1:x2]

                edge_energy = float(np.mean(e_p))
                contrast = float(np.std(g_p)) / 128.0
                base_score = min(1.0, edge_energy * 2.2 + contrast * 0.45)
                if base_score < 0.08:
                    continue

                d_dbc = compute_dbc_fractal_dimension(g_p)
                dbc_norm = float(np.clip((d_dbc - 2.0) / 0.8, 0.0, 1.0))
                h_orient = compute_orientation_entropy(orient_bins[y1:y2, x1:x2])

                score = float(np.clip(0.45 * base_score + 0.32 * dbc_norm + 0.23 * h_orient, 0.0, 1.0))
                if score < 0.14:
                    continue

                bbox = (round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4))
                windows.append((score, bbox, d_dbc, h_orient))

    windows.sort(key=lambda item: item[0], reverse=True)
    kept: list[HotspotCandidate] = []
    for score, bbox, d_dbc, h_orient in windows:
        if any(_iou(bbox, k.bbox_norm) > 0.35 for k in kept):
            continue
        kept.append(
            HotspotCandidate(
                hotspot_id=f"hs_{len(kept) + 1:02d}",
                bbox_norm=bbox,
                score=score,
                estimated_bytes=_estimate_patch_bytes(bbox),
                hint="dbc_fractal_entropy_region",
                fractal_dim=d_dbc,
                orientation_entropy=h_orient,
            )
        )
        if len(kept) >= max_candidates:
            break
    return kept


def detect_hotspots(
    img: Image.Image,
    max_candidates: int = 5,
    method: DetectorMethod = "dbc_orient",
) -> list[HotspotCandidate]:
    """Detect lightweight high-information candidate regions on the sender side."""
    if method == "baseline":
        return _detect_baseline(img, max_candidates=max_candidates)
    return _detect_dbc_orient(img, max_candidates=max_candidates)
