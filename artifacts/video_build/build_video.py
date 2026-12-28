#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 90 秒介绍视频确定性渲染与 FFmpeg 合成脚本（基线 8548fff，清零 Reviewer #506 全部 3 P1 + 2 P2）。

关键保证：
- 合成前自动核验 artifacts/raw/ 全部 6 段原始录屏真实帧数与 measured_coords.json 100% 一致（P2-2）；
- S04 数据卡与证据框严格绑定 measured_coords.json 的 r2_roi_landed_frame + 6（绝不抢跑真实账本，P2-1）；
- S06 仅截取 R3 真实 cache_hit=true 且全程严格锁定 6,532 B 零增长片段，+0 B 卡在 cacheHits 0->1 后弹出（P1-2）；
- S07 前 3.9s 为严格未触发 FinalReveal 的门控态，随后真实揭晓完整无裁切三图（12.36 V 完整显示，P1-3）；
- S02 使用真实 4.7MB 工业控制面板 DEV-IMG-PNL-01.jpg 经 sender/ 压至 9,584 B (9.4 KB) 的糊图基线，无 12.36V（P1-1）；
- 输出 1920x1080 @ 30fps, 90.00s (2700 帧), libx264 high@4.1, yuv420p, CRF 18, +faststart, -an；
- 内置禁令词（91% / 94% / 420 ms / 800:1）自动拦截与定向多帧抽帧验证。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import imageio_ffmpeg
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
RAW_DIR = ARTIFACTS_DIR / "raw"
BUILD_DIR = ARTIFACTS_DIR / "video_build"
SHOTS_DIR = BUILD_DIR / "shots"
QC_DIR = BUILD_DIR / "qc_frames"
OVERLAY_HTML = BUILD_DIR / "overlay.html"
FINAL_MP4 = ARTIFACTS_DIR / "lastpixel_intro.mp4"
FINAL_SRT = ARTIFACTS_DIR / "lastpixel_intro.srt"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FPS = 30

BANNED_PATTERNS = [
    ("91%", re.compile(r"91\s*%")),
    ("94%", re.compile(r"94\s*%")),
    ("420 ms", re.compile(r"420\s*ms", re.IGNORECASE)),
    ("800:1", re.compile(r"800\s*:\s*1")),
]


