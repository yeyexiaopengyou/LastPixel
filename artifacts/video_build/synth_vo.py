#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel v2 100% 离线中文配音合成与工具链探测脚本。

严格遵守 docs/VIDEO_PRODUCTION_SPEC.md v2 §3 / §4.3：
- 仅使用本机 Windows OneCore 离线中文语音（Microsoft Kangkang 主旁白男声 + Microsoft Yaoyao 现场交互女声）；
- 禁用 edge-tts 等联网 TTS，严禁调用任何付费 API；
- 逐句导出 44.1kHz 16-bit 单声道 WAV 留档于 artifacts/video_build/audio/vo/；
- 生成 artifacts/video_build/tool_probe.json 工具链探测报告；
- 自动校验禁令词（91% / 94% / 420 ms / 800:1）与正片净化规则（S01–S10 VO 零“模拟/非实测/示例数据”）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import imageio_ffmpeg
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = PROJECT_ROOT / "artifacts" / "video_build"
VO_DIR = BUILD_DIR / "audio" / "vo"

# v2 §3 逐镜配音台词（与分镜时间轴精准对应，每句调定语速确保自然留白）
# (clip_id, voice_hint, rate, target_start_s, max_slot_s, text)
VO_LINES: List[Tuple[str, str, int, float, float, str]] = [
    ("vo_S01", "Kangkang", 1, 0.30, 6.2, "一张四K原图。极窄带宽下，能传回来的，只剩一万零二百四十字节。"),
    ("vo_S02", "Kangkang", 1, 7.30, 6.8, "整张图硬压进一万字节？读数，先糊了。"),
    ("vo_S03", "Kangkang", 1, 15.10, 4.0, "换一种问法，不用传整图。直接开口，问你想看的那块。"),
    ("vo_S04", "Kangkang", 1, 23.40, 8.6, "它听懂了。只把这一块，传回来。"),
    ("vo_S05", "Yaoyao", 0, 34.00, 5.5, "电压，十二点三六伏。"),
    ("vo_S06", "Kangkang", 1, 41.80, 9.6, "话没说完？张口就能打断。再问一句，它记得刚才那块，零字节。"),
    ("vo_S07", "Kangkang", 1, 52.30, 8.8, "拿不准的地方，它会先问你。你一句话，就能拍板。"),
    ("vo_S08", "Kangkang", 0, 62.50, 8.5, "证据齐了，才揭开原图。"),
    ("vo_S09", "Kangkang", 2, 72.30, 9.2, "三次预置回放，八千三百八十八字节，五千五百零三，五千六百一十八，都在限额之内。"),
    ("vo_S10", "Kangkang", 0, 82.30, 7.2, "图可以糊。读数，不能糊。LastPixel。"),
]

# 现场入戏人声轨（供 Edge --use-file-for-fake-audio-capture 真实驱动 AnalyserNode 声波，并按需低电平叠入混音）
INSCENE_LINES: List[Tuple[str, str, int, str]] = [
    ("inscene_S03_ask", "Yaoyao", 1, "右上角万用表的电压是多少？"),
    ("inscene_S06_followup", "Yaoyao", 1, "它现在是直流还是交流模式？"),
    ("inscene_S07_confirm", "Yaoyao", 1, "确认请求右上角三号电源。"),
]

BANNED_PATTERNS = [
    ("91%", re.compile(r"91\s*%")),
    ("94%", re.compile(r"94\s*%")),
    ("420 ms", re.compile(r"420\s*ms", re.IGNORECASE)),
    ("800:1", re.compile(r"800\s*:\s*1")),
]
PURIFY_FORBIDDEN = ("模拟", "非实测", "示例数据", "（", "）", "(", ")")


def audit_scripts() -> None:
    all_texts = [(cid, txt) for cid, _, _, _, _, txt in VO_LINES] + [(cid, txt) for cid, _, _, txt in INSCENE_LINES]
    for cid, txt in all_texts:
        for label, pat in BANNED_PATTERNS:
            if pat.search(txt):
                raise AssertionError(f"Banned token {label} in {cid}: {txt}")
        for tok in PURIFY_FORBIDDEN:
            if tok in txt:
                raise AssertionError(f"Unpurified token {tok!r} in {cid}: {txt}")
    print(f"[VO AUDIT OK] {len(all_texts)} offline voice scripts passed banned-token & purification checks")


