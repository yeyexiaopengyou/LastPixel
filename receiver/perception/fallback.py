"""Deterministic no-model fallback: report no visual claim, preserve safe geometry."""
from __future__ import annotations

from .schemas import PerceptionRequest, PerceptionResult


def deterministic_fallback(request: PerceptionRequest, *, reason: str = "模型不可用，无法从视觉数据确认答案") -> PerceptionResult:
    return PerceptionResult(
        status="insufficient_evidence",
        target=request.target_hint,
        bbox_norm=None,
        answer_candidate=None,
        confidence=0.0,
        evidence_text=reason,
        ambiguities=(reason,),
        needs_refinement=False,
        fallback_used=True,
    )
