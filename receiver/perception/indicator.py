"""Check a VLM's positive single-indicator claim against received pixels."""
import io
import re

from .bbox_utils import map_bbox_to_frame
from .schemas import PerceptionResult


def confirm_indicator(request, vlm, ocr):
    if not (vlm and vlm.answer and vlm.bbox_norm and vlm.confidence >= max(.9, request.min_confidence)
            and "指示灯" in request.question and "颜色" in request.question
            and "指示灯" in (vlm.target or "") and not vlm.alternatives):
        return None
    claim = re.fullmatch(r"(?:亮(?:起|着)?[，, ]+([红绿蓝])色|([红绿蓝])色[，, ]+亮(?:起|着)?)", vlm.answer.strip())
    if not claim:
        return None
    color = claim[1] or claim[2]
    _EN_COLORS = {"red": "红", "green": "绿", "blue": "蓝", "yellow": "黄", "amber": "黄", "orange": "橙", "white": "白"}
    ocr_parts = [p.strip() for p in (ocr.answer, ocr.evidence_text, ocr.text) if p and p.strip()] if ocr else []
    vlm_parts = [p.strip() for p in (vlm.evidence_text, vlm.text) if p and p.strip()]
    ocr_blob = " ".join(ocr_parts)
    combined_blob = " ".join(ocr_parts + vlm_parts)
    if re.search(r"熄灭|已灭|未点亮|未亮|没亮|不亮|灯灭|关闭|(?:^|\s)灭(?:$|\s)|\boff\b", combined_blob, re.I):
        return None
    if ocr and ((ocr.answer or "").strip() == "0" or re.search(r"(?:^|[\s,，:：])0(?:$|[\s,，])", ocr_blob)):
        return None
    seen_colors = set(re.findall(r"[红绿蓝黄橙紫白]", ocr_blob))
    for word in re.findall(r"\b(red|green|blue|yellow|amber|orange|white)\b", ocr_blob, re.I):
        seen_colors.add(_EN_COLORS[word.lower()])
    if seen_colors - {color}:
        return None
    import cv2
    import numpy as np
    from PIL import Image

    x, y, r, b = vlm.bbox_norm
    if (r-x)*(b-y) > .1:
        return None
    with Image.open(io.BytesIO(request.visual.image_bytes)) as image:
        w, h = image.size
        dx, dy = (r-x)*.4, (b-y)*.4
        left, top = max(0, int((x-dx)*w)), max(0, int((y-dy)*h))
        crop = image.crop((left, top, min(w, int((r+dx)*w)), min(h, int((b+dy)*h))))
        rgb = np.asarray(crop.convert("RGB"), dtype=np.int16)
    if min(rgb.shape[:2]) < 7:
        return None
    peak = rgb.max(axis=2)
    mid = np.partition(rgb, 1, axis=2)[:, :, 1]
    mask = ((peak >= 170) & (peak-mid >= 75)).astype(np.uint8)
    _, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
    # Do not pick one of multiple plausible lamps, or a flat printed label.
    candidates = [i for i in range(1, len(stats)) if stats[i,4] >= 9]
    if len(candidates) != 1:
        return None
    i = candidates[0]
    u, v, width, height, area = map(int, stats[i])
    cx, cy = centers[i]
    if not (.55 <= width/height <= 1.8 and .45 <= area/(width*height) <= .94
            and x <= (left+cx)/w <= r and y <= (top+cy)/h <= b):
        return None
    pixels = rgb[v:v+height, u:u+width]
    channel = "红绿蓝".index(color)
    dominant = pixels[:,:,channel]
    other = np.delete(pixels, channel, axis=2).max(axis=2)
    # Contrast with the background alone cannot distinguish a printed dot
    # from a lamp. Compare the core and inner rim of the same component,
    # excluding antialiased outer edges and unrelated bright pixels.
    yy, xx = np.nonzero(labels[v:v+height, u:u+width] == i)
    radius = np.hypot((xx+u-cx)/width, (yy+v-cy)/height)
    levels = dominant[yy, xx]
    core = levels[radius <= .23]
    rim = levels[(radius >= .33) & (radius <= .46)]
    if core.size < 3 or rim.size < 5 or np.median(core) - np.median(rim) < 20:
        return None
    ring = peak[max(0,v-height//2):v+height+height//2, max(0,u-width//2):u+width+width//2]
    if (np.count_nonzero(dominant-other >= 75) < .9*area or np.percentile(dominant, 90) < 220
            or np.median(ring) > 135 or np.percentile(dominant, 90)-np.median(ring) < 100):
        return None
    local = ((left+u)/w, (top+v)/h, (left+u+width)/w, (top+v+height)/h)
    bbox = map_bbox_to_frame(local, request.visual.frame_bbox_norm)
    return PerceptionResult("answered", vlm.target, bbox, vlm.answer, vlm.confidence,
                            f"局部像素复核：单一{color}色高亮区域", vlm, ocr)
