#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜清单（JSON/JSONL/CSV）→ 评测输入记录 的桥接（仅标准库）。

把通过 validate_data 校验的 images / questions / audio 三份清单，导出为逐题的
「评测输入记录」（inference-safe，不含参考答案与任何离线评分标注）。

字段映射（manifest -> eval input）
--------------------------------------------------------------------
questions.question_id                 -> question_id
questions.image_id                    -> image_id
questions.split（eval_test -> test）  -> split
questions.scene                       -> scene
questions.scene_group_id              -> scene_group_id
questions.turn_order                  -> turn_order
questions.depends_on_question_id      -> depends_on_question_id
questions.prompt_text                 -> prompt_text
questions.audio_id（空 -> null）      -> audio_id
questions.audio_source / audio.source -> input_audio_source（统一小写字段）
questions.review_status               -> review_status
audio.relative_path / audio.filename  -> audio_path（无录音 -> null）
audio_id 已挂录音 -> input_mode=voice；否则 input_mode=text
任何组成行的 synthetic_fixture / non_formal / 合成来源 -> 同名布尔字段
--------------------------------------------------------------------
绝不导出 reference_answer / acceptable_variants / numeric_tolerance /
key_terms_for_cer / evidence_region_note / grading_rule_note 等离线评分字段。

另外提供 to_plan_row / to_record_base，把评测输入记录接到 summarize.py 的
plan / records 字段体系（runner 仍需在 record_base 上追加真实观测字段）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:  # python benchmark/eval_inputs.py 时
    import validate_data as vd
    from eval_fields import (
        canonical_audio_source,
        is_synthetic_source,
        manifest_audio_source,
        normalise_split,
    )
except ImportError:  # 作为包导入时
    from . import validate_data as vd  # type: ignore
    from .eval_fields import (  # type: ignore
        canonical_audio_source,
        is_synthetic_source,
        manifest_audio_source,
        normalise_split,
    )

EVAL_INPUT_SCHEMA = "lastpixel.benchmark.eval_input.v0.1"

# 清单字段 -> 评测输入字段 的显式映射（会写进 build 结果，方便审阅）
FIELD_MAPPING: List[Dict[str, str]] = [
    {"eval_input_field": "question_id", "source": "questions.question_id", "rule": "原样"},
    {"eval_input_field": "image_id", "source": "questions.image_id", "rule": "原样"},
    {"eval_input_field": "split", "source": "questions.split", "rule": "eval_test -> test；其余原样"},
    {"eval_input_field": "scene", "source": "questions.scene", "rule": "原样；缺失为 null"},
    {"eval_input_field": "scene_group_id", "source": "questions.scene_group_id", "rule": "原样；缺失回退 images.source_group_id"},
    {"eval_input_field": "turn_order", "source": "questions.turn_order", "rule": "原样；缺失为 null"},
    {"eval_input_field": "depends_on_question_id", "source": "questions.depends_on_question_id", "rule": "原样；缺失为 null"},
    {"eval_input_field": "prompt_text", "source": "questions.prompt_text", "rule": "原样；缺失为 null"},
    {"eval_input_field": "audio_id", "source": "questions.audio_id", "rule": "空串/null -> null"},
    {"eval_input_field": "input_audio_source", "source": "questions.audio_source / audio.source", "rule": "统一为小写真实来源；两边不一致清单校验会报 E_AUDIO_SOURCE_CONFLICT"},
    {"eval_input_field": "audio_path", "source": "audio.relative_path / audio.filename", "rule": "无录音为 null"},
    {"eval_input_field": "input_mode", "source": "questions.audio_id 是否已挂录音", "rule": "有录音 voice；无录音 text"},
    {"eval_input_field": "review_status", "source": "questions.review_status", "rule": "原样；缺失为 null"},
    {"eval_input_field": "synthetic_fixture", "source": "question/image/audio 任一行为 true", "rule": "布尔（夹具只能以 fixture 模式入统计）"},
    {"eval_input_field": "non_formal", "source": "question/image/audio 任一行为 true", "rule": "布尔（true 一律不进正式统计）"},
    {"eval_input_field": "is_synthetic", "source": "input_audio_source 或组成行的 is_synthetic", "rule": "布尔（合成来源）"},
    {"eval_input_field": "included_in_formal_stats", "source": "question/image/audio 的 included_in_formal_stats", "rule": "严格三态布尔；任一组成行显式 false 就保留 false，缺失为 null（不得伪造成 true）"},
    {"eval_input_field": "counts_as_formal", "source": "question/image/audio 的 counts_as_formal", "rule": "严格三态布尔；原样保留排除标记"},
    {"eval_input_field": "counts_in_formal_stats", "source": "question/image/audio 的 counts_in_formal_stats", "rule": "严格三态布尔；原样保留排除标记"},
    {"eval_input_field": "synthetic_audio", "source": "question/image/audio 的 synthetic_audio", "rule": "严格三态布尔；任一组成行 true 就保留 true 并令 is_synthetic=true"},
    {"eval_input_field": "formal_exclusion_markers", "source": "上述标记聚合结果", "rule": "显式列出排除原因（只读说明，不代替字段本身）"},
]

