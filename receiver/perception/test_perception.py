import base64
import unittest

try:
    from receiver.memory.memory_engine import MemoryEngine
    from receiver.decision.engine import DecisionEngine, DecisionStatus
    from receiver.decision.models import ValidationError, validate_region_packet, validate_session_init, validate_voice_transcript
    from receiver.decision.perception_adapter import PerceptionAdapter
    from receiver.decision.request_builder import validate_region_request
except ModuleNotFoundError:
    from ..memory.memory_engine import MemoryEngine
    from ..decision.engine import DecisionEngine, DecisionStatus
    from ..decision.models import ValidationError, validate_region_packet, validate_session_init, validate_voice_transcript
    from ..decision.perception_adapter import PerceptionAdapter
    from ..decision.request_builder import validate_region_request

try:
    from receiver.perception import (
        Observation, PerceptionEngine, PerceptionRequest, VisualInput, VisualInputError,
        validate_bbox_norm, validate_region_packet, validate_thumbnail,
    )
except ModuleNotFoundError:
    from . import (
        Observation, PerceptionEngine, PerceptionRequest, VisualInput, VisualInputError,
        validate_bbox_norm, validate_region_packet, validate_thumbnail,
    )


class FakeVLM:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def analyze(self, image, *, question, target_hint=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


class FakeOCR:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def recognize(self, image, *, question, target_hint=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def make_request(frame=(0.0, 0.0, 1.0, 1.0), min_confidence=0.85):
    return PerceptionRequest("读数是多少？", VisualInput(b"image", "region_crop", frame_bbox_norm=frame),
                             target_hint="仪表", min_confidence=min_confidence)


class PerceptionTests(unittest.TestCase):
    def test_bbox_rejects_non_numbers_nonfinite_order_and_bounds(self):
        self.assertEqual(validate_bbox_norm([0, 0, 1, 1]), (0.0, 0.0, 1.0, 1.0))
        for bbox in ([0, 0, 0, 1], [-0.1, 0, 0.5, 1], [0, 0, 1.1, 1], [0, 0.8, 1, 0.2],
                     [0, 0, float("nan"), 1], [0, 0, float("inf"), 1], [False, 0, 1, 1]):
            with self.subTest(bbox=bbox), self.assertRaises(ValueError):
                validate_bbox_norm(bbox)

    def test_dataclasses_validate_bounds(self):
        with self.assertRaises(ValueError):
            Observation(bbox_norm=(0.8, 0.1, 0.2, 0.9))
        with self.assertRaises(ValueError):
            VisualInput(b"x", "region_crop", frame_bbox_norm=(0, 0, float("nan"), 1))
        with self.assertRaises(ValueError):
            make_request(min_confidence=1.1)

    def test_thumbnail_and_region_packet_payload_validation(self):
        raw = b"fake image bytes"
        encoded = base64.b64encode(raw).decode("ascii")
        thumb = validate_thumbnail({"format": "webp", "data_base64": encoded, "encoded_bytes": len(raw)})
        self.assertEqual(thumb.image_bytes, raw)
        packet = {"type": "RegionPacket", "accepted": True,
                  "bbox_norm": [0.5, 0.25, 1.0, 0.75],
                  "crop": {"format": "webp", "data_base64": encoded, "encoded_bytes": len(raw)}}
        self.assertEqual(validate_region_packet(packet).frame_bbox_norm, (0.5, 0.25, 1.0, 0.75))
        packet["accepted"] = False
        with self.assertRaises(VisualInputError):
            validate_region_packet(packet)

    def test_memory_region_cache_copy_and_session_isolation(self):
        encoded = base64.b64encode(b"crop").decode("ascii")
        init = {"type": "SessionInit", "control_mode": "autonomous", "budget_bytes": 20,
                "used_bytes": 4, "remaining_bytes": 16,
                "thumbnail": {"format": "webp", "data_base64": encoded, "encoded_bytes": 4}}
        memory = MemoryEngine()
        memory.start_session({**init, "session_id": "a"})
        memory.start_session({**init, "session_id": "b"})
        packet = {"type": "RegionPacket", "session_id": "a", "round_index": 1, "accepted": True,
                  "reject_reason": None, "cache_hit": False, "bbox_norm": [0, 0, 0.5, 0.5],
                  "crop": {"format": "webp", "visual_mode": "color", "data_base64": encoded,
                           "encoded_bytes": 4, "meta_bytes": 0}, "used_bytes": 8, "remaining_bytes": 12}
        memory.remember_region(packet)
        packet["crop"]["data_base64"] = "mutated"
        self.assertEqual(memory.find_cached_region("a", [0.1, 0.1, 0.2, 0.2])["crop"]["data_base64"], encoded)
        self.assertIsNone(memory.find_cached_region("b", [0.1, 0.1, 0.2, 0.2]))
        self.assertFalse(memory.confirmed_zero_byte_reuse({"type": "RegionPacket", "cache_hit": False}))
        self.assertTrue(memory.confirmed_zero_byte_reuse({"type": "RegionPacket", "cache_hit": True}))

    def test_rejected_packet_is_blocked_before_clients(self):
        vlm, ocr = FakeVLM(), FakeOCR()
        raw = base64.b64encode(b"img").decode("ascii")
        rejected = {"type": "RegionPacket", "accepted": False, "bbox_norm": [0, 0, 1, 1],
                    "crop": {"format": "webp", "data_base64": raw}}
        with self.assertRaises(VisualInputError):
            visual = validate_region_packet(rejected)
            PerceptionEngine(vlm_client=vlm, ocr_client=ocr).perceive(PerceptionRequest("q", visual))
        self.assertEqual((vlm.calls, ocr.calls), (0, 0))

    def test_decimal_zero_requires_label_unit_and_spatial_agreement(self):
        from dataclasses import replace
        from receiver.perception.evidence_fusion import fuse_observations
        req = replace(make_request(), question="CURRENT 电流显示多少安？")
        vlm = Observation(answer="0.00A", bbox_norm=(.308,.495,.476,.755),
                          confidence=.98, evidence_text="CURRENT: A 0.00")
        ocr = Observation(answer="000", bbox_norm=(.371524,.494065,.470523,.762611),
                          confidence=.7454, evidence_text="000")
        result = fuse_observations(req, vlm, ocr)
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "0.00A")
        self.assertEqual(result.ocr.answer, "000")
        for question, v, o in [
            ("电流表型号", vlm, ocr), ("电压是多少", vlm, ocr),
            (req.question, replace(vlm, answer="1.23A", evidence_text="CURRENT: A 1.23"),
             replace(ocr, answer="123", evidence_text="123")),
            (req.question, replace(vlm, evidence_text="CURRENT: mA 0.00"), ocr),
            (req.question, replace(vlm, confidence=.9), ocr),
            (req.question, vlm, replace(ocr, bbox_norm=(.01,.01,.2,.2))),
            (req.question, vlm, replace(ocr, answer="001", evidence_text="001")),
        ]:
            with self.subTest(question=question, answer=v.answer, digits=o.answer):
                self.assertNotEqual(fuse_observations(replace(req, question=question), v, o).status, "answered")

    def test_prefix_and_nameplate_compatibility(self):
        from receiver.perception.evidence_fusion import _same_value
        self.assertFalse(_same_value("1.23毫伏", "1.23 MV"))
        self.assertTrue(_same_value("1.23毫伏", "1.23 mV"))
        self.assertTrue(_same_value("AC·POWER", "AC•POWER"))

    def test_conflicting_readings_request_refinement(self):
        vlm = Observation(target="meter", answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.95)
        ocr = Observation(answer="12.86V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.98)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "needs_refinement")
        self.assertIsNone(result.answer_candidate)
        self.assertTrue(result.needs_refinement)

    def test_crop_relative_bbox_maps_to_global(self):
        vlm = Observation(answer="12.36V", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.95)
        ocr = Observation(answer="12.36V", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.98)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(
            make_request((0.5, 0.25, 1.0, 0.75)))
        self.assertEqual(result.bbox_norm, (0.6, 0.35, 0.9, 0.65))
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.vlm.bbox_norm, (0.6, 0.35, 0.9, 0.65))
        self.assertEqual(result.ocr.bbox_norm, (0.6, 0.35, 0.9, 0.65))

    def test_single_model_failure_is_explicit_and_penalized(self):
        vlm = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=1.0)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(error=RuntimeError())).perceive(make_request())
        self.assertEqual(result.status, "ambiguity")
        self.assertIn("ocr_unavailable", result.ambiguities)
        self.assertEqual(result.confidence, 0.3938)

    def test_multi_field_answer_keeps_number_and_mode(self):
        vlm = Observation(answer="12.36 V，DC 模式", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.98)
        ocr = Observation(answer="12.36 V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.97)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36 V，DC 模式")
        self.assertAlmostEqual(result.confidence, 0.979, places=3)

    def test_explicit_fields_only_and_mode_when_requested(self):
        from dataclasses import replace
        box = (.1, .2, .8, .9)
        vlm = Observation(answer="004.5 mV，AC", bbox_norm=box, confidence=.98)
        ocr = Observation(answer="004.5", bbox_norm=box, confidence=.94)
        engine = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr))
        for question, expected in (("读数和单位？", "004.5 mV"),
                                   ("读数、单位及工作模式？", "004.5 mV，AC 模式")):
            result = engine.perceive(replace(make_request(), question=question))
            self.assertEqual(result.answer_candidate, expected)
            self.assertEqual(result.vlm.answer, vlm.answer)

    def test_mode_suffix_is_normalized(self):
        vlm = Observation(answer="12.36V，DC", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.98)
        ocr = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.97)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36V，DC 模式")

    def test_mode_is_composed_from_visible_ocr_text(self):
        vlm = Observation(answer="12.36 V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.98)
        ocr = Observation(answer="12.36 V", text="12.36 V\nDC VOLTS", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.97)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36 V，DC 模式")

    def test_ocr_alternative_can_confirm_vlm_value(self):
        vlm = Observation(answer="12.36 V", bbox_norm=(0.65, 0.07, 0.95, 0.34), confidence=0.98)
        ocr = Observation(answer="20V", bbox_norm=(0.745, 0.256, 0.81, 0.278), confidence=0.969,
                          alternatives=("-03", "DC VOLTS", "12.36"))
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36 V")
        self.assertEqual(result.confidence, 0.9411)
        self.assertEqual(result.bbox_norm, (0.65, 0.07, 0.95, 0.34))

    def test_nested_vlm_and_ocr_boxes_count_as_spatially_consistent(self):
        vlm = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.9, 0.9), confidence=0.98)
        ocr = Observation(answer="12.36V", bbox_norm=(0.3, 0.3, 0.5, 0.5), confidence=0.97)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer_candidate, "12.36V")
        self.assertEqual(result.confidence, 0.9415)
        self.assertEqual(result.bbox_norm, (0.1, 0.1, 0.9, 0.9))

    def test_si_prefix_case_sensitivity_rejects_mv_vs_MV(self):
        vlm = Observation(answer="1.23 mV", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.98)
        ocr_conflict = Observation(answer="1.23 MV", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.97)
        conflict_res = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr_conflict)).perceive(make_request())
        self.assertNotEqual(conflict_res.status, "answered")
        ocr_same = Observation(answer="1.23mV", bbox_norm=(0.2, 0.2, 0.8, 0.8), confidence=0.97)
        ok_res = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr_same)).perceive(make_request())
        self.assertEqual(ok_res.status, "answered")

    def test_public_mapper_uses_only_final_reveal_fields(self):
        vlm = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.99)
        result = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(vlm)).perceive(make_request())
        memory = MemoryEngine()
        memory.start_session({"type": "SessionInit", "session_id": "s1", "control_mode": "autonomous",
                              "budget_bytes": 1024, "used_bytes": 100, "remaining_bytes": 924,
                              "thumbnail": {"format": "webp", "data_base64": base64.b64encode(b"t").decode(),
                                            "encoded_bytes": 1}})
        reveal = memory.make_final_reveal_from_perception(session_id="s1", result=result,
                                                          used_bytes=100, remaining_bytes=900)
        self.assertEqual(reveal["answer_text"], "12.36V")
        self.assertEqual(reveal["status"], "answered")
        self.assertEqual(reveal["evidence_bbox_norm"], list(result.bbox_norm))
        self.assertNotIn("ambiguities", reveal)
        self.assertNotIn("fallback_used", reveal)
        self.assertNotIn("evidence_text", reveal)

    def test_missing_models_gives_deterministic_no_claim(self):
        result = PerceptionEngine().perceive(make_request())
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertIsNone(result.answer_candidate)
        self.assertEqual(result.confidence, 0.0)
        self.assertTrue(result.fallback_used)

    def test_contract_allowlists_and_baseline_isolation(self):
        image = base64.b64encode(b"thumb").decode("ascii")
        session = {"type": "SessionInit", "session_id": "s", "control_mode": "autonomous",
                   "budget_bytes": 1024, "used_bytes": 5, "remaining_bytes": 1019,
                   "thumbnail": {"format": "webp", "data_base64": image, "encoded_bytes": 5},
                   "traditional_baseline_10kb": {"data_base64": "must-not-be-read"}}
        safe = validate_session_init(session)
        self.assertNotIn("traditional_baseline_10kb", safe)
        with self.assertRaises(ValidationError):
            validate_session_init({**session, "private": "extra"})
        transcript = {"type": "VoiceTranscript", "session_id": "s", "is_final": True,
                      "text": "读数", "confidence": 1.0, "hotword_corrected": False,
                      "audio_duration_ms": 1, "user_edited": False, "pointer_hint": None}
        with self.assertRaises(ValidationError):
            validate_voice_transcript({**transcript, "private": 1})

    def test_decision_uses_gateway_ledger_and_blocks_unconfirmed_copilot(self):
        encoded = base64.b64encode(b"thumb").decode("ascii")
        session = {"type": "SessionInit", "session_id": "s", "control_mode": "copilot",
                   "budget_bytes": 2000, "used_bytes": 100, "remaining_bytes": 1900,
                   "thumbnail": {"format": "webp", "data_base64": encoded, "encoded_bytes": 5}}
        transcript = {"type": "VoiceTranscript", "session_id": "s", "is_final": True,
                      "text": "右上角仪表电压是多少", "confidence": 1, "hotword_corrected": False,
                      "audio_duration_ms": 1, "user_edited": False, "pointer_hint": None}
        outcome = DecisionEngine().plan(session, transcript, copilot_confirmed=False)
        self.assertEqual(outcome.status, DecisionStatus.COPILOT_CONFIRMATION_REQUIRED)
        self.assertIsNotNone(outcome.region_request)
        self.assertFalse(outcome.region_request["copilot_confirmed"])
        self.assertEqual(outcome.region_request["requester"], "copilot")
        confirmed = DecisionEngine().plan(session, transcript, copilot_confirmed=True,
                                          copilot_candidate=outcome.region_request)
        self.assertEqual(confirmed.status, DecisionStatus.REQUEST_READY)
        self.assertTrue(confirmed.region_request["copilot_confirmed"])
        self.assertEqual(confirmed.region_request["bbox_norm"], outcome.region_request["bbox_norm"])
        invalid = DecisionEngine().plan(session, transcript, copilot_confirmed=True, copilot_candidate={"bad": True})
        self.assertEqual(invalid.status, DecisionStatus.INVALID_INPUT)
        self.assertEqual(DecisionEngine().plan({**session, "control_mode": "autonomous"}, transcript).status,
                         DecisionStatus.REQUEST_READY)
        packet = {"type": "RegionPacket", "session_id": "s", "round_index": 1,
                  "accepted": False, "reject_reason": "over_budget", "cache_hit": False,
                  "used_bytes": 100, "remaining_bytes": 1900}
        next_outcome = DecisionEngine().plan({**session, "control_mode": "autonomous"}, transcript, region_packet=packet)
        self.assertEqual(next_outcome.status, DecisionStatus.REQUEST_READY)
        self.assertEqual(next_outcome.region_request["round_index"], 2)

    def test_request_validator_rejects_extra_public_field(self):
        request = {"type": "RegionRequest", "session_id": "s", "round_index": 1,
                   "requester": "autonomous", "bbox_norm": [0, 0, 1, 1], "max_bytes": 100,
                   "quality_hint": 70, "visual_mode": "color", "reason": "target",
                   "copilot_confirmed": True, "progress_tts_short": "定位"}
        self.assertEqual(validate_region_request(request)["type"], "RegionRequest")
        with self.assertRaises(ValueError):
            validate_region_request({**request, "private": True})

    def test_memory_reference_ambiguities_do_not_guess(self):
        memory = MemoryEngine()
        encoded = base64.b64encode(b"t").decode()
        memory.start_session({"type": "SessionInit", "session_id": "s", "control_mode": "autonomous",
                              "budget_bytes": 10, "used_bytes": 1, "remaining_bytes": 9,
                              "thumbnail": {"format": "webp", "data_base64": encoded, "encoded_bytes": 1}})
        memory.remember_object("s", object_id="a", label="A", bbox_norm=(0.1, 0.1, 0.4, 0.4), confidence=0.95)
        memory.remember_object("s", object_id="b", label="B", bbox_norm=(0.2, 0.2, 0.5, 0.5), confidence=0.95)
        resolved = memory.resolve_reference("s", "这个", pointer_hint=(0.3, 0.3))
        self.assertFalse(resolved["resolved"])
        self.assertEqual(resolved["rule"], "ambiguous_pointer")

    def test_abstained_mapping_for_unresolved_perception(self):
        memory = MemoryEngine()
        image = base64.b64encode(b"t").decode()
        session = {"type": "SessionInit", "session_id": "s", "control_mode": "autonomous",
                   "budget_bytes": 10, "used_bytes": 1, "remaining_bytes": 9,
                   "thumbnail": {"format": "webp", "data_base64": image, "encoded_bytes": 1}}
        memory.start_session(session)
        result = PerceptionEngine().perceive(make_request())
        reveal = memory.make_final_reveal_from_perception(session_id="s", result=result,
                                                           used_bytes=1, remaining_bytes=9)
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])
        self.assertIsNone(reveal["evidence_bbox_norm"])
        self.assertEqual(reveal["type"], "FinalReveal")
        self.assertEqual(reveal["confidence"], 0.0)
        self.assertTrue(reveal["answer_text"].strip())
        self.assertEqual(
            set(reveal),
            {"type", "session_id", "status", "answer_text", "evidence_bbox_norm", "confidence",
             "abstained", "speech_output", "summary_metrics", "ground_truth_image_base64"},
        )
        adapter_reveal = PerceptionAdapter.to_final_reveal(session, result, used_bytes=1, remaining_bytes=9)
        self.assertEqual(adapter_reveal["status"], "abstained")
        self.assertTrue(adapter_reveal["abstained"])
        self.assertEqual(adapter_reveal["answer_text"], reveal["answer_text"])
        self.assertEqual(adapter_reveal["speech_output"], reveal["speech_output"])
        self.assertEqual(adapter_reveal["summary_metrics"], reveal["summary_metrics"])
        with self.assertRaises(Exception):
            memory.make_final_reveal(session_id="s", status="needs_clarification", answer_text="x",
                                     evidence_bbox_norm=None, confidence=0, abstained=True,
                                     used_bytes=1, remaining_bytes=9)
        with self.assertRaises(Exception):
            memory.make_final_reveal(session_id="s", status="abstained", answer_text="x",
                                     evidence_bbox_norm=None, confidence=0, abstained=False,
                                     used_bytes=1, remaining_bytes=9)

    def test_engine_mapper_allows_abstained_and_answered(self):
        memory = MemoryEngine()
        image = base64.b64encode(b"t").decode()
        memory.start_session({"type": "SessionInit", "session_id": "s2", "control_mode": "autonomous",
                              "budget_bytes": 1024, "used_bytes": 100, "remaining_bytes": 924,
                              "thumbnail": {"format": "webp", "data_base64": image, "encoded_bytes": 1}})
        abstained = PerceptionEngine().perceive(make_request())
        reveal = PerceptionEngine.to_final_reveal(abstained, memory_engine=memory, session_id="s2",
                                                  used_bytes=100, remaining_bytes=924)
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])
        self.assertIsNone(reveal["evidence_bbox_norm"])
        self.assertTrue(reveal["answer_text"].strip())
        observation = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.99)
        answered = PerceptionEngine(vlm_client=FakeVLM(observation), ocr_client=FakeOCR(observation)).perceive(make_request())
        reveal = PerceptionEngine.to_final_reveal(answered, memory_engine=memory, session_id="s2",
                                                  used_bytes=100, remaining_bytes=924)
        self.assertEqual(reveal["status"], "answered")
        self.assertFalse(reveal["abstained"])
        self.assertEqual(reveal["answer_text"], "12.36V")
        self.assertEqual(reveal["evidence_bbox_norm"], [0.1, 0.1, 0.8, 0.8])
        self.assertIn("已用100字节", reveal["speech_output"]["spoken_script"])

    def test_abstained_reason_text_is_status_specific(self):
        memory = MemoryEngine()
        image = base64.b64encode(b"t").decode()
        memory.start_session({"type": "SessionInit", "session_id": "s3", "control_mode": "autonomous",
                              "budget_bytes": 1024, "used_bytes": 100, "remaining_bytes": 924,
                              "thumbnail": {"format": "webp", "data_base64": image, "encoded_bytes": 1}})
        vlm = Observation(answer="12.36V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.95)
        ocr = Observation(answer="12.86V", bbox_norm=(0.1, 0.1, 0.8, 0.8), confidence=0.98)
        refinement = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(ocr)).perceive(make_request())
        self.assertEqual(refinement.status, "needs_refinement")
        reveal = PerceptionEngine.to_final_reveal(refinement, memory_engine=memory, session_id="s3",
                                                  used_bytes=100, remaining_bytes=924)
        self.assertEqual(reveal["status"], "abstained")
        self.assertIn("更清晰的局部图像", reveal["answer_text"])
        self.assertNotIn("vlm=", reveal["answer_text"])
        ambiguity = PerceptionEngine(vlm_client=FakeVLM(vlm), ocr_client=FakeOCR(error=RuntimeError())).perceive(make_request())
        self.assertEqual(ambiguity.status, "ambiguity")
        reveal = PerceptionEngine.to_final_reveal(ambiguity, memory_engine=memory, session_id="s3",
                                                  used_bytes=100, remaining_bytes=924)
        self.assertIn("歧义", reveal["answer_text"])
        self.assertIsNone(reveal["evidence_bbox_norm"])


if __name__ == "__main__":
    unittest.main()
