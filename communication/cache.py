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
    patch_id: str
    quality_hint: int | None


class VisualPatchCache:
    """Returns 0-byte cached crops when an equivalent or higher-budget patch was already fetched."""

    def __init__(self) -> None:
        self._patches: list[CachedPatch] = []

    def lookup(
        self,
        bbox_norm: Sequence[float],
        fmt: str,
        visual_mode: str,
        requested_max_bytes: int,
        quality_hint: int | None,
    ) -> CachedPatch | None:
        for patch in reversed(self._patches):
            if (patch.format == fmt and patch.visual_mode == visual_mode
                    and patch.quality_hint == quality_hint and patch.max_bytes >= requested_max_bytes
                    and patch.bbox_norm == tuple(bbox_norm)):
                return patch
        return None

    def store(self, patch: CachedPatch) -> None:
        self._patches.append(patch)

    def all_patches(self) -> list[CachedPatch]:
        return list(self._patches)
