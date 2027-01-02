"""Tests for the multi-round SessionExplorer loop, locator and clarification."""
import asyncio
import base64
import unittest

try:
    from receiver.decision import DecisionEngine, DecisionStatus, SessionExplorer, SessionManagerRequester
    from receiver.decision.models import ValidationError, validate_voice_transcript
    from receiver.memory.memory_engine import MemoryEngine
    from receiver.perception import Observation, PerceptionEngine
    from receiver.perception.locator import ThumbnailVLMLocator
except ModuleNotFoundError:  # relative import when executed inside the package
    from . import DecisionEngine, DecisionStatus, SessionExplorer, SessionManagerRequester
    from .models import ValidationError, validate_voice_transcript
    from ..memory.memory_engine import MemoryEngine
    from ..perception import Observation, PerceptionEngine
    from ..perception.locator import ThumbnailVLMLocator

RAW = b"img"
B64 = base64.b64encode(RAW).decode("ascii")


class SeqClient:
    """VLM/OCR fake returning observations in sequence (last one repeats)."""

    def __init__(self, observations):
        self.observations = list(observations)
        self.calls = 0

    def _next(self):
        observation = self.observations[min(self.calls, len(self.observations) - 1)]
        self.calls += 1
        return observation

    def analyze(self, image, *, question, target_hint=None):
        return self._next()

    def recognize(self, image, *, question, target_hint=None):
        return self._next()


class ErrorOCR:
    def __init__(self):
        self.calls = 0

    def recognize(self, image, *, question, target_hint=None):
        self.calls += 1
        raise RuntimeError("ocr down")


class FixedLocator:
    def __init__(self, bbox=(0.2, 0.2, 0.8, 0.8), sequence=None):
        self.bbox = bbox
        self.sequence = list(sequence) if sequence else None
        self.calls = 0

    def locate(self, session_id, target_text, attribute, spatial_description, thumbnail):
        if self.sequence:
            bbox = self.sequence[min(self.calls, len(self.sequence) - 1)]
        else:
            bbox = self.bbox
        self.calls += 1
        return bbox


def observation(answer="12.36V", confidence=0.99, bbox=(0.2, 0.2, 0.8, 0.8), target="数字万用表"):
    return Observation(target=target, answer=answer, bbox_norm=bbox, confidence=confidence, evidence_text=answer)


def session_init(session_id="s", used=1228, remaining=9012, mode="autonomous"):
    return {"type": "SessionInit", "session_id": session_id, "control_mode": mode,
            "budget_bytes": used + remaining, "used_bytes": used, "remaining_bytes": remaining,
            "thumbnail": {"format": "webp", "data_base64": B64, "encoded_bytes": len(RAW), "meta_bytes": 0}}


def transcript(text="屏幕上的电压是多少？", session_id="s", **extra):
    payload = {"type": "VoiceTranscript", "session_id": session_id, "is_final": True, "text": text,
               "raw_asr_text": text, "confidence": 0.98, "hotword_corrected": False,
               "audio_duration_ms": 1000, "asr_latency_ms": 120, "user_edited": False,
               "pointer_hint": None}
    payload.update(extra)
    return payload


def accepted_gateway(session_id, ledger):
    calls = []

    def requester(request):
        used, remaining = ledger[min(len(calls), len(ledger) - 1)]
        calls.append(dict(request))
        return {"type": "RegionPacket", "session_id": session_id, "round_index": request["round_index"],
                "accepted": True, "reject_reason": None, "cache_hit": False,
                "bbox_norm": list(request["bbox_norm"]),
                "crop": {"format": "webp", "visual_mode": "color", "data_base64": B64,
                         "encoded_bytes": len(RAW), "meta_bytes": 0},
                "used_bytes": used, "remaining_bytes": remaining}

    return requester, calls


def rejected_gateway(session_id, used, remaining):
    calls = []

    def requester(request):
        calls.append(dict(request))
        return {"type": "RegionPacket", "session_id": session_id, "round_index": request["round_index"],
                "accepted": False, "reject_reason": "over_budget", "cache_hit": False,
                "used_bytes": used, "remaining_bytes": remaining}

    return requester, calls


