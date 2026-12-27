"""Deterministic lab scenario. Real gateway/receiver loop, simulated sensor models."""
from receiver.decision import DecisionEngine, SessionExplorer, SessionManagerRequester
from receiver.memory.memory_engine import MemoryEngine
from receiver.perception import Observation, PerceptionEngine
from receiver.speech.wording import spoken
from .config import GatewaySettings
from .gateway import ExternalModelGateway
from .schemas import CreateSessionRequest, RegionRequest, RevealRequest
from .session_manager import SessionManager


class LabModel:
    def locate(self, *args):
        return (0.67, 0.09, 0.97, 0.36)

    def analyze(self, image, *, question, target_hint=None):
        return Observation(target="数字万用表", answer="12.36V", confidence=.99,
                           bbox_norm=(.12, .2, .88, .8), evidence_text="12.36 V")

    recognize = analyze


async def lab_replay(vault):
    manager = SessionManager(vault, ExternalModelGateway(GatewaySettings()))
    init = manager.create_session(CreateSessionRequest())
    sid = init.session_id
    vt = await manager.handle_voice_transcribe(sid, text_fallback="右上角万用表的电压是多少？")
    memory = MemoryEngine()
    model = LabModel()
    explorer = SessionExplorer(decision=DecisionEngine(memory=memory, locator=model),
                               memory=memory, perception=PerceptionEngine(vlm_client=model, ocr_client=model))
    request = SessionManagerRequester(manager, sid, RegionRequest)

    async def request_v1(region):
        packet = await request(region)
        packet.pop("suggested_topup_bytes", None)
        return packet

    # V1 agent receives neither sender hints nor the comparison baseline.
    session = init.model_dump(exclude={"hotspots", "traditional_baseline_10kb"})
    outcome = await explorer.run_async(session, vt.model_dump(), request_v1)
    result = outcome.final_reveal
    if not result or not outcome.request_count:
        raise RuntimeError(f"Lab exploration failed: {outcome.status}")
    await manager.finalize_and_reveal(sid, RevealRequest(
        answer_text=result["answer_text"], spoken_script=spoken(result["answer_text"]),
        status=result["status"], confidence=result["confidence"], abstained=result["abstained"],
        evidence_bbox_norm=result.get("evidence_bbox_norm")))
    return dict(manager.export_replay(sid), title="10KB 实验室 · 模拟识别", simulated=True)
