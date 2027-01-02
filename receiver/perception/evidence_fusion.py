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


_PURE_READING_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*([A-Za-z%°℃µμΩ伏特安培瓦欧姆赫兹毫千兆微]+)?$")
_READING_TOKEN_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*([A-Za-z%°℃µμΩ伏特安培瓦欧姆赫兹毫千兆微]+)?")
_MODE_RE = re.compile(r"(?<![A-Za-z0-9])(AC|DC)(?![A-Za-z0-9])", re.IGNORECASE)

_UNIT_NORMALIZE_RE = re.compile(
    r"^(?P<prefix>[mMkKuµμnG])?(?P<base>Hz|hz|VA|va|V|v|volt|volts|A|a|amp|amps|W|w|Ω|ohm|ohms)$"
)
_CN_UNIT_MAP = {
    "伏": "V", "伏特": "V", "毫伏": "mV", "千伏": "kV", "兆伏": "MV", "微伏": "uV",
    "安": "A", "安培": "A", "毫安": "mA", "千安": "kA", "微安": "uA",
    "瓦": "W", "千瓦": "kW", "兆瓦": "MW", "毫瓦": "mW",
    "伏安": "VA", "千伏安": "kVA", "兆伏安": "MVA",
    "赫兹": "Hz", "千赫兹": "kHz", "兆赫兹": "MHz",
    "欧": "Ω", "欧姆": "Ω", "千欧": "kΩ", "兆欧": "MΩ",
}


def _normalize_unit(raw: str | None) -> str:
    """Normalize units while strictly preserving SI prefix case (m != M)."""
    text = (raw or "").strip()
    if not text:
        return ""
    if text in _CN_UNIT_MAP:
        return _CN_UNIT_MAP[text]
    m = _UNIT_NORMALIZE_RE.match(text)
    if not m:
        return text
    prefix = m.group("prefix") or ""
    if prefix in ("µ", "μ"):
        prefix = "u"
    elif prefix == "K":
        prefix = "k"
    base_raw = m.group("base")
    base_low = base_raw.lower()
    if base_low in ("v", "volt", "volts"):
        base = "V"
    elif base_low in ("a", "amp", "amps"):
        base = "A"
    elif base_low == "w":
        base = "W"
    elif base_low == "va":
        base = "VA"
    elif base_low == "hz":
        base = "Hz"
    elif base_low in ("ω", "ohm", "ohms"):
        base = "Ω"
    else:
        base = base_raw
    return prefix + base


def _pure_reading(value: str) -> tuple[str, str] | None:
    """Return (number, normalized_unit) only for a standalone reading like 12.36 V / 20V."""
    match = _PURE_READING_RE.match(value.strip())
    if not match:
        return None
    return match.group(1), _normalize_unit(match.group(2))


def _first_reading(value: str) -> tuple[str, str] | None:
    """First numeric reading (number, normalized_unit) in a longer answer."""
    match = _READING_TOKEN_RE.search(value or "")
    if not match:
        return None
    return match.group(1), _normalize_unit(match.group(2))


def _same_value(a: str, b: str) -> bool:
    left, right = _pure_reading(a), _pure_reading(b)
    if left and right:
        return left[0] == right[0] and (left[1] == right[1] or not left[1] or not right[1])
    # One side may carry extra context (e.g. "12.36 V，DC 模式") while the other
    # is a pure reading. Compare the first numeric reading with case-sensitive SI prefixes.
    if left is not None or right is not None:
        fa, fb = _first_reading(a), _first_reading(b)
        if fa and fb:
            return fa[0] == fb[0] and (fa[1] == fb[1] or not fa[1] or not fb[1])
        return False
    # Two longer texts: reject immediately if both carry numeric readings with conflicting units/values.
    fa, fb = _first_reading(a), _first_reading(b)
    if fa and fb and (fa[1] or fb[1]):
        if fa[0] != fb[0] or (fa[1] and fb[1] and fa[1] != fb[1]):
            return False
    def normalize(s: str) -> str:
        cleaned = s.casefold().replace(" ", "").replace("volt", "v").replace("伏特", "v").replace("伏", "v")
        return re.sub(r"[·•∙⋅・]", "·", cleaned)
    return normalize(a) == normalize(b)


def _nameplate_text_corroborated(va: str, ocr: Observation | None) -> bool:
    """True when VLM's non-numeric nameplate label is verbatim corroborated by a full line in OCR text."""
    if not va or ocr is None or _pure_reading(va) is not None or _first_reading(va) is not None:
        return False
    norm_v = re.sub(r"[\s·•∙⋅・\-_:：,，]+", " ", va.casefold()).strip()
    if len(norm_v) < 4:
        return False
    ocr_corpus = "\n".join(filter(None, [ocr.answer, ocr.text, ocr.evidence_text, *(ocr.alternatives or ())]))
    for raw_line in ocr_corpus.splitlines():
        norm_line = re.sub(r"[\s·•∙⋅・\-_:：,，]+", " ", raw_line.casefold()).strip()
        if norm_line and (norm_v == norm_line or (len(norm_v) >= 6 and norm_v in norm_line)):
            return True
    return False


