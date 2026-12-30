"""Free edge-tts TTS + Groq Whisper ASR: offline tests (mocked, no network)."""
import asyncio
import base64
import io
import os
import sys
import types
import unittest
import wave
from unittest.mock import patch

import communication.gateway as gwmod
from communication.config import GatewaySettings, load_settings
from communication.gateway import ExternalModelGateway
from communication.server import create_app
from fastapi.testclient import TestClient

ENDPOINT = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"


def _wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 1600)
    return base64.b64encode(buf.getvalue()).decode()


def _groq_settings() -> GatewaySettings:
    return GatewaySettings(
        asr_provider="whisper-large-v3-turbo",
        asr_api_key="gsk_test_key",
        asr_base_url="https://api.groq.com/openai/v1",
        tts_provider="edge-tts",
        tts_voice="zh-CN-XiaoxiaoNeural",
        tts_timeout_seconds=5.0,
    )


class EdgeTtsGatewayTest(unittest.TestCase):
    def test_edge_tts_success_without_key(self):
        captured = {}

        class FakeCommunicate:
            def __init__(self, text, voice=None):
                captured["text"] = text
                captured["voice"] = voice

            async def stream(self):
                yield {"type": "WordBoundary", "text": "电压"}
                yield {"type": "audio", "data": b"fake-mp3-bytes"}

        gw = ExternalModelGateway(_groq_settings())
        fake_mod = types.SimpleNamespace(Communicate=FakeCommunicate)
        with patch.dict(sys.modules, {"edge_tts": fake_mod}):
            result = asyncio.run(gw.synthesize("电压 12.36V"))
        self.assertEqual(result["provider"], "edge-tts")
        self.assertEqual(result["audio_bytes"], len(b"fake-mp3-bytes"))
        self.assertEqual(base64.b64decode(result["audio_base64"]), b"fake-mp3-bytes")
        self.assertIsInstance(result["ttfa_ms"], int)
        self.assertEqual(captured["voice"], "zh-CN-XiaoxiaoNeural")
        self.assertIn("12.36", captured["text"])

    def test_edge_tts_timeout_falls_back_without_raising(self):
        class SlowCommunicate:
            def __init__(self, text, voice=None):
                pass

            async def stream(self):
                await asyncio.sleep(10)
                yield {"type": "audio", "data": b"late"}

        settings = _groq_settings()
        object.__setattr__(settings, "tts_timeout_seconds", 0.2)
        gw = ExternalModelGateway(settings)
        fake_mod = types.SimpleNamespace(Communicate=SlowCommunicate)
        with patch.dict(sys.modules, {"edge_tts": fake_mod}):
            with self.assertLogs("communication.gateway", level="WARNING") as logs:
                result = asyncio.run(gw.synthesize("电压 12.36V"))
        self.assertEqual(result["provider"], "browser_speech_synthesis")
        self.assertIsNone(result["audio_base64"])
        joined = "\n".join(logs.output)
        self.assertIn("speech_tts_edge_failed reason=timeout", joined)

    def test_edge_tts_missing_package_logs_safe_label(self):
        class MissingCommunicate:
            def __init__(self, text, voice=None):
                raise ModuleNotFoundError("No module named 'edge_tts'", name="edge_tts")

        gw = ExternalModelGateway(_groq_settings())
        fake_mod = types.SimpleNamespace(Communicate=MissingCommunicate)
        with patch.dict(sys.modules, {"edge_tts": fake_mod}):
            with self.assertLogs("communication.gateway", level="WARNING") as logs:
                result = asyncio.run(gw.synthesize("电压 12.36V"))
        self.assertEqual(result["provider"], "browser_speech_synthesis")
        self.assertIn("reason=edge_tts_missing", "\n".join(logs.output))

    def test_offline_never_triggers_edge_tts_and_health_stays_unconfigured(self):
        class ExplodingCommunicate:
            def __init__(self, text, voice=None):
                raise AssertionError("edge-tts must not run offline")

        settings = GatewaySettings(offline=True, tts_provider="edge-tts")
        self.assertFalse(settings.tts_configured)
        self.assertEqual(settings.public_status()["tts_provider"], "edge-tts")
        self.assertFalse(settings.public_status()["tts_configured"])
        gw = ExternalModelGateway(settings)
        fake_mod = types.SimpleNamespace(Communicate=ExplodingCommunicate)
        with patch.dict(sys.modules, {"edge_tts": fake_mod}):
            result = asyncio.run(gw.synthesize("电压 12.36V"))
        self.assertEqual(result["provider"], "browser_speech_synthesis")


