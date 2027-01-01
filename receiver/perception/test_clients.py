"""Tests for the real VLM/OCR clients, .env bootstrap and abstained FinalReveal."""
import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    from receiver.memory.memory_engine import MemoryEngine
    from receiver.perception import (
        NullOCRClient, NullVLMClient, Observation, OpenAICompatibleOCRClient,
        OpenAICompatibleVLMClient, PerceptionConfigError, PerceptionEngine,
        PerceptionRequest, RapidOCRClient, VisualInput, VLMClientError,
        build_perception_engine, check_ollama_vision, create_ocr_client,
        create_vlm_client, describe_perception_config, load_environment,
    )
    from receiver.perception.ocr_client import OCRClientError, _Line, _select
    from receiver.perception.vlm_client import parse_observation
except ModuleNotFoundError:  # relative import when executed inside the package
    from ..memory.memory_engine import MemoryEngine
    from . import (
        NullOCRClient, NullVLMClient, Observation, OpenAICompatibleOCRClient,
        OpenAICompatibleVLMClient, PerceptionConfigError, PerceptionEngine,
        PerceptionRequest, RapidOCRClient, VisualInput, VLMClientError,
        build_perception_engine, check_ollama_vision, create_ocr_client,
        create_vlm_client, describe_perception_config, load_environment,
    )
    from .ocr_client import OCRClientError, _Line, _select
    from .vlm_client import parse_observation


def chat_response(content):
    return {"id": "test", "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}


class FakeTransport:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "payload": payload, "timeout": timeout})
        if self.error:
            raise self.error
        return self.response


class FakeOCR:
    def __init__(self, result):
        self.result = result

    def recognize(self, image, *, question, target_hint=None):
        return self.result