class ExplorerTests(unittest.TestCase):
    def build_explorer(self, vlm_obs, ocr_obs, *, max_rounds=6, locator=None, ocr=None):
        memory = MemoryEngine()
        perception = PerceptionEngine(vlm_client=SeqClient(vlm_obs), ocr_client=ocr or SeqClient(ocr_obs))
        decision = DecisionEngine(memory=memory, locator=locator or FixedLocator())
        explorer = SessionExplorer(decision=decision, memory=memory, perception=perception, max_rounds=max_rounds)
        return explorer, memory, perception

    def test_two_round_loop_answers_remembers_and_reports_progress(self):
        explorer, memory, _ = self.build_explorer(
            [observation(confidence=0.5), observation(confidence=0.99)],
            [observation(confidence=0.5), observation(confidence=0.99)],
            locator=FixedLocator(sequence=[(0.2, 0.2, 0.8, 0.8), (0.3, 0.3, 0.7, 0.7)]),
        )
        requester, calls = accepted_gateway("s", [(3000, 7240), (4000, 6240)])
        hints = []
        result = explorer.run(session_init(), transcript(text="万用表的电压是多少？"), requester, on_progress=hints.append)
        self.assertEqual(result.status, DecisionStatus.FINAL_REVEAL_READY)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["bbox_norm"], [0.2, 0.2, 0.8, 0.8])
        self.assertEqual(result.used_bytes, 4000)
        self.assertEqual(result.remaining_bytes, 6240)
        reveal = result.final_reveal
        self.assertEqual(reveal["status"], "answered")
        self.assertFalse(reveal["abstained"])
        self.assertEqual(reveal["answer_text"], "12.36V")
        for actual, expected in zip(reveal["evidence_bbox_norm"], [0.38, 0.38, 0.62, 0.62]):
            self.assertAlmostEqual(actual, expected, places=9)
        self.assertGreater(reveal["confidence"], 0.9)
        self.assertEqual(reveal["summary_metrics"]["request_count"], 2)
        self.assertIn("正在识别局部读数", hints)
        self.assertIn("正在复核局部区域", hints)
        # Memory write-back: accepted regions are cached and the confirmed object is remembered.
        self.assertIsNotNone(memory.find_cached_region("s", (0.2, 0.2, 0.8, 0.8)))
        resolved = memory.resolve_reference("s", "刚才那个")
        self.assertTrue(resolved["resolved"])
        self.assertEqual(resolved["label"], "万用表")

    def test_rejected_packet_updates_ledger_and_budget_exhaustion_abstains(self):
        explorer, memory, perception = self.build_explorer([observation()], [observation()])
        requester, calls = rejected_gateway("s", used=10240, remaining=0)
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.BUDGET_EXHAUSTED)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(perception._vlm.calls, 0)  # rejected packet never reaches VLM/OCR
        self.assertEqual(result.used_bytes, 10240)
        self.assertEqual(result.remaining_bytes, 0)
        self.assertGreater(result.additional_budget_bytes, 0)
        reveal = result.final_reveal
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])
        self.assertIsNone(reveal["evidence_bbox_norm"])
        self.assertIn("预算", reveal["answer_text"])
        self.assertEqual(reveal["confidence"], 0.0)

    def test_same_rejected_region_has_one_smaller_retry(self):
        explorer, _, perception = self.build_explorer([observation()], [observation()])
        session = session_init()
        requester, calls = rejected_gateway("s", session["used_bytes"], session["remaining_bytes"])
        result = explorer.run(session, transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.ADDITIONAL_BUDGET_REQUIRED)
        self.assertEqual(len(calls), 2)
        self.assertLess(calls[1]["max_bytes"], calls[0]["max_bytes"])
        self.assertEqual(perception._vlm.calls, 0)

    def test_max_rounds_returns_honest_abstain(self):
        explorer, _, _ = self.build_explorer(
            [observation(confidence=0.5)], [observation(confidence=0.5)], max_rounds=2,
            locator=FixedLocator(sequence=[(0.2, 0.2, 0.8, 0.8), (0.3, 0.3, 0.7, 0.7), (0.35, 0.35, 0.65, 0.65)]),
        )
        requester, calls = accepted_gateway("s", [(2000, 8240), (3000, 7240), (4000, 6240)])
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.MAX_ROUNDS_REACHED)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(len(calls), 2)
        reveal = result.final_reveal
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])
        self.assertIsNone(reveal["evidence_bbox_norm"])

    def test_label_reaches_locator_and_low_confidence_miss_widens_once(self):
        prompts = []

        class Locator:
            def locate(self, session_id, target_text, attribute, spatial_description, thumbnail):
                prompts.append((target_text, attribute))
                return (.25, .2, .5, .5)

        miss = Observation(target="电源", text="VOLTAGE 11.9", confidence=.2,
                           bbox_norm=(.1, .2, .8, .7))
        explorer, _, _ = self.build_explorer([miss], [observation("VOLTAGE")], locator=Locator())
        requester, calls = accepted_gateway("s", [(3000, 7240), (4500, 5740)])
        question = "直流稳压电源标着 CURRENT 的电流显示区是多少安？"
        result = explorer.run(session_init(), transcript(text=question), requester)
        self.assertEqual(prompts[0][0], question)
        self.assertIn(prompts[0][1], ("current", "电流"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["bbox_norm"], [0., 0., .75, .8])
        self.assertEqual(result.status, DecisionStatus.NO_NEW_EVIDENCE)
        self.assertTrue(result.final_reveal["abstained"])

    def test_conflicting_reading_upgrades_once_without_guessing(self):
        explorer, _, _ = self.build_explorer([observation("12V")], [observation("18V")])
        requester, calls = accepted_gateway("s", [(3000, 7240), (6500, 3740)])
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.NO_NEW_EVIDENCE)
        self.assertEqual(len(calls), 2)
        self.assertGreater(calls[1]["max_bytes"], calls[0]["max_bytes"])
        self.assertLessEqual(calls[1]["max_bytes"], 7240)
        self.assertTrue(result.final_reveal["abstained"])

    def test_jittered_locator_rechecks_small_display_then_stops(self):
        jitter = FixedLocator(sequence=[(.1,.1,.9,.9), (.11,.1,.9,.9), (.1,.11,.9,.9)])
        explorer, _, _ = self.build_explorer([observation("12V", bbox=(.2,.2,.35,.35))],
                                             [observation("18V")], locator=jitter)
        requester, calls = accepted_gateway("s", [(3000, 7240), (6500, 3740)])
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.NO_NEW_EVIDENCE)
        self.assertEqual(len(calls), 2)
        x, y, right, bottom = calls[1]["bbox_norm"]
        self.assertTrue(.1 <= x < .26 < .38 < right < .6)
        self.assertTrue(.1 <= y < .26 < .38 < bottom < .6)

    def test_low_budget_does_not_upgrade_a_conflict(self):
        explorer, _, _ = self.build_explorer([observation("12V")], [observation("18V")])
        requester, calls = accepted_gateway("s", [(9000, 1240)])
        result = explorer.run(session_init(used=7200, remaining=3040), transcript(), requester)
        self.assertEqual(len(calls), 1)
        self.assertTrue(result.final_reveal["abstained"])

    def test_repeated_region_without_more_clarity_stops_as_abstained(self):
        explorer, _, _ = self.build_explorer([observation(confidence=0.5)], [observation(confidence=0.5)])
        requester, calls = accepted_gateway("s", [(3000, 7240), (4000, 6240)])
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.NO_NEW_EVIDENCE)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(len(calls), 1)
        reveal = result.final_reveal
        self.assertEqual(reveal["status"], "abstained")
        self.assertTrue(reveal["abstained"])
        self.assertIn("没有新的视觉证据", reveal["answer_text"])

    def test_ambiguity_finalizes_abstain_without_extra_rounds(self):
        memory = MemoryEngine()
        perception = PerceptionEngine(vlm_client=SeqClient([observation(confidence=0.95)]), ocr_client=ErrorOCR())
        decision = DecisionEngine(memory=memory, locator=FixedLocator())
        explorer = SessionExplorer(decision=decision, memory=memory, perception=perception)
        requester, calls = accepted_gateway("s", [(3000, 7240), (4000, 6240)])
        result = explorer.run(session_init(), transcript(), requester)
        self.assertEqual(result.status, DecisionStatus.FINAL_REVEAL_READY)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(len(calls), 1)
        reveal = result.final_reveal
        self.assertEqual(reveal["status"], "abstained")
        self.assertIn("歧义", reveal["answer_text"])

    def test_run_async_uses_async_requester(self):
        explorer, _, _ = self.build_explorer([observation()], [observation()])
        sync_requester, calls = accepted_gateway("s", [(3000, 7240)])

        async def requester(request):
            return sync_requester(request)

        result = asyncio.run(explorer.run_async(session_init(), transcript(), requester))
        self.assertEqual(result.status, DecisionStatus.FINAL_REVEAL_READY)
        self.assertEqual(result.final_reveal["status"], "answered")
        self.assertEqual(len(calls), 1)

    def test_should_stop_aborts_before_next_round(self):
        explorer, _, _ = self.build_explorer([observation(confidence=0.5)], [observation(confidence=0.5)])
        gateway, calls = accepted_gateway("s", [(3000, 7240), (4000, 6240)])
        stop = {"value": False}

        def requester(request):
            packet = gateway(request)
            stop["value"] = True
            return packet

        result = explorer.run(session_init(), transcript(), requester, should_stop=lambda: stop["value"])
        self.assertEqual(result.status, DecisionStatus.ABORTED)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(result.final_reveal)

    def test_explorer_rejects_decision_engine_that_owns_perception(self):
        memory = MemoryEngine()
        perception = PerceptionEngine(vlm_client=SeqClient([observation()]))
        decision = DecisionEngine(memory=memory, perception=perception)
        with self.assertRaises(ValueError):
            SessionExplorer(decision=decision, memory=memory, perception=perception)

    def test_session_manager_requester_adapter_converts_models_to_dicts(self):
        class RequestModel:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class Manager:
            def __init__(self):
                self.calls = []

            def request_region(self, session_id, request):
                self.calls.append((session_id, request.kwargs))
                return {"accepted": True, "type": "RegionPacket"}

        manager = Manager()
        requester = SessionManagerRequester(manager, "s", RequestModel)
        packet = asyncio.run(requester({"type": "RegionRequest", "session_id": "s", "round_index": 1}))
        self.assertEqual(packet["type"], "RegionPacket")
        self.assertEqual(manager.calls[0][0], "s")
        self.assertEqual(manager.calls[0][1]["round_index"], 1)

    def test_copilot_returns_candidate_without_request_and_confirm_reuses_it(self):
        explorer, _, _ = self.build_explorer([observation()], [observation()])
        locator = explorer.decision.planner.locator
        requester, calls = accepted_gateway("s", [(3000, 7240)])
        first = explorer.run(session_init(mode="copilot"), transcript(text="仪表电压是多少？"), requester)
        self.assertEqual(first.status, DecisionStatus.COPILOT_CONFIRMATION_REQUIRED)
        self.assertEqual(calls, [])
        self.assertIsNotNone(first.proposed_request)
        self.assertFalse(first.proposed_request["copilot_confirmed"])
        self.assertEqual(first.proposed_request["requester"], "copilot")
        self.assertEqual(first.proposed_request["round_index"], 1)
        locator_calls = locator.calls
        self.assertGreaterEqual(locator_calls, 1)

        confirmed = explorer.run(
            session_init(mode="copilot"), transcript(text="确认"),
            requester, copilot_confirmed=True, copilot_candidate=first.proposed_request,
        )
        self.assertEqual(confirmed.status, DecisionStatus.FINAL_REVEAL_READY)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["bbox_norm"], first.proposed_request["bbox_norm"])
        self.assertTrue(calls[0]["copilot_confirmed"])
        self.assertEqual(confirmed.final_reveal["answer_text"], "12.36V")
        # Confirming resumes from the stored candidate and must not re-run the locator.
        self.assertEqual(locator.calls, locator_calls)

    def test_should_stop_aborts_after_perception_before_final_reveal(self):
        explorer, _, _ = self.build_explorer([observation()], [observation()])
        gateway, calls = accepted_gateway("s", [(3000, 7240), (4000, 6240)])
        stop = {"value": False}

        def requester(request):
            packet = gateway(request)
            stop["value"] = True
            return packet

        result = explorer.run(session_init(), transcript(text="仪表电压是多少？"), requester,
                              should_stop=lambda: stop["value"])
        self.assertEqual(result.status, DecisionStatus.ABORTED)
        self.assertEqual(result.rounds, 1)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(result.final_reveal)

    def test_ambiguous_pointer_returns_clarification_without_region_requests(self):
        memory = MemoryEngine()
        memory.start_session(session_init())
        memory.remember_object("s", object_id="a", label="电压表A", bbox_norm=(0.1, 0.1, 0.4, 0.4), confidence=0.95)
        memory.remember_object("s", object_id="b", label="电压表B", bbox_norm=(0.2, 0.2, 0.5, 0.5), confidence=0.95)
        perception = PerceptionEngine(vlm_client=SeqClient([observation()]))
        explorer = SessionExplorer(decision=DecisionEngine(memory=memory), memory=memory, perception=perception)
        calls = []

        def requester(request):
            calls.append(request)

        result = explorer.run(session_init(), transcript(text="这个的电压是多少", pointer_hint=[0.3, 0.3]), requester)
        self.assertEqual(result.status, DecisionStatus.CLARIFICATION_REQUIRED)
        self.assertEqual(calls, [])
        self.assertIsNone(result.final_reveal)
        self.assertEqual(len(result.clarification_candidates), 2)
        self.assertIn("电压表A", result.clarification_question)
        self.assertIn("电压表B", result.clarification_question)


