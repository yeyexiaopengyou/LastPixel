"""Unit & integration test suite for Role #3 (Sender + Communication Gateway) aligned with docs/INTERFACES.md."""

from __future__ import annotations

import asyncio
import base64
import threading
from unittest.mock import patch
import io
import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from communication.budget import DEFAULT_BUDGET_BYTES, OverBudgetError, VisualBudgetLedger
from communication.gateway import fallback_normalize_spoken_text, fallback_route_voice_intent
from communication.server import SAMPLE_REPLAYS_PATH, create_app
from sender.vault import RawImageVault


class TestSenderAndBudget(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.vault = RawImageVault(preload_builtins=True)

    def test_physical_isolation_blocks_unrevealed_ground_truth(self) -> None:
        with self.assertRaises(PermissionError):
            self.vault.export_ground_truth_for_reveal("electronics_lab_01", reveal_authorized=False)

        gt = self.vault.export_ground_truth_for_reveal("electronics_lab_01", reveal_authorized=True)
        self.assertGreater(gt.encoded_bytes, 5000)

    def test_group_a_traditional_baseline_strictly_within_budget(self) -> None:
        for budget in (10240, 5120, 2048):
            for fmt in ("jpeg", "webp"):
                enc = self.vault.encode_traditional_baseline("electronics_lab_01", budget_bytes=budget, fmt=fmt)
                self.assertLessEqual(enc.encoded_bytes, budget)
                self.assertGreater(enc.encoded_bytes, 0)
                decoded = Image.open(io.BytesIO(enc.data))
                self.assertGreaterEqual(decoded.width, 24)

    def test_multi_visual_modes_color_grayscale_binary(self) -> None:
        for mode in ("color", "grayscale", "binary"):
            enc = self.vault.crop_region(
                "electronics_lab_01",
                bbox_norm=[0.68, 0.13, 0.91, 0.28],
                max_bytes=1800,
                visual_mode=mode,
                fmt="webp",
            )
            self.assertEqual(enc.visual_mode, mode)
            self.assertLessEqual(enc.encoded_bytes, 1800)

    def test_phase2_smart_sender_hotspots_normalized(self) -> None:
        hotspots = self.vault.detect_hotspots("equipment_nameplate_01", max_candidates=5)
        self.assertGreaterEqual(len(hotspots), 1)
        for hs in hotspots:
            x1, y1, x2, y2 = hs.bbox_norm
            self.assertTrue(0.0 <= x1 < x2 <= 1.0)
            self.assertTrue(0.0 <= y1 < y2 <= 1.0)

    def test_exact_1byte_ledger_and_hard_over_budget_rejection(self) -> None:
        with self.assertRaises(ValueError):
            VisualBudgetLedger(budget_bytes=10241)
        with self.assertRaises(ValueError):
            VisualBudgetLedger().topup(512, "voice")
        ledger = VisualBudgetLedger(budget_bytes=DEFAULT_BUDGET_BYTES, experiment=True)
        billed = ledger.charge("thumbnail", encoded_bytes=1216, meta_bytes=12)
        self.assertEqual(billed, 1228)
        self.assertEqual(ledger.remaining_bytes, 9012)

        with self.assertRaises(OverBudgetError) as ctx:
            ledger.charge("region_patch", encoded_bytes=9000, meta_bytes=20, count_as_request=True)
        self.assertEqual(ctx.exception.shortfall_bytes, 8)
        self.assertEqual(ledger.used_bytes, 1228)
        self.assertEqual(ledger.snapshot().over_budget_rejections, 1)

        ledger.topup(additional_bytes=1024, confirmed_by="voice")
        ledger.charge("region_patch", encoded_bytes=9000, meta_bytes=20, count_as_request=True)
        self.assertEqual(ledger.used_bytes, 10248)

    def test_spoken_normalization_and_intent_routing(self) -> None:
        norm = fallback_normalize_spoken_text("电压 12.36V，电流 0.48A，芯片 STM32F103C8T6")
        self.assertIn("12.36 伏", norm)
        self.assertIn("0.48 安", norm)
        self.assertIn("S T M 3 2 F 1 0 3 C 8 T 6", norm)
        self.assertEqual(fallback_route_voice_intent("右上角第三个仪表的电压是多少？"), "visual_qa")
        self.assertEqual(fallback_route_voice_intent("看它旁边那个并放大"), "spatial_copilot")
        self.assertEqual(fallback_route_voice_intent("把预算设为 5KB 并切换模式"), "system_control")


class TestCommunicationServerContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()
        cls.client = TestClient(cls.app)

    def test_lab_demo_uses_real_budget(self):
        with self.client.websocket_connect("/ws/demo") as ws:
            ws.send_json({"type": "RunDemo"})
            item = ws.receive_json()
        self.assertTrue(item["simulated"])
        self.assertEqual(item["final_reveal"]["answer_text"], "12.36V")
        self.assertTrue(item["steps"][0]["accepted"])
        metrics = item["final_reveal"]["summary_metrics"]
        self.assertEqual(metrics["total_used_bytes"], item["steps"][-1]["used_bytes"])
        self.assertGreater(metrics["total_used_bytes"], item["session_init"]["used_bytes"])
        self.assertEqual(metrics["total_used_bytes"] + metrics["remaining_bytes"], 10240)

    def test_health_and_scenes_never_leak_keys_or_paths(self) -> None:
        health = self.client.get("/api/health").json()
        self.assertEqual(health["budget_standard_bytes"], 10240)
        self.assertNotIn("vlm_api_key", json.dumps(health).lower())

        scenes = self.client.get("/api/scenes").json()["scenes"]
        self.assertGreaterEqual(len(scenes), 3)
        for s in scenes:
            self.assertNotIn("path", s)
            self.assertNotIn("file_path", s)

    def test_rest_end_to_end_contract_budget_cache_voice_and_reveal(self) -> None:
        init = self.client.post(
            "/api/sessions",
            json={
                "scene_id": "electronics_lab_01",
                "control_mode": "autonomous",
                "voice_mode": "full",
                "budget_bytes": 5120,
                "experiment": True,
                "smart_sender_enabled": True,
                "thumbnail_target_bytes": 1100,
            },
        ).json()
        self.assertEqual(init["type"], "SessionInit")
        self.assertEqual(init["scene_type"], "electronics_lab")
        self.assertLessEqual(init["traditional_baseline_10kb"]["encoded_bytes"], 5120)
        self.assertNotIn("ground_truth_image_base64", init)
        sid = init["session_id"]
        used_init = init["used_bytes"]

        # Voice traffic stays strictly separated from 10KB visual budget
        fake_audio = base64.b64encode(b"RIFF" + b"\x00" * 4096).decode("ascii")
        vt = self.client.post(
            f"/api/sessions/{sid}/voice/transcribe",
            json={

                "audio_duration_ms": 2200,
                "text_fallback": "右上角第三个仪表的电压是多少？",
                "pointer_hint": [0.78, 0.21],
            },
        ).json()
        self.assertEqual(vt["type"], "VoiceTranscript")
        self.assertEqual(vt["pointer_hint"], [0.78, 0.21])
        st = self.client.get(f"/api/sessions/{sid}").json()
        self.assertEqual(st["budget"]["used_bytes"], used_init)
        self.assertEqual(st["voice_telemetry"]["asr_audio_bytes"], 0)
        bad = self.client.post(f"/api/sessions/{sid}/voice/transcribe",
                               json={"audio_base64": fake_audio, "mime_type": "audio/wav"})
        self.assertEqual(bad.status_code, 422)

        # Accepted ROI request
        r1 = self.client.post(
            f"/api/sessions/{sid}/region",
            json={
                "round_index": 1,
                "requester": "autonomous",
                "bbox_norm": [0.68, 0.13, 0.91, 0.28],
                "max_bytes": 1800,
                "visual_mode": "color",
                "format": "webp",
                "reason": "读取电压",
            },
        ).json()
        self.assertEqual(r1["type"], "RegionPacket")
        self.assertTrue(r1["accepted"])
        self.assertFalse(r1["cache_hit"])
        billed1 = r1["crop"]["encoded_bytes"] + r1["crop"]["meta_bytes"]
        self.assertEqual(r1["used_bytes"], used_init + billed1)

        # Cache hit -> 0 bytes billed
        r2 = self.client.post(
            f"/api/sessions/{sid}/region",
            json={
                "round_index": 2,
                "requester": "autonomous",
                "bbox_norm": [0.68, 0.13, 0.91, 0.28],
                "max_bytes": 1600,
                "visual_mode": "color",
                "format": "webp",
                "reason": "缓存复用",
            },
        ).json()
        self.assertTrue(r2["accepted"])
        self.assertTrue(r2["cache_hit"])
        self.assertEqual(r2["crop"]["encoded_bytes"], 0)
        self.assertEqual(r2["crop"]["data_base64"], "")
        self.assertEqual(r2["cache_round"], 1)
        self.assertEqual(r2["used_bytes"], r1["used_bytes"])

        # Over-budget hard rejection -> 0 bytes deducted
        r3 = self.client.post(
            f"/api/sessions/{sid}/region",
            json={
                "round_index": 3,
                "requester": "autonomous",
                "bbox_norm": [0.05, 0.05, 0.95, 0.95],
                "max_bytes": 4800,
                "visual_mode": "color",
                "format": "jpeg",
                "reason": "超预算测试",
            },
        ).json()
        self.assertFalse(r3["accepted"])
        self.assertIsNone(r3["crop"])
        self.assertIsNotNone(r3["reject_reason"])
        self.assertEqual(r3["used_bytes"], r1["used_bytes"])

        # Topup + FinalReveal releases Ground Truth
        self.client.post(
            f"/api/sessions/{sid}/budget/topup",
            json={"additional_bytes": 2048, "confirmed_by": "voice"},
        )
        rev = self.client.post(
            f"/api/sessions/{sid}/reveal",
            json={
                "answer_text": "电压为 12.36V（直流模式）",
                "evidence_bbox_norm": [0.68, 0.13, 0.91, 0.28],
                "confidence": 0.96,
            },
        ).json()
        self.assertEqual(rev["type"], "FinalReveal")
        self.assertIn("12.36 伏", rev["speech_output"]["spoken_script"])
        self.assertGreater(len(rev["ground_truth_image_base64"]), 1000)

    def test_receiver_projection_and_cache(self):
        from communication.receiver_bridge import decision_input
        from communication.schemas import CreateSessionRequest, RegionRequest
        from receiver.decision import SessionManagerRequester
        from receiver.decision.models import validate_session_init, validate_region_packet
        manager = self.app.state.manager
        init = manager.create_session(CreateSessionRequest())
        projected = decision_input(init)
        self.assertNotIn("traditional_baseline_10kb", projected)
        self.assertNotIn("hotspots", projected)
        validate_session_init(projected)
        requester = SessionManagerRequester(manager, init.session_id, RegionRequest)
        req = dict(bbox_norm=[.15,.15,.7,.7],round_index=1)
        first = asyncio.run(requester(req))
        second = asyncio.run(requester(dict(req,round_index=2)))
        for packet in (first,second):
            validate_region_packet(packet, init.session_id)
        self.assertTrue(second["cache_hit"])
        from receiver.perception.input_validation import validate_region_packet as visual
        self.assertEqual(visual(first), visual(second))
        self.assertEqual(first["crop"],second["crop"])
        self.assertEqual(first["used_bytes"],second["used_bytes"])
        self.assertEqual(manager.get_session(init.session_id).steps[-1].crop.data_base64,"")

    def test_speech_settings(self):
        import os
        from communication.config import load_settings
        with patch.dict(os.environ, {"LASTPIXEL_OFFLINE":"1"}, clear=True), \
                patch("communication.config._parse_env_file", side_effect=AssertionError):
            self.assertIsNone(load_settings().speech)
        with patch.dict(os.environ, {"ASR_BASE_URL":"wss://invalid"}, clear=True), \
                patch("communication.config._parse_env_file", return_value={}):
            with self.assertRaises(ValueError):
                load_settings()

    def test_caps_confirmation_and_freeze(self):
        client = self.client
        self.assertEqual(client.post("/api/sessions", json={"budget_bytes":10241}).status_code, 422)
        init = client.post("/api/sessions", json={"control_mode":"copilot"}).json()
        url = "/api/sessions/" + init["session_id"]
        for body in ({}, {"answer_text":"guess"}, {"status":"abstained","abstained":True}):
            self.assertEqual(client.post(url+"/reveal",json=body).status_code,422)
        for body in ({"additional_bytes":512},{"additional_bytes":512,"confirmed_by":"click"}):
            self.assertEqual(client.post(url+"/budget/topup",json=body).status_code,422)
        req = dict(bbox_norm=[.1,.1,.6,.6],max_bytes=256,format="jpeg")
        for payload in (req,dict(req,copilot_confirmed=True)):
            pkt = client.post(url+"/region",json=payload).json()
            self.assertFalse(pkt["accepted"])
            self.assertIsNone(pkt["crop"])
            self.assertEqual(pkt["used_bytes"],init["used_bytes"])
        allowed = dict(req,round_index=2,copilot_confirmed=True,max_bytes=2000)
        self.assertTrue(client.post(url+"/region",json=allowed).json()["accepted"])
        self.assertFalse(client.post(url+"/region",json=allowed).json()["accepted"])
        result = client.post(url+"/reveal",json={"answer_text":"12V"}).json()
        self.assertIsNone(result["speech_output"]["ttfa_ms"])
        self.assertEqual(client.post(url+"/reveal",json={"answer_text":"other"}).status_code,422)
        self.assertEqual(client.post(url+"/region",json=allowed).status_code,400)
        self.assertEqual(client.get(url).json()["budget"]["used_bytes"],result["summary_metrics"]["total_used_bytes"])

    def test_barge_in_stops_generation(self):
        sid = self.client.post("/api/sessions",json={}).json()["session_id"]
        started, stopped = threading.Event(), threading.Event()

        async def blocked(**kwargs):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()

        with patch.object(self.app.state.gateway,"synthesize",blocked):
            with self.client.websocket_connect("/ws/sessions/"+sid) as ws:
                ws.receive_json()
                ws.send_json(dict(type="RequestReveal",status="abstained",abstained=True,
                                  abstention_reason="no evidence"))
                self.assertTrue(started.wait(2))
                ws.send_json({"type":"BargeIn"})
                ack = ws.receive_json()
                self.assertEqual(ack["type"],"BargeInAck")
                self.assertTrue(ack["stopped_tts"])
                self.assertTrue(stopped.wait(.5))
                self.assertEqual(ws.receive_json()["type"],"TurnStopped")

    def test_upload_custom_image(self) -> None:
        img = Image.new("RGB", (640, 480), (24, 96, 160))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        resp = self.client.post(
            "/api/scenes/upload",
            json={"image_base64": b64, "scene_name": "自定义上传测试图"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["scene"]["width"], 640)

    def test_websocket_barge_in_and_reveal(self) -> None:
        sid = self.client.post("/api/sessions", json={"scene_id": "industrial_panel_01"}).json()["session_id"]
        with self.client.websocket_connect(f"/ws/sessions/{sid}") as ws:
            self.assertEqual(ws.receive_json()["type"], "SessionState")

            ws.send_json({"type": "VoiceInput", "text": "哪个开关处于开启状态？", "pointer_hint": [0.6, 0.7]})
            vt = ws.receive_json()
            self.assertEqual(vt["type"], "VoiceTranscript")
            self.assertEqual(vt["pointer_hint"], [0.6, 0.7])

            ws.send_json(
                {
                    "type": "RegionRequest",
                    "round_index": 1,
                    "requester": "copilot",
                    "bbox_norm": [0.50, 0.52, 0.70, 0.86],
                    "max_bytes": 2000,
                    "progress_tts_short": "正在确认三号开关",
                }
            )
            hint = ws.receive_json()
            self.assertEqual(hint["type"], "ProgressHint")
            self.assertLessEqual(len(hint["text"]), 12)
            pkt = ws.receive_json()
            self.assertEqual(pkt["type"], "RegionPacket")
            self.assertTrue(pkt["accepted"])

            ws.send_json({"type": "BargeIn"})
            self.assertEqual(ws.receive_json()["type"], "BargeInAck")

            ws.send_json({"type": "RequestReveal", "answer_text": "SW-03 处于 ON 状态", "confidence": 0.98})
            rev = ws.receive_json()
            self.assertEqual(rev["type"], "FinalReveal")
            self.assertGreater(len(rev["ground_truth_image_base64"]), 1000)

    def test_sample_replays_json_conforms_to_repo_contract(self) -> None:
        self.assertTrue(Path(SAMPLE_REPLAYS_PATH).is_file())
        bundle = self.client.get("/api/replays/sample").json()
        self.assertEqual(len(bundle["replays"]), 3)
        for rep in bundle["replays"]:
            self.assertEqual(rep["session_init"]["type"], "SessionInit")
            self.assertGreater(len(rep["session_init"]["thumbnail"]["data_base64"]), 100)
            self.assertGreater(len(rep["session_init"]["traditional_baseline_10kb"]["data_base64"]), 100)
            self.assertLessEqual(rep["session_init"]["traditional_baseline_10kb"]["encoded_bytes"], 10240)
            self.assertGreaterEqual(len(rep["steps"]), 2)
            self.assertEqual(rep["final_reveal"]["type"], "FinalReveal")
            self.assertLessEqual(rep["final_reveal"]["summary_metrics"]["total_used_bytes"], 10240)
            self.assertGreater(len(rep["final_reveal"]["ground_truth_image_base64"]), 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
