"""Offline only. Each test replaces the entire transport or its underlying socket."""
import asyncio
import io
import json
import os
import secrets
import threading
import time
import traceback
import logging
import unittest
import wave
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch, mock_open

from . import dashscope_adapter as ds
from .adapters import CloudConfig, Hypothesis, pcm_chunks
from .turns import Key, Turns
from .smoke_dashscope import run

try:
    import websocket
except ImportError:
    websocket = None

PCM = b"\x01\x00" * 320
START = "task-started"
DONE = "task-finished"
MARK = {"output": {"type": "sentence-synthesis"}}
MP3 = (bytes.fromhex("fff388c0") + bytes(284)) * 2


def wav_bytes():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", ""))
        writer.writeframes(PCM)
    return buf.getvalue()


def sentence(text, end=False, **fields):
    return {"output": {"sentence": {"text": text, "sentence_end": end, **fields}}}


class Fake:
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.sent = []
        self.closed = False
        self.blocked = asyncio.Event()
        self.finished = asyncio.Event()

    async def open(self, key, timeout):
        pass

    async def send(self, frame):
        if isinstance(frame, bytes):
            self.sent.append(frame)
            return
        msg = json.loads(frame)
        self.sent.append(msg)
        if msg["header"]["action"] == "finish-task":
            self.finished.set()

    async def recv(self):
        frame = next(self.frames, None)
        if frame is None:
            self.blocked.set()
            await asyncio.Event().wait()
        if isinstance(frame, Exception):
            raise frame
        if isinstance(frame, bytes) or frame == "":
            return frame
        if frame == DONE:
            await self.finished.wait()
        header = {"task_id": self.sent[0]["header"]["task_id"],
                  "event": "result-generated" if isinstance(frame, dict) else frame}
        if frame == "task-failed":
            header["error_code"] = "InvalidApiKey"
        return json.dumps({"header": header, "payload": frame})

    def close(self):
        self.closed = True


async def collect(stream):
    return [item async for item in stream]


