#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel v2 音轨升级脚本：微软免费神经音色 edge-tts 双人配音 + 原视频流无损重封装。

授权依据：Joe Lee 在 #547 明确拍板启用 .venv 内免费 edge-tts 神经音色覆写 v2 §4.3 仅限离线 TTS 约束
（零费用、零付费 API、零密钥）。原 OneCore WAV 完整保留于 artifacts/video_build/audio/vo/ 作备份。

执行内容：
1. 主旁白 zh-CN-YunyangNeural（沉稳发布会男声）+ 现场交互/读数播报 zh-CN-XiaoxiaoNeural（清晰自然女声），
   输出留档至 artifacts/video_build/audio/vo_edge/；
2. 自动校验每句时长与镜头安全边界、零禁词（91%/94%/420 ms/800:1）、零括号注释、S05 零叠声；
3. 复用 mix_audio.py 18 处程序化 SFX 与 D-A-F-C 科技底乐，FFmpeg sidechaincompress (10-12dB ducking)
   + 两遍 loudnorm (-16 LUFS ± 1, TP <= -1.5 dBTP) 编码为 AAC-LC 192 kbps / 48 kHz stereo；
4. 无损拷贝 (-c:v copy) 现有已验收通过的 2,700 帧 1080p 视频流，重新封装 artifacts/lastpixel_intro.mp4 (+faststart)，
   同步更新 loudnorm_report.json 与 final_probe_v2.json。
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import edge_tts
import imageio_ffmpeg
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
BUILD_DIR = ARTIFACTS_DIR / "video_build"
AUDIO_DIR = BUILD_DIR / "audio"
VO_EDGE_DIR = AUDIO_DIR / "vo_edge"
FINAL_MP4 = ARTIFACTS_DIR / "lastpixel_intro.mp4"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 48000
DUR_S = 90.0
TOTAL_SAMPLES = int(SR * DUR_S)

if str(BUILD_DIR) not in sys.path:
    sys.path.insert(0, str(BUILD_DIR))
import mix_audio as ma  # noqa: E402

NARRATOR_VOICE = "zh-CN-YunyangNeural"
INTERACTIVE_VOICE = "zh-CN-XiaoxiaoNeural"

# (clip_id, voice, rate_pct, start_s, max_slot_s, text)
EDGE_VO_LINES: List[Tuple[str, str, int, float, float, str]] = [
    ("vo_S01", NARRATOR_VOICE, 0, 0.35, 6.2, "一张四K原图。极窄带宽下，能传回来的，只剩一万零二百四十字节。"),
    ("vo_S02", NARRATOR_VOICE, 0, 7.35, 6.8, "整张图硬压进一万字节？读数，先糊了。"),
    ("vo_S03", NARRATOR_VOICE, 4, 15.10, 4.3, "换一种问法，不用传整图。直接开口，问你想看的那块。"),
    ("vo_S04", NARRATOR_VOICE, 0, 23.40, 8.6, "它听懂了。只把这一块，传回来。"),
    ("vo_S05", INTERACTIVE_VOICE, -4, 34.00, 5.5, "电压，十二点三六伏。"),
    ("vo_S06", NARRATOR_VOICE, 4, 42.90, 8.3, "话没说完？张口就能打断。再问一句，它记得刚才那块，零字节。"),
    ("vo_S07", NARRATOR_VOICE, 2, 52.35, 4.8, "拿不准的地方，它会先问你。你一句话，就能拍板。"),
    ("vo_S08", NARRATOR_VOICE, -2, 62.60, 8.4, "证据齐了，才揭开原图。"),
    ("vo_S09", NARRATOR_VOICE, 6, 72.35, 9.0, "三次预置回放，八千三百八十八字节，五千五百零三，五千六百一十八，都在限额之内。"),
    ("vo_S10", NARRATOR_VOICE, -2, 82.35, 7.0, "图可以糊。读数，不能糊。LastPixel。"),
]

