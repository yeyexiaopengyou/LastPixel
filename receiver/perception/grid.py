"""Optional numbered grid overlay for thumbnail localization.

The grid is drawn only on the in-memory image sent to the VLM locator; it never
changes pixel dimensions, so the returned normalized bbox still maps 1:1 to the
original thumbnail. Reader calls always receive the original crop.
"""
from __future__ import annotations

from io import BytesIO


def overlay_numbered_grid(image_bytes: bytes, *, grid_size: int = 3) -> bytes:
    """Return a PNG with a numbered grid; same width/height as the input image."""
    if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not 2 <= grid_size <= 6:
        raise ValueError("grid_size must be an integer within [2, 6]")
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise ValueError("image_bytes must be non-empty bytes")
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - Pillow is a project requirement
        raise RuntimeError("Pillow is required for grid overlay") from exc
    with Image.open(BytesIO(image_bytes)) as source:
        image = source.convert("RGB")
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("image dimensions must be positive")
    draw = ImageDraw.Draw(image, "RGBA")
    line_width = max(1, min(width, height) // 240)
    for index in range(1, grid_size):
        x = int(round(width * index / grid_size))
        y = int(round(height * index / grid_size))
        draw.line([(x, 0), (x, height)], fill=(220, 30, 30, 115), width=line_width)
        draw.line([(0, y), (width, y)], fill=(220, 30, 30, 115), width=line_width)
    try:
        font = ImageFont.load_default(size=max(12, min(width, height) // 16))
    except TypeError:  # older Pillow
        font = ImageFont.load_default()
    number = 1
    for row in range(grid_size):
        for column in range(grid_size):
            x = int(width * column / grid_size) + 4
            y = int(height * row / grid_size) + 4
            draw.text((x, y), str(number), fill=(220, 30, 30, 235), font=font,
                      stroke_width=max(1, line_width), stroke_fill=(255, 255, 255, 235))
            number += 1
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
