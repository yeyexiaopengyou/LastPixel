#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜benchmark 离线数据防泄漏/一致性校验器（仅标准库）。

定位：离线菜单校验。不是实验执行器，不调用任何语音服务，不产生任何正式统计。
输入：images / questions / audio 三份 JSONL（或 JSON 数组）清单。
输出：校验报告 JSON；退出码 0=通过，1=有校验错误，2=输入/用法错误。

全部判定仅为「暂定，待团队确认」。当前 datasets/images 已入库 26 张图片清单
（6 dev + 20 eval_test，pending_review），题目与录音仍为空白模板；
回归用 benchmark/fixtures/ 下的 synthetic_fixture 夹具，并只读校验当前图片清单。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import posixpath
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # python benchmark/validate_data.py 时同目录可导入
    from eval_fields import (
        SPLIT_ALIASES as _FIELD_SPLIT_ALIASES,
        canonical_audio_source,
        is_synthetic_source,
        manifest_audio_source,
        normalise_split,
    )
except ImportError:  # 作为包导入时
    from .eval_fields import (  # type: ignore
        SPLIT_ALIASES as _FIELD_SPLIT_ALIASES,
        canonical_audio_source,
        is_synthetic_source,
        manifest_audio_source,
        normalise_split,
    )

REPORT_SCHEMA = "lastpixel.benchmark.data_validation.v0.1"
ALLOWED_SPLITS = ("dev", "test", "debug")
# 合成样本不得进入正式测试集；dev 是调试集（非正式统计），debug 是夹具专用。
# 与 Engineer 当前草模板对齐：eval_test 视为 test；dev 允许 tts_synthetic 但只作调试且不计正式。
FORMAL_SPLITS = ("test",)
SYNTHETIC_SOURCES = {
    "tts_synthetic", "synthetic_tts", "synthetic", "synthetic_or_placeholder",
}
SPLIT_ALIASES = dict(_FIELD_SPLIT_ALIASES)

# 文件名严格白名单（无语义编号 + 受控扩展名）。
# #174 P2：不再允许任意 1~6 位字母代码（IMG-ON-01 / IMG-OFF-02 / AUD-OFF-01 曾可绕过）。
#   图片只允许数据集既有的场景代码 LAB / PLT / PNL（可带 DEV- 前缀）：
#     IMG-LAB-01.jpg / DEV-IMG-PLT-02.jpg / IMG-PNL-07.jpg
#   录音只允许 datasets/audio_samples/README.md 约定的标准编号：
#     AUD-EVAL-001.wav（正式） / AUD-DEV-001.wav（调试真人） / AUD-DEV-SYN-001.wav（调试合成）
# 任意「ON/OFF/LEAK」等自造代码、「数字+单位」「型号」「结论词」都不能通过
# （例如 48.75V.jpg、IMG-ON-01.jpg、IMG-LAB-01-left.jpg、AUD-OFF-01.wav）。
IMAGE_SCENE_CODES = ("LAB", "PLT", "PNL")
AUDIO_SCENE_CODES = ("EVAL", "DEV", "DEV-SYN")
IMAGE_FILENAME_RE = re.compile(
    r"(?:DEV-)?IMG-(?:" + "|".join(IMAGE_SCENE_CODES) + r")-[0-9]{2,4}", re.IGNORECASE
)
AUDIO_FILENAME_RE = re.compile(
    r"AUD-(?:" + "|".join(AUDIO_SCENE_CODES) + r")-[0-9]{3}", re.IGNORECASE
)
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
AUDIO_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")
SHA256_RE = re.compile(r"[0-9a-f]{64}")

# 正式统计标记的取值只能互相一致：正标记（=true 表示声明计入正式）与
# 负标记（=true 表示排除）/彼此之间不能同时为 true 或出现 true/false 冲突。
FORMAL_POSITIVE_MARKERS = ("included_in_formal_stats", "counts_as_formal", "counts_in_formal_stats")
FORMAL_NEGATIVE_MARKERS = ("non_formal", "synthetic_fixture", "is_synthetic", "synthetic_audio")

# #174 P2：严格限定录音 relative_path 的目录布局（split -> 允许的 (首段, 二级目录) 集合）。
# 只允许 datasets/audio_samples/README.md 约定的目录，禁止多夹一层 dev/answer-42 等目录。
#   eval_test（或 test）/human_recorded       正式集（只有真人录音）
#   dev|debug / human_recorded               调试集真人录音
#   dev|debug / tts_synthetic_non_eval       调试集合成语音（非正式）
AUDIO_PATH_LAYOUTS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "test": (("eval_test", "human_recorded"), ("test", "human_recorded")),
    "dev": (("dev", "human_recorded"), ("dev", "tts_synthetic_non_eval")),
    "debug": (("debug", "human_recorded"), ("debug", "tts_synthetic_non_eval")),
}
# 图片若另给 relative_path 别名，只允许既有的 <split目录>/raw_images_sender_only/<文件名>。
IMAGE_PATH_LAYOUTS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "test": (("eval_test", "raw_images_sender_only"), ("test", "raw_images_sender_only")),
    "dev": (("dev", "raw_images_sender_only"),),
    "debug": (("debug", "raw_images_sender_only"),),
}
FILENAME_ALIAS_FIELDS = ("filename", "raw_filename_sender_only", "relative_path")

# CSV 单元格类型还原：模板字段里的布尔 / 整数 / 嵌套 JSON 不能当字符串看。
CSV_BOOL_FIELDS = {
    "is_synthetic", "synthetic_audio", "synthetic_fixture", "non_formal",
    "included_in_formal_stats", "counts_as_formal", "counts_in_formal_stats",
    "abstention_expected", "qc_decodable", "qc_no_truncation", "qc_no_excess_silence",
    "qc_no_clipping", "qc_text_exact_match",
}
CSV_INT_FIELDS = {
    "turn_order", "width_px", "height_px", "file_size_bytes",
    "sample_rate_hz", "channels", "bit_depth", "duration_ms",
}
CSV_JSON_FIELDS = {"acceptable_variants", "numeric_tolerance", "key_terms_for_cer"}
# 严格布尔校验：清单里这些字段只能是 JSON true/false（CSV 由 _csv_cell 还原），
# 字符串 "true"/"false"/"yes"/"1" 等伪布尔一律报 E_INVALID_BOOLEAN。
STRICT_BOOL_FIELDS = tuple(sorted(CSV_BOOL_FIELDS))
# CSV 空串在这类可选字符串字段上表示 null（不是空字符串值）
CSV_NULLABLE_STRING_FIELDS = {"depends_on_question_id", "audio_id", "sha256"}
# 这些来源目录名出现在相对路径里，说明录音属于合成/调试素材，不属于正式集。
NON_FORMAL_PATH_MARKERS = ("tts_synthetic", "synthetic", "non_eval", "debug")

# 文件名敏感词（大小写不敏感的子串匹配）。可用 --banned-tokens 覆盖/扩展。
# 原则：答案数值、单位、型号、方位/有无判断词、读取/答案类字样都不该出现在文件名里。
DEFAULT_SENSITIVE_TOKENS: Tuple[str, ...] = (
    # 中文答案/单位/判断词
    "答案", "读数", "电压", "电流", "电阻", "功率", "毫伏", "毫安", "伏", "欧",
    "万用表", "示波器", "直流", "交流", "电源", "额定", "左", "右", "有电", "没有",
    # 英文/型号/读数
    "answer", "gold", "groundtruth", "ground_truth", "truth", "label", "reading",
    "volt", "voltage", "ampere", "current", "ohm", "resistance", "power",
    "stm32", "stm32f103", "ch02", "12.36", "0.05", "3.30",
    "left", "right", "positive", "negative", "millivolt", "milliampere",
)

