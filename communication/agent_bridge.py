"""Bridge between the FastAPI gateway and Role #4's SessionExplorer.

The gateway remains the only owner of the 10KB ledger, sender vault and public
RegionPacket. This bridge only:
  * materialises the current SessionInit view (current ledger snapshot),
  * adapts RegionRequest/RegionPacket models to the explorer's requester,
  * runs the synchronous exploration loop in a worker thread so the event loop
    stays responsive,
  * forwards progress hints to an optional async sink (WebSocket ProgressHint).
"""
from __future__ import annotations

import asyncio
import threading
import os
import time
from collections.abc import Mapping
from typing import Any, Callable, Optional

from communication.schemas import RegionRequest, VoiceTranscript
from communication.session_manager import SessionManager


class _SyncManagerRequester:
    """Explorer requester that calls the gateway ledger synchronously."""

    def __init__(self, manager: SessionManager, session_id: str) -> None:
        self._manager = manager
        self._session_id = session_id

    def __call__(self, request: Mapping[str, Any]) -> dict:
        sent = RegionRequest(**dict(request))
        packet = self._manager.request_region(self._session_id, sent)
        if hasattr(packet, "model_dump"):
            packet = packet.model_dump()
        # Resolve cache references privately, never retransmit or rebill a crop.
        packet = dict(packet)
        packet.pop("suggested_topup_bytes", None)
        ref = packet.pop("patch_id", None)
        packet.pop("cache_round", None)
        quality = packet.pop("quality_hint", None)
        if packet.get("cache_hit"):
            steps = self._manager.get_session(self._session_id).steps
            original = next((p for p in steps if p.accepted and not p.cache_hit and p.patch_id == ref), None)
            if (not original or original.quality_hint != quality or original.bbox_norm != packet["bbox_norm"]
                    or original.crop.format != packet["crop"]["format"]
                    or original.crop.visual_mode != packet["crop"]["visual_mode"]):
                raise ValueError("Unknown cached patch")
            packet["crop"] = original.crop.model_dump()
        return packet


