"""Physical Isolation Vault (`RawImageVault`) for LastPixel Sender."""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from PIL import Image

from sender.demo_scenes import BUILTIN_SCENES, SCENE_BUILDERS
from sender.encoder import (
    EncodedImageResult,
    ImageFormat,
    VisualMode,
    encode_roi_patch,
    encode_to_byte_budget,
    encode_traditional_whole_image,
    generate_thumbnail,
)
from sender.smart_sender import HotspotCandidate, detect_hotspots


@dataclass(frozen=True)
class SceneSummary:
    """Public metadata for a registered scene — strictly excludes disk paths."""

    scene_id: str
    scene_type: str
    scene_name: str
    description: str
    width: int
    height: int
    default_question: str
    is_builtin: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "scene_id": self.scene_id,
            "scene_type": self.scene_type,
            "scene_name": self.scene_name,
            "description": self.description,
            "width": self.width,
            "height": self.height,
            "aspect_ratio": round(self.width / float(self.height), 4),
            "default_question": self.default_question,
            "is_builtin": self.is_builtin,
        }


class RawImageVault:
    """Sender-side isolated image store enforcing physical raw-image isolation."""

    def __init__(self, preload_builtins: bool = True) -> None:
        self._images: dict[str, Image.Image] = {}
        self._summaries: dict[str, SceneSummary] = {}
        if preload_builtins:
            self._load_builtin_scenes()

    def _load_builtin_scenes(self) -> None:
        for spec in BUILTIN_SCENES:
            img: Image.Image = SCENE_BUILDERS[spec.builder_name]()
            self._images[spec.scene_id] = img
            self._summaries[spec.scene_id] = SceneSummary(
                scene_id=spec.scene_id,
                scene_type=spec.scene_type,
                scene_name=spec.scene_name,
                description=spec.description,
                width=img.width,
                height=img.height,
                default_question=spec.default_question,
                is_builtin=True,
            )

    def register_image_bytes(
        self,
        raw_bytes: bytes,
        scene_name: str = "用户上传场景",
        scene_type: str = "custom_upload",
        description: str = "用户上传的高清图片（物理隔离于发送端）",
        default_question: str = "画面中最关键的读数或文字是什么？",
        scene_id: str | None = None,
    ) -> SceneSummary:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            img = opened.convert("RGB")
        sid = scene_id or f"upload_{uuid.uuid4().hex[:8]}"
        self._images[sid] = img
        summary = SceneSummary(
            scene_id=sid,
            scene_type=scene_type,
            scene_name=scene_name,
            description=description,
            width=img.width,
            height=img.height,
            default_question=default_question,
            is_builtin=False,
        )
        self._summaries[sid] = summary
        return summary

    def register_image_file(
        self,
        file_path: str | Path,
        scene_name: str | None = None,
        scene_type: str = "dataset",
        default_question: str = "画面中最关键的信息是什么？",
        scene_id: str | None = None,
    ) -> SceneSummary:
        path = Path(file_path)
        return self.register_image_bytes(
            raw_bytes=path.read_bytes(),
            scene_name=scene_name or path.stem,
            scene_type=scene_type,
            description="从本地图库载入并物理隔离于发送端的高清图片",
            default_question=default_question,
            scene_id=scene_id,
        )

    def list_scenes(self) -> list[SceneSummary]:
        return list(self._summaries.values())

    def get_scene_summary(self, scene_id: str) -> SceneSummary:
        if scene_id not in self._summaries:
            raise KeyError(f"Unknown scene_id: {scene_id}")
        return self._summaries[scene_id]

    def _require_image(self, scene_id: str) -> Image.Image:
        if scene_id not in self._images:
            raise KeyError(f"Unknown scene_id: {scene_id}")
        return self._images[scene_id]

    def get_thumbnail(
        self,
        scene_id: str,
        target_max_bytes: int = 1216,
        fmt: ImageFormat = "webp",
    ) -> EncodedImageResult:
        return generate_thumbnail(
            self._require_image(scene_id),
            target_max_bytes=target_max_bytes,
            fmt=fmt,
        )

    def crop_region(
        self,
        scene_id: str,
        bbox_norm: Sequence[float],
        max_bytes: int = 2600,
        quality_hint: int | None = 75,
        visual_mode: VisualMode = "color",
        fmt: ImageFormat = "webp",
    ) -> EncodedImageResult:
        return encode_roi_patch(
            img=self._require_image(scene_id),
            bbox_norm=bbox_norm,
            max_bytes=max_bytes,
            quality_hint=quality_hint,
            visual_mode=visual_mode,
            fmt=fmt,
        )

    def encode_traditional_baseline(
        self,
        scene_id: str,
        budget_bytes: int = 10240,
        fmt: ImageFormat = "jpeg",
    ) -> EncodedImageResult:
        return encode_traditional_whole_image(
            img=self._require_image(scene_id),
            budget_bytes=budget_bytes,
            fmt=fmt,
        )

    def detect_hotspots(self, scene_id: str, max_candidates: int = 5) -> list[HotspotCandidate]:
        return detect_hotspots(self._require_image(scene_id), max_candidates=max_candidates)

    def export_ground_truth_for_reveal(
        self,
        scene_id: str,
        reveal_authorized: bool,
        max_dimension: int = 1280,
        max_bytes: int = 180_000,
    ) -> EncodedImageResult:
        if not reveal_authorized:
            raise PermissionError(
                "Physical isolation violation: Ground Truth cannot be accessed before session reveal."
            )
        return encode_to_byte_budget(
            img=self._require_image(scene_id),
            max_bytes=max_bytes,
            fmt="jpeg",
            visual_mode="color",
            min_quality=45,
            max_quality=88,
            max_dimension=max_dimension,
        )
