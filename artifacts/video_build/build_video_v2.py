#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel v2 声画一体 90 秒多模态成片确定性合成脚本（基线 8548fff）。

严格遵循 docs/VIDEO_PRODUCTION_SPEC.md v2：
- 10 镜精确 90.00s (2,700 帧 @ 30fps, 1920x1080)；
- 音轨采用 100% 离线 OneCore 配音 + NumPy 程序化 SFX + 科技底乐（ducking + loudnorm -16 LUFS, TP <= -1.5 dBTP）；
- 正片 S01–S09 画面与字幕彻底净化（0 括号注释、0 模拟/非实测/示例数据词、0 右上角徽标），仅 S10 底部 1:24 起居中一行 20px 灰字说明；
- 强制校验全部 7 段原始 MP4 帧数与 measured_coords_v2.json 100% 一致；
- 最终导出 artifacts/lastpixel_intro.mp4 (libx264 High@4.1 yuv420p CRF 18 + AAC 128k 48kHz +faststart) 与 artifacts/lastpixel_intro.srt。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import cv2
import imageio_ffmpeg
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
RAW_DIR = ARTIFACTS_DIR / "raw"
BUILD_DIR = ARTIFACTS_DIR / "video_build"
SHOTS_DIR = BUILD_DIR / "shots_v2"
QC_DIR = BUILD_DIR / "qc_frames"
OVERLAY_HTML = BUILD_DIR / "overlay_v2.html"
MASTER_AUDIO = BUILD_DIR / "audio" / "master_mix.m4a"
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

# v2 §2 净化主字幕（逐字对齐，0 括号注释，末条同步含 §5 片尾说明行）
SRT_ENTRIES: List[Tuple[str, str, str]] = [
    ("00:00:00,267", "00:00:06,800", "一张四K原图，只准传一万字节"),
    ("00:00:07,000", "00:00:15,000", "整图硬压，读数先糊"),
    ("00:00:15,000", "00:00:23,000", "直接开口问，它就懂"),
    ("00:00:23,000", "00:00:33,000", "只传你问的那块"),
    ("00:00:33,000", "00:00:41,000", "电压，12.36V"),
    ("00:00:41,000", "00:00:52,000", "不用动手，再问一句，零流量"),
    ("00:00:52,000", "00:01:02,000", "它先问你，你一句话拍板"),
    ("00:01:02,000", "00:01:12,000", "证据够了，才看原图"),
    ("00:01:12,000", "00:01:22,000", "三次回放，都没超限"),
    ("00:01:22,000", "00:01:24,000", "图可以糊，读数不能糊"),
    ("00:01:24,000", "00:01:29,800", "图可以糊，读数不能糊\n实验室段落为离线模拟演示；真实识别准确率与云端延迟以正式评测为准。"),
]


def verify_and_load_v2() -> dict:
    p = BUILD_DIR / "measured_coords_v2.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    for key, rec in data["recordings"].items():
        mp4 = PROJECT_ROOT / rec["file"]
        assert mp4.is_file(), f"Missing raw clip {mp4}"
        cap = cv2.VideoCapture(str(mp4))
        actual_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        assert actual_f == rec["out_frames"], f"{key} frame mismatch: {actual_f} != {rec['out_frames']}"
    print("[RAW INTEGRITY OK] All 7 raw MP4 clips (R1-R7) match measured_coords_v2.json 100%")

    assert MASTER_AUDIO.is_file(), f"Missing {MASTER_AUDIO}; run mix_audio.py first"

    ev = data["events"]
    r3 = ev["R3"]
    assert r3["start_ledger"]["used"] == r3["end_ledger"]["used"] == 6532 and r3["end_ledger"]["cacheHits"] == 1
    r5 = ev["R5"]
    assert r5["prereveal_gate_audit"]["truthUrl"] is None and r5["prereveal_gate_audit"]["revealHtmlLen"] == 0

    r5_start_s = 0.8
    s08_rev_f = max(72, int(round((r5["final_reveal_triggered"]["t_s"] - r5_start_s) * FPS)) + 2)

    cfg = {
        "roiRight": {"x": 1395, "y": 220, "w": 196, "h": 128},
        "roiS02": {"x": 446, "y": 531, "w": 350, "h": 92},
        "s02TradBytes": data["s02_real_baseline"]["trad_bytes"],
        "s03PointerFrame": ev["R2"]["pointer_hint_click"]["frame"],
        "s04RoiLandedFrame": ev["R2"]["roi_ledger_jump_3040"]["s04_rel_frame"],
        "s06BargeFrame": ev["R3"]["barge_in"]["frame"],
        "s06CacheHitFrame": ev["R3"]["cache_hit_true"]["frame"],
        "r5StartS": r5_start_s,
        "s08RevealFrame": s08_rev_f,
    }
    print("Loaded v2 synchronized config:", json.dumps(cfg, ensure_ascii=False))
    return cfg