def _zero_display_agrees(request: PerceptionRequest, vlm: Observation, ocr: Observation) -> bool:
    """A missing point cannot change the magnitude of an all-zero reading.

    Use only a labelled, spatially corroborated measurement. Never apply this
    exception to codes, signed values, OCR alternatives or a nonzero digit.
    """
    if not (vlm.answer and ocr.answer and vlm.bbox_norm and ocr.bbox_norm
            and vlm.confidence >= 0.95 and ocr.confidence >= 0.7
            and bbox_iou(vlm.bbox_norm, ocr.bbox_norm) >= 0.5):
        return False
    text = request.question.casefold()
    if re.search(r"编号|型号|序列|编码|代码|档位|serial|model|code", text):
        return False
    match = re.fullmatch(r"(0+\.0+)\s*([mkµμu]?[AV])", vlm.answer.strip())
    if not match or ocr.answer.strip() != match[1].replace(".", ""):
        return False
    if (ocr.evidence_text or "").strip() != ocr.answer.strip():
        return False
    unit = match[2]
    attribute = r"电流|\bcurrent\b" if unit.endswith("A") else r"电压|\bvoltage\b"
    other = r"电压|\bvoltage\b" if unit.endswith("A") else r"电流|\bcurrent\b"
    evidence = vlm.evidence_text or ""
    return bool(re.search(attribute, text) and not re.search(other, text)
                and re.search(attribute, evidence, re.I) and not re.search(other, evidence, re.I)
                and re.findall(r"[+-]?\d+(?:\.\d+)?", evidence) == [match[1]]
                and re.search(r"(?<![A-Za-zµμ])" + re.escape(unit) + r"(?![A-Za-z])", evidence))


def _compose_mode_answer(chosen: str | None, *texts: str | None) -> str | None:
    """Append a visible DC/AC mode to an electrical reading (multi-field answer)."""
    if not chosen:
        return chosen
    reading = _first_reading(chosen)
    if not reading or reading[1] not in {"V", "mV", "kV", "A", "mA", "uA", "W", "kW"}:
        return chosen
    mode = None
    for text in texts:
        match = _MODE_RE.search(text or "")
        if match:
            mode = match.group(1).upper()
            break
    if not mode:
        own_match = _MODE_RE.search(chosen)
        if own_match:
            mode = own_match.group(1).upper()
    if not mode:
        return chosen
    mode_pattern = rf"(?<![A-Za-z0-9]){mode}(?![A-Za-z0-9])"
    if re.search(mode_pattern, chosen, re.IGNORECASE):
        if "模式" in chosen:
            return chosen
        return re.sub(mode_pattern, f"{mode} 模式", chosen, count=1, flags=re.IGNORECASE)
    return f"{chosen}，{mode} 模式"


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
        iou = bbox_iou(vb, ob)
        if iou >= 0.35:
            spatial = 1.0
        elif contains_bbox(vb, ob) or contains_bbox(ob, vb):
            # A VLM region box commonly encloses the smaller OCR text box;
            # nested evidence is spatially consistent even when IoU is low.
            spatial = 0.75
    elif vb or ob:
        spatial = 0.5

    if vlm and ocr and _zero_display_agrees(request, vlm, ocr):
        oa = va  # Keep the original OCR observation intact for auditing.
    if va and oa and not _same_value(va, oa):
        # OCR reads several lines in one crop; if the VLM value matches any OCR
        # candidate (not just the OCR client's top pick), the two agree on the
        # value. Keep VLM's fuller unit-bearing spelling when possible.
        matched = False
        if ocr is not None:
            for alternative in ocr.alternatives:
                if _same_value(va, alternative):
                    oa = va
                    matched = True
                    break
        if not matched and vlm is not None:
            for alternative in vlm.alternatives:
                if _same_value(oa, alternative):
                    va = oa
                    matched = True
                    break
        if not matched and _nameplate_text_corroborated(va, ocr):
            oa = va
            matched = True
        if not matched:
            conflict_confidence = round(0.45 * (vlm.confidence if vlm else 0) + 0.40 * (ocr.confidence if ocr else 0) + 0.15 * spatial, 4)
            return PerceptionResult("needs_refinement", request.target_hint or (vlm.target if vlm else None),
                                    vb if vb and vb == ob else None, None, conflict_confidence,
                                    "VLM 与 OCR 识别结果冲突", vlm, ocr,
                                    (f"vlm={va}", f"ocr={oa}"), True, False)

    ambiguities: list[str] = []
    if vlm and ocr and vlm.target and ocr.target and vlm.target.casefold() != ocr.target.casefold():
        ambiguities.append("VLM 与 OCR 对目标类别的判断不一致")
    if vb and ob and bbox_iou(vb, ob) < 0.10 and not (contains_bbox(vb, ob) or contains_bbox(ob, vb)):
        ambiguities.append("VLM 与 OCR 证据框位置不一致")

    chosen = oa or va
    if va and oa and _same_value(va, oa):
        # Keep the richer of two agreeing answers (e.g. VLM unit/mode details).
        chosen = va if len(va) >= len(oa) else oa
    chosen = _compose_mode_answer(
        chosen,
        vlm.text if vlm else None, ocr.text if ocr else None,
        vlm.evidence_text if vlm else None, ocr.evidence_text if ocr else None,
    )
    # When the caller explicitly names value and unit as the requested fields,
    # do not assert a mode inferred from other text on the panel.
    if (chosen and re.search(r"(?:读数|数值|测量值|reading|value).{0,10}(?:单位|units?\b)", request.question, re.I)
            and not re.search(r"模式|状态|直流|交流|\b(?:AC|DC|mode|state)\b", request.question, re.I)):
        value = re.sub(r"\s*[,，]\s*(?:AC|DC)\s*(?:模式)?\s*$", "", chosen, flags=re.I)
        reading = _pure_reading(value)
        if reading and reading[1]:
            chosen = value
    target = request.target_hint or (vlm.target if vlm else None) or (ocr.target if ocr else None)
    bbox = vb or ob
    if vb and ob and bbox_iou(vb, ob) >= 0.35:
        # Use the union (not intersection) of agreeing VLM/OCR boxes so minor
        # vertical jitter between models never slices off the digits.
        bbox = (min(vb[0], ob[0]), min(vb[1], ob[1]), max(vb[2], ob[2]), max(vb[3], ob[3]))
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
