"""Gateway <-> Role #4 bridge tests (no real model required)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from communication.agent_bridge import AgentBridge, _SyncManagerRequester
from communication.schemas import CreateSessionRequest
from communication.server import create_app
from receiver.decision import DecisionStatus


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
        self.assertEqual(call["session_init"]["used_bytes"], 1248)
        self.assertIn("hotspots", call["session_init"])
        self.assertIn("traditional_baseline_10kb", call["session_init"])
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
        self.assertIn("suggested_topup_bytes", first)
        decision_packet(first, self.session_id)
        perception_packet(first)
        # Cache hits reuse data_base64 with encoded_bytes=0 (zero bytes charged).
        self.assertTrue(second["cache_hit"])
        self.assertEqual(second["crop"]["encoded_bytes"], 0)
        decision_packet(second, self.session_id)
        perception_packet(second)

    def test_health_reports_agent_configuration_without_keys(self):
        body = self.client.get("/api/health").json()
        self.assertIn("agent", body)
        self.assertIn("vlm", body["agent"])
        self.assertNotIn("api_key", str(body["agent"]).replace("api_key_configured", ""))


if __name__ == "__main__":
    unittest.main()
