"""Multi-round exploration loop over Decision, Perception and Memory.

The explorer never touches sender images or the network itself: callers inject a
``request_region`` callback (gateway/HTTP adapter) that consumes a public
RegionRequest and returns a public RegionPacket. The loop then:

    Decision.plan -> RegionRequest -> [gateway] -> RegionPacket
      -> Perception.perceive -> Memory.remember_region/remember_perception
      -> answered/abstained FinalReveal or next refined RegionRequest

For gateway use prefer :meth:`SessionExplorer.run_async`; tests/CLI can use the
synchronous :meth:`run`. Both share one generator-based state machine.
"""
from __future__ import annotations

import inspect
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Optional

from ..memory.memory_engine import MemoryEngine, MemoryInputError
from ..perception.bbox_utils import bbox_iou
from ..perception.engine import PerceptionEngine
from ..perception.input_validation import VisualInputError
from .engine import DecisionEngine, DecisionOutcome, DecisionStatus
from .intent_router import parse_target_attribute
from .models import ValidationError, validate_region_packet, validate_session_init, validate_voice_transcript
from .perception_adapter import PerceptionAdapter

_TERMINAL_ABSTAIN_MESSAGES = {
    DecisionStatus.NO_SAFE_REGION: None,  # Decision's own message is user-actionable
    DecisionStatus.PERCEPTION_UNAVAILABLE: "当前无法完成视觉确认，请稍后重试。",
    DecisionStatus.INTEGRATION_ERROR: "当前无法完成视觉确认，请稍后重试。",
    DecisionStatus.GATEWAY_UNAVAILABLE: "当前无法完成视觉确认，请稍后重试。",
}


@dataclass(frozen=True)
class ExplorationOutcome:
    """Public result of one question explored over zero or more rounds."""

    outcome: DecisionOutcome
    rounds: int
    used_bytes: int
    remaining_bytes: int
    request_count: int = 0
    progress_hints: tuple[str, ...] = ()
    status_history: tuple[str, ...] = ()

    @property
    def status(self) -> DecisionStatus:
        return self.outcome.status

    @property
    def final_reveal(self) -> Optional[dict]:
        return self.outcome.final_reveal

    @property
    def additional_budget_bytes(self) -> int:
        return self.outcome.additional_budget_bytes

    @property
    def clarification_question(self) -> Optional[str]:
        return self.outcome.clarification_question

    @property
    def clarification_candidates(self) -> tuple[dict, ...]:
        return self.outcome.clarification_candidates

    @property
    def perception_result(self) -> Any:
        return self.outcome.perception_result

    @property
    def proposed_request(self) -> Optional[dict]:
        if self.outcome.status is DecisionStatus.COPILOT_CONFIRMATION_REQUIRED:
            return self.outcome.region_request
        return None


@dataclass
class _RunState:
    raw_session: Mapping[str, Any]
    raw_transcript: Mapping[str, Any]
    session: dict[str, Any]
    manual_bbox: Any
    copilot_confirmed: bool
    max_rounds: int
    on_progress: Optional[Callable[[str], Any]]
    started: float
    should_stop: Optional[Callable[[], bool]] = None
    copilot_candidate: Any = None
    rounds: int = 0
    used_bytes: int = 0
    remaining_bytes: int = 0
    request_count: int = 0
    progress: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    latest_result: Any = None
    latest_packet: Optional[Mapping[str, Any]] = None
    last_outcome: Optional[DecisionOutcome] = None
    last_plan: Any = None
    last_accepted_bbox: Optional[tuple[float, ...]] = None
    last_accepted_max_bytes: int = 0
    missed_boxes: list[tuple[float, ...]] = field(default_factory=list)
    upgraded: bool = False
    seen_regions: list[tuple[tuple[float, ...], int]] = field(default_factory=list)
    rejected_regions: list[tuple[tuple[float, ...], int]] = field(default_factory=list)