CHECK_GROUPS: Dict[str, List[str]] = {
    "input_structure_valid": [
        "E_MISSING_FIELD", "E_INVALID_SPLIT", "E_DUPLICATE_IMAGE_ID",
        "E_DUPLICATE_QUESTION_ID", "E_DUPLICATE_AUDIO_ID", "E_BAD_ROW",
        "E_INVALID_BOOLEAN",
    ],
    "referential_integrity": ["E_UNKNOWN_IMAGE", "E_UNKNOWN_AUDIO"],
    "dev_test_source_group_disjoint": ["E_GROUP_OVERLAP"],
    "dev_test_image_id_disjoint": ["E_IMAGE_ID_CROSS_SPLIT"],
    "question_image_split_aligned": ["E_QUESTION_SPLIT_MISMATCH", "E_QUESTION_GROUP_MISMATCH"],
    "audio_question_split_aligned": ["E_AUDIO_SPLIT_MISMATCH"],
    "audio_not_shared_across_splits": ["E_AUDIO_SHARED_CROSS_SPLIT"],
    "question_audio_one_to_one": [
        "E_AUDIO_QUESTION_MISSING", "E_AUDIO_QUESTION_MISMATCH",
        "E_AUDIO_IMAGE_MISMATCH", "E_AUDIO_GROUP_MISMATCH",
        "E_AUDIO_UNREFERENCED", "E_AUDIO_SHARED_BY_MULTIPLE_QUESTIONS",
        "E_QUESTION_SHARED_BY_MULTIPLE_AUDIO", "E_AUDIO_SOURCE_CONFLICT",
    ],
    "audio_path_split_aligned": [
        "E_AUDIO_PATH_SPLIT_MISMATCH", "E_AUDIO_PATH_SOURCE_MISMATCH",
    ],
    "audio_path_layout_allowed": ["E_AUDIO_PATH_NOT_ALLOWED"],
    "image_path_layout_allowed": ["E_IMAGE_PATH_NOT_ALLOWED"],
    "audio_files_unique": [
        "E_AUDIO_FILE_DUPLICATE", "E_AUDIO_CONTENT_DUPLICATE",
        "E_AUDIO_SHA256_INVALID", "E_AUDIO_SHA256_MISMATCH",
    ],
    "dev_test_image_sha256_disjoint": [
        "E_IMAGE_SHA256_INVALID", "E_IMAGE_SHA256_CROSS_SPLIT",
    ],
    "filenames_safe_and_nonsemantic": [
        "E_FILENAME_UNSAFE_PATH", "E_FILENAME_SENSITIVE_TOKEN",
        "E_FILENAME_NOT_ALLOWLISTED",
        "E_FILENAME_ALIAS_CONFLICT",
        "E_FILENAME_ALIAS_INVALID_TYPE",
    ],
    "synthetic_not_in_formal": ["E_SYNTHETIC_IN_FORMAL"],
    "formal_marker_consistent": ["E_FORMAL_MARKER_CONFLICT"],
    "fixture_not_marked_formal": ["E_FIXTURE_MARKED_FORMAL"],
}


class InputProblem(Exception):
    """清单文件不可读/JSON 无法解析等致命输入问题（退出码 2）。"""


def _load_rows(path: str, role: str) -> Tuple[List[Dict[str, Any]], str]:
    """读取 JSONL / JSON 数组 / CSV（含只有表头的空白模板）；返回行列表与 sha256。"""
    p = Path(path)
    if not p.is_file():
        raise InputProblem(f"找不到 {role} 清单: {p}")
    raw = p.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputProblem(f"{role} 清单不是 UTF-8: {p} ({exc})") from exc

    rows: Any
    suffix = p.suffix.lower()
    if suffix == ".jsonl":
        rows = []
        for lineno, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputProblem(f"{p}:{lineno} JSON 解析失败: {exc}") from exc
            rows.append(obj)
    elif suffix == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise InputProblem(f"{p} JSON 解析失败: {exc}") from exc
        if isinstance(obj, list):
            rows = obj
        elif isinstance(obj, dict):
            keys_by_role = {
                "images": ("images", "rows", "items"),
                "questions": ("questions", "rows", "items"),
                "audio": ("audio", "audio_samples", "rows", "items"),
            }
            rows = None
            for key in keys_by_role[role]:
                if isinstance(obj.get(key), list):
                    rows = obj[key]
                    break
            if rows is None:
                raise InputProblem(
                    f"{p}: JSON 对象里没有找到 {role} 的行数组"
                    f"（可用键 {keys_by_role[role]}）"
                )
        else:
            raise InputProblem(f"{p}: 顶层必须是数组或带行数组的对象")
    elif suffix == ".csv":
        rows = _load_csv_rows(text, p, role)
    else:
        raise InputProblem(
            f"{p}: 只支持 .jsonl / .json / .csv，收到 {p.suffix or '无后缀'}"
        )

    if not isinstance(rows, list):
        raise InputProblem(f"{p}: 行数组类型错误")
    for i, obj in enumerate(rows):
        if not isinstance(obj, dict):
            raise InputProblem(f"{p}: 第 {i + 1} 个非空行不是 JSON 对象")
    return rows, digest


def _csv_cell(field: str, raw: str) -> Any:
    """把 CSV 字符串单元格还原成 JSON 模板里同类型值（bool/int/对象/null）。"""
    text = raw.strip()
    if text.lower() == "null":
        return None
    if text == "" and field in CSV_NULLABLE_STRING_FIELDS:
        return None
    if field in CSV_BOOL_FIELDS:
        if text == "":
            return None
        if text.lower() == "true":
            return True
        if text.lower() == "false":
            return False
        return raw  # 留原值，让校验把它判成非法布尔
    if field in CSV_INT_FIELDS:
        if text == "":
            return None
        try:
            return int(text)
        except ValueError:
            return raw
    if field in CSV_JSON_FIELDS:
        if text == "":
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return raw
    if field in ("sha256",) and text == "":
        return None
    return raw


def _load_csv_rows(text: str, p: Path, role: str) -> List[Dict[str, Any]]:
    """CSV 清单：首行表头，每行一个对象；无数据行（仅表头）= 空白模板。"""
    try:
        reader = csv.reader(io.StringIO(text))
        header_cells = next(reader)
    except StopIteration:
        raise InputProblem(f"{p}: CSV 为空（至少需要一行表头）") from None
    header = [h.strip() for h in header_cells]
    if not header or any(not h for h in header):
        raise InputProblem(f"{p}: CSV 表头存在空列名: {header_cells!r}")
    if len(set(header)) != len(header):
        raise InputProblem(f"{p}: CSV 表头存在重复列名")
    rows: List[Dict[str, Any]] = []
    for lineno, cells in enumerate(reader, 2):
        if not cells or all(c.strip() == "" for c in cells):
            continue
        if len(cells) > len(header):
            raise InputProblem(
                f"{p}:{lineno} CSV 有 {len(cells)} 列，多于表头的 {len(header)} 列"
            )
        padded = list(cells) + [""] * (len(header) - len(cells))
        rows.append({name: _csv_cell(name, cell) for name, cell in zip(header, padded)})
    return rows


def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalise_declared_path(value: str) -> str:
    """规范化清单里声明的录音路径，用于复用查重（不改写清单）。"""
    text = value.strip().replace("\\", "/")
    return posixpath.normpath(text).casefold()


def _declared_paths_same(a: str, b: str) -> bool:
    """判断两个规范化后的声明路径是否指向同一文件（相对/绝对、大小写归一）。

    - 完全相同 → 同一文件；
    - 任一边只有纯文件名（没有目录）→ 比较末段文件名（同目录/未知目录下同名）；
    - 两边都有目录 → 比较完整路径；若一个是绝对路径、一个是相对路径，
      允许用后缀包含（"/eval_test/.../X.wav" 以 "/"+相对路径 结尾）判定同一文件。
    """
    if a == b:
        return True
    a_has_dir = "/" in a
    b_has_dir = "/" in b
    if not a_has_dir or not b_has_dir:
        return a.rsplit("/", 1)[-1] == b.rsplit("/", 1)[-1]
    return a.endswith("/" + b) or b.endswith("/" + a)


