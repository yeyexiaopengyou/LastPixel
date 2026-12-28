#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel v2 100% 离线多轨音频合成与广播级混音脚本（NumPy SFX + 科技底乐 + OneCore VO + Ducking + 2-pass loudnorm）。

严格遵循 docs/VIDEO_PRODUCTION_SPEC.md v2 §3 / §4：
- 仅使用本机已合成的 OneCore 离线 WAV 配音（绝不调用联网/付费 API）；
- NumPy 程序化合成全部 18 处分层 SFX（精确对齐 measured_coords_v2.json 真实事件帧，误差 ≤1 帧）与 D-A-F-C 60BPM 轻科技底乐；
- FFmpeg sidechaincompress 实现 VO 开口自动下压底乐 10–12dB（ducking）；
- FFmpeg 两遍 loudnorm 精控综合响度 -16 LUFS (±1)、true peak ≤ -1.5 dBTP，输出 AAC 128k 48kHz 并留存 loudnorm_report.json。
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import imageio_ffmpeg
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = PROJECT_ROOT / "artifacts" / "video_build"
AUDIO_DIR = BUILD_DIR / "audio"
VO_DIR = AUDIO_DIR / "vo"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 48000
DUR_S = 90.0
TOTAL_SAMPLES = int(SR * DUR_S)
FPS = 30


