"""V1 projection and per-session offline exploration without model claims."""
from receiver.decision import DecisionEngine, DecisionStatus, SessionExplorer, SessionManagerRequester
from receiver.decision.intent_router import is_attribute_followup
from receiver.memory.memory_engine import MemoryEngine
from receiver.perception import PerceptionEngine
from .schemas import RegionRequest, RevealRequest


def decision_input(init):
    return init.model_dump(exclude={"hotspots", "traditional_baseline_10kb"})


async def explore_upload(manager, sid, transcript):
    rec = manager.get_session(sid)
    if rec.explorer is None:
        memory = MemoryEngine()
        rec.explorer = SessionExplorer(decision=DecisionEngine(memory=memory), memory=memory,
                                        perception=PerceptionEngine(), max_rounds=2)
    question = (transcript.text, transcript.pointer_hint)
    repeat = transcript.text.strip().rstrip("。？?") in ("再说一遍", "刚才的读数是多少", "复述上一答案")
    same_focus = rec.pending_question and transcript.pointer_hint in (None, rec.pending_question[1])
    if repeat and not (rec.pending_answer and same_focus):
        return [], {"type": "Clarification", "status": DecisionStatus.CLARIFICATION_REQUIRED.value,
                    "message": "该位置没有可复述的答案，请明确要查询的内容。", "candidates": []}
    if rec.pending_answer and same_focus and (
            repeat or transcript.text == rec.pending_question[0] or is_attribute_followup(transcript.text)):
        rec.explorer.memory.remember_transcript(transcript.model_dump())
        if not repeat and transcript.text != rec.pending_question[0]:
            budget = rec.budget_ledger.snapshot()
            result = rec.explorer.recheck_attribute(sid, transcript.text)
            if not result or result.status != "answered" or not result.answer_candidate or not result.bbox_norm:
                # Consume the old hint so a fresh click can retry even at the same coordinates.
                rec.pending_question = (rec.pending_question[0], None)
                return [], {"type": "Clarification", "status": DecisionStatus.CLARIFICATION_REQUIRED.value,
                            "message": "已有切片证据不足，新增 0 B。需重新取图并按图像和元数据扣费，"
                                       f"最多消耗剩余 {budget.remaining_bytes} B。请重新点击目标并明确提问。",
                            "candidates": []}
            reveal = rec.explorer.memory.make_final_reveal_from_perception(
                session_id=sid, result=result, used_bytes=budget.used_bytes,
                remaining_bytes=budget.remaining_bytes, request_count=len(rec.steps))
            rec.pending_answer = RevealRequest.model_validate(reveal)
            rec.pending_question = (transcript.text, rec.pending_question[1])
        return [], {"type": "TurnAnswer", "decision_status": DecisionStatus.FINAL_REVEAL_READY.value,
                    "memory_hit": True,
                    **rec.pending_answer.model_dump()}
    rec.pending_answer = rec.pending_question = None
    start = len(rec.steps)
    if rec.requester is None:
        rec.requester = SessionManagerRequester(manager, sid, RegionRequest)
    session = decision_input(rec.init_payload)
    budget = rec.budget_ledger.snapshot()
    session.update(used_bytes=budget.used_bytes, remaining_bytes=budget.remaining_bytes)
    outcome = await rec.explorer.run_async(session, transcript.model_dump(), rec.requester)
    if outcome.status == DecisionStatus.INVALID_INPUT:
        raise ValueError("Invalid exploration input")
    packets = [p.model_dump() for p in rec.steps[start:]]
    result = outcome.final_reveal
    if outcome.status in (DecisionStatus.CLARIFICATION_REQUIRED, DecisionStatus.SYSTEM_CONTROL,
                          DecisionStatus.NO_SAFE_REGION, DecisionStatus.ADDITIONAL_BUDGET_REQUIRED):
        return packets, {"type": "Clarification", "status": outcome.status.value,
                         "message": outcome.clarification_question or outcome.outcome.message,
                         "candidates": outcome.clarification_candidates}
    if result and result["status"] == "answered" and not result["abstained"] and result.get("evidence_bbox_norm"):
        rec.pending_question = question
        rec.pending_answer = RevealRequest.model_validate(result)
        return packets, {"type": "TurnAnswer", "memory_hit": False, "decision_status": outcome.status.value,
                         **rec.pending_answer.model_dump()}
    reason = (result or {}).get("answer_text") or "证据不足，无法确认读数。"
    return packets, RevealRequest(status="abstained", abstained=True, abstention_reason=reason,
                                  answer_text=reason)
