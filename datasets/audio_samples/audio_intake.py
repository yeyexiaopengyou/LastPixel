#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜真人录音质检与一键入库辅助工具（仅 Python 标准库）。

定位：
- 扫描 datasets/audio_samples/{dev,eval_test}/human_recorded/ 下的真实 WAV 文件；
- 执行无语义命名白名单、标准 PCM 格式（16kHz / 16-bit / 单声道 / 拒绝非 PCM 与扩展头）、
  全静音检测、首尾静音时长（过长空白 >1s / 疑似切头切尾 <0.1s）、削波爆音比例、
  字节数/时长/SHA-256 及同批重复哈希检测；
- 基于已存在的真实 WAV 文件并只读读取 datasets/images/questions.json，
  生成符合 benchmark/validate_data.py 双向一对一规则的 audio_manifest.json 与 audio_manifest.csv。

安全红线：
- 绝不伪造任何音频或不存在的清单条目；目录为空时如实输出 0 条清单；
- 严禁向 eval_test 导入 tts_synthetic；
- 通过质检的真实录音默认标为 pending_review（qc_text_exact_match=null），
  须人工复听确认与标准问句一字不差后再手动更新为 verified。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import io
import wave
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# 与 benchmark/validate_data.py 严格对齐的无语义音频文件名白名单与敏感词表
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from receiver.speech.adapters import AudioError, decode_wav


def safe_path(root: Path, path: Path) -> bool:
    try:
        relative = path.relative_to(root)
        if ".." in relative.parts:
            return False
        current = root
        for part in relative.parts:
            current /= part
            if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
                return False
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError, RuntimeError):
        return False


AUDIO_FILENAME_RE = re.compile(
    r"^AUD-(?:DEV|DEV-SYN|EVAL)-[0-9]{3}$",
    re.IGNORECASE,
)
RECOGNIZED_AUDIO_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")
TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
TARGET_BIT_DEPTH = 16
WAVE_FORMAT_PCM = 1
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
WAVE_FORMAT_NAMES = {
    0x0001: "WAVE_FORMAT_PCM",
    0x0003: "WAVE_FORMAT_IEEE_FLOAT",
    0x0006: "WAVE_FORMAT_ALAW",
    0x0007: "WAVE_FORMAT_MULAW",
    0xFFFE: "WAVE_FORMAT_EXTENSIBLE",
}

DEFAULT_SENSITIVE_TOKENS: Tuple[str, ...] = (
    # 与 benchmark/validate_data.py 同步 + 补充开关/结论词
    "答案", "读数", "电压", "电流", "电阻", "功率", "毫伏", "毫安", "伏", "欧",
    "万用表", "示波器", "直流", "交流", "电源", "额定", "左", "右", "有电", "没有",
    "answer", "gold", "groundtruth", "ground_truth", "truth", "label", "reading",
    "volt", "voltage", "ampere", "current", "ohm", "resistance", "power",
    "stm32", "stm32f103", "ch02", "12.36", "0.05", "3.30",
    "left", "right", "positive", "negative", "millivolt", "milliampere",
)
# 独立词界敏感词（如 ON / OFF / YES / NO / RED / GREEN），避免误伤正常编号前缀
WORD_BOUNDARY_SENSITIVE_RE = re.compile(
    r"(?:^|[-_\s.])(on|off|yes|no|true|false|red|green|auto|run|start|stop|open|close)(?:$|[-_\s.])",
    re.IGNORECASE,
)

# 与 datasets/audio_samples/audio_manifest.template.csv 保持前 22 列完全一致，末尾附加真实文件指纹字段
MANIFEST_CSV_COLUMNS: List[str] = [
    "audio_id",
    "question_id",
    "image_id",
    "scene_group_id",
    "split",
    "source",
    "review_status",
    "relative_path",
    "container_format_provisional",
    "sample_rate_hz",
    "channels",
    "bit_depth",
    "duration_ms",
    "transcript_reference",
    "qc_decodable",
    "qc_no_truncation",
    "qc_no_excess_silence",
    "qc_no_clipping",
    "qc_text_exact_match",
    "speaker_tag",
    "recorded_at",
    "notes",
    "file_size_bytes",
    "sha256",
]


@dataclass
class QCConfig:
    """音频质检阈值配置（均基于 16-bit PCM 满幅 32768）。"""
    active_rms_threshold: float = 300.0        # ~ -40.8 dBFS，判定有效语音帧
    all_silent_rms_threshold: float = 80.0     # ~ -52.2 dBFS，判定全静音/无效录音
    all_silent_peak_threshold: int = 200       # 峰值过低亦判静音
    frame_ms: int = 10                         # 能量分帧窗口（ms）
    min_edge_silence_ms: int = 100             # < 0.1s 提示疑似切头/切尾
    max_edge_silence_ms: int = 1000            # > 1.0s 提示开头/结尾空白过长
    min_duration_ms: int = 300                 # 过短音频告警
    clipping_sample_abs: int = 32767           # 满幅削波采样阈值（32767 或 -32768）
    max_clipping_ratio: float = 0.001          # 削波采样占比上限（0.1%）