def load_wav_mono_48k(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    s = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if ch > 1:
        s = s.reshape(-1, ch).mean(axis=1)
    if sr != SR and len(s) > 1:
        n_out = int(round(len(s) * SR / sr))
        s = np.interp(np.linspace(0, len(s) - 1, n_out), np.arange(len(s)), s)
    return s


def save_wav_stereo_48k(path: Path, stereo: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def add_stereo(buf: np.ndarray, sig: np.ndarray, t_start_s: float, gain: float = 1.0, pan: float = 0.0) -> None:
    """将单声道信号按声像 pan (-1..+1) 叠加到 48kHz 立体声总线 buf 中。"""
    i0 = max(0, int(round(t_start_s * SR)))
    if i0 >= len(buf) or len(sig) == 0:
        return
    n = min(len(sig), len(buf) - i0)
    gl = gain * math.sqrt(0.5 * (1.0 - pan))
    gr = gain * math.sqrt(0.5 * (1.0 + pan))
    buf[i0 : i0 + n, 0] += sig[:n] * gl
    buf[i0 : i0 + n, 1] += sig[:n] * gr


def env_ad(n: int, attack_s: float, release_s: float) -> np.ndarray:
    e = np.ones(n, dtype=np.float64)
    na = min(n, max(1, int(attack_s * SR)))
    nr = min(n, max(1, int(release_s * SR)))
    e[:na] *= np.linspace(0.0, 1.0, na)
    e[-nr:] *= np.linspace(1.0, 0.0, nr)
    return e


def sfx_sine(freq: float, dur_s: float, decay: float = 6.0, harmonics: Tuple[Tuple[float, float], ...] = ()) -> np.ndarray:
    n = max(1, int(dur_s * SR))
    t = np.arange(n) / SR
    y = np.sin(2 * math.pi * freq * t)
    for mult, amp in harmonics:
        y += amp * np.sin(2 * math.pi * (freq * mult) * t)
    y *= np.exp(-decay * t) * env_ad(n, 0.004, min(0.03, dur_s * 0.25))
    return y


def sfx_sweep(f0: float, f1: float, dur_s: float, attack: float = 0.03, release: float = 0.08) -> np.ndarray:
    n = max(1, int(dur_s * SR))
    t = np.arange(n) / SR
    # 线性扫频相位积分
    phase = 2 * math.pi * (f0 * t + 0.5 * (f1 - f0) * (t ** 2) / max(dur_s, 1e-6))
    y = np.sin(phase) + 0.22 * np.sin(2.0 * phase)
    y *= env_ad(n, attack, release)
    return y


def sfx_filtered_noise(dur_s: float, fc0: float, fc1: float, seed: int = 42) -> np.ndarray:
    """用一阶可变截止低通/带通近似合成柔和科技风噪与闷响（纯 NumPy）。"""
    rng = np.random.default_rng(seed)
    n = max(1, int(dur_s * SR))
    x = rng.standard_normal(n)
    # 频域带通（极快且干净）
    freqs = np.fft.rfftfreq(n, 1.0 / SR)
    X = np.fft.rfft(x)
    f_lo, f_hi = min(fc0, fc1), max(fc0, fc1)
    mask = np.exp(-0.5 * ((freqs - 0.5 * (f_lo + f_hi)) / max(80.0, 0.45 * (f_hi - f_lo))) ** 2)
    y = np.fft.irfft(X * mask, n=n)
    peak = np.max(np.abs(y)) or 1.0
    return (y / peak) * env_ad(n, 0.04, 0.14)


def sfx_click(freq: float = 1800.0, dur_s: float = 0.035) -> np.ndarray:
    n = max(1, int(dur_s * SR))
    t = np.arange(n) / SR
    y = np.sign(np.sin(2 * math.pi * freq * t)) * 0.5 + np.sin(2 * math.pi * freq * t) * 0.5
    return y * np.exp(-90.0 * t) * env_ad(n, 0.002, 0.008)


def build_ambient_pad(barge_t: float, gate_t: float) -> np.ndarray:
    """程序化合成 90 秒 Signal Lab 暗调科技脉冲 Pad（D–A–F–C 循环 + 60BPM 轻脉冲，无抢戏旋律）。"""
    t = np.arange(TOTAL_SAMPLES) / SR
    # D2(73.42), A2(110.0), F2(87.31), C2(65.41) 每 8 秒平滑换和弦
    chords = [
        (73.42, 110.00, 146.83, 220.00),  # D5 / Dm9 subtle
        (110.00, 164.81, 220.00, 261.63), # Am
        (87.31, 130.81, 174.61, 220.00),  # Fmaj7
        (65.41, 98.00, 130.81, 196.00),   # C5
    ]
    pad_l = np.zeros(TOTAL_SAMPLES, dtype=np.float64)
    pad_r = np.zeros(TOTAL_SAMPLES, dtype=np.float64)
    seg_s = 8.0
    n_segs = int(math.ceil(DUR_S / seg_s))
    for k in range(n_segs):
        t0 = k * seg_s
        i0 = int(t0 * SR)
        i1 = min(TOTAL_SAMPLES, int((t0 + seg_s) * SR))
        if i0 >= i1:
            break
        n = i1 - i0
        tt = np.arange(n) / SR
        # 末段 S10 (82s+) 落回温暖主音 D
        f_list = chords[0] if t0 >= 80.0 else chords[k % len(chords)]
        seg_l = np.zeros(n)
        seg_r = np.zeros(n)
        for idx, f in enumerate(f_list):
            w = [0.40, 0.28, 0.18, 0.10][idx]
            # 极轻微左右失谐营造立体声宽度
            seg_l += w * np.sin(2 * math.pi * (f * 0.9992) * (t0 + tt))
            seg_r += w * np.sin(2 * math.pi * (f * 1.0008) * (t0 + tt))
        env = env_ad(n, 0.6, 0.6)
        pad_l[i0:i1] += seg_l * env
        pad_r[i0:i1] += seg_r * env

    # 60 BPM 极轻脉冲调制（低通感，不抢人声）
    pulse = 0.85 + 0.15 * (0.5 + 0.5 * np.sin(2 * math.pi * 1.0 * t - math.pi / 2)) ** 2
    pad = np.stack([pad_l * pulse, pad_r * pulse], axis=1)

    # 归一化到约 -24 dBFS 基线（随后交给 sidechaincompress 在 VO 段再压低 10–12dB）
    rms = math.sqrt(float(np.mean(pad ** 2))) or 1.0
    target_rms = 10 ** (-24.5 / 20.0)
    pad *= target_rms / rms

    # S06 Barge-in 硬切 0.25s 静默（v2 §4.1）
    b0 = int(round((barge_t + 0.16) * SR))
    b1 = min(TOTAL_SAMPLES, b0 + int(round(0.25 * SR)))
    if 0 <= b0 < b1:
        pad[b0:b1] *= 0.02

    # S08 门控段（1:02.0 起留 ~1.2s 环境抽空，压低 -12dB）
    g0 = int(round(gate_t * SR))
    g1 = min(TOTAL_SAMPLES, g0 + int(round(1.4 * SR)))
    if 0 <= g0 < g1:
        dip = np.full(g1 - g0, 0.25)
        rn = min(len(dip) // 4, int(0.15 * SR))
        if rn > 1:
            dip[:rn] = np.linspace(1.0, 0.25, rn)
            dip[-rn:] = np.linspace(0.25, 1.0, rn)
        pad[g0:g1, 0] *= dip
        pad[g0:g1, 1] *= dip

    # 片头 0.3s 淡入 + 片尾 0.6s 淡出至静默
    fi = int(0.3 * SR)
    fo = int(0.6 * SR)
    pad[:fi] *= np.linspace(0.0, 1.0, fi)[:, None]
    pad[-fo:] *= np.linspace(1.0, 0.0, fo)[:, None]
    return pad


def build_vo_track(probe: dict, measured: dict) -> Tuple[np.ndarray, List[dict]]:
    vo_buf = np.zeros((TOTAL_SAMPLES, 2), dtype=np.float64)
    placements: List[dict] = []

    ev_r3 = measured.get("events", {}).get("R3", {})
    barge_rel = ev_r3.get("barge_in", {}).get("t_s", 0.8)
    s06_barge_t = 41.0 + barge_rel

    # 逐镜放置 10 段离线 OneCore VO（确保与画面节拍对齐且绝无叠声）
    schedule = [
        ("vo_S01", 0.35),
        ("vo_S02", 7.35),
        ("vo_S03", 15.10),
        ("vo_S04", 23.40),
        ("vo_S05", 34.00),     # 仅保留此一条 Yaoyao 播报，绝不叠录屏 TTS
        ("vo_S06", s06_barge_t + 0.45),  # 紧接 Barge-in 0.25s 硬切静默后开口！
        ("vo_S07", 52.35),
        ("vo_S08", 62.60),
        ("vo_S09", 72.35),
        ("vo_S10", 82.35),
    ]

    for cid, t_start in schedule:
        info = probe["vo_clips"][cid]
        wav = load_wav_mono_48k(PROJECT_ROOT / info["file"])
        # 单句峰值归一至 -3 dBFS (0.708)
        pk = float(np.max(np.abs(wav))) or 1.0
        wav = wav * (0.70 / pk)
        add_stereo(vo_buf, wav, t_start, gain=1.0, pan=0.0)
        placements.append({
            "id": cid,
            "start_s": round(t_start, 3),
            "end_s": round(t_start + len(wav) / SR, 3),
            "voice": info["voice"],
            "text": info["text"],
        })

    # S03 现场入戏人声（紧接 vo_S03 尾音后，t=20.0s，绝不与 vo_S03 重叠！）
    s03_end = placements[2]["end_s"]
    t_ask = max(19.95, s03_end + 0.18)
    ask_info = probe["inscene_clips"]["inscene_S03_ask"]
    ask_wav = load_wav_mono_48k(PROJECT_ROOT / ask_info["file"])
    ask_wav = ask_wav * (0.58 / (float(np.max(np.abs(ask_wav))) or 1.0))
    add_stereo(vo_buf, ask_wav, t_ask, gain=1.0, pan=0.0)
    placements.append({
        "id": "inscene_S03_ask",
        "start_s": round(t_ask, 3),
        "end_s": round(t_ask + len(ask_wav) / SR, 3),
        "voice": ask_info["voice"],
        "text": ask_info["text"],
    })

    # S07 现场语音确认（紧接 vo_S07 尾音后，约 t=57.4s，与点击确认对齐！）
    s07_end = placements[6]["end_s"]
    t_conf = max(57.25, s07_end + 0.15)
    conf_info = probe["inscene_clips"]["inscene_S07_confirm"]
    conf_wav = load_wav_mono_48k(PROJECT_ROOT / conf_info["file"])
    conf_wav = conf_wav * (0.55 / (float(np.max(np.abs(conf_wav))) or 1.0))
    add_stereo(vo_buf, conf_wav, t_conf, gain=1.0, pan=0.0)
    placements.append({
        "id": "inscene_S07_confirm",
        "start_s": round(t_conf, 3),
        "end_s": round(t_conf + len(conf_wav) / SR, 3),
        "voice": conf_info["voice"],
        "text": conf_info["text"],
    })

    return vo_buf, placements


def build_sfx_track(measured: dict) -> Tuple[np.ndarray, List[dict]]:
    sfx_buf = np.zeros((TOTAL_SAMPLES, 2), dtype=np.float64)
    cues: List[dict] = []

    def place(name: str, t_s: float, sig: np.ndarray, db: float, pan: float = 0.0) -> None:
        pk = float(np.max(np.abs(sig))) or 1.0
        gain = (10 ** (db / 20.0)) / pk
        add_stereo(sfx_buf, sig, t_s, gain=gain, pan=pan)
        cues.append({"event": name, "t_s": round(t_s, 3), "frame": int(round(t_s * FPS)), "peak_db": db})

    ev_r2 = measured["events"]["R2"]
    ev_r3 = measured["events"]["R3"]
    ev_r4 = measured["events"]["R4"]
    ev_r5 = measured["events"]["R5"]

    # 精确全局时间点（严格对齐 R2/R3/R4/R5 真实事件帧，误差 ≤1 帧）
    t_s03_mic = 15.0 + ev_r2["mic_click"]["t_s"]
    t_s03_ptr = 15.0 + ev_r2["pointer_hint_click"]["t_s"]
    t_s04_jump = 23.0 + (ev_r2["roi_ledger_jump_3040"]["t_s"] - 8.0)
    t_s06_barge = 41.0 + ev_r3["barge_in"]["t_s"]
    t_s06_hit = 41.0 + ev_r3["cache_hit_true"]["t_s"]
    t_s07_rec = 52.0 + ev_r4["copilot_recommend_open"]["t_s"]
    t_s07_conf = 52.0 + ev_r4["copilot_confirm"]["t_s"]
    r5_trim_start = 0.8  # 与 build_video_v2.py 中 R5 起始严格一致
    t_s08_rev = 62.0 + max(2.2, ev_r5["final_reveal_triggered"]["t_s"] - r5_trim_start)

    # 1. 0:00.0 片头闸门低频脉冲 + 金属咔嗒
    place("S01_gate_pulse", 0.05, sfx_sine(55.0, 0.50, decay=5.0, harmonics=((2.0, 0.25),)), -14.0)
    place("S01_gate_click", 0.95, sfx_click(2400.0, 0.032), -16.0)

    # 2. 0:07.0 切糊图基线低通闷响
    place("S02_muffle_thud", 7.00, sfx_filtered_noise(0.75, 120.0, 400.0, seed=11), -16.0)

    # 3. S03 点麦克风 UI 点击 + 1568Hz 唤醒 Ding
    place("S03_mic_click", t_s03_mic, sfx_click(1800.0, 0.035), -16.0)
    place("S03_wake_ding", t_s03_mic + 0.04, sfx_sine(1568.0, 0.22, decay=12.0, harmonics=((2.0, 0.20),)), -14.5)

    # 4. S03 实时转写轻 blip（4 次跟随部分转写入框）
    for k in range(4):
        place(f"S03_asr_blip_{k+1}", t_s03_mic + 1.1 + k * 0.65, sfx_sine(880.0, 0.032, decay=45.0), -24.0)

    # 5. S03 画布点击空间指代提示音
    place("S03_pointer_ping", t_s03_ptr, sfx_sine(1174.6, 0.14, decay=18.0, harmonics=((1.5, 0.25),)), -17.0, pan=0.25)

    # 6. S04 进入取图 whoosh + 雷达扫描升频 + 账本跳变三连微脉冲
    place("S04_whoosh", 23.00, sfx_filtered_noise(0.85, 300.0, 1200.0, seed=22), -17.0)
    scan_start = max(23.8, t_s04_jump - 2.6)
    place("S04_radar_scan", scan_start, sfx_sweep(220.0, 1760.0, max(1.2, t_s04_jump - scan_start)), -18.5, pan=0.2)
    for k in range(3):
        place(f"S04_budget_tick_{k+1}", t_s04_jump + k * 0.12, sfx_sine(1200.0, 0.045, decay=35.0), -15.5)

    # 7. S05 播报激活柔 blip + 读数落点单声清响
    place("S05_speak_blip", 33.20, sfx_sine(660.0, 0.08, decay=20.0), -20.0)
    ans_chime = sfx_sine(1318.5, 0.35, decay=8.5) + 0.7 * sfx_sine(1975.5, 0.35, decay=9.5)
    place("S05_answer_chime", 37.80, ans_chime, -15.0)

    # 8. S06 Barge-in 下降截断音 + cache_hit 双音轻叮
    place("S06_barge_in_cut", t_s06_barge, sfx_sweep(900.0, 300.0, 0.18, attack=0.005, release=0.02), -14.0)
    place("S06_cache_hit_1", t_s06_hit, sfx_sine(1046.5, 0.18, decay=12.0), -15.5)
    place("S06_cache_hit_2", t_s06_hit + 0.16, sfx_sine(1568.0, 0.22, decay=11.0), -15.0)

    # 9. S07 Copilot 推荐框双音提示 + 语音确认点击上行 + 短扫频
    place("S07_copilot_prompt_1", t_s07_rec, sfx_sine(784.0, 0.12, decay=16.0), -17.0)
    place("S07_copilot_prompt_2", t_s07_rec + 0.14, sfx_sine(1046.5, 0.14, decay=15.0), -16.5)
    place("S07_confirm_click", t_s07_conf, sfx_click(1600.0, 0.03), -16.5)
    place("S07_confirm_up", t_s07_conf + 0.04, sfx_sweep(523.2, 784.0, 0.16, attack=0.008, release=0.03), -16.0)
    place("S07_short_scan", t_s07_conf + 0.25, sfx_sweep(220.0, 1320.0, 1.8), -19.5, pan=0.2)

    # 10. S08 FinalReveal 柔和 riser + 揭晓落点单音
    place("S08_reveal_riser", max(62.8, t_s08_rev - 1.15), sfx_sweep(110.0, 440.0, 1.15, attack=0.2, release=0.08), -17.5)
    place("S08_reveal_drop", t_s08_rev, sfx_sine(880.0, 0.50, decay=6.5, harmonics=((1.5, 0.25),)), -14.5)

    # 11. S09 三卡依次落位 tick ×3（对应 S09 0.5s / 3.1s / 5.7s 落位帧）
    for k, dt in enumerate((0.5, 3.1, 5.7)):
        place(f"S09_card_tick_{k+1}", 72.0 + dt, sfx_sine(1000.0, 0.05, decay=32.0), -16.0)

    return sfx_buf, cues


def run_loudnorm_measure(audio_path: Path) -> dict:
    cmd = [
        FFMPEG, "-hide_banner", "-i", str(audio_path),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    m = re.search(r"\{[\s\S]*?\"input_i\"[\s\S]*?\}", res.stderr)
    if not m:
        raise RuntimeError(f"Failed to parse loudnorm JSON:\n{res.stderr[-600:]}")
    return json.loads(m.group(0))


def main() -> None:
    probe = json.loads((BUILD_DIR / "tool_probe.json").read_text(encoding="utf-8"))
    measured = json.loads((BUILD_DIR / "measured_coords_v2.json").read_text(encoding="utf-8"))

    ev_r3 = measured["events"]["R3"]
    s06_barge_t = 41.0 + ev_r3["barge_in"]["t_s"]

    vo_buf, vo_placements = build_vo_track(probe, measured)
    sfx_buf, sfx_cues = build_sfx_track(measured)
    pad_buf = build_ambient_pad(barge_t=s06_barge_t, gate_t=62.0)

    vo_wav = AUDIO_DIR / "track_vo_90s.wav"
    sfx_wav = AUDIO_DIR / "track_sfx_90s.wav"
    pad_wav = AUDIO_DIR / "track_pad_90s.wav"
    pre_mix_wav = AUDIO_DIR / "pre_loudnorm_mix.wav"
    master_m4a = AUDIO_DIR / "master_mix.m4a"

    save_wav_stereo_48k(vo_wav, vo_buf)
    save_wav_stereo_48k(sfx_wav, sfx_buf)
    save_wav_stereo_48k(pad_wav, pad_buf)

    # 1. FFmpeg sidechaincompress ducking (VO 开口压低底乐 ~11dB) + 三轨混音
    mix_cmd = [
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
    ]
    subprocess.run(mix_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # 2. Two-pass loudnorm 至 -16.0 LUFS / TP <= -1.5 dBTP
    pass1 = run_loudnorm_measure(pre_mix_wav)
    ln_filter = (
        f"loudnorm=I=-16:TP=-1.8:LRA=11:linear=true:"
        f"measured_I={pass1['input_i']}:measured_TP={pass1['input_tp']}:"
        f"measured_LRA={pass1['input_lra']}:measured_thresh={pass1['input_thresh']}:"
        f"offset={pass1['target_offset']}"
    )
    encode_cmd = [
        FFMPEG, "-y",
        "-i", str(pre_mix_wav),
        "-af", f"{ln_filter},afade=t=out:st=89.4:d=0.6",
        "-c:a", "aac", "-b:a", "128k", "-ar", str(SR), "-ac", "2",
        str(master_m4a),
    ]
    subprocess.run(encode_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # 3. 终检复测最终 AAC 音轨真实响度与 True Peak
    final_verify = run_loudnorm_measure(master_m4a)
    measured_i = float(final_verify["input_i"])
    measured_tp = float(final_verify["input_tp"])
    print(f"[AUDIO MASTER] {master_m4a.relative_to(PROJECT_ROOT)} ({master_m4a.stat().st_size:,} B)")
    print(f"[LOUDNORM VERIFY] Integrated={measured_i:.2f} LUFS (target -16±1) | TruePeak={measured_tp:.2f} dBTP (<= -1.5)")
    assert -17.0 <= measured_i <= -15.0, f"Loudness out of range: {measured_i}"
    assert measured_tp <= -1.5, f"True peak too high: {measured_tp} (> -1.5 dBTP)"

    report = {
        "master_audio": master_m4a.relative_to(PROJECT_ROOT).as_posix(),
        "codec": "aac 128k 48000Hz stereo",
        "ducking": "sidechaincompress threshold=0.015 ratio=8 attack=15ms release=260ms (~10-12dB ducking during VO)",
        "pass1_pre_loudnorm": pass1,
        "final_verified_loudnorm": final_verify,
        "within_spec_neg16_lufs_pm1": (-17.0 <= measured_i <= -15.0),
        "within_spec_tp_le_neg1_5": (measured_tp <= -1.5),
        "vo_placements": vo_placements,
        "sfx_cues": sfx_cues,
    }
    (BUILD_DIR / "loudnorm_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Saved artifacts/video_build/loudnorm_report.json")


if __name__ == "__main__":
    main()
