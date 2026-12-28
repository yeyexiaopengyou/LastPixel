"""Safe validation for contract thumbnail and RegionPacket.crop payloads."""
from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping, Sequence

from .bbox_utils import validate_bbox_norm
from .schemas import VisualInput

_ALLOWED_FORMATS = {"jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_BASE64_RE = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")


class VisualInputError(ValueError):
    """Raised when a visual payload is malformed or exceeds its byte declaration."""


def _decode_image(container: Mapping[str, object], *, max_bytes: int, allow_zero_declared: bool = False) -> tuple[bytes, str | None]:
    fmt = str(container.get("format", "")).lower()
    if fmt not in _ALLOWED_FORMATS:
        raise VisualInputError("unsupported image format")
    data = container.get("data_base64")
    if not isinstance(data, str) or not data or len(data) > ((max_bytes + 2) // 3) * 4 + 8:
        raise VisualInputError("missing or oversized base64 image")
    if not _BASE64_RE.fullmatch(data) or len(data) % 4 != 0:
        raise VisualInputError("malformed base64 image")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VisualInputError("malformed base64 image") from exc
    if not raw or len(raw) > max_bytes:
        raise VisualInputError("decoded image is empty or exceeds limit")
    declared = container.get("encoded_bytes")
    if declared is not None:
        if isinstance(declared, bool) or not isinstance(declared, int):
            raise VisualInputError("encoded_bytes must be an integer")
        if declared != len(raw):
            # Gateway zero-byte cache hits reuse data_base64 but charge 0 bytes.
            if not (allow_zero_declared and declared == 0):
                raise VisualInputError("encoded_bytes does not match decoded image length")
    return raw, _ALLOWED_FORMATS[fmt]


def validate_thumbnail(thumbnail: Mapping[str, object], *, max_bytes: int = 2_000_000) -> VisualInput:
    if not isinstance(thumbnail, Mapping):
        raise VisualInputError("thumbnail must be a mapping")
    extra = set(thumbnail) - {"format", "data_base64", "encoded_bytes", "meta_bytes"}
    if extra:
        raise VisualInputError("thumbnail contains unsupported fields")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise VisualInputError("max_bytes must be a positive integer")
    raw, mime = _decode_image(thumbnail, max_bytes=max_bytes)
    return VisualInput(image_bytes=raw, source="thumbnail", mime_type=mime)


def validate_region_packet(packet: Mapping[str, object], *, max_bytes: int = 8_000_000) -> VisualInput:
    if not isinstance(packet, Mapping):
        raise VisualInputError("RegionPacket must be a mapping")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise VisualInputError("max_bytes must be a positive integer")
    if packet.get("type") != "RegionPacket":
        raise VisualInputError("expected RegionPacket")
    extra = set(packet) - {"type", "session_id", "round_index", "accepted", "reject_reason", "cache_hit", "bbox_norm", "crop", "used_bytes", "remaining_bytes", "suggested_topup_bytes"}
    if extra:
        raise VisualInputError("RegionPacket contains unsupported fields")
    if packet.get("accepted") is not True:
        raise VisualInputError("rejected RegionPacket cannot be perceived")
    frame = validate_bbox_norm(packet.get("bbox_norm", ()), name="RegionPacket.bbox_norm")
    crop = packet.get("crop")
    if not isinstance(crop, Mapping):
        raise VisualInputError("accepted RegionPacket must contain crop")
    if set(crop) - {"format", "visual_mode", "data_base64", "encoded_bytes", "meta_bytes"}:
        raise VisualInputError("RegionPacket.crop contains unsupported fields")
    raw, mime = _decode_image(crop, max_bytes=max_bytes, allow_zero_declared=packet.get("cache_hit") is True)
    return VisualInput(image_bytes=raw, source="region_crop", frame_bbox_norm=frame, mime_type=mime)
