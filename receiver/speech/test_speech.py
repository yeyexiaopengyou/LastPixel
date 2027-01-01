"""Synthetic fixtures only. No service, recording, or benchmark access."""
import asyncio
import io
import os
import struct
import unittest
import wave
from unittest.mock import patch

from receiver.speech.adapters import AudioError, CloudConfig, Hypothesis, decode_wav
from receiver.speech.turns import Key, Turns
from receiver.speech.wording import correct, spoken

PCM = b"\x01\x00" * 640
KEY = Key("a", "1", 1)


def wav(samples=PCM, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes(samples)
    return buf.getvalue()


class StubASR:
    async def recognize(self, chunks, hotwords):
        self.input = [c async for c in chunks]
        self.hotwords = hotwords
        yield Hypothesis(1, "看右边")
        yield Hypothesis(2, "看右边万用标", True, 0.87)


class StubTTS:
    def __init__(self, *script):
        self.script = script
        self.calls = []

    async def synthesize(self, text):
        self.calls.append(text)
        for item in self.script:
            if isinstance(item, Exception):
                raise item
            if isinstance(item, asyncio.Event):
                await item.wait()
            else:
                yield item


class LateStub:
    """Simulate a provider that ignores the initial cancellation."""
    def __init__(self):
        self.ready = asyncio.Event()

    async def synthesize(self, text):
        yield PCM
        self.ready.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            yield PCM
            raise ConnectionError

    async def recognize(self, chunks, hotwords):
        yield Hypothesis(1, "万用标")
        self.ready.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            yield Hypothesis(2, "迟到", True)


class TextTests(unittest.TestCase):
    def test_unicode_model_boundaries(self):
        for dash in "-‐‑‒–—―−﹣－":
            with self.subTest(dash=dash):
                model = f"AB{dash}123，STM32{dash}F103"
                self.assertEqual(spoken(model + "，−12V"), model + "，负十二伏")

    def test_reject_extensible_wav(self):
        pcm_guid = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        for valid in (12, 16, 24):
            with self.subTest(valid=valid):
                fmt = struct.pack("<HHIIHHHHI", 0xfffe, 1, 16000, 32000, 2, 16, 22, valid, 4)
                body = b"WAVEfmt " + struct.pack("<I", 40) + fmt + pcm_guid + wav()[36:]
                with self.assertRaisesRegex(AudioError, "format"):
                    decode_wav(b"RIFF" + struct.pack("<I", len(body)) + body)

    def test_token_boundaries(self):
        for source, expected in [
            ("DC12.50V", "D C 十二点五零伏"), ("AC220V", "A C 二百二十伏"),
            ("STM32-F103", "STM32-F103"), ("1.5e-3A", "1.5e-3A"),
            ("2E+4mV", "2E+4mV"), ("X12.50V", "X12.50V"),
            ("1.2.3V，12V", "1.2.3V，十二伏")]:
            with self.subTest(source=source):
                self.assertEqual(spoken(source), expected)

    def test_trailing_duplicate_chunks(self):
        raw = wav()
        for extra in (raw[12:36], raw[36:]):
            body = raw[8:] + extra
            with self.assertRaises(AudioError):
                decode_wav(b"RIFF" + struct.pack("<I",len(body)) + body)

    def test_pcm_header(self):
        for offset, size, value in [(34, 2, 12), (32, 2, 4), (28, 4, 16000),
                                    (22, 2, 2), (24, 4, 8000)]:
            with self.subTest(offset=offset):
                data = bytearray(wav())
                data[offset:offset + size] = value.to_bytes(size, "little")
                with self.assertRaisesRegex(AudioError, "format"):
                    decode_wav(bytes(data))

    def test_reading(self):
        for source, expected in [
            ("12.36V", "十二点三六伏"), ("-0.05 A", "负零点零五安"),
            ("3.30 V", "三点三零伏"), ("STM32F103", "S T M 三 二 F 一 零 三"),
            ("CH02", "C H 零 二"), ("电压1010mV，2.00 mA", "电压一千零一十毫伏，二点零零毫安"),
            ("−0.10μA", "负零点一零微安"), ("AB007Z", "A B 零 零 七 Z"),
            ("250 kVA", "二百五十千伏安"), ("150VA", "一百五十伏安"),
            ("3000 RPM", "三千转每分钟"), ("1500rpm", "一千五百转每分钟"),
            ("500 ns", "五百纳秒"), ("420ms", "四百二十毫秒"),
            ("25µs", "二十五微秒"), ("5s", "5s")]:
            with self.subTest(source=source):
                self.assertEqual(spoken(source), expected)

    def test_protection(self):
        for a, b in [("左", "右"), ("有", "没有"), ("伏", "毫伏"), ("mV", "V"), ("伏安", "千伏安")]:
            for old, new in [(a, b), (b, a)]:
                self.assertEqual(correct(old, {old: new}), old)
        self.assertEqual(correct("毫伏", {"毫": "千"}), "毫伏")
        self.assertEqual(correct("右边万用标没有毫伏档"), "右边万用表没有毫伏档")
        self.assertEqual(correct("左侧控制贵户感器数显标与旋转开光"), "左侧控制柜互感器数显表与旋转开关")

    def test_env(self):
        names = "ASR_API_KEY ASR_ENDPOINT ASR_MODEL TTS_API_KEY TTS_ENDPOINT TTS_VOICE".split()
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "ASR_API_KEY"):
                CloudConfig.from_env()
            os.environ.update({name: name for name in names})
            os.environ["SPEECH_TIMEOUT_MS"] = "750"
            cfg = CloudConfig.from_env()
            self.assertEqual(cfg.timeout_ms, 750)
            self.assertNotIn("API_KEY", repr(cfg))
            for value in ("0", "-1", "abc"):
                os.environ["SPEECH_TIMEOUT_MS"] = value
                with self.assertRaises(ValueError):
                    CloudConfig.from_env()


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_switch(self):
        stub = LateStub()
        worker = asyncio.create_task(self.m.speak(KEY, "旧", stub))
        await asyncio.wait_for(stub.ready.wait(), 1)
        new = Key("a", "2", 1)
        self.assertTrue(self.m.begin(new))
        self.assertIsNone(self.m.pop(KEY))
        await asyncio.wait_for(worker, 1)
        self.assertIsNone(self.m.pop(KEY))
        self.assertFalse(self.m.begin(Key("a", "1", 99)))
        await self.m.speak(new, "新", StubTTS(PCM))
        self.assertEqual(self.m.pop(new).kind, "audio")
        self.assertEqual(self.m.pop(new).kind, "done")
        self.assertFalse(self.m.begin(Key("a", "2", 2)))

    async def test_failed_asr_is_terminal(self):
        await self.m.listen(KEY, b"", StubASR())
        self.assertEqual(self.m.pop(KEY).kind, "asr_error")
        engine = StubTTS(PCM)
        await self.m.speak(KEY, "回答", engine)
        self.assertEqual(engine.calls, [])
        self.assertFalse(self.m.confirm(KEY, "覆盖"))
        self.assertFalse(self.m.begin(Key("a", "1", 2)))
        self.assertIsNone(self.m.pop(KEY))

    async def test_confirm_locks_turn(self):
        self.assertTrue(self.m.confirm(KEY, "手改"))
        newer = Key("a", "1", 99)
        self.assertFalse(self.m.begin(newer))
        self.assertFalse(self.m.accept(newer, Hypothesis(99, "迟到", True)))
        self.assertEqual(self.m.transcript(KEY).text, "手改")

    async def test_late_provider(self):
        class Slow:
            async def delay(self):
                try:
                    await asyncio.sleep(.1)
                except asyncio.CancelledError:
                    await asyncio.sleep(.011)

            async def synthesize(self, text):
                if first:
                    yield PCM
                await self.delay()
                yield PCM

            async def recognize(self, chunks, hotwords):
                await self.delay()
                yield Hypothesis(1, "迟到", True)

        for first in (False, True):
            m = Turns(20)
            m.begin(KEY)
            await m.speak(KEY, "回答", Slow())
            await asyncio.sleep(.03)
            if first:
                self.assertEqual(m.pop(KEY).kind, "audio")
            else:
                self.assertIsNone(m.first_audio_ms(KEY))
            event = m.pop(KEY)
            self.assertEqual(event.kind, "interrupted" if first else "browser_fallback")
            self.assertEqual(event.error, "timeout")
            self.assertIsNone(m.pop(KEY))
        m = Turns(20)
        m.begin(KEY)
        await m.listen(KEY, wav(), Slow())
        await asyncio.sleep(.03)
        self.assertEqual(m.pop(KEY).error, "timeout")
        self.assertEqual(m.transcript(KEY).state, "failed")
        self.assertIsNone(m.pop(KEY))

    async def test_late_end_cannot_complete(self):
        class LateEnd:
            async def synthesize(self, text):
                yield PCM
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return

        m = Turns(20)
        m.begin(KEY)
        await m.speak(KEY, "回答", LateEnd())
        self.assertEqual(m.pop(KEY).kind, "audio")
        event = m.pop(KEY)
        self.assertEqual((event.kind, event.error), ("interrupted", "timeout"))
        self.assertIsNone(m.pop(KEY))
        self.assertFalse(m.begin(Key("a", "1", 2)))

    async def test_stalled_cleanup(self):
        class SlowClose:
            async def recognize(self, chunks, hotwords):
                try:
                    yield Hypothesis(1, "结果", True)
                finally:
                    await asyncio.Event().wait()
        m = Turns(20)
        m.begin(KEY)
        await asyncio.wait_for(m.listen(KEY, wav(), SlowClose()), .5)
        self.assertEqual(m.pop(KEY).error, "timeout")
        self.assertEqual(m.transcript(KEY).state, "failed")

    def setUp(self):
        self.m = Turns()
        self.m.begin(KEY)

    async def test_asr(self):
        stub = StubASR()
        await self.m.listen(KEY, wav(), stub)
        self.assertEqual(stub.input, [PCM[:640], PCM[640:]])
        self.assertIn("万用表", stub.hotwords)
        partial = self.m.pop(KEY).payload
        self.assertIsNone(partial.confidence)
        self.assertEqual(partial.state, "partial")
        final = self.m.pop(KEY).payload
        self.assertEqual((final.state, final.duration_ms, final.confidence), ("final", 40, .87))
        self.assertEqual((final.raw, final.corrected), ("看右边万用标", "看右边万用表"))
        self.assertTrue(final.was_corrected)
        self.assertFalse(self.m.accept(KEY, Hypothesis(3, "重复", True)))
        self.assertTrue(self.m.confirm(KEY, "修改"))
        self.assertFalse(self.m.accept(KEY, Hypothesis(4, "覆盖", True)))

    async def test_bad_audio(self):
        for data, reason in [(b"", "empty"), (wav(b""), "empty"), (wav(bytes(640)), "silence"),
                             (wav()[:-1], "corrupt"), (b"bad", "corrupt"),
                             (b"XXXX" + wav()[4:], "corrupt"), (wav(rate=8000), "format")]:
            with self.subTest(reason=reason):
                m = Turns()
                m.begin(KEY)
                stub = StubASR()
                await m.listen(KEY, data, stub)
                self.assertFalse(hasattr(stub, "input"))
                self.assertEqual(m.pop(KEY).error, reason)
                self.assertEqual(m.transcript(KEY).state, "failed")

    async def test_asr_failure(self):
        class FailingStub:
            async def recognize(self, chunks, hotwords):
                yield Hypothesis(1, "未完成")
                if reason == "timeout":
                    await asyncio.Event().wait()
                elif reason == "disconnected":
                    raise ConnectionError

        for reason in ("missing_final", "timeout", "disconnected"):
            with self.subTest(reason=reason):
                m = Turns(20)
                m.begin(KEY)
                await m.listen(KEY, wav(), FailingStub())
                self.assertEqual(m.pop(KEY).payload.state, "partial")
                event = m.pop(KEY)
                self.assertEqual((event.kind, event.error), ("asr_error", reason))
                self.assertFalse(m.accept(KEY, Hypothesis(2, "迟到", True)))
                self.assertIsNone(m.pop(KEY))

    async def test_cancel_pending_fallback(self):
        await self.m.speak(KEY, "回答", StubTTS(ConnectionError()))
        self.assertTrue(self.m.cancel("a", "1"))
        self.assertIsNone(self.m.pop(KEY))

    async def test_manual_race(self):
        stub = LateStub()
        worker = asyncio.create_task(self.m.listen(KEY, wav(), stub))
        await asyncio.wait_for(stub.ready.wait(), 1)
        self.assertTrue(self.m.confirm(KEY, "手改"))
        await worker
        result = self.m.pop(KEY).payload
        self.assertEqual((result.raw, result.corrected, result.text), ("万用标", "万用表", "手改"))
        self.assertTrue(result.manually_edited)
        self.assertIsNone(self.m.pop(KEY))

    async def test_version(self):
        newer = Key("a", "1", 2)
        self.assertTrue(self.m.begin(newer))
        self.assertFalse(self.m.begin(KEY))
        self.assertFalse(self.m.accept(KEY, Hypothesis(9, "旧")))
        self.assertTrue(self.m.accept(newer, Hypothesis(2, "新")))
        self.assertFalse(self.m.accept(newer, Hypothesis(1, "旧", True)))
        self.assertEqual(self.m.transcript(newer).text, "新")

    async def test_cancel_race(self):
        other = Key("b", "1", 1)
        self.m.begin(other)
        gate = asyncio.Event()
        peer = asyncio.create_task(self.m.speak(other, "另一边", StubTTS(PCM, gate, PCM)))
        for i in range(5):
            key = Key("a", str(i + 1), 1)
            if i:
                self.m.begin(key)
            stub = LateStub()
            task = asyncio.create_task(self.m.speak(key, "打断", stub))
            await asyncio.wait_for(stub.ready.wait(), 1)
            self.assertTrue(self.m.cancel("a", key.turn_id))
            self.assertFalse(self.m.cancel("a", key.turn_id))
            await task
            self.assertIsNone(self.m.pop(key))
            self.assertFalse(self.m.begin(key))
        self.assertFalse(peer.done())
        self.assertEqual(self.m.pop(other).payload, PCM)
        self.assertIsNotNone(self.m.first_audio_ms(other))
        gate.set()
        await peer
        self.assertEqual(self.m.pop(other).kind, "audio")
        self.assertEqual(self.m.pop(other).kind, "done")
        self.assertIsNone(self.m.pop(other))

    async def test_before_first(self):
        for script, reason in [([], "no_audio"), ([bytes(10)], "no_audio"), ([b"x"], "invalid_pcm"),
                               ([ConnectionError()], "disconnected"), ([asyncio.Event()], "timeout")]:
            with self.subTest(reason=reason):
                m = Turns(20)
                m.begin(KEY)
                engine = StubTTS(*script)
                answer = "3.30 V"
                await asyncio.gather(*(m.speak(KEY, answer, engine) for _ in range(2)))
                event = m.pop(KEY)
                self.assertEqual((event.kind, event.error), ("browser_fallback", reason))
                self.assertEqual(engine.calls, ["三点三零伏"])
                self.assertEqual(event.payload, engine.calls[0])
                self.assertEqual(answer, "3.30 V")
                self.assertIsNone(m.pop(KEY))

    async def test_after_first(self):
        for failure in (ConnectionError(), asyncio.Event()):
            m = Turns(20)
            m.begin(KEY)
            engine = StubTTS(PCM, failure)
            await m.speak(KEY, "文案", engine)
            self.assertEqual(m.pop(KEY).kind, "audio")
            self.assertEqual(m.pop(KEY).kind, "interrupted")
            await m.speak(KEY, "重试", engine)
            self.assertEqual(len(engine.calls), 1)
            self.assertIsNone(m.pop(KEY))