def make_png(text="12.36V"):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (520, 260), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:  # old Pillow
        font = ImageFont.load_default()
    draw.rectangle([150, 45, 380, 170], outline="black", width=5)
    draw.text((170, 70), text, fill="black", font=font)
    draw.text((240, 190), "DC", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def can_make_image():
    try:
        import PIL  # noqa: F401
        import numpy  # noqa: F401

        return True
    except ImportError:
        return False


class VLMClientTests(unittest.TestCase):
    def make_client(self, content, **kwargs):
        transport = FakeTransport(chat_response(content))
        client = OpenAICompatibleVLMClient(
            base_url="http://127.0.0.1:11434/v1",
            model="qwen3-vl:8b-instruct",
            api_key="sk-test-secret",
            timeout_s=5,
            transport=transport,
            **kwargs,
        )
        return client, transport

    def test_openai_vision_payload_and_observation_parsing(self):
        content = json.dumps({
            "target": "数字万用表",
            "answer": "12.36V",
            "text": "12.36V DC",
            "bbox_norm": [0.2, 0.25, 0.75, 0.8],
            "confidence": 0.93,
            "evidence_text": "屏幕显示 12.36V",
            "alternatives": ["12.86V"],
        }, ensure_ascii=False)
        client, transport = self.make_client(content)
        image = VisualInput(b"fake-image", "region_crop", frame_bbox_norm=(0.5, 0.25, 1.0, 0.75), mime_type="image/webp")
        observation = client.analyze(image, question="电压是多少？", target_hint="右上角仪表")
        call = transport.calls[0]
        self.assertEqual(call["url"], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-test-secret")
        self.assertEqual(call["payload"]["model"], "qwen3-vl:8b-instruct")
        self.assertFalse(call["payload"]["stream"])
        self.assertNotIn("response_format", call["payload"])
        self.assertNotIn("sk-test-secret", json.dumps(call["payload"]))
        messages = call["payload"]["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("JSON", messages[0]["content"])
        parts = messages[1]["content"]
        self.assertEqual(parts[1]["type"], "image_url")
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/webp;base64,"))
        self.assertIn("右上角仪表", parts[0]["text"])
        self.assertEqual(observation.target, "数字万用表")
        self.assertEqual(observation.answer, "12.36V")
        self.assertEqual(observation.bbox_norm, (0.2, 0.25, 0.75, 0.8))
        self.assertEqual(observation.confidence, 0.93)
        self.assertEqual(observation.alternatives, ("12.86V",))

    def test_thinking_block_fenced_json_and_percentage_confidence(self):
        content = '<think>先看表盘……可能是12.36</think>\n```json\n{"answer": "12.36V", "bbox_norm": [0.1, 0.2, 0.6, 0.8], "confidence": 95}\n```'
        client, _ = self.make_client(content)
        observation = client.analyze(VisualInput(b"img", "thumbnail"), question="读数", target_hint=None)
        self.assertEqual(observation.answer, "12.36V")
        self.assertEqual(observation.confidence, 0.95)
        self.assertEqual(observation.text, None)

    def test_content_parts_and_json_mode(self):
        response = {"choices": [{"message": {"content": [{"type": "text", "text": '{"answer": "DC", "confidence": 0.8}'}]}}]}
        transport = FakeTransport(response)
        client = OpenAICompatibleVLMClient(base_url="http://localhost:11434/v1", model="m", transport=transport, json_mode=True)
        observation = client.analyze(VisualInput(b"img", "thumbnail"), question="模式")
        self.assertEqual(observation.answer, "DC")
        self.assertEqual(transport.calls[0]["payload"]["response_format"], {"type": "json_object"})
        self.assertNotIn("Authorization", transport.calls[0]["headers"])

    def test_missing_confidence_is_conservative_and_bad_output_raises(self):
        observation = parse_observation('{"answer": "12.36V"}')
        self.assertEqual(observation.confidence, 0.0)
        for content in ("not json at all", '{"answer": "12.36V", "confidence": 200, "bbox_norm": [0, 0, 1, 1]}'):
            with self.subTest(content=content), self.assertRaises(VLMClientError):
                parse_observation(content)
        with self.assertRaises(VLMClientError):  # out-of-range bbox
            parse_observation('{"answer": "12.36V", "confidence": 0.9, "bbox_norm": [0, 0, 1.2, 1]}')

    def test_transport_error_is_raised_as_vlm_error(self):
        transport = FakeTransport(error=OSError("connection refused"))
        client = OpenAICompatibleVLMClient(base_url="http://127.0.0.1:11434/v1", model="m", transport=transport)
        with self.assertRaises(VLMClientError):
            client.analyze(VisualInput(b"img", "thumbnail"), question="q")

    def test_engine_injects_real_client_and_fuses_with_ocr(self):
        vlm_json = json.dumps({"target": "仪表", "answer": "12.36V", "bbox_norm": [0.2, 0.3, 0.8, 0.7], "confidence": 0.96})
        transport = FakeTransport(chat_response(vlm_json))
        vlm = OpenAICompatibleVLMClient(base_url="http://127.0.0.1:11434/v1", model="m", transport=transport)
        ocr = FakeOCR(Observation(answer="12.36V", bbox_norm=(0.2, 0.3, 0.8, 0.7), confidence=0.97))
        engine = PerceptionEngine(vlm_client=vlm, ocr_client=ocr)
        result = engine.perceive(PerceptionRequest("电压是多少？", VisualInput(b"img", "region_crop",
                                                                              frame_bbox_norm=(0.5, 0.25, 1.0, 0.75)), target_hint="仪表"))
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36V")
        self.assertEqual(result.bbox_norm, (0.6, 0.4, 0.9, 0.6))
        self.assertGreaterEqual(result.confidence, 0.85)

    def test_engine_marks_vlm_failure_and_falls_back(self):
        transport = FakeTransport(chat_response("garbage without json"))
        vlm = OpenAICompatibleVLMClient(base_url="http://127.0.0.1:11434/v1", model="m", transport=transport)
        result = PerceptionEngine(vlm_client=vlm).perceive(PerceptionRequest("q", VisualInput(b"img", "thumbnail")))
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertTrue(result.fallback_used)
        self.assertIsNone(result.answer_candidate)


class OllamaGuardTests(unittest.TestCase):
    def test_vision_capability_guard(self):
        good = FakeTransport({"capabilities": ["completion", "vision"]})
        check_ollama_vision("http://127.0.0.1:11434/v1", "qwen3-vl:8b-instruct", transport=good)
        self.assertEqual(good.calls[0]["url"], "http://127.0.0.1:11434/api/show")
        self.assertEqual(good.calls[0]["payload"], {"model": "qwen3-vl:8b-instruct"})
        text_only = FakeTransport({"capabilities": ["completion", "tools", "thinking"]})
        with self.assertRaises(VLMClientError) as caught:
            check_ollama_vision("http://127.0.0.1:11434/v1", "qwen3:8b", transport=text_only)
        self.assertIn("视觉能力", str(caught.exception))
        self.assertIn("qwen3:8b", str(caught.exception))
        unknown = FakeTransport({})
        check_ollama_vision("http://127.0.0.1:11434/v1", "old-model", transport=unknown)


class BootstrapTests(unittest.TestCase):
    def test_env_file_parsing_and_process_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("# comment\nexport VLM_PROVIDER=\"ollama\"\nVLM_MODEL_NAME = qwen3-vl:4b-instruct\nBROKEN LINE\n", encoding="utf-8")
            self.assertEqual(load_environment({}, env_file=path)["VLM_PROVIDER"], "ollama")
            self.assertEqual(load_environment({}, env_file=path)["VLM_MODEL_NAME"], "qwen3-vl:4b-instruct")
            merged = load_environment({"VLM_PROVIDER": "openai"}, env_file=path)
            self.assertEqual(merged["VLM_PROVIDER"], "openai")
            self.assertEqual(merged["VLM_MODEL_NAME"], "qwen3-vl:4b-instruct")

    def test_factory_defaults_and_validation(self):
        self.assertIsInstance(create_vlm_client({}, verify=False), NullVLMClient)
        self.assertIsInstance(create_ocr_client({}, verify=False), NullOCRClient)
        self.assertIsInstance(create_vlm_client({"VLM_PROVIDER": "none"}, verify=False), NullVLMClient)
        self.assertIsInstance(create_vlm_client(
            {"VLM_PROVIDER": "ollama", "VLM_MODEL_NAME": "qwen3-vl:8b-instruct"}, verify=False), OpenAICompatibleVLMClient)
        client = create_vlm_client({"VLM_PROVIDER": "ollama", "VLM_BASE_URL": "http://127.0.0.1:11434"}, verify=False)
        self.assertEqual(client.endpoint, "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(client.model, "qwen3-vl:8b-instruct")
        with self.assertRaises(PerceptionConfigError):
            create_vlm_client({"VLM_PROVIDER": "qwen-vl", "VLM_API_KEY": "your_vlm_api_key_here"}, verify=False)
        # placeholder keys never count as configured
        self.assertIsInstance(create_vlm_client({"VLM_PROVIDER": "", "VLM_API_KEY": "your_vlm_api_key_here"}, verify=False), NullVLMClient)

    def test_ocr_provider_selection(self):
        self.assertIsInstance(create_ocr_client({"OCR_PROVIDER": "rapidocr"}, verify=False), RapidOCRClient)
        self.assertIsInstance(create_ocr_client({"OCR_PROVIDER": "none"}, verify=False), NullOCRClient)
        self.assertIsInstance(create_ocr_client(
            {"OCR_PROVIDER": "ollama", "VLM_MODEL_NAME": "qwen3-vl:8b-instruct"}, verify=False), OpenAICompatibleOCRClient)
        self.assertIsInstance(create_ocr_client(
            {"VLM_PROVIDER": "ollama", "VLM_MODEL_NAME": "qwen3-vl:8b-instruct", "OCR_PROVIDER": "vlm"}, verify=False),
            OpenAICompatibleOCRClient)
        # OCR_PROVIDER=ollama must not inherit a *remote* VLM's base/model.
        local_ocr = create_ocr_client({"OCR_PROVIDER": "ollama", "VLM_PROVIDER": "qwen-vl",
                                       "VLM_API_KEY": "sk-real", "VLM_MODEL_NAME": "qwen-vl-max",
                                       "VLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1"}, verify=False)
        self.assertEqual(local_ocr.model, "qwen3-vl:8b-instruct")
        self.assertEqual(local_ocr.endpoint, "http://127.0.0.1:11434/v1/chat/completions")
        with self.assertRaises(PerceptionConfigError):
            create_ocr_client({"OCR_PROVIDER": "vlm", "VLM_PROVIDER": "none"}, verify=False)

    def test_build_engine_disabled_has_deterministic_abstain(self):
        engine = build_perception_engine({}, verify=False)
        result = engine.perceive(PerceptionRequest("q", VisualInput(b"img", "thumbnail")))
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertTrue(result.fallback_used)
        memory = MemoryEngine()
        image = base64.b64encode(b"t").decode()
        memory.start_session({"type": "SessionInit", "session_id": "s", "control_mode": "autonomous",
                              "budget_bytes": 10, "used_bytes": 1, "remaining_bytes": 9,
                              "thumbnail": {"format": "webp", "data_base64": image, "encoded_bytes": 1}})
        reveal = engine.to_final_reveal(result, memory_engine=memory, session_id="s", used_bytes=1, remaining_bytes=9)
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])

    def test_describe_config_never_exposes_keys(self):
        summary = describe_perception_config({"VLM_PROVIDER": "ollama", "VLM_API_KEY": "sk-must-not-leak",
                                              "OCR_PROVIDER": "none"})
        self.assertTrue(summary["vlm"]["configured"])
        self.assertNotIn("sk-must-not-leak", json.dumps(summary))
        self.assertTrue(summary["vlm"]["api_key_configured"])
        self.assertFalse(summary["ocr"]["configured"])


class OCRSelectionTests(unittest.TestCase):
    def test_prefers_more_precise_reading_over_short_rating_label(self):
        lines = [
            _Line("5 V", 0.99, (0.5, 0.7, 0.6, 0.8)),
            _Line("12.36 V", 0.90, (0.2, 0.2, 0.8, 0.5)),
        ]
        self.assertEqual(_select(lines, "电压是多少")[1], "12.36 V")

    def test_selection_prefers_requested_unit_and_state(self):
        lines = [
            _Line("DC", 0.99, (0.3, 0.7, 0.5, 0.8)),
            _Line("12.36V", 0.90, (0.2, 0.2, 0.8, 0.5)),
            _Line("AC", 0.98, (0.6, 0.7, 0.8, 0.8)),
        ]
        selected = _select(lines, "右上角仪表的电压是多少")
        self.assertEqual(selected[1], "12.36V")
        self.assertEqual(selected[0].text, "12.36V")
        self.assertEqual(_select(lines, "它是直流还是交流")[1], "DC")
        self.assertEqual(_select([_Line("12.36", 0.9, None), _Line("DC", 0.99, None)], "电流是多少")[1], "12.36")

    def test_ocr_with_fake_runner_and_real_png(self):
        if not can_make_image():
            self.skipTest("Pillow/numpy not installed")
        from PIL import Image

        image = make_png()
        width, height = Image.open(io.BytesIO(image)).size
        runner = lambda _array: [
            ([[width * 0.2, height * 0.2], [width * 0.7, height * 0.2], [width * 0.7, height * 0.6], [width * 0.2, height * 0.6]], "12.36V", 0.95),
            ([[width * 0.45, height * 0.7], [width * 0.6, height * 0.7], [width * 0.6, height * 0.9], [width * 0.45, height * 0.9]], "DC", 0.97),
        ]
        client = RapidOCRClient(runner=runner)
        observation = client.recognize(VisualInput(image, "region_crop"), question="电压是多少", target_hint="仪表")
        self.assertEqual(observation.answer, "12.36V")
        self.assertEqual(observation.bbox_norm, (0.2, 0.2, 0.7, 0.6))
        self.assertEqual(observation.confidence, 0.95)
        self.assertIn("DC", observation.text)
        self.assertIn("DC", observation.alternatives)

    def test_local_reread_requires_spatially_distinct_original_line(self):
        if not can_make_image():
            self.skipTest("Pillow/numpy not installed")

        class Meter:
            def analyze(self, image, **kwargs):
                return Observation(answer="12.36V", bbox_norm=(.1,.1,.5,.5), confidence=.99)

        for nearby in (True, False):
            sizes = []

            def detect(array):
                h, w = array.shape[:2]
                sizes.append((w,h))
                if len(sizes) == 1:
                    lo, hi = (.1,.5) if nearby else (.6,.9)
                    return [([lo*w,lo*h,hi*w,hi*h],"18V",.99)]
                return [([.15*w,.15*h,.85*w,.85*h],"12.36V",.99)]

            engine = PerceptionEngine(vlm_client=Meter(), ocr_client=RapidOCRClient(runner=detect))
            req = PerceptionRequest(question="电压是多少", visual=VisualInput(make_png(),"region_crop"))
            result = engine.perceive(req)
            if nearby:
                self.assertEqual(len(sizes), 1)
                self.assertEqual(result.status, "needs_refinement")
            else:
                self.assertEqual(len(sizes), 2)
                self.assertEqual(result.status, "answered")
                self.assertEqual(result.answer_candidate, "12.36V")
                self.assertLess(result.bbox_norm[2], .51)

    def test_empty_ocr_does_not_claim_an_answer(self):
        if not can_make_image():
            self.skipTest("Pillow/numpy not installed")
        client = RapidOCRClient(runner=lambda _array: [])
        observation = client.recognize(VisualInput(make_png(), "thumbnail"), question="电压")
        self.assertIsNone(observation.answer)
        self.assertIsNone(observation.bbox_norm)
        self.assertEqual(observation.confidence, 0.0)


@unittest.skipUnless(os.environ.get("LASTPIXEL_LIVE_OCR") == "1", "set LASTPIXEL_LIVE_OCR=1 to run real RapidOCR")
class LiveRapidOCRTests(unittest.TestCase):
    def test_real_rapidocr_reads_rendered_voltage(self):
        image = make_png()
        client = RapidOCRClient(min_score=0.2)
        observation = client.recognize(VisualInput(image, "thumbnail"), question="电压是多少", target_hint="仪表")
        self.assertIsNotNone(observation.answer)
        self.assertIn("12.36", observation.answer or "")
        self.assertEqual(observation.text and "12.36" in observation.text, True)
        self.assertTrue(observation.bbox_norm)


@unittest.skipUnless(os.environ.get("LASTPIXEL_LIVE_VLM") == "1", "set LASTPIXEL_LIVE_VLM=1 to run real Ollama VLM")
class LiveOllamaTests(unittest.TestCase):
    @staticmethod
    def live_env():
        env = load_environment()
        env["VLM_PROVIDER"] = "ollama"
        if not env.get("VLM_MODEL_NAME"):
            env["VLM_MODEL_NAME"] = os.environ.get("LASTPIXEL_VLM_MODEL", "qwen3-vl:8b-instruct")
        return env

    def test_real_qwen3_vl_end_to_end(self):
        engine = create_vlm_client(self.live_env(), verify=True)
        self.assertIsInstance(engine, OpenAICompatibleVLMClient)
        observation = engine.analyze(VisualInput(make_png(), "thumbnail"), question="屏幕上的电压是多少？", target_hint="数字仪表")
        self.assertIsNotNone(observation.answer)
        self.assertIn("12.36", observation.answer or "")
        self.assertTrue(observation.bbox_norm)

    def test_real_qwen3_vl_abstains_on_blank_image(self):
        from PIL import Image

        blank = io.BytesIO()
        Image.new("RGB", (320, 200), "white").save(blank, format="PNG")
        engine = create_vlm_client(self.live_env(), verify=True)
        result = PerceptionEngine(vlm_client=engine).perceive(
            PerceptionRequest("屏幕上的电压是多少？", VisualInput(blank.getvalue(), "thumbnail")))
        self.assertNotEqual(result.status, "answered")
        self.assertIsNone(result.answer_candidate)


class GridLocatorTests(unittest.TestCase):
    def test_overlay_keeps_dimensions_and_changes_pixels(self):
        if not can_make_image():
            self.skipTest("Pillow/numpy not installed")
        from PIL import Image

        from receiver.perception.grid import overlay_numbered_grid

        original = make_png()
        overlay = overlay_numbered_grid(original)
        self.assertTrue(overlay.startswith(b"\x89PNG"))
        self.assertNotEqual(overlay, original)
        with Image.open(io.BytesIO(original)) as before, Image.open(io.BytesIO(overlay)) as after:
            self.assertEqual(before.size, after.size)

    def test_locator_sends_numbered_grid_and_returns_original_coordinates(self):
        if not can_make_image():
            self.skipTest("Pillow/numpy not installed")
        from receiver.perception.locator import ThumbnailVLMLocator

        class RecordingVLM:
            def __init__(self):
                self.images = []
                self.questions = []

            def analyze(self, image, *, question, target_hint=None):
                self.images.append(image)
                self.questions.append(question)
                return Observation(target="仪表", answer="仪表", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.99)

        vlm = RecordingVLM()
        engine = PerceptionEngine(vlm_client=vlm)
        png = make_png()
        thumbnail = {"format": "png", "data_base64": base64.b64encode(png).decode("ascii"),
                     "encoded_bytes": len(png), "meta_bytes": 0}
        bbox = ThumbnailVLMLocator(engine, use_grid=True).locate("s", "仪表", None, "右上角", thumbnail)
        self.assertEqual(tuple(bbox), (0.2, 0.2, 0.8, 0.8))
        self.assertEqual(vlm.images[0].mime_type, "image/png")
        self.assertIn("编号网格", vlm.questions[0])


if __name__ == "__main__":
    unittest.main()
