"""Offline speech bridge walkthrough. Run with -m receiver.speech.demo_offline_pipeline.

Only 'in' and 'out' rows are gateway messages. Decode audio_base64 into
audio_bytes for replay. 'probe' rows observe the simulated engines and checks.
Times are relative to each scenario, not measurements of provider latency.
"""
import argparse
import asyncio
import base64
import json
from time import perf_counter

from .adapters import Hypothesis
from .gateway_bridge import GatewayBridge, PCM_FORMAT, VERSION

PCM = b"\x01\x00" * 320
LATE = b"\x7f\x00" * 320
ANSWER = "STM32-F103，读数 -000.1146 mVDC（直流 -000.1146 mV），电源 3.30 V。"


class OfflineASR:
    def __init__(self, demo):
        self.demo = demo
        self.ready = asyncio.Event()
        self.late = asyncio.Event()

    async def recognize(self, chunks, hotwords):
        async for _ in chunks:
            if not self.ready.is_set():
                yield Hypothesis(1, "右边万用标")
                self.ready.set()
        if self.demo.name == "manual":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.demo.probe("late_asr_attempt", text="右边的迟到结果")
                self.late.set()
                yield Hypothesis(2, "右边的迟到结果", True)
                return
        yield Hypothesis(2, "右边万用标读数是多少？", True)


class OfflineTTS:
    def __init__(self, demo):
        self.demo = demo
        self.ready = asyncio.Event()
        self.late = asyncio.Event()
        self.calls = 0

    async def synthesize(self, text):
        self.calls += 1
        old = self.demo.name == "interrupt" and self.calls == 1
        self.demo.probe("tts_input", turn="1" if old else self.demo.turn, text=text)
        if self.demo.name == "before":
            raise ConnectionError
        yield PCM
        if self.demo.name == "after":
            raise ConnectionError
        if old:
            self.ready.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.demo.probe("late_audio_attempt", turn="1", chunk_seq=1)
                self.late.set()
                yield LATE
                return
        yield PCM


class Demo:
    def __init__(self, name):
        self.name = name
        self.session = "offline-" + name
        self.turn = "1"
        self.asr = OfflineASR(self)
        self.tts = OfflineTTS(self)
        self.bridge = GatewayBridge(self.asr, self.tts)
        self.rows = []
        self.states = {}
        self.start = perf_counter()

    def record(self, direction, message):
        row = dict(message)
        if "audio_bytes" in row:
            data = row.pop("audio_bytes")
            row.update(audio_base64=base64.b64encode(data).decode("ascii"), byte_count=len(data))
        turn = row["turn_id"]
        prev = self.states.get(turn, "idle")
        state = prev
        if prev not in ("cancelled", "completed", "failed"):
            state = {"audio_chunk": "listening", "asr_partial": "partial",
                     "asr_final": "locked" if row.get("is_manual_edit") else "final",
                     "tts_request": "synthesizing", "tts_audio_chunk": "streaming",
                     "cancel_ack": "cancelled", "turn_completed": "completed",
                     "turn_error": "failed"}.get(row["type"], prev)
        self.states[turn] = state
        row.setdefault("chunk_seq", None)
        row.update(direction=direction, elapsed_ms=round((perf_counter() - self.start) * 1000, 3),
                   state_before=prev, state_after=state)
        self.rows.append(row)

    def message(self, kind, **fields):
        return dict(version=VERSION, type=kind, session_id=self.session, turn_id=self.turn, **fields)

    def probe(self, kind, turn=None, **fields):
        self.record("probe", self.message(kind, **fields) | {"turn_id": turn or self.turn})

    def outputs(self, events):
        for event in events:
            self.record("out", event)

    def send(self, kind, **fields):
        message = self.message(kind, **fields)
        self.record("in", message)
        self.outputs(self.bridge.handle(message))

    def drain(self, turn=None):
        self.outputs(self.bridge.drain(self.session, turn or self.turn))

    async def run(self):
        if self.name in ("normal", "manual"):
            self.send("audio_chunk", chunk_seq=0, format=PCM_FORMAT, audio_bytes=PCM, is_final=False)
            await self.asr.ready.wait()
            self.drain()
            self.send("audio_chunk", chunk_seq=1, format=PCM_FORMAT, audio_bytes=PCM, is_final=True)
            if self.name == "manual":
                self.send("manual_edit", text="左边万用表读数是多少？")
                await self.asr.late.wait()
            await self.bridge.wait()
            self.drain()
            finals = [r for r in self.rows if r["type"] == "asr_final"]
            if len(finals) != 1 or (self.name == "manual" and not finals[0]["is_manual_edit"]):
                raise RuntimeError("unexpected transcript")
            self.probe("confirmed_question", text=finals[0]["text"])
        self.send("tts_request", raw_text=ANSWER if self.name == "normal" else "电源 3.30 V")
        if self.name == "interrupt":
            await self.tts.ready.wait()
            self.drain()
            self.send("cancel", reason="user_interrupt")
            self.send("cancel", reason="user_interrupt")
            self.turn = "2"
            self.send("tts_request", raw_text="新轮 12 V")
            await self.tts.late.wait()
        await self.bridge.wait()
        self.drain("1")
        if self.turn != "1":
            self.drain()
        if self.name in ("before", "after"):
            self.send("tts_request", raw_text="电源 3.30 V")
            await self.bridge.wait()
            self.drain()
        events = [r for r in self.rows if r["direction"] == "out"]
        leaked = sum(r["type"] == "tts_audio_chunk" and
                     (r["state_before"] == "cancelled" or base64.b64decode(r["audio_base64"]) == LATE)
                     for r in events)
        self.probe("summary", late_audio_chunks=leaked,
                   cancel_acks=sum(r["type"] == "cancel_ack" for r in events),
                   fallbacks=sum(r["type"] == "browser_fallback_required" for r in events))
        return {"scenario": self.name, "timeline": self.rows}


async def replay():
    scenarios = []
    for name in ("normal", "manual", "interrupt", "before", "after"):
        scenarios.append(await asyncio.wait_for(Demo(name).run(), timeout=3))
    return {"report_version": 1, "offline": True, "scenarios": scenarios}


def main(argv=None):
    parser = argparse.ArgumentParser(description="语音网关离线演示，使用模拟音频和引擎")
    parser.add_argument("--json", action="store_true", help="输出 JSON 回放报告")
    args = parser.parse_args(argv)
    report = asyncio.run(replay())
    if args.json:
        print(json.dumps(report, ensure_ascii=True))
        return
    print("离线模拟 | in/out 为网关事件，probe 为观测值，时间从各场景起点计算")
    titles = {"normal": "热词修正与工业读数", "manual": "手改锁定",
              "interrupt": "打断与新轮次", "before": "首包前失败", "after": "首包后断连"}
    for scenario in report["scenarios"]:
        print(f"\n[{titles[scenario['scenario']]}]")
        for row in scenario["timeline"]:
            detail = " ".join(f"{k}={v}" for k, v in row.items() if k in {
                "raw_text", "corrected_text", "text", "failure_stage", "reason", "byte_count",
                "late_audio_chunks", "fallbacks", "cancel_acks", "error_code"})
            print(f"{row['elapsed_ms']:8.3f} ms {row['direction']:5} {row['type']} "
                  f"session_id={row['session_id']} turn_id={row['turn_id']} "
                  f"chunk_seq={row['chunk_seq']} {row['state_before']} -> {row['state_after']} {detail}")


if __name__ == "__main__":
    main()
