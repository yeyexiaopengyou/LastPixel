"""Gateway <-> Role #4 bridge tests (no real model required)."""
from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from communication.agent_bridge import AgentBridge, _SyncManagerRequester
from communication.schemas import CreateSessionRequest
from communication.server import create_app
from receiver.decision import DecisionEngine, DecisionStatus, SessionExplorer
from receiver.memory.memory_engine import MemoryEngine
from receiver.perception import Observation, PerceptionEngine


class FakeExplorer:
    def __init__(self):
        self.calls = []

    def run(self, session_init, voice_transcript, requester, **kwargs):
        self.calls.append({"session_init": session_init, "transcript": voice_transcript, "kwargs": kwargs})
        progress = kwargs.get("on_progress")
        if progress is not None:
            progress("正在识别局部读数")
        session_id = session_init["session_id"]
        final = {
            "type": "FinalReveal", "session_id": session_id, "status": "answered",
            "answer_text": "12.36V", "evidence_bbox_norm": [0.65, 0.07, 0.95, 0.34],
            "confidence": 0.9411, "abstained": False,
            "speech_output": {"spoken_script": "12.36V。当前状态：已回答。已用3090字节，剩余7150字节。",
                              "audio_base64": None, "ttfa_ms": None},
            "summary_metrics": {"total_used_bytes": 3090, "remaining_bytes": 7150,
                                "request_count": 1, "total_latency_ms": 42},
            "ground_truth_image_base64": None,
        }
        return SimpleNamespace(
            status=DecisionStatus.FINAL_REVEAL_READY,
            outcome=SimpleNamespace(message="Perception 已完成并转换为公共 FinalReveal。",
                                    clarification_question=None, clarification_candidates=(),
                                    additional_budget_bytes=0),
            final_reveal=final, clarification_question=None, clarification_candidates=(),
            additional_budget_bytes=0, rounds=1,
            progress_hints=("正在定位目标区域", "正在识别局部读数"),
            status_history=("request_ready", "final_reveal_ready"),
        )


class CopilotFakeExplorer:
    """Proposes a candidate first, then answers when confirmed with that candidate."""

    def __init__(self):
        self.calls = []

    def run(self, session_init, voice_transcript, requester, **kwargs):
        self.calls.append({"session_init": session_init, "transcript": voice_transcript, "kwargs": kwargs})
        session_id = session_init["session_id"]
        candidate = {
            "type": "RegionRequest", "session_id": session_id, "round_index": 1,
            "requester": "copilot", "bbox_norm": [0.65, 0.07, 0.95, 0.34],
            "max_bytes": 1800, "quality_hint": 72, "visual_mode": "color",
            "reason": "定位右上角仪表", "copilot_confirmed": False,
            "progress_tts_short": "正在定位目标区域",
        }
        if kwargs.get("copilot_confirmed") and kwargs.get("copilot_candidate") is not None:
            final = {
                "type": "FinalReveal", "session_id": session_id, "status": "answered",
                "answer_text": "12.36V", "evidence_bbox_norm": [0.65, 0.07, 0.95, 0.34],
                "confidence": 0.94, "abstained": False,
                "speech_output": {"spoken_script": "12.36V", "audio_base64": None, "ttfa_ms": None},
                "summary_metrics": {"total_used_bytes": 3048, "remaining_bytes": 7192,
                                    "request_count": 1, "total_latency_ms": 10},
                "ground_truth_image_base64": None,
            }
            return SimpleNamespace(
                status=DecisionStatus.FINAL_REVEAL_READY,
                outcome=SimpleNamespace(message="Perception 已完成并转换为公共 FinalReveal。",
                                        clarification_question=None, clarification_candidates=(),
                                        additional_budget_bytes=0),
                final_reveal=final, clarification_question=None, clarification_candidates=(),
                additional_budget_bytes=0, rounds=1, progress_hints=(), status_history=("request_ready",),
            )
        return SimpleNamespace(
            status=DecisionStatus.COPILOT_CONFIRMATION_REQUIRED,
            outcome=SimpleNamespace(message="已准备候选区域，请确认后发送。",
                                    clarification_question=None, clarification_candidates=(),
                                    additional_budget_bytes=0),
            final_reveal=None, proposed_request=candidate,
            clarification_question=None, clarification_candidates=(),
            additional_budget_bytes=0, rounds=0, progress_hints=(), status_history=(),
        )


