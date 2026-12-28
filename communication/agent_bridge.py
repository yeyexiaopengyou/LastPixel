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
        return dict(packet)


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

                self._explorer = SessionExplorer.from_env()
                self._init_error = None
            except Exception as exc:  # pragma: no cover - surfaced via /api/health
                self._init_error = f"{type(exc).__name__}: {exc}"
                raise
        return self._explorer

    def status(self) -> dict[str, Any]:
        """Safe health summary (provider/model/configured, never the key)."""
        try:
            from receiver.perception import describe_perception_config

            cfg = describe_perception_config()
        except Exception as exc:
            return {"available": False, "error": str(exc), "explorer_initialized": self._explorer is not None}
        vlm = cfg.get("vlm") or {}
        ocr = cfg.get("ocr") or {}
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
        payload = record.init_payload.model_dump(mode="json")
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
            "confidence": float(final.get("confidence") or 0.0),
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
        explorer = self.explorer()
        session_init = self._current_session_init(record)
        pending = self._pending_copilot.pop(session_id, None)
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
