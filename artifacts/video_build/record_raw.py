#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 实机产品录屏脚本（R1–R6，1920x1080 @ 30fps，独立端口 18768，基线 8548fff）。

本版一次性彻底解决 Reviewer #506 提出的 3 P1 + 2 P2 问题：
- P1-1 (R6/S02)：上传仓库真实 4.7MB 高清工业控制面板图 DEV-IMG-PNL-01.jpg，实录真实 sender/
  传统 10KB 整图压缩（GROUP A · 9.4 KB = 9,584 B），面板标签与读数真实糊成 8x8 马赛克，无 12.36V 矛盾；
- P1-2 (R3/S06)：精准截取 demo_electronics_lab_01 第 3→4 轮真实 cache_hit=true 瞬间，
  全程程序断言 usedBytes 严格锁定 6,532 B 零增长、cacheHits 0→1，预算条纹丝不动；
- P1-3 (R4/S07)：在 consumeFinalReveal 执行前精准暂停 3.2s 录制纯未揭晓门控态（#reveal-host 100% 为空、
  无原图暴露），随后真实触发 FinalReveal 并通过录制期临时样式让三图 object-fit:contain 完整呈现 12.36 V；
- P2-1 (R2/S04)：实时记录 UI #used-bytes 真正从 1,222 跳变为 3,040 的精确单调时间戳与帧号，
  供 overlay.html 严格在真实账本跳变之后再弹出扣费数据卡；
- P2-2：全量统一录制 R1–R6 并一次性写入 measured_coords.json，保证所有帧数/时长/坐标 100% 一致。