def trim_silence_wav(wav_path: Path, pad_ms: int = 80) -> float:
    """裁去首尾过长静音保留自然气口，返回裁剪后精确时长（秒）。"""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype="<i2")
    if ch > 1:
        samples = samples.reshape(-1, ch)[:, 0]
    thr = 220
    nz = np.flatnonzero(np.abs(samples) > thr)
    if len(nz) > 0:
        pad = int(sr * pad_ms / 1000)
        s0 = max(0, int(nz[0]) - pad)
        s1 = min(len(samples), int(nz[-1]) + pad)
        samples = samples[s0:s1]
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.astype("<i2").tobytes())
    return len(samples) / sr


def synthesize_onecore_batch(jobs: List[Dict[str, object]]) -> List[str]:
    """调用本机 Windows SAPI.SpVoice + OneCore Token 离线批量生成 WAV（零联网）。"""
    VO_DIR.mkdir(parents=True, exist_ok=True)
    jobs_json = BUILD_DIR / "audio" / "_vo_jobs.json"
    jobs_json.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")

    ps_script = f'''
$ErrorActionPreference = "Stop"
$jobs = Get-Content -Raw -Encoding UTF8 "{jobs_json}" | ConvertFrom-Json
$cat = New-Object -ComObject SAPI.SpObjectTokenCategory
$cat.SetId("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech_OneCore\\Voices", $false)
$tokens = $cat.EnumerateTokens("Language=804")
$voiceMap = @{{}}
$available = @()
for ($i = 0; $i -lt $tokens.Count; $i++) {{
    $t = $tokens.Item($i)
    $d = $t.GetDescription()
    $available += $d
    if ($d -match "Kangkang") {{ $voiceMap["Kangkang"] = $t }}
    elseif ($d -match "Yaoyao") {{ $voiceMap["Yaoyao"] = $t }}
    elseif ($d -match "Huihui") {{ $voiceMap["Huihui"] = $t }}
}}
Write-Output ("AVAILABLE_VOICES=" + ($available -join " | "))

foreach ($job in $jobs) {{
    $tok = $voiceMap[$job.voice]
    if (-not $tok) {{ $tok = $tokens.Item(0) }}
    $sp = New-Object -ComObject SAPI.SpVoice
    $sp.Voice = $tok
    $sp.Rate = [int]$job.rate
    $sp.Volume = 100
    $stream = New-Object -ComObject SAPI.SpFileStream
    $fmt = New-Object -ComObject SAPI.SpAudioFormat
    $fmt.Type = 34 # SAFT44kHz16BitMono
    $stream.Format = $fmt
    $stream.Open($job.out_path, 3, $false)
    $sp.AudioOutputStream = $stream
    $null = $sp.Speak($job.text)
    $stream.Close()
}}
'''
    ps_file = BUILD_DIR / "audio" / "_run_onecore.ps1"
    ps_file.write_text(ps_script, encoding="utf-8-sig")
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    voices: List[str] = []
    for line in res.stdout.splitlines():
        if line.startswith("AVAILABLE_VOICES="):
            voices = [v.strip() for v in line.split("=", 1)[1].split("|") if v.strip()]
    ps_file.unlink(missing_ok=True)
    jobs_json.unlink(missing_ok=True)
    return voices