def fmt_srt_time(seconds: float) -> str:
    ms_total = int(round(seconds * 1000))
    h, rem = divmod(ms_total, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def verify_and_load_measured() -> dict:
    p = BUILD_DIR / "measured_coords.json"
    if not p.is_file():
        raise FileNotFoundError(f"Missing {p}; run record_raw.py first")
    data = json.loads(p.read_text(encoding="utf-8"))

    # P2-2: 强制校验所有原始录屏实际帧数与 measured_coords.json 完全一致
    for key, rec in data["recordings"].items():
        mp4 = PROJECT_ROOT / rec["file"]
        assert mp4.is_file(), f"Missing raw clip: {mp4}"
        cap = cv2.VideoCapture(str(mp4))
        actual_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        assert actual_f == rec["out_frames"], (
            f"P2-2 mismatch for {key}: disk={actual_f}f vs measured_coords.json={rec['out_frames']}f"
        )
    print("[P2-2 OK] All 6 raw MP4 frame counts match measured_coords.json 100%")

    # P1-2 & P1-3 录制期审计复核
    r3 = data["r3_cache_hit_audit"]
    assert r3["start"]["used"] == r3["end"]["used"] == 6532 and r3["end"]["cacheHits"] == 1
    r4 = data["r4_prereveal_audit"]
    assert r4["truthUrl"] is None and r4["revealHtmlLen"] == 0

    sync = data["sync_events"]
    r4_start_s = 1.2
    r4_reveal_in_s07 = max(75, int(round((sync["r4_reveal_s"] - r4_start_s) * FPS)) + 2)

    coords = {
        "roiRight": {"x": 1395, "y": 220, "w": 196, "h": 128},
        "roiS02": {"x": 446, "y": 531, "w": 350, "h": 92},
        "s02TradBytes": data["s02_real_baseline"]["trad_bytes"],
        "r2RoiLandedFrame": sync["r2_roi_landed_frame"],
        "r3CacheHitFrame": sync["r3_cache_hit_frame"],
        "r4StartS": r4_start_s,
        "r4RevealFrameInS07": r4_reveal_in_s07,
    }
    print("Loaded synchronized build parameters:", json.dumps(coords, ensure_ascii=False))
    return coords


def build_srt_entries(coords: dict) -> List[Tuple[str, str, str]]:
    t_s04_land = 24.0 + (coords["r2RoiLandedFrame"] + 6) / FPS
    t_s06_hit = 50.0 + (coords["r3CacheHitFrame"] + 4) / FPS
    t_s07_rev = 62.0 + coords["r4RevealFrameInS07"] / FPS
    return [
        ("00:00:00,267", "00:00:05,800", "如果整个世界只能传输 10KB"),
        ("00:00:06,000", "00:00:14,000", "传统整图压缩：预算全花在看不清的整图上"),
        ("00:00:15,500", "00:00:24,000", "固定实验室联调（离线模拟识别）：缩略图入账 1,182 + 40 B"),
        ("00:00:24,000", fmt_srt_time(t_s04_land), "固定实验室联调（离线模拟演示）：发起 1 次局部 ROI 请求"),
        (fmt_srt_time(t_s04_land), "00:00:32,000", "离线模拟演示：一次局部请求实扣 1,746 + 72 B"),
        ("00:00:32,000", "00:00:38,000", "网关实扣合计 3,040 B · 剩余 7,200 B（离线模拟演示，编码器版本可能影响大小）"),
        ("00:00:38,000", "00:00:50,000", "离线模拟读数 12.36V · 置信度 0.99（模拟值，非实测准确率）"),
        ("00:00:50,000", fmt_srt_time(t_s06_hit), "多轮追问发起：当前已用 6,532 B，即将命中已接收切片缓存（离线模拟演示）"),
        (fmt_srt_time(t_s06_hit), "00:01:02,000", "多轮记忆复用已接收切片：新增视觉扣费 0 B（账本锁定 6,532 B · 离线模拟演示）"),
        ("00:01:02,000", fmt_srt_time(t_s07_rev), "FinalReveal 之前，原图对接收端不可见（离线模拟演示）"),
        (fmt_srt_time(t_s07_rev), "00:01:14,000", "FinalReveal 揭晓：完整原图 / AI 视野 / 关键视觉证据（12.36V 离线模拟演示）"),
        ("00:01:14,000", "00:01:24,000", "预置会话回放实扣：8,388 B · 5,503 B · 5,618 B（均 ≤ 10,240 B）"),
        ("00:01:24,000", "00:01:29,600", "图可以糊，读数不能糊（真实识别准确率与云端延迟尚未实测）"),
    ]


def is_animated_frame(f: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(a <= f <= b for a, b in ranges)


def render_pure_motion_shot(
    page,
    shot_id: str,
    start_f: int,
    end_f: int,
    total_f: int,
    anim_ranges: Sequence[Tuple[int, int]],
    coords: dict,
    out_mp4: Path,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        FFMPEG, "-y",
        "-f", "image2pipe", "-vcodec", "png", "-framerate", str(FPS), "-i", "-",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-crf", "16", "-preset", "fast", "-an",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    last_png: Optional[bytes] = None
    rendered_count = 0
    for f in range(start_f, end_f):
        if last_png is None or is_animated_frame(f, anim_ranges):
            page.evaluate("([s, f, tf, c]) => window.renderShot(s, f, tf, c)", [shot_id, f, total_f, coords])
            last_png = page.screenshot(type="png", omit_background=False)
            rendered_count += 1
        proc.stdin.write(last_png)
    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg pure shot failed ({out_mp4.name}): {err.decode('utf-8', 'ignore')[-500:]}")
    n = end_f - start_f
    print(f"[SHOT OK] {out_mp4.name} | {n}f ({n/FPS:.2f}s) | rendered {rendered_count} unique PNGs")


def render_hybrid_shot(
    page,
    shot_id: str,
    raw_mp4: Path,
    raw_start_s: float,
    start_f: int,
    end_f: int,
    total_f: int,
    anim_ranges: Sequence[Tuple[int, int]],
    coords: dict,
    out_mp4: Path,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    n = end_f - start_f
    dur_s = n / FPS
    cmd = [
        FFMPEG, "-y",
        "-ss", f"{raw_start_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(raw_mp4),
        "-f", "image2pipe", "-vcodec", "png", "-framerate", str(FPS), "-i", "-",
        "-filter_complex",
        f"[0:v]scale=1920:1080:flags=lanczos,fps={FPS},tpad=stop_mode=clone:stop_duration=5,trim=duration={dur_s:.6f},setpts=PTS-STARTPTS[bg];"
        f"[1:v]fps={FPS},setpts=PTS-STARTPTS[ov];"
        f"[bg][ov]overlay=0:0:shortest=1,format=yuv420p[v]",
        "-map", "[v]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-crf", "16", "-preset", "fast", "-an",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    last_png: Optional[bytes] = None
    rendered_count = 0
    for f in range(start_f, end_f):
        if last_png is None or is_animated_frame(f, anim_ranges):
            page.evaluate("([s, f, tf, c]) => window.renderShot(s, f, tf, c)", [shot_id, f, total_f, coords])
            last_png = page.screenshot(type="png", omit_background=True)
            rendered_count += 1
        proc.stdin.write(last_png)
    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg hybrid shot failed ({out_mp4.name}): {err.decode('utf-8', 'ignore')[-500:]}")
    print(f"[SHOT OK] {out_mp4.name} | {n}f ({dur_s:.2f}s) | base={raw_mp4.name}@{raw_start_s}s | rendered {rendered_count} unique overlays")


def write_srt(entries: Sequence[Tuple[str, str, str]]) -> None:
    lines: List[str] = []
    for i, (t1, t2, txt) in enumerate(entries, 1):
        lines.append(str(i))
        lines.append(f"{t1} --> {t2}")
        lines.append(txt)
        lines.append("")
    FINAL_SRT.write_text("\n".join(lines), encoding="utf-8")
    print(f"[SRT SAVED] {FINAL_SRT.relative_to(PROJECT_ROOT)} ({len(entries)} cues)")


def audit_banned_words() -> None:
    targets = [FINAL_SRT, OVERLAY_HTML]
    hits = []
    for path in targets:
        txt = path.read_text(encoding="utf-8")
        for label, pat in BANNED_PATTERNS:
            if pat.search(txt):
                hits.append((path.name, label))
    if hits:
        raise AssertionError(f"Forbidden metric strings detected: {hits}")
    print("[AUDIT OK] Zero banned strings (91% / 94% / 420 ms / 800:1) in overlay.html & lastpixel_intro.srt")


def concat_and_encode(shot_files: Sequence[Path]) -> None:
    concat_list = BUILD_DIR / "concat_list.txt"
    lines = [f"file '{p.as_posix()}'" for p in shot_files]
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = [
        FFMPEG, "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c:v", "libx264",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-crf", "18",
        "-preset", "slow",
        "-an",
        "-movflags", "+faststart",
        str(FINAL_MP4),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise RuntimeError(f"Final FFmpeg export failed: {res.stderr.decode('utf-8', 'ignore')[-800:]}")
    print(f"[FINAL VIDEO] {FINAL_MP4.relative_to(PROJECT_ROOT)} ({FINAL_MP4.stat().st_size:,} B)")


def probe_and_extract_qc_frames() -> dict:
    proc = subprocess.run([FFMPEG, "-i", str(FINAL_MP4)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    info_txt = proc.stderr.decode("utf-8", errors="ignore")
    dur_m = re.search(r"Duration:\s*(\d+:\d+:\d+\.\d+)", info_txt)
    vid_m = re.search(r"Video:\s*([^\n]+)", info_txt)

    cap = cv2.VideoCapture(str(FINAL_MP4))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()

    raw_head = FINAL_MP4.read_bytes()[:65536]
    has_faststart = b"moov" in raw_head

    meta = {
        "file": FINAL_MP4.relative_to(PROJECT_ROOT).as_posix(),
        "size_bytes": FINAL_MP4.stat().st_size,
        "size_mb": round(FINAL_MP4.stat().st_size / (1024 * 1024), 2),
        "duration": dur_m.group(1) if dur_m else "unknown",
        "total_frames": total_frames,
        "video_stream": vid_m.group(1).strip() if vid_m else "unknown",
        "faststart_moov_at_head": has_faststart,
    }
    print("=== FINAL VIDEO PROBE ===")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    assert total_frames == 2700, f"Expected exact 2700 frames, got {total_frames}"

    # 清空旧抽帧并抽取精确覆盖全部 Reviewer 问题时间点的验收帧
    QC_DIR.mkdir(parents=True, exist_ok=True)
    for old in QC_DIR.glob("*.png"):
        old.unlink()

    qc_timestamps = [
        ("01_S01_intro_03s.png", "00:00:03.000"),
        ("02_S02_baseline_10s.png", "00:00:10.000"),
        ("03_S03_thumb_21s.png", "00:00:21.000"),
        ("04_S04_pre_26.333s.png", "00:00:26.333"),   # Reviewer 原 P2-1 抽帧点！
        ("05_S04_post_28.5s.png", "00:00:28.500"),
        ("06_S04_total_35s.png", "00:00:35.000"),
        ("07_S05_sim_44s.png", "00:00:44.000"),
        ("08_S06_prehit_51.5s.png", "00:00:51.500"),  # S06 命中前
        ("09_S06_hit_55.067s.png", "00:00:55.067"),   # Reviewer 原 P1-2 抽帧点！
        ("10_S06_hold_60.5s.png", "00:01:00.500"),    # S06 尾段（确认仍为 6,532 B）
        ("11_S07_gate_63.5s.png", "00:01:03.500"),    # Reviewer 原 P1-3 门控点！
        ("12_S07_reveal_71s.png", "00:01:11.000"),    # Reviewer 原 P1-3 三图揭晓点！
        ("13_S08_replays_81s.png", "00:01:21.000"),
        ("14_S09_closing_87.5s.png", "00:01:27.500"),
    ]
    for name, ts in qc_timestamps:
        out_img = QC_DIR / name
        subprocess.run(
            [FFMPEG, "-y", "-ss", ts, "-i", str(FINAL_MP4), "-frames:v", "1", str(out_img)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    print(f"[QC FRAMES] Extracted {len(qc_timestamps)} targeted frames to {QC_DIR.relative_to(PROJECT_ROOT)}")
    (BUILD_DIR / "final_probe.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return meta


def main() -> None:
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    coords = verify_and_load_measured()
    srt_entries = build_srt_entries(coords)
    write_srt(srt_entries)
    audit_banned_words()

    r2_land = coords["r2RoiLandedFrame"] + 6
    r3_hit = coords["r3CacheHitFrame"] + 4
    r4_rev = coords["r4RevealFrameInS07"]

    shot_files: List[Path] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
            page.goto(OVERLAY_HTML.as_uri(), wait_until="load")

            # S01: 0:00-0:06 (180f) 片头
            s01 = SHOTS_DIR / "S01.mp4"
            render_pure_motion_shot(page, "S01", 0, 180, 180, [(0, 54), (170, 179)], coords, s01)
            shot_files.append(s01)

            # S02: 0:06-0:14 (240f) P1-1 真实工业面板 10KB 糊图基线 (9,584 B = 9.4 KB)
            s02 = SHOTS_DIR / "S02.mp4"
            render_hybrid_shot(
                page, "S02", RAW_DIR / "raw_R6_baseline_compare.mp4", 0.5,
                0, 240, 240, [(0, 15), (45, 82)], coords, s02,
            )
            shot_files.append(s02)

            # S03_a: 0:14-0:15.5 (45f) 章节过渡「02 · 按需取图」
            s03a = SHOTS_DIR / "S03_a.mp4"
            render_pure_motion_shot(page, "S03", 0, 45, 300, [(0, 20), (35, 44)], coords, s03a)
            shot_files.append(s03a)

            # S03_b: 0:15.5-0:24 (255f) R1 实录点击联调 + 缩略图 1,222 B
            s03b = SHOTS_DIR / "S03_b.mp4"
            render_hybrid_shot(
                page, "S03", RAW_DIR / "raw_R1_gateway_thumb.mp4", 0.0,
                45, 300, 300, [(45, 58), (92, 120)], coords, s03b,
            )
            shot_files.append(s03b)

            # S04: 0:24-0:38 (420f) P2-1 精确对齐真实 UI 跳变帧 r2_land！
            s04 = SHOTS_DIR / "S04.mp4"
            render_hybrid_shot(
                page, "S04", RAW_DIR / "raw_R2_gateway_roi.mp4", 0.0,
                0, 420, 420,
                [(0, 12), (r2_land - 1, r2_land + 26), (239, 242)],
                coords, s04,
            )
            shot_files.append(s04)

            # S05: 0:38-0:50 (360f) R2 后段稳定展示 12.36V / 0.99 + 常驻模拟徽标
            s05 = SHOTS_DIR / "S05.mp4"
            render_hybrid_shot(
                page, "S05", RAW_DIR / "raw_R2_gateway_roi.mp4", 14.0,
                0, 360, 360, [(0, 12)], coords, s05,
            )
            shot_files.append(s05)

            # S06: 0:50-1:02 (360f) P1-2 全程锁定 6,532 B 零增长，r3_hit 后弹出 +0 B 卡片
            s06 = SHOTS_DIR / "S06.mp4"
            render_hybrid_shot(
                page, "S06", RAW_DIR / "raw_R3_cache_zero_bytes.mp4", 0.0,
                0, 360, 360, [(0, 12), (r3_hit - 1, r3_hit + 16)], coords, s06,
            )
            shot_files.append(s06)

            # S07: 1:02-1:14 (360f) P1-3 前 3.9s 严格未揭晓门控 + 揭晓后完整无裁切三图
            s07 = SHOTS_DIR / "S07.mp4"
            render_hybrid_shot(
                page, "S07", RAW_DIR / "raw_R4_final_reveal.mp4", coords["r4StartS"],
                0, 360, 360, [(0, 12), (r4_rev - 1, r4_rev + 4)], coords, s07,
            )
            shot_files.append(s07)

            # S08: 1:14-1:24 (300f) 三份预置回放账本卡 (8,388 / 5,503 / 5,618 B)
            s08 = SHOTS_DIR / "S08.mp4"
            render_pure_motion_shot(
                page, "S08", 0, 300, 300,
                [(0, 34), (86, 106), (158, 178), (289, 299)], coords, s08,
            )
            shot_files.append(s08)

            # S09: 1:24-1:30 (180f) 收尾 + 工程回归 + 未实测声明 + 12f 淡出
            s09 = SHOTS_DIR / "S09.mp4"
            render_pure_motion_shot(
                page, "S09", 0, 180, 180,
                [(0, 38), (167, 179)], coords, s09,
            )
            shot_files.append(s09)
        finally:
            browser.close()

    concat_and_encode(shot_files)
    probe_and_extract_qc_frames()


if __name__ == "__main__":
    main()
