"""Public RegionRequest builder constrained to docs/INTERFACES.md fields."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from .models import DecisionPlan, validate_bbox


class RegionRequestBuilder:
    def build(self, session_id: str, plan: DecisionPlan) -> dict:
        if plan.bbox_norm is None:
            raise ValueError("a valid bbox_norm is required to build RegionRequest")
        bbox = validate_bbox(plan.bbox_norm)
        return {
            "type": "RegionRequest",
            "session_id": session_id,
            "round_index": plan.round_index,
            "requester": plan.requester,
            "bbox_norm": list(bbox),
            "max_bytes": plan.max_bytes,
            "quality_hint": plan.quality_hint,
            "visual_mode": plan.visual_mode,
            "reason": plan.reason,
            "copilot_confirmed": plan.copilot_confirmed,
            "progress_tts_short": plan.progress_tts_short,
        }


def validate_region_request(payload: Mapping[str, Any]) -> dict:
    expected = ("type", "session_id", "round_index", "requester", "bbox_norm", "max_bytes", "quality_hint", "visual_mode", "reason", "copilot_confirmed", "progress_tts_short")
    if not isinstance(payload, Mapping) or payload.get("type") != "RegionRequest":
        raise ValueError("type must be RegionRequest")
    extra = set(payload) - set(expected)
    if extra:
        raise ValueError("unsupported RegionRequest fields: " + ", ".join(sorted(map(str, extra))))
    missing = [key for key in expected if key not in payload]
    if missing:
        raise ValueError("missing RegionRequest fields: " + ", ".join(missing))
    validate_bbox(payload["bbox_norm"])
    if not isinstance(payload["session_id"], str) or not payload["session_id"]:
        raise ValueError("session_id must be a non-empty string")
    if isinstance(payload["round_index"], bool) or not isinstance(payload["round_index"], int) or payload["round_index"] < 1:
        raise ValueError("round_index must be a positive integer")
    if payload["requester"] not in ("autonomous", "copilot", "manual"):
        raise ValueError("requester must match a supported control mode")
    for key in ("max_bytes", "quality_hint"):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{key} must be a positive integer")
    if not isinstance(payload["visual_mode"], str) or not payload["visual_mode"]:
        raise ValueError("visual_mode must be a non-empty string")
    if not isinstance(payload["reason"], str) or not payload["reason"]:
        raise ValueError("reason must be a non-empty string")
    if not isinstance(payload["copilot_confirmed"], bool):
        raise ValueError("copilot_confirmed must be boolean")
    if not isinstance(payload["progress_tts_short"], str):
        raise ValueError("progress_tts_short must be a string")
    # The validator returns the contract field allowlist in contract order.
    return {key: payload[key] for key in expected}