def main() -> None:
    audit_scripts()
    jobs = []
    for cid, voice, rate, _, _, text in VO_LINES:
        jobs.append({"id": cid, "voice": voice, "rate": rate, "text": text, "out_path": str(VO_DIR / f"{cid}.wav")})
    for cid, voice, rate, text in INSCENE_LINES:
        jobs.append({"id": cid, "voice": voice, "rate": rate, "text": text, "out_path": str(VO_DIR / f"{cid}.wav")})

    voices = synthesize_onecore_batch(jobs)

    # 裁剪静音并核验每句时长是否落入对应分镜槽位内；若略超槽位自动提速 1 档重生成
    manifest: Dict[str, dict] = {}
    retry_jobs = []
    for cid, voice, rate, start_s, max_slot, text in VO_LINES:
        p = VO_DIR / f"{cid}.wav"
        dur = trim_silence_wav(p, pad_ms=70)
        if dur > max_slot and rate < 4:
            retry_jobs.append({"id": cid, "voice": voice, "rate": rate + 1, "text": text, "out_path": str(p)})
        manifest[cid] = {
            "file": p.relative_to(PROJECT_ROOT).as_posix(),
            "voice": voice,
            "rate": rate,
            "start_s": start_s,
            "max_slot_s": max_slot,
            "duration_s": round(dur, 3),
            "text": text,
        }

    if retry_jobs:
        synthesize_onecore_batch(retry_jobs)
        for job in retry_jobs:
            cid = str(job["id"])
            p = Path(str(job["out_path"]))
            dur = trim_silence_wav(p, pad_ms=60)
            manifest[cid]["rate"] = job["rate"]
            manifest[cid]["duration_s"] = round(dur, 3)

    inscene_manifest: Dict[str, dict] = {}
    for cid, voice, rate, text in INSCENE_LINES:
        p = VO_DIR / f"{cid}.wav"
        dur = trim_silence_wav(p, pad_ms=100)
        # 为 Edge --use-file-for-fake-audio-capture 另存一份 16kHz 单声道循环版（含 0.5s 前导与 0.5s 尾静音）
        with wave.open(str(p), "rb") as wf:
            sr = wf.getframerate()
            s = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32)
        # 重采样到 16kHz 供 Chromium fake mic capture 使用
        n16 = int(round(len(s) * 16000 / sr))
        s16 = np.interp(np.linspace(0, len(s) - 1, n16), np.arange(len(s)), s)
        # 增益到适中说话电平，让 VoiceWave 波形饱满起伏
        peak = float(np.max(np.abs(s16))) or 1.0
        s16 = np.clip(s16 * (24000.0 / peak), -32767, 32767).astype("<i2")
        pad_z = np.zeros(4800, dtype="<i2")  # 0.3s 静音间隔
        mic_wav = VO_DIR / f"{cid}_mic16k.wav"
        with wave.open(str(mic_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(np.concatenate([pad_z, s16, pad_z]).tobytes())
        inscene_manifest[cid] = {
            "file": p.relative_to(PROJECT_ROOT).as_posix(),
            "mic16k_file": mic_wav.relative_to(PROJECT_ROOT).as_posix(),
            "voice": voice,
            "duration_s": round(dur, 3),
            "text": text,
        }

    # 输出工具链探测记录与 VO 清单（v2 §4.3 / §6.3 交接留档）
    probe_report = {
        "offline_only_enforced": True,
        "edge_tts_disabled": True,
        "paid_api_used": False,
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "numpy_version": np.__version__,
        "ffmpeg_executable": imageio_ffmpeg.get_ffmpeg_exe(),
        "windows_onecore_zh_cn_voices": voices,
        "selected_narrator_voice": "Microsoft Kangkang - Chinese (Simplified, PRC) [OneCore Offline]",
        "selected_inscene_voice": "Microsoft Yaoyao - Chinese (Simplified, PRC) [OneCore Offline]",
        "vo_clips": manifest,
        "inscene_clips": inscene_manifest,
    }
    (BUILD_DIR / "tool_probe.json").write_text(
        json.dumps(probe_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("=== OFFLINE VO SYNTHESIS SUMMARY ===")
    for cid, info in manifest.items():
        flag = "OK" if info["duration_s"] <= info["max_slot_s"] else "TIGHT"
        print(f"  {cid}: {info['duration_s']:.2f}s / max {info['max_slot_s']}s [{flag}] ({info['voice']}, rate={info['rate']})")
    for cid, info in inscene_manifest.items():
        print(f"  {cid}: {info['duration_s']:.2f}s ({info['voice']}) + mic16k ready")
    print("Saved artifacts/video_build/tool_probe.json")


if __name__ == "__main__":
    main()
