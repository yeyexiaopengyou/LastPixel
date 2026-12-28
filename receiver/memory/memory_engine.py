"""Session-scoped visual memory built only from public receiver payloads.

The cache is advisory: only RegionPacket.cache_hit can authorize zero-byte
visual reuse. No sender, filesystem image, or frontend dependencies are used.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Any, Mapping, Optional, Sequence

from ..decision.models import validate_session_init
from ..perception.input_validation import validate_region_packet
from ..perception.reveal import (
    ABSTAINED,
    ANSWERED,
    abstention_message,
    spoken_script,
)
from ..perception.schemas import PerceptionResult


class MemoryInputError(ValueError):
    """A public-contract payload or internal observation is malformed."""


BBox = tuple[float, float, float, float]


def _bbox(value: Any, name: str = "bbox_norm") -> BBox:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise MemoryInputError(f"{name} must contain four normalized coordinates")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in value):
        raise MemoryInputError(f"{name} must contain finite numbers")
    x1, y1, x2, y2 = (float(v) for v in value)
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise MemoryInputError(f"{name} must be ordered and within [0, 1]")
    return (x1, y1, x2, y2)


def _contains(outer: BBox, inner: BBox, tolerance: float = 1e-6) -> bool:
    return (outer[0] - tolerance <= inner[0] and outer[1] - tolerance <= inner[1]
            and outer[2] + tolerance >= inner[2] and outer[3] + tolerance >= inner[3])


def _area(box: BBox) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _quality(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MemoryInputError("quality_hint must be a non-negative integer")
    return value


@dataclass(frozen=True)
class RememberedObject:
    object_id: str
    label: str
    bbox_norm: BBox
    attributes: Mapping[str, str] = field(default_factory=dict)
    confidence: float = 0.0
    round_index: int = 0


@dataclass(frozen=True)
class RegionMemory:
    bbox_norm: BBox
    visual_mode: str
    quality_hint: int
    round_index: int
    packet: Mapping[str, Any]


@dataclass
class SessionMemory:
    session_id: str
    objects: list[RememberedObject] = field(default_factory=list)
    regions: list[RegionMemory] = field(default_factory=list)
    transcript_history: list[str] = field(default_factory=list)
    last_object_id: Optional[str] = None


class MemoryEngine:
    """In-memory, session-isolated object and RegionPacket memory."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionMemory] = {}

    def start_session(self, payload: Mapping[str, Any]) -> None:
        try:
            # Same public validation and allowlist as Decision. Baseline and every
            # unrecognized/private key are never indexed or copied here.
            safe = validate_session_init(payload)
        except ValueError as exc:
            raise MemoryInputError(str(exc)) from exc
        session_id = safe["session_id"]
        self._sessions[session_id] = SessionMemory(session_id=session_id)

    def clear_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def has_session(self, session_id: str) -> bool:
        return isinstance(session_id, str) and session_id in self._sessions

    def _session(self, session_id: str) -> SessionMemory:
        try:
            return self._sessions[session_id]
        except KeyError as exc:
            raise MemoryInputError("unknown session_id; call start_session first") from exc

    def remember_transcript(self, payload: Mapping[str, Any]) -> None:
        if not isinstance(payload, Mapping) or payload.get("type") != "VoiceTranscript":
            raise MemoryInputError("type must be VoiceTranscript")
        try:
            from ..decision.models import validate_voice_transcript
            safe = validate_voice_transcript(payload)
        except (TypeError, ValueError) as exc:
            raise MemoryInputError(str(exc)) from exc
        session = self._session(safe["session_id"])
        if payload.get("is_final") is True and isinstance(payload.get("text"), str):
            text = payload["text"].strip()
            if text:
                session.transcript_history.append(text)

    def remember_perception(self, session_id: str, result: PerceptionResult, *, round_index: int,
                            frame_bbox_norm: Sequence[float] = (0.0, 0.0, 1.0, 1.0),
                            object_id: Optional[str] = None,
                            requested_attribute: Optional[str] = None,
                            min_confidence: float = 0.85,
                            max_agreement_iou: float = 0.15) -> Optional[RememberedObject]:
        """Write one trusted PerceptionResult using the submitted crop-to-frame map.

        Only answered, non-refinement, non-ambiguous results above threshold are
        remembered. PerceptionResult.bbox_norm is already in whole-frame normalized
        coordinates because Perception fusion maps crop-local observations first.
        """
        self._session(session_id)
        if not isinstance(result, PerceptionResult):
            raise TypeError("result must be a validated PerceptionResult")
        if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 1:
            raise MemoryInputError("round_index must be a positive integer")
        if isinstance(min_confidence, bool) or not isinstance(min_confidence, (int, float)) or not math.isfinite(float(min_confidence)) or not 0 <= float(min_confidence) <= 1:
            raise MemoryInputError("min_confidence must be within [0, 1]")
        if isinstance(max_agreement_iou, bool) or not isinstance(max_agreement_iou, (int, float)) or not math.isfinite(float(max_agreement_iou)) or not 0 <= float(max_agreement_iou) <= 1:
            raise MemoryInputError("max_agreement_iou must be within [0, 1]")
        if result.status != "answered" or result.needs_refinement or result.ambiguities:
            return None
        if result.target is None or not result.target.strip() or result.bbox_norm is None or result.confidence < min_confidence:
            return None
        frame = _bbox(frame_bbox_norm, "frame_bbox_norm")
        mapped = _bbox(result.bbox_norm, "PerceptionResult.bbox_norm")
        if not _contains(frame, mapped):
            raise MemoryInputError("PerceptionResult bbox must be inside frame_bbox_norm")
        attributes = {}
        if requested_attribute and isinstance(result.answer_candidate, str) and result.answer_candidate.strip():
            attributes[requested_attribute] = result.answer_candidate.strip()
        label = result.target.strip()
        obj_id = object_id or f"{round_index}:{label}:{mapped[0]:.6f}:{mapped[1]:.6f}"
        # Reject VLM/OCR disagreement when both report a concrete target box.
        if result.vlm is not None and result.ocr is not None and result.vlm.bbox_norm and result.ocr.bbox_norm:
            # Fusion stores each observation bbox in frame coordinates already.
            a = _bbox(result.vlm.bbox_norm, "VLM bbox")
            b = _bbox(result.ocr.bbox_norm, "OCR bbox")
            inter_w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
            inter_h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
            inter = inter_w * inter_h
            union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
            if union <= 0 or inter / union < max_agreement_iou:
                return None
        return self.remember_object(session_id, object_id=obj_id, label=label, bbox_norm=mapped,
                                    attributes=attributes, confidence=result.confidence, round_index=round_index)

    def remember_object(self, session_id: str, *, object_id: str, label: str,
                        bbox_norm: Sequence[float], attributes: Optional[Mapping[str, str]] = None,
                        confidence: float = 0.0, round_index: int = 0) -> RememberedObject:
        session = self._session(session_id)
        if not isinstance(object_id, str) or not object_id.strip() or not isinstance(label, str) or not label.strip():
            raise MemoryInputError("object_id and label must be non-empty strings")
        box = _bbox(bbox_norm)
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
            raise MemoryInputError("confidence must be within [0, 1]")
        if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 0:
            raise MemoryInputError("round_index must be a non-negative integer")
        safe_attributes = dict(attributes or {})
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in safe_attributes.items()):
            raise MemoryInputError("object attributes must map strings to strings")
        obj = RememberedObject(object_id.strip(), label.strip(), box, safe_attributes, float(confidence), round_index)
        session.objects = [old for old in session.objects if old.object_id != obj.object_id]
        session.objects.append(obj)
        session.last_object_id = obj.object_id
        return obj

    def remember_region(self, packet: Mapping[str, Any], request: Optional[Mapping[str, Any]] = None) -> None:
        if not isinstance(packet, Mapping) or packet.get("type") != "RegionPacket":
            raise MemoryInputError("type must be RegionPacket")
        session = self._session(packet.get("session_id"))
        allowed = {"type", "session_id", "round_index", "accepted", "reject_reason", "cache_hit", "bbox_norm", "crop", "used_bytes", "remaining_bytes", "suggested_topup_bytes"}
        if set(packet) - allowed:
            raise MemoryInputError("RegionPacket contains unsupported fields")
        if not isinstance(packet.get("accepted"), bool):
            raise MemoryInputError("RegionPacket accepted must be boolean")
        if not packet["accepted"]:
            if packet.get("crop") is not None:
                raise MemoryInputError("rejected RegionPacket must not contain crop")
            return
        round_index = packet.get("round_index")
        if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 1:
            raise MemoryInputError("RegionPacket round_index must be a positive integer")
        for key in ("used_bytes", "remaining_bytes"):
            value = packet.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise MemoryInputError(f"RegionPacket {key} must be a non-negative integer")
        if not isinstance(packet.get("cache_hit", False), bool):
            raise MemoryInputError("RegionPacket cache_hit must be boolean")
        try:
            # Match Decision's strict RegionPacket field allowlist and ledger checks.
            from ..decision.models import validate_region_packet as validate_contract_packet
            validate_contract_packet(packet, session.session_id)
            # This is the same image, format, base64 and bbox validation used by Perception.
            validate_region_packet(packet)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MemoryInputError(f"invalid accepted RegionPacket: {exc}") from exc
        box = _bbox(packet.get("bbox_norm"))
        crop = packet["crop"]
        mode = crop.get("visual_mode", "color")
        if not isinstance(mode, str) or not mode:
            raise MemoryInputError("crop.visual_mode must be a non-empty string")
        quality = 0
        if request is not None:
            if request.get("type") != "RegionRequest" or request.get("session_id") != session.session_id:
                raise MemoryInputError("request must be matching RegionRequest")
            if _bbox(request.get("bbox_norm")) != box:
                raise MemoryInputError("RegionRequest bbox_norm must match RegionPacket")
            quality = _quality(request.get("quality_hint"))
        # Keep an allowlisted public packet copy, not caller-owned mutable mappings.
        safe_packet = {
            "type": "RegionPacket", "session_id": session.session_id,
            "round_index": packet.get("round_index"), "accepted": True,
            "reject_reason": packet.get("reject_reason"), "cache_hit": packet.get("cache_hit", False),
            "bbox_norm": list(box),
            "crop": {k: crop[k] for k in ("format", "visual_mode", "data_base64", "encoded_bytes", "meta_bytes") if k in crop},
            "used_bytes": packet.get("used_bytes"), "remaining_bytes": packet.get("remaining_bytes"),
        }
        session.regions.append(RegionMemory(box, mode, quality, int(packet.get("round_index", 0)), safe_packet))

    def find_cached_region(self, session_id: str, bbox_norm: Sequence[float], *,
                           visual_mode: str = "color", quality_hint: int = 0) -> Optional[Mapping[str, Any]]:
        """Return the smallest same-mode containing cached packet meeting requested quality."""
        session = self._session(session_id)
        box, quality = _bbox(bbox_norm), _quality(quality_hint)
        candidates = [r for r in session.regions if r.visual_mode == visual_mode
                      and r.quality_hint >= quality and _contains(r.bbox_norm, box)]
        if not candidates:
            return None
        return min(candidates, key=lambda region: (_area(region.bbox_norm), -region.quality_hint)).packet

    def find_region(self, session_id: str, bbox_norm: Sequence[float], *,
                    visual_mode: str = "color", quality_hint: int = 0) -> Optional[dict[str, list[float]]]:
        """Decision-compatible adapter returning only validated public geometry.

        This is a memory hint, not a gateway cache-hit claim. It intentionally
        omits packet data and all internal memory objects.
        """
        packet = self.find_cached_region(session_id, bbox_norm, visual_mode=visual_mode, quality_hint=quality_hint)
        if packet is None:
            return None
        return {"bbox_norm": list(_bbox(packet.get("bbox_norm")))}

    def confirmed_zero_byte_reuse(self, packet: Mapping[str, Any]) -> bool:
        """Only the gateway's RegionPacket.cache_hit flag authorizes reuse."""
        return isinstance(packet, Mapping) and packet.get("type") == "RegionPacket" and packet.get("cache_hit") is True

    def resolve_reference(self, session_id: str, text: str, *, pointer_hint: Optional[Sequence[float]] = None) -> dict[str, Any]:
        """Resolve demonstratives using remembered objects; never returns private model objects."""
        session = self._session(session_id)
        normalized = re.sub(r"\s+", "", text or "")
        objects = session.objects
        selected: Optional[RememberedObject] = None
        rule = "unresolved"
        candidates_objects: list[RememberedObject] = []
        # A clarification reply names the chosen candidate label (e.g. "电压表A").
        # Explicit labels take precedence over a possibly stale pointer_hint.
        # Generic labels ("仪表"/"屏幕") only match an exact reply; substring
        # matching is limited to labels with a distinguishing ASCII suffix.
        normalized_text = normalized.casefold()
        labelled = [
            (re.sub(r"\s+", "", (obj.label or "")).casefold(), obj)
            for obj in objects
        ]
        exact = [obj for label, obj in labelled if label and normalized_text == label]
        label_matches: list[tuple[int, RememberedObject]] = []
        if exact:
            label_matches = [(0, obj) for obj in exact]
        else:
            for label, obj in labelled:
                if label and label in normalized_text and any(ch.isascii() and ch.isalnum() for ch in label):
                    label_matches.append((len(label), obj))
        if label_matches:
            longest = max(length for length, _ in label_matches)
            best = [obj for length, obj in label_matches if length == longest]
            if len(best) == 1:
                selected, rule = best[0], "label_match"
            else:
                selected, rule = None, "ambiguous_label"
                candidates_objects = best
        if selected is None and rule == "unresolved" and pointer_hint is not None:
            if not isinstance(pointer_hint, (list, tuple)) or len(pointer_hint) != 2:
                raise MemoryInputError("pointer_hint must be null or [x, y]")
            x, y = pointer_hint
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or not 0 <= float(v) <= 1 for v in (x, y)):
                raise MemoryInputError("pointer_hint coordinates must be within [0, 1]")
            hits = [o for o in objects if o.bbox_norm[0] <= x <= o.bbox_norm[2] and o.bbox_norm[1] <= y <= o.bbox_norm[3]]
            if len(hits) == 1:
                selected, rule = hits[0], "pointer_contains"
            elif len(hits) > 1:
                selected, rule = None, "ambiguous_pointer"
                candidates_objects = hits
        if selected is None and rule == "unresolved":
            # "它旁边那个" must resolve as adjacency before the bare "它" rule,
            # otherwise the anchor itself would always be returned.
            adjacent_phrase = any(marker in normalized for marker in ("旁边那个", "它旁边"))
            if adjacent_phrase:
                anchor = next((o for o in objects if o.object_id == session.last_object_id), None)
                if anchor:
                    candidates = [o for o in objects if o.object_id != anchor.object_id and _adjacent(anchor.bbox_norm, o.bbox_norm)]
                    if len(candidates) == 1:
                        selected, rule = candidates[0], "unique_adjacent"
                    elif len(candidates) > 1:
                        rule = "ambiguous_adjacent"
                        candidates_objects = candidates
            if selected is None and rule == "unresolved" and any(marker in normalized for marker in ("刚才那个", "它", "这个仪表", "这个")):
                if session.last_object_id:
                    selected = next((o for o in objects if o.object_id == session.last_object_id), None)
                    rule = "last_object"
        result = {"resolved": selected is not None, "object_id": selected.object_id if selected else None,
                  "label": selected.label if selected else None,
                  "bbox_norm": list(selected.bbox_norm) if selected else None, "rule": rule,
                  "candidates": [], "clarification_question": None}
        if candidates_objects:
            result["candidates"] = [
                {"object_id": obj.object_id, "label": obj.label, "bbox_norm": list(obj.bbox_norm)}
                for obj in candidates_objects
            ]
            result["clarification_question"] = self.clarification_question(candidates_objects)
        return result

    def clarification_question(self, candidates: Sequence[RememberedObject | Mapping[str, Any]]) -> str:
        labels = []
        for candidate in candidates:
            label = candidate.label if isinstance(candidate, RememberedObject) else candidate.get("label")
            if isinstance(label, str) and label.strip() and label.strip() not in labels:
                labels.append(label.strip())
        if not labels:
            return "你指的是哪个目标？"
        if len(labels) == 1:
            return f"你指的是{labels[0]}吗？"
        options = "、".join(labels[:4])
        return f"你指的是{options}中的哪一个？"

    @staticmethod
    def progress_prompt(text: str) -> str:
        cleaned = re.sub(r"\s+", "", text or "")
        return cleaned[:12]

    @staticmethod
    def final_script(answer_text: str, status: str, used_bytes: int, remaining_bytes: int) -> str:
        answer = (answer_text or "暂无法确认").strip()
        state = (status or "unknown").strip()
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (used_bytes, remaining_bytes)):
            raise MemoryInputError("byte counts must be non-negative integers")
        return spoken_script(answer, state, used_bytes, remaining_bytes)

    def make_final_reveal_from_perception(self, *, session_id: str, result: Any,
                                          used_bytes: int, remaining_bytes: int,
                                          request_count: int = 0, total_latency_ms: int = 0,
                                          audio_base64: Optional[str] = None,
                                          ttfa_ms: Optional[int] = None) -> dict[str, Any]:
        """Map an internal PerceptionResult to public FinalReveal.

        ``answered`` keeps the confirmed answer and verified evidence box.
        Every other outcome is emitted as an honest abstention
        (``status="abstained"``, ``abstained=true``, no evidence box).
        Internal fields such as ambiguities and evidence_text are never emitted.
        """
        if not isinstance(result, PerceptionResult):
            raise MemoryInputError("result must be an internal PerceptionResult")
        answered = result.status == ANSWERED and bool(result.answer_candidate) and result.bbox_norm is not None
        if answered:
            status, abstained = ANSWERED, False
            answer_text = result.answer_candidate or ""
            evidence_bbox_norm: Optional[Sequence[float]] = result.bbox_norm
        else:
            status, abstained = ABSTAINED, True
            answer_text = abstention_message(result.status)
            evidence_bbox_norm = None
        return self.make_final_reveal(
            session_id=session_id, status=status, answer_text=answer_text,
            evidence_bbox_norm=evidence_bbox_norm, confidence=result.confidence,
            abstained=abstained, used_bytes=used_bytes, remaining_bytes=remaining_bytes,
            request_count=request_count, total_latency_ms=total_latency_ms,
            audio_base64=audio_base64, ttfa_ms=ttfa_ms,
        )

    def make_final_reveal(self, *, session_id: str, status: str, answer_text: str,
                          evidence_bbox_norm: Optional[Sequence[float]], confidence: float,
                          abstained: bool, used_bytes: int, remaining_bytes: int,
                          request_count: int = 0, total_latency_ms: int = 0,
                          audio_base64: Optional[str] = None, ttfa_ms: Optional[int] = None) -> dict[str, Any]:
        """Map inputs to the exact FinalReveal public shape; never emit internal records."""
        self._session(session_id)
        if status not in {ANSWERED, ABSTAINED}:
            raise MemoryInputError("FinalReveal status must be 'answered' or 'abstained'")
        if not isinstance(answer_text, str) or not answer_text.strip():
            raise MemoryInputError("answer_text must be a non-empty string")
        if status == ANSWERED:
            if abstained:
                raise MemoryInputError("answered FinalReveal must not be abstained")
            if evidence_bbox_norm is None:
                raise MemoryInputError("answered FinalReveal requires evidence_bbox_norm")
            evidence = list(_bbox(evidence_bbox_norm, "evidence_bbox_norm"))
        else:
            if not abstained:
                raise MemoryInputError("abstained FinalReveal requires abstained=true")
            evidence = None if evidence_bbox_norm is None else list(_bbox(evidence_bbox_norm, "evidence_bbox_norm"))
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
            raise MemoryInputError("confidence must be within [0, 1]")
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (used_bytes, remaining_bytes, request_count, total_latency_ms)):
            raise MemoryInputError("summary metrics must be non-negative integers")
        if ttfa_ms is not None and (isinstance(ttfa_ms, bool) or not isinstance(ttfa_ms, int) or ttfa_ms < 0):
            raise MemoryInputError("ttfa_ms must be a non-negative integer or null")
        return {"type": "FinalReveal", "session_id": session_id, "status": status,
                "answer_text": answer_text, "evidence_bbox_norm": evidence,
                "confidence": float(confidence), "abstained": bool(abstained),
                "speech_output": {"spoken_script": self.final_script(answer_text, status, used_bytes, remaining_bytes),
                                  "audio_base64": audio_base64, "ttfa_ms": ttfa_ms},
                "summary_metrics": {"total_used_bytes": used_bytes, "remaining_bytes": remaining_bytes,
                                     "request_count": request_count, "total_latency_ms": total_latency_ms},
                # The gateway owns the value; Memory emits the contract key as null.
                "ground_truth_image_base64": None}


def _adjacent(a: BBox, b: BBox) -> bool:
    """Adjacent means horizontally/vertically separated by <= 0.10 frame units, with overlap on the other axis."""
    gap_x = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    gap_y = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    overlap_x = min(a[2], b[2]) > max(a[0], b[0])
    overlap_y = min(a[3], b[3]) > max(a[1], b[1])
    return (gap_x <= 0.10 and overlap_y) or (gap_y <= 0.10 and overlap_x)