def _declared_path_format_ok(filename: str, kind: Optional[str]) -> bool:
    """纯字符串格式检查（不接触磁盘）：判断声明路径是否允许拿去拼基准目录。"""
    if not isinstance(filename, str) or not filename or filename.strip() != filename:
        return False
    if kind == "relative_path":
        parts = filename.split("/")
        return not (
            "\\" in filename or ":" in filename or filename.startswith("/")
            or any(part in ("", "..", ".") for part in parts)
        )
    return not (
        "/" in filename or "\\" in filename or ".." in filename
        or ":" in filename
    )


def _formal_marker_conflict(row: Dict[str, Any]) -> Optional[str]:
    """返回正式统计标记之间的冲突说明（只检查已显式给出的严格布尔值）。"""
    pos = {
        k: row.get(k)
        for k in FORMAL_POSITIVE_MARKERS
        if isinstance(row.get(k), bool)
    }
    if True in pos.values() and False in pos.values():
        return f"正式统计正标记互相冲突: {pos!r}"
    if any(v is True for v in pos.values()):
        neg_true = [k for k in FORMAL_NEGATIVE_MARKERS if row.get(k) is True]
        if neg_true:
            return f"声明计入正式统计的标记与排除标记同时为 true: positive={pos!r}, negative_true={neg_true}"
    return None


