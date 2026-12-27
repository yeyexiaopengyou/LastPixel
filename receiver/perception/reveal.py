"""Single source of truth for mapping an internal PerceptionResult to FinalReveal.

Only the public FinalReveal fields are emitted. ``answered`` carries a confirmed
answer plus verified evidence; every other internal outcome is mapped to the
honest-abstention shape (``status="abstained"``, ``abstained=true``) that the
frontend banner and the gateway ``RevealStatus`` already understand.
"""
from __future__ import annotations

from typing import Any

from .schemas import PerceptionResult

ANSWERED = "answered"
ABSTAINED = "abstained"

_ABSTENTION_MESSAGES = {
    "needs_refinement": "当前视觉证据还不足以确认答案，需要更清晰的局部图像。",
    "ambiguity": "画面信息存在歧义，无法可靠确认答案，系统拒绝猜测。",
    "insufficient_evidence": "当前视觉证据不足，无法可靠确认答案，系统拒绝猜测。",
}
_DEFAULT_ABSTENTION = "当前视觉证据不足，无法可靠确认答案，系统拒绝猜测。"


def abstention_message(status: str) -> str:
    """User-facing refusal text; internal diagnostics never leak into it."""
    return _ABSTENTION_MESSAGES.get(status, _DEFAULT_ABSTENTION)


_SPEECH_STATE = {ANSWERED: "已回答", ABSTAINED: "诚实拒答"}


def spoken_script(answer_text: str, status: str, used_bytes: int, remaining_bytes: int) -> str:
    """Final narration: conclusion (or refusal) first, then budget usage."""
    answer = (answer_text or "").strip()
    if status == ABSTAINED:
        return f"{answer}本次已用{used_bytes}字节，剩余{remaining_bytes}字节。"
    state = _SPEECH_STATE.get(status, status)
    return f"{answer}。当前状态：{state}。已用{used_bytes}字节，剩余{remaining_bytes}字节。"


def _check_metrics(used_bytes: int, remaining_bytes: int, request_count: int, total_latency_ms: int) -> None:
    for name, value in (
        ("used_bytes", used_bytes),
        ("remaining_bytes", remaining_bytes),
        ("request_count", request_count),
        ("total_latency_ms", total_latency_ms),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")


def final_reveal_payload(
    result: PerceptionResult,
    *,
    session_id: str,
    used_bytes: int,
    remaining_bytes: int,
    request_count: int = 0,
    total_latency_ms: int = 0,
    audio_base64: str | None = None,
    ttfa_ms: int | None = None,
) -> dict[str, Any]:
    """Map a PerceptionResult to the exact public FinalReveal shape.

    answered  : confirmed answer + verified evidence box, abstained=false
    abstained : refusal text, no evidence box (never guess), abstained=true
    """
    if not isinstance(result, PerceptionResult):
        raise TypeError("result must be PerceptionResult")
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    _check_metrics(used_bytes, remaining_bytes, request_count, total_latency_ms)
    if ttfa_ms is not None and (isinstance(ttfa_ms, bool) or not isinstance(ttfa_ms, int) or ttfa_ms < 0):
        raise ValueError("ttfa_ms must be a non-negative integer or None")
    if audio_base64 is not None and not isinstance(audio_base64, str):
        raise TypeError("audio_base64 must be a string or None")

    if result.status == ANSWERED and result.answer_candidate and result.bbox_norm is not None:
        status, abstained = ANSWERED, False
        answer = result.answer_candidate
        evidence: list[float] | None = list(result.bbox_norm)
    else:
        status, abstained = ABSTAINED, True
        answer = abstention_message(result.status)
        evidence = None

    return {
        "type": "FinalReveal",
        "session_id": session_id,
        "status": status,
        "answer_text": answer,
        "evidence_bbox_norm": evidence,
        "confidence": float(result.confidence),
        "abstained": abstained,
        "speech_output": {
            "spoken_script": spoken_script(answer, status, used_bytes, remaining_bytes),
            "audio_base64": audio_base64,
            "ttfa_ms": ttfa_ms,
        },
        "summary_metrics": {
            "total_used_bytes": used_bytes,
            "remaining_bytes": remaining_bytes,
            "request_count": request_count,
            "total_latency_ms": total_latency_ms,
        },
        # The gateway owns the value; receiver emits the contract key as null.
        "ground_truth_image_base64": None,
    }
