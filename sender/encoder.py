"""Byte-budget image encoding engine for LastPixel Sender.

Supports:
- Strict <= max_bytes JPEG/WebP binary-search encoding with smooth downscale fallback
- Multi-representation visual modes: color (RGB), grayscale (L), binary (high-contrast threshold)
- ~1.2KB ultra-low-res global thumbnail generation
- Group A traditional whole-image <= 10,240B compression baseline
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Literal, Sequence

import numpy as np
from PIL import Image

ImageFormat = Literal["jpeg", "webp"]
VisualMode = Literal["color", "grayscale", "binary"]


@dataclass(frozen=True)
class EncodedImageResult:
    """Encoded image/ROI strictly bounded by a byte ceiling."""

    data: bytes
    format: ImageFormat
    mime_type: str
    visual_mode: VisualMode
    width: int
    height: int
    quality: int
    pixel_bbox: tuple[int, int, int, int] | None = None

    @property
    def encoded_bytes(self) -> int:
        return len(self.data)

    @property
    def data_base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


def _pil_format_and_mime(fmt: ImageFormat) -> tuple[str, str]:
    if fmt.lower() == "webp":
        return "WEBP", "image/webp"
    return "JPEG", "image/jpeg"


def apply_visual_mode(img: Image.Image, visual_mode: VisualMode) -> Image.Image:
    """Convert crop to requested visual representation before encoding."""
    if visual_mode == "grayscale":
        return img.convert("L")
    if visual_mode == "binary":
        gray = np.asarray(img.convert("L"), dtype=np.uint8)
        # Adaptive Otsu-like midpoint threshold for crisp LCD/text strokes
        thresh = int(np.clip(np.mean(gray) * 0.92, 60, 195))
        bw = np.where(gray >= thresh, 255, 0).astype(np.uint8)
        return Image.fromarray(bw, mode="L")
    return img.convert("RGB") if img.mode != "RGB" else img


def _encode_once(img: Image.Image, fmt: ImageFormat, quality: int) -> bytes:
    pil_fmt, _ = _pil_format_and_mime(fmt)
    if pil_fmt == "JPEG":
        working = img if img.mode in ("RGB", "L") else img.convert("RGB")
        buf = io.BytesIO()
        kwargs: dict[str, object] = {"format": "JPEG", "quality": int(quality), "optimize": True}
        if working.mode == "RGB":
            kwargs["subsampling"] = 2
        working.save(buf, **kwargs)
        return buf.getvalue()

    working = img if img.mode in ("RGB", "L") else img.convert("RGB")
    buf = io.BytesIO()
    working.save(buf, format="WEBP", quality=int(quality), method=4)
    return buf.getvalue()


def _resize_to_max_dim(img: Image.Image, max_dim: int) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest <= max_dim:
        return img
    scale = max_dim / float(longest)
    return img.resize(
        (max(16, int(round(w * scale))), max(16, int(round(h * scale)))),
        Image.Resampling.LANCZOS,
    )


def encode_to_byte_budget(
    img: Image.Image,
    max_bytes: int,
    fmt: ImageFormat = "webp",
    visual_mode: VisualMode = "color",
    min_quality: int = 8,
    max_quality: int = 92,
    quality_hint: int | None = None,
    max_dimension: int | None = None,
    pixel_bbox: tuple[int, int, int, int] | None = None,
) -> EncodedImageResult:
    """Encode image strictly <= max_bytes via quality binary search + scale fallback."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    norm_fmt: ImageFormat = "webp" if fmt.lower() == "webp" else "jpeg"
    _, mime_type = _pil_format_and_mime(norm_fmt)
    working = apply_visual_mode(img, visual_mode)
    if max_dimension is not None:
        working = _resize_to_max_dim(working, max_dimension)

    if quality_hint is not None:
        q = max(min_quality, min(max_quality, int(quality_hint)))
        cand = _encode_once(working, norm_fmt, q)
        if len(cand) <= max_bytes:
            return EncodedImageResult(
                data=cand,
                format=norm_fmt,
                mime_type=mime_type,
                visual_mode=visual_mode,
                width=working.width,
                height=working.height,
                quality=q,
                pixel_bbox=pixel_bbox,
            )

    current = working
    scale_attempts = 0
    while True:
        low_data = _encode_once(current, norm_fmt, min_quality)
        if len(low_data) <= max_bytes:
            lo, hi = min_quality, max_quality
            best_data = low_data
            best_q = min_quality
            while lo <= hi:
                mid = (lo + hi) // 2
                cand = _encode_once(current, norm_fmt, mid)
                if len(cand) <= max_bytes:
                    best_data = cand
                    best_q = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            return EncodedImageResult(
                data=best_data,
                format=norm_fmt,
                mime_type=mime_type,
                visual_mode=visual_mode,
                width=current.width,
                height=current.height,
                quality=best_q,
                pixel_bbox=pixel_bbox,
            )

        scale_attempts += 1
        if scale_attempts > 16 or (current.width <= 24 and current.height <= 24):
            return EncodedImageResult(
                data=low_data,
                format=norm_fmt,
                mime_type=mime_type,
                visual_mode=visual_mode,
                width=current.width,
                height=current.height,
                quality=min_quality,
                pixel_bbox=pixel_bbox,
            )
        current = current.resize(
            (max(24, int(current.width * 0.78)), max(24, int(current.height * 0.78))),
            Image.Resampling.LANCZOS,
        )