def audit_purification_and_banned() -> None:
    # 1. 禁令词 0 检出
    for p in (FINAL_SRT, OVERLAY_HTML):
        txt = p.read_text(encoding="utf-8")
        for label, pat in BANNED_PATTERNS:
            if pat.search(txt):
                raise AssertionError(f"Banned metric {label} found in {p.name}")

    # 2. 正片字幕净化核验（前 10 条 S01–S10主句不得含括号注释或“模拟/非实测/示例数据”）
    for idx, (_, _, text) in enumerate(SRT_ENTRIES[:-1], 1):
        for bad in ("模拟", "非实测", "示例数据", "（", "）", "(", ")"):
            if bad in text:
                raise AssertionError(f"Unpurified token {bad!r} in SRT cue #{idx}: {text}")
    print("[PURIFY & BANNED AUDIT OK] 0 banned numbers; S01-S09 subtitles 100% purified; S10 footnote intact")


def is_animated_frame(f: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(a <= f <= b for a, b in ranges)


def render_pure_shot(page, shot_id: str, total_f: int, anim_ranges: Sequence[Tuple[int, int]], cfg: dict, out_mp4: Path) -> None:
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
    cnt = 0
    for f in range(total_f):
        if last_png is None or is_animated_frame(f, anim_ranges):
            page.evaluate("([s, f, tf, c]) => window.renderShot(s, f, tf, c)", [shot_id, f, total_f, cfg])
            last_png = page.screenshot(type="png", omit_background=False)
            cnt += 1
        proc.stdin.write(last_png)
    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"Pure shot {shot_id} failed: {err.decode('utf-8', 'ignore')[-500:]}")
    print(f"[SHOT OK] {out_mp4.name} | {total_f}f ({total_f/FPS:.2f}s) | {cnt} PNGs")