class BlockingExplorer:
    """Waits until should_stop() turns true, exercising the BargeIn cancel path."""

    def __init__(self):
        self.started = threading.Event()
        self.finished = threading.Event()

    def run(self, session_init, voice_transcript, requester, **kwargs):
        should_stop = kwargs.get("should_stop")
        self.started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if should_stop is not None and should_stop():
                break
            time.sleep(0.01)
        self.finished.set()
        aborted = should_stop is not None and should_stop()
        status = DecisionStatus.ABORTED if aborted else DecisionStatus.REQUEST_READY
        return SimpleNamespace(
            status=status,
            outcome=SimpleNamespace(message="用户打断，已停止探索。" if aborted else "done",
                                    clarification_question=None, clarification_candidates=(),
                                    additional_budget_bytes=0),
            final_reveal=None, clarification_question=None, clarification_candidates=(),
            additional_budget_bytes=0, rounds=1, progress_hints=(), status_history=(status.value,),
        )


class StaticModel:
    """VLM/OCR fake returning one fixed Observation."""

    def __init__(self, observation):
        self.observation = observation
        self.calls = 0

    def analyze(self, image, *, question, target_hint=None):
        self.calls += 1
        return self.observation

    def recognize(self, image, *, question, target_hint=None):
        self.calls += 1
        return self.observation


class FixedLocator:
    def __init__(self, bbox=(0.65, 0.07, 0.95, 0.34)):
        self.bbox = bbox

    def locate(self, session_id, target_text, attribute, spatial_description, thumbnail):
        return self.bbox


def build_explorer(observation, locator_bbox=(0.65, 0.07, 0.95, 0.34)):
    memory = MemoryEngine()
    perception = PerceptionEngine(vlm_client=StaticModel(observation), ocr_client=StaticModel(observation))
    decision = DecisionEngine(memory=memory, locator=FixedLocator(locator_bbox))
    explorer = SessionExplorer(decision=decision, memory=memory, perception=perception)
    return explorer, memory


class AgentBridgeTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        session = self.client.post("/api/sessions", json={
            "scene_id": "electronics_lab_01", "control_mode": "autonomous",
            "voice_mode": "mute", "budget_bytes": 10240,
        }).json()
        self.session_id = session["session_id"]
        self.initial_used = session["used_bytes"]

    def test_agent_endpoint_returns_agent_result_and_reveal_request(self):
        fake = FakeExplorer()
        self.app.state.agent_bridge._explorer = fake
        response = self.client.post(f"/api/sessions/{self.session_id}/agent/explore",
                                    json={"text": "右上角第三个仪表的电压是多少？"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["type"], "AgentResult")
        self.assertEqual(body["status"], "final_reveal_ready")
        self.assertEqual(body["answer_text"], "12.36V")
        self.assertFalse(body["abstained"])
        self.assertEqual(body["rounds"], 1)
        self.assertIsNotNone(body["reveal_request"])
        self.assertEqual(body["reveal_request"]["answer_text"], "12.36V")
        self.assertEqual(body["voice_transcript"]["intent_type"], "visual_qa")
        self.assertGreaterEqual(body["latency_ms"], 0)
        call = fake.calls[0]
        # Current ledger and gateway-only extension fields are passed through safely.
        self.assertEqual(call["session_init"]["used_bytes"], self.initial_used)
        self.assertNotIn("hotspots", call["session_init"])
        self.assertNotIn("traditional_baseline_10kb", call["session_init"])
        self.assertEqual(call["transcript"]["text"], "右上角第三个仪表的电压是多少？")

    def test_agent_endpoint_validates_input_and_session(self):
        self.app.state.agent_bridge._explorer = FakeExplorer()
        no_text = self.client.post(f"/api/sessions/{self.session_id}/agent/explore", json={})
        self.assertEqual(no_text.status_code, 400)
        missing = self.client.post("/api/sessions/does-not-exist/agent/explore", json={"text": "电压是多少"})
        self.assertEqual(missing.status_code, 404)

    def test_websocket_agent_explore_pushes_progress_then_result(self):
        self.app.state.agent_bridge._explorer = FakeExplorer()
        with self.client.websocket_connect(f"/ws/sessions/{self.session_id}") as websocket:
            first = websocket.receive_json()
            self.assertEqual(first["type"], "SessionState")
            websocket.send_json({"type": "AgentExplore", "text": "右上角第三个仪表的电压是多少？"})
            messages = []
            while True:
                message = websocket.receive_json()
                messages.append(message)
                if message["type"] == "AgentResult":
                    break
        types = [message["type"] for message in messages]
        self.assertIn("ProgressHint", types)
        self.assertEqual(types[-1], "AgentResult")
        result = messages[-1]
        self.assertEqual(result["status"], "final_reveal_ready")
        self.assertEqual(result["answer_text"], "12.36V")

    def test_gateway_packet_extensions_and_cache_hit_validate_in_receiver(self):
        from receiver.decision.models import validate_region_packet as decision_packet
        from receiver.perception import validate_region_packet as perception_packet

        manager = self.app.state.manager
        requester = _SyncManagerRequester(manager, self.session_id)
        request = {"type": "RegionRequest", "session_id": self.session_id, "round_index": 1,
                   "requester": "autonomous", "bbox_norm": [0.65, 0.07, 0.95, 0.34],
                   "max_bytes": 1800, "quality_hint": 72, "visual_mode": "color",
                   "reason": "test", "copilot_confirmed": True, "progress_tts_short": "定位"}
        first = requester(request)
        second = requester(request)
        self.assertTrue(first["accepted"])
        self.assertFalse(first["cache_hit"])
        self.assertNotIn("suggested_topup_bytes", first)
        decision_packet(first, self.session_id)
        perception_packet(first)
        # The wire crop is empty. Only the receiver rehydrates it.
        self.assertTrue(second["cache_hit"])
        self.assertEqual(second["crop"], first["crop"])
        self.assertEqual(second["used_bytes"], first["used_bytes"])
        wire = manager.get_session(self.session_id).steps[-1]
        self.assertEqual(wire.crop.encoded_bytes, 0)
        self.assertEqual(wire.crop.data_base64, "")
        decision_packet(second, self.session_id)
        perception_packet(second)

    def test_copilot_proposal_then_confirm_reuses_candidate_and_original_transcript(self):
        session = self.client.post("/api/sessions", json={
            "scene_id": "electronics_lab_01", "control_mode": "copilot",
            "voice_mode": "mute", "budget_bytes": 10240,
        }).json()
        session_id = session["session_id"]
        fake = CopilotFakeExplorer()
        self.app.state.agent_bridge._explorer = fake

        first = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                 json={"text": "右上角仪表的电压是多少？"})
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["status"], "copilot_confirmation_required")
        self.assertIsNone(body["final_reveal"])
        self.assertIsNone(body["reveal_request"])
        proposed = body["proposed_request"]
        self.assertIsNotNone(proposed)
        self.assertFalse(proposed["copilot_confirmed"])
        self.assertEqual(proposed["requester"], "copilot")
        self.assertEqual(proposed["bbox_norm"], [0.65, 0.07, 0.95, 0.34])
        self.assertIsNone(fake.calls[0]["kwargs"]["copilot_candidate"])

        second = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                  json={"text": "确认", "copilot_confirmed": True})
        self.assertEqual(second.status_code, 200, second.text)
        confirmed = second.json()
        self.assertEqual(confirmed["status"], "final_reveal_ready")
        self.assertEqual(confirmed["answer_text"], "12.36V")
        call = fake.calls[1]
        self.assertTrue(call["kwargs"]["copilot_confirmed"])
        self.assertEqual(call["kwargs"]["copilot_candidate"]["bbox_norm"], proposed["bbox_norm"])
        # Confirmation resumes the original question, not the word "确认".
        self.assertEqual(call["transcript"]["text"], "右上角仪表的电压是多少？")

        # A following unrelated turn must not reuse the consumed candidate.
        self.client.post(f"/api/sessions/{session_id}/agent/explore", json={"text": "另一个问题"})
        self.assertIsNone(fake.calls[2]["kwargs"]["copilot_candidate"])

    def test_websocket_barge_in_cancels_active_agent_explore(self):
        blocking = BlockingExplorer()
        self.app.state.agent_bridge._explorer = blocking
        with self.client.websocket_connect(f"/ws/sessions/{self.session_id}") as websocket:
            self.assertEqual(websocket.receive_json()["type"], "SessionState")
            websocket.send_json({"type": "AgentExplore", "text": "右上角仪表的电压是多少？"})
            self.assertTrue(blocking.started.wait(3.0), "explorer did not start")
            websocket.send_json({"type": "BargeIn"})
            messages = []
            seen_ack = seen_result = False
            while not (seen_ack and seen_result):
                message = websocket.receive_json()
                messages.append(message)
                seen_ack = seen_ack or message["type"] == "BargeInAck"
                seen_result = seen_result or message["type"] == "AgentResult"
        ack = next(message for message in messages if message["type"] == "BargeInAck")
        self.assertTrue(ack["agent_interrupted"])
        result = next(message for message in messages if message["type"] == "AgentResult")
        self.assertEqual(result["status"], "aborted")
        self.assertIsNone(result["final_reveal"])

    def test_copilot_confirmation_without_text_reuses_pending_candidate(self):
        session = self.client.post("/api/sessions", json={
            "scene_id": "electronics_lab_01", "control_mode": "copilot",
            "voice_mode": "mute", "budget_bytes": 10240,
        }).json()
        session_id = session["session_id"]
        fake = CopilotFakeExplorer()
        self.app.state.agent_bridge._explorer = fake
        first = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                 json={"text": "右上角仪表的电压是多少？"})
        self.assertEqual(first.json()["status"], "copilot_confirmation_required")
        # A UI confirmation may send only the flag, without repeating the question.
        second = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                  json={"copilot_confirmed": True})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["status"], "final_reveal_ready")
        call = fake.calls[1]
        self.assertEqual(call["transcript"]["text"], "右上角仪表的电压是多少？")
        self.assertEqual(call["kwargs"]["copilot_candidate"]["bbox_norm"], [0.65, 0.07, 0.95, 0.34])

    def test_barge_in_without_active_run_reports_not_interrupted(self):
        self.assertFalse(self.app.state.agent_bridge.cancel("unknown-session"))
        with self.client.websocket_connect(f"/ws/sessions/{self.session_id}") as websocket:
            self.assertEqual(websocket.receive_json()["type"], "SessionState")
            websocket.send_json({"type": "BargeIn"})
            ack = websocket.receive_json()
        self.assertEqual(ack["type"], "BargeInAck")
        self.assertFalse(ack["agent_interrupted"])

    def test_budget_topup_then_same_question_continues_and_answers(self):
        from receiver.decision.budget_policy import BudgetPolicy

        observation = Observation(target="仪表", answer="12.36V", bbox_norm=(0.2, 0.2, 0.8, 0.8),
                                  confidence=0.99, evidence_text="12.36V")
        explorer, _ = build_explorer(observation)
        # Force a high minimum request threshold to exercise the top-up recovery path on a 1KB session.
        explorer.decision.budget_policy = BudgetPolicy(minimum_request_bytes=768)
        self.app.state.agent_bridge._explorer = explorer
        session = self.client.post("/api/sessions", json={
            "scene_id": "electronics_lab_01", "control_mode": "autonomous",
            "voice_mode": "mute", "budget_bytes": 1024, "experiment": True,
        }).json()
        session_id = session["session_id"]
        first = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                 json={"text": "仪表的电压是多少？"})
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        self.assertIn(first_body["status"], {"additional_budget_required", "budget_exhausted"})
        self.assertEqual(first_body["final_reveal"]["status"], "abstained")
        self.assertGreater(first_body["additional_budget_bytes"], 0)

        topup = self.client.post(f"/api/sessions/{session_id}/budget/topup",
                                 json={"additional_bytes": 4096, "confirmed_by":"click"})
        self.assertEqual(topup.status_code, 200, topup.text)

        second = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                  json={"text": "仪表的电压是多少？"})
        self.assertEqual(second.status_code, 200, second.text)
        second_body = second.json()
        self.assertEqual(second_body["status"], "final_reveal_ready")
        self.assertEqual(second_body["final_reveal"]["status"], "answered")
        self.assertEqual(second_body["answer_text"], "12.36V")
        self.assertEqual(second_body["rounds"], 1)

    def test_low_budget_1kb_and_2kb_fetch_crop_without_repeat_rejections(self):
        for budget in (1024, 2048):
            observation = Observation(target="仪表", answer="12.36V", bbox_norm=(0.2, 0.2, 0.8, 0.8),
                                      confidence=0.99, evidence_text="12.36V")
            explorer, _ = build_explorer(observation)
            self.app.state.agent_bridge._explorer = explorer
            session = self.client.post("/api/sessions", json={
                "scene_id": "electronics_lab_01", "control_mode": "autonomous",
                "voice_mode": "mute", "budget_bytes": budget, "experiment": True,
            }).json()
            sid = session["session_id"]
            resp = self.client.post(f"/api/sessions/{sid}/agent/explore",
                                    json={"text": "仪表的电压是多少？"})
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.json()
            self.assertEqual(body["status"], "final_reveal_ready")
            self.assertEqual(body["answer_text"], "12.36V")
            self.assertEqual(body["rounds"], 1)
            self.assertLessEqual(body["final_reveal"]["summary_metrics"]["total_used_bytes"], budget)

    def test_clarification_followup_by_label_answers_same_session(self):
        observation = Observation(target="仪表", answer="12.36V", bbox_norm=(0.2, 0.2, 0.8, 0.8),
                                  confidence=0.99, evidence_text="12.36V")
        explorer, memory = build_explorer(observation)
        self.app.state.agent_bridge._explorer = explorer
        session = self.client.post("/api/sessions", json={
            "scene_id": "electronics_lab_01", "control_mode": "autonomous",
            "voice_mode": "mute", "budget_bytes": 10240,
        }).json()
        session_id = session["session_id"]
        from communication.receiver_bridge import decision_input
        memory.start_session(decision_input(self.app.state.manager.get_session(session_id).init_payload))
        memory.remember_object(session_id, object_id="a", label="电压表A",
                               bbox_norm=(0.1, 0.1, 0.4, 0.4), confidence=0.95)
        memory.remember_object(session_id, object_id="b", label="电压表B",
                               bbox_norm=(0.2, 0.2, 0.5, 0.5), confidence=0.95)

        first = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                 json={"text": "这个的电压是多少？", "pointer_hint": [0.3, 0.3]})
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        self.assertEqual(first_body["status"], "clarification_required")
        self.assertEqual(len(first_body["clarification_candidates"]), 2)
        self.assertIn("电压表A", first_body["clarification_question"])

        second = self.client.post(f"/api/sessions/{session_id}/agent/explore",
                                  json={"text": "电压表A"})
        self.assertEqual(second.status_code, 200, second.text)
        second_body = second.json()
        self.assertEqual(second_body["status"], "final_reveal_ready")
        self.assertEqual(second_body["final_reveal"]["status"], "answered")
        self.assertEqual(second_body["answer_text"], "12.36V")

    def test_confirm_requires_pending_and_frozen_session_rejects_agent(self):
        url = f"/api/sessions/{self.session_id}"
        fake = FakeExplorer()
        self.app.state.agent_bridge._explorer = fake
        self.assertEqual(self.client.post(url+"/agent/explore",
            json={"text": "确认", "copilot_confirmed": True}).status_code, 400)
        self.assertEqual(self.client.post(url+"/reveal", json={
            "status":"abstained", "abstained":True, "abstention_reason":"无证据"}).status_code, 200)
        self.assertEqual(self.client.post(url+"/agent/explore", json={"text":"电压？"}).status_code, 400)
        self.assertFalse(fake.calls)

    def test_health_reports_agent_configuration_without_keys(self):
        body = self.client.get("/api/health").json()
        self.assertIn("agent", body)
        self.assertIn("vlm", body["agent"])
        self.assertNotIn("api_key", str(body["agent"]).replace("api_key_configured", ""))


if __name__ == "__main__":
    unittest.main()