def _normalise_rows(role: str, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """兼容本脚本规范字段与 Engineer 当前草模板（datasets/*.template.json）。

    - split: eval_test -> test；其余 dev/debug/test 不变（原值非法仍由校验报错）。
    - images: scene_group_id -> source_group_id；raw_filename_sender_only -> filename（basename）。
    - audio: relative_path -> filename（相对路径）。
    - questions: audio_source -> input_audio_source（统一来源字段名；两者都写时保留原值供冲突校验）。
    仅做别名转写，不改调用方传入的对象，也不写任何文件。
    """
    out: List[Dict[str, Any]] = []
    for row in rows:
        r = dict(row)
        raw_split = r.get("split")
        if isinstance(raw_split, str):
            r["split"] = normalise_split(raw_split)
        if role == "images":
            # #174 P2：在改写 filename 之前保存所有别名原值，稍后逐个校验（不能只看一个）。
            # #271 P2：同时保存非字符串原值，供类型校验拒绝 list/dict/int/float/bool。
            raw_alias_values = {
                k: r[k]
                for k in FILENAME_ALIAS_FIELDS
                if k in r and r[k] is not None
                and not (isinstance(r[k], str) and not r[k].strip())
            }
            r["_filename_aliases_raw"] = raw_alias_values
            r["_filename_aliases"] = {
                k: v for k, v in raw_alias_values.items() if isinstance(v, str)
            }
            if not _s(r.get("source_group_id")) and _s(r.get("scene_group_id")):
                r["source_group_id"] = r.get("scene_group_id")
            if not _s(r.get("filename")) and _s(r.get("raw_filename_sender_only")):
                r["filename"] = r.get("raw_filename_sender_only")
            r["_filename_kind"] = "basename"
        elif role == "audio":
            # #174 P2：保存所有别名原值；每个别名都校验，且彼此必须一致。
            # #271 P2：同时保存非字符串原值，供类型校验拒绝 list/dict/int/float/bool。
            raw_alias_values = {
                k: r[k]
                for k in FILENAME_ALIAS_FIELDS
                if k in r and r[k] is not None
                and not (isinstance(r[k], str) and not r[k].strip())
            }
            r["_filename_aliases_raw"] = raw_alias_values
            r["_filename_aliases"] = {
                k: v for k, v in raw_alias_values.items() if isinstance(v, str)
            }
            # relative_path 存在时以它为归属依据（即使同时给了 filename，也不能用纯文件名绕过路径校验）
            if _s(r.get("relative_path")):
                r["filename"] = r.get("relative_path")
                r["_filename_kind"] = "relative_path"
            else:
                r["_filename_kind"] = "basename"
        elif role == "questions":
            if not _s(r.get("input_audio_source")) and _s(r.get("audio_source")):
                r["input_audio_source"] = r.get("audio_source")
        out.append(r)
    return out


def _load_tokens(path: Optional[str]) -> List[str]:
    if path is None:
        return [t.lower() for t in DEFAULT_SENSITIVE_TOKENS]
    p = Path(path)
    if not p.is_file():
        raise InputProblem(f"找不到敏感词文件: {p}")
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputProblem(f"敏感词文件解析失败: {exc}") from exc
    if not isinstance(obj, list) or not all(isinstance(x, str) and x.strip() for x in obj):
        raise InputProblem("敏感词文件必须是 JSON 字符串数组")
    return [x.strip().lower() for x in obj]


def _where(role: str, index: int, row: Dict[str, Any]) -> str:
    rid = row.get("image_id") or row.get("question_id") or row.get("audio_id") or "?"
    return f"{role}[{index + 1}]({rid})"


def _synthetic_reasons(row: Dict[str, Any]) -> List[str]:
    """数据集来源层面的合成标记；注意 synthetic_fixture 只是夹具容器标记，不等同于样本来源。"""
    reasons: List[str] = []
    if row.get("is_synthetic") is True:
        reasons.append("is_synthetic=true")
    if row.get("synthetic_audio") is True:
        reasons.append("synthetic_audio=true")
    for key in ("source", "input_audio_source", "audio_source"):
        val = row.get(key)
        if isinstance(val, str) and is_synthetic_source(val):
            reasons.append(f"{key}={val}")
    return reasons


def validate(
    images: Sequence[Dict[str, Any]],
    questions: Sequence[Dict[str, Any]],
    audio: Sequence[Dict[str, Any]],
    *,
    sensitive_tokens: Optional[Sequence[str]] = None,
    audio_base_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """执行全部校验并返回报告字典（纯函数，可被 selftest 直接调用）。

    audio_base_dir 仅供录音磁盘哈希查重使用：给出时把 relative_path / filename
    相对它解析，文件真实存在则读取字节算 SHA256（不存在的夹具文件不参与）。
    不传时只使用清单里显式给出的 sha256（纯内存校验）。
    """
    tokens = [t.lower() for t in (sensitive_tokens or DEFAULT_SENSITIVE_TOKENS)]
    images = _normalise_rows("images", images)
    questions = _normalise_rows("questions", questions)
    audio = _normalise_rows("audio", audio)
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    def err(code: str, where: str, detail: str) -> None:
        errors.append({"code": code, "where": where, "detail": detail})

    def warn(code: str, where: str, detail: str) -> None:
        warnings.append({"code": code, "where": where, "detail": detail})

    # ---- 通用：合成样本不得标为正式统计；夹具不得自标正式 ----
    for role, rows in (("images", images), ("questions", questions), ("audio", audio)):
        for i, row in enumerate(rows):
            where = _where(role, i, row)
            # #174 P1：严格布尔校验，拒绝字符串伪布尔（"true"/"false" 等）。
            for bool_field in STRICT_BOOL_FIELDS:
                if bool_field in row and row.get(bool_field) is not None and not isinstance(row.get(bool_field), bool):
                    err(
                        "E_INVALID_BOOLEAN",
                        where,
                        f"{bool_field} 必须是 JSON 布尔 true/false（或缺失/null），收到 {row.get(bool_field)!r}；"
                        "不接受字符串伪布尔",
                    )
            conflict = _formal_marker_conflict(row)
            if conflict:
                err("E_FORMAL_MARKER_CONFLICT", where, conflict)
            split = _s(row.get("split"))
            reasons = _synthetic_reasons(row)
            marked_formal = (
                row.get("included_in_formal_stats") is True
                or row.get("counts_as_formal") is True
                or row.get("counts_in_formal_stats") is True
            )
            if reasons and (split in FORMAL_SPLITS or marked_formal):
                err(
                    "E_SYNTHETIC_IN_FORMAL",
                    where,
                    f"合成来源 {reasons} 出现在 split={split!r} 或自标正式统计；"
                    "正式测试集/正式统计只能用真人来源；合成只可留在 dev 调试或夹具并显式排除",
                )
            elif reasons and split == "dev":
                warn(
                    "W_SYNTHETIC_IN_DEV",
                    where,
                    f"合成来源 {reasons} 位于 dev 调试集：允许用于调试，但不得计入正式统计（非正式）",
                )
            if row.get("synthetic_fixture") is True and marked_formal:
                err(
                    "E_FIXTURE_MARKED_FORMAL",
                    where,
                    "synthetic_fixture 行不能 included_in_formal_stats=true / counts_as_formal=true",
                )

    # ---- 文件名：路径安全 + 敏感词 + 所有别名一致性 ----
    filenames_checked = 0
    filename_sensitive_hits: List[Dict[str, Any]] = []
    filename_not_allowlisted_hits: List[Dict[str, Any]] = []
    filename_alias_invalid_type_hits: List[Dict[str, Any]] = []
    filename_alias_conflict_count = 0
    for role, rows in (("images", images), ("audio", audio)):
        for i, row in enumerate(rows):
            where = _where(role, i, row)
            # #271 P2：用包含非字符串原值的快照审计所有别名类型；list/dict/int/float/bool 一律报错。
            alias_raw = row.get("_filename_aliases_raw")
            if not isinstance(alias_raw, dict):
                alias_raw = {
                    k: row[k]
                    for k in FILENAME_ALIAS_FIELDS
                    if k in row and row[k] is not None
                    and not (isinstance(row[k], str) and not row[k].strip())
                }
            entries: List[Tuple[str, str, str]] = []
            invalid_alias_type = False
            for field, val in alias_raw.items():
                if not isinstance(val, str):
                    invalid_alias_type = True
                    filename_alias_invalid_type_hits.append(
                        {"where": where, "role": role, "field": field,
                         "type": type(val).__name__, "value": repr(val)}
                    )
                    err(
                        "E_FILENAME_ALIAS_INVALID_TYPE",
                        where,
                        f"{role}.{field} 文件别名必须是非空字符串或 null，收到 "
                        f"{type(val).__name__}: {val!r}；不接受 list/dict/int/float/bool",
                    )
                    continue
                if not val.strip():
                    continue
                kind = "relative_path" if field == "relative_path" else "basename"
                entries.append((field, val, kind))
            if not entries and not invalid_alias_type:
                # 缺字段在结构检查阶段统一报，这里跳过
                continue
            filenames_checked += 1
            alias_leaves = set()
            for field, filename, kind in entries:
                is_path = kind == "relative_path"
                if is_path:
                    parts = filename.split("/")
                    unsafe = (
                        "\\" in filename or ":" in filename or filename.startswith("/")
                        or any(part in ("", "..", ".") for part in parts)
                        or filename.strip() != filename
                    )
                    leaf = parts[-1] if parts else filename
                    # 敏感词检查整条路径，防止 answer-42 之类的含答案子目录
                    sensitive_subject = filename.casefold()
                else:
                    unsafe = (
                        "/" in filename or "\\" in filename or ".." in filename
                        or ":" in filename or filename.strip() != filename
                    )
                    leaf = filename
                    sensitive_subject = filename.casefold()
                if unsafe:
                    err(
                        "E_FILENAME_UNSAFE_PATH",
                        where,
                        (
                            f"{field} 必须是相对路径且不能含反斜杠、盘符、..、空段或首尾空格: "
                            if is_path
                            else f"{field} 必须是同一层级的纯文件名（不能含路径分隔符、..、盘符或首尾空格）: "
                        ) + repr(filename),
                    )
                hits = sorted({t for t in tokens if t and t in sensitive_subject})
                if hits:
                    filename_sensitive_hits.append(
                        {"where": where, "field": field, "filename": filename, "hits": hits}
                    )
                    err(
                        "E_FILENAME_SENSITIVE_TOKEN",
                        where,
                        f"{field} 含敏感词 {hits}: {filename!r}；请改用无语义编号（如 IMG-LAB-01.jpg）",
                    )
                suffix = os.path.splitext(leaf)[1].lower()
                stem = leaf[: -len(suffix)] if suffix else leaf
                if role == "images":
                    pattern, allowed_ext, example = IMAGE_FILENAME_RE, IMAGE_EXTENSIONS, "IMG-LAB-01.jpg / DEV-IMG-LAB-01.jpg"
                else:
                    pattern, allowed_ext, example = AUDIO_FILENAME_RE, AUDIO_EXTENSIONS, "AUD-EVAL-001.wav / AUD-DEV-001.wav / AUD-DEV-SYN-001.wav"
                if not (pattern.fullmatch(stem) and suffix in allowed_ext):
                    filename_not_allowlisted_hits.append(
                        {"where": where, "field": field, "filename": filename, "role": role}
                    )
                    err(
                        "E_FILENAME_NOT_ALLOWLISTED",
                        where,
                        f"{role}.{field} 文件名不在无语义编号白名单内: {leaf!r}；"
                        f"只允许 {pattern.pattern} + {list(allowed_ext)}（如 {example}）。"
                        "带读数/单位/结论/型号/中文说明/ON-OFF 等自造代码的文件名一律不通过",
                    )
                alias_leaves.add(leaf.casefold())
            if len(alias_leaves) > 1:
                filename_alias_conflict_count += 1
                err(
                    "E_FILENAME_ALIAS_CONFLICT",
                    where,
                    f"同一行的文件名别名彼此冲突（末段文件名不一致）: "
                    f"{ {k: v for k, v in alias_raw.items()}!r}；请改成同一个无语义编号",
                )

    # ---- images 结构/重复/分组 ----
    image_splits_by_id: Dict[str, set] = defaultdict(set)
    image_first: Dict[str, Dict[str, Any]] = {}
    group_splits: Dict[str, set] = defaultdict(set)
    image_sha256_checked = 0
    image_sha256_splits: Dict[str, set] = defaultdict(set)
    image_sha256_ids: Dict[str, List[str]] = defaultdict(list)
    per_image_rows = 0
    for i, row in enumerate(images):
        where = _where("images", i, row)
        missing = [k for k in ("image_id", "filename", "split", "source_group_id") if not _s(row.get(k))]
        if missing:
            err("E_MISSING_FIELD", where, f"images 缺少必填字段或为空: {missing}")
            continue
        iid, split, group = _s(row["image_id"]), _s(row["split"]), _s(row["source_group_id"])
        if split not in ALLOWED_SPLITS:
            err("E_INVALID_SPLIT", where, f"split 只能是 {ALLOWED_SPLITS} 之一，收到 {split!r}")
            continue
        per_image_rows += 1
        # #174 P2：图片若另给 relative_path 别名，也只允许标准目录结构。
        rel_alias = _s(row.get("relative_path"))
        if rel_alias:
            parts = rel_alias.split("/")
            if tuple(parts[:-1]) not in IMAGE_PATH_LAYOUTS.get(split, ()):
                err(
                    "E_IMAGE_PATH_NOT_ALLOWED",
                    where,
                    f"images.relative_path={rel_alias!r} 不在 split={split!r} 的允许目录布局内；"
                    f"只允许 {sorted(IMAGE_PATH_LAYOUTS.get(split, ()))}",
                )
        image_splits_by_id[iid].add(split)
        group_splits[group].add(split)
        if iid in image_first:
            err("E_DUPLICATE_IMAGE_ID", where, f"image_id 重复: {iid}")
        else:
            image_first[iid] = row
        raw_sha = row.get("sha256")
        if raw_sha is None or (isinstance(raw_sha, str) and not raw_sha.strip()):
            continue
        if not isinstance(raw_sha, str) or not SHA256_RE.fullmatch(raw_sha.strip().lower()):
            err(
                "E_IMAGE_SHA256_INVALID",
                where,
                f"sha256 必须是 64 位十六进制字符串或 null，收到 {raw_sha!r}",
            )
            continue
        sha = raw_sha.strip().lower()
        image_sha256_checked += 1
        image_sha256_splits[sha].add(split)
        if iid not in image_sha256_ids[sha]:
            image_sha256_ids[sha].append(iid)
    for iid, splits in sorted(image_splits_by_id.items()):
        if "dev" in splits and "test" in splits:
            err(
                "E_IMAGE_ID_CROSS_SPLIT",
                f"images({iid})",
                f"同一 image_id 同时出现在 dev 与 test: {sorted(splits)}",
            )
    for group, splits in sorted(group_splits.items()):
        if "dev" in splits and "test" in splits:
            err(
                "E_GROUP_OVERLAP",
                f"source_group_id={group}",
                f"同源场景组同时出现在 dev 与 test: {sorted(splits)}；同图裁剪/近重复图/关联题不得跨集",
            )

    for sha, splits in sorted(image_sha256_splits.items()):
        if "dev" in splits and "test" in splits:
            err(
                "E_IMAGE_SHA256_CROSS_SPLIT",
                f"images(sha256={sha[:12]}…)",
                f"同一图片文件 SHA256 同时出现在 dev 与 test: image_ids={sorted(image_sha256_ids[sha])}, "
                f"splits={sorted(splits)}；同一原图/完全重复图严禁跨集",
            )

    image_split_by_id = {iid: _s(row.get("split")) for iid, row in image_first.items()}

    # ---- audio 结构/重复 ----
    audio_first: Dict[str, Dict[str, Any]] = {}
    audio_where: Dict[str, str] = {}
    audio_splits_by_id: Dict[str, set] = defaultdict(set)
    audio_synthetic: Dict[str, bool] = {}
    audio_source_by_id: Dict[str, Optional[str]] = {}
    audio_identity_entries: List[Dict[str, Any]] = []
    audio_content_index: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    audio_sha256_checked = 0
    audio_disk_files_hashed = 0
    audio_disk_files_skipped_unsafe_path = 0
    audio_disk_files_skipped_outside_root = 0
    audio_disk_candidates: List[Dict[str, Any]] = []
    audio_base = Path(audio_base_dir) if audio_base_dir is not None else None
    for i, row in enumerate(audio):
        where = _where("audio", i, row)
        missing = [k for k in ("audio_id", "filename", "split") if not _s(row.get(k))]
        if missing:
            err("E_MISSING_FIELD", where, f"audio 缺少必填字段或为空: {missing}")
            continue
        aid, split = _s(row["audio_id"]), _s(row["split"])
        if split not in ALLOWED_SPLITS:
            err("E_INVALID_SPLIT", where, f"split 只能是 {ALLOWED_SPLITS} 之一，收到 {split!r}")
            continue
        audio_splits_by_id[aid].add(split)
        audio_synthetic[aid] = bool(_synthetic_reasons(row))
        declared_filename = _s(row.get("filename"))
        audio_identity_entries.append({
            "idx": i,
            "audio_id": aid,
            "where": where,
            "value": declared_filename,
            "norm": _normalise_declared_path(declared_filename),
        })
        # #174 P1：录音 sha256 可来自清单，也可来自磁盘真实文件；两者都查重。
        raw_audio_sha = row.get("sha256")
        audio_declared_sha: Optional[str] = None
        if raw_audio_sha is not None and not (isinstance(raw_audio_sha, str) and not raw_audio_sha.strip()):
            if not isinstance(raw_audio_sha, str) or not SHA256_RE.fullmatch(raw_audio_sha.strip().lower()):
                err(
                    "E_AUDIO_SHA256_INVALID",
                    where,
                    f"audio({aid}).sha256 必须是 64 位十六进制字符串或 null，收到 {raw_audio_sha!r}",
                )
            else:
                audio_declared_sha = raw_audio_sha.strip().lower()
                audio_sha256_checked += 1
                audio_content_index[audio_declared_sha].append(
                    {"idx": i, "audio_id": aid, "where": where, "source": "manifest_sha256"}
                )
        # #271 P2：这里只登记候选；必须先完成整条路径的格式/布局/别名校验，
        # 并确认解析后仍在基准根目录内，才允许在循环后读取磁盘文件算哈希。
        audio_disk_candidates.append({
            "idx": i,
            "audio_id": aid,
            "where": where,
            "declared_filename": declared_filename,
            "kind": row.get("_filename_kind"),
            "declared_sha": audio_declared_sha,
        })
        if aid in audio_first:
            err("E_DUPLICATE_AUDIO_ID", where, f"audio_id 重复: {aid}")
        else:
            audio_first[aid] = row
            audio_where[aid] = f"audio({aid})"
        # 双向一对一：audio 行必须显式写它属于哪一道题
        if not _s(row.get("question_id")):
            err(
                "E_AUDIO_QUESTION_MISSING",
                where,
                f"audio({aid}) 必须显式写 question_id（题目↔录音一对一，双向回指）；未挂题录音不得留在清单里",
            )
        asrc, aconf, ainv = manifest_audio_source(row)
        audio_source_by_id[aid] = asrc
        if aconf:
            err(
                "E_AUDIO_SOURCE_CONFLICT",
                where,
                f"audio({aid}) 的 source / audio_source / input_audio_source 相互冲突: "
                f"{ {k: row.get(k) for k in ('source', 'audio_source', 'input_audio_source') if row.get(k) is not None}!r}",
            )
        elif ainv:
            err(
                "E_AUDIO_SOURCE_CONFLICT",
                where,
                f"audio({aid}) 的 source/audio_source 必须是字符串（或 null），收到 {row.get('source')!r}",
            )
        # relative_path 的归属：首段目录必须与 split 一致；调试/合成目录不能挂到正式集
        if row.get("_filename_kind") == "relative_path":
            parts = _s(row["filename"]).split("/")
            first_dir = parts[0]
            if SPLIT_ALIASES.get(first_dir) != split:
                err(
                    "E_AUDIO_PATH_SPLIT_MISMATCH",
                    where,
                    f"audio({aid}).relative_path={row.get('filename')!r} 首段目录 {first_dir!r} "
                    f"归属 {SPLIT_ALIASES.get(first_dir, '未知')!r}，与 split={split!r} 不一致",
                )
            lower_dirs = [p.lower() for p in parts[1:-1]]
            # #174 P2：目录布局白名单，禁止多夹一层 dev/、answer-42 等越界或含答案子目录。
            dirs_tuple = tuple(parts[:-1])
            allowed_layouts = AUDIO_PATH_LAYOUTS.get(split, ())
            if dirs_tuple not in allowed_layouts:
                err(
                    "E_AUDIO_PATH_NOT_ALLOWED",
                    where,
                    f"audio({aid}).relative_path={row.get('filename')!r} 的目录 {list(dirs_tuple)!r} "
                    f"不在 split={split!r} 的允许布局 {list(allowed_layouts)} 内"
                    "（禁止夹带 dev/answer 等越界或含答案子目录）",
                )
            synthetic_dir = any(
                marker in d for d in lower_dirs for marker in NON_FORMAL_PATH_MARKERS
            )
            human_dir = any(d == "human_recorded" for d in lower_dirs)
            if synthetic_dir and split == "test":
                err(
                    "E_AUDIO_PATH_SOURCE_MISMATCH",
                    where,
                    f"audio({aid}) 标为正式集 test，但相对路径位于调试/合成目录: {row.get('filename')!r}",
                )
            if synthetic_dir and asrc == "human_recorded":
                err(
                    "E_AUDIO_PATH_SOURCE_MISMATCH",
                    where,
                    f"audio({aid}) 声明 source=human_recorded，但路径目录是调试/合成目录: {row.get('filename')!r}",
                )
            if human_dir and asrc is not None and is_synthetic_source(asrc):
                err(
                    "E_AUDIO_PATH_SOURCE_MISMATCH",
                    where,
                    f"audio({aid}) 声明合成来源 {asrc!r}，但路径目录是 human_recorded: {row.get('filename')!r}",
                )

    # ---- #271 P2：只对路径完全合法且未越界的候选读取磁盘哈希；非法/越界一律不读盘 ----
    if audio_base is not None:
        path_blocking_codes = {
            "E_FILENAME_UNSAFE_PATH", "E_FILENAME_SENSITIVE_TOKEN",
            "E_FILENAME_NOT_ALLOWLISTED", "E_FILENAME_ALIAS_CONFLICT",
            "E_FILENAME_ALIAS_INVALID_TYPE",
            "E_AUDIO_PATH_SPLIT_MISMATCH", "E_AUDIO_PATH_SOURCE_MISMATCH",
            "E_AUDIO_PATH_NOT_ALLOWED",
        }
        blocked_wheres = {e["where"] for e in errors if e["code"] in path_blocking_codes}
        try:
            base_resolved = audio_base.resolve(strict=False)
        except OSError:
            base_resolved = audio_base
        for cand in audio_disk_candidates:
            # 1) 先看格式/布局/别名等全部路径校验是否已经放行（前面完成的错误）。
            if cand["where"] in blocked_wheres:
                audio_disk_files_skipped_unsafe_path += 1
                continue
            declared = cand["declared_filename"]
            kind = cand.get("kind")
            # 2) 防御性纯格式复核：不通过绝不拼接/不 resolve/不 is_file/不 open。
            if not _declared_path_format_ok(declared, kind):
                audio_disk_files_skipped_unsafe_path += 1
                continue
            candidate_path = Path(declared)
            if candidate_path.is_absolute():
                audio_disk_files_skipped_unsafe_path += 1
                continue
            candidate_path = audio_base / candidate_path
            try:
                resolved_candidate = candidate_path.resolve(strict=False)
            except OSError as exc:
                err("E_AUDIO_PATH_UNREADABLE", cand["where"], f"无法解析录音路径: {declared!r} ({exc})")
                continue
            # 3) 根目录边界：解析后（含符号链接）必须仍在基准目录内，否则绝不读盘。
            try:
                inside_root = resolved_candidate.is_relative_to(base_resolved)
            except ValueError:
                inside_root = False
            if not inside_root:
                err("E_AUDIO_PATH_ESCAPE", cand["where"], f"Outside audio root: {declared!r}")
                audio_disk_files_skipped_outside_root += 1
                continue
            try:
                if not resolved_candidate.is_file():
                    continue
                file_hash = hashlib.sha256()
                with resolved_candidate.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        file_hash.update(chunk)
                disk_digest = file_hash.hexdigest()
                audio_disk_files_hashed += 1
                audio_content_index[disk_digest].append(
                    {"idx": cand["idx"], "audio_id": cand["audio_id"],
                     "where": cand["where"], "source": "disk_sha256"}
                )
                if cand.get("declared_sha") is not None and disk_digest != cand["declared_sha"]:
                    err(
                        "E_AUDIO_SHA256_MISMATCH",
                        cand["where"],
                        f"audio({cand['audio_id']}).sha256={cand['declared_sha']} 与磁盘文件实际 "
                        f"sha256={disk_digest} 不一致: {declared!r}",
                    )
            except OSError as exc:
                warn("W_AUDIO_HASH_UNREADABLE", cand["where"],
                     f"无法读取录音文件计算哈希: {declared!r} ({exc})")

    # ---- #174 P1：不同 audio_id 不得复用同一录音文件（规范化路径查重） ----
    audio_path_groups: List[List[Dict[str, Any]]] = []
    for entry in audio_identity_entries:
        placed = False
        for group in audio_path_groups:
            same = False
            for old in group:
                if (
                    old["norm"] == entry["norm"]
                    or _declared_paths_same(old["norm"], entry["norm"])
                ):
                    same = True
                    break
            if same:
                group.append(entry)
                placed = True
                break
        if not placed:
            audio_path_groups.append([entry])
    for group in audio_path_groups:
        if len(group) > 1:
            ids = sorted({e["audio_id"] for e in group})
            values = sorted({e["value"] for e in group})
            err(
                "E_AUDIO_FILE_DUPLICATE",
                group[0]["where"],
                f"多个 audio_id 指向同一录音文件（规范化路径后重复）: audio_ids={ids}, paths={values}；"
                "一条真实录音只能对应一个 audio_id/一道题，禁止复制或改名复用",
            )

    # ---- #174 P1：内容哈希查重（清单 sha256 或磁盘真实文件哈希） ----
    for digest, occurrences in sorted(audio_content_index.items()):
        unique_occurrences = {occ["idx"]: occ for occ in occurrences}
        if len(unique_occurrences) > 1:
            ids = sorted({occ["audio_id"] for occ in unique_occurrences.values()})
            sources = sorted({occ["source"] for occ in unique_occurrences.values()})
            err(
                "E_AUDIO_CONTENT_DUPLICATE",
                next(iter(unique_occurrences.values()))["where"],
                f"多个 audio_id 指向相同内容的录音（sha256={digest[:16]}…）: audio_ids={ids}, "
                f"hash_sources={sources}；不同编号不能指向同一真实录音文件或同一份拷贝",
            )

    # ---- questions 结构、引用、切分一致性、音频共用 ----
    q_seen: set = set()
    q_count = 0
    question_first: Dict[str, Dict[str, Any]] = {}
    audio_used_splits: Dict[str, set] = defaultdict(set)
    audio_used_by: Dict[str, List[str]] = defaultdict(list)
    for i, row in enumerate(questions):
        where = _where("questions", i, row)
        missing = [k for k in ("question_id", "image_id", "split") if not _s(row.get(k))]
        if missing:
            err("E_MISSING_FIELD", where, f"questions 缺少必填字段或为空: {missing}")
            continue
        qid, iid, split = _s(row["question_id"]), _s(row["image_id"]), _s(row["split"])
        if split not in ALLOWED_SPLITS:
            err("E_INVALID_SPLIT", where, f"split 只能是 {ALLOWED_SPLITS} 之一，收到 {split!r}")
            continue
        q_count += 1
        if qid in q_seen:
            err("E_DUPLICATE_QUESTION_ID", where, f"question_id 重复: {qid}")
        else:
            question_first[qid] = row
        q_seen.add(qid)

        img_split = image_split_by_id.get(iid)
        if img_split is None:
            err("E_UNKNOWN_IMAGE", where, f"question 引用了不存在的 image_id: {iid}")
        elif img_split != split:
            err(
                "E_QUESTION_SPLIT_MISMATCH",
                where,
                f"question.split={split!r} 与 image({iid}).split={img_split!r} 不一致",
            )
        if _s(row.get("scene_group_id")):
            img_group = _s(image_first.get(iid, {}).get("source_group_id"))
            if img_group and _s(row.get("scene_group_id")) != img_group:
                err(
                    "E_QUESTION_GROUP_MISMATCH",
                    where,
                    f"question.scene_group_id={row.get('scene_group_id')!r} 与 image({iid}) 的 source_group_id={img_group!r} 不一致",
                )

        qsrc, qconf, qinv = canonical_audio_source(row)
        if qconf:
            err(
                "E_AUDIO_SOURCE_CONFLICT",
                where,
                f"question({qid}) 的 audio_source 与 input_audio_source 相互冲突: "
                f"{ {k: row.get(k) for k in ('audio_source', 'input_audio_source') if row.get(k) is not None}!r}",
            )
        elif qinv:
            err(
                "E_AUDIO_SOURCE_CONFLICT",
                where,
                f"question({qid}).audio_source 必须是字符串或 null，收到 {row.get('audio_source')!r}",
            )
        aid = _s(row.get("audio_id"))
        if aid:
            arow = audio_first.get(aid)
            if arow is None:
                err("E_UNKNOWN_AUDIO", where, f"question 引用了不存在的 audio_id: {aid}")
            else:
                asplit = _s(arow.get("split"))
                if asplit != split:
                    err(
                        "E_AUDIO_SPLIT_MISMATCH",
                        where,
                        f"question.split={split!r} 与其 audio({aid}).split={asplit!r} 不一致",
                    )
                # 双向关联：录音行声明的 question_id 必须回指当前题
                aqid = _s(arow.get("question_id"))
                if aqid and aqid != qid:
                    err(
                        "E_AUDIO_QUESTION_MISMATCH",
                        where,
                        f"question({qid}).audio_id={aid!r}，但 audio({aid}).question_id={aqid!r}（录音挂错题）",
                    )
                aimg = _s(arow.get("image_id"))
                if aimg and aimg != iid:
                    err(
                        "E_AUDIO_IMAGE_MISMATCH",
                        where,
                        f"question({qid}).image_id={iid!r}，但 audio({aid}).image_id={aimg!r}",
                    )
                qgrp = _s(row.get("scene_group_id")) or _s(
                    image_first.get(iid, {}).get("source_group_id")
                )
                agrp = _s(arow.get("scene_group_id"))
                if agrp and qgrp and agrp != qgrp:
                    err(
                        "E_AUDIO_GROUP_MISMATCH",
                        where,
                        f"audio({aid}).scene_group_id={agrp!r} 与 question({qid}) 的场景组={qgrp!r} 不一致",
                    )
                asrc = audio_source_by_id.get(aid)
                if qsrc == "none_yet":
                    err(
                        "E_AUDIO_SOURCE_CONFLICT",
                        where,
                        f"question({qid}) 已挂 audio_id={aid!r}，但 audio_source=none_yet",
                    )
                elif qsrc and asrc and qsrc != asrc:
                    err(
                        "E_AUDIO_SOURCE_CONFLICT",
                        where,
                        f"question({qid}).audio_source={qsrc!r} 与 audio({aid}).source={asrc!r} 不一致",
                    )
                audio_used_splits[aid].add(split)
                if qid not in audio_used_by[aid]:
                    audio_used_by[aid].append(qid)
        else:
            if split in ("dev", "test"):
                warn("W_QUESTION_WITHOUT_AUDIO", where, "dev/test 题目尚未挂 audio_id（可能待录）")
            if qsrc and qsrc != "none_yet":
                err(
                    "E_AUDIO_SOURCE_CONFLICT",
                    where,
                    f"question({qid}) 没有 audio_id，却声明 audio_source={qsrc!r}",
                )

    for aid, splits in sorted(audio_used_splits.items()):
        if "dev" in splits and "test" in splits:
            err(
                "E_AUDIO_SHARED_CROSS_SPLIT",
                f"audio_id={aid}",
                f"同一 audio_id 被 dev 与 test 题目共用（使用题: {audio_used_by[aid]}）",
            )
        # 仅 dev/test 交集报错；dev/debug 共用不单独报。

    # ---- 题目↔录音严格一对一：同集共用、孤儿录音、多头认领都要报错 ----
    for aid, users in sorted(audio_used_by.items()):
        if len(users) > 1:
            err(
                "E_AUDIO_SHARED_BY_MULTIPLE_QUESTIONS",
                f"audio_id={aid}",
                f"同一 audio_id 被多道题共用（1:1 禁止；使用题: {users}）",
            )
    audio_claims_by_question: Dict[str, List[str]] = defaultdict(list)
    for aid, arow in audio_first.items():
        aqid = _s(arow.get("question_id"))
        if aqid:
            qrow = question_first.get(aqid)
            if qrow is None:
                err(
                    "E_AUDIO_QUESTION_MISMATCH",
                    audio_where.get(aid, f"audio({aid})"),
                    f"audio({aid}).question_id={aqid!r} 找不到对应题目",
                )
            elif _s(qrow.get("audio_id")) != aid:
                err(
                    "E_AUDIO_QUESTION_MISMATCH",
                    audio_where.get(aid, f"audio({aid})"),
                    f"audio({aid}).question_id={aqid!r} 声称属于该题，但该题 audio_id="
                    f"{_s(qrow.get('audio_id'))!r} 不是本录音（题目↔录音双向回指不一致）",
                )
            audio_claims_by_question[aqid].append(aid)
        if not audio_used_by.get(aid):
            err(
                "E_AUDIO_UNREFERENCED",
                audio_where.get(aid, f"audio({aid})"),
                f"audio({aid}) 没有被任何题目通过 audio_id 引用（孤儿录音）",
            )
    for qid, aids in sorted(audio_claims_by_question.items()):
        if len(aids) > 1:
            err(
                "E_QUESTION_SHARED_BY_MULTIPLE_AUDIO",
                f"questions({qid})",
                f"同一道题被多条录音声明归属（1:1 禁止）: {sorted(aids)}",
            )

    for role, rows in (("images", images), ("questions", questions), ("audio", audio)):
        if len(rows) == 0:
            warn(
                "W_EMPTY_MANIFEST",
                role,
                "清单 0 行：仅表示真实覆盖量为 0（空白模板），不能把校验通过当成数据齐全或已验收",
            )

    # ---- 状态汇总 ----
    split_counts = Counter()
    for role, rows in (("images", images), ("questions", questions), ("audio", audio)):
        for row in rows:
            sp = _s(row.get("split"))
            if sp in ALLOWED_SPLITS:
                split_counts[(role, sp)] += 1

    code_counts = Counter(e["code"] for e in errors)
    checks = {
        check: {
            "ok": sum(code_counts.get(code, 0) for code in codes) == 0,
            "violations": sum(code_counts.get(code, 0) for code in codes),
            "codes": codes,
        }
        for check, codes in CHECK_GROUPS.items()
    }

    any_fixture = any(
        row.get("synthetic_fixture") is True
        for rows in (images, questions, audio)
        for row in rows
    )
    any_non_formal = any(
        row.get("non_formal") is True
        for rows in (images, questions, audio)
        for row in rows
    )
    dev_groups = sorted(g for g, sp in group_splits.items() if "dev" in sp)
    test_groups = sorted(g for g, sp in group_splits.items() if "test" in sp)
    intersection = sorted(set(dev_groups) & set(test_groups))

    stats: Dict[str, Any] = {
        "images_total": len(images),
        "questions_total": len(questions),
        "audio_total": len(audio),
        "images_structurally_valid": per_image_rows,
        "questions_structurally_valid": q_count,
        "splits": {
            role: {sp: split_counts.get((role, sp), 0) for sp in ALLOWED_SPLITS}
            for role in ("images", "questions", "audio")
        },
        "source_groups": {
            "dev": dev_groups,
            "test": test_groups,
            "dev_test_intersection": intersection,
        },
        "filenames_checked": filenames_checked,
        "filename_sensitive_hits": filename_sensitive_hits,
        "filename_not_allowlisted_hits": filename_not_allowlisted_hits,
        "filename_alias_conflict_count": filename_alias_conflict_count,
        "filename_alias_invalid_type_count": len(filename_alias_invalid_type_hits),
        "filename_alias_invalid_type_hits": filename_alias_invalid_type_hits,
        "audio_paths_checked": len(audio_identity_entries),
        "audio_file_duplicate_count": sum(
            1 for e in errors if e["code"] == "E_AUDIO_FILE_DUPLICATE"
        ),
        "audio_sha256_checked": audio_sha256_checked,
        "audio_disk_files_hashed": audio_disk_files_hashed,
        "audio_disk_files_skipped_unsafe_path": audio_disk_files_skipped_unsafe_path,
        "audio_disk_files_skipped_outside_root": audio_disk_files_skipped_outside_root,
        "audio_content_duplicate_count": sum(
            1 for e in errors if e["code"] == "E_AUDIO_CONTENT_DUPLICATE"
        ),
        "invalid_boolean_count": sum(
            1 for e in errors if e["code"] == "E_INVALID_BOOLEAN"
        ),
        "formal_marker_conflict_count": sum(
            1 for e in errors if e["code"] == "E_FORMAL_MARKER_CONFLICT"
        ),
        "image_sha256_checked": image_sha256_checked,
        "image_sha256_cross_split_n": sum(
            1 for e in errors if e["code"] == "E_IMAGE_SHA256_CROSS_SPLIT"
        ),
        "audios_referenced_by_questions": len(audio_used_by),
        "synthetic_rows_in_formal": sum(
            1 for e in errors if e["code"] == "E_SYNTHETIC_IN_FORMAL"
        ),
        "synthetic_rows_in_dev_warned": sum(
            1 for w in warnings if w["code"] == "W_SYNTHETIC_IN_DEV"
        ),
        "fixture_rows_marked_formal": sum(
            1 for e in errors if e["code"] == "E_FIXTURE_MARKED_FORMAL"
        ),
    }

    report: Dict[str, Any] = {
        "report_schema": REPORT_SCHEMA,
        "generated_by": "benchmark/validate_data.py",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "synthetic_fixture": bool(any_fixture),
        "non_formal": bool(any_fixture or any_non_formal),
        "notice": (
            "输入带 synthetic_fixture 标记：本报告仅证明夹具上的校验逻辑，不是正式数据验收结论，也不是实验统计。"
            if any_fixture
            else "离线清单校验报告；统计口径与规则暂定，待团队确认；本报告不是实验统计。"
        ),
        "metric_status": "暂定，待团队确认",
        "ok": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
        "stats": stats,
        "rules": {
            "allowed_splits": list(ALLOWED_SPLITS),
            "split_aliases_accepted": dict(SPLIT_ALIASES),
            "formal_splits_checked_for_synthetic": list(FORMAL_SPLITS),
            "synthetic_sources": sorted(SYNTHETIC_SOURCES),
            "filename_tokens_checked": len(tokens),
            "filename_whitelist": {
                "images": IMAGE_FILENAME_RE.pattern,
                "image_extensions": list(IMAGE_EXTENSIONS),
                "image_scene_codes": list(IMAGE_SCENE_CODES),
                "audio": AUDIO_FILENAME_RE.pattern,
                "audio_extensions": list(AUDIO_EXTENSIONS),
                "audio_scene_codes": list(AUDIO_SCENE_CODES),
                "note": "白名单之外一律 E_FILENAME_NOT_ALLOWLISTED；敏感词表只是额外防线",
            },
            "filename_aliases_checked": list(FILENAME_ALIAS_FIELDS),
            "filename_aliases_must_agree": True,
            "filename_aliases_strict_string_types": (
                "文件别名字段必须是字符串或 null；list/dict/int/float/bool 等非空非字符串 -> "
                "E_FILENAME_ALIAS_INVALID_TYPE"
            ),
            "audio_path_layouts_allowed": {
                split: [list(x) for x in layouts] for split, layouts in AUDIO_PATH_LAYOUTS.items()
            },
            "image_path_layouts_allowed": {
                split: [list(x) for x in layouts] for split, layouts in IMAGE_PATH_LAYOUTS.items()
            },
            "audio_file_path_uniqueness": (
                "规范化录音路径（分隔符/./../大小写，相对/绝对可比较）后不同 audio_id 不得指向同一文件"
            ),
            "audio_content_hash_uniqueness": (
                "清单 sha256 与磁盘真实文件 sha256 都参与内容查重；相同内容不同编号 -> E_AUDIO_CONTENT_DUPLICATE"
            ),
            "audio_disk_hash_requires_valid_path_and_root_boundary": (
                "先完成路径格式/目录布局/别名校验；任一非法路径或解析后越出 audio_base_dir 的路径"
                "一律跳过且不读取磁盘（stats.audio_disk_files_skipped_unsafe_path / "
                "audio_disk_files_skipped_outside_root）"
            ),
            "strict_boolean_fields": list(STRICT_BOOL_FIELDS),
            "formal_marker_conflict_check": (
                "included_in_formal_stats/counts_as_formal/counts_in_formal_stats 与 "
                "non_formal/synthetic_fixture/is_synthetic/synthetic_audio 冲突 -> E_FORMAL_MARKER_CONFLICT"
            ),
            "audio_relative_path_first_dir_must_match_split": True,
            "audio_question_link_must_be_bidirectional_one_to_one": True,
            "image_sha256_cross_dev_test_forbidden": True,
            "synthetic_fixture_meanings": (
                "synthetic_fixture 是夹具容器标记，不等于样本来源为合成；"
                "样本来源由 is_synthetic/source/input_audio_source 标明。"
            ),
            "engineer_template_aliases": {
                "split": "eval_test -> test",
                "images": "scene_group_id -> source_group_id; raw_filename_sender_only -> filename",
                "audio": "relative_path -> filename（相对路径；目录布局必须在 AUDIO_PATH_LAYOUTS 白名单内；敏感词查整条路径，白名单查末段文件名）",
                "questions": "audio_source -> input_audio_source（统一来源字段；两者冲突报 E_AUDIO_SOURCE_CONFLICT）",
                "formats": "CSV 首行表头；bool/int/JSON 单元格按模板字段类型还原；仅表头 = 空白模板",
            },
        },
    }
    return report


def build_report(
    images_path: str,
    questions_path: str,
    audio_path: Optional[str] = None,
    banned_tokens_path: Optional[str] = None,
) -> Dict[str, Any]:
    tokens = _load_tokens(banned_tokens_path)
    images, ih = _load_rows(images_path, "images")
    questions, qh = _load_rows(questions_path, "questions")
    if audio_path:
        audio, ah = _load_rows(audio_path, "audio")
    else:
        audio, ah = [], None
    # 磁盘录音哈希：relative_path 相对录音清单所在目录解析（datasets/audio_samples/...）。
    audio_base_dir = str(Path(audio_path).resolve().parent) if audio_path else None
    report = validate(
        images, questions, audio, sensitive_tokens=tokens, audio_base_dir=audio_base_dir
    )
    report["inputs"] = {
        "images": {"path": str(images_path), "sha256": ih},
        "questions": {"path": str(questions_path), "sha256": qh},
        "audio": {"path": str(audio_path), "sha256": ah} if audio_path else None,
        "banned_tokens_path": str(banned_tokens_path) if banned_tokens_path else None,
    }
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(
        description="LastPixel benchmark 数据防泄漏/一致性离线校验（标准库；不是实验执行器）"
    )
    ap.add_argument("--images", required=True, help="images 清单 JSONL/JSON/CSV")
    ap.add_argument("--questions", required=True, help="questions 清单 JSONL/JSON/CSV")
    ap.add_argument("--audio", help="audio 清单 JSONL/JSON/CSV（可选；不传则不校验录音引用）")
    ap.add_argument("--out", help="校验报告输出 JSON 路径")
    ap.add_argument("--banned-tokens", help="自定义敏感词 JSON 数组文件（整体替换内置表）")
    args = ap.parse_args(argv)

    try:
        report = build_report(args.images, args.questions, args.audio, args.banned_tokens)
    except InputProblem as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"写报告失败：{exc}", file=sys.stderr)
            return 2

    st = report["stats"]
    mode = "synthetic_fixture（非正式夹具）" if report["synthetic_fixture"] else "普通清单（未见夹具标记）"
    print(f"数据校验完成｜{mode}｜ok={report['ok']}｜错误 {report['error_count']}｜警告 {report['warning_count']}")
    print(
        "计数：images={images_total} questions={questions_total} audio={audio_total}；"
        "dev/test 同源组交集={intersection}".format(
            **st, intersection=st["source_groups"]["dev_test_intersection"]
        )
    )
    if report["errors"]:
        print("错误码计数：", dict(sorted(Counter(e["code"] for e in report["errors"]).items())))
    if report["warnings"]:
        print("警告码计数：", dict(sorted(Counter(w["code"] for w in report["warnings"]).items())))
    if args.out:
        print(f"报告：{args.out}")
    print("提示：判定规则为暂定口径，待团队确认；未验证真实素材，未调用付费语音 API。")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