def render_hybrid_shot(
    page, shot_id: str, raw_mp4: Path, raw_start_s: float, total_f: int,
    anim_ranges: Sequence[Tuple[int, int]], cfg: dict, out_mp4: Path,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    dur_s = total_f / FPS
    cmd = [
        FFMPEG, "-y",
        "-ss", f"{raw_start_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(raw_mp4),
        "-f", "image2pipe", "-vcodec", "png", "-framerate", str(FPS), "-i", "-",
        "-filter_complex",
        f"[0:v]scale=1920:1080:flags=lanczos,fps={FPS},tpad=stop_mode=clone:stop_duration=4,trim=duration={dur_s:.6f},setpts=PTS-STARTPTS[bg];"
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
    cnt = 0
    for f in range(total_f):
        if last_png is None or is_animated_frame(f, anim_ranges):
            page.evaluate("([s, f, tf, c]) => window.renderShot(s, f, tf, c)", [shot_id, f, total_f, cfg])
            last_png = page.screenshot(type="png", omit_background=True)
            cnt += 1
        proc.stdin.write(last_png)
    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"Hybrid shot {shot_id} failed: {err.decode('utf-8', 'ignore')[-500:]}")
    print(f"[SHOT OK] {out_mp4.name} | {total_f}f ({dur_s:.2f}s) | base={raw_mp4.name}@{raw_start_s}s | {cnt} overlays")


def write_srt() -> None:
    lines: List[str] = []
    for i, (t1, t2, txt) in enumerate(SRT_ENTRIES, 1):
        lines.extend([str(i), f"{t1} --> {t2}", txt, ""])
    FINAL_SRT.write_text("\n".join(lines), encoding="utf-8")
    print(f"[SRT SAVED] {FINAL_SRT.relative_to(PROJECT_ROOT)} ({len(SRT_ENTRIES)} cues)")


def mux_final_video(shot_files: Sequence[Path]) -> None:
    concat_list = BUILD_DIR / "concat_list_v2.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in shot_files) + "\n", encoding="utf-8")

    # 严格按 v2 §6.3 参数导出声画一体 MP4（AAC 128k 48kHz + H.264 High@4.1 CRF 18 +faststart）
    cmd = [
        FFMPEG, "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-i", str(MASTER_AUDIO),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-crf", "18",
        "-preset", "slow",
        "-c:a", "copy",
        "-shortest",
        "-movflags", "+faststart",
        str(FINAL_MP4),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise RuntimeError(f"Final mux failed: {res.stderr.decode('utf-8', 'ignore')[-800:]}")
    print(f"[FINAL VIDEO] {FINAL_MP4.relative_to(PROJECT_ROOT)} ({FINAL_MP4.stat().st_size:,} B)")


def probe_and_extract_qc() -> dict:
    proc = subprocess.run([FFMPEG, "-i", str(FINAL_MP4)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    info = proc.stderr.decode("utf-8", errors="ignore")
    dur_m = re.search(r"Duration:\s*(\d+:\d+:\d+\.\d+)", info)
    vid_m = re.search(r"Video:\s*([^\n]+)", info)
    aud_m = re.search(r"Audio:\s*([^\n]+)", info)

    cap = cv2.VideoCapture(str(FINAL_MP4))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    assert total_frames == 2700, f"Expected 2700 frames, got {total_frames}"

    has_faststart = b"moov" in FINAL_MP4.read_bytes()[:65536]
    meta = {
        "spec_version": "v2",
        "git_head": "8548fff",
        "file": FINAL_MP4.relative_to(PROJECT_ROOT).as_posix(),
        "size_bytes": FINAL_MP4.stat().st_size,
        "size_mb": round(FINAL_MP4.stat().st_size / (1024 * 1024), 2),
        "duration": dur_m.group(1) if dur_m else "unknown",
        "total_frames": total_frames,
        "video_stream": vid_m.group(1).strip() if vid_m else "unknown",
        "audio_stream": aud_m.group(1).strip() if aud_m else "unknown",
        "faststart_moov_at_head": has_faststart,
    }
    print("=== FINAL V2 VIDEO PROBE ===")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    (BUILD_DIR / "final_probe_v2.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    QC_DIR.mkdir(parents=True, exist_ok=True)
    for old in QC_DIR.glob("*.png"):
        old.unlink()

    qc_points = [
        ("01_S01_intro_03s.png", "00:00:03.000"),
        ("02_S02_baseline_11s.png", "00:00:11.000"),
        ("03_S03_voice_mic_19.5s.png", "00:00:19.500"),
        ("04_S04_prejump_25.5s.png", "00:00:25.500"),
        ("05_S04_postjump_29.5s.png", "00:00:29.500"),
        ("06_S05_readout_37s.png", "00:00:37.000"),
        ("07_S06_barge_42.7s.png", "00:00:42.700"),
        ("08_S06_cache0b_48.5s.png", "00:00:48.500"),
        ("09_S07_copilot_56.5s.png", "00:00:56.500"),
        ("10_S08_gate_63.5s.png", "00:01:03.500"),
        ("11_S08_reveal_69.5s.png", "00:01:09.500"),
        ("12_S09_replays_80s.png", "00:01:20.000"),
        ("13_S10_closing_87.5s.png", "00:01:27.500"),
    ]
    for name, ts in qc_points:
        subprocess.run(
            [FFMPEG, "-y", "-ss", ts, "-i", str(FINAL_MP4), "-frames:v", "1", str(QC_DIR / name)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    print(f"[QC FRAMES] Extracted {len(qc_points)} v2 frames to {QC_DIR.relative_to(PROJECT_ROOT)}")
    return meta


def main() -> None:
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    cfg = verify_and_load_v2()
    write_srt()
    audit_purification_and_banned()

    s03_clk = cfg["s03PointerFrame"]
    s04_land = cfg["s04RoiLandedFrame"] + 6
    s06_barge = cfg["s06BargeFrame"]
    s06_hit = cfg["s06CacheHitFrame"] + 4
    s08_rev = cfg["s08RevealFrame"]

    shots: List[Path] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
            page.goto(OVERLAY_HTML.as_uri(), wait_until="load")

            # S01: 0:00-0:07 (210f)
            s01 = SHOTS_DIR / "S01.mp4"
            render_pure_shot(page, "S01", 210, [(0, 56), (199, 209)], cfg, s01)
            shots.append(s01)

            # S02: 0:07-0:15 (240f)
            s02 = SHOTS_DIR / "S02.mp4"
            render_hybrid_shot(page, "S02", RAW_DIR / "raw_R6_take1.mp4", 0.3, 240, [(0, 14), (59, 92)], cfg, s02)
            shots.append(s02)

            # S03: 0:15-0:23 (240f)
            s03 = SHOTS_DIR / "S03.mp4"
            render_hybrid_shot(page, "S03", RAW_DIR / "raw_R2_take1.mp4", 0.0, 240, [(0, 12), (s03_clk - 1, s03_clk + 22)], cfg, s03)
            shots.append(s03)

            # S04: 0:23-0:33 (300f)
            s04 = SHOTS_DIR / "S04.mp4"
            render_hybrid_shot(page, "S04", RAW_DIR / "raw_R2_take1.mp4", 8.0, 300, [(0, 12), (s04_land - 1, s04_land + 16)], cfg, s04)
            shots.append(s04)

            # S05: 0:33-0:41 (240f)
            s05 = SHOTS_DIR / "S05.mp4"
            render_hybrid_shot(page, "S05", RAW_DIR / "raw_R2_take1.mp4", 18.0, 240, [(0, 10)], cfg, s05)
            shots.append(s05)

            # S06: 0:41-0:52 (330f)
            s06 = SHOTS_DIR / "S06.mp4"
            render_hybrid_shot(page, "S06", RAW_DIR / "raw_R3_take1.mp4", 0.0, 330, [(0, 10), (s06_barge - 1, s06_barge + 12), (s06_hit - 1, s06_hit + 14)], cfg, s06)
            shots.append(s06)

            # S07: 0:52-1:02 (300f)
            s07 = SHOTS_DIR / "S07.mp4"
            render_hybrid_shot(page, "S07", RAW_DIR / "raw_R4_take1.mp4", 0.0, 300, [(0, 12)], cfg, s07)
            shots.append(s07)

            # S08: 1:02-1:12 (300f)
            s08 = SHOTS_DIR / "S08.mp4"
            render_hybrid_shot(page, "S08", RAW_DIR / "raw_R5_take1.mp4", cfg["r5StartS"], 300, [(0, 12), (s08_rev - 1, s08_rev + 3)], cfg, s08)
            shots.append(s08)

            # S09: 1:12-1:22 (300f)
            s09 = SHOTS_DIR / "S09.mp4"
            render_pure_shot(page, "S09", 300, [(0, 34), (92, 112), (170, 190), (289, 299)], cfg, s09)
            shots.append(s09)

            # S10: 1:22-1:30 (240f)
            s10 = SHOTS_DIR / "S10.mp4"
            render_pure_shot(page, "S10", 240, [(0, 36), (59, 76), (227, 239)], cfg, s10)
            shots.append(s10)
        finally:
            browser.close()

    mux_final_video(shots)
    probe_and_extract_qc()


if __name__ == "__main__":
    main()
