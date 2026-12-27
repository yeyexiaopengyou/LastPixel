"""Conservative VLM/OCR fusion with explicit conflict states."""
from __future__ import annotations

import re
from collections.abc import Sequence

from .bbox_utils import bbox_iou, contains_bbox, map_bbox_to_frame, validate_bbox_norm
from .schemas import Observation, PerceptionRequest, PerceptionResult


def _answer(obs: Observation | None) -> str | None:
    if obs is None:
        return None
    return (obs.answer or obs.text or "").strip() or None


def _same_value(a: str, b: str) -> bool:
    def normalize(s: str) -> str:
        return s.casefold().replace(" ", "").replace("volt", "v").replace("伏特", "v").replace("伏", "v")
    return normalize(a) == normalize(b)


def _valid_obs(obs: Observation | None, frame: Sequence[float]) -> Observation | None:
    if obs is None:
        return None
    confidence = max(0.0, min(1.0, float(obs.confidence)))
    bbox = obs.bbox_norm
    if bbox is not None:
        # Client outputs are crop-relative; map them to thumbnail coordinates.
        bbox = map_bbox_to_frame(validate_bbox_norm(bbox, name="model bbox"), frame)
        if not contains_bbox(frame, bbox):
            return None
    return Observation(obs.target, obs.answer, obs.text, bbox, confidence, obs.evidence_text, obs.alternatives)


def fuse_observations(
    request: PerceptionRequest,
    vlm: Observation | None,
    ocr: Observation | None,
    *,
    vlm_failed: bool = False,
    ocr_failed: bool = False,
) -> PerceptionResult:
    frame = request.visual.frame_bbox_norm
    try:
        vlm = _valid_obs(vlm, frame)
        ocr = _valid_obs(ocr, frame)
    except (TypeError, ValueError, OverflowError):
        return PerceptionResult("needs_refinement", request.target_hint, None, None, 0.0,
                                "模型返回了无效证据框", vlm, ocr,
                                ("invalid_bbox",), True, False)

    va, oa = _answer(vlm), _answer(ocr)
    vb, ob = (vlm.bbox_norm if vlm else None), (ocr.bbox_norm if ocr else None)
    spatial = 0.0
    if vb and ob:
        spatial = 1.0 if bbox_iou(vb, ob) >= 0.35 else 0.0
    elif vb or ob:
        spatial = 0.5

    if va and oa and not _same_value(va, oa):
        conflict_confidence = round(0.45 * (vlm.confidence if vlm else 0) + 0.40 * (ocr.confidence if ocr else 0) + 0.15 * spatial, 4)
        return PerceptionResult("needs_refinement", request.target_hint or (vlm.target if vlm else None),
                                vb if vb and vb == ob else None, None, conflict_confidence,
                                "VLM 与 OCR 识别结果冲突", vlm, ocr,
                                (f"vlm={va}", f"ocr={oa}"), True, False)

    ambiguities: list[str] = []
    if vlm and ocr and vlm.target and ocr.target and vlm.target.casefold() != ocr.target.casefold():
        ambiguities.append("VLM 与 OCR 对目标类别的判断不一致")
    if vb and ob and bbox_iou(vb, ob) < 0.10:
        ambiguities.append("VLM 与 OCR 证据框位置不一致")

    chosen = oa or va
    target = request.target_hint or (vlm.target if vlm else None) or (ocr.target if ocr else None)
    bbox = vb or ob
    if vb and ob and bbox_iou(vb, ob) >= 0.35:
        bbox = (max(vb[0], ob[0]), max(vb[1], ob[1]), min(vb[2], ob[2]), min(vb[3], ob[3]))
    vc, oc = vlm.confidence if vlm else 0.0, ocr.confidence if ocr else 0.0
    confidence = round(max(0.0, min(1.0, 0.45 * vc + 0.40 * oc + 0.15 * spatial)), 4)
    if int(vlm is not None) + int(ocr is not None) == 1:
        confidence = round(confidence * 0.75, 4)
    if vlm_failed:
        ambiguities.append("vlm_unavailable")
    if ocr_failed:
        ambiguities.append("ocr_unavailable")

    if ambiguities:
        status = "ambiguity"
    elif chosen and bbox and confidence >= request.min_confidence:
        status = "answered"
    else:
        status = "needs_refinement"
        ambiguities.append("证据不足或置信度低于阈值")

    texts = [obs.evidence_text for obs in (vlm, ocr) if obs and obs.evidence_text]
    return PerceptionResult(status, target, bbox, chosen, confidence,
                            "；".join(dict.fromkeys(texts)) or None, vlm, ocr,
                            tuple(ambiguities), status in {"needs_refinement", "ambiguity"}, False)