class AgentBridge:
    def __init__(self, manager: SessionManager) -> None:
        self._manager = manager
        self._explorer: Any = None
        self._init_error: Optional[str] = None
        self._run_lock = asyncio.Lock()
        # Session-scoped pending Copilot proposal awaiting user confirmation.
        self._pending_copilot: dict[str, dict[str, Any]] = {}
        # Per-run thread-safe cancel events, set by BargeIn while a run is active.
        self._cancel_events: dict[str, threading.Event] = {}

    def cancel(self, session_id: str) -> bool:
        """Request Barge-in: ask the active exploration for this session to stop."""
        event = self._cancel_events.get(session_id)
        if event is None:
            return False
        event.set()
        return True

    # ------------------------------------------------------------------ setup
    def explorer(self) -> Any:
        if self._explorer is None:
            try:
                from receiver.decision import SessionExplorer

                if os.getenv("LASTPIXEL_OFFLINE") == "1":
                    from receiver.decision import DecisionEngine
                    from receiver.memory.memory_engine import MemoryEngine
                    from receiver.perception import PerceptionEngine
                    memory = MemoryEngine()
                    self._explorer = SessionExplorer(decision=DecisionEngine(memory=memory),
                                                     memory=memory, perception=PerceptionEngine())
                else:
                    self._explorer = SessionExplorer.from_env()
                self._init_error = None
            except Exception as exc:  # pragma: no cover - surfaced via /api/health
                self._init_error = "Agent initialization failed"
                raise
        return self._explorer

    def status(self) -> dict[str, Any]:
        """Safe health summary (provider/model/configured, never the key)."""
        if os.getenv("LASTPIXEL_OFFLINE") == "1":
            return {"available": False, "vlm": {}, "ocr": {}, "explorer_initialized": self._explorer is not None}
        try:
            from receiver.perception import describe_perception_config

            cfg = describe_perception_config()
        except Exception as exc:
            return {"available": False, "error": "Invalid agent configuration", "explorer_initialized": self._explorer is not None}
        def summary(name):
            return {k: v for k, v in (cfg.get(name) or {}).items() if k in ("provider", "model", "configured")}
        vlm = summary("vlm")
        ocr = summary("ocr")
        return {
            "available": bool(vlm.get("configured")),
            "explorer_initialized": self._explorer is not None,
            "vlm": vlm,
            "ocr": ocr,
            "error": self._init_error,
        }

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _current_session_init(record: Any) -> dict[str, Any]:
        if record.init_payload is None:
            raise ValueError("session has no SessionInit payload")
        payload = record.init_payload.model_dump(mode="json", exclude={"hotspots", "traditional_baseline_10kb"})
        snap = record.budget_ledger.snapshot()
        payload["budget_bytes"] = snap.budget_bytes
        payload["used_bytes"] = snap.used_bytes
        payload["remaining_bytes"] = snap.remaining_bytes
        payload["control_mode"] = record.control_mode
        return payload

    async def _resolve_transcript(
        self,
        session_id: str,
        transcript: VoiceTranscript | Mapping[str, Any] | None,
        text: Optional[str],
        pointer_hint: Optional[list[float]],
    ) -> dict[str, Any]:
        if transcript is not None:
            if isinstance(transcript, VoiceTranscript):
                vt = transcript
            elif isinstance(transcript, Mapping):
                vt = VoiceTranscript(**dict(transcript))
            else:
                raise TypeError("transcript must be a VoiceTranscript or mapping")
            if vt.session_id != session_id:
                raise ValueError("transcript.session_id does not match the path session_id")
            return vt.model_dump(mode="json")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("provide either transcript or a non-empty text")
        # Text fallback goes through the gateway so the transcript is recorded
        # in the replay and classified by Role #4's intent hook.
        vt = await self._manager.handle_voice_transcribe(
            session_id=session_id, text_fallback=text.strip(), pointer_hint=pointer_hint,
        )
        return vt.model_dump(mode="json")

    @staticmethod
    def _reveal_request(final: Optional[dict]) -> Optional[dict]:
        if not final:
            return None
        speech = final.get("speech_output") or {}
        request = {
            "answer_text": final.get("answer_text") or "",
            "spoken_script": speech.get("spoken_script"),
            "status": final.get("status") or "answered",
            "evidence_bbox_norm": final.get("evidence_bbox_norm"),
            "confidence": final.get("confidence"),
            "abstained": bool(final.get("abstained")),
        }
        if final.get("abstained"):
            request["abstention_reason"] = final.get("answer_text") or ""
        return request

    @staticmethod
    def _response(session_id: str, outcome: Any, latency_ms: int, transcript: dict) -> dict[str, Any]:
        final = outcome.final_reveal
        return {
            "type": "AgentResult",
            "session_id": session_id,
            "status": outcome.status.value,
            "message": outcome.outcome.message,
            "final_reveal": final,
            "answer_text": final.get("answer_text") if final else None,
            "abstained": final.get("abstained") if final else None,
            "confidence": final.get("confidence") if final else None,
            "proposed_request": getattr(outcome, "proposed_request", None),
            "clarification_question": outcome.clarification_question,
            "clarification_candidates": [dict(item) for item in outcome.clarification_candidates],
            "additional_budget_bytes": outcome.additional_budget_bytes,
            "rounds": outcome.rounds,
            "progress_hints": list(outcome.progress_hints),
            "status_history": list(outcome.status_history),
            "latency_ms": latency_ms,
            "reveal_request": AgentBridge._reveal_request(final),
            "voice_transcript": transcript,
        }

    # ------------------------------------------------------------------ public
    async def explore(
        self,
        session_id: str,
        *,
        transcript: VoiceTranscript | Mapping[str, Any] | None = None,
        text: Optional[str] = None,
        pointer_hint: Optional[list[float]] = None,
        manual_bbox: Optional[list[float]] = None,
        copilot_confirmed: bool = False,
        max_rounds: Optional[int] = None,
        reset_memory: bool = False,
        progress_sink: Optional[Callable[[str], Any]] = None,
    ) -> dict[str, Any]:
        record = self._manager.get_session(session_id)
        if record.status != "active" or session_id in self._cancel_events:
            raise ValueError("Session unavailable")
        explorer = self.explorer()
        session_init = self._current_session_init(record)
        pending = self._pending_copilot.pop(session_id, None)
        if copilot_confirmed and not pending:
            raise ValueError("No pending Copilot request")
        use_candidate = None
        explore_transcript = None
        if copilot_confirmed and isinstance(pending, Mapping):
            candidate = pending.get("request")
            if isinstance(candidate, Mapping):
                use_candidate = dict(candidate)
                if isinstance(pending.get("transcript"), Mapping):
                    explore_transcript = dict(pending["transcript"])
                # A confirmation may omit text entirely and reuse the pending
                # candidate; if a transcript is supplied, still validate it.
                if transcript is not None:
                    supplied = transcript if isinstance(transcript, VoiceTranscript) else (
                        VoiceTranscript(**dict(transcript)) if isinstance(transcript, Mapping) else None
                    )
                    if supplied is None:
                        raise TypeError("transcript must be a VoiceTranscript or mapping")
                    if supplied.session_id != session_id:
                        raise ValueError("transcript.session_id does not match the path session_id")
        if explore_transcript is None:
            explore_transcript = await self._resolve_transcript(session_id, transcript, text, pointer_hint)
        requester = _SyncManagerRequester(self._manager, session_id)
        loop = asyncio.get_running_loop()
        stop_event = threading.Event()
        self._cancel_events[session_id] = stop_event

        progress_futures: list[Any] = []

        def on_progress(message: str) -> None:
            if progress_sink is None:
                return
            try:
                scheduled = progress_sink(str(message))
                if asyncio.iscoroutine(scheduled):
                    progress_futures.append(asyncio.run_coroutine_threadsafe(scheduled, loop))
            except Exception:
                pass  # progress must never break the exploration

        started = time.perf_counter()
        try:
            async with self._run_lock:
                outcome = await asyncio.to_thread(
                    explorer.run, session_init, explore_transcript, requester,
                    manual_bbox=manual_bbox,
                    copilot_confirmed=copilot_confirmed,
                    max_rounds=max_rounds,
                    reset_memory=reset_memory,
                    on_progress=on_progress if progress_sink is not None else None,
                    should_stop=stop_event.is_set,
                    copilot_candidate=use_candidate,
                )
                # ProgressHint must be delivered before the final AgentResult.
                for future in progress_futures:
                    try:
                        await asyncio.wrap_future(future)
                    except Exception:
                        pass
        finally:
            if self._cancel_events.get(session_id) is stop_event:
                self._cancel_events.pop(session_id, None)
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        response = self._response(session_id, outcome, latency_ms, explore_transcript)
        if response.get("status") == "copilot_confirmation_required" and response.get("proposed_request"):
            self._pending_copilot[session_id] = {
                "request": dict(response["proposed_request"]),
                "transcript": dict(explore_transcript),
            }
        return response

    async def verify_manual_patch(self, session_id: str, question: Optional[str] = None) -> dict[str, Any]:
        """Verify the user's latest manually acquired patch via VLM/OCR at 0 extra visual bytes."""
        record = self._manager.get_session(session_id)
        if record.status != "active":
            raise ValueError("Session unavailable")
        accepted = [p for p in record.steps if p.accepted and not p.cache_hit and p.crop and p.crop.data_base64]
        if not accepted:
            raise ValueError("No accepted region patch")
        latest_pkt = accepted[-1].model_dump(mode="json")
        latest_pkt.pop("suggested_topup_bytes", None)
        latest_pkt.pop("patch_id", None)
        latest_pkt.pop("cache_round", None)
        latest_pkt.pop("quality_hint", None)
        bbox = list(latest_pkt["bbox_norm"])
        q_clean = (question or "").strip() or "请准确识别并读出该选区画面中的关键文字、铭牌标识、开关状态或仪表读数。"

        if not self.status().get("available"):
            return {
                "status": "answered",
                "abstained": False,
                "answer_text": "人工框选视觉证据已获取（离线无云端识别模型，请结合揭晓原图人工复核）",
                "confidence": None,
                "evidence_bbox_norm": bbox,
            }

        from receiver.decision.intent_router import parse_target_attribute
        from receiver.perception.input_validation import validate_region_packet as validate_visual_packet
        from receiver.perception.schemas import PerceptionRequest

        explorer = self.explorer()
        target, attr = parse_target_attribute(q_clean)
        visual = validate_visual_packet(latest_pkt)
        req = PerceptionRequest(
            question=q_clean,
            visual=visual,
            target_hint=target,
            requested_attribute=attr,
        )
        result = await asyncio.to_thread(explorer.perception.perceive, req)
        ans = (getattr(result, "answer_candidate", None) or "").strip()
        conf = getattr(result, "confidence", None)
        if not ans and getattr(result, "vlm", None) is not None:
            vlm_ans = (getattr(result.vlm, "answer", None) or "").strip()
            if vlm_ans:
                ans = vlm_ans
                conf = getattr(result.vlm, "confidence", conf)
        if not ans and getattr(result, "ocr", None) is not None:
            ocr_ans = (getattr(result.ocr, "answer", None) or getattr(result.ocr, "evidence_text", None) or "").strip()
            if ocr_ans:
                ans = f"识别到局部文本：{ocr_ans}"
                conf = getattr(result.ocr, "confidence", conf)
        if ans:
            return {
                "status": "answered",
                "abstained": False,
                "answer_text": ans,
                "confidence": float(conf) if isinstance(conf, (int, float)) else None,
                "evidence_bbox_norm": bbox,
            }
        return {
            "status": "abstained",
            "abstained": True,
            "abstention_reason": "当前框选区域清晰度或上下文不足以确认具体读数",
            "answer_text": "当前手动框选区域未能识别出明确文字或读数，建议适当扩大选区或提高字节上限后重试。",
            "confidence": 0.0,
            "evidence_bbox_norm": None,
        }