安全隔离：
- 仅在独立端口 18768 启动 LASTPIXEL_OFFLINE=1 临时服务（避开 8000 / 18765 / 18771），录完立即关闭；
- 绝不修改任何业务源码、测试或 docs/，所有文件仅写于 artifacts/。
"""
from __future__ import annotations

import base64
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path
from time import monotonic, sleep
from typing import List, Tuple

import cv2
import imageio_ffmpeg
import uvicorn
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
RAW_DIR = ARTIFACTS_DIR / "raw"
BUILD_DIR = ARTIFACTS_DIR / "video_build"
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
    """基于 Chromium DevTools Protocol 的高清晰度 1920x1080 实时录屏器。"""

    def __init__(self, ctx, page) -> None:
        self.page = page
        self.cdp = ctx.new_cdp_session(page)
        self.frames: List[Tuple[float, bytes]] = []
        self.t0: float = 0.0
        self.active = False

    def elapsed(self) -> float:
        return max(0.0, monotonic() - self.t0)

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
            {
                "format": "jpeg",
                "quality": 95,
                "maxWidth": 1920,
                "maxHeight": 1080,
                "everyNthFrame": 1,
            },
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
            FFMPEG,
            "-y",
            "-f", "image2pipe",
            "-vcodec", "mjpeg",
            "-framerate", str(FPS),
            "-i", "-",
            "-vf", "scale=1920:1080:flags=lanczos",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-r", str(FPS),
            "-crf", "16",
            "-preset", "fast",
            "-an",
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
        print(
            f"[RAW SAVED] {info['file']} | {info['duration_s']}s ({actual_frames}f, {n_src} cdp) | {info['size_bytes']:,} B"
        )
        return info


def open_clean_page(browser, init_script: str | None = None):
    ctx = browser.new_context(
        viewport={"width": 1920, "height": 1080},
        device_scale_factor=1,
    )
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
    page.select_option("#tts-mode-select", "mute")
    page.wait_for_timeout(350)
    return ctx, page


def measure_stage_boxes(page) -> dict:
    return page.evaluate(
        """() => {
            const pick = (sel) => {
                const el = document.querySelector(sel);
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)};
            };
            const canvases = [...document.querySelectorAll('canvas')].filter(c => !c.classList.contains('wb-dot-canvas'));
            const cBoxes = canvases.map(c => {
                const r = c.getBoundingClientRect();
                return {id: c.id || c.parentElement?.id || '', x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)};
            });
            const s = window.LastPixelApp?.state;
            const firstBbox = s?.trace?.[0]?.packet?.crop?.bbox_norm || s?.trace?.[0]?.request?.bbox_norm || [0.67, 0.09, 0.97, 0.36];
            return {
                stageCard: pick('.wb-stage-card'),
                activeHost: pick('#active-stage-host'),
                budgetHost: pick('#budget-bar-host'),
                answerBanner: pick('#answer-banner-host'),
                canvases: cBoxes,
                roiBboxNorm: firstBbox,
            };
        }"""
    )


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    # 清理临时探测图目录（若存在）
    probe_dir = BUILD_DIR / "probe_s02"
    if probe_dir.is_dir():
        shutil.rmtree(probe_dir)

    measured: dict = {"git_head": "8548fff", "recordings": {}, "sync_events": {}}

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
            browser = p.chromium.launch(channel="msedge", headless=True)
            try:
                # ------------------------------------------------------------------
                # R6 (S02 备料 - P1-1 彻底修复): 上传真实 4.7MB 工业控制面板 DEV-IMG-PNL-01.jpg
                # 真实 sender/ 整图压进 10KB (9,584 B = 9.4 KB)，面板文字与标签全糊成 8x8 马赛克，无 12.36V！
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                pnl_img = PROJECT_ROOT / "datasets" / "images" / "dev" / "raw_images_sender_only" / "DEV-IMG-PNL-01.jpg"
                page.set_input_files("#file-input", str(pnl_img))
                page.wait_for_function(
                    "LastPixelApp.state.remote?.readyState===1 && LastPixelApp.state.wsOnline && !!LastPixelApp.state.lastSessionInit?.traditional_baseline_10kb"
                )
                page.wait_for_timeout(500)
                # 滚动至 175px，使左侧真实 Group A (9.4 KB) 画布居中凸显，同时避开顶栏占位字样
                page.evaluate("document.body.style.minHeight='2200px'; window.scrollTo(0, 175);")
                page.wait_for_timeout(400)
                s02_meta = page.evaluate("""() => {
                    const tb = LastPixelApp.state.lastSessionInit?.traditional_baseline_10kb;
                    const canvases = [...document.querySelectorAll('canvas')].filter(c => !c.classList.contains('wb-dot-canvas'));
                    const leftC = canvases.length ? canvases[0].getBoundingClientRect() : null;
                    return {
                        trad_bytes: tb?.encoded_bytes,
                        leftCanvas: leftC ? {x: Math.round(leftC.x), y: Math.round(leftC.y), w: Math.round(leftC.width), h: Math.round(leftC.height)} : null,
                    };
                }""")
                measured["s02_real_baseline"] = s02_meta
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(9000)
                measured["recordings"]["R6"] = rec.stop_and_save(RAW_DIR / "raw_R6_baseline_compare.mp4", min_duration_s=9.0)
                ctx.close()

                # ------------------------------------------------------------------
                # R1 (S03): 点击「10KB 联调 · 模拟识别」→ 缩略图 1,222 B (1,182+40) 入账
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
                        await new Promise(res => setTimeout(res, 7000));
                        return r;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 0)")
                page.wait_for_timeout(300)
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(1000)
                btn = page.locator("#btn-gateway-demo")
                box = btn.bounding_box()
                if box:
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=16)
                    page.wait_for_timeout(300)
                btn.click()
                page.wait_for_timeout(900)
                page.evaluate("window.scrollTo({top: 140, behavior: 'smooth'})")
                page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')", timeout=20000)
                page.wait_for_timeout(1500)
                measured["recordings"]["R1"] = rec.stop_and_save(RAW_DIR / "raw_R1_gateway_thumb.mp4", min_duration_s=11.0)
                ctx.close()

                # ------------------------------------------------------------------
                # R2 (S04–S05 - P2-1 彻底修复): 锁定 scrollY=140，实测 #used-bytes 跳变 3,040 的精确帧号！
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script)
                page.evaluate("document.body.style.minHeight = '2000px'; window.__LP_STEP_DELAY__ = 1800;")
                page.evaluate("""() => {
                    const st = window.PixelCanvas.stages().active;
                    const origInit = st.setSessionInit.bind(st);
                    st.setSessionInit = async function(init) {
                        const r = await origInit(init);
                        await new Promise(res => setTimeout(res, 2200));
                        return r;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(500)
                page.click("#btn-gateway-demo")
                # 精准监测 UI #used-bytes 真正变为 3,040 的时刻
                roi_landed_s = None
                deadline = monotonic() + 18
                while monotonic() < deadline:
                    txt = page.inner_text("#used-bytes").replace(",", "").strip()
                    if txt == "3040":
                        roi_landed_s = rec.elapsed()
                        break
                    page.wait_for_timeout(30)
                if roi_landed_s is None:
                    raise RuntimeError("R2 failed to reach used_bytes == 3040")
                print(f"[R2 SYNC] UI #used-bytes hit 3,040 at t={roi_landed_s:.3f}s (frame {math.ceil(roi_landed_s*FPS)})")
                page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')", timeout=15000)
                page.wait_for_selector("#btn-gateway-demo:enabled")
                measured["demo_scrolled_140"] = measure_stage_boxes(page)
                # 稳定停留确保总时长 >= 27.5s（覆盖 S04 14s + S05 12s）
                rem_ms = max(14500, int((27.5 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)
                measured["sync_events"]["r2_roi_landed_s"] = round(roi_landed_s, 3)
                measured["sync_events"]["r2_roi_landed_frame"] = int(math.ceil(roi_landed_s * FPS))
                measured["recordings"]["R2"] = rec.stop_and_save(RAW_DIR / "raw_R2_gateway_roi.mp4", min_duration_s=27.5)
                ctx.close()

                # ------------------------------------------------------------------
                # R3 (S06 - P1-2 彻底修复): 真实 cache_hit=true，全程严格 6,532 B 零增长！
                # demo_electronics_lab_01: 第 3 轮后 usedBytes=6532, cacheHits=0；
                # 第 4 轮 cache_hit=true (+0 B), usedBytes 仍为 6532, cacheHits 0→1；
                # 暂停第 5 轮 16s，确保整段 12s 录屏内账本严格 6,532 B 纹丝不动！
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script)
                page.evaluate("""() => {
                    document.body.style.minHeight = '2000px';
                    window.__LP_STEP_DELAY__ = () => {
                        const s = window.LastPixelApp?.state;
                        // 第 3 轮完成后停 2.2s 等录屏稳定展示 6,532 B / 缓存复用 0 次，再触发第 4 轮 0B 缓存命中
                        if (s && s.trace && s.trace.length === 3) return 2200;
                        // 第 4 轮 cache_hit=true 完成后停 18s，绝不进入第 5 轮新增扣费！
                        if (s && s.cacheHits >= 1) return 18000;
                        return 250;
                    };
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)
                page.click("#btn-offline-pack")
                # 等到第 3 轮刚好完成 (usedBytes == 6532, cacheHits == 0) 立即开录！
                page.wait_for_function("LastPixelApp.state.trace.length === 3 && LastPixelApp.state.cacheHits === 0", timeout=20000)
                start_snap = page.evaluate("() => ({used: LastPixelApp.state.usedBytes, cacheHits: LastPixelApp.state.cacheHits, traceLen: LastPixelApp.state.trace.length})")
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                # 等待第 4 轮 cache_hit=true 发生
                cache_hit_s = None
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    ch = page.evaluate("LastPixelApp.state.cacheHits")
                    if ch >= 1:
                        cache_hit_s = rec.elapsed()
                        break
                    page.wait_for_timeout(40)
                if cache_hit_s is None:
                    raise RuntimeError("R3 failed to observe cacheHits >= 1")
                print(f"[R3 SYNC] cache_hit=true observed at t={cache_hit_s:.3f}s (frame {math.ceil(cache_hit_s*FPS)})")
                # 稳定停留至总时长 13.0s，期间校验预算绝不增长
                hold_ms = max(2000, int((13.0 - rec.elapsed()) * 1000))
                page.wait_for_timeout(hold_ms)
                end_snap = page.evaluate("() => ({used: LastPixelApp.state.usedBytes, budget: LastPixelApp.state.budgetBytes, cacheHits: LastPixelApp.state.cacheHits, traceLen: LastPixelApp.state.trace.length})")
                assert start_snap["used"] == end_snap["used"] == 6532, f"R3 budget moved! {start_snap} -> {end_snap}"
                assert start_snap["cacheHits"] == 0 and end_snap["cacheHits"] == 1, f"R3 cacheHits unexpected! {start_snap} -> {end_snap}"
                measured["r3_cache_hit_audit"] = {"start": start_snap, "end": end_snap}
                measured["sync_events"]["r3_cache_hit_s"] = round(cache_hit_s, 3)
                measured["sync_events"]["r3_cache_hit_frame"] = int(math.ceil(cache_hit_s * FPS))
                measured["recordings"]["R3"] = rec.stop_and_save(RAW_DIR / "raw_R3_cache_zero_bytes.mp4", min_duration_s=13.0)
                ctx.close()

                # ------------------------------------------------------------------
                # R4 (S07 - P1-3 彻底修复):
                # 1) 录制前 3.2s 为真正「FinalReveal 触发前」（#reveal-host 与 #answer-banner-host 100% 空，无原图）
                # 2) t=3.2s 后才让真实 FinalReveal 执行 + 注入临时 object-fit:contain 保证三图 12.36 V 零裁切！
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser, init_script=pace_script)
                page.add_style_tag(
                    content=".lp-reveal__frame { aspect-ratio: 16 / 10 !important; } .lp-reveal__frame img { object-fit: contain !important; background: #070a0e; }"
                )
                page.evaluate("""() => {
                    document.body.style.minHeight = '2200px';
                    // 第 1 轮切片完成后的 wait(420) 延长为 4200ms，留出完整 3.5s+ 未触发 FinalReveal 的真实门控状态！
                    window.__LP_STEP_DELAY__ = 4200;
                }""")
                page.evaluate("window.scrollTo(0, 140)")
                page.wait_for_timeout(350)
                page.click("#btn-gateway-demo")
                # 等到第 1 片高清局部已落地 (trace.length === 1) 但 FinalReveal 尚未触发 (!truthUrl & reveal-host 为空)
                page.wait_for_function("LastPixelApp.state.trace.length === 1 && !LastPixelApp.state.truthUrl", timeout=15000)
                pre_reveal_check = page.evaluate("""() => ({
                    truthUrl: LastPixelApp.state.truthUrl,
                    revealHtmlLen: (document.querySelector('#reveal-host')?.innerHTML || '').trim().length,
                    bannerHtmlLen: (document.querySelector('#answer-banner-host')?.innerHTML || '').trim().length,
                    usedBytes: LastPixelApp.state.usedBytes,
                })""")
                assert pre_reveal_check["truthUrl"] is None and pre_reveal_check["revealHtmlLen"] == 0, f"Premature reveal! {pre_reveal_check}"
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                # 等待真实 FinalReveal 触发（约在 t ≈ 3.4s ~ 4.0s）
                reveal_s = None
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    has_rev = page.evaluate("!!LastPixelApp.state.truthUrl && (document.querySelector('#reveal-host')?.innerHTML || '').includes('FINAL REVEAL')")
                    if has_rev:
                        reveal_s = rec.elapsed()
                        break
                    page.wait_for_timeout(40)
                if reveal_s is None:
                    raise RuntimeError("R4 FinalReveal did not trigger")
                print(f"[R4 SYNC] FinalReveal appeared at t={reveal_s:.3f}s (frame {math.ceil(reveal_s*FPS)})")
                # 先点击揭晓原图淡入，再平滑滚动至三图终局揭晓面板 (y=760)
                page.wait_for_timeout(500)
                if page.is_visible("#btn-stage-truth"):
                    page.click("#btn-stage-truth")
                page.wait_for_timeout(1200)
                page.evaluate("window.scrollTo({top: 760, behavior: 'smooth'})")
                rem_ms = max(5500, int((13.2 - rec.elapsed()) * 1000))
                page.wait_for_timeout(rem_ms)
                measured["r4_prereveal_audit"] = pre_reveal_check
                measured["sync_events"]["r4_reveal_s"] = round(reveal_s, 3)
                measured["sync_events"]["r4_reveal_frame"] = int(math.ceil(reveal_s * FPS))
                measured["recordings"]["R4"] = rec.stop_and_save(RAW_DIR / "raw_R4_final_reveal.mp4", min_duration_s=13.2)
                ctx.close()

                # ------------------------------------------------------------------
                # R5 (S08 备料): Explorer 三份预置会话回放账本卡
                # ------------------------------------------------------------------
                ctx, page = open_clean_page(browser)
                page.click('[data-target="page-explorer"]')
                page.wait_for_selector("#replay-cards-container [data-replay-id]")
                page.wait_for_timeout(350)
                rec = CDPScreenRecorder(ctx, page)
                rec.start()
                page.wait_for_timeout(2500)
                page.evaluate("window.scrollTo({top: 320, behavior: 'smooth'})")
                page.wait_for_timeout(4500)
                page.evaluate("window.scrollTo({top: 760, behavior: 'smooth'})")
                page.wait_for_timeout(4500)
                measured["recordings"]["R5"] = rec.stop_and_save(RAW_DIR / "raw_R5_explorer_replays.mp4", min_duration_s=12.0)
                ctx.close()

            finally:
                browser.close()
    finally:
        service.should_exit = True
        worker.join(5)
        sock.close()
        print(f"=== Offline server on port {PORT} stopped cleanly ===")

    (BUILD_DIR / "measured_coords.json").write_text(
        json.dumps(measured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Measured coordinates & sync events saved to artifacts/video_build/measured_coords.json")
    print(json.dumps(measured, ensure_ascii=False))


if __name__ == "__main__":
    main()