class ClarificationTests(unittest.TestCase):
    def test_ambiguous_pointer_returns_clarification_with_candidates(self):
        memory = MemoryEngine()
        memory.start_session(session_init())
        memory.remember_object("s", object_id="a", label="电压表A", bbox_norm=(0.1, 0.1, 0.4, 0.4), confidence=0.95)
        memory.remember_object("s", object_id="b", label="电压表B", bbox_norm=(0.2, 0.2, 0.5, 0.5), confidence=0.95)
        decision = DecisionEngine(memory=memory)
        outcome = decision.plan(session_init(), transcript(text="这个的电压是多少", pointer_hint=[0.3, 0.3],
                                                           intent_type="spatial_copilot"))
        self.assertEqual(outcome.status, DecisionStatus.CLARIFICATION_REQUIRED)
        self.assertIsNone(outcome.region_request)
        self.assertEqual(len(outcome.clarification_candidates), 2)
        self.assertEqual({item["label"] for item in outcome.clarification_candidates}, {"电压表A", "电压表B"})
        self.assertIn("电压表A", outcome.clarification_question)
        self.assertIn("电压表B", outcome.clarification_question)

    def test_generic_label_does_not_override_pointer_resolution(self):
        memory = MemoryEngine()
        memory.start_session(session_init())
        memory.remember_object("s", object_id="generic", label="仪表", bbox_norm=(0.6, 0.6, 0.8, 0.8), confidence=0.95)
        memory.remember_object("s", object_id="a", label="电压表A", bbox_norm=(0.1, 0.1, 0.4, 0.4), confidence=0.95)
        resolved = memory.resolve_reference("s", "这个仪表", pointer_hint=(0.3, 0.3))
        self.assertTrue(resolved["resolved"])
        self.assertEqual(resolved["rule"], "pointer_contains")
        self.assertEqual(resolved["label"], "电压表A")
        # An exact clarification reply still selects the generic-label object.
        exact = memory.resolve_reference("s", "仪表")
        self.assertEqual(exact["rule"], "label_match")
        self.assertEqual(exact["label"], "仪表")

    def test_adjacent_reference_resolves_unique_and_reports_ambiguity(self):
        memory = MemoryEngine()
        memory.start_session(session_init())
        memory.remember_object("s", object_id="b", label="电流表B", bbox_norm=(0.62, 0.4, 0.8, 0.6), confidence=0.95)
        memory.remember_object("s", object_id="a", label="电压表A", bbox_norm=(0.4, 0.4, 0.6, 0.6), confidence=0.95)
        unique = memory.resolve_reference("s", "它旁边那个")
        self.assertEqual(unique["rule"], "unique_adjacent")
        self.assertEqual(unique["label"], "电流表B")

        memory.remember_object("s", object_id="c", label="电流表C", bbox_norm=(0.4, 0.62, 0.6, 0.8), confidence=0.95)
        memory.remember_object("s", object_id="a", label="电压表A", bbox_norm=(0.4, 0.4, 0.6, 0.6), confidence=0.95)
        ambiguous = memory.resolve_reference("s", "它旁边那个")
        self.assertEqual(ambiguous["rule"], "ambiguous_adjacent")
        self.assertEqual({item["label"] for item in ambiguous["candidates"]}, {"电流表B", "电流表C"})
        self.assertIn("电流表B", ambiguous["clarification_question"])
        decision = DecisionEngine(memory=memory)
        outcome = decision.plan(session_init(), transcript(text="它旁边那个的电压是多少", intent_type="spatial_copilot"))
        self.assertEqual(outcome.status, DecisionStatus.CLARIFICATION_REQUIRED)
        self.assertEqual(len(outcome.clarification_candidates), 2)