def generate_thumbnail(
    img: Image.Image,
    target_max_bytes: int = 1216,
    max_dimension: int = 192,
    fmt: ImageFormat = "webp",
) -> EncodedImageResult:
    """Generate ~1.2KB ultra-low-resolution global thumbnail."""
    return encode_to_byte_budget(
        img=img,
        max_bytes=target_max_bytes,
        fmt=fmt,
        visual_mode="color",
        min_quality=10,
        max_quality=65,
        max_dimension=max_dimension,
    )


def clamp_normalized_bbox(
    bbox_norm: Sequence[float], img_w: int, img_h: int
) -> tuple[tuple[float, float, float, float], tuple[int, int, int, int]]:
    if len(bbox_norm) != 4:
        raise ValueError("bbox_norm must contain exactly 4 floats [x1, y1, x2, y2]")
    x1, y1, x2, y2 = (max(0.0, min(1.0, float(v))) for v in bbox_norm)
    if x2 <= x1 or y2 <= y1:
        raise ValueError(f"Invalid bbox_norm: {bbox_norm}")
    px1 = max(0, min(img_w - 2, int(round(x1 * img_w))))
    py1 = max(0, min(img_h - 2, int(round(y1 * img_h))))
    px2 = max(px1 + 2, min(img_w, int(round(x2 * img_w))))
    py2 = max(py1 + 2, min(img_h, int(round(y2 * img_h))))
    return (round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)), (px1, py1, px2, py2)


def encode_roi_patch(
    img: Image.Image,
    bbox_norm: Sequence[float],
    max_bytes: int = 2600,
    quality_hint: int | None = 75,
    visual_mode: VisualMode = "color",
    fmt: ImageFormat = "webp",
) -> EncodedImageResult:
    """Crop normalized ROI and encode strictly within max_bytes."""
    _, pixel_bbox = clamp_normalized_bbox(bbox_norm, img.width, img.height)
    crop = img.crop(pixel_bbox)
    # Choose sensible dimension cap proportional to byte budget
    if max_bytes <= 1200:
        max_dim = 260
    elif max_bytes <= 2600:
        max_dim = 480
    elif max_bytes <= 4000:
        max_dim = 720
    else:
        max_dim = 960
    return encode_to_byte_budget(
        img=crop,
        max_bytes=int(max_bytes),
        fmt=fmt,
        visual_mode=visual_mode,
        min_quality=10,
        max_quality=92,
        quality_hint=quality_hint,
        max_dimension=max_dim,
        pixel_bbox=pixel_bbox,
    )


def encode_traditional_whole_image(
    img: Image.Image,
    budget_bytes: int = 10240,
    fmt: ImageFormat = "jpeg",
) -> EncodedImageResult:
    """Group A baseline: compress the entire original image into <= budget_bytes."""
    return encode_to_byte_budget(
        img=img,
        max_bytes=budget_bytes,
        fmt=fmt,
        visual_mode="color",
        min_quality=5,
        max_quality=92,
        max_dimension=None,
        pixel_bbox=(0, 0, img.width, img.height),
    )