class SessionExplorer:
    """Run one voice question through the full receiver-side exploration loop."""

    def __init__(self, *, decision: DecisionEngine, memory: MemoryEngine, perception: PerceptionEngine,
                 max_rounds: int = 6) -> None:
        if not isinstance(decision, DecisionEngine):
            raise TypeError("decision must be a DecisionEngine")
        if not isinstance(memory, MemoryEngine):
            raise TypeError("memory must be a MemoryEngine")
        if not isinstance(perception, PerceptionEngine):
            raise TypeError("perception must be a PerceptionEngine")
        if getattr(decision, "perception", None) is not None:
            raise ValueError("SessionExplorer owns perception; construct DecisionEngine without perception injected")
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or not 1 <= max_rounds <= 20:
            raise ValueError("max_rounds must be an integer within [1, 20]")
        self.decision = decision
        self.memory = memory
        self.perception = perception
        self.max_rounds = max_rounds
        self._adapter = PerceptionAdapter(perception)
        self._answered_request = None
        self._copilot_seen: dict[str, list[tuple[tuple[float, ...], int]]] = {}

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, env_file: Any = None,
                 verify: bool = True, max_rounds: int = 6) -> "SessionExplorer":
        """Build a complete explorer with real VLM/OCR clients from ``.env``."""
        from ..perception.bootstrap import build_perception_engine
        from ..perception.locator import ThumbnailVLMLocator

        perception = build_perception_engine(env, env_file=env_file, verify=verify)
        memory = MemoryEngine()
        locator = ThumbnailVLMLocator(perception)
        decision = DecisionEngine(memory=memory, locator=locator)
        return cls(decision=decision, memory=memory, perception=perception, max_rounds=max_rounds)

    # ------------------------------------------------------------------ public
    def run(self, session_init: Mapping[str, Any], voice_transcript: Mapping[str, Any],
            request_region: Callable[[dict], Mapping[str, Any]], *, manual_bbox: Any = None,
            copilot_confirmed: bool = False, max_rounds: Optional[int] = None,
            on_progress: Optional[Callable[[str], Any]] = None,
            reset_memory: bool = False, should_stop: Optional[Callable[[], bool]] = None,
            copilot_candidate: Optional[Mapping[str, Any]] = None) -> ExplorationOutcome:
        """Synchronous loop; ``request_region`` must return a RegionPacket mapping."""
        requester = _as_callable(request_region)
        state = self._prepare_state(session_init, voice_transcript, manual_bbox=manual_bbox,
                                    copilot_confirmed=copilot_confirmed, max_rounds=max_rounds,
                                    on_progress=on_progress, reset_memory=reset_memory,
                                    should_stop=should_stop, copilot_candidate=copilot_candidate)
        if isinstance(state, ExplorationOutcome):
            return state
        generator = self._explore(state)
        try:
            request = next(generator)
            while True:
                try:
                    packet = requester(request)
                except Exception as exc:
                    generator.close()
                    return self._gateway_failure(request, state, exc)
                if inspect.isawaitable(packet):
                    generator.close()
                    raise TypeError("request_region returned an awaitable; use run_async")
                try:
                    request = generator.send(packet)
                except StopIteration as stop:
                    return self._finish(stop.value, state)
        except StopIteration as stop:
            return self._finish(stop.value, state)

    async def run_async(self, session_init: Mapping[str, Any], voice_transcript: Mapping[str, Any],
                        request_region: Callable[[dict], Any], *, manual_bbox: Any = None,
                        copilot_confirmed: bool = False, max_rounds: Optional[int] = None,
                        on_progress: Optional[Callable[[str], Any]] = None,
                        reset_memory: bool = False, should_stop: Optional[Callable[[], bool]] = None,
                        copilot_candidate: Optional[Mapping[str, Any]] = None) -> ExplorationOutcome:
        """Async loop for gateway/session-manager callers (awaits the requester)."""
        requester = _as_callable(request_region)
        state = self._prepare_state(session_init, voice_transcript, manual_bbox=manual_bbox,
                                    copilot_confirmed=copilot_confirmed, max_rounds=max_rounds,
                                    on_progress=on_progress, reset_memory=reset_memory,
                                    should_stop=should_stop, copilot_candidate=copilot_candidate)
        if isinstance(state, ExplorationOutcome):
            return state
        generator = self._explore(state)
        try:
            request = next(generator)
        except StopIteration as stop:
            return self._finish(stop.value, state)
        while True:
            try:
                packet = requester(request)
                if inspect.isawaitable(packet):
                    packet = await packet
            except Exception as exc:
                generator.close()
                return self._gateway_failure(request, state, exc)
            try:
                request = generator.send(packet)
            except StopIteration as stop:
                return self._finish(stop.value, state)

    # ------------------------------------------------------------------ state
    def _prepare_state(self, session_init: Mapping[str, Any], voice_transcript: Mapping[str, Any], *,
                       manual_bbox: Any, copilot_confirmed: bool, max_rounds: Optional[int],
                       on_progress: Optional[Callable[[str], Any]], reset_memory: bool,
                       should_stop: Optional[Callable[[], bool]] = None,
                       copilot_candidate: Optional[Mapping[str, Any]] = None) -> _RunState | ExplorationOutcome:
        rounds = self.max_rounds if max_rounds is None else max_rounds
        if isinstance(rounds, bool) or not isinstance(rounds, int) or not 1 <= rounds <= 20:
            return self._invalid("max_rounds must be an integer within [1, 20]")
        try:
            session = validate_session_init(session_init)
            validate_voice_transcript(voice_transcript, session["session_id"])
        except (TypeError, ValueError) as exc:
            return self._invalid(str(exc))
        try:
            if reset_memory or not self.memory.has_session(session["session_id"]):
                self.memory.start_session(session_init)
                self._copilot_seen.pop(session["session_id"], None)
            self.memory.remember_transcript(voice_transcript)
        except (MemoryInputError, TypeError, ValueError, AttributeError) as exc:
            return self._invalid(f"Memory 初始化失败：{exc}")
        sid = session["session_id"]
        if not copilot_confirmed:
            self._copilot_seen[sid] = []
        prior_seen = list(self._copilot_seen.get(sid, ())) if copilot_confirmed else []
        last_bbox = prior_seen[-1][0] if prior_seen else None
        last_max = prior_seen[-1][1] if prior_seen else 0
        return _RunState(
            raw_session=session_init, raw_transcript=voice_transcript, session=session,
            manual_bbox=manual_bbox, copilot_confirmed=bool(copilot_confirmed), max_rounds=rounds,
            on_progress=on_progress, should_stop=should_stop, copilot_candidate=copilot_candidate,
            started=time.perf_counter(),
            rounds=len(prior_seen),
            used_bytes=session["used_bytes"], remaining_bytes=session["remaining_bytes"],
            last_accepted_bbox=last_bbox,
            last_accepted_max_bytes=last_max,
            seen_regions=prior_seen,
        )

    @staticmethod
    def _invalid(message: str) -> ExplorationOutcome:
        return ExplorationOutcome(DecisionOutcome(DecisionStatus.INVALID_INPUT, None, None, message), 0, 0, 0)

    # --------------------------------------------------------------- generator
    def _explore(self, state: _RunState):
        outcome = self.decision.plan(
            state.raw_session, state.raw_transcript,
            manual_bbox=state.manual_bbox, copilot_confirmed=state.copilot_confirmed,
            copilot_candidate=state.copilot_candidate,
        )
        while True:
            self._record(state, outcome)
            if outcome.final_reveal is not None:
                return outcome
            if state.should_stop is not None:
                try:
                    stop = bool(state.should_stop())
                except Exception:
                    stop = False
                if stop:
                    return DecisionOutcome(DecisionStatus.ABORTED, outcome.intent, None, "用户打断，已停止探索。",
                                           internal_plan=outcome.internal_plan)
            if outcome.status is DecisionStatus.COPILOT_CONFIRMATION_REQUIRED and outcome.region_request:
                prop_bbox = tuple(outcome.region_request.get("bbox_norm") or ())
                prop_max = int(outcome.region_request.get("max_bytes") or 0)
                if state.rounds >= state.max_rounds:
                    reveal_max = (
                        self._reveal(state, state.latest_result, state.latest_packet)
                        if state.latest_result is not None and state.latest_packet is not None
                        else None
                    )
                    return self._max_rounds_outcome(state, outcome, reveal=reveal_max, result=state.latest_result)
                if state.seen_regions and any(
                    bbox_iou(box, prop_bbox) >= 0.85 and prop_max <= cap
                    for box, cap in state.seen_regions
                ):
                    final_rev = (
                        self._reveal(state, state.latest_result, state.latest_packet)
                        if state.latest_result is not None and state.latest_packet is not None
                        else self._abstain_reveal(
                            state, "该区域已完成高清核验，没有新的视觉证据，停止重复请求。"
                        )
                    )
                    return DecisionOutcome(
                        DecisionStatus.NO_NEW_EVIDENCE, outcome.intent, None,
                        "该区域已获取过且未提高清晰度，没有新的视觉证据，停止继续请求。",
                        internal_plan=outcome.internal_plan,
                        final_reveal=final_rev,
                        perception_result=state.latest_result,
                    )
            if outcome.status != DecisionStatus.REQUEST_READY or not outcome.region_request:
                return outcome
            if state.last_accepted_bbox is not None:
                requested_bbox = tuple(outcome.region_request.get("bbox_norm") or ())
                requested_max = int(outcome.region_request.get("max_bytes") or 0)
                previous = state.last_accepted_bbox
                vlm = getattr(state.latest_result, "vlm", None)
                missed = (vlm is not None and not vlm.answer and vlm.confidence < 0.5)
                # One wider look after a low-confidence miss. Do not move an
                # explicit pointer or a region the user has already confirmed.
                if (missed and not state.missed_boxes and state.session["control_mode"] == "autonomous"
                        and not state.raw_transcript.get("pointer_hint")
                        and bbox_iou(previous, requested_bbox) >= 0.75):
                    x, y, r, b = previous
                    dx, dy = r - x, b - y
                    wider = (max(0., x-dx), max(0., y-dy), min(1., r+dx), min(1., b+dy))
                    if wider != previous:
                        state.missed_boxes.append(previous)
                        reason = "上一切片未定位到目标，扩大范围核对相邻显示区"
                        plan = replace(outcome.internal_plan, bbox_norm=wider, reason=reason)
                        outcome = replace(outcome, internal_plan=plan, region_request=dict(
                            outcome.region_request, bbox_norm=list(wider), reason=reason))
                        requested_bbox = wider
                # Retry a repeated, unresolved reading once at higher fidelity.
                # The gateway remains the only authority for the actual charge.
                if (not state.upgraded and state.session["control_mode"] == "autonomous"
                        and vlm and vlm.answer and vlm.confidence >= .85
                        and bbox_iou(previous, requested_bbox) >= .75
                        and requested_max <= state.last_accepted_max_bytes):
                    target = min(max(0, state.remaining_bytes - 144), 2 * state.last_accepted_max_bytes)
                    if target >= state.last_accepted_max_bytes * 1.5:
                        # The perception result uses frame coordinates already.
                        # Keep some context around a small reading, within the prior patch.
                        if vlm.bbox_norm and not state.raw_transcript.get("pointer_hint"):
                            x, y, r, b = vlm.bbox_norm
                            dx, dy = max(.02, (r-x)*.35), max(.02, (b-y)*.5)
                            requested_bbox = (max(previous[0], x-dx), max(previous[1], y-dy),
                                              min(previous[2], r+dx), min(previous[3], b+dy))
                        reason = "同一区域识别冲突，在剩余预算内提高切片清晰度"
                        plan = replace(outcome.internal_plan, bbox_norm=requested_bbox,
                                       max_bytes=target, quality_hint=82, reason=reason)
                        outcome = replace(outcome, internal_plan=plan, region_request=dict(
                            outcome.region_request, bbox_norm=list(requested_bbox), max_bytes=target, quality_hint=82, reason=reason))
                        state.upgraded = True
                        requested_max = target
                if (any(bbox_iou(old, requested_bbox) >= 0.75 for old in state.missed_boxes)
                        or any(bbox_iou(box, requested_bbox) >= .90 and requested_max <= cap
                               for box, cap in state.seen_regions)):
                    return DecisionOutcome(
                        DecisionStatus.NO_NEW_EVIDENCE, outcome.intent, None,
                        "该区域已获取过且未提高清晰度，没有新的视觉证据，停止继续请求。",
                        internal_plan=outcome.internal_plan,
                        final_reveal=self._abstain_reveal(
                            state, "该区域已获取过且未提高清晰度，没有新的视觉证据，系统拒绝继续猜测。"
                        ),
                        perception_result=state.latest_result,
                    )
            if state.rejected_regions:
                req_bbox = tuple(outcome.region_request.get("bbox_norm") or ())
                req_cap = int(outcome.region_request.get("max_bytes") or 0)
                matching_rej = [
                    cap for box, cap in state.rejected_regions
                    if len(box) == 4 and len(req_bbox) == 4 and bbox_iou(box, req_bbox) >= 0.90
                ]
                if len(matching_rej) >= 2 or (matching_rej and req_cap >= min(matching_rej)):
                    lowest_rej = min(matching_rej)
                    shrunk = min(lowest_rej - 128, state.remaining_bytes - 144)
                    if len(matching_rej) == 1 and shrunk >= 256 and shrunk < lowest_rej:
                        q_hint = self.decision.budget_policy.quality_for(shrunk, refinement=False)
                        plan = replace(outcome.internal_plan, max_bytes=shrunk, quality_hint=q_hint)
                        outcome = replace(
                            outcome,
                            internal_plan=plan,
                            region_request=dict(outcome.region_request, max_bytes=shrunk, quality_hint=q_hint),
                        )
                    else:
                        status = (
                            DecisionStatus.BUDGET_EXHAUSTED
                            if state.remaining_bytes == 0
                            else DecisionStatus.ADDITIONAL_BUDGET_REQUIRED
                        )
                        deficit = max(256, req_cap + 144 - state.remaining_bytes)
                        msg = "上次同区域请求已被网关拒绝，剩余预算不足以重试相同选区，停止重复请求。"
                        return DecisionOutcome(
                            status, outcome.intent, None, msg,
                            additional_budget_bytes=deficit,
                            internal_plan=outcome.internal_plan,
                            final_reveal=self._abstain_reveal(state, msg),
                            perception_result=state.latest_result,
                        )
            if state.rounds >= state.max_rounds:
                return self._max_rounds_outcome(state, outcome)
            request = outcome.region_request
            state.last_outcome, state.last_plan = outcome, outcome.internal_plan
            packet = yield request
            state.rounds += 1
            try:
                safe_packet = validate_region_packet(packet, state.session["session_id"])
            except (TypeError, ValueError) as exc:
                return DecisionOutcome(DecisionStatus.INVALID_INPUT, outcome.intent, request,
                                       f"RegionPacket 非法：{exc}", internal_plan=state.last_plan)
            state.latest_packet = safe_packet
            self._record_packet(state, safe_packet)
            if safe_packet["accepted"]:
                state.last_accepted_bbox = tuple(safe_packet["bbox_norm"])
                state.last_accepted_max_bytes = int(request.get("max_bytes") or 0)
                state.seen_regions.append((state.last_accepted_bbox, state.last_accepted_max_bytes))
                if state.session.get("control_mode") == "copilot":
                    self._copilot_seen.setdefault(state.session["session_id"], []).append(
                        (state.last_accepted_bbox, state.last_accepted_max_bytes)
                    )
                try:
                    self.memory.remember_region(packet, request)
                except (MemoryInputError, TypeError, ValueError):
                    pass  # cache is advisory; never lose the answer for a memory miss
                self._emit(state, MemoryEngine.progress_prompt("正在识别局部读数"))
                try:
                    result = self._perceive(state, packet)
                except (VisualInputError, TypeError, ValueError) as exc:
                    return DecisionOutcome(DecisionStatus.INVALID_INPUT, outcome.intent, request,
                                           f"Perception 输入非法：{exc}", internal_plan=state.last_plan)
                except Exception as exc:
                    return DecisionOutcome(DecisionStatus.PERCEPTION_UNAVAILABLE, outcome.intent, request,
                                           f"Perception 暂不可用：{exc}", internal_plan=state.last_plan)
                state.latest_result = result
                try:
                    self.memory.remember_perception(
                        state.session["session_id"], result,
                        round_index=safe_packet["round_index"], frame_bbox_norm=safe_packet["bbox_norm"],
                        requested_attribute=getattr(state.last_plan, "attribute", None),
                    )
                except (MemoryInputError, TypeError, ValueError):
                    pass  # untrusted/ambiguous results are simply not remembered
                if self._stop_requested(state):
                    return DecisionOutcome(DecisionStatus.ABORTED, outcome.intent, None, "用户打断，已停止探索。",
                                           internal_plan=state.last_plan)
                reveal = self._reveal(state, result, safe_packet)
                if result.status == "answered":
                    return DecisionOutcome(DecisionStatus.FINAL_REVEAL_READY, outcome.intent, None,
                                           "Perception 已完成并转换为公共 FinalReveal。",
                                           internal_plan=state.last_plan, final_reveal=reveal,
                                           perception_result=result)
                if result.status != "needs_refinement":
                    return DecisionOutcome(DecisionStatus.FINAL_REVEAL_READY, outcome.intent, None,
                                           "Perception 已完成并转换为公共 FinalReveal。",
                                           internal_plan=state.last_plan, final_reveal=reveal,
                                           perception_result=result)
                if state.rounds >= state.max_rounds:
                    return self._max_rounds_outcome(state, outcome, reveal=reveal, result=result)
                outcome = self.decision.plan(
                    state.raw_session, state.raw_transcript, region_packet=packet,
                    manual_bbox=state.manual_bbox, copilot_confirmed=False,
                )
            else:
                rej_bbox = tuple(request.get("bbox_norm") or ())
                rej_cap = int(request.get("max_bytes") or 0)
                if len(rej_bbox) == 4 and rej_cap > 0:
                    state.rejected_regions.append((rej_bbox, rej_cap))
                outcome = self.decision.plan(
                    state.raw_session, state.raw_transcript, region_packet=packet,
                    manual_bbox=state.manual_bbox, copilot_confirmed=False,
                )

    @staticmethod
    def _stop_requested(state: _RunState) -> bool:
        if state.should_stop is None:
            return False
        try:
            return bool(state.should_stop())
        except Exception:
            return False

    def _perceive(self, state: _RunState, packet: Mapping[str, Any]):
        if state.last_plan is None:
            raise ValueError("缺少当前轮次的 DecisionPlan")
        perception_request = self._adapter.request(state.raw_session, state.last_plan, packet)
        result = self.perception.perceive(perception_request)
        if result.status == "answered":
            self._answered_request = (state.session["session_id"], perception_request, packet["round_index"])
        return result

    def recheck_attribute(self, session_id: str, question: str):
        """Only reuse the validated crop that produced this session's answer."""
        if not self._answered_request or self._answered_request[0] != session_id:
            return None
        _, attribute = parse_target_attribute(question)
        request = replace(self._answered_request[1], question=question, requested_attribute=attribute)
        result = self.perception.perceive(request)
        if result.status == "answered":
            try:
                self.memory.remember_perception(
                    session_id, result, round_index=self._answered_request[2],
                    frame_bbox_norm=request.visual.frame_bbox_norm, requested_attribute=attribute)
            except (MemoryInputError, TypeError, ValueError):
                pass  # Same advisory cache policy as the initial perception.
        return result

    # ---------------------------------------------------------------- helpers
    def _record(self, state: _RunState, outcome: DecisionOutcome) -> None:
        state.statuses.append(outcome.status.value)
        plan = outcome.internal_plan
        if plan is not None and getattr(plan, "progress_tts_short", None):
            self._emit(state, str(plan.progress_tts_short))

    @staticmethod
    def _record_packet(state: _RunState, packet: Mapping[str, Any]) -> None:
        state.used_bytes = int(packet.get("used_bytes", state.used_bytes))
        state.remaining_bytes = int(packet.get("remaining_bytes", state.remaining_bytes))
        round_index = packet.get("round_index")
        if isinstance(round_index, int) and not isinstance(round_index, bool):
            state.request_count = round_index

    def _emit(self, state: _RunState, text: str) -> None:
        cleaned = MemoryEngine.progress_prompt(text)
        if not cleaned or (state.progress and state.progress[-1] == cleaned):
            return
        state.progress.append(cleaned)
        if state.on_progress is not None:
            try:
                state.on_progress(cleaned)
            except Exception:
                pass  # progress hints must never break exploration

    def _latency_ms(self, state: _RunState) -> int:
        return max(0, int((time.perf_counter() - state.started) * 1000))

    def _reveal(self, state: _RunState, result: Any, packet: Mapping[str, Any]) -> dict:
        return self.memory.make_final_reveal_from_perception(
            session_id=state.session["session_id"], result=result,
            used_bytes=int(packet.get("used_bytes", state.used_bytes)),
            remaining_bytes=int(packet.get("remaining_bytes", state.remaining_bytes)),
            request_count=int(packet.get("round_index", state.request_count)),
            total_latency_ms=self._latency_ms(state),
        )

    def _abstain_reveal(self, state: _RunState, message: str) -> dict:
        return self.memory.make_final_reveal(
            session_id=state.session["session_id"], status="abstained", answer_text=message,
            evidence_bbox_norm=None, confidence=0.0, abstained=True,
            used_bytes=state.used_bytes, remaining_bytes=state.remaining_bytes,
            request_count=state.request_count, total_latency_ms=self._latency_ms(state),
        )

    def _max_rounds_outcome(self, state: _RunState, outcome: DecisionOutcome, *,
                            reveal: Optional[dict] = None, result: Any = None) -> DecisionOutcome:
        if reveal is None:
            reveal = self._abstain_reveal(state, "已达到最大探索轮数，仍未获得足够证据，系统拒绝猜测。")
        return DecisionOutcome(
            DecisionStatus.MAX_ROUNDS_REACHED, outcome.intent, None,
            "已达到最大探索轮数，仍未获得足够证据。", internal_plan=outcome.internal_plan,
            final_reveal=reveal, perception_result=result,
        )

    def _gateway_failure(self, request: dict, state: _RunState, exc: Exception) -> ExplorationOutcome:
        last = state.last_outcome
        outcome = DecisionOutcome(
            DecisionStatus.GATEWAY_UNAVAILABLE, last.intent if last is not None else None, request,
            f"网关区域请求失败：{exc}", internal_plan=state.last_plan,
        )
        return self._finish(outcome, state)

    def _finish(self, outcome: DecisionOutcome, state: _RunState) -> ExplorationOutcome:
        if not state.statuses or state.statuses[-1] != outcome.status.value:
            state.statuses.append(outcome.status.value)
        if outcome.final_reveal is None:
            message: Optional[str] = None
            if outcome.status in (DecisionStatus.BUDGET_EXHAUSTED, DecisionStatus.ADDITIONAL_BUDGET_REQUIRED,
                                  DecisionStatus.NO_SAFE_REGION):
                message = outcome.message
            elif outcome.status in _TERMINAL_ABSTAIN_MESSAGES:
                message = _TERMINAL_ABSTAIN_MESSAGES[outcome.status]
            if message:
                outcome = replace(outcome, final_reveal=self._abstain_reveal(state, message))
        return ExplorationOutcome(
            outcome=outcome, rounds=state.rounds, used_bytes=state.used_bytes,
            remaining_bytes=state.remaining_bytes, request_count=state.request_count,
            progress_hints=tuple(state.progress), status_history=tuple(state.statuses),
        )


