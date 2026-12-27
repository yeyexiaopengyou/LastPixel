"""V1 projection and per-session offline exploration without model claims."""
from receiver.decision import DecisionEngine, DecisionStatus, SessionExplorer, SessionManagerRequester
from receiver.memory.memory_engine import MemoryEngine
from receiver.perception import PerceptionEngine
from .schemas import RegionRequest


def decision_input(init):
    return init.model_dump(exclude={"hotspots", "traditional_baseline_10kb"})


async def explore_upload(manager, sid, transcript):
    rec = manager.get_session(sid)
    if rec.explorer is None:
        memory = MemoryEngine()
        rec.explorer = SessionExplorer(decision=DecisionEngine(memory=memory), memory=memory,
                                        perception=PerceptionEngine(), max_rounds=2)
    start = len(rec.steps)
    if rec.requester is None:
        rec.requester = SessionManagerRequester(manager, sid, RegionRequest)
    outcome = await rec.explorer.run_async(decision_input(rec.init_payload), transcript.model_dump(),
                                           rec.requester)
    if outcome.status == DecisionStatus.INVALID_INPUT:
        raise ValueError("Invalid exploration input")
    return [p.model_dump() for p in rec.steps[start:]]
