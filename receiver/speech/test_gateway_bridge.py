"""Offline v1 gateway contract and concurrency tests."""
import asyncio
import unittest

from receiver.speech.adapters import Hypothesis
from receiver.speech.gateway_bridge import (
    GatewayBridge, MAX_CHUNK_BYTES, MAX_QUEUED_CHUNKS, MAX_TURN_BYTES, PCM_FORMAT,
)
from receiver.speech.test_speech import LateStub, PCM, StubASR, StubTTS


def event(kind, session="a", turn="1", **fields):
    return dict(version=1, type=kind, session_id=session, turn_id=turn, **fields)


def audio(index, final=False, **fields):
    return event("audio_chunk", chunk_seq=index, format=PCM_FORMAT, audio_bytes=PCM,
                 is_final=final, **fields)


def request(**fields):
    return event("tts_request", raw_text="12V", **fields)


def cancel(**fields):
    return event("cancel", reason="interrupt", **fields)


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.asr = StubASR()
        self.tts = StubTTS(PCM, PCM)
        self.bridge = GatewayBridge(self.asr, self.tts)

    async def finish(self):
        await self.bridge.wait()
        return self.bridge.drain("a", "1")

    async def test_early_final_with_or_without_queued_tail(self):
        class FirstOnly:
            async def recognize(self, chunks, hotwords):
                await anext(chunks)
                yield Hypothesis(1, "截断", True)

        for queued in (False, True):
            bridge = GatewayBridge(FirstOnly(), self.tts)
            bridge.handle(audio(0))
            if queued:
                bridge.handle(audio(1, True))
            await bridge.wait()
            error, = bridge.handle(request())
            self.assertEqual((error["type"], error["operation"], error["error_code"]),
                             ("turn_error", "asr", "premature_final"))
            self.assertEqual(bridge.handle(request()), [])
            await bridge.wait()
            self.assertEqual(bridge.drain("a", "1"), [])
            self.assertFalse(self.tts.calls)

    async def test_final_read_without_extra_poll(self):
        class ReadOne:
            async def recognize(self, chunks, hotwords):
                await anext(chunks)
                yield Hypothesis(1, "完整", True)

        self.bridge.asr = ReadOne()
        self.bridge.handle(audio(0, True))
        final, = await self.finish()
        self.assertEqual(final["type"], "asr_final")

    async def test_cancel_wait_preserves_both_sessions(self):
        for session in ("a", "b"):
            self.bridge.handle(audio(0, session=session))
        observer = asyncio.create_task(self.bridge.wait())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        observer.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await observer
        for session in ("a", "b"):
            self.bridge.handle(audio(1, True, session=session))
        await self.bridge.wait()
        for session in ("a", "b"):
            partial, final = self.bridge.drain(session, "1")
            self.assertEqual((partial["type"], final["type"]), ("asr_partial", "asr_final"))
            self.assertEqual(final["audio_duration_ms"], 80)

    async def test_provider_cancel_tts_boundary_and_recovery(self):
        class CancelTTS:
            async def synthesize(self, text):
                if after:
                    yield PCM
                raise asyncio.CancelledError

        for after in (False, True):
            bridge = GatewayBridge(self.asr, CancelTTS())
            bridge.handle(request())
            await bridge.wait()
            replies = bridge.drain("a", "1")
            expected = (["tts_audio_chunk", "turn_error"] if after else
                        ["turn_error", "browser_fallback_required"])
            self.assertEqual([r["type"] for r in replies], expected)
            error = replies[1 if after else 0]
            self.assertEqual(error["error_code"], "provider_cancelled")
            self.assertEqual(error["failure_stage"], "after_first_chunk" if after else "before_first_chunk")
            self.assertEqual(bridge.handle(request()), [])
            bridge.tts = self.tts
            bridge.handle(request(turn="2"))
            await bridge.wait()
            self.assertEqual(bridge.drain("a", "2")[-1]["type"], "turn_completed")

    async def test_provider_cancel_asr(self):
        class CancelASR:
            async def recognize(self, chunks, hotwords):
                await anext(chunks)
                yield Hypothesis(1, "未完成")
                raise asyncio.CancelledError

        self.bridge.asr = CancelASR()
        self.bridge.handle(audio(0))
        partial, error = await self.finish()
        self.assertEqual(partial["type"], "asr_partial")
        self.assertEqual((error["type"], error["error_code"]), ("turn_error", "provider_cancelled"))
        self.assertEqual(self.bridge.handle(audio(1, True)), [])

    async def test_chunk_and_turn_limits(self):
        data = bytes(MAX_CHUNK_BYTES)
        self.bridge.handle(audio(0) | {"audio_bytes": data})
        with self.assertRaisesRegex(ValueError, "audio_bytes"):
            self.bridge.handle(audio(0, turn="2") | {"audio_bytes": bytes(8 * 1024 * 1024)})
        count = MAX_TURN_BYTES // MAX_CHUNK_BYTES
        for index in range(1, count):
            self.bridge.handle(audio(index) | {"audio_bytes": data})
            await asyncio.sleep(0)
        with self.assertRaisesRegex(ValueError, "turn audio limit"):
            self.bridge.handle(audio(count, True))
        self.bridge.handle(cancel())
        await self.bridge.wait()

    async def test_queue_full_can_retry_same_sequence(self):
        for index in range(MAX_QUEUED_CHUNKS):
            self.bridge.handle(audio(index))
        last = audio(MAX_QUEUED_CHUNKS, True)
        with self.assertRaisesRegex(ValueError, "queue full"):
            self.bridge.handle(last)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.bridge.handle(last)
        self.assertEqual((await self.finish())[-1]["type"], "asr_final")
        self.assertEqual(len(self.asr.input), MAX_QUEUED_CHUNKS + 1)

    async def test_manual_revision_increases(self):
        first, = self.bridge.handle(event("manual_edit", text="直接手改"))
        self.assertGreaterEqual(first["revision"], 0)
        self.bridge.handle(audio(0, True, turn="2"))
        await self.bridge.wait()
        final = self.bridge.drain("a", "2")[-1]
        edited, = self.bridge.handle(event("manual_edit", turn="2", text="修改结果"))
        self.assertGreater(edited["revision"], final["revision"])

    async def test_non_mapping_rejected(self):
        for invalid in (None, [], 1, "audio_chunk", b""):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "mapping"):
                self.bridge.handle(invalid)

    async def test_transcript_fields_and_independent_sequences(self):
        self.bridge.handle(audio(7))
        self.bridge.handle(audio(12, True))
        partial, final = await self.finish()
        self.assertEqual(self.asr.input, [PCM, PCM])
        self.assertEqual(partial["type"], "asr_partial")
        self.assertIsNone(partial["confidence"])
        self.assertFalse(partial["is_corrected"])
        self.assertEqual(final, event("asr_final", seq=1, revision=2,
                                     raw_text="看右边万用标", corrected_text="看右边万用表",
                                     text="看右边万用表", is_corrected=True, confidence=.87,
                                     audio_duration_ms=80, is_manual_edit=False))

    async def test_partial_before_final_input(self):
        ready = asyncio.Event()

        class Live:
            async def recognize(self, chunks, hotwords):
                async for chunk in chunks:
                    yield Hypothesis(4, "实时")
                    ready.set()
                yield Hypothesis(5, "实时字幕", True)

        self.bridge.asr = Live()
        self.bridge.handle(audio(0))
        await asyncio.wait_for(ready.wait(), 1)
        partial, = self.bridge.drain("a", "1")
        self.assertEqual(partial["audio_duration_ms"], 40)
        self.assertEqual(partial["type"], "asr_partial")
        self.bridge.handle(audio(1, True))
        final, = await self.finish()
        self.assertEqual(final["audio_duration_ms"], 80)
        self.assertEqual(final["revision"], 5)

    async def test_invalid_envelope_does_not_replace_turn(self):
        self.bridge.handle(audio(1))
        for field, bad in [("version", True), ("version", 2), ("session_id", ""),
                           ("format", "opus"), ("audio_bytes", b"x"), ("audio_bytes", b""),
                           ("is_final", 1), ("chunk_seq", True), ("chunk_seq", -1),
                           ("type", "unknown")]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.bridge.handle(audio(2, turn="2") | {field: bad})
        self.bridge.handle(audio(2, True))
        self.assertEqual(len(await self.finish()), 2)

    async def test_duplicate_reversed_and_after_end(self):
        self.bridge.handle(audio(5))
        for i in (5, 3):
            with self.assertRaisesRegex(ValueError, "chunk_seq"):
                self.bridge.handle(audio(i))
        with self.assertRaisesRegex(ValueError, "ASR pending"):
            self.bridge.handle(request())
        self.bridge.handle(audio(6, True))
        with self.assertRaisesRegex(ValueError, "is_final"):
            self.bridge.handle(audio(7))
        await self.finish()
        self.assertEqual(self.asr.input, [PCM, PCM])

    async def test_manual_lock_suppresses_late_final(self):
        late = self.bridge.asr = LateStub()
        self.bridge.handle(audio(0))
        await asyncio.wait_for(late.ready.wait(), 1)
        edited, = self.bridge.handle(event("manual_edit", text="左边"))
        self.assertEqual(edited["type"], "asr_final")
        self.assertTrue(edited["is_manual_edit"])
        self.assertEqual(edited["text"], "左边")
        self.assertIsNone(edited["confidence"])
        self.assertEqual(self.bridge.handle(audio(1, True)), [])
        self.assertEqual(self.bridge.handle(event("manual_edit", text="右边")), [])
        self.assertEqual(await self.finish(), [])

    async def test_tts_after_asr(self):
        self.bridge.handle(audio(4, True))
        await self.finish()
        self.bridge.handle(request())
        self.bridge.handle(request())
        first, second, done = await self.finish()
        for index, part in enumerate((first, second)):
            self.assertEqual(part, event("tts_audio_chunk", seq=1, chunk_seq=index,
                                         is_first_chunk=index == 0, audio_format=PCM_FORMAT,
                                         audio_bytes=PCM))
        self.assertEqual(done, event("turn_completed", seq=1))
        self.assertEqual(self.bridge.handle(cancel()), [])
        self.assertEqual(self.tts.calls, ["十二伏"])

    async def test_idempotent_cancel_drops_late_audio(self):
        late = self.bridge.tts = LateStub()
        self.bridge.handle(request())
        await asyncio.wait_for(late.ready.wait(), 1)
        self.assertEqual(self.bridge.handle(cancel()), [event("cancel_ack", seq=1, reason="interrupt")])
        for message in (cancel(), request(), audio(0), cancel(turn="unknown")):
            self.assertEqual(self.bridge.handle(message), [])
        self.assertEqual(await self.finish(), [])

    async def test_cancel_before_drain_suppresses_audio_and_fallback(self):
        for turn, result in (("1", PCM), ("2", ConnectionError())):
            self.bridge.tts = StubTTS(result)
            self.bridge.handle(request(turn=turn))
            await self.bridge.wait()
            ack, = self.bridge.handle(cancel(turn=turn))
            self.assertEqual(ack["type"], "cancel_ack")
            self.assertEqual(self.bridge.drain("a", turn), [])
            self.assertEqual(self.bridge.handle(cancel(turn=turn)), [])

    async def test_session_isolation(self):
        self.bridge.handle(request())
        self.bridge.handle(request(session="b"))
        self.bridge.handle(cancel())
        self.assertEqual(await self.finish(), [])
        replies = self.bridge.drain("b", "1")
        self.assertEqual(replies[-1]["type"], "turn_completed")
        self.assertTrue(all(item["session_id"] == "b" for item in replies))

    async def test_new_turn_displaces_old(self):
        self.bridge.handle(audio(0))
        self.bridge.handle(request(turn="2"))
        self.assertEqual(self.bridge.handle(audio(1, True)), [])
        self.assertEqual(await self.finish(), [])
        self.assertEqual(self.bridge.drain("a", "2")[-1]["type"], "turn_completed")

    async def test_before_first_fallback_once(self):
        self.bridge.tts = StubTTS(bytes(len(PCM)), ConnectionError())
        self.bridge.handle(request())
        error, fallback = await self.finish()
        self.assertEqual(error, event("turn_error", seq=1, operation="tts",
                                     error_code="disconnected", failure_stage="before_first_chunk"))
        self.assertEqual(fallback, event("browser_fallback_required", seq=1, text="十二伏"))
        self.assertEqual(self.bridge.handle(request()), [])
        self.assertEqual(await self.finish(), [])
        self.assertEqual(len(self.bridge.tts.calls), 1)

    async def test_after_first_no_fallback(self):
        self.bridge.tts = StubTTS(PCM, ConnectionError())
        self.bridge.handle(request())
        chunk, error = await self.finish()
        self.assertEqual(chunk["type"], "tts_audio_chunk")
        self.assertEqual(error["type"], "turn_error")
        self.assertEqual(error["failure_stage"], "after_first_chunk")
        self.assertEqual(self.bridge.handle(request()), [])

    async def test_asr_timeout_no_fallback(self):
        self.bridge = GatewayBridge(self.asr, self.tts, timeout_ms=30)
        self.bridge.handle(audio(0))
        error, = await self.finish()
        self.assertEqual(error, event("turn_error", seq=1, operation="asr",
                                     error_code="timeout", failure_stage="before_first_chunk"))
