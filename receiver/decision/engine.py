"""Deterministic Decision Engine orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Optional, Protocol

from .budget_policy import BudgetPolicy
from .intent_router import control_action, parse_spatial_description, parse_target_attribute, route_intent
from .models import DecisionIntent, DecisionPlan, ValidationError, validate_bbox, validate_region_packet, validate_session_init, validate_voice_transcript
from .request_builder import RegionRequestBuilder, validate_region_request
from .spatial_planner import CandidateLocator, RegionMemory, SpatialPlanner
from .perception_adapter import PerceptionAdapter, PerceptionProtocol


class DecisionStatus(str, Enum):
    REQUEST_READY = "request_ready"
    COPILOT_CONFIRMATION_REQUIRED = "copilot_confirmation_required"
    CLARIFICATION_REQUIRED = "clarification_required"
    ADDITIONAL_BUDGET_REQUIRED = "additional_budget_required"
    BUDGET_EXHAUSTED = "budget_exhausted"
    SYSTEM_CONTROL = "system_control"
    INVALID_INPUT = "invalid_input"
    NO_SAFE_REGION = "no_safe_region"
    PERCEPTION_RESULT_READY = "perception_result_ready"
    FINAL_REVEAL_READY = "final_reveal_ready"
    PERCEPTION_UNAVAILABLE = "perception_unavailable"
    INTEGRATION_ERROR = "integration_error"
    MAX_ROUNDS_REACHED = "max_rounds_reached"
    GATEWAY_UNAVAILABLE = "gateway_unavailable"
    ABORTED = "aborted"
    NO_NEW_EVIDENCE = "no_new_evidence"


@dataclass(frozen=True)
class DecisionOutcome:
    status: DecisionStatus
    intent: Optional[DecisionIntent]
    region_request: Optional[dict]
    message: str
    control_action: Optional[str] = None
    additional_budget_bytes: int = 0
    internal_plan: Optional[DecisionPlan] = None
    refinement_required: bool = False
    final_reveal: Optional[dict] = None
    perception_result: Optional[Any] = None
    clarification_question: Optional[str] = None
    clarification_candidates: tuple[dict, ...] = ()


class HistoryProvider(Protocol):
    def last_packet(self, session_id: str) -> Optional[Mapping[str, Any]]: ...


class DecisionEngine:
    """Orchestrate deterministic routing, region planning, and byte budgeting.

    Inject locator/memory/history/policy/builder implementations; this package
    has no vendor client and never opens image or sender paths.
    """

    def __init__(self, memory: Optional[RegionMemory] = None, locator: Optional[CandidateLocator] = None, history: Optional[HistoryProvider] = None, budget_policy: Optional[BudgetPolicy] = None, request_builder: Optional[RegionRequestBuilder] = None, perception: Optional[PerceptionProtocol] = None):
        self.planner = SpatialPlanner(memory=memory, locator=locator)
        self.history = history
        self.budget_policy = budget_policy or BudgetPolicy()
        self.request_builder = request_builder or RegionRequestBuilder()
        self.perception = PerceptionAdapter(perception) if perception is not None else None

    def plan(self, session_init: Mapping[str, Any], voice_transcript: Mapping[str, Any], region_packet: Optional[Mapping[str, Any]] = None, manual_bbox: Optional[list[float]] = None, copilot_confirmed: bool = False, copilot_candidate: Optional[Mapping[str, Any]] = None) -> DecisionOutcome:
        try:
            session = validate_session_init(session_init)
            transcript = validate_voice_transcript(voice_transcript, session["session_id"])
            packet = validate_region_packet(region_packet, session["session_id"]) if region_packet is not None else None
            if packet is not None:
                # Gateway packet ledger is authoritative for subsequent decisions.
                session = {**session, "used_bytes": packet["used_bytes"], "remaining_bytes": packet["remaining_bytes"]}
                if session["used_bytes"] + session["remaining_bytes"] != session["budget_bytes"]:
                    raise ValidationError("RegionPacket ledger does not match SessionInit budget")
        except ValidationError as exc:
            return DecisionOutcome(DecisionStatus.INVALID_INPUT, None, None, str(exc))

        if manual_bbox is not None and session["control_mode"] != "manual":
            return DecisionOutcome(DecisionStatus.INVALID_INPUT, None, None, "manual_bbox 仅允许用于 manual 控制模式。")
        if copilot_candidate is not None and session["control_mode"] != "copilot":
            return DecisionOutcome(DecisionStatus.INVALID_INPUT, None, None, "copilot_candidate 仅允许用于 copilot 控制模式。")

        text = transcript["text"]
        intent = route_intent(text)
        if packet is not None and not packet["accepted"]:
            # Rejected packets update round/budget state only; never enter Perception.
            region_packet = None
        if intent is DecisionIntent.SYSTEM_CONTROL:
            action = control_action(text)
            if action in ("stop", "continue", "add_budget", "switch_autonomous", "switch_copilot", "switch_manual"):
                return DecisionOutcome(DecisionStatus.SYSTEM_CONTROL, intent, None, "已识别系统控制指令", control_action=action)
            return DecisionOutcome(DecisionStatus.CLARIFICATION_REQUIRED, intent, None, "请说明要执行的系统控制操作。")

        mode = session["control_mode"]
        round_index = packet["round_index"] + 1 if packet else 1
        last_packet = packet
        if self.history is not None:
            try:
                last_packet = self.history.last_packet(session["session_id"]) or last_packet
            except Exception:
                # History is optional; a failing injected provider must not fabricate a region.
                pass
        target, attribute = parse_target_attribute(text)
        spatial = parse_spatial_description(text)
        pointer = transcript["pointer_hint"]

        candidate = None
        if copilot_candidate is not None:
            try:
                candidate = validate_region_request(copilot_candidate)
            except (TypeError, ValueError) as exc:
                return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, f"Copilot 候选请求非法：{exc}")
            if candidate["session_id"] != session["session_id"]:
                return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, "Copilot 候选请求 session_id 不匹配。")
            if candidate["requester"] != "copilot":
                return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, "Copilot 候选请求 requester 必须为 copilot。")

        if candidate is not None:
            bbox = validate_bbox(candidate["bbox_norm"])
            cand_round = candidate["round_index"]
            if not copilot_confirmed:
                plan = DecisionPlan(
                    intent, target, attribute, spatial, None, pointer, bbox,
                    candidate["max_bytes"], candidate["quality_hint"], candidate["visual_mode"],
                    candidate["reason"], cand_round, "copilot", False, candidate["progress_tts_short"], question=text,
                )
                return DecisionOutcome(
                    DecisionStatus.COPILOT_CONFIRMATION_REQUIRED, intent, candidate,
                    "候选区域尚未确认，请确认后发送。", internal_plan=plan,
                )
            assessment = self.budget_policy.assess(
                session["remaining_bytes"], cand_round, requested_bytes=candidate["max_bytes"],
            )
            if assessment.status == "budget_exhausted":
                return DecisionOutcome(DecisionStatus.BUDGET_EXHAUSTED, intent, None, assessment.message,
                                       additional_budget_bytes=assessment.additional_bytes)
            if assessment.status == "clarify_or_add_budget":
                return DecisionOutcome(DecisionStatus.ADDITIONAL_BUDGET_REQUIRED, intent, None, assessment.message,
                                       additional_budget_bytes=assessment.additional_bytes)
            plan = DecisionPlan(
                intent, target, attribute, spatial, None, pointer, bbox,
                assessment.requested_bytes, candidate["quality_hint"], candidate["visual_mode"],
                (candidate["reason"] + "（用户已确认）")[:160], cand_round, "copilot", True,
                candidate["progress_tts_short"] or "正在识别局部读数", question=text,
            )
        else:
            resolution = None
            if mode == "manual":
                if manual_bbox is None:
                    return DecisionOutcome(DecisionStatus.CLARIFICATION_REQUIRED, intent, None, "手动模式需要提供用户框选区域。")
                try:
                    bbox = validate_bbox(manual_bbox)
                except ValidationError as exc:
                    return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, str(exc))
                reason = "使用用户手动框选区域"
                remembered = False
            else:
                bbox, remembered, reason, resolution = self.planner.plan(session["session_id"], target, attribute, spatial, pointer, session["thumbnail"], round_index, last_packet, source_text=text)
            if isinstance(resolution, Mapping) and resolution.get("rule") in {"ambiguous_pointer", "ambiguous_adjacent", "ambiguous_label"}:
                question = resolution.get("clarification_question") or "你指的是哪个目标？"
                candidates = tuple(
                    dict(candidate_item) for candidate_item in (resolution.get("candidates") or ()) if isinstance(candidate_item, Mapping)
                )
                return DecisionOutcome(
                    DecisionStatus.CLARIFICATION_REQUIRED, intent, None, str(question),
                    clarification_question=str(question), clarification_candidates=candidates,
                )
            if bbox is None:
                return DecisionOutcome(DecisionStatus.NO_SAFE_REGION, intent, None, "当前信息不足以安全确定请求区域，请补充目标位置或进行画布点击。")

            assessment = self.budget_policy.assess(session["remaining_bytes"], round_index)
            if assessment.status == "budget_exhausted":
                return DecisionOutcome(DecisionStatus.BUDGET_EXHAUSTED, intent, None, assessment.message, additional_budget_bytes=assessment.additional_bytes)
            if assessment.status == "clarify_or_add_budget":
                return DecisionOutcome(DecisionStatus.ADDITIONAL_BUDGET_REQUIRED, intent, None, assessment.message, additional_budget_bytes=assessment.additional_bytes)

            confirmed = mode != "copilot" or copilot_confirmed
            requester = mode
            visual_mode = "color"
            refinement = bool(packet and packet.get("accepted"))
            quality = self.budget_policy.quality_for(assessment.requested_bytes, refinement=refinement)
            reason = (reason + ("；历史记忆提示区域可复用" if remembered else ""))[:160]
            short = "正在复核局部区域" if refinement else "正在定位目标区域"
            plan = DecisionPlan(intent, target, attribute, spatial, None, pointer, bbox, assessment.requested_bytes, quality, visual_mode, reason, round_index, requester, confirmed, short, question=text)
            if mode == "copilot" and not confirmed:
                try:
                    proposed = self.request_builder.build(session["session_id"], plan)
                except (ValueError, ValidationError) as exc:
                    return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, f"无法生成合法 RegionRequest：{exc}", internal_plan=plan)
                return DecisionOutcome(
                    DecisionStatus.COPILOT_CONFIRMATION_REQUIRED, intent, proposed,
                    "已准备候选区域，请确认后发送。", internal_plan=plan,
                )

        try:
            request = self.request_builder.build(session["session_id"], plan)
        except (ValueError, ValidationError) as exc:
            return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, f"无法生成合法 RegionRequest：{exc}", internal_plan=plan)
        if self.perception is not None and region_packet is not None and packet is not None and packet["accepted"]:
            try:
                result = self.perception.perceive(session_init, plan, region_packet)
                final_reveal = self.perception.refine_from_result(session_init, plan, result, used_bytes=packet["used_bytes"], remaining_bytes=packet["remaining_bytes"], request_count=packet["round_index"], total_latency_ms=0)
                if final_reveal is not None:
                    return DecisionOutcome(DecisionStatus.FINAL_REVEAL_READY, intent, None, "Perception 已完成并转换为公共 FinalReveal。", internal_plan=plan, final_reveal=final_reveal, perception_result=result)
                return DecisionOutcome(DecisionStatus.PERCEPTION_RESULT_READY, intent, request, "Perception 需要进一步局部细化。", internal_plan=plan, refinement_required=True, perception_result=result)
            except ValidationError as exc:
                return DecisionOutcome(DecisionStatus.INVALID_INPUT, intent, None, f"Perception 输入非法：{exc}", internal_plan=plan)
            except (ConnectionError, TimeoutError, RuntimeError) as exc:
                return DecisionOutcome(DecisionStatus.PERCEPTION_UNAVAILABLE, intent, request, f"Perception 暂不可用：{exc}", internal_plan=plan)
            except Exception as exc:
                return DecisionOutcome(DecisionStatus.INTEGRATION_ERROR, intent, None, f"Perception 集成失败：{exc}", internal_plan=plan)
        status = DecisionStatus.REQUEST_READY
        return DecisionOutcome(status, intent, request, "可提交网关的 RegionRequest 已生成。", internal_plan=plan)