# 这些离线评分字段绝不能进入评测输入（评测端只该看到推理安全字段）
OFFLINE_GRADING_ONLY_FIELDS = (
    "reference_answer", "acceptable_variants", "answer_type", "expected_unit",
    "numeric_tolerance", "abstention_expected", "key_terms_for_cer",
    "evidence_region_note", "grading_rule_note",
)

# #174 P1：正式统计排除标记必须逐层完整传递，不能在桥接时丢失。
FORMAL_COUNT_FLAG_FIELDS = ("included_in_formal_stats", "counts_as_formal", "counts_in_formal_stats")
EXCLUSION_TRUE_FLAG_FIELDS = ("non_formal", "synthetic_fixture", "synthetic_audio")


def _aggregate_exclusion_true_flag(parts: Sequence[Dict[str, Any]], field: str) -> Optional[bool]:
    """non_formal / synthetic_fixture / synthetic_audio：任一组成行 true 即 true；全部显式 false 才 false；否则 null。"""
    vals = [p.get(field) for p in parts if isinstance(p.get(field), bool)]
    if any(v is True for v in vals):
        return True
    if len(vals) == len(parts) and vals and all(v is False for v in vals):
        return False
    return None


def _aggregate_formal_count_flag(parts: Sequence[Dict[str, Any]], field: str) -> Tuple[Optional[bool], bool]:
    """included_in_formal_stats / counts_as_formal / counts_in_formal_stats 的严格聚合。

    返回 (聚合值, 是否冲突)。任一组成行显式 false → 聚合 false（排除标记必须保留）；
    全部给出的值都是 true → true；都没有给出 → null。同一字段同时出现 true 与 false → 冲突。
    """
    vals = [p.get(field) for p in parts if isinstance(p.get(field), bool)]
    if any(v is True for v in vals) and any(v is False for v in vals):
        return None, True
    if any(v is False for v in vals):
        return False, False
    if vals and all(v is True for v in vals):
        return True, False
    return None, False


def aggregate_formal_markers(parts: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Optional[bool]], List[str]]:
    """聚合 question/image/audio 三行的正式统计标记；返回 (字段字典, 冲突说明列表)。"""
    flags: Dict[str, Optional[bool]] = {}
    conflicts: List[str] = []
    for field in EXCLUSION_TRUE_FLAG_FIELDS:
        flags[field] = _aggregate_exclusion_true_flag(parts, field)
    for field in FORMAL_COUNT_FLAG_FIELDS:
        value, conflict = _aggregate_formal_count_flag(parts, field)
        flags[field] = value
        if conflict:
            conflicts.append(f"{field} 在不同组成行同时出现 true 与 false")
    positive_values = [flags[f] for f in FORMAL_COUNT_FLAG_FIELDS if flags[f] is not None]
    if True in positive_values and False in positive_values:
        conflicts.append(f"正式统计正标记彼此冲突: { {f: flags[f] for f in FORMAL_COUNT_FLAG_FIELDS} }")
    if any(v is True for v in positive_values) and any(flags[f] is True for f in EXCLUSION_TRUE_FLAG_FIELDS):
        conflicts.append(
            "声明计入正式统计的标记与排除标记同时为 true: "
            f"{ {f: flags[f] for f in (*FORMAL_COUNT_FLAG_FIELDS, *EXCLUSION_TRUE_FLAG_FIELDS)} }"
        )
    return flags, conflicts


