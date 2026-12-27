"""LastPixel Sender Engine (Role #3) — physical raw image vault, multi-mode byte-budget encoder, and Phase-2 smart hotspots."""

from sender.encoder import (
    EncodedImageResult,
    ImageFormat,
    VisualMode,
    clamp_normalized_bbox,
    encode_roi_patch,
    encode_to_byte_budget,
    encode_traditional_whole_image,
    generate_thumbnail,
)
from sender.smart_sender import HotspotCandidate, detect_hotspots
from sender.vault import RawImageVault, SceneSummary

__all__ = [
    "EncodedImageResult",
    "HotspotCandidate",
    "ImageFormat",
    "RawImageVault",
    "SceneSummary",
    "VisualMode",
    "clamp_normalized_bbox",
    "detect_hotspots",
    "encode_roi_patch",
    "encode_to_byte_budget",
    "encode_traditional_whole_image",
    "generate_thumbnail",
]
