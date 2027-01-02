"""LastPixel FastAPI + WebSocket Communication Server (Role #3).

Run locally:
    uvicorn communication.server:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
from fastapi.responses import JSONResponse, RedirectResponse
import base64
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from communication.agent_bridge import AgentBridge
from communication.benchmark_api import install_benchmark
from communication.budget import utc_now_iso
from communication.config import GatewaySettings, load_settings
from communication.gateway import ExternalModelGateway
from communication.schemas import (
    AgentExploreRequest,
    AgentExploreResponse,
    BudgetTopupRequest,
    CreateSessionRequest,
    FinalReveal,
    RegionPacket,
    RegionRequest,
    RevealRequest,
    SessionInit,
    SpeakRequest,
    TraditionalBaselineObject,
    TranscribeRequest,
    UploadSceneRequest,
    VoiceTranscript,
)
from communication.session_manager import SessionManager
from sender.vault import RawImageVault

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_REPLAYS_PATH = PROJECT_ROOT / "datasets" / "sample-replays.json"
FRONTEND_DIR = PROJECT_ROOT / "frontend"


def create_app(
    vault: RawImageVault | None = None,
    settings: GatewaySettings | None = None,
) -> FastAPI:
    cfg = settings or load_settings(PROJECT_ROOT)
    img_vault = vault or RawImageVault(preload_builtins=True)
    gateway = ExternalModelGateway(cfg)
    manager = SessionManager(vault=img_vault, gateway=gateway)
    agent_bridge = AgentBridge(manager)

    app = FastAPI(
        title="LastPixel Communication & Sender Gateway",
        version="0.2.0",
        description="Voice-driven 10KB constrained visual exploration gateway (Role #3)",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.settings = cfg
    app.state.vault = img_vault
    app.state.gateway = gateway
    app.state.manager = manager
    app.state.agent_bridge = agent_bridge
    install_benchmark(app)

    @app.exception_handler(ValueError)
    async def invalid_input(request, exc):
        return JSONResponse(status_code=422, content={"detail": "Invalid input or session state"})

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "lastpixel-communication-gateway",
            "budget_standard_bytes": cfg.default_budget_bytes,
            "scenes_loaded": len(img_vault.list_scenes()),
            "sample_replays_ready": SAMPLE_REPLAYS_PATH.is_file(),
            "gateway": cfg.public_status(),
            "teammate_modules": gateway.module_status(),
            "agent": agent_bridge.status(),
            "timestamp": utc_now_iso(),
        }

    @app.get("/api/scenes")
    async def list_scenes() -> dict[str, Any]:
        return {"scenes": [s.to_dict() for s in img_vault.list_scenes()]}

    @app.post("/api/scenes/upload")
    async def upload_scene(req: UploadSceneRequest) -> dict[str, Any]:
        payload_b64 = req.image_base64.strip()
        if "," in payload_b64 and payload_b64.lower().startswith("data:"):
            payload_b64 = payload_b64.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(payload_b64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 image payload: {exc}") from exc
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty image upload")
        try:
            summary = img_vault.register_image_bytes(
                raw_bytes=raw_bytes,
                scene_name=req.scene_name,
                scene_type=req.scene_type,
                default_question=req.default_question,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid image file: {exc}") from exc
        return {"scene": summary.to_dict()}

    @app.post("/api/sessions", response_model=SessionInit)
    async def create_session(req: CreateSessionRequest) -> SessionInit:
        try:
            return manager.create_session(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}")
    async def get_session_state(session_id: str) -> dict[str, Any]:
        try:
            return manager.get_session_state(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/region", response_model=RegionPacket)
    async def request_region(session_id: str, req: RegionRequest) -> RegionPacket:
        try:
            return manager.request_region(session_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/budget/topup")
    async def topup_budget(session_id: str, req: BudgetTopupRequest) -> dict[str, int]:
        try:
            return manager.topup_budget(session_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/voice/transcribe", response_model=VoiceTranscript)
    async def transcribe_voice(session_id: str, req: TranscribeRequest) -> VoiceTranscript:
        try:
            return await manager.handle_voice_transcribe(
                session_id=session_id,
                audio_base64=req.audio_base64,
                mime_type=req.mime_type,
                audio_duration_ms=req.audio_duration_ms,
                text_fallback=req.text_fallback,
                user_edited=req.user_edited, input_source=req.input_source,
                pointer_hint=req.pointer_hint,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/voice/speak")
    async def speak_voice(session_id: str, req: SpeakRequest) -> dict[str, Any]:
        try:
            return await manager.handle_voice_speak(
                session_id=session_id,
                text=req.text,
                voice_mode=req.voice_mode,
                normalize=req.normalize,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/agent/explore", response_model=AgentExploreResponse)
    async def agent_explore(session_id: str, req: AgentExploreRequest) -> AgentExploreResponse:
        """Run Role #4's multi-round VLM/OCR exploration for one question.

        Returns an AgentResult with Role #4's FinalReveal shape. Call
        POST /api/sessions/{id}/reveal with `reveal_request` to let the gateway
        populate TTS + ground truth and emit the final public FinalReveal.
        """
        try:
            result = await agent_bridge.explore(
                session_id,
                transcript=req.transcript,
                text=req.text,
                pointer_hint=req.pointer_hint,
                manual_bbox=req.manual_bbox,
                copilot_confirmed=req.copilot_confirmed,
                max_rounds=req.max_rounds,
                reset_memory=req.reset_memory,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid agent input") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Agent unavailable") from exc
        return AgentExploreResponse(**result)

    @app.post("/api/sessions/{session_id}/reveal", response_model=FinalReveal)
    async def reveal_session(session_id: str, req: RevealRequest) -> FinalReveal:
        try:
            return await manager.finalize_and_reveal(session_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/manual/verify")
    async def verify_manual_session_patch(session_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            q = (body or {}).get("question") if isinstance(body, dict) else None
            return await agent_bridge.verify_manual_patch(session_id, question=q if isinstance(q, str) else None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Manual verification unavailable") from exc

    @app.get("/api/sessions/{session_id}/replay")
    async def get_session_replay(session_id: str) -> dict[str, Any]:
        try:
            return manager.export_replay(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/baseline/traditional", response_model=TraditionalBaselineObject)
    async def traditional_baseline(
        scene_id: str = Query(default="electronics_lab_01"),
        budget_bytes: int = Query(default=10240, ge=1024, le=102400),
        fmt: str = Query(default="jpeg"),
    ) -> TraditionalBaselineObject:
        try:
            enc = img_vault.encode_traditional_baseline(
                scene_id=scene_id,
                budget_bytes=budget_bytes,
                fmt="webp" if fmt.lower() == "webp" else "jpeg",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return TraditionalBaselineObject(
            format=enc.format,
            data_base64=enc.data_base64,
            encoded_bytes=enc.encoded_bytes,
        )

    @app.get("/api/replays/sample")
    async def get_sample_replays() -> dict[str, Any]:
        if not SAMPLE_REPLAYS_PATH.is_file():
            raise HTTPException(status_code=404, detail="datasets/sample-replays.json not found")
        return json.loads(SAMPLE_REPLAYS_PATH.read_text(encoding="utf-8"))

    @app.websocket("/ws/demo")
    async def demo(websocket: WebSocket):
        from communication.offline_demo import lab_replay
        await websocket.accept()
        try:
            if (await websocket.receive_json()).get("type") == "RunDemo":
                await websocket.send_json(await lab_replay(img_vault))
            await websocket.close()
        except WebSocketDisconnect:
            return

    @app.websocket("/ws/sessions/{session_id}")
    async def session_websocket(websocket: WebSocket, session_id: str) -> None:
        try:
            state = manager.get_session_state(session_id)
        except KeyError:
            await websocket.close(code=4404, reason="Unknown session_id")
            return

        await websocket.accept()
        await websocket.send_json({"type": "SessionState", "payload": state})

        jobs = set()

        async def finish(req):
            try:
                result = await manager.finalize_and_reveal(session_id, req)
                if result.speech_output.spoken_script:
                    await ws_send(result.model_dump())
                else:
                    await ws_send({"type": "TurnStopped", "session_id": session_id})
            except ValueError:
                await ws_send({"type": "Error", "message": "Invalid reveal"})
            except (WebSocketDisconnect, RuntimeError):
                return
        send_lock = asyncio.Lock()
        agent_task: asyncio.Task | None = None

        async def ws_send(payload: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(payload)

        async def run_agent(agent_req: AgentExploreRequest, stream_steps: bool) -> None:
            record = manager.get_session(session_id)
            start = len(record.steps)
            try:
                result = await agent_bridge.explore(
                    session_id,
                    transcript=agent_req.transcript,
                    text=agent_req.text,
                    pointer_hint=agent_req.pointer_hint,
                    manual_bbox=agent_req.manual_bbox,
                    copilot_confirmed=agent_req.copilot_confirmed,
                    max_rounds=agent_req.max_rounds,
                    reset_memory=agent_req.reset_memory,
                    progress_sink=lambda message: ws_send(
                        {"type": "ProgressHint", "session_id": session_id, "text": message}
                    ),
                )
            except Exception as exc:
                await ws_send({"type": "Error", "message": "Invalid agent request or unavailable agent"})
            else:
                if stream_steps:
                    for step in record.steps[start:]:
                        await ws_send(step.model_dump())
                await ws_send(result)

        try:
            while True:
                msg = await websocket.receive_json()
                try:
                    event_type = msg.get("type")
                    payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else msg

                    if event_type in ("VoiceInput", "voice_text", "voice_audio"):
                        vt = await manager.handle_voice_transcribe(
                            session_id=session_id,
                            audio_base64=payload.get("audio_base64"),
                            mime_type=payload.get("mime_type", "audio/webm"),
                            audio_duration_ms=int(payload.get("audio_duration_ms", 0)),
                            text_fallback=payload.get("text"),
                            user_edited=bool(payload.get("user_edited", False)),
                            input_source=payload.get("input_source", "text"),
                            pointer_hint=payload.get("pointer_hint"),
                        )
                        await ws_send(vt.model_dump())
                        if not payload.get("transcribe_only") and state["control_mode"] == "autonomous" and (
                                payload.get("explore") or not img_vault.get_scene_summary(state["scene_id"]).is_builtin):
                            from communication.receiver_bridge import explore_upload
                            packets, turn = await explore_upload(manager, session_id, vt)
                            for packet in packets:
                                await ws_send(packet)
                            if isinstance(turn, dict):
                                await ws_send(dict(turn, session_id=session_id))
                                continue
                            task = asyncio.create_task(finish(turn))
                            jobs.add(task)
                            task.add_done_callback(jobs.discard)
                            await asyncio.sleep(0)

                    elif event_type in ("AgentExplore", "agent_explore"):
                        if agent_task is not None and not agent_task.done():
                            await ws_send({"type": "Error", "message": "已有探索进行中，请先发送 BargeIn 打断。"})
                            continue
                        try:
                            agent_req = AgentExploreRequest(**payload)
                        except Exception as exc:
                            await ws_send({"type": "Error", "message": "Invalid agent request or unavailable agent"})
                            continue
                        # Run in a background task so the receive loop stays free to
                        # observe BargeIn while the model/exploration loop is active.
                        agent_task = asyncio.create_task(run_agent(agent_req, payload.get("stream_steps") is True))

                    elif event_type in ("RegionRequest", "region_request"):
                        req_data = {k: v for k, v in payload.items() if k != "type"}
                        req_model = RegionRequest(**req_data)
                        hint_text = (req_model.progress_tts_short or req_model.reason or "")[:12]
                        if hint_text:
                            await ws_send(
                                {"type": "ProgressHint", "round_index": req_model.round_index, "text": hint_text}
                            )
                        pkt = manager.request_region(session_id, req_model)
                        await ws_send(pkt.model_dump())

                    elif event_type in ("BudgetTopup", "budget_topup"):
                        req_data = {k: v for k, v in payload.items() if k != "type"}
                        budget = manager.topup_budget(session_id, BudgetTopupRequest(**req_data))
                        await ws_send({"type": "BudgetUpdated", "budget": budget})

                    elif event_type in ("BargeIn", "barge_in"):
                        stopped = manager.interrupt(session_id)
                        await ws_send(
                            {"type": "BargeInAck", "session_id": session_id, "agent_interrupted": agent_bridge.cancel(session_id), "stopped_tts": stopped, "timestamp": utc_now_iso()}
                        )

                    elif event_type in ("RequestReveal", "request_reveal"):
                        req_data = {k: v for k, v in payload.items() if k != "type"}
                        pending = manager.get_session(session_id).pending_answer
                        task = asyncio.create_task(finish(pending if pending and not req_data else RevealRequest(**req_data)))
                        jobs.add(task)
                        task.add_done_callback(jobs.discard)
                        await asyncio.sleep(0)

                    elif event_type == "ping":
                        await ws_send({"type": "pong", "timestamp": utc_now_iso()})

                    else:
                        await ws_send({"type": "Error", "message": f"Unsupported event type: {event_type}"})
                except (ValueError, TypeError, AttributeError):
                    await ws_send({"type": "Error", "message": "Invalid request or session state"})
        except WebSocketDisconnect:
            return
        finally:
            if agent_task is not None and not agent_task.done():
                agent_bridge.cancel(session_id)
                agent_task.cancel()

    if FRONTEND_DIR.is_dir():
        @app.get("/", include_in_schema=False)
        async def root_landing() -> RedirectResponse:
            if (FRONTEND_DIR / "landing.html").is_file():
                return RedirectResponse(url="/app/landing.html", status_code=307)
            return RedirectResponse(url="/app/", status_code=307)

        app.mount("/app", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

    return app


app = create_app()