def _as_callable(requester: Any) -> Callable[[dict], Any]:
    if callable(requester):
        return requester
    method = getattr(requester, "request_region", None)
    if callable(method):
        return method
    raise TypeError("request_region must be callable or expose request_region(request)")


class SessionManagerRequester:
    """Async requester adapter for communication's SessionManager.

    The caller supplies the manager and its public RegionRequest model, so the
    receiver package never imports the gateway:

        requester = SessionManagerRequester(session_manager, session_id, RegionRequest)
        outcome = await explorer.run_async(session_init, transcript, requester)
    """

    def __init__(self, session_manager: Any, session_id: str, request_model: Any) -> None:
        if not callable(getattr(session_manager, "request_region", None)):
            raise TypeError("session_manager must expose request_region(session_id, request)")
        if not callable(request_model):
            raise TypeError("request_model must be callable (e.g. communication RegionRequest)")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        self._manager = session_manager
        self._session_id = session_id
        self._model = request_model
        self._patches = {}

    async def __call__(self, request: Mapping[str, Any]) -> dict:
        sent = self._model(**dict(request))
        packet = self._manager.request_region(self._session_id, sent)
        if inspect.isawaitable(packet):
            packet = await packet
        if hasattr(packet, "model_dump"):
            packet = packet.model_dump()
        elif hasattr(packet, "dict"):
            packet = packet.dict()
        if not isinstance(packet, Mapping):
            raise TypeError("session_manager.request_region must return a RegionPacket mapping/model")
        packet = dict(packet)
        packet.pop("suggested_topup_bytes", None)
        packet.pop("cache_round", None)
        ref = packet.pop("patch_id", None)
        quality = packet.pop("quality_hint", None)
        if packet.get("accepted") and (ref is not None or packet.get("cache_hit")):
            crop = packet["crop"]
            key = (packet["session_id"], tuple(packet["bbox_norm"]), crop["format"],
                   crop["visual_mode"], quality)
            if packet.get("cache_hit"):
                if ref not in self._patches or self._patches[ref][0] != key:
                    raise ValueError("Unknown or mismatched cached region")
                # Private perception projection only. Keep the wire packet untouched.
                packet["crop"] = dict(self._patches[ref][1])
            elif ref is not None:
                self._patches[ref] = (key, dict(crop))
        return packet