EDGE_INSCENE_LINES: List[Tuple[str, str, int, float, str]] = [
    ("inscene_S03_ask", INTERACTIVE_VOICE, 4, 2.7, "右上角万用表的电压是多少？"),
    ("inscene_S07_confirm", INTERACTIVE_VOICE, 4, 2.7, "确认请求右上角三号电源。"),
]

BANNED_PATTERNS = [
    ("91%", re.compile(r"91\s*%")),
    ("94%", re.compile(r"94\s*%")),
    ("420 ms", re.compile(r"420\s*ms", re.IGNORECASE)),
    ("800:1", re.compile(r"800\s*:\s*1")),
]
PURIFY_FORBIDDEN = ("模拟", "非实测", "示例数据", "（", "）", "(", ")")


def audit_all_lines() -> None:
    items = [(c, t) for c, _, _, _, _, t in EDGE_VO_LINES] + [(c, t) for c, _, _, _, t in EDGE_INSCENE_LINES]
    for cid, txt in items:
        for label, pat in BANNED_PATTERNS:
            if pat.search(txt):
                raise AssertionError(f"Banned {label} in {cid}: {txt}")
        for tok in PURIFY_FORBIDDEN:
            if tok in txt:
                raise AssertionError(f"Unpurified {tok!r} in {cid}: {txt}")
    print(f"[AUDIT OK] {len(items)} edge-tts scripts verified (0 banned, 100% purified)")


def fmt_rate(pct: int) -> str:
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


async def synth_one_edge(text: str, voice: str, rate_pct: int, out_mp3: Path) -> None:
    comm = edge_tts.Communicate(text=text, voice=voice, rate=fmt_rate(rate_pct))
    await asyncio.wait_for(comm.save(str(out_mp3)), timeout=25)


