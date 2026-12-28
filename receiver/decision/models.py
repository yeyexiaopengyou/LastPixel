"""Internal decision models and strict public contract validators.

Only the five public structures from docs/INTERFACES.md are accepted here.
Internal models are deliberately separate from public JSON payloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import base64
import binascii
import math
from typing import Any, Mapping, Optional, Sequence, Tuple


class ValidationError(ValueError):
    """Raised when a public contract payload is malformed or unsafe."""


class DecisionIntent(str, Enum):
    VISUAL_QA = "visual_qa"
    SPATIAL_REFERENCE = "spatial_reference"
    SYSTEM_CONTROL = "system_control"


@dataclass(frozen=True)
class DecisionPlan:
    intent: DecisionIntent
    target_text: str
    attribute: Optional[str]
    spatial_description: Optional[str]
    control_action: Optional[str]
    pointer_hint: Optional[Tuple[float, float]]
    bbox_norm: Optional[Tuple[float, float, float, float]]
    max_bytes: int
    quality_hint: int
    visual_mode: str
    reason: str
    round_index: int
    requester: str
    copilot_confirmed: bool
    progress_tts_short: str
    question: Optional[str] = None


@dataclass(frozen=True)
class BudgetAssessment:
    status: str
    requested_bytes: int
    available_bytes: int
    additional_bytes: int
    message: str


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValidationError(f"{name} must be a finite number")
    return result


def validate_bbox(value: Any, name: str = "bbox_norm") -> Tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValidationError(f"{name} must contain four normalized coordinates")
    coords = tuple(_number(item, name) for item in value)
    x1, y1, x2, y2 = coords
    if any(item < 0.0 or item > 1.0 for item in coords):
        raise ValidationError(f"{name} coordinates must be within [0, 1]")
    if x1 >= x2 or y1 >= y2:
        raise ValidationError(f"{name} must have positive width and height")
    return coords  # type: ignore[return-value]


def validate_pointer_hint(value: Any) -> Optional[Tuple[float, float]]:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValidationError("pointer_hint must be null or [x, y]")
    x, y = (_number(value[0], "pointer_hint"), _number(value[1], "pointer_hint"))
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise ValidationError("pointer_hint coordinates must be within [0, 1]")
    return (x, y)


def _reject_extra_fields(payload: Mapping[str, Any], allowed: set[str], name: str) -> None:
    extra = set(payload) - allowed
    if extra:
        raise ValidationError(f"{name} contains unsupported fields: {', '.join(sorted(map(str, extra)))}")


def validate_voice_transcript(payload: Mapping[str, Any], expected_session_id: Optional[str] = None) -> dict:
    if not isinstance(payload, Mapping) or payload.get("type") != "VoiceTranscript":
        raise ValidationError("type must be VoiceTranscript")
    _reject_extra_fields(payload, {"type", "session_id", "is_final", "text", "raw_asr_text", "confidence", "hotword_corrected", "audio_duration_ms", "asr_latency_ms", "user_edited", "pointer_hint", "intent_type", "input_source"}, "VoiceTranscript")
    required = ("session_id", "is_final", "text", "confidence", "hotword_corrected", "audio_duration_ms", "user_edited", "pointer_hint")
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValidationError("missing VoiceTranscript fields: " + ", ".join(missing))
    session_id = payload["session_id"]
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValidationError("session_id must be a non-empty string")
    if expected_session_id is not None and session_id != expected_session_id:
        raise ValidationError("VoiceTranscript session_id does not match SessionInit")
    if not isinstance(payload["is_final"], bool) or not payload["is_final"]:
        raise ValidationError("only final VoiceTranscript payloads can be planned")
    if not isinstance(payload["text"], str) or not payload["text"].strip():
        raise ValidationError("text must be a non-empty string")
    confidence = None if payload["confidence"] is None else _number(payload["confidence"], "confidence")
    if confidence is not None and not 0.0 <= confidence <= 1.0:
        raise ValidationError("confidence must be within [0, 1]")
    if not isinstance(payload["hotword_corrected"], bool):
        raise ValidationError("hotword_corrected must be boolean")
    duration = payload["audio_duration_ms"]
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0:
        raise ValidationError("audio_duration_ms must be a non-negative integer")
    if not isinstance(payload["user_edited"], bool):
        raise ValidationError("user_edited must be boolean")
    if "raw_asr_text" in payload and payload["raw_asr_text"] is not None and not isinstance(payload["raw_asr_text"], str):
        raise ValidationError("raw_asr_text must be a string or null")
    if "asr_latency_ms" in payload:
        latency = payload["asr_latency_ms"]
        if latency is not None and (isinstance(latency, bool) or not isinstance(latency, int) or latency < 0):
            raise ValidationError("asr_latency_ms must be a non-negative integer or null")
    intent_type = payload.get("intent_type", "visual_qa")
    if intent_type not in ("visual_qa", "spatial_copilot", "system_control", "unknown"):
        raise ValidationError("intent_type must be visual_qa, spatial_copilot, system_control or unknown")
    return {
        "session_id": session_id,
        "text": payload["text"].strip(),
        "confidence": confidence,
        "pointer_hint": validate_pointer_hint(payload["pointer_hint"]),
        "user_edited": payload["user_edited"],
        "intent_type": intent_type,
    }


def _validate_visual_container(value: Any, name: str, *, required: bool, allowed_fields: Optional[set[str]] = None, allow_zero_bytes: bool = False) -> Optional[dict]:
    if value is None and not required:
        return None
    if not isinstance(value, Mapping):
        raise ValidationError(f"{name} must be an object")
    if allowed_fields is not None:
        _reject_extra_fields(value, allowed_fields, name)
    for key in ("format", "data_base64"):
        if not isinstance(value.get(key), str) or not value[key]:
            raise ValidationError(f"{name}.{key} must be a non-empty string")
    if value["format"].lower() not in ("jpeg", "jpg", "png", "webp"):
        raise ValidationError(f"{name}.format is unsupported")
    for key in ("encoded_bytes", "meta_bytes"):
        if key in value and (isinstance(value[key], bool) or not isinstance(value[key], int) or value[key] < 0):
            raise ValidationError(f"{name}.{key} must be a non-negative integer")
    data = value["data_base64"]
    try:
        decoded = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError(f"{name}.data_base64 is malformed") from exc
    if not decoded:
        raise ValidationError(f"{name}.data_base64 must not be empty")
    if "encoded_bytes" in value and len(decoded) != value["encoded_bytes"]:
        # Gateway cache hits carry encoded_bytes=0 (zero visual bytes charged)
        # while data_base64 is the reused image payload.
        if not (allow_zero_bytes and value["encoded_bytes"] == 0):
            raise ValidationError(f"{name}.encoded_bytes does not match decoded data")
    # Return only the thumbnail fields the decision-side locator is allowed to see.
    return {key: value[key] for key in ("format", "data_base64", "encoded_bytes", "meta_bytes") if key in value}


def validate_session_init(payload: Mapping[str, Any]) -> dict:
    if not isinstance(payload, Mapping) or payload.get("type") != "SessionInit":
        raise ValidationError("type must be SessionInit")
    _reject_extra_fields(payload, {"type", "session_id", "scene_type", "control_mode", "budget_bytes", "used_bytes", "remaining_bytes", "aspect_ratio", "thumbnail", "traditional_baseline_10kb", "hotspots"}, "SessionInit")
    for key in ("session_id", "control_mode", "budget_bytes", "used_bytes", "remaining_bytes"):
        if key not in payload:
            raise ValidationError(f"missing SessionInit field: {key}")
    if not isinstance(payload["session_id"], str) or not payload["session_id"].strip():
        raise ValidationError("session_id must be a non-empty string")
    mode = payload["control_mode"]
    if mode not in ("autonomous", "copilot", "manual"):
        raise ValidationError("control_mode must be autonomous, copilot, or manual")
    values = []
    for key in ("budget_bytes", "used_bytes", "remaining_bytes"):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValidationError(f"{key} must be a non-negative integer")
        values.append(value)
    budget, used, remaining = values
    if used + remaining != budget:
        raise ValidationError("SessionInit budget_bytes must equal used_bytes + remaining_bytes")
    thumbnail = _validate_visual_container(payload.get("thumbnail"), "thumbnail", required=True, allowed_fields={"format", "data_base64", "encoded_bytes", "meta_bytes"})
    # Deliberately select only these fields. traditional_baseline_10kb is never accessed.
    return {"session_id": payload["session_id"], "control_mode": mode, "budget_bytes": budget, "used_bytes": used, "remaining_bytes": remaining, "thumbnail": thumbnail}


def validate_region_packet(payload: Mapping[str, Any], session_id: str) -> dict:
    if not isinstance(payload, Mapping) or payload.get("type") != "RegionPacket":
        raise ValidationError("type must be RegionPacket")
    _reject_extra_fields(payload, {"type", "session_id", "round_index", "accepted", "reject_reason", "cache_hit", "bbox_norm", "crop", "used_bytes", "remaining_bytes", "suggested_topup_bytes"}, "RegionPacket")
    for key in ("reject_reason",):
        if key in payload and payload[key] is not None and not isinstance(payload[key], str):
            raise ValidationError(f"RegionPacket {key} must be a string or null")
    if not payload["accepted"] and payload.get("crop") is not None:
        raise ValidationError("rejected RegionPacket must not contain crop")
    if payload.get("session_id") != session_id:
        raise ValidationError("RegionPacket session_id does not match SessionInit")
    if "round_index" not in payload or isinstance(payload["round_index"], bool) or not isinstance(payload["round_index"], int) or payload["round_index"] < 1:
        raise ValidationError("RegionPacket round_index must be a positive integer")
    if not isinstance(payload.get("accepted"), bool):
        raise ValidationError("RegionPacket accepted must be boolean")
    if "cache_hit" in payload and not isinstance(payload["cache_hit"], bool):
        raise ValidationError("RegionPacket cache_hit must be boolean")
    bbox = None
    crop = None
    if payload["accepted"]:
        bbox = validate_bbox(payload.get("bbox_norm"))
        crop_value = payload.get("crop")
        crop = _validate_visual_container(crop_value, "RegionPacket.crop", required=True, allowed_fields={"format", "visual_mode", "data_base64", "encoded_bytes", "meta_bytes"}, allow_zero_bytes=payload.get("cache_hit") is True)
        if "visual_mode" in crop_value and not isinstance(crop_value["visual_mode"], str):
            raise ValidationError("RegionPacket.crop.visual_mode must be a string")
    for key in ("used_bytes", "remaining_bytes"):
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValidationError(f"RegionPacket {key} must be a non-negative integer")
    result = {"round_index": payload["round_index"], "accepted": payload["accepted"], "cache_hit": payload.get("cache_hit", False), "used_bytes": payload["used_bytes"], "remaining_bytes": payload["remaining_bytes"], "reject_reason": payload.get("reject_reason")}
    if payload["accepted"]:
        result.update({"bbox_norm": list(bbox), "crop": crop})
    return result