def formal_exclusion_markers(flags: Dict[str, Optional[bool]], is_synthetic: bool) -> List[str]:
    """把聚合后的标记转成可审计的排除原因列表（描述用途，不替代原始布尔字段）。"""
    markers: List[str] = []
    for field in EXCLUSION_TRUE_FLAG_FIELDS:
        if flags.get(field) is True:
            markers.append(f"{field}=true")
    if is_synthetic:
        markers.append("is_synthetic=true")
    for field in FORMAL_COUNT_FLAG_FIELDS:
        value = flags.get(field)
        if value is False:
            markers.append(f"{field}=false")
        elif value is None:
            markers.append(f"{field}=missing")
    return markers


def build_eval_inputs(
    images: Sequence[Dict[str, Any]],
    questions: Sequence[Dict[str, Any]],
    audio: Sequence[Dict[str, Any]],
    *,
    audio_base_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """先跑完整清单校验，通过后导出逐题评测输入记录（纯函数，不写文件）。

    #271 P1：audio_base_dir 必须与 validate_data.build_report 相同（录音清单所在目录）！
    传入后磁盘真实文件的 SHA256 内容查重与独立校验入口完全一致，重复内容会阻断导出。
    """
    report = vd.validate(images, questions, audio, audio_base_dir=audio_base_dir)
    if not report["ok"]:
        return {
            "ok": False,
            "schema": EVAL_INPUT_SCHEMA,
            "row_count": 0,
            "rows": [],
            "error_count": report["error_count"],
            "errors": report["errors"],
            "warnings": report["warnings"],
            "field_mapping": FIELD_MAPPING,
            "notice": "清单校验未通过：拒绝导出评测输入（先修清单错误）。",
        }

    images_n = vd._normalise_rows("images", images)
    questions_n = vd._normalise_rows("questions", questions)
    audio_n = vd._normalise_rows("audio", audio)
    image_by_id = {vd._s(r.get("image_id")): r for r in images_n}
    audio_by_id = {vd._s(r.get("audio_id")): r for r in audio_n}

    rows: List[Dict[str, Any]] = []
    bridge_errors: List[Dict[str, str]] = []
    for q in questions_n:
        qid = vd._s(q.get("question_id"))
        iid = vd._s(q.get("image_id"))
        img = image_by_id.get(iid, {})
        aid = vd._s(q.get("audio_id")) or None
        arow = audio_by_id.get(aid) if aid else None
        qsrc, _, _ = canonical_audio_source(q)
        if arow is not None:
            asrc, _, _ = manifest_audio_source(arow)
            effective_source = asrc or qsrc
            input_mode = "voice"
            audio_path = vd._s(arow.get("filename")) or None
        else:
            effective_source = qsrc if qsrc and qsrc != "none_yet" else "none_yet"
            input_mode = "text"
            audio_path = None
        parts = [q, img] + ([arow] if arow is not None else [])
        is_synthetic = is_synthetic_source(effective_source) or any(
            r.get("is_synthetic") is True for r in parts
        ) or any(r.get("synthetic_audio") is True for r in parts)
        flags, conflicts = aggregate_formal_markers(parts)
        if is_synthetic and any(flags.get(f) is True for f in FORMAL_COUNT_FLAG_FIELDS):
            conflicts.append(
                "合成来源与声明计入正式统计的标记冲突: "
                f"{ {f: flags.get(f) for f in FORMAL_COUNT_FLAG_FIELDS} }"
            )
        for conflict in conflicts:
            bridge_errors.append({
                "code": "E_FORMAL_MARKER_CONFLICT",
                "where": f"questions({qid})",
                "detail": conflict + "；拒绝导出评测输入（先修正式统计标记冲突）",
            })
        group = vd._s(q.get("scene_group_id")) or vd._s(img.get("source_group_id")) or None
        rows.append({
            "schema": EVAL_INPUT_SCHEMA,
            "question_id": qid,
            "image_id": iid,
            "split": normalise_split(q.get("split")),
            "scene": q.get("scene"),
            "scene_group_id": group,
            "turn_order": q.get("turn_order"),
            "depends_on_question_id": q.get("depends_on_question_id"),
            "prompt_text": q.get("prompt_text"),
            "audio_id": aid,
            "input_audio_source": effective_source,
            "audio_path": audio_path,
            "input_mode": input_mode,
            "review_status": q.get("review_status"),
            "synthetic_fixture": flags["synthetic_fixture"],
            "non_formal": flags["non_formal"],
            "synthetic_audio": flags["synthetic_audio"],
            "is_synthetic": bool(is_synthetic),
            "included_in_formal_stats": flags["included_in_formal_stats"],
            "counts_as_formal": flags["counts_as_formal"],
            "counts_in_formal_stats": flags["counts_in_formal_stats"],
            "formal_exclusion_markers": formal_exclusion_markers(flags, bool(is_synthetic)),
        })

    if bridge_errors:
        return {
            "ok": False,
            "schema": EVAL_INPUT_SCHEMA,
            "row_count": 0,
            "rows": [],
            "error_count": len(bridge_errors),
            "errors": bridge_errors,
            "warnings": report["warnings"],
            "field_mapping": FIELD_MAPPING,
            "notice": "正式统计标记互相冲突：拒绝导出评测输入（先修冲突标记）。",
        }

    return {
        "ok": True,
        "schema": EVAL_INPUT_SCHEMA,
        "row_count": len(rows),
        "rows": rows,
        "error_count": 0,
        "errors": [],
        "warnings": report["warnings"],
        "field_mapping": FIELD_MAPPING,
        "excluded_offline_grading_fields": list(OFFLINE_GRADING_ONLY_FIELDS),
        "notice": (
            "评测输入记录只含推理安全字段；不含参考答案/评分标注。"
            "合成夹具行带 synthetic_fixture/non_formal=true，不得作为正式实测。"
        ),
    }


def to_plan_row(
    eval_input: Dict[str, Any],
    *,
    run_batch: str,
    data_version: str,
    condition_id: str,
    budget_bytes: int = 10240,
    included_in_evaluation: bool = True,
) -> Dict[str, Any]:
    """评测输入 -> summarize.py 的 plan 行（实验配置字段由调用方给出）。"""
    return {
        "run_batch": run_batch,
        "data_version": data_version,
        "condition_id": condition_id,
        "question_id": eval_input.get("question_id"),
        "input_mode": eval_input.get("input_mode"),
        "budget_bytes": budget_bytes,
        "included_in_evaluation": included_in_evaluation,
        "split": eval_input.get("split"),
        "audio_id": eval_input.get("audio_id"),
        "audio_source": eval_input.get("input_audio_source"),
        # #174 P1：原样传递三态布尔，不再用 `is True` 把缺失/字符串压成 false 而丢失排除标记。
        "synthetic_fixture": eval_input.get("synthetic_fixture"),
        "non_formal": eval_input.get("non_formal"),
        "synthetic_audio": eval_input.get("synthetic_audio"),
        "is_synthetic": eval_input.get("is_synthetic"),
        "included_in_formal_stats": eval_input.get("included_in_formal_stats"),
        "counts_as_formal": eval_input.get("counts_as_formal"),
        "counts_in_formal_stats": eval_input.get("counts_in_formal_stats"),
        "formal_exclusion_markers": list(eval_input.get("formal_exclusion_markers") or []),
    }


def to_record_base(
    eval_input: Dict[str, Any],
    *,
    run_batch: str,
    data_version: str,
    condition_id: str,
) -> Dict[str, Any]:
    """评测输入 -> summarize.py record 的公共字段（runner 还须补观测字段）。

    需追加：attempt_no、final_attempt、执行环境（正式记录必须 execution_mode=live、
    record_kind=live_measurement）、outcome、timings、tts、ledger、interaction、
    term_evaluation。本函数只负责把清单侧字段（含 input_audio_source）接过去。
    """
    return {
        "run_batch": run_batch,
        "data_version": data_version,
        "condition_id": condition_id,
        "question_id": eval_input.get("question_id"),
        "input_mode": eval_input.get("input_mode"),
        "split": eval_input.get("split"),
        "audio_id": eval_input.get("audio_id"),
        "image_id": eval_input.get("image_id"),
        "audio_path": eval_input.get("audio_path"),
        "input_audio_source": eval_input.get("input_audio_source"),
        # #174 P1：原样传递三态布尔，排除标记不能在 record 桥接时丢失或被压成 false。
        "synthetic_fixture": eval_input.get("synthetic_fixture"),
        "non_formal": eval_input.get("non_formal"),
        "synthetic_audio": eval_input.get("synthetic_audio"),
        "is_synthetic": eval_input.get("is_synthetic"),
        "included_in_formal_stats": eval_input.get("included_in_formal_stats"),
        "counts_as_formal": eval_input.get("counts_as_formal"),
        "counts_in_formal_stats": eval_input.get("counts_in_formal_stats"),
        "formal_exclusion_markers": list(eval_input.get("formal_exclusion_markers") or []),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description="把 images/questions/audio 清单（JSONL/JSON/CSV）校验后导出为评测输入记录 JSONL（不含答案）"
    )
    ap.add_argument("--images", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--audio")
    ap.add_argument("--out", required=True, help="评测输入记录 JSONL 输出路径")
    ap.add_argument(
        "--audio-base-dir",
        help="录音相对路径的基准目录（默认取 --audio 清单所在目录，与 validate_data.py 一致）",
    )
    args = ap.parse_args(argv)

    try:
        images, _ = vd._load_rows(args.images, "images")
        questions, _ = vd._load_rows(args.questions, "questions")
        if args.audio:
            audio, _ = vd._load_rows(args.audio, "audio")
        else:
            audio = []
    except vd.InputProblem as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2

    audio_base_dir: Optional[str] = None
    if args.audio:
        audio_base_dir = args.audio_base_dir or str(Path(args.audio).resolve().parent)
    elif args.audio_base_dir:
        audio_base_dir = args.audio_base_dir
    result = build_eval_inputs(images, questions, audio, audio_base_dir=audio_base_dir)
    if not result["ok"]:
        print(f"清单校验未通过（{result['error_count']} 个错误），拒绝导出评测输入：", file=sys.stderr)
        for e in result["errors"][:20]:
            print(f"  {e['code']} {e['where']}: {e['detail']}", file=sys.stderr)
        return 1

    out = Path(args.out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in result["rows"]),
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"写评测输入失败：{exc}", file=sys.stderr)
        return 2
    label = (
        "synthetic_fixture 夹具（非正式）"
        if any(r.get("synthetic_fixture") is True for r in result["rows"])
        else "普通清单（未见夹具标记）"
    )
    print(f"评测输入已导出｜{label}｜{result['row_count']} 条｜{args.out}")
    if result["row_count"] == 0:
        print("注意：清单 0 行（空白模板），只是没有数据，不代表已覆盖。")
    print("只含推理安全字段；未导出参考答案/评分标注；未调用任何语音服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