class GroqAsrHttpTest(unittest.TestCase):
    def test_groq_whisper_post_shape_and_hotword_correction(self):
        captured = {}

        class FakeResp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"text": "万用标显示12.36伏"}

        class FakeClient:
            def __init__(self, timeout=None):
                captured["timeout"] = timeout

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, headers=None, files=None, data=None):
                captured.update(url=url, headers=headers, files=files, data=data)
                return FakeResp()

        gw = ExternalModelGateway(_groq_settings())
        with patch.object(gwmod.httpx, "AsyncClient", FakeClient):
            result = asyncio.run(gw.transcribe(
                audio_base64=_wav_b64(), mime_type="audio/webm"))
        self.assertTrue(captured["url"].endswith("/audio/transcriptions"))
        self.assertEqual(captured["headers"]["Authorization"], "Bearer gsk_test_key")
        filename, _payload, ctype = captured["files"]["file"]
        self.assertEqual(filename, "audio.webm")
        self.assertEqual(ctype, "audio/webm")
        self.assertEqual(captured["data"]["model"], "whisper-large-v3-turbo")
        self.assertEqual(captured["data"]["language"], "zh")
        self.assertEqual(result["raw_asr_text"], "万用标显示12.36伏")
        self.assertIn("万用表", result["text"])
        self.assertTrue(result["hotword_corrected"])


class FreeSchemeConfigTest(unittest.TestCase):
    def test_groq_plus_edge_loads_without_endpoint_conflict(self):
        file_vars = {
            "ASR_PROVIDER": "whisper-large-v3-turbo",
            "ASR_BASE_URL": "https://api.groq.com/openai/v1",
            "ASR_API_KEY": "gsk_test_key",
            "TTS_PROVIDER": " Edge-TTS ",
            "TTS_VOICE": "zh-CN-XiaoxiaoNeural",
        }
        with patch.dict(os.environ, {}, clear=True), \
                patch("communication.config._parse_env_file", return_value=file_vars):
            settings = load_settings()
        self.assertIsNone(settings.speech)
        status = settings.public_status()
        self.assertEqual(status["tts_provider"], "edge-tts")
        self.assertTrue(status["tts_configured"])
        self.assertEqual(status["asr_provider"], "whisper-large-v3-turbo")
        self.assertTrue(status["asr_configured"])
        self.assertTrue(ExternalModelGateway(settings).module_status()["tts_ready"])

    def test_offline_load_settings_keeps_tts_unconfigured(self):
        with patch.dict(os.environ, {"LASTPIXEL_OFFLINE": "1"}, clear=True), \
                patch("communication.config._parse_env_file", side_effect=AssertionError):
            settings = load_settings()
        self.assertTrue(settings.offline)
        self.assertFalse(settings.tts_configured)
        self.assertFalse(settings.public_status()["tts_configured"])

    def test_dashscope_config_still_wins_and_reports_dashscope(self):
        file_vars = {
            "ASR_ENDPOINT": ENDPOINT, "TTS_ENDPOINT": ENDPOINT,
            "ASR_API_KEY": "sk-asr", "TTS_API_KEY": "sk-tts",
            "ASR_MODEL": "paraformer-realtime-v2",
            "TTS_VOICE": "longxiaochun_v2",
            "SPEECH_TIMEOUT_MS": "15000",
            "TTS_PROVIDER": "edge-tts",
        }
        with patch.dict(os.environ, {}, clear=True), \
                patch("communication.config._parse_env_file", return_value=file_vars):
            settings = load_settings()
        self.assertIsNotNone(settings.speech)
        status = settings.public_status()
        self.assertEqual(status["tts_provider"], "dashscope")
        self.assertTrue(status["tts_configured"])


class HealthEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(settings=_groq_settings())
        cls.client = TestClient(cls.app)

    def test_health_reports_edge_tts_configured_without_key_leak(self):
        body = self.client.get("/api/health").json()
        gw = body["gateway"]
        self.assertEqual(gw["tts_provider"], "edge-tts")
        self.assertTrue(gw["tts_configured"])
        self.assertEqual(gw["asr_provider"], "whisper-large-v3-turbo")
        self.assertNotIn("gsk_test_key", str(body))


if __name__ == "__main__":
    unittest.main()