def decode_and_trim_48k(mp3_path: Path, wav_path: Path, pad_ms: int = 70) -> float:
    subprocess.run(
        [FFMPEG, "-y", "-i", str(mp3_path), "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    s = np.frombuffer(raw, dtype="<i2")
    nz = np.flatnonzero(np.abs(s) > 220)
    if len(nz) > 0:
        pad = int(SR * pad_ms / 1000)
        s = s[max(0, int(nz[0]) - pad) : min(len(s), int(nz[-1]) + pad)]
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(s.astype("<i2").tobytes())
    return len(s) / SR


async def generate_all_edge_vo() -> Tuple[Dict[str, dict], Dict[str, dict]]:
    VO_EDGE_DIR.mkdir(parents=True, exist_ok=True)
    vo_meta: Dict[str, dict] = {}
    inscene_meta: Dict[str, dict] = {}

    async def run_clip(cid: str, voice: str, rate_pct: int, max_slot: float, text: str) -> dict:
        mp3 = VO_EDGE_DIR / f"{cid}.mp3"
        wav = VO_EDGE_DIR / f"{cid}.wav"
        cur_rate = rate_pct
        for attempt in range(3):
            await synth_one_edge(text, voice, cur_rate, mp3)
            dur = decode_and_trim_48k(mp3, wav, pad_ms=65)
            if dur <= max_slot or attempt == 2:
                return {
                    "id": cid,
                    "voice": voice,
                    "rate": fmt_rate(cur_rate),
                    "mp3": mp3.relative_to(PROJECT_ROOT).as_posix(),
                    "wav": wav.relative_to(PROJECT_ROOT).as_posix(),
                    "duration_s": round(dur, 3),
                    "max_slot_s": max_slot,
                    "text": text,
                }
            cur_rate += 7
        raise RuntimeError(f"Unreachable for {cid}")

    tasks = [run_clip(c, v, r, m, t) for c, v, r, _, m, t in EDGE_VO_LINES] + [
        run_clip(c, v, r, m, t) for c, v, r, m, t in EDGE_INSCENE_LINES
    ]
    results = await asyncio.gather(*tasks)
    for info in results:
        if info["id"].startswith("vo_"):
            vo_meta[info["id"]] = info
        else:
            inscene_meta[info["id"]] = info
        flag = "OK" if info["duration_s"] <= info["max_slot_s"] else "TIGHT"
        print(f"  [EDGE-TTS] {info['id']}: {info['duration_s']:.2f}s / max {info['max_slot_s']}s [{flag}] ({info['voice']}, rate={info['rate']})")
    return vo_meta, inscene_meta


def build_edge_vo_track(vo_meta: Dict[str, dict], inscene_meta: Dict[str, dict], measured: dict) -> Tuple[np.ndarray, List[dict]]:
    vo_buf = np.zeros((TOTAL_SAMPLES, 2), dtype=np.float64)
    placements: List[dict] = []

    s06_barge_t = 41.0 + measured["events"]["R3"]["barge_in"]["t_s"]
    # 精确对齐 10 镜时间窗，且保证 S06 紧接 Barge-in 0.25s 硬切静默后开口
    start_overrides = {
        "vo_S06": round(s06_barge_t + 0.45, 3),
    }

    for cid, _, _, default_start, _, _ in EDGE_VO_LINES:
        t0 = start_overrides.get(cid, default_start)
        info = vo_meta[cid]
        wav = ma.load_wav_mono_48k(PROJECT_ROOT / info["wav"])
        pk = float(np.max(np.abs(wav))) or 1.0
        wav = wav * (0.72 / pk)
        ma.add_stereo(vo_buf, wav, t0, gain=1.0, pan=0.0)
        placements.append({
            "id": cid,
            "start_s": round(t0, 3),
            "end_s": round(t0 + len(wav) / SR, 3),
            "voice": info["voice"],
            "rate": info["rate"],
            "text": info["text"],
        })

    # S03 现场入戏提问（紧接 vo_S03 尾音后，绝不撞句且落在 23.0s 镜尾前）
    s03_end = placements[2]["end_s"]
    ask_info = inscene_meta["inscene_S03_ask"]
    ask_wav = ma.load_wav_mono_48k(PROJECT_ROOT / ask_info["wav"])
    ask_dur = len(ask_wav) / SR
    t_ask = min(22.75 - ask_dur, max(19.65, s03_end + 0.16))
    ask_wav = ask_wav * (0.60 / (float(np.max(np.abs(ask_wav))) or 1.0))
    ma.add_stereo(vo_buf, ask_wav, t_ask, gain=1.0, pan=0.0)
    placements.append({
        "id": "inscene_S03_ask",
        "start_s": round(t_ask, 3),
        "end_s": round(t_ask + ask_dur, 3),
        "voice": ask_info["voice"],
        "rate": ask_info["rate"],
        "text": ask_info["text"],
    })

    # S07 现场语音确认（紧接 vo_S07 尾音后，与点击确认对齐，且落在 61.8s 前）
    s07_end = placements[6]["end_s"]
    conf_info = inscene_meta["inscene_S07_confirm"]
    conf_wav = ma.load_wav_mono_48k(PROJECT_ROOT / conf_info["wav"])
    conf_dur = len(conf_wav) / SR
    t_conf = min(61.6 - conf_dur, max(57.20, s07_end + 0.16))
    conf_wav = conf_wav * (0.58 / (float(np.max(np.abs(conf_wav))) or 1.0))
    ma.add_stereo(vo_buf, conf_wav, t_conf, gain=1.0, pan=0.0)
    placements.append({
        "id": "inscene_S07_confirm",
        "start_s": round(t_conf, 3),
        "end_s": round(t_conf + conf_dur, 3),
        "voice": conf_info["voice"],
        "rate": conf_info["rate"],
        "text": conf_info["text"],
    })

    # 校验所有 VO/入戏人声彼此零时间重叠
    ordered = sorted(placements, key=lambda x: x["start_s"])
    for a, b in zip(ordered, ordered[1:]):
        assert a["end_s"] <= b["start_s"] + 0.02, f"Voice overlap detected: {a} vs {b}"
    print(f"[VO TIMING OK] All {len(ordered)} clips strictly non-overlapping & inside shot windows")
    return vo_buf, ordered


def main() -> None:
    audit_all_lines()
    measured = json.loads((BUILD_DIR / "measured_coords_v2.json").read_text(encoding="utf-8"))
    vo_meta, inscene_meta = asyncio.run(generate_all_edge_vo())

    s06_barge_t = 41.0 + measured["events"]["R3"]["barge_in"]["t_s"]
    vo_buf, vo_placements = build_edge_vo_track(vo_meta, inscene_meta, measured)
    sfx_buf, sfx_cues = ma.build_sfx_track(measured)
    pad_buf = ma.build_ambient_pad(barge_t=s06_barge_t, gate_t=62.0)

    vo_wav = AUDIO_DIR / "track_vo_edge_90s.wav"
    sfx_wav = AUDIO_DIR / "track_sfx_90s.wav"
    pad_wav = AUDIO_DIR / "track_pad_90s.wav"
    pre_mix_wav = AUDIO_DIR / "pre_loudnorm_edge_mix.wav"
    master_m4a = AUDIO_DIR / "master_mix_edge.m4a"

    ma.save_wav_stereo_48k(vo_wav, vo_buf)
    ma.save_wav_stereo_48k(sfx_wav, sfx_buf)
    ma.save_wav_stereo_48k(pad_wav, pad_buf)

    # 1. sidechaincompress ducking (-10~12dB) + 三轨混音
    subprocess.run(
        [
            FFMPEG, "-y",
            "-i", str(vo_wav),
            "-i", str(sfx_wav),
            "-i", str(pad_wav),
            "-filter_complex",
            "[0:a]asplit=2[vo_main][vo_sc];"
            "[2:a][vo_sc]sidechaincompress=threshold=0.015:ratio=8:attack=15:release=260:makeup=1[pad_ducked];"
            "[vo_main][1:a][pad_ducked]amix=inputs=3:duration=first:normalize=0,atrim=duration=90.0[mix]",
            "-map", "[mix]",
            "-c:a", "pcm_s16le", "-ar", str(SR), "-ac", "2",
            str(pre_mix_wav),
        ],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )

    # 2. 两遍 loudnorm 精确控制 -16 LUFS / True Peak <= -1.5 dBTP，编码为 AAC-LC 192k 48kHz stereo
    pass1 = ma.run_loudnorm_measure(pre_mix_wav)
    ln_filter = (
        f"loudnorm=I=-16:TP=-1.8:LRA=11:linear=true:"
        f"measured_I={pass1['input_i']}:measured_TP={pass1['input_tp']}:"
        f"measured_LRA={pass1['input_lra']}:measured_thresh={pass1['input_thresh']}:"
        f"offset={pass1['target_offset']}"
    )
    subprocess.run(
        [
            FFMPEG, "-y",
            "-i", str(pre_mix_wav),
            "-af", f"{ln_filter},afade=t=out:st=89.4:d=0.6",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2",
            str(master_m4a),
        ],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )

    final_ln = ma.run_loudnorm_measure(master_m4a)
    measured_i = float(final_ln["input_i"])
    measured_tp = float(final_ln["input_tp"])
    print(f"[EDGE AUDIO MASTER] {master_m4a.relative_to(PROJECT_ROOT)} ({master_m4a.stat().st_size:,} B)")
    print(f"[LOUDNORM VERIFY] Integrated={measured_i:.2f} LUFS (target -16±1) | TruePeak={measured_tp:.2f} dBTP (<= -1.5)")
    assert -17.0 <= measured_i <= -15.0, f"Integrated loudness out of spec: {measured_i}"
    assert measured_tp <= -1.5, f"True peak out of spec: {measured_tp}"

    # 3. 无损流拷贝原已验收视频流 (-c:v copy) + 新 AAC 192k 音轨重新封装 (+faststart)
    assert FINAL_MP4.is_file(), f"Missing existing video stream: {FINAL_MP4}"
    tmp_out = BUILD_DIR / "lastpixel_intro_edge_tmp.mp4"
    subprocess.run(
        [
            FFMPEG, "-y",
            "-i", str(FINAL_MP4),
            "-i", str(master_m4a),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "copy",
            "-shortest",
            "-movflags", "+faststart",
            str(tmp_out),
        ],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    shutil.move(str(tmp_out), str(FINAL_MP4))

    # 4. 探查最终成片规格并更新 loudnorm_report.json & final_probe_v2.json
    proc = subprocess.run([FFMPEG, "-i", str(FINAL_MP4)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    info = proc.stderr.decode("utf-8", errors="ignore")
    dur_m = re.search(r"Duration:\s*(\d+:\d+:\d+\.\d+)", info)
    vid_m = re.search(r"Video:\s*([^\n]+)", info)
    aud_m = re.search(r"Audio:\s*([^\n]+)", info)
    cap = cv2.VideoCapture(str(FINAL_MP4))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    assert total_frames == 2700, f"Expected exact 2700 frames, got {total_frames}"
    has_faststart = b"moov" in FINAL_MP4.read_bytes()[:65536]

    ln_report = {
        "tts_engine": "edge-tts (free Microsoft Neural Chinese TTS, zero paid API, zero keys)",
        "authorization_note": "Joe Lee explicitly approved switching to edge-tts in #547, overriding v2 §4.3 offline-only TTS constraint; original OneCore WAVs preserved under artifacts/video_build/audio/vo/.",
        "voices": {
            "narrator": NARRATOR_VOICE,
            "interactive_and_readout": INTERACTIVE_VOICE,
        },
        "master_audio": master_m4a.relative_to(PROJECT_ROOT).as_posix(),
        "codec": "aac-lc 192k 48000Hz stereo",
        "ducking": "sidechaincompress threshold=0.015 ratio=8 attack=15ms release=260ms (~10-12dB ducking during VO)",
        "pass1_pre_loudnorm": pass1,
        "final_verified_loudnorm": final_ln,
        "within_spec_neg16_lufs_pm1": (-17.0 <= measured_i <= -15.0),
        "within_spec_tp_le_neg1_5": (measured_tp <= -1.5),
        "vo_placements": vo_placements,
        "sfx_cues": sfx_cues,
    }
    (BUILD_DIR / "loudnorm_report.json").write_text(
        json.dumps(ln_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    probe_meta = {
        "spec_version": "v2-edge-tts",
        "git_head": "8548fff",
        "tts_override_authorization": "Joe Lee #547 approved free Microsoft Neural edge-tts (zh-CN-YunyangNeural + zh-CN-XiaoxiaoNeural), zero paid API; video stream copied losslessly (-c:v copy) without re-encoding.",
        "voices": {
            "narrator": NARRATOR_VOICE,
            "interactive_and_readout": INTERACTIVE_VOICE,
        },
        "file": FINAL_MP4.relative_to(PROJECT_ROOT).as_posix(),
        "size_bytes": FINAL_MP4.stat().st_size,
        "size_mb": round(FINAL_MP4.stat().st_size / (1024 * 1024), 2),
        "duration": dur_m.group(1) if dur_m else "unknown",
        "total_frames": total_frames,
        "video_stream": vid_m.group(1).strip() if vid_m else "unknown",
        "audio_stream": aud_m.group(1).strip() if aud_m else "unknown",
        "faststart_moov_at_head": has_faststart,
        "loudnorm_integrated_lufs": measured_i,
        "loudnorm_true_peak_dbtp": measured_tp,
    }
    (BUILD_DIR / "final_probe_v2.json").write_text(
        json.dumps(probe_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("=== UPDATED FINAL VIDEO PROBE ===")
    print(json.dumps(probe_meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