@dataclass
class WavHeaderInfo:
    valid_riff_wave: bool = False
    audio_format: Optional[int] = None
    audio_format_name: str = "UNKNOWN"
    fmt_chunk_size: Optional[int] = None
    channels: Optional[int] = None
    sample_rate_hz: Optional[int] = None
    byte_rate: Optional[int] = None
    block_align: Optional[int] = None
    bit_depth: Optional[int] = None
    data_chunk_size: Optional[int] = None
    has_extensible_or_extra_fmt: bool = False
    error: Optional[str] = None


@dataclass
class AudioCheckResult:
    path: Path
    relative_path: str
    split: str
    source: str
    audio_id: str
    file_size_bytes: int
    sha256: str
    recorded_at: str
    # 关联题目信息
    question_id: Optional[str] = None
    image_id: Optional[str] = None
    scene_group_id: Optional[str] = None
    transcript_reference: Optional[str] = None
    # 音频技术指标
    sample_rate_hz: Optional[int] = None
    channels: Optional[int] = None
    bit_depth: Optional[int] = None
    duration_ms: Optional[int] = None
    lead_silence_ms: Optional[int] = None
    tail_silence_ms: Optional[int] = None
    rms_total: Optional[float] = None
    peak_abs: Optional[int] = None
    clipping_count: int = 0
    clipping_ratio: Optional[float] = None
    is_all_silent: bool = False
    # 质检布尔标记（与 audio_manifest 模板对齐）
    qc_decodable: bool = False
    qc_format_standard_pcm: bool = False
    qc_filename_safe: bool = False
    qc_no_truncation: Optional[bool] = None
    qc_no_excess_silence: Optional[bool] = None
    qc_no_clipping: Optional[bool] = None
    # 错误（阻断入库）与警告（需人工核查/建议补录）
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def passed_hard_checks(self) -> bool:
        return len(self.errors) == 0

    @property
    def passed_all_qc(self) -> bool:
        return (
            len(self.errors) == 0
            and len(self.warnings) == 0
            and self.qc_decodable
            and self.qc_format_standard_pcm
            and self.qc_filename_safe
            and self.qc_no_truncation is True
            and self.qc_no_excess_silence is True
            and self.qc_no_clipping is True
            and not self.is_all_silent
        )


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_wav_riff_header(raw: bytes) -> WavHeaderInfo:
    """直接解析 RIFF/WAVE 二进制块，精确识别非 PCM 与扩展头（WAVE_FORMAT_EXTENSIBLE / fmt>16）。"""
    info = WavHeaderInfo()
    if len(raw) < 12:
        info.error = "文件长度小于 12 字节，不是有效 WAV/RIFF 文件"
        return info
    if raw[0:4] != b"RIFF" or raw[8:12] != b"WAVE":
        info.error = f"文件头魔数非法（期望 RIFF/WAVE，收到 {raw[0:4]!r}/{raw[8:12]!r}）"
        return info
    info.valid_riff_wave = True

    offset = 12
    total = len(raw)
    found_fmt = False
    found_data = False
    while offset + 8 <= total:
        chunk_id = raw[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", raw, offset + 4)[0]
        data_start = offset + 8
        data_end = data_start + chunk_size
        if data_end > total:
            # 容忍末尾奇数字节对齐边界，但数据截断须报错
            info.error = f"RIFF 块 {chunk_id!r} 声明长度 {chunk_size} 超出文件末尾"
            return info
        if chunk_id == b"fmt ":
            found_fmt = True
            info.fmt_chunk_size = chunk_size
            if chunk_size < 16:
                info.error = f"fmt 块长度过短（{chunk_size} < 16 字节）"
                return info
            (
                audio_format,
                channels,
                sample_rate,
                byte_rate,
                block_align,
                bits_per_sample,
            ) = struct.unpack_from("<HHIIHH", raw, data_start)
            info.audio_format = audio_format
            info.audio_format_name = WAVE_FORMAT_NAMES.get(
                audio_format, f"FORMAT_0x{audio_format:04X}"
            )
            info.channels = channels
            info.sample_rate_hz = sample_rate
            info.byte_rate = byte_rate
            info.block_align = block_align
            info.bit_depth = bits_per_sample
            if audio_format == WAVE_FORMAT_EXTENSIBLE or chunk_size > 16:
                info.has_extensible_or_extra_fmt = True
        elif chunk_id == b"data":
            found_data = True
            info.data_chunk_size = chunk_size
        # RIFF 块按 2 字节偶对齐
        offset = data_end + (chunk_size % 2)

    if not found_fmt:
        info.error = "WAV 缺少 fmt 块"
    elif not found_data:
        info.error = "WAV 缺少 data 音频数据块"
    return info


def check_filename(filename: str) -> Tuple[bool, List[str]]:
    """校验无语义文件名白名单与敏感词防泄漏（严格对齐 benchmark/validate_data.py）。"""
    errors: List[str] = []
    if (
        "/" in filename
        or "\\" in filename
        or ".." in filename
        or ":" in filename
        or filename.strip() != filename
    ):
        errors.append(f"文件名含非法路径字符或首尾空格: {filename!r}")

    suffix = os.path.splitext(filename)[1].lower()
    stem = filename[: -len(suffix)] if suffix else filename

    lowered = filename.casefold()
    hits = sorted({t for t in DEFAULT_SENSITIVE_TOKENS if t and t in lowered})
    if hits:
        errors.append(f"文件名含答案/语义敏感词 {hits}，严禁泄漏读数或结论")

    wb_hits = sorted({m.group(1).lower() for m in WORD_BOUNDARY_SENSITIVE_RE.finditer(stem)})
    if wb_hits:
        errors.append(f"文件名含开关/状态语义词 {wb_hits}，请改用纯无语义编号")

    if suffix != ".wav":
        errors.append(f"文件扩展名为 {suffix!r}，入库标准格式要求为 .wav（16kHz/16-bit/单声道 PCM）")

    if not AUDIO_FILENAME_RE.fullmatch(stem):
        errors.append(
            f"文件名 {filename!r} 不在无语义编号白名单内（期望如 AUD-DEV-001.wav / AUD-EVAL-001.wav）"
        )

    return len(errors) == 0, errors


def load_questions_index(questions_path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """只读读取 datasets/images/questions.json，构建 planned_audio_id/audio_id -> question 索引。"""
    if not questions_path.is_file():
        raise FileNotFoundError(f"找不到题目清单: {questions_path}")
    data = json.loads(questions_path.read_text(encoding="utf-8-sig"))
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError(f"题目清单格式异常，未找到 items 列表: {questions_path}")

    index: Dict[str, Dict[str, Any]] = {}
    counts: Dict[str, int] = {"dev": 0, "eval_test": 0}
    for row in items:
        if not isinstance(row, dict):
            continue
        sp = str(row.get("split") or "").strip()
        if sp in counts:
            counts[sp] += 1
        for key in ("audio_id", "planned_audio_id"):
            aid = row.get(key)
            if isinstance(aid, str) and aid.strip():
                index[aid.strip().upper()] = row
    return index, counts


def inspect_wav_file(
    path: Path,
    audio_root: Path,
    split: str,
    source: str,
    questions_index: Dict[str, Dict[str, Any]],
    cfg: QCConfig,
) -> AudioCheckResult:
    """对单个音频文件执行全套格式、命名、题号映射与信号质检。"""
    if not safe_path(audio_root, path):
        raise ValueError("Unsafe audio path")
    rel_path = path.relative_to(audio_root).as_posix()
    file_size = path.stat().st_size
    sha256 = compute_sha256(path)
    mtime_utc = (
        datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    stem = path.stem

    res = AudioCheckResult(
        path=path,
        relative_path=rel_path,
        split=split,
        source=source,
        audio_id=stem,
        file_size_bytes=file_size,
        sha256=sha256,
        recorded_at=mtime_utc,
    )

    # 0. 安全红线：严禁 tts_synthetic 进入 eval_test
    if split == "eval_test" and ("synthetic" in source.lower() or "synthetic" in rel_path.lower()):
        res.errors.append("严禁向正式测试集 eval_test 导入 tts_synthetic 合成语音")

    # 1. 无语义文件名校验
    fn_ok, fn_errs = check_filename(path.name)
    res.qc_filename_safe = fn_ok
    res.errors.extend(fn_errs)

    # 2. 题目双向一对一映射与 split 归属检查
    qrow = questions_index.get(stem.upper())
    if qrow is None:
        res.errors.append(f"在题目清单中找不到 audio_id/planned_audio_id={stem!r} 对应的题目（禁止孤儿录音）")
    else:
        q_split = str(qrow.get("split") or "").strip()
        res.question_id = str(qrow.get("question_id") or "")
        res.image_id = str(qrow.get("image_id") or "")
        res.scene_group_id = str(qrow.get("scene_group_id") or "")
        res.transcript_reference = str(qrow.get("prompt_text") or "")
        if q_split != split:
            res.errors.append(
                f"目录归属 split={split!r} 与题目 {res.question_id} 的 split={q_split!r} 不一致"
            )

    # 3. 二进制 RIFF/WAVE 头与标准 PCM 检查（拒绝扩展头与非 PCM）
    if path.suffix.lower() != ".wav":
        return res

    raw = path.read_bytes()
    hdr = parse_wav_riff_header(raw)
    if hdr.error:
        res.errors.append(f"WAV 文件头解析失败: {hdr.error}")
        return res

    res.sample_rate_hz = hdr.sample_rate_hz
    res.channels = hdr.channels
    res.bit_depth = hdr.bit_depth

    format_errors: List[str] = []
    if hdr.audio_format != WAVE_FORMAT_PCM:
        format_errors.append(
            f"音频编码不是标准 PCM（收到 {hdr.audio_format_name} / format={hdr.audio_format}，要求 WAVE_FORMAT_PCM=1）"
        )
    if hdr.has_extensible_or_extra_fmt:
        format_errors.append(
            f"检测到非标准 PCM 扩展头（fmt 块长度={hdr.fmt_chunk_size} 字节，format={hdr.audio_format_name}）；"
            "请转码为标准 16 字节 fmt 头的 PCM WAV"
        )
    if hdr.sample_rate_hz != TARGET_SAMPLE_RATE:
        format_errors.append(f"采样率为 {hdr.sample_rate_hz} Hz（要求 {TARGET_SAMPLE_RATE} Hz）")
    if hdr.channels != TARGET_CHANNELS:
        format_errors.append(f"声道数为 {hdr.channels}（要求单声道 {TARGET_CHANNELS}）")
    if hdr.bit_depth != TARGET_BIT_DEPTH:
        format_errors.append(f"位深为 {hdr.bit_depth}-bit（要求 {TARGET_BIT_DEPTH}-bit）")
    if hdr.block_align != (TARGET_CHANNELS * TARGET_BIT_DEPTH // 8):
        if hdr.channels == TARGET_CHANNELS and hdr.bit_depth == TARGET_BIT_DEPTH:
            format_errors.append(f"block_align={hdr.block_align} 异常（期望 2）")

    if format_errors:
        res.qc_format_standard_pcm = False
        res.errors.extend(format_errors)
        return res

    try:
        decode_wav(raw)
    except AudioError as exc:
        if str(exc) != "silence":  # Keep detailed silence QC below.
            res.errors.append(f"Invalid WAV: {exc}")
            return res
    res.qc_format_standard_pcm = True

    # 4. 使用标准库 wave 解码 PCM 样本
    try:
        with wave.open(io.BytesIO(raw), "rb") as wf:
            nframes = wf.getnframes()
            sr = wf.getframerate()
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            frames_bytes = wf.readframes(nframes)
    except (wave.Error, EOFError, OSError) as exc:
        res.errors.append(f"wave 解码失败: {exc}")
        return res

    expected_bytes = nframes * ch * sw
    if len(frames_bytes) != expected_bytes:
        res.errors.append(
            f"PCM 数据长度不完整（实际 {len(frames_bytes)} 字节，头声明 {expected_bytes} 字节）"
        )
        return res

    res.qc_decodable = True
    res.duration_ms = int(round(nframes * 1000.0 / sr)) if sr > 0 else 0

    if nframes == 0:
        res.is_all_silent = True
        res.qc_no_truncation = False
        res.qc_no_excess_silence = False
        res.qc_no_clipping = True
        res.errors.append("音频长度为 0 帧（空音频）")
        return res

    # 解包 16-bit 有符号小端整数样本
    samples = struct.unpack(f"<{nframes}h", frames_bytes)

    # 5. 全静音 / 全零检测 + 削波比例检测
    sum_sq = 0
    peak_abs = 0
    clipped = 0
    clip_thr = cfg.clipping_sample_abs
    for s in samples:
        a = -s if s < 0 else s
        sum_sq += a * a
        if a > peak_abs:
            peak_abs = a
        if a >= clip_thr:
            clipped += 1

    rms_total = math.sqrt(sum_sq / nframes)
    clipping_ratio = clipped / nframes
    res.rms_total = round(rms_total, 2)
    res.peak_abs = peak_abs
    res.clipping_count = clipped
    res.clipping_ratio = round(clipping_ratio, 6)

    if peak_abs == 0 or (
        rms_total < cfg.all_silent_rms_threshold and peak_abs < cfg.all_silent_peak_threshold
    ):
        res.is_all_silent = True
        res.qc_no_truncation = False
        res.qc_no_excess_silence = False
        res.qc_no_clipping = True
        res.errors.append(
            f"检测到全静音或全零音频（RMS={rms_total:.1f}, 峰值={peak_abs}），请重新录制"
        )
        return res

    if clipping_ratio > cfg.max_clipping_ratio:
        res.qc_no_clipping = False
        res.warnings.append(
            f"疑似削波/爆音：满幅采样 {clipped}/{nframes}（{clipping_ratio * 100:.2f}% > {cfg.max_clipping_ratio * 100:.2f}%）"
        )
    else:
        res.qc_no_clipping = True

    if res.duration_ms < cfg.min_duration_ms:
        res.warnings.append(f"音频总时长仅 {res.duration_ms} ms（过短，疑似误触或未说完）")

    # 6. 首尾静音时长检测（按 frame_ms 分帧计算 RMS）
    frame_samples = max(1, int(sr * cfg.frame_ms / 1000))
    total_frames = max(1, nframes // frame_samples)
    first_active: Optional[int] = None
    last_active: Optional[int] = None
    for idx in range(total_frames):
        start = idx * frame_samples
        end = start + frame_samples
        seg = samples[start:end]
        f_rms = math.sqrt(sum(x * x for x in seg) / len(seg))
        if f_rms >= cfg.active_rms_threshold:
            if first_active is None:
                first_active = idx
            last_active = idx

    if first_active is None or last_active is None:
        # 峰值略高但全程帧能量低于语音阈值（例如单点脉冲或极微弱底噪）
        res.is_all_silent = True
        res.qc_no_truncation = False
        res.qc_no_excess_silence = False
        res.errors.append(
            f"未检测到有效语音段（全段帧 RMS 均低于 {cfg.active_rms_threshold:.0f}，峰值={peak_abs}），疑似静音/噪声"
        )
        return res

    lead_ms = first_active * cfg.frame_ms
    tail_ms = (total_frames - 1 - last_active) * cfg.frame_ms
    res.lead_silence_ms = lead_ms
    res.tail_silence_ms = tail_ms

    # 过长静音检测（> 1000ms）
    excess_msgs: List[str] = []
    if lead_ms > cfg.max_edge_silence_ms:
        excess_msgs.append(f"开头静音 {lead_ms} ms > {cfg.max_edge_silence_ms} ms")
    if tail_ms > cfg.max_edge_silence_ms:
        excess_msgs.append(f"结尾静音 {tail_ms} ms > {cfg.max_edge_silence_ms} ms")
    if excess_msgs:
        res.qc_no_excess_silence = False
        res.warnings.append("过长空白提醒：" + "，".join(excess_msgs))
    else:
        res.qc_no_excess_silence = True

    # 疑似切头/切尾检测（< 100ms）
    trunc_msgs: List[str] = []
    if lead_ms < cfg.min_edge_silence_ms:
        trunc_msgs.append(f"开头静音仅 {lead_ms} ms < {cfg.min_edge_silence_ms} ms（疑似切头）")
    if tail_ms < cfg.min_edge_silence_ms:
        trunc_msgs.append(f"结尾静音仅 {tail_ms} ms < {cfg.min_edge_silence_ms} ms（疑似切尾）")
    if trunc_msgs:
        res.qc_no_truncation = False
        res.warnings.append("截断风险提醒：" + "，".join(trunc_msgs))
    else:
        res.qc_no_truncation = True

    return res


def scan_audio_directories(
    audio_root: Path,
    splits: Sequence[str],
    questions_path: Path,
    cfg: Optional[QCConfig] = None,
    *,
    include_dev_tts: bool = False,
) -> Tuple[List[AudioCheckResult], Dict[str, int], List[str]]:
    """扫描指定 split 下的真实音频文件，执行单文件质检 + 跨文件重复哈希/题号冲突检测。"""
    cfg = cfg or QCConfig()
    questions_index, question_counts = load_questions_index(questions_path)
    results: List[AudioCheckResult] = []
    global_errors: List[str] = []

    for sp in splits:
        if sp not in ("dev", "eval_test"):
            raise ValueError(f"不支持的 split: {sp!r}（仅允许 dev / eval_test）")

        # 检查是否有人误在 eval_test 下建了 tts_synthetic 相关目录并放音频
        if sp == "eval_test":
            eval_dir = audio_root / "eval_test"
            if not safe_path(audio_root, eval_dir):
                global_errors.append(f"Unsafe directory: {eval_dir}")
                continue
            if eval_dir.is_dir():
                pending = [eval_dir]
                while pending:
                    sub = pending.pop()
                    if not safe_path(audio_root, sub):
                        global_errors.append(f"Unsafe path: {sub}")
                        continue
                    if sub.is_dir():
                        pending.extend(sub.iterdir())
                        continue
                    if sub.is_file() and sub.name != ".keep":
                        rel_parts = [p.lower() for p in sub.relative_to(eval_dir).parts[:-1]]
                        if any("synthetic" in p or "tts" in p for p in rel_parts):
                            global_errors.append(
                                f"安全隔离违规：在 eval_test 合成/非正式目录发现文件 {sub.relative_to(audio_root).as_posix()}，严禁导入正式集"
                            )

        scan_specs: List[Tuple[Path, str]] = [
            (audio_root / sp / "human_recorded", "human_recorded"),
        ]
        if sp == "dev" and include_dev_tts:
            scan_specs.append((audio_root / "dev" / "tts_synthetic_non_eval", "tts_synthetic"))

        for folder, source in scan_specs:
            if not safe_path(audio_root, folder):
                global_errors.append(f"Unsafe directory: {folder}")
                continue
            if not folder.is_dir():
                continue
            for entry in sorted(folder.iterdir()):
                if not safe_path(audio_root, entry):
                    global_errors.append(f"Unsafe path: {entry}")
                    continue
                if not entry.is_file():
                    continue
                if entry.name == ".keep" or entry.name.startswith("."):
                    continue
                # 只要是音频或放进了录制目录的非隐藏文件都纳入检查，防遗漏错误格式文件
                res = inspect_wav_file(entry, audio_root, sp, source, questions_index, cfg)
                results.append(res)

    # 跨文件检查 1：同批内重复 SHA-256（禁止复用同一录音文件冒充不同题）
    by_sha: Dict[str, List[AudioCheckResult]] = defaultdict(list)
    for r in results:
        by_sha[r.sha256].append(r)
    for sha, group in sorted(by_sha.items()):
        if len(group) > 1:
            names = [g.relative_path for g in group]
            msg = f"检测到重复 SHA-256 ({sha[:12]}…)：多个文件疑似复用同一录音 {names}"
            global_errors.append(msg)
            for g in group:
                g.errors.append(msg)

    # 跨文件检查 2：重复 audio_id 或重复 question_id
    by_aid: Dict[str, List[AudioCheckResult]] = defaultdict(list)
    by_qid: Dict[str, List[AudioCheckResult]] = defaultdict(list)
    for r in results:
        by_aid[r.audio_id.upper()].append(r)
        if r.question_id:
            by_qid[r.question_id].append(r)
    for aid, group in sorted(by_aid.items()):
        if len(group) > 1:
            msg = f"audio_id 重复: {aid} ({[g.relative_path for g in group]})"
            global_errors.append(msg)
            for g in group:
                g.errors.append(msg)
    for qid, group in sorted(by_qid.items()):
        if len(group) > 1:
            msg = f"同一题目 {qid} 被多条录音认领（违反 1:1 规则）: {[g.relative_path for g in group]}"
            global_errors.append(msg)
            for g in group:
                g.errors.append(msg)

    return results, question_counts, global_errors


def build_manifest_items(
    results: Sequence[AudioCheckResult],
    *,
    speaker_tag: str = "SPK-01",
) -> List[Dict[str, Any]]:
    """把通过硬校验的真实录音转换为符合 validate_data.py 与模板规范的清单条目。"""
    items: List[Dict[str, Any]] = []
    for r in results:
        if not r.passed_hard_checks:
            continue
        note_parts: List[str] = []
        if r.warnings:
            note_parts.append("自动质检提醒：" + "；".join(r.warnings))
        else:
            note_parts.append("自动信号质检通过")
        note_parts.append("待人工复听确认与标准问句一字不差后再改 verified")

        items.append(
            {
                "audio_id": r.audio_id,
                "question_id": r.question_id,
                "image_id": r.image_id,
                "scene_group_id": r.scene_group_id,
                "split": r.split,
                "source": r.source,
                "review_status": "pending_review",
                "relative_path": r.relative_path,
                "container_format_provisional": "wav_pcm_16k_16bit_mono",
                "sample_rate_hz": r.sample_rate_hz,
                "channels": r.channels,
                "bit_depth": r.bit_depth,
                "duration_ms": r.duration_ms,
                "transcript_reference": r.transcript_reference,
                "qc_decodable": r.qc_decodable,
                "qc_no_truncation": r.qc_no_truncation,
                "qc_no_excess_silence": r.qc_no_excess_silence,
                "qc_no_clipping": r.qc_no_clipping,
                "qc_text_exact_match": None,
                "speaker_tag": speaker_tag,
                "recorded_at": r.recorded_at,
                "notes": "；".join(note_parts),
                "file_size_bytes": r.file_size_bytes,
                "sha256": r.sha256,
            }
        )
    return items


def build_manifest_document(
    items: Sequence[Dict[str, Any]],
    question_counts: Dict[str, int],
) -> Dict[str, Any]:
    eval_human = sum(1 for x in items if x["split"] == "eval_test" and x["source"] == "human_recorded")
    dev_human = sum(1 for x in items if x["split"] == "dev" and x["source"] == "human_recorded")
    dev_tts = sum(1 for x in items if x["split"] == "dev" and x["source"] == "tts_synthetic")
    eval_verified = sum(1 for x in items if x["split"] == "eval_test" and x["review_status"] == "verified")
    eval_pending_review = sum(1 for x in items if x["split"] == "eval_test" and x["review_status"] == "pending_review")
    eval_target = question_counts.get("eval_test", 60) or 60
    now_utc = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    return {
        "schema_version": "1.0.0-draft",
        "dataset_name": "LastPixel-Audio-Samples-Manifest",
        "generated_by": "datasets/audio_samples/audio_intake.py",
        "generated_at_utc": now_utc,
        "audio_format_status": "provisional_pending_role1_role3_contract",
        "notes": (
            "由 audio_intake.py 基于磁盘真实存在的 WAV 文件自动生成（绝不伪造不存在的录音）。"
            "通过自动信号质检的条目默认标为 pending_review（qc_text_exact_match=null），"
            "请人工复听确认与标准问句一字不差后再改为 verified。严禁 tts_synthetic 进入 eval_test。"
        ),
        "summary": {
            "eval_test_target_audio": eval_target,
            "eval_test_human_recorded_covered": eval_human,
            "eval_test_verified": eval_verified,
            "eval_test_pending_review": eval_pending_review,
            "eval_test_pending_record": max(0, eval_target - eval_human),
            "dev_target_audio": question_counts.get("dev", 12),
            "dev_human_recorded_covered": dev_human,
            "dev_tts_synthetic_count": dev_tts,
            "real_covered_total": eval_human + dev_human,
        },
        "items": list(items),
    }


def _csv_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False, separators=(",", ":"))
    return str(val)


def write_manifest_files(
    doc: Dict[str, Any],
    json_path: Path,
    csv_path: Path,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(MANIFEST_CSV_COLUMNS)
        for row in doc["items"]:
            writer.writerow([_csv_cell(row.get(col)) for col in MANIFEST_CSV_COLUMNS])


def format_summary_table(
    results: Sequence[AudioCheckResult],
    global_errors: Sequence[str],
    splits: Sequence[str],
) -> str:
    lines: List[str] = []
    lines.append("=" * 88)
    lines.append(f"LastPixel 真人录音质检报告｜扫描范围: {', '.join(splits)}｜共发现 {len(results)} 个文件")
    lines.append("=" * 88)

    if not results:
        lines.append("（当前扫描目录内尚无真实音频文件，真实覆盖量 = 0；未伪造任何条目。）")
    else:
        header = (
            f"{'录音编号':<15} {'题号':<11} {'划分':<9} {'时长ms':>7} "
            f"{'首/尾静音ms':>12} {'削波%':>7} {'状态':<10} {'说明'}"
        )
        lines.append(header)
        lines.append("-" * 88)
        for r in results:
            qid = r.question_id or "-"
            dur = str(r.duration_ms) if r.duration_ms is not None else "-"
            sil = (
                f"{r.lead_silence_ms}/{r.tail_silence_ms}"
                if r.lead_silence_ms is not None and r.tail_silence_ms is not None
                else "-"
            )
            clip = f"{r.clipping_ratio * 100:.2f}%" if r.clipping_ratio is not None else "-"
            if r.errors:
                status = "[失败]"
                detail = " | ".join(r.errors)
            elif r.warnings:
                status = "[待复核/警]"
                detail = " | ".join(r.warnings)
            else:
                status = "[通过->待听]"
                detail = f"16k/16b/mono PCM, {r.file_size_bytes}B, sha256={r.sha256[:8]}…"
            lines.append(
                f"{r.audio_id:<15} {qid:<11} {r.split:<9} {dur:>7} "
                f"{sil:>12} {clip:>7} {status:<10} {detail}"
            )

    passed_n = sum(1 for r in results if r.passed_hard_checks and not r.warnings)
    warn_n = sum(1 for r in results if r.passed_hard_checks and r.warnings)
    fail_n = sum(1 for r in results if not r.passed_hard_checks)
    lines.append("-" * 88)
    lines.append(
        f"汇总：完全通过（待人工复听标 verified）={passed_n}｜硬校验通过但有信号提醒={warn_n}｜"
        f"硬校验失败（阻断入库）={fail_n}｜全局违规={len(global_errors)}"
    )
    if global_errors:
        lines.append("全局错误明细：")
        for e in global_errors:
            lines.append(f"  - {e}")
    lines.append(
        "提示：自动质检无法替代人工核对文本内容；入库后请逐条听一遍确认一字不差，再将 review_status 由 pending_review 改为 verified。"
    )
    return "\n".join(lines)


def _default_paths() -> Tuple[Path, Path]:
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent.parent
    return script_dir, project_root / "datasets" / "images" / "questions.json"


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    default_audio_root, default_questions = _default_paths()

    ap = argparse.ArgumentParser(
        description="LastPixel 真人录音质检与一键入库辅助工具（仅标准库，不伪造音频）"
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="执行单条/批量录音质检并打印中文摘要表（只读，不写清单）",
    )
    ap.add_argument(
        "--generate-manifest",
        action="store_true",
        help="质检通过后基于真实存在的 WAV 自动生成 audio_manifest.json 与 audio_manifest.csv",
    )
    ap.add_argument(
        "--split",
        choices=("dev", "eval_test", "all"),
        default="all",
        help="扫描范围：dev、eval_test 或 all（默认 all）",
    )
    ap.add_argument(
        "--file",
        type=Path,
        help="单条快速质检模式：指定单个 WAV 文件路径（须位于 dev/ 或 eval_test/ 下）",
    )
    ap.add_argument(
        "--audio-root",
        type=Path,
        default=default_audio_root,
        help=f"audio_samples 根目录（默认 {default_audio_root}）",
    )
    ap.add_argument(
        "--questions",
        type=Path,
        default=default_questions,
        help=f"只读题目清单路径（默认 {default_questions}）",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="清单输出目录（默认与 --audio-root 相同，生成 audio_manifest.json / .csv）",
    )
    ap.add_argument(
        "--speaker-tag",
        default="SPK-01",
        help="匿名录音人代号（默认 SPK-01）",
    )
    ap.add_argument(
        "--include-dev-tts",
        action="store_true",
        help="仅允许在 dev 下额外纳入 tts_synthetic_non_eval（严禁用于 eval_test）",
    )
    ap.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="可选：将质检明细输出为 JSON 报告文件",
    )
    args = ap.parse_args(argv)

    if not args.check and not args.generate_manifest:
        args.check = True

    if args.include_dev_tts and args.split == "eval_test":
        print("错误：严禁向 eval_test 纳入 tts_synthetic 语音！", file=sys.stderr)
        return 2

    audio_root = args.audio_root.resolve()
    questions_path = args.questions.resolve()
    cfg = QCConfig()

    # 单文件质检模式
    if args.file is not None:
        if args.generate_manifest:
            print("错误：--file 仅用于单条快速质检，生成全量清单请勿同时指定 --file。", file=sys.stderr)
            return 2
        target = args.file.absolute()
        if not safe_path(audio_root, target):
            print("Unsafe audio path", file=sys.stderr)
            return 2
        if not target.is_file():
            print(f"错误：找不到音频文件 {target}", file=sys.stderr)
            return 2
        try:
            rel = target.relative_to(audio_root)
        except ValueError:
            print(f"错误：文件 {target} 不在 {audio_root} 目录内", file=sys.stderr)
            return 2
        parts = rel.parts
        if len(parts) != 3 or parts[:2] not in (
            ("dev", "human_recorded"), ("dev", "tts_synthetic_non_eval"), ("eval_test", "human_recorded")
        ):
            print(f"错误：文件路径必须位于 dev/ 或 eval_test/ 下，收到 {rel.as_posix()}", file=sys.stderr)
            return 2
        sp = parts[0]
        src = "tts_synthetic" if any("synthetic" in p.lower() for p in parts[1:-1]) else "human_recorded"
        q_idx, _ = load_questions_index(questions_path)
        res = inspect_wav_file(target, audio_root, sp, src, q_idx, cfg)
        print(format_summary_table([res], [], [sp]))
        return 0 if res.passed_hard_checks else 1

    splits = ("dev", "eval_test") if args.split == "all" else (args.split,)
    try:
        results, question_counts, global_errors = scan_audio_directories(
            audio_root,
            splits,
            questions_path,
            cfg,
            include_dev_tts=args.include_dev_tts,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2

    print(format_summary_table(results, global_errors, splits))

    if args.json_report is not None:
        report_payload = {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "splits": list(splits),
            "file_count": len(results),
            "hard_error_count": sum(len(r.errors) for r in results) + len(global_errors),
            "warning_count": sum(len(r.warnings) for r in results),
            "global_errors": global_errors,
            "files": [
                {
                    "audio_id": r.audio_id,
                    "question_id": r.question_id,
                    "split": r.split,
                    "source": r.source,
                    "relative_path": r.relative_path,
                    "file_size_bytes": r.file_size_bytes,
                    "sha256": r.sha256,
                    "duration_ms": r.duration_ms,
                    "lead_silence_ms": r.lead_silence_ms,
                    "tail_silence_ms": r.tail_silence_ms,
                    "clipping_ratio": r.clipping_ratio,
                    "passed_hard_checks": r.passed_hard_checks,
                    "errors": r.errors,
                    "warnings": r.warnings,
                }
                for r in results
            ],
        }
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    has_hard_errors = bool(global_errors) or any(not r.passed_hard_checks for r in results)

    if args.generate_manifest:
        if has_hard_errors:
            print(
                "\n[阻断] 存在硬校验失败项或全局隔离违规，已拒绝生成 audio_manifest，请先修复上述错误后重试。",
                file=sys.stderr,
            )
            return 1
        out_dir = (args.out_dir or audio_root).resolve()
        items = build_manifest_items(results, speaker_tag=args.speaker_tag)
        doc = build_manifest_document(items, question_counts)
        json_out = out_dir / "audio_manifest.json"
        csv_out = out_dir / "audio_manifest.csv"
        write_manifest_files(doc, json_out, csv_out)
        print(f"\n[已生成] {json_out}（共 {len(items)} 条真实录音记录）")
        print(f"[已生成] {csv_out}（共 {len(items)} 条真实录音记录）")
        if len(items) == 0:
            print("说明：当前目录无真实 WAV，已如实生成 0 条空清单（未伪造任何录音）。")
        else:
            print("下一步：请人工听一遍确认一字不差后改为 verified，并将对应 audio_id 回填到题目清单后运行 validate_data.py。")

    return 1 if has_hard_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