class LocatorAndTranscriptTests(unittest.TestCase):
    def test_thumbnail_locator_uses_vlm_bbox_and_rejects_low_confidence(self):
        high = PerceptionEngine(vlm_client=SeqClient([observation(confidence=0.99)]))
        locator = ThumbnailVLMLocator(high, min_confidence=0.25)
        thumbnail = {"format": "webp", "data_base64": B64, "encoded_bytes": len(RAW)}
        self.assertEqual(tuple(locator.locate("s", "仪表", None, "右上角", thumbnail)), (0.2, 0.2, 0.8, 0.8))
        low = PerceptionEngine(vlm_client=SeqClient([observation(confidence=0.01)]))
        self.assertIsNone(ThumbnailVLMLocator(low, min_confidence=0.25).locate("s", "仪表", None, None, thumbnail))
        self.assertIsNone(locator.locate("s", "仪表", None, None, {"format": "jpg", "data_base64": "bad"}))

    def test_voice_transcript_accepts_gateway_intent_type(self):
        safe = validate_voice_transcript(transcript(intent_type="spatial_copilot"))
        self.assertEqual(safe["intent_type"], "spatial_copilot")
        with self.assertRaises(ValidationError):
            validate_voice_transcript(transcript(intent_type="bogus"))

    def test_gateway_only_fields_and_false_zero_cost_payload_are_rejected(self):
        from receiver.decision.models import validate_region_packet as decision_packet
        from receiver.decision.models import validate_session_init
        from receiver.perception import validate_region_packet as perception_packet

        payload = session_init()
        payload["hotspots"] = [{"hotspot_id": "h1", "bbox_norm": [0.1, 0.1, 0.2, 0.2],
                                "score": 0.9, "estimated_bytes": 100, "hint": "hot"}]
        with self.assertRaises(ValueError):
            validate_session_init(payload)

        cached = {"type": "RegionPacket", "session_id": "s", "round_index": 1, "accepted": True,
                  "reject_reason": None, "cache_hit": True, "bbox_norm": [0.2, 0.2, 0.8, 0.8],
                  "crop": {"format": "webp", "visual_mode": "color", "data_base64": B64,
                           "encoded_bytes": 0, "meta_bytes": 0},
                  "used_bytes": 1228, "remaining_bytes": 9012, "suggested_topup_bytes": 512}
        for _ in range(2):
            with self.assertRaises(ValueError):
                decision_packet(cached, "s")
            with self.assertRaises(ValueError):
                perception_packet(cached)
            cached.pop("suggested_topup_bytes", None)


if __name__ == "__main__":
    unittest.main()
