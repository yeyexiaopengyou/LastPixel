"""Deterministic lab scenario. Real gateway/receiver loop, simulated sensor models."""
from receiver.decision import DecisionEngine, SessionExplorer, SessionManagerRequester
from receiver.memory.memory_engine import MemoryEngine
from receiver.perception import Observation, PerceptionEngine
from receiver.speech.wording import spoken
from .config import GatewaySettings
from .receiver_bridge import decision_input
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
    manager = SessionManager(vault, ExternalModelGateway(GatewaySettings(offline=True)))
    init = manager.create_session(CreateSessionRequest())
    sid = init.session_id
    vt = await manager.handle_voice_transcribe(sid, text_fallback="右上角万用表的电压是多少？")
    memory = MemoryEngine()
    model = LabModel()
    explorer = SessionExplorer(decision=DecisionEngine(memory=memory, locator=model),
                               memory=memory, perception=PerceptionEngine(vlm_client=model, ocr_client=model))
    request = SessionManagerRequester(manager, sid, RegionRequest)

    # V1 agent receives neither sender hints nor the comparison baseline.
    session = decision_input(init)
    outcome = await explorer.run_async(session, vt.model_dump(), request)
    result = outcome.final_reveal
    if not result or not outcome.request_count:
        raise RuntimeError(f"Lab exploration failed: {outcome.status}")
    await manager.finalize_and_reveal(sid, RevealRequest(
        answer_text=result["answer_text"], spoken_script=spoken(result["answer_text"]),
        status=result["status"], confidence=result["confidence"], abstained=result["abstained"],
        evidence_bbox_norm=result.get("evidence_bbox_norm")))
    return dict(manager.export_replay(sid), title="10KB 实验室 · 模拟识别", simulated=True)
