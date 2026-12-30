"""Speech failure labels must be secret-free and Render-Logs friendly."""
import asyncio
import base64
import io
import logging
import unittest
import wave
from unittest.mock import patch

from communication.config import GatewaySettings
from communication.gateway import ExternalModelGateway, speech_failure_reason
from receiver.speech.adapters import CloudConfig
from receiver.speech.dashscope_adapter import ProviderError


def _wav_b64() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 1600)
    return base64.b64encode(buf.getvalue()).decode()


def _settings() -> GatewaySettings:
    return GatewaySettings(speech=CloudConfig(
        asr_api_key="sk-test-asr", asr_endpoint="wss://dashscope.aliyuncs.com/api-ws/v1/inference",
        asr_model="paraformer-realtime-v2", tts_api_key="sk-test-tts",
        tts_endpoint="wss://dashscope.aliyuncs.com/api-ws/v1/inference",
        tts_voice="longxiaochun_v2", timeout_ms=15000))


class SpeechFailureReasonTest(unittest.TestCase):
    def test_known_labels(self):
        self.assertEqual(speech_failure_reason(ModuleNotFoundError("x", name="websocket")), "websocket_client_missing")
        self.assertEqual(speech_failure_reason(ModuleNotFoundError("x", name="numpy")), "missing_dependency")
        self.assertEqual(speech_failure_reason(PermissionError("sk-secret")), "authentication_failed")
        self.assertEqual(speech_failure_reason(TimeoutError("sk-secret")), "timeout")
        self.assertEqual(speech_failure_reason(ConnectionError("sk-secret")), "connection_failed")
        self.assertEqual(speech_failure_reason(ProviderError("task_failed")), "provider_task_failed")
        self.assertEqual(speech_failure_reason(ProviderError("websocket_client_missing")), "provider_websocket_client_missing")
        self.assertEqual(speech_failure_reason(ValueError("invalid_pcm")), "invalid_pcm")
        self.assertEqual(speech_failure_reason(ValueError("missing ASR_API_KEY")), "speech_not_configured")

    def test_never_leaks_secret_text(self):
        for exc in (ValueError("bad key sk-1234567890abcdef"), RuntimeError("Bearer sk-1234567890abcdef")):
            label = speech_failure_reason(exc)
            self.assertNotIn("sk-", label)
            self.assertNotIn("Bearer", label)

    def test_tts_dashscope_failure_logs_label_and_falls_back(self):
        class FakeTTS:
            def __init__(self, *a, **k):
                pass

            async def synthesize(self, text):
                raise PermissionError("auth failed for sk-test-tts")
                yield b""

        gw = ExternalModelGateway(_settings())
        with patch("receiver.speech.dashscope_adapter.DashScopeTTS", FakeTTS):
            with self.assertLogs("communication.gateway", level="WARNING") as logs:
                result = asyncio.run(gw.synthesize("电压十二点三六伏"))
        self.assertEqual(result["provider"], "browser_speech_synthesis")
        joined = "\n".join(logs.output)
        self.assertIn("speech_tts_dashscope_failed", joined)
        self.assertIn("reason=authentication_failed", joined)
        self.assertNotIn("sk-test-tts", joined)

    def test_asr_dashscope_failure_logs_missing_websocket(self):
        class FakeASR:
            def __init__(self, *a, **k):
                pass

            async def recognize(self, pcm, hotwords):
                raise ProviderError("websocket_client_missing")
                yield

        gw = ExternalModelGateway(_settings())
        with patch("receiver.speech.dashscope_adapter.DashScopeASR", FakeASR):
            with self.assertLogs("communication.gateway", level="WARNING") as logs:
                with self.assertRaisesRegex(ValueError, "ASR unavailable"):
                    asyncio.run(gw.transcribe(audio_base64=_wav_b64(), mime_type="audio/wav"))
        joined = "\n".join(logs.output)
        self.assertIn("speech_asr_dashscope_failed", joined)
        self.assertIn("reason=provider_websocket_client_missing", joined)


if __name__ == "__main__":
    unittest.main()
