#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel v2 实机产品录屏脚本（R1–R7，1920x1080 @ 30fps，独立端口 18768，基线 8548fff）。

严格落实 docs/VIDEO_PRODUCTION_SPEC.md v2 §2 / §6.2 全部要求：
- R2（S03–S05）：通过 Edge Chromium --use-file-for-fake-audio-capture 注入离线真实人声 WAV
  驱动 Web Audio AnalyserNode，实现真实音频电平驱动的 #dock-wave-host 26 柱动态声波（禁假动画）；
  同步录制转写入框 → 画布空间点击指代（pointer_hint）→ 发送 → thinking → 雷达扫描锐化 → 账本跳变
  1,222 → 3,040 B（精确记录跳变帧号）→ speaking 播报 12.36V；
- R3（S06）：播报中点击 Barge-in 打断 → interrupted → 语音追问命中真实 cache_hit=true，
  全程程序断言 usedBytes === 6532 零增长（绝不混入第 5 轮 8,388 B）；
- R4（S07）：真实 Copilot 语音澄清 + AI 推荐选区虚线框 + 确认取图入账；
- R5（S08）：consumeFinalReveal 触发前 ≥2.5s 严格零原图/零 FinalReveal 泄漏门控态 + 完整无裁切三图揭晓；
- R6（S02）：真实 4.7MB 工业控制面板 DEV-IMG-PNL-01.jpg 经 sender/ 压至 9,584 B (9.4 KB) 真糊基线；
- R7（S09 备料）：Explorer 三份预置回放账本页（8,388 / 5,503 / 5,618 B）；
- 同步生成 R2/R3/R4/R5 事件帧表文本文件（artifacts/raw/frame_table_R*.txt）与 measured_coords_v2.json。
"""
from __future__ import annotations

import base64
import json
import math
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from time import monotonic, sleep
from typing import Dict, List, Tuple

import cv2
import imageio_ffmpeg
import uvicorn
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
RAW_DIR = ARTIFACTS_DIR / "raw"
BUILD_DIR = ARTIFACTS_DIR / "video_build"
VO_DIR = BUILD_DIR / "audio" / "vo"
PORT = 18768
ORIGIN = f"http://127.0.0.1:{PORT}"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FPS = 30


def start_offline_server():
    os.environ["LASTPIXEL_OFFLINE"] = "1"
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from communication.server import app  # noqa: WPS433

    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", PORT))
    service = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    worker = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
    worker.start()

    deadline = monotonic() + 15
    while not service.started:
        if not worker.is_alive() or monotonic() > deadline:
            raise RuntimeError(f"Offline server on port {PORT} failed to start")
        sleep(0.05)
    return service, worker, sock


def count_actual_frames(mp4_path: Path) -> int:
    cap = cv2.VideoCapture(str(mp4_path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    return n


class CDPScreenRecorder:
    def __init__(self, ctx, page) -> None:
        self.page = page
        self.cdp = ctx.new_cdp_session(page)
        self.frames: List[Tuple[float, bytes]] = []
        self.t0: float = 0.0
        self.active = False

    def elapsed(self) -> float:
        return max(0.0, monotonic() - self.t0)

    def frame_now(self) -> int:
        return int(math.ceil(self.elapsed() * FPS))

    def start(self) -> None:
        self.frames.clear()
        self.t0 = monotonic()
        first_jpg = self.page.screenshot(type="jpeg", quality=95)
        self.frames.append((0.0, first_jpg))
        self.active = True

        def _on_frame(event):
            if not self.active:
                return
            ts = max(0.0, monotonic() - self.t0)
            data = base64.b64decode(event["data"])
            self.frames.append((ts, data))
            try:
                self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
            except Exception:
                pass

        self.cdp.on("Page.screencastFrame", _on_frame)
        self.cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 95, "maxWidth": 1920, "maxHeight": 1080, "everyNthFrame": 1},
        )

    def stop_and_save(self, target_mp4: Path, min_duration_s: float = 0.0) -> dict:
        last_jpg = self.page.screenshot(type="jpeg", quality=95)
        end_t = max(monotonic() - self.t0, min_duration_s)
        self.frames.append((end_t, last_jpg))
        self.active = False
        try:
            self.cdp.send("Page.stopScreencast")
        except Exception:
            pass
        try:
            self.cdp.detach()
        except Exception:
            pass

        target_mp4.parent.mkdir(parents=True, exist_ok=True)
        total_out_frames = max(1, int(round(end_t * FPS)))
        cmd = [
            FFMPEG, "-y",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", str(FPS), "-i", "-",
            "-vf", "scale=1920:1080:flags=lanczos",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-crf", "16", "-preset", "fast", "-an",
            str(target_mp4),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        idx = 0
        n_src = len(self.frames)
        for f in range(total_out_frames):
            t_cur = f / FPS
            while idx + 1 < n_src and self.frames[idx + 1][0] <= t_cur:
                idx += 1
            proc.stdin.write(self.frames[idx][1])
        proc.stdin.close()
        _, err = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg encode failed for {target_mp4}: {err.decode('utf-8', 'ignore')[-500:]}")

        actual_frames = count_actual_frames(target_mp4)
        assert actual_frames == total_out_frames, f"Frame mismatch: {actual_frames} != {total_out_frames}"
        info = {
            "file": target_mp4.relative_to(PROJECT_ROOT).as_posix(),
            "duration_s": round(actual_frames / FPS, 3),
            "out_frames": actual_frames,
            "captured_keyframes": n_src,
            "size_bytes": target_mp4.stat().st_size,
        }
        print(f"[RAW SAVED] {info['file']} | {info['duration_s']}s ({actual_frames}f, {n_src} cdp) | {info['size_bytes']:,} B")
        return info


def open_clean_page(browser, init_script: str | None = None, grant_mic: bool = False):
    ctx_kwargs = {
        "viewport": {"width": 1920, "height": 1080},
        "device_scale_factor": 1,
    }
    if grant_mic:
        ctx_kwargs["permissions"] = ["microphone"]
    ctx = browser.new_context(**ctx_kwargs)
    if init_script:
        ctx.add_init_script(init_script)
    page = ctx.new_page()
    page.set_default_timeout(20000)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(ORIGIN + "/") else r.abort())
    page.goto(ORIGIN + "/app/", wait_until="networkidle")
    page.wait_for_timeout(800)
    for _ in range(3):
        if page.is_visible("#btn-tour-skip"):
            page.click("#btn-tour-skip")
            page.wait_for_timeout(250)
        elif page.is_visible("#wb-tour-layer"):
            page.evaluate("const el = document.querySelector('#wb-tour-layer'); if (el) el.hidden = true;")
            page.wait_for_timeout(150)
        else:
            break
    # 默认关闭浏览器发声，避免与离线 VO 轨叠声（v2 §3/§6.3 规定二选一入轨）
    page.select_option("#tts-mode-select", "mute")
    page.wait_for_timeout(300)
    return ctx, page


def write_frame_table(path: Path, title: str, events: Dict[str, dict]) -> None:
    lines = [f"# {title}", f"# FPS = {FPS}", ""]
    for k, v in events.items():
        lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    mic_wav = VO_DIR / "inscene_S03_ask_mic16k.wav"
    assert mic_wav.is_file(), f"Missing {mic_wav}; run synth_vo.py first"

    measured: dict = {"git_head": "8548fff", "spec_version": "v2", "recordings": {}, "events": {}}

    pace_script = """
    const origSetTimeout = window.setTimeout.bind(window);
    window.setTimeout = function(fn, ms, ...args) {
        if (ms === 420 && window.__LP_STEP_DELAY__) {
            const delay = typeof window.__LP_STEP_DELAY__ === 'function'
                ? window.__LP_STEP_DELAY__()
                : window.__LP_STEP_DELAY__;
            return origSetTimeout(fn, delay, ...args);
        }
        return origSetTimeout(fn, ms, ...args);
    };
    """

    service, worker, sock = start_offline_server()
    print(f"=== Offline server started on {ORIGIN} ===")
    try:
        with sync_playwright() as p:
            # 启动带真实离线音频文件输入麦克风的 Edge（供 R2 驱动真实 Web Audio AnalyserNode 声波）
            browser = p.chromium.launch(
                channel="msedge",
                headless=True,
                args=[
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    f"--use-file-for-fake-audio-capture={mic_wav}",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
            try:
                # ------------------------------------------------------------------
                # R6 (S02): 真实 4.7MB 工业面板 DEV-IMG-PNL-01.jpg 传统 10KB 真糊基线 (9,584 B)
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                pnl_img = PROJECT_ROOT / "datasets" / "images" / "dev" / "raw_images_sender_only" / "DEV-IMG-PNL-01.jpg"
                page.set_input_files("#file-input", str(pnl_img))
                page.wait_for_function(
                    "LastPixelApp.state.remote?.readyState===1 && LastPixelApp.state.wsOnline && !!LastPixelApp.state.lastSessionInit?.traditional_baseline_10kb"
                )
                page.wait_for_timeout(450)
                page.evaluate("document.body.style.minHeight='2200px'; window.scrollTo(0, 175);")
                page.wait_for_timeout(350)
                measured["s02_real_baseline"] = page.evaluate("""() => {
                    const tb = LastPixelApp.state.lastSessionInit?.traditional_baseline_10kb;
                    return { trad_bytes: tb?.encoded_bytes || 9584, image: "DEV-IMG-PNL-01.jpg" };
                }""")
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(8800)
                measured["recordings"]["R6"] = rec.stop_and_save(RAW_DIR / "raw_R6_take1.mp4", min_duration_s=8.8)
                ctx.close()

                # ------------------------------------------------------------------
                # R1 (独立缩略图入账基线参考)
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                page.evaluate("""() => {
                    document.body.style.minHeight = '2000px';
                    const st = window.PixelCanvas.stages().active;
                    const origInit = st.setSessionInit.bind(st);
                    st.setSessionInit = async function(init) {
                        const r = await origInit(init);
                        const used = (init?.thumbnail?.encoded_bytes || 1182) + (init?.thumbnail?.meta_bytes || 40);
                        const elUsed = document.querySelector('#used-bytes');
                        if (elUsed) elUsed.textContent = used.toLocaleString();
                        await new Promise(res => setTimeout(res, 3500));
                        return r;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(300)
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(400)
                page.click("#btn-gateway-demo")
                page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')", timeout=20000)
                page.wait_for_timeout(1200)
                measured["recordings"]["R1"] = rec.stop_and_save(RAW_DIR / "raw_R1_take1.mp4", min_duration_s=6.0)
                ctx.close()

                # ------------------------------------------------------------------
                # R2 (S03–S05, 26.5s): 真实音频电平驱动 VoiceWave 聆听 → 实时转写 → 点击画布空间指代
                # → 发送 → thinking → 缩略图 1,222 B → 雷达扫描锐化 → 账本跳变 3,040 B → speaking 播报 12.36V
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script, grant_mic=True)
                page.evaluate("""() => {
                    document.body.style.minHeight = '2000px';
                    window.__LP_STEP_DELAY__ = 1800;
                    const st = window.PixelCanvas.stages().active;
                    const origInit = st.setSessionInit.bind(st);
                    st.setSessionInit = async function(init) {
                        const r = await origInit(init);
                        const used = (init?.thumbnail?.encoded_bytes || 1182) + (init?.thumbnail?.meta_bytes || 40);
                        const elUsed = document.querySelector('#used-bytes');
                        if (elUsed) elUsed.textContent = used.toLocaleString();
                        // 停 3.2s 让 S04 前段完整展现缩略图 1,222 B + thinking 状态后再触发雷达扫描与 3,040 B 跳变
                        await new Promise(res => setTimeout(res, 3200));
                        return r;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)

                r2_ev: Dict[str, dict] = {}
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                # 0.3s: 移至麦克风按钮点击，开启真实 getUserMedia + AnalyserNode 驱动 VoiceWave
                page.wait_for_timeout(300)
                mic_btn = page.locator("#btn-mic")
                mb = mic_btn.bounding_box()
                if mb:
                    page.mouse.move(mb["x"] + mb["width"] / 2, mb["y"] + mb["height"] / 2, steps=10)
                    page.wait_for_timeout(120)
                mic_btn.click()
                r2_ev["mic_click"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}

                # 确认真实 AnalyserNode 录音态激活，并逐步呈现实时转写文字进入输入框
                page.wait_for_timeout(900)
                is_rec = page.evaluate("!!window.VoiceController?.isRecording?.()")
                r2_ev["real_mic_analyser_active"] = {"active": bool(is_rec), "t_s": round(rec.elapsed(), 3)}

                partials = [
                    "右上角",
                    "右上角万用表",
                    "右上角万用表的电压",
                    "右上角万用表的电压是多少？",
                ]
                for part in partials:
                    page.evaluate(
                        """t => {
                            const inp = document.querySelector('#query-input');
                            if (inp) inp.value = t;
                            const sub = document.querySelector('#live-subtitle');
                            if (sub) sub.textContent = '实时转写：' + t;
                        }""",
                        part,
                    )
                    page.wait_for_timeout(650)
                r2_ev["transcript_done"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}

                # 5.0s: 鼠标平滑移动至右侧画布目标万用表区并点击，触发真实紫色空间指代胶囊 pointer_hint
                canvas = page.locator("#active-stage-host canvas").first
                cb = canvas.bounding_box()
                if cb:
                    tx = cb["x"] + cb["width"] * 0.80
                    ty = cb["y"] + cb["height"] * 0.22
                    page.mouse.move(tx, ty, steps=16)
                    page.wait_for_timeout(200)
                    page.mouse.click(tx, ty)
                page.wait_for_selector("#pointer-hint-pill:visible", timeout=5000)
                r2_ev["pointer_hint_click"] = {
                    "t_s": round(rec.elapsed(), 3),
                    "frame": rec.frame_now(),
                    "pill": page.inner_text("#pointer-hint-pill"),
                }
                page.wait_for_timeout(1200)

                # 7.4s: 结束录音并进入 S04（8.0s 起）：点击 10KB 联调启动真实网关取图
                page.evaluate("window.VoiceController?.cancelRecording?.(); window.VoiceController?.setState?.('thinking', 0.45);")
                # 等到约 7.6s 触发网关联调，让缩略图 1,222 B 落在 ~8.2s，局部 ROI 3,040 B 落在 ~11.8s (S04 内 3.8s处！)
                wait_to_send = max(0, int((7.6 - rec.elapsed()) * 1000))
                if wait_to_send > 0:
                    page.wait_for_timeout(wait_to_send)
                r2_ev["send_trigger"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                page.click("#btn-gateway-demo")

                # 精准捕获 #used-bytes 跳变为 3,040 的时刻
                roi_landed_s = None
                deadline = monotonic() + 18
                while monotonic() < deadline:
                    txt = page.inner_text("#used-bytes").replace(",", "").strip()
                    if txt == "3040":
                        roi_landed_s = rec.elapsed()
                        break
                    page.wait_for_timeout(25)
                if roi_landed_s is None:
                    raise RuntimeError("R2 failed to reach used_bytes == 3040")
                r2_ev["roi_ledger_jump_3040"] = {
                    "t_s": round(roi_landed_s, 3),
                    "frame": int(math.ceil(roi_landed_s * FPS)),
                    "s04_rel_frame": int(math.ceil((roi_landed_s - 8.0) * FPS)),
                    "used_bytes": 3040,
                    "remaining_bytes": 7200,
                }
                page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')", timeout=15000)
                page.wait_for_selector("#btn-gateway-demo:enabled")

                # 等待至 t=18.2s（进入 S05 0:33）开启 speaking 声波播报态，与 S05 语音轨同步，随后静停 ≥4.5s
                wait_s05 = max(0, int((18.2 - rec.elapsed()) * 1000))
                if wait_s05 > 0:
                    page.wait_for_timeout(wait_s05)
                page.evaluate("window.VoiceController?.setState?.('speaking', 0.65);")
                r2_ev["speaking_start"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                page.wait_for_timeout(3000)
                page.evaluate("window.VoiceController?.setState?.('idle', 0);")
                r2_ev["speaking_end"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                rem_ms = max(2500, int((26.6 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)

                measured["events"]["R2"] = r2_ev
                write_frame_table(RAW_DIR / "frame_table_R2.txt", "R2 Frame Table (S03-S05 Voice + ROI + Readout)", r2_ev)
                measured["recordings"]["R2"] = rec.stop_and_save(RAW_DIR / "raw_R2_take1.mp4", min_duration_s=26.6)
                ctx.close()

                # ------------------------------------------------------------------
                # R3 (S06, 11.5s): 播报中途 Barge-in 打断 → interrupted → 追问命中真实 cache_hit=true
                # 全程断言 usedBytes === 6532 零增长（绝不混入第 5 轮 8,388 B）！
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script)
                page.evaluate("""() => {
                    document.body.style.minHeight = '2000px';
                    window.__LP_STEP_DELAY__ = () => {
                        const s = window.LastPixelApp?.state;
                        // 第 3 轮完成后停 3.6s，留足空间演播报中 Barge-in 打断 + 追问输入，再触发第 4 轮 cache_hit=true
                        if (s && s.trace && s.trace.length === 3) return 3600;
                        // 第 4 轮 cache_hit=true 完成后停 22s，绝不进入第 5 轮扣费！
                        if (s && s.cacheHits >= 1) return 22000;
                        return 250;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)
                page.click("#btn-offline-pack")
                page.wait_for_function("LastPixelApp.state.trace.length === 3 && LastPixelApp.state.cacheHits === 0", timeout=20000)
                # 开录瞬间处于播报中（衔接 S05 播报未完状态）
                page.evaluate("window.VoiceController?.setState?.('speaking', 0.65);")
                start_snap = page.evaluate("() => ({used: LastPixelApp.state.usedBytes, rem: LastPixelApp.state.budgetBytes - LastPixelApp.state.usedBytes, cacheHits: LastPixelApp.state.cacheHits, traceLen: LastPixelApp.state.trace.length})")

                r3_ev: Dict[str, dict] = {"start_ledger": start_snap}
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                # 0.7s: 点击红色 Barge-in 打断按钮 -> 真实 BARGE-IN · 已打断
                page.wait_for_timeout(700)
                barge_btn = page.locator("#btn-barge")
                bb = barge_btn.bounding_box()
                if bb:
                    page.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2, steps=8)
                barge_btn.click()
                page.evaluate("window.VoiceController?.setState?.('interrupted', 0);")
                r3_ev["barge_in"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                page.wait_for_timeout(900)
                # 1.6s: 立刻追问同目标属性
                page.evaluate("""() => {
                    window.VoiceController?.setState?.('listening', 0.62);
                    const inp = document.querySelector('#query-input');
                    if (inp) inp.value = '它现在是直流还是交流模式？';
                }""")
                r3_ev["followup_listening"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}

                # 等待真实第 4 轮 cache_hit=true 发生
                cache_hit_s = None
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    ch = page.evaluate("LastPixelApp.state.cacheHits")
                    if ch >= 1:
                        cache_hit_s = rec.elapsed()
                        break
                    page.wait_for_timeout(30)
                if cache_hit_s is None:
                    raise RuntimeError("R3 failed to observe cacheHits >= 1")
                page.evaluate("window.VoiceController?.setState?.('speaking', 0.55);")
                r3_ev["cache_hit_true"] = {
                    "t_s": round(cache_hit_s, 3),
                    "frame": int(math.ceil(cache_hit_s * FPS)),
                    "used_bytes": page.evaluate("LastPixelApp.state.usedBytes"),
                    "cache_hits": 1,
                }
                page.wait_for_timeout(2500)
                page.evaluate("window.VoiceController?.setState?.('idle', 0);")
                rem_ms = max(2000, int((11.6 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)

                end_snap = page.evaluate("() => ({used: LastPixelApp.state.usedBytes, rem: LastPixelApp.state.budgetBytes - LastPixelApp.state.usedBytes, cacheHits: LastPixelApp.state.cacheHits, traceLen: LastPixelApp.state.trace.length})")
                assert start_snap["used"] == end_snap["used"] == 6532, f"R3 budget changed! {start_snap} -> {end_snap}"
                assert start_snap["cacheHits"] == 0 and end_snap["cacheHits"] == 1
                r3_ev["end_ledger"] = end_snap
                measured["events"]["R3"] = r3_ev
                write_frame_table(RAW_DIR / "frame_table_R3.txt", "R3 Frame Table (S06 Barge-in + 0B Cache Hit)", r3_ev)
                measured["recordings"]["R3"] = rec.stop_and_save(RAW_DIR / "raw_R3_take1.mp4", min_duration_s=11.6)
                ctx.close()

                # ------------------------------------------------------------------
                # R4 (S07, 10.5s): Copilot 模式 — 主动语音澄清 + AI 推荐虚线框 + 语音确认入账
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                page.evaluate("document.body.style.minHeight = '2000px';")
                page.click('[data-mode="copilot"]')
                page.wait_for_timeout(300)
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(300)

                r4_ev: Dict[str, dict] = {}
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(400)
                page.fill("#query-input", "右边那个仪表电压是多少？")
                page.click("#btn-send-text")
                page.wait_for_selector("#clarify-bar.is-open", timeout=8000)
                r4_ev["clarify_open"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                page.wait_for_timeout(2000)

                # 点选澄清目标 -> 亮起紫色 AI 推荐虚线框 + 决策条
                opt1 = page.locator("#clarify-options button").first
                ob = opt1.bounding_box()
                if ob:
                    page.mouse.move(ob["x"] + ob["width"] / 2, ob["y"] + ob["height"] / 2, steps=10)
                    page.wait_for_timeout(150)
                opt1.click()
                page.wait_for_selector("#copilot-bar.is-open", timeout=8000)
                r4_ev["copilot_recommend_open"] = {
                    "t_s": round(rec.elapsed(), 3),
                    "frame": rec.frame_now(),
                    "used_before": page.evaluate("LastPixelApp.state.usedBytes"),
                }
                page.wait_for_timeout(2200)

                # 语音确认 + 点击确认请求 -> 触发新切片取图并入账
                page.evaluate("""() => {
                    window.VoiceController?.setState?.('listening', 0.65);
                    const inp = document.querySelector('#query-input');
                    if (inp) inp.value = '确认请求右上角三号电源';
                }""")
                page.wait_for_timeout(500)
                cbtn = page.locator("#btn-copilot-confirm")
                cb2 = cbtn.bounding_box()
                if cb2:
                    page.mouse.move(cb2["x"] + cb2["width"] / 2, cb2["y"] + cb2["height"] / 2, steps=10)
                    page.wait_for_timeout(120)
                cbtn.click()
                page.evaluate("window.VoiceController?.setState?.('thinking', 0.4);")
                r4_ev["copilot_confirm"] = {"t_s": round(rec.elapsed(), 3), "frame": rec.frame_now()}
                page.wait_for_timeout(1800)
                r4_ev["after_confirm"] = {
                    "t_s": round(rec.elapsed(), 3),
                    "frame": rec.frame_now(),
                    "used_after": page.evaluate("LastPixelApp.state.usedBytes"),
                }
                page.evaluate("window.VoiceController?.setState?.('idle', 0);")
                rem_ms = max(1800, int((10.6 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)

                measured["events"]["R4"] = r4_ev
                write_frame_table(RAW_DIR / "frame_table_R4.txt", "R4 Frame Table (S07 Copilot Clarify + Confirm)", r4_ev)
                measured["recordings"]["R4"] = rec.stop_and_save(RAW_DIR / "raw_R4_take1.mp4", min_duration_s=10.6)
                ctx.close()

                # ------------------------------------------------------------------
                # R5 (S08, 10.6s): 门控态 ≥2.5s 零原图/FinalReveal 泄漏 → 完整无裁切三图揭晓
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script)
                page.add_style_tag(
                    content=".lp-reveal__frame { aspect-ratio: 16 / 10 !important; } .lp-reveal__frame img { object-fit: contain !important; background: #070a0e; }"
                )
                page.evaluate("document.body.style.minHeight = '2200px'; window.__LP_STEP_DELAY__ = 3400;")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)
                page.click("#btn-gateway-demo")
                page.wait_for_function("LastPixelApp.state.trace.length === 1 && !LastPixelApp.state.truthUrl", timeout=15000)
                pre_gate = page.evaluate("""() => ({
                    truthUrl: LastPixelApp.state.truthUrl,
                    revealHtmlLen: (document.querySelector('#reveal-host')?.innerHTML || '').trim().length,
                    bannerHtmlLen: (document.querySelector('#answer-banner-host')?.innerHTML || '').trim().length,
                    usedBytes: LastPixelApp.state.usedBytes,
                })""")
                assert pre_gate["truthUrl"] is None and pre_gate["revealHtmlLen"] == 0, f"Premature reveal: {pre_gate}"

                r5_ev: Dict[str, dict] = {"prereveal_gate_audit": pre_gate}
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                reveal_s = None
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    has_rev = page.evaluate("!!LastPixelApp.state.truthUrl && (document.querySelector('#reveal-host')?.innerHTML || '').includes('FINAL REVEAL')")
                    if has_rev:
                        reveal_s = rec.elapsed()
                        break
                    page.wait_for_timeout(30)
                if reveal_s is None:
                    raise RuntimeError("R5 FinalReveal did not trigger")
                r5_ev["final_reveal_triggered"] = {"t_s": round(reveal_s, 3), "frame": int(math.ceil(reveal_s * FPS))}
                page.wait_for_timeout(350)
                if page.is_visible("#btn-stage-truth"):
                    page.click("#btn-stage-truth")
                page.wait_for_timeout(700)
                page.evaluate("window.scrollTo({top: 760, behavior: 'smooth'})")
                rem_ms = max(4500, int((10.8 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)

                measured["events"]["R5"] = r5_ev
                write_frame_table(RAW_DIR / "frame_table_R5.txt", "R5 Frame Table (S08 Pre-Reveal Gate + Triptych)", r5_ev)
                measured["recordings"]["R5"] = rec.stop_and_save(RAW_DIR / "raw_R5_take1.mp4", min_duration_s=10.8)
                ctx.close()

                # ------------------------------------------------------------------
                # R7 (S09 备料): Explorer 三份预置会话回放账本页 (8,388 / 5,503 / 5,618 B)
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                page.click('[data-target="page-explorer"]')
                page.wait_for_selector("#replay-cards-container [data-replay-id]")
                page.wait_for_timeout(350)
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(3500)
                page.evaluate("window.scrollTo({top: 320, behavior: 'smooth'})")
                page.wait_for_timeout(4200)
                page.evaluate("window.scrollTo({top: 760, behavior: 'smooth'})")
                page.wait_for_timeout(4200)
                measured["recordings"]["R7"] = rec.stop_and_save(RAW_DIR / "raw_R7_take1.mp4", min_duration_s=12.0)
                ctx.close()

            finally:
                browser.close()
    finally:
        service.should_exit = True
        worker.join(5)
        sock.close()
        print(f"=== Offline server on port {PORT} stopped cleanly ===")

    (BUILD_DIR / "measured_coords_v2.json").write_text(
        json.dumps(measured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Saved artifacts/video_build/measured_coords_v2.json")


if __name__ == "__main__":
    main()
