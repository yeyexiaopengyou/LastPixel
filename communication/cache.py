"""Visual Patch Cache for 0-byte multi-turn memory reuse (RQ5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class CachedPatch:
    round_index: int
    bbox_norm: tuple[float, float, float, float]
    format: str
    visual_mode: str
    max_bytes: int
    data_base64: str


def _iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1e-9, area_a + area_b - inter)


class VisualPatchCache:
    """Returns 0-byte cached crops when an equivalent or higher-budget patch was already fetched."""

    def __init__(self, iou_threshold: float = 0.92) -> None:
        self._iou_threshold = iou_threshold
        self._patches: list[CachedPatch] = []

    def lookup(
        self,
        bbox_norm: Sequence[float],
        fmt: str,
        visual_mode: str,
        requested_max_bytes: int,
    ) -> CachedPatch | None:
        best: CachedPatch | None = None
        best_iou = 0.0
        for patch in self._patches:
            if patch.format != fmt or patch.visual_mode != visual_mode:
                continue
            if patch.max_bytes < requested_max_bytes:
                continue
            score = _iou(bbox_norm, patch.bbox_norm)
            if score >= self._iou_threshold and score > best_iou:
                best_iou = score
                best = patch
        return best

    def store(self, patch: CachedPatch) -> None:
        self._patches.append(patch)

    def all_patches(self) -> list[CachedPatch]:
        return list(self._patches)
