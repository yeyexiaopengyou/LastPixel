"""Explicit adapter from public decision inputs to internal Perception models.

DecisionEngine delegates perception only when a PerceptionEngine is injected.
This module owns both contract-to-perception and perception-to-FinalReveal maps;
PerceptionResult is never returned as public JSON.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol

from .models import DecisionPlan, ValidationError, validate_region_packet, validate_session_init


class PerceptionProtocol(Protocol):
    def perceive(self, request: Any) -> Any: ...


class PerceptionAdapter:
    def __init__(self, perception: PerceptionProtocol):
        self.perception = perception

    @staticmethod
    def _models():
        # Relative imports work both as receiver.* and as namespace packages.
        from ..perception.schemas import PerceptionRequest
        from ..perception.input_validation import validate_region_packet as validate_visual_packet, validate_thumbnail
        return PerceptionRequest, validate_visual_packet, validate_thumbnail

    def request(self, session_init: Mapping[str, Any], plan: DecisionPlan, region_packet: Optional[Mapping[str, Any]] = None):
        session = validate_session_init(session_init)
        PerceptionRequest, validate_visual_packet, validate_thumbnail = self._models()
        if region_packet is not None:
            packet = validate_region_packet(region_packet, session["session_id"])
            if not packet["accepted"]:
                raise ValidationError("rejected RegionPacket is state-only and cannot be perceived")
            visual = validate_visual_packet(region_packet)
        else:
            visual = validate_thumbnail(session["thumbnail"])
        question = plan.target_text
        if plan.attribute:
            question += f" 的{plan.attribute}"
        return PerceptionRequest(question=plan.question or question, visual=visual, target_hint=plan.target_text, requested_attribute=plan.attribute)

    def perceive(self, session_init: Mapping[str, Any], plan: DecisionPlan, region_packet: Optional[Mapping[str, Any]] = None):
        return self.perception.perceive(self.request(session_init, plan, region_packet))

    @staticmethod
    def to_final_reveal(session_init: Mapping[str, Any], result: Any, *, used_bytes: int, remaining_bytes: int, request_count: int = 0, total_latency_ms: int = 0) -> Optional[dict]:
        from ..perception.reveal import final_reveal_payload
        from ..perception.schemas import PerceptionResult
        if not isinstance(result, PerceptionResult):
            raise TypeError("perception result must be PerceptionResult")
        session = validate_session_init(session_init)
        return final_reveal_payload(
            result,
            session_id=session["session_id"],
            used_bytes=used_bytes,
            remaining_bytes=remaining_bytes,
            request_count=request_count,
            total_latency_ms=total_latency_ms,
        )

    @staticmethod
    def refine_from_result(session_init: Mapping[str, Any], plan: DecisionPlan, result: Any, *, used_bytes: int, remaining_bytes: int, request_count: int = 0, total_latency_ms: int = 0) -> dict:
        """Return the public FinalReveal on completion, otherwise None to continue planning."""
        if result.needs_refinement and remaining_bytes > 0:
            return None
        return PerceptionAdapter.to_final_reveal(session_init, result, used_bytes=used_bytes, remaining_bytes=remaining_bytes, request_count=request_count, total_latency_ms=total_latency_ms)


def _mime(fmt: str) -> str:
    return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[fmt.lower()]