@unittest.skipUnless(websocket, "requires websocket-client")
class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_trace_and_exception_redaction(self):
        secret = secrets.token_hex()
        logger = logging.getLogger("websocket")
        log = io.StringIO()
        handler = logging.StreamHandler(log)
        level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, level)

        def reject(url, header, **options):
            with patch.object(websocket._logging, "_traceEnabled", True):
                websocket._logging.dump("request header", str(header["Authorization"]))
            raise websocket.WebSocketBadStatusException(str(header["Authorization"]), 401)

        with patch.object(websocket, "WebSocket", autospec=True) as factory:
            factory.return_value.connect.side_effect = reject
            socket = ds._Socket()
            try:
                await socket.open(secret, 1)
            except PermissionError as exc:
                self.assertIsNone(exc.__context__)
                self.assertIsNone(exc.__cause__)
                trace = traceback.TracebackException(type(exc), exc, exc.__traceback__.tb_next,
                                                     capture_locals=True)
                self.assertNotIn(secret, "".join(trace.format()))
            else:
                self.fail("handshake accepted")
            self.assertNotIn(secret, log.getvalue())
            self.assertNotIn(secret, repr(factory.return_value.connect.call_args))

    async def test_handshake_rejection(self):
        with patch.object(websocket, "WebSocket", autospec=True) as factory:
            raw = factory.return_value
            raw.connect.side_effect = websocket.WebSocketBadStatusException("private detail", 401)
            socket = ds._Socket()
            try:
                with self.assertRaisesRegex(PermissionError, "^authentication$"):
                    await socket.open(secrets.token_hex(), 1)
                options = raw.connect.call_args.kwargs
                self.assertTrue(options["header"]["Authorization"].startswith("Bearer "))
                self.assertEqual(options["redirect_limit"], 0)
            finally:
                socket.close()
            raw.shutdown.assert_called_once()

    async def test_blocking_recv_interrupted(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        released = threading.Event()

        def receive():
            loop.call_soon_threadsafe(started.set)
            released.wait(2)
            return ""

        with patch.object(websocket, "WebSocket", autospec=True) as factory:
            raw = factory.return_value
            raw.getstatus.return_value = 101
            raw.recv.side_effect = receive
            raw.abort.side_effect = released.set
            cfg = CloudConfig(secrets.token_hex(), ds.ENDPOINT, "model",
                              secrets.token_hex(), ds.ENDPOINT, "voice", 3000)
            task = asyncio.create_task(collect(ds.DashScopeTTS(cfg).synthesize("测试")))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(released.is_set())
            raw.shutdown.assert_called_once()


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        key = secrets.token_hex()
        self.cfg = CloudConfig(key, ds.ENDPOINT, "paraformer-realtime-v2",
                               key, ds.ENDPOINT, "voice", 1000)
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.factory = self.enterContext(patch.object(ds, "_Socket"))

    def fake(self, *frames):
        ws = Fake(*frames)
        self.factory.return_value = ws
        return ws

    async def test_duplex_and_vocabulary(self):
        os.environ["ASR_VOCABULARY_ID"] = "table-id"
        ws = self.fake(START, sentence("看"), sentence("看右边。", True),
                       {"output": {"sentence": {"heartbeat": True}}},
                       sentence("万用表", True), DONE)
        gate = asyncio.Event()

        async def source():
            yield PCM
            await gate.wait()
            yield PCM

        stream = ds.DashScopeASR(self.cfg).recognize(source(), ("万用表",))
        self.assertEqual(await anext(stream), Hypothesis(1, "看"))
        self.assertFalse(ws.finished.is_set())
        gate.set()
        self.assertEqual(await collect(stream), [Hypothesis(2, "看右边。"),
                         Hypothesis(3, "看右边。万用表"), Hypothesis(4, "看右边。万用表", True)])
        first, a, b, last = ws.sent
        self.assertEqual((a, b), (PCM, PCM))
        self.assertEqual(first["payload"], dict(task_group="audio", task="asr",
            function="recognition", model=self.cfg.asr_model, input={},
            parameters=dict(format="pcm", sample_rate=16000, vocabulary_id="table-id")))
        self.assertEqual(first["header"]["task_id"], last["header"]["task_id"])
        self.assertTrue(ws.closed)

    async def test_partial_is_never_final(self):
        ws = self.fake(START, sentence("未完成"), DONE)
        with self.assertRaisesRegex(ds.AudioError, "missing_final"):
            await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(PCM), ("词",)))
        self.assertNotIn("vocabulary_id", ws.sent[0]["payload"]["parameters"])

    async def test_upload_error_stops_reader(self):
        ws = self.fake(START)
        with self.assertRaisesRegex(ds.AudioError, "invalid_pcm"):
            await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(b"x"), ()))
        self.assertTrue(ws.closed)

    async def test_early_finish(self):
        ws = self.fake(START, sentence("12伏", True), DONE)
        ws.finished.set()  # Force the server to return DONE without waiting for finish-task.

        async def source():
            yield PCM
            await asyncio.sleep(.15)
            yield PCM

        received = []
        with self.assertRaisesRegex(ds.ProviderError, "early_finish"):
            async for item in ds.DashScopeASR(self.cfg).recognize(source(), ()):
                received.append(item)
        self.assertFalse(any(item.final for item in received))
        self.assertEqual(ws.sent[1:], [PCM])

    async def test_finish_during_last_send(self):
        ws = self.fake(START, sentence("12伏", True), DONE)
        send = ws.send

        async def stalled_finish(frame):
            await send(frame)
            if ws.finished.is_set():
                await asyncio.Event().wait()

        ws.send = stalled_finish
        with self.assertRaisesRegex(ds.ProviderError, "early_finish"):
            await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(PCM), ()))
        self.assertTrue(ws.finished.is_set())

    async def test_missing_audio_after_marker(self):
        for prefix, expected in [((), "browser_fallback"), ((MARK, PCM), "interrupted")]:
            for suffix in [(DONE,), (MARK, PCM, DONE), (b"", DONE)]:
                self.fake(START, *prefix, MARK, *suffix)
                turns = Turns()
                key = Key("s", "t", 1)
                turns.begin(key)
                await turns.speak(key, "12V", ds.DashScopeTTS(self.cfg))
                if prefix:
                    self.assertEqual(turns.pop(key).kind, "audio")
                self.assertEqual(turns.pop(key).kind, expected)
                self.assertIsNone(turns.pop(key))

    async def test_slow_close_timeout_and_cancel(self):
        for cancel in (False, True):
            ws = self.fake(START)
            ws.close = lambda: time.sleep(.23)
            engine = ds.DashScopeTTS(replace(self.cfg, timeout_ms=60))
            start = time.monotonic()
            task = asyncio.create_task(collect(engine.synthesize("测试")))
            await asyncio.wait_for(ws.blocked.wait(), 1)
            if cancel:
                task.cancel()
            with self.assertRaises(asyncio.CancelledError if cancel else TimeoutError):
                await task
            self.assertLess(time.monotonic() - start, .14)

    async def test_duplicate_sentences(self):
        for tagged in (False, True):
            frame = sentence("12伏", True)
            if tagged:
                frame["output"]["sentence"]["sentence_id"] = 7
            self.fake(START, frame, frame, DONE)
            results = await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(PCM), ()))
            self.assertEqual(results, [Hypothesis(1, "12伏"), Hypothesis(2, "12伏", True)])

    async def recognize_frames(self, *frames):
        self.fake(START, *frames, DONE)
        return await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(PCM), ()))

    async def test_repeated_words_different_intervals(self):
        results = await self.recognize_frames(
            sentence("一", True, begin_time=0, end_time=300),
            sentence("一", True, begin_time=300, end_time=600))
        self.assertEqual(results, [Hypothesis(1, "一"), Hypothesis(2, "一一"),
                                   Hypothesis(3, "一一", True)])

    async def test_repeated_word_after_partial(self):
        results = await self.recognize_frames(
            sentence("一", True, begin_time=0, end_time=300),
            sentence("一", begin_time=400, end_time=None),
            sentence("一", True, begin_time=400, end_time=650))
        self.assertEqual(results[-1], Hypothesis(4, "一一", True))

    async def test_replayed_interval_during_next_sentence(self):
        first = sentence("一", True, begin_time=0, end_time=300)
        results = await self.recognize_frames(
            first, first, sentence("二", begin_time=400), first,
            sentence("二", True, begin_time=400, end_time=650), first)
        self.assertEqual(results[-1], Hypothesis(4, "一二", True))

    async def test_sentence_id_replay_and_distinct_ids(self):
        results = await self.recognize_frames(
            sentence("一", True, sentence_id=0, begin_time=0, end_time=300),
            sentence("一", True, sentence_id=0, begin_time=0, end_time=301),
            sentence("一", True, sentence_id=1, begin_time=400, end_time=650))
        self.assertEqual(results[-1], Hypothesis(3, "一一", True))

    async def test_untimed_partial_starts_new_sentence(self):
        results = await self.recognize_frames(sentence("一", True), sentence("一"), sentence("一", True))
        self.assertEqual(results[-1], Hypothesis(4, "一一", True))

    async def test_partial_and_final_replay(self):
        partial = sentence("1", begin_time=0, end_time=None)
        final = sentence("12V", True, begin_time=0, end_time=320)
        results = await self.recognize_frames(partial, final, partial, final)
        self.assertEqual(results, [Hypothesis(1, "1"), Hypothesis(2, "12V"),
                                   Hypothesis(3, "12V", True)])

    async def test_replayed_sequence_without_start(self):
        for fields in ({}, {"end_time": 320}):
            partial = sentence("测")
            final = sentence("测量值", True, **fields)
            results = await self.recognize_frames(partial, final, partial, final)
            self.assertTrue(results[-1].final)
            self.assertEqual(results, [Hypothesis(1, "测"), Hypothesis(2, "测量值"),
                                       Hypothesis(3, "测量值", True)])

    async def test_same_span_across_sentence_ids(self):
        def final(text, sid):
            fields = {} if sid is None else {"sentence_id": sid}
            return sentence(text, True, begin_time=0, end_time=100, **fields)

        for a, b in ((None, None), (1, 1), (1, 2), (None, 2), (1, None)):
            with self.subTest(first=a, second=b):
                with self.assertRaisesRegex(ds.ProviderError, "conflicting_sentence"):
                    await self.recognize_frames(final("5", a), final("6", b))
                result = await self.recognize_frames(final("5", a), final("5", b))
                self.assertEqual(result, [Hypothesis(1, "5"), Hypothesis(2, "5", True)])

    async def test_replayed_span_preserves_unrelated_partial(self):
        with self.assertRaisesRegex(ds.AudioError, "missing_final"):
            await self.recognize_frames(
                sentence("5", True, sentence_id=1, begin_time=0, end_time=100),
                sentence("新", sentence_id=3, begin_time=100),
                sentence("5", True, sentence_id=2, begin_time=0, end_time=100))

    async def test_end_only_replay_changed_partial(self):
        for fields in ({}, {"end_time": 199}):
            final = sentence("电流值", True, end_time=199)
            results = await self.recognize_frames(sentence("电", **fields), final,
                                                  sentence("电流", **fields), final)
            self.assertEqual(results[-1].text, "电流值")
            self.assertTrue(results[-1].final)

    async def test_old_final_does_not_complete_unrelated_partial(self):
        final = sentence("读数", True, end_time=100)
        with self.assertRaisesRegex(ds.AudioError, "missing_final"):
            await self.recognize_frames(final, sentence("新"), final)

    async def test_multi_sentence_replay(self):
        for a, b in (({}, {}), ({"end_time": 99}, {"end_time": 199})):
            frames = [sentence("测", **a), sentence("测量值", True, **a),
                      sentence("电", **b), sentence("电流值", True, **b)]
            result = await self.recognize_frames(*frames, *frames)
            self.assertEqual(result[-1], Hypothesis(5, "测量值电流值", True))

    async def test_invalid_heartbeat(self):
        frame = sentence("12伏", True)
        frame["output"]["sentence"]["heartbeat"] = "false"
        self.fake(START, sentence("已有", True), frame, DONE)
        with self.assertRaisesRegex(ds.ProviderError, "invalid_sentence"):
            await collect(ds.DashScopeASR(self.cfg).recognize(pcm_chunks(PCM), ()))

    async def test_invalid_containers(self):
        for fmt, valid in [("mp3", MP3), ("wav", wav_bytes())]:
            for data in (b"BAD!", valid[:-1], valid + b"!"):
                self.fake(START, data, DONE)
                with self.assertRaises(ds.AudioError):
                    await anext(ds.DashScopeTTS(self.cfg, fmt).synthesize("测试"))

    async def test_text_limit_before_connect(self):
        engine = ds.DashScopeTTS(self.cfg)
        with self.assertRaisesRegex(ValueError, "20000"):
            await collect(engine.synthesize("字" * 20001))
        self.factory.assert_not_called()
        self.fake(START, MARK, PCM, DONE)
        self.assertEqual(await collect(engine.synthesize("字" * 20000)), [PCM])

    async def test_tts_formats(self):
        for fmt, data in [("mp3", MP3), ("pcm", b"abcdef"), ("wav", wav_bytes())]:
            ws = self.fake(START, {}, data[:1], data[1:4], data[4:], DONE)
            chunks = await collect(ds.DashScopeTTS(self.cfg, fmt).synthesize("十二伏"))
            self.assertEqual(b"".join(chunks), data)
            self.assertGreater(len(chunks), 1)
            self.assertEqual([m["header"]["action"] for m in ws.sent],
                             ["run-task", "continue-task", "finish-task"])
            self.assertEqual(len({m["header"]["task_id"] for m in ws.sent}), 1)
            payload = ws.sent[0]["payload"]
            self.assertEqual(payload["function"], "SpeechSynthesizer")
            self.assertEqual(payload["model"], "cosyvoice-v2")
            self.assertEqual(payload["parameters"], dict(format=fmt, sample_rate=16000,
                             voice="voice", text_type="PlainText"))
            self.assertEqual(ws.sent[1]["payload"]["input"], {"text": "十二伏"})
            self.assertTrue(ws.closed)

    async def test_auth(self):
        ws = self.fake("task-failed")
        with self.assertRaises(PermissionError):
            await collect(ds.DashScopeTTS(self.cfg).synthesize("测试"))
        self.assertEqual(len(ws.sent), 1)
        self.assertTrue(ws.closed)

    async def test_turn_fallback_boundary(self):
        for audio, expected in [(bytes(2), "browser_fallback"), (PCM, "interrupted")]:
            for failure, reason in [("", "disconnected"), (None, "timeout")]:
                ws = self.fake(START, audio, failure)
                key = Key("s", "t", 1)
                turns = Turns()
                turns.begin(key)
                await turns.speak(key, "12V", ds.DashScopeTTS(replace(self.cfg, timeout_ms=80)))
                if audio == PCM:
                    self.assertEqual(turns.pop(key).kind, "audio")
                event = turns.pop(key)
                self.assertEqual((event.kind, event.error), (expected, reason))
                self.assertIsNone(turns.pop(key))
                self.assertTrue(ws.closed)

    async def test_cancel_both_directions(self):
        stopped = asyncio.Event()

        async def source():
            try:
                yield PCM
                await asyncio.Event().wait()
            finally:
                stopped.set()

        for stream in (ds.DashScopeASR(self.cfg).recognize(source(), ()),
                       ds.DashScopeTTS(self.cfg).synthesize("测试")):
            ws = self.fake(START)
            task = asyncio.create_task(collect(stream))
            await asyncio.wait_for(ws.blocked.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(ws.closed)
            self.assertTrue(stopped.is_set())

    async def test_asr_timeout(self):
        ws = self.fake(START)
        with self.assertRaises(TimeoutError):
            await collect(ds.DashScopeASR(replace(self.cfg, timeout_ms=50)).recognize(
                pcm_chunks(PCM), ()))
        self.assertTrue(ws.closed)

    async def test_smoke_without_files_or_network(self):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as writer:
            writer.setparams((1, 2, 16000, 0, "NONE", ""))
            writer.writeframes(PCM)
        tts = Fake(START, MP3, DONE)
        self.factory.side_effect = [Fake(START, sentence("万用标12V", True), DONE), tts]
        output = mock_open()
        log = io.StringIO()
        with (patch.object(CloudConfig, "from_env", return_value=self.cfg),
              patch.object(Path, "read_bytes", return_value=buf.getvalue()),
              patch.object(Path, "exists", return_value=False),
              patch.object(Path, "open", output), redirect_stdout(log)):
            await run(Path("in.wav"), Path("out.mp3"))
        output().write.assert_called_once_with(MP3)
        self.assertEqual(tts.sent[1]["payload"]["input"]["text"], "万用表十二伏")
        self.assertIn("容器校验完成耗时", log.getvalue())
