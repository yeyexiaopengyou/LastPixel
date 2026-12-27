#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜benchmark 离线统计汇总器（仅标准库）。

输入：计划 plan.jsonl + 逐题尝试记录 records.jsonl（schema 见 benchmark/README.md）。
输出：可复算的汇总 JSON（任务准确率 / 术语 CER / 三口径耗时 / 两种免手操率 / 账本实扣字节）。

重要边界：
- 本脚本不调用任何语音服务，也不产生任何实验数据；只对给定记录做确定性复算。
- 正式模式（不加 --fixture-selftest）拒绝任何带 synthetic_fixture 的输入；
  带 --fixture-selftest 时的输出仍标 synthetic_fixture=true / non_formal=true，
  只是脚本自测用的模拟场景，不是正式统计，不得引用为成绩。
- 所有统计口径均为「暂定，待团队确认」。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # python benchmark/summarize.py 时同目录可导入
    from eval_fields import (
        canonical_audio_source,
        is_synthetic_source,
        normalise_split,
    )
except ImportError:  # 作为包导入时
    from .eval_fields import (  # type: ignore
        canonical_audio_source,
        is_synthetic_source,
        normalise_split,
    )

SUMMARY_SCHEMA = "lastpixel.benchmark.offline_summary.v0.1"
METRIC_STATUS = "暂定，待团队确认"
OUTCOMES = ("correct", "wrong", "abstain", "timeout")
SYNTHETIC_SOURCES = {"tts_synthetic", "synthetic_tts", "synthetic", "synthetic_or_placeholder"}
FORMAL_SPLIT_VALUES = ("eval_test", "test")
# 项目硬上限：视觉账本实扣超过 10,240B 一律视为预算违规（即使 plan.budget_bytes 被填得更大）
VISION_BUDGET_CAP_BYTES = 10240

# 三个耗时口径必须分列，各自独立取字段，不做任何换算/相减。
LATENCY_METRICS: Tuple[Tuple[str, str, str], ...] = (
    (
        "ttfa_tts_request_to_first_valid_chunk",
        "tts_request_to_first_valid_chunk_ms",
        "TTFA①：同一进程单调时钟，从发起 TTS 请求到收到首块有效音频的毫秒数；失败无首包不填 0。",
    ),
    (
        "ttfa_answer_complete_to_first_audible",
        "answer_complete_to_first_audible_ms",
        "TTFA②：从上游答案生成完成到实际可听首段发声的毫秒数（独立计时；不得由口径①或③相减得到）。",
    ),
    (
        "end_to_end_total",
        "end_to_end_total_ms",
        "端到端总耗时：从任务发起到最终播报结束的毫秒数（独立计时；与前两种 TTFA 不混算）。",
    ),
)

TERM_NORMALIZATION = (
    "Unicode NFC；保留大小写、空白与标点；不做同音/同形替换；"
    "只取 text_stage=asr_before_manual_edit 的人工改写前 ASR 文本"
)

TASK_DEFINITION = (
    "按 plan 的每个 (condition_id, question_id) 计划题去重；每题只取 final_attempt=true 的最终尝试；"
    "重试保留在记录中但不重复入分母。"
)
ABSTAIN_RULE = (
    "暂定：correct 为正确；wrong 为错误；abstain 为拒答（暂定不计正确，除非团队另定）；"
    "timeout 为超时（暂定不计正确）；missing 为计划中无可用终态观测（禁止填 0）。"
    "accuracy_all_planned=correct/planned（保守主口径）；"
    "accuracy_attempted=correct/attempted；accuracy_scored=correct/scored。"
)


class InputProblem(Exception):
    """输入记录不合规（退出码 2）。"""


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _load_jsonl(path: str, role: str) -> Tuple[List[Dict[str, Any]], str]:
    p = Path(path)
    if not p.is_file():
        raise InputProblem(f"找不到 {role}: {p}")
    raw = p.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputProblem(f"{role} 不是 UTF-8: {exc}") from exc
    rows: List[Dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InputProblem(f"{p}:{lineno} JSON 解析失败: {exc}") from exc
        if not isinstance(obj, dict):
            raise InputProblem(f"{p}:{lineno} 不是 JSON 对象")
        rows.append(obj)
    return rows, digest


def _safe_rate(numerator: int, denominator: int) -> Optional[float]:
    """分母为 0 时返回 None（缺失），绝不返回 0.0 冒充观测结果。"""
    if denominator <= 0:
        return None
    return numerator / denominator


def _valid_nonneg_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value)) and float(value) >= 0
    except (OverflowError, ValueError):
        return False


def _valid_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _median(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _p95_nearest_rank(values: Sequence[float]) -> Optional[float]:
    """nearest-rank：升序第 ceil(0.95*n) 个（1-based），不插值；n=0 返回 None。"""
    if not values:
        return None
    ordered = sorted(values)
    rank = min(len(ordered), max(1, math.ceil(0.95 * len(ordered))))
    return ordered[rank - 1]


def _add_anomaly(
    anomalies: List[Dict[str, Any]], code: str, task_id: Optional[str], detail: str
) -> None:
    anomalies.append({"code": code, "task_id": task_id, "detail": detail})


def task_ref(condition_id: str, question_id: str) -> str:
    """任务展示标识（仅用于报告文本）：文本形式 cond::qid。

    #271 P1：拼接串可能碰撞（("A::B","Q") 与 ("A","B::Q") 都得到 "A::B::Q"），
    *绝不能*用于内部去重、分组或计数；内部 key 一律是 (condition_id, question_id) 二元组。
    """
    return f"{condition_id}::{question_id}"


def edit_operation_counts(reference: str, hypothesis: str) -> Tuple[int, int, int]:
    """字符级 Levenshtein，返回 (替换 S, 删除 D, 插入 I)。

    等价最优路径确定性地优先 匹配/替换(对角) → 删除(消耗参考串) → 插入(消耗识别串)。
    S+D+I 等于最小编辑距离。按 Unicode 码点计，不做额外规范化（调用方先做 NFC）。
    """
    n, m = len(reference), len(hypothesis)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
    for j in range(1, m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        ri = reference[i - 1]
        row, prev = dp[i], dp[i - 1]
        for j in range(1, m + 1):
            sub_cost = 0 if ri == hypothesis[j - 1] else 1
            row[j] = min(
                prev[j - 1] + sub_cost,   # 匹配或替换
                prev[j] + 1,              # 删除参考字符
                row[j - 1] + 1,           # 插入识别字符
            )
    i, j = n, m
    subs = deletes = inserts = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            sub_cost = 0 if reference[i - 1] == hypothesis[j - 1] else 1
            if dp[i][j] == dp[i - 1][j - 1] + sub_cost:
                if sub_cost:
                    subs += 1
                i -= 1
                j -= 1
                continue
        if i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            deletes += 1
            i -= 1
        else:
            inserts += 1
            j -= 1
    return subs, deletes, inserts


# --------------------------------------------------------------------------- #
# 主汇总
# --------------------------------------------------------------------------- #
def summarize(
    plan_rows: Sequence[Dict[str, Any]],
    record_rows: Sequence[Dict[str, Any]],
    *,
    fixture_selftest: bool = False,
) -> Dict[str, Any]:
    """按逐题记录复算全部暂定指标；纯函数，便于自测。"""
    anomalies: List[Dict[str, Any]] = []

    # ---- 模式闸门：夹具绝不能混进正式统计 ----
    all_rows = list(plan_rows) + list(record_rows)
    if fixture_selftest:
        bad = [
            i for i, r in enumerate(all_rows)
            if not (r.get("synthetic_fixture") is True and r.get("non_formal") is True)
        ]
        if bad:
            raise InputProblem(
                "--fixture-selftest 要求每一行都显式带 synthetic_fixture=true 且 non_formal=true；"
                f"有 {len(bad)} 行未标，拒绝混算"
            )
    else:
        if any(r.get("synthetic_fixture") is True for r in all_rows):
            raise InputProblem(
                "检测到 synthetic_fixture 夹具记录：正式模式拒绝将夹具/模拟场景计入正式统计。"
                "如只想查看夹具自测场景，请加 --fixture-selftest；其输出仍标 synthetic_fixture=true / non_formal=true。"
            )
    synthetic_fixture = bool(fixture_selftest)
    formal_mode = not fixture_selftest

    # ---- 全局元数据一致性 ----
    def _one(names: Sequence[str], field: str) -> Optional[str]:
        vals = []
        for r in all_rows:
            v = r.get(field)
            if not isinstance(v, str) or not v.strip():
                raise InputProblem(f"每一行都需要非空字符串字段 {field}（缺失于 {r.get('question_id', '?')!r}）")
            vals.append(v.strip())
        return vals[0] if vals else None

    run_batch = _one(["plan", "records"], "run_batch") if all_rows else None
    data_version = _one(["plan", "records"], "data_version") if all_rows else None
    batches = {r.get("run_batch") for r in all_rows}
    versions = {r.get("data_version") for r in all_rows}
    if len(batches) > 1 or len(versions) > 1:
        raise InputProblem(
            f"一次汇总只接受同一 run_batch/data_version；收到 batches={sorted(map(str, batches))} versions={sorted(map(str, versions))}"
        )

    # ---- plan ----
    plan_index: Dict[Tuple[str, str], Dict[str, Any]] = {}
    plan_included_order: List[Tuple[str, str]] = []
    plan_rows_included = 0
    formal_plan_excluded_reasons: Counter = Counter()

    def _formal_plan_exclusion_reason(row: Dict[str, Any]) -> Optional[str]:
        """正式模式 plan 严格白名单：必须显式声明正式集 + 非夹具 + 非 synthetic/non_formal。

        #174 P1：included_in_formal_stats 必须显式为 true；counts_* 若给出也必须为 true；
        字符串伪布尔不当作 true/false。冲突/缺失一律排除。
        """
        split = normalise_split(row.get("split"))
        if not split:
            return "plan_split_missing"
        if split != "test":
            return "plan_split_not_formal"
        if row.get("non_formal") is not False:
            return "plan_non_formal_not_false"
        if row.get("synthetic_fixture") is not False:
            return "plan_synthetic_fixture_not_false"
        for key in ("is_synthetic", "synthetic_audio"):
            value = row.get(key)
            if value is True:
                return "plan_synthetic_source"
            if value is not None and value is not False:
                return "plan_invalid_boolean"
        for key in ("source", "audio_source", "input_audio_source"):
            if is_synthetic_source(row.get(key)):
                return "plan_synthetic_source"
        # #174 P1：必须显式 included_in_formal_stats === true；缺失、false、字符串伪布尔都排除。
        if row.get("included_in_formal_stats") is not True:
            return "plan_marked_not_formal"
        for key in ("counts_as_formal", "counts_in_formal_stats"):
            value = row.get(key)
            if value is not None and value is not True:
                # false 或字符串伪布尔都代表排除/冲突，不得计入正式统计。
                return "plan_marked_not_formal"
        return None

    for idx, row in enumerate(plan_rows):
        cond = row.get("condition_id")
        qid = row.get("question_id")
        if not isinstance(cond, str) or not cond.strip():
            raise InputProblem(f"plan 第 {idx + 1} 行缺少 condition_id")
        if not isinstance(qid, str) or not qid.strip():
            raise InputProblem(f"plan 第 {idx + 1} 行缺少 question_id")
        key = (cond, qid)
        if key in plan_index:
            raise InputProblem(f"plan 中 (condition_id, question_id) 重复: {key}")
        mode = row.get("input_mode")
        if mode not in ("voice", "text"):
            raise InputProblem(f"plan {qid} input_mode 必须是 voice/text，收到 {mode!r}")
        budget = row.get("budget_bytes")
        if not _valid_nonneg_int(budget):
            raise InputProblem(f"plan {qid} budget_bytes 必须是非负整数，收到 {budget!r}")
        included = row.get("included_in_evaluation", True)
        if not isinstance(included, bool):
            raise InputProblem(f"plan {qid} included_in_evaluation 必须是布尔值")
        formal_reason = _formal_plan_exclusion_reason(row) if formal_mode else None
        entry = {
            "task_id": task_ref(cond, qid),
            "condition_id": cond,
            "question_id": qid,
            "input_mode": mode,
            "budget_bytes": budget,
            "included_in_evaluation": included,
            "formal_exclusion_reason": formal_reason,
        }
        plan_index[key] = entry
        if included and formal_reason is None:
            plan_included_order.append(key)
            plan_rows_included += 1
        elif included and formal_reason is not None:
            formal_plan_excluded_reasons[formal_reason] += 1
            _add_anomaly(
                anomalies, "PLAN_EXCLUDED_NOT_FORMAL_WHITELIST", entry["task_id"],
                f"plan 行不满足正式模式严格白名单（{formal_reason}）；整题从正式计划排除，"
                "其记录只计入 records_for_excluded_plan_tasks，不进正式分母",
            )

    # ---- 记录分流：纳入场景 / 排除（合成来源、mock 等） / 计划外 ----
    excluded_counts: Counter = Counter()
    excluded_by_task: Dict[Tuple[str, str], int] = defaultdict(int)
    attempts_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    unplanned_records = 0
    records_for_excluded_plan = 0
    eligible_attempts = 0

    def exclusion_reason(rec: Dict[str, Any], plan_entry: Dict[str, Any]) -> Optional[str]:
        low_src, src_conflict, src_invalid = canonical_audio_source(rec)
        if src_conflict:
            return "audio_source_conflict"
        if src_invalid:
            return "audio_source_invalid"
        # #174 P1：严格布尔；字符串 "true"/"false" 不能冒充合成标记。
        for bool_key in ("is_synthetic", "synthetic_audio"):
            value = rec.get(bool_key)
            if value is True:
                return "synthetic_source"
            if value is not None and value is not False:
                return "is_synthetic_not_false" if bool_key == "is_synthetic" else "synthetic_source"
        if is_synthetic_source(low_src) or is_synthetic_source(rec.get("source")):
            return "synthetic_source"
        exec_mode = rec.get("execution_mode")
        low_exec = exec_mode.strip().lower() if isinstance(exec_mode, str) else None
        if low_exec in ("mock", "stub", "mock_stub"):
            return "mock_execution"
        if plan_entry["input_mode"] == "voice" and low_src != "human_recorded":
            return "non_human_input_audio"
        if fixture_selftest:
            if rec.get("fixture_role") != "simulated_formal":
                return "fixture_role_not_simulated_formal"
            return None
        # ---- 正式模式严格白名单：缺失 / 冲突 / 非正式一律排除，绝不默认可计入 ----
        # #174 P1：plan 与 record 的 input_mode 冲突时不再仅记异常，直接排除该记录。
        if rec.get("input_mode") != plan_entry["input_mode"]:
            return "input_mode_conflict"
        split = normalise_split(rec.get("split"))
        if not split:
            return "split_missing"
        if split != "test":
            return "split_not_formal"
        if rec.get("non_formal") is not False:
            return "non_formal_not_false"
        if rec.get("synthetic_fixture") is not False:
            return "synthetic_fixture_not_false"
        if rec.get("is_synthetic") is not False:
            return "is_synthetic_not_false"
        # #174 P1：必须显式 included_in_formal_stats === true；缺失/false/字符串伪布尔一律排除。
        if rec.get("included_in_formal_stats") is not True:
            return "marked_not_formal"
        for bool_key in ("counts_as_formal", "counts_in_formal_stats"):
            value = rec.get(bool_key)
            if value is not None and value is not True:
                return "marked_not_formal"
        if rec.get("record_kind") != "live_measurement":
            return "not_live_measurement"
        if low_exec != "live":
            return "not_live_execution"
        return None

    for idx, rec in enumerate(record_rows):
        cond = rec.get("condition_id")
        qid = rec.get("question_id")
        if not isinstance(cond, str) or not cond.strip() or not isinstance(qid, str) or not qid.strip():
            raise InputProblem(f"records 第 {idx + 1} 行缺少 condition_id/question_id")
        if not isinstance(rec.get("final_attempt"), bool):
            raise InputProblem(f"records 第 {idx + 1} 行({qid}) 需要布尔字段 final_attempt")
        key = (cond, qid)
        plan_entry = plan_index.get(key)
        if plan_entry is None:
            unplanned_records += 1
            continue
        if not plan_entry["included_in_evaluation"]:
            records_for_excluded_plan += 1
            continue
        if plan_entry.get("formal_exclusion_reason") is not None:
            records_for_excluded_plan += 1
            # plan 被正式白名单整题排除时，仍对记录做一次自身排除分类，
            # 让 included_in_formal_stats!=true 等记录级标记也进入 excluded_by_reason（不参与计分）。
            reason = exclusion_reason(rec, plan_entry)
            if reason is not None:
                excluded_counts[reason] += 1
                excluded_by_task[key] += 1
            continue
        reason = exclusion_reason(rec, plan_entry)
        if reason is not None:
            excluded_counts[reason] += 1
            excluded_by_task[key] += 1
            if reason == "input_mode_conflict":
                _add_anomaly(
                    anomalies, "INPUT_MODE_MISMATCH", task_ref(cond, qid),
                    f"record.input_mode={rec.get('input_mode')!r} 与 plan.input_mode="
                    f"{plan_entry['input_mode']!r} 不一致；正式模式直接排除该记录"
                    "（excluded_by_reason.input_mode_conflict），不计分",
                )
            continue
        attempts_by_key[key].append(rec)
        eligible_attempts += 1

    # ---- 每题选最终尝试 ----
    states: List[Dict[str, Any]] = []
    final_selected_count = 0
    for key in plan_included_order:
        cond, qid = key
        entry = plan_index[key]
        recs = attempts_by_key.get(key, [])
        tref = task_ref(cond, qid)
        state: Dict[str, Any] = {
            "key": key, "task_id": tref, "condition_id": cond, "question_id": qid,
            "input_mode": entry["input_mode"], "budget_bytes": entry["budget_bytes"],
            "attempted": bool(recs), "selected": None, "outcome": None,
            "scored": False, "missing_kind": None,
        }
        if not recs:
            state["missing_kind"] = "no_attempt_record"
            states.append(state)
            continue

        for rec in recs:
            rm = rec.get("input_mode")
            if rm is not None and rm != entry["input_mode"]:
                _add_anomaly(anomalies, "INPUT_MODE_MISMATCH", tref,
                             f"record.input_mode={rm!r} 与 plan.input_mode={entry['input_mode']!r} 不一致；分母按 plan")
        finals = [r for r in recs if r.get("final_attempt") is True]
        if len(finals) == 0:
            state["missing_kind"] = "no_selected_final_attempt"
            _add_anomaly(anomalies, "NO_FINAL_ATTEMPT_FLAG", tref,
                         f"该题有 {len(recs)} 条纳入尝试，但无 final_attempt=true")
            states.append(state)
            continue
        if len(finals) > 1:
            state["missing_kind"] = "multiple_final_attempts"
            _add_anomaly(anomalies, "MULTIPLE_FINAL_ATTEMPTS", tref,
                         f"该题有 {len(finals)} 条 final_attempt=true，无法确定最终尝试；不猜")
            states.append(state)
            continue

        selected = finals[0]
        state["selected"] = selected
        final_selected_count += 1
        outcome = selected.get("outcome")
        if outcome in OUTCOMES:
            state["outcome"] = outcome
            state["scored"] = True
        else:
            state["missing_kind"] = "attempted_without_terminal_outcome"
            if outcome is None:
                _add_anomaly(anomalies, "MISSING_TERMINAL_OUTCOME", tref,
                             "最终尝试存在但 outcome=null；记为缺失观测，不填 0")
            else:
                _add_anomaly(anomalies, "INVALID_OUTCOME", tref, f"未知 outcome={outcome!r}；记为缺失观测")
        states.append(state)

    # ---- record accounting ----
    tasks_with_retry = sum(1 for key in plan_included_order if len(attempts_by_key.get(key, [])) > 1)
    only_excluded = sorted(
        task_ref(plan_index[k]["condition_id"], plan_index[k]["question_id"])
        for k in plan_included_order
        if not attempts_by_key.get(k) and excluded_by_task.get(k, 0) > 0
    )
    record_accounting: Dict[str, Any] = {
        "plan_rows_total": len(plan_rows),
        "plan_rows_included": plan_rows_included,
        "plan_rows_excluded": len(plan_rows) - plan_rows_included,
        "plan_rows_excluded_by_formal_whitelist": dict(sorted(formal_plan_excluded_reasons.items())),
        "record_rows_total": len(record_rows),
        "eligible_attempts_for_planned_tasks": eligible_attempts,
        "final_attempts_selected": final_selected_count,
        "superseded_attempts": eligible_attempts - final_selected_count,
        "tasks_with_retry": tasks_with_retry,
        "excluded_non_formal_records": sum(excluded_counts.values()),
        "excluded_by_reason": {k: excluded_counts[k] for k in sorted(excluded_counts)},
        "tasks_with_only_excluded_records": only_excluded,
        "unplanned_records": unplanned_records,
        "records_for_excluded_plan_tasks": records_for_excluded_plan,
        "formal_whitelist_applied": formal_mode,
    }

    # ---- 任务准确率 ----
    def accuracy_block(sub_states: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        planned = len(sub_states)
        attempted = sum(1 for s in sub_states if s["attempted"])
        counts = {o: sum(1 for s in sub_states if s["outcome"] == o) for o in OUTCOMES}
        scored = sum(counts.values())
        missing = planned - scored
        missing_detail = Counter(
            s["missing_kind"] for s in sub_states if not s["scored"] and s["missing_kind"]
        )
        return {
            "planned": planned,
            "attempted": attempted,
            "correct": counts["correct"],
            "wrong": counts["wrong"],
            "abstain": counts["abstain"],
            "timeout": counts["timeout"],
            "missing": missing,
            "scored": scored,
            "missing_detail": dict(sorted(missing_detail.items())),
            "accuracy_all_planned": _safe_rate(counts["correct"], planned),
            "accuracy_attempted": _safe_rate(counts["correct"], attempted),
            "accuracy_scored": _safe_rate(counts["correct"], scored),
            "task_ids_by_outcome": {
                **{o: [s["task_id"] for s in sub_states if s["outcome"] == o] for o in OUTCOMES},
                "missing": [s["task_id"] for s in sub_states if not s["scored"]],
            },
        }

    conditions: List[str] = []
    for key in plan_included_order:
        c = plan_index[key]["condition_id"]
        if c not in conditions:
            conditions.append(c)
    by_condition = {
        c: accuracy_block([s for s in states if s["condition_id"] == c]) for c in conditions
    }
    task_accuracy: Dict[str, Any] = {
        "status": METRIC_STATUS,
        "definition": TASK_DEFINITION,
        "outcome_rule_provisional": ABSTAIN_RULE,
        "recommended_primary": "accuracy_all_planned",
        "overall": accuracy_block(states),
        "by_condition": by_condition,
        "overall_scope_note": "overall 仅作账目核对合计；跨条件结论请用 by_condition，不同条件不得混为同一正式指标。",
    }

    # ---- 术语 CER（人工改写前 ASR 文本，仅标注术语范围） ----
    term = {
        "reference_chars": 0, "substitutions": 0, "deletions": 0, "insertions": 0,
        "edits": 0, "terms_observed": 0, "term_observations_missing": 0,
        "records_with_observed_terms": 0, "records_with_term_observations_missing": 0,
        "records_without_term_annotation": 0, "records_with_wrong_stage_skipped": 0,
    }
    for s in states:
        if not s["scored"]:
            continue
        rec = s["selected"]
        te = rec.get("term_evaluation")
        if te is None:
            term["records_without_term_annotation"] += 1
            continue
        if not isinstance(te, dict):
            _add_anomaly(anomalies, "INVALID_TERM_EVALUATION", s["task_id"], "term_evaluation 不是对象；跳过")
            continue
        if te.get("text_stage") != "asr_before_manual_edit":
            term["records_with_wrong_stage_skipped"] += 1
            _add_anomaly(
                anomalies, "TERM_TEXT_STAGE_NOT_PRE_MANUAL_EDIT", s["task_id"],
                f"text_stage={te.get('text_stage')!r} 不是 asr_before_manual_edit；术语 CER 只用人工改写前结果，整条跳过",
            )
            continue
        terms = te.get("terms")
        if not isinstance(terms, list) or not terms:
            term["records_without_term_annotation"] += 1
            continue
        observed_any = False
        missing_any = False
        for t in terms:
            if not isinstance(t, dict):
                _add_anomaly(anomalies, "INVALID_TERM_ENTRY", s["task_id"], "术语条目不是对象；跳过")
                continue
            ref = t.get("reference")
            hyp = t.get("recognized")
            if not isinstance(ref, str) or ref == "":
                _add_anomaly(anomalies, "INVALID_TERM_REFERENCE", s["task_id"], f"reference 必须是非空字符串: {ref!r}")
                continue
            ref_n = unicodedata.normalize("NFC", ref)
            if hyp is None:
                missing_any = True
                term["term_observations_missing"] += 1
                continue
            if not isinstance(hyp, str):
                _add_anomaly(anomalies, "INVALID_TERM_RECOGNIZED", s["task_id"], f"recognized 必须是字符串或 null: {hyp!r}")
                continue
            hyp_n = unicodedata.normalize("NFC", hyp)
            su, de, ins = edit_operation_counts(ref_n, hyp_n)
            term["reference_chars"] += len(ref_n)
            term["substitutions"] += su
            term["deletions"] += de
            term["insertions"] += ins
            term["edits"] += su + de + ins
            term["terms_observed"] += 1
            observed_any = True
        if observed_any:
            term["records_with_observed_terms"] += 1
        if missing_any:
            term["records_with_term_observations_missing"] += 1

    term_cer_value = _safe_rate(term["edits"], term["reference_chars"])
    term_block: Dict[str, Any] = {
        "status": METRIC_STATUS,
        "definition": "术语 CER = 在事先标注的术语范围内累计 (替换 S + 删除 D + 插入 I) 字符数 ÷ 参考术语总字符数；越低越好。只对标注术语计分，题外文本不计。",
        "normalization": TERM_NORMALIZATION,
        "text_stage_required": "asr_before_manual_edit",
        "quantile_note": "术语 CER 是合计比率，不做中位数。",
        "overall": {**term, "cer": term_cer_value},
    }

    # ---- 三口径耗时，各自独立 ----
    latency_section: Dict[str, Any] = {
        "status": METRIC_STATUS,
        "note": (
            "三口径分别独立统计，禁止互相换算、相减或合并进同一中位数；只在最终尝试有可用终态结果时取观测值，缺失不填 0。"
            "取耗时前先校验首包有效状态：必须是 tts.requested=true 且 tts.first_valid_chunk_received=true，"
            "且 outcome 不是 timeout；无首包/状态缺失/超时失败记录即使填了 0ms 也一律不计入有效耗时。"
        ),
        "p95_method": "nearest-rank：升序第 ceil(0.95*n) 个（1-based），不插值；样本少时 p95 可能等于最大值。",
        "median_method": "奇数取中位；偶数取中间两个的算术平均。",
        "latency_validity_gate": "terminal_outcome_known AND outcome!=timeout AND tts.requested=true AND tts.first_valid_chunk_received=true",
    }
    for metric_key, field, definition in LATENCY_METRICS:
        vals: List[float] = []
        observed_ids: List[str] = []
        missing_detail: Counter = Counter()
        no_first_chunk_n = 0
        for s in states:
            tref = s["task_id"]
            if not s["attempted"]:
                missing_detail["no_attempt_record"] += 1
                continue
            if not s["scored"]:
                missing_detail["attempted_without_terminal_outcome"] += 1
                continue
            rec = s["selected"]
            timings = rec.get("timings")
            raw = timings.get(field) if isinstance(timings, dict) else None
            tts = rec.get("tts")
            if metric_key == "ttfa_tts_request_to_first_valid_chunk":
                if (
                    isinstance(tts, dict)
                    and tts.get("requested") is True
                    and tts.get("first_valid_chunk_received") is False
                ):
                    no_first_chunk_n += 1
            # ---- 先校验首包有效状态（独立于填了什么数值；0ms 也不能绕过） ----
            gate_reason: Optional[str] = None
            if s["outcome"] == "timeout":
                gate_reason = "terminal_timeout_no_latency"
            elif not isinstance(tts, dict):
                gate_reason = "tts_state_missing"
            elif tts.get("requested") is not True:
                gate_reason = "tts_not_requested"
            elif tts.get("first_valid_chunk_received") is False:
                gate_reason = "no_first_chunk"
            elif tts.get("first_valid_chunk_received") is not True:
                gate_reason = "first_chunk_state_missing"
            if gate_reason is not None:
                missing_detail[gate_reason] += 1
                if raw is not None:
                    code = (
                        "TIMING_IGNORED_TERMINAL_FAILURE"
                        if gate_reason == "terminal_timeout_no_latency"
                        else "TIMING_IGNORED_NO_VALID_FIRST_CHUNK"
                    )
                    _add_anomaly(
                        anomalies, code, tref,
                        f"timings.{field}={raw!r} 被忽略（{gate_reason}）：无有效首包/失败记录不得计入有效耗时，"
                        "保持缺失，不按 0ms 统计",
                    )
                continue
            if raw is None:
                missing_detail["not_observed_or_not_applicable"] += 1
            elif _valid_nonneg_number(raw):
                vals.append(raw)
                observed_ids.append(tref)
            else:
                missing_detail["invalid_value"] += 1
                _add_anomaly(anomalies, "INVALID_TIMING_VALUE", tref,
                             f"timings.{field}={raw!r} 不是非负有限数值；作缺失处理")
        block: Dict[str, Any] = {
            "field": field,
            "definition": definition,
            "unit": "ms",
            "status": METRIC_STATUS,
            "planned_tasks": len(states),
            "observed_n": len(vals),
            "missing_n": len(states) - len(vals),
            "missing_detail": {k: missing_detail[k] for k in sorted(missing_detail)},
            "median": _median(vals),
            "p95": _p95_nearest_rank(vals),
            "min": min(vals) if vals else None,
            "max": max(vals) if vals else None,
            "observed_task_ids": observed_ids,
            "first_chunk_state_required": True,
        }
        if metric_key == "ttfa_tts_request_to_first_valid_chunk":
            block["no_first_chunk_n"] = no_first_chunk_n
            block["no_first_chunk_definition"] = (
                "仅口径①统计：最终尝试 tts.requested=true 且 tts.first_valid_chunk_received=false 的计划题数；"
                "无首包不填 0ms，已包含在 missing_n 内；即使记录把耗时写成 0ms，也不计入 observed_n。"
            )
        latency_section[metric_key] = block

    # ---- 免手操完成率（两种定义分列） ----
    voice_states = [s for s in states if s["input_mode"] == "voice"]
    voice_denominator = len(voice_states)
    strict_flags = (
        "manual_edit", "manual_confirm", "manual_box_select",
        "keyboard_typed", "human_takeover", "text_fallback",
    )
    keyboard_flags = ("keyboard_typed", "text_fallback")
    strict_ids: List[str] = []
    keyboard_ids: List[str] = []
    missing_interaction_for_strict: List[str] = []
    missing_interaction_for_keyboard: List[str] = []
    event_counts: Counter = Counter()

    def _is_false(v: Any) -> bool:
        return v is False

    for s in voice_states:
        if not s["scored"]:
            continue
        tref = s["task_id"]
        rec = s["selected"]
        interaction = rec.get("interaction")
        if not isinstance(interaction, dict):
            if s["outcome"] == "correct":
                missing_interaction_for_strict.append(tref)
                missing_interaction_for_keyboard.append(tref)
            continue
        # 事件计数（仅终态可判定的最终尝试）
        if interaction.get("manual_edit") is True:
            event_counts["manual_edit_tasks"] += 1
        if interaction.get("manual_confirm") is True:
            event_counts["manual_confirm_tasks"] += 1
        if interaction.get("manual_box_select") is True:
            event_counts["manual_box_select_tasks"] += 1
        if interaction.get("keyboard_typed") is True:
            event_counts["keyboard_typed_tasks"] += 1
        if interaction.get("human_takeover") is True:
            event_counts["human_takeover_tasks"] += 1
        voc = interaction.get("voice_only_clarification_events", 0)
        if isinstance(voc, int) and not isinstance(voc, bool) and voc > 0:
            no_manual = all(interaction.get(f) is False for f in strict_flags)
            if no_manual:
                event_counts["voice_only_clarification_tasks"] += 1
        if interaction.get("text_fallback") is True:
            event_counts["text_fallback_tasks"] += 1
        if interaction.get("browser_tts_fallback") is True:
            event_counts["browser_tts_fallback_tasks"] += 1

        if s["outcome"] != "correct":
            continue
        s_vals = [interaction.get(f) for f in strict_flags]
        if all(isinstance(v, bool) for v in s_vals):
            if all(_is_false(v) for v in s_vals):
                strict_ids.append(tref)
        else:
            missing_interaction_for_strict.append(tref)
        k_vals = [interaction.get(f) for f in keyboard_flags]
        if all(isinstance(v, bool) for v in k_vals):
            if all(_is_false(v) for v in k_vals):
                keyboard_ids.append(tref)
        else:
            missing_interaction_for_keyboard.append(tref)

    event_keys = (
        "manual_edit_tasks", "manual_confirm_tasks", "manual_box_select_tasks",
        "keyboard_typed_tasks", "human_takeover_tasks",
        "voice_only_clarification_tasks", "text_fallback_tasks",
        "browser_tts_fallback_tasks",
    )
    hands_free: Dict[str, Any] = {
        "status": METRIC_STATUS,
        "denominator": {
            "definition": "纳入评测的语音任务计划数：plan 中 input_mode=voice 且 included_in_evaluation!=false；含失败/拒答/超时/缺失。",
            "n": voice_denominator,
        },
        "definitions": {
            "strict_no_manual_action": {
                "definition": (
                    "严格定义：任务正确，且 manual_edit、manual_confirm、manual_box_select、keyboard_typed、"
                    "human_takeover、text_fallback 全部显式为 false；纯语音澄清与浏览器 TTS 兜底不算手操。"
                ),
                "numerator": len(strict_ids),
                "denominator": voice_denominator,
                "rate": _safe_rate(len(strict_ids), voice_denominator),
                "numerator_task_ids": strict_ids,
                "correct_tasks_with_missing_interaction_observation": missing_interaction_for_strict,
            },
            "no_keyboard_typing": {
                "definition": (
                    "无需键盘定义：任务正确，且 keyboard_typed=false 且 text_fallback=false；"
                    "允许点击确认、框选、纯语音澄清；浏览器 TTS 兜底不算手操。"
                ),
                "numerator": len(keyboard_ids),
                "denominator": voice_denominator,
                "rate": _safe_rate(len(keyboard_ids), voice_denominator),
                "numerator_task_ids": keyboard_ids,
                "correct_tasks_with_missing_interaction_observation": missing_interaction_for_keyboard,
            },
        },
        "event_counts": {k: event_counts.get(k, 0) for k in event_keys},
        "event_counts_scope": "仅纳入的最终尝试且终态可判定；交互字段缺失不推定 false，正确题缺交互观测不计入分子。",
        "notes": "拒答/超时/缺失仍是分母的一部分，但绝不计入分子；未观测字段不填 false。",
    }

    # ---- 账本实扣字节；语音单列 ----
    image_vals: List[int] = []
    speech_vals: List[int] = []
    image_missing: Counter = Counter()
    speech_missing: Counter = Counter()
    ignored_non_gateway = 0
    # #271 P1：以下内部 key 全部是 (condition_id, question_id) 二元组；展示串只在输出时生成。
    over_budget_keys: List[Tuple[str, str]] = []
    over_budget_key_set: set = set()
    exactly_at_limit_keys: List[Tuple[str, str]] = []
    observed_image_budget_keys: List[Tuple[str, str]] = []
    budget_observed_bytes: List[int] = []
    budget_audit_attempts: List[Dict[str, Any]] = []

    # ---- 独立预算审计（不依赖答题终态）：所有纳入尝试，含非最终尝试与无终态记录 ----
    for key in plan_included_order:
        entry = plan_index[key]
        for rec in attempts_by_key.get(key, []):
            ledger = rec.get("ledger")
            if not isinstance(ledger, dict) or ledger.get("source") != "gateway_ledger":
                continue
            v = ledger.get("image_charged_bytes")
            if not _valid_nonneg_int(v):
                continue
            over = v > entry["budget_bytes"] or v > VISION_BUDGET_CAP_BYTES
            budget_audit_attempts.append({
                # #174 P1：任务标识统一为 (condition_id, question_id)，A/B 同题不能合并计数。
                "task_id": entry["task_id"],
                "condition_id": entry["condition_id"],
                "question_id": entry["question_id"],
                "attempt_no": rec.get("attempt_no"),
                "final_attempt": rec.get("final_attempt") is True,
                "outcome": rec.get("outcome") if rec.get("outcome") in OUTCOMES else None,
                "image_charged_bytes": v,
                "budget_bytes": entry["budget_bytes"],
                "over_budget": over,
            })
            if over:
                _add_anomaly(
                    anomalies, "OVER_BUDGET_IMAGE_BYTES", entry["task_id"],
                    f"视觉账本实扣 {v}B > 预算 {entry['budget_bytes']}B 或硬上限 {VISION_BUDGET_CAP_BYTES}B "
                    f"(attempt_no={rec.get('attempt_no')!r}, final_attempt={rec.get('final_attempt') is True}, "
                    f"outcome={rec.get('outcome')!r})；预算违规检查独立于答题终态，必须告警",
                )

    for s in states:
        skey = s["key"]
        tref = s["task_id"]  # 仅展示 / anomaly 文本
        if not s["attempted"]:
            image_missing["no_attempt_record"] += 1
            speech_missing["no_attempt_record"] += 1
            continue
        rec = s["selected"]
        if rec is None:
            image_missing["attempted_without_terminal_outcome"] += 1
            speech_missing["attempted_without_terminal_outcome"] += 1
            continue
        scored = s["scored"]
        if not scored:
            image_missing["attempted_without_terminal_outcome"] += 1
            speech_missing["attempted_without_terminal_outcome"] += 1
        ledger = rec.get("ledger")
        if not isinstance(ledger, dict):
            if scored:
                image_missing["ledger_missing_or_not_gateway"] += 1
                speech_missing["ledger_missing_or_not_gateway"] += 1
            if ledger is not None:
                _add_anomaly(anomalies, "INVALID_LEDGER", tref, "ledger 不是对象；按缺失处理")
            continue
        if ledger.get("source") != "gateway_ledger":
            ignored_non_gateway += 1
            if scored:
                image_missing["ledger_missing_or_not_gateway"] += 1
                speech_missing["ledger_missing_or_not_gateway"] += 1
            _add_anomaly(
                anomalies, "LEDGER_SOURCE_NOT_GATEWAY", tref,
                f"ledger.source={ledger.get('source')!r} 不是 gateway_ledger；不采用任何自算/文件大小估算，按缺失处理",
            )
            continue
        img = ledger.get("image_charged_bytes")
        if _valid_nonneg_int(img):
            # 预算观察：只要最终尝试有网关实扣，不论 outcome 是否有效终态都要检查
            observed_image_budget_keys.append(skey)
            budget_observed_bytes.append(img)
            if img > s["budget_bytes"] or img > VISION_BUDGET_CAP_BYTES:
                if skey not in over_budget_key_set:
                    over_budget_key_set.add(skey)
                    over_budget_keys.append(skey)
            elif img == s["budget_bytes"]:
                exactly_at_limit_keys.append(skey)
            if scored:
                image_vals.append(img)  # 描述性合计只取有终态的有效最终尝试
        else:
            if scored:
                image_missing["image_value_missing_or_invalid"] += 1
            if img is not None:
                _add_anomaly(anomalies, "INVALID_IMAGE_BYTES", tref,
                             f"image_charged_bytes={img!r} 不是非负整数；按缺失处理")
        sp = ledger.get("speech_charged_bytes")
        if _valid_nonneg_int(sp):
            if scored:
                speech_vals.append(sp)
        else:
            if scored:
                speech_missing["speech_value_missing_or_invalid"] += 1
            if sp is not None:
                _add_anomaly(anomalies, "INVALID_SPEECH_BYTES", tref,
                             f"speech_charged_bytes={sp!r} 不是非负整数或 null；按缺失处理")

    def byte_summary(vals: Sequence[int], missing_detail: Counter, planned_n: int) -> Dict[str, Any]:
        return {
            "unit": "bytes",
            "planned_tasks": planned_n,
            "observed_n": len(vals),
            "missing_n": planned_n - len(vals),
            "sum": sum(vals) if vals else None,
            "min": min(vals) if vals else None,
            "max": max(vals) if vals else None,
            "median": _median(vals),
            "missing_detail": {k: missing_detail[k] for k in sorted(missing_detail)},
        }

    ledger_block: Dict[str, Any] = {
        "status": METRIC_STATUS,
        "rule": (
            "只认最终尝试中的 ledger 且 source=gateway_ledger；image_charged_bytes 为视觉实扣，"
            "speech_charged_bytes 为语音实扣、单列，不计入 10KB 视觉预算；"
            "不读取任何文件大小/Base64 长度字段；缺失保持 missing，不填 0。"
            "字节合计只取有终态的有效最终尝试；预算上限校验独立于答题终态，另见 budget.independent_audit。"
        ),
        "ignored_non_gateway_ledger_records": ignored_non_gateway,
        "image_bytes": {
            **byte_summary(image_vals, image_missing, len(states)),
            "note": "视觉账本实扣字节合计（含缩略图/局部图/元数据/缓存，以网关账本为准）。",
        },
        "speech_bytes": {
            **byte_summary(speech_vals, speech_missing, len(states)),
            "note": "语音流量单列，不计入 10240B 视觉预算；只取账本 speech_charged_bytes，缺失不填 0。",
        },
        "budget": {
            "budget_source": "plan.budget_bytes",
            "absolute_visual_budget_cap_bytes": VISION_BUDGET_CAP_BYTES,
            "task_identity": (
                "内部 key=(condition_id, question_id) 二元组（同一题在 A/B 两个条件各算一个任务）；"
                "condition_id::question_id 拼接串仅用于展示，可能碰撞，绝不用于去重/分组/计数"
            ),
            "over_budget_rule": (
                "视觉账本实扣只要 > plan.budget_bytes 或 > 项目硬上限 10240B，就记超预算；"
                "该检查独立于答题终态（outcome=null/timeout/未知也检查），并覆盖所有纳入尝试（含非最终尝试）。"
            ),
            "limit_bytes_values": sorted({s["budget_bytes"] for s in states}),
            "observed_image_tasks": len(observed_image_budget_keys),
            "over_budget_n": len(over_budget_keys),
            "over_budget_task_ids": [task_ref(c, q) for c, q in over_budget_keys],
            "over_budget_task_keys": [[c, q] for c, q in over_budget_keys],
            "exactly_at_limit_n": len(exactly_at_limit_keys),
            "exactly_at_limit_task_ids": [task_ref(c, q) for c, q in exactly_at_limit_keys],
            "exactly_at_limit_task_keys": [[c, q] for c, q in exactly_at_limit_keys],
            "at_or_below_limit_n": len(observed_image_budget_keys) - len(over_budget_keys),
            "max_image_charged_bytes": max(budget_observed_bytes) if budget_observed_bytes else None,
            "missing_ledger_n": len(states) - len(observed_image_budget_keys),
            "independent_audit": {
                "rule": (
                    "遍历全部纳入尝试（含 final_attempt=false、被重试替代、outcome=null/timeout/未知）；"
                    "只要 ledger.source=gateway_ledger 且 image_charged_bytes > plan.budget_bytes 或 > 10240B 硬上限，"
                    "就写 OVER_BUDGET_IMAGE_BYTES 异常并记入 over_budget_attempts；不因无终态而跳过。"
                ),
                "scope": "all_eligible_attempts_including_non_final_and_non_terminal",
                "observed_attempts_n": len(budget_audit_attempts),
                "over_budget_attempts_n": sum(1 for b in budget_audit_attempts if b["over_budget"]),
                "over_budget_attempts": [b for b in budget_audit_attempts if b["over_budget"]],
                "over_budget_task_ids": [
                    task_ref(c, q)
                    for c, q in sorted({
                        (b["condition_id"], b["question_id"])
                        for b in budget_audit_attempts if b["over_budget"]
                    })
                ],
                "over_budget_task_keys": [
                    [c, q]
                    for c, q in sorted({
                        (b["condition_id"], b["question_id"])
                        for b in budget_audit_attempts if b["over_budget"]
                    })
                ],
            },
        },
    }

    # ---- 汇总报告 ----
    notice = (
        "synthetic_fixture 反例自测的模拟统计场景：全部为合成夹具，不是正式实验、不是实测，不得引用为成绩。"
        if synthetic_fixture
        else "正式模式：仅对给定记录按暂定口径复算；口径未获团队确认，不代表已验收。"
    )
    report: Dict[str, Any] = {
        "report_schema": SUMMARY_SCHEMA,
        "generated_by": "benchmark/summarize.py",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "mode": "fixture_selftest_simulated_scenario" if synthetic_fixture else "formal_only",
        "synthetic_fixture": synthetic_fixture,
        "non_formal": synthetic_fixture,
        "notice": notice,
        "metric_status": METRIC_STATUS,
        "run_batch": run_batch,
        "data_version": data_version,
        "record_accounting": record_accounting,
        "task_accuracy": task_accuracy,
        "term_cer": term_block,
        "latency": latency_section,
        "hands_free_completion": hands_free,
        "ledger_charged_bytes": ledger_block,
        "anomalies": anomalies,
        "task_identity": {
            "definition": "(condition_id, question_id)",
            "display_format": "condition_id::question_id（仅展示，可能碰撞；不用于内部 key）",
            "internal_key": "(condition_id, question_id) tuple",
            "binary_keys_in_budget": ["over_budget_task_keys", "exactly_at_limit_task_keys",
                                      "independent_audit.over_budget_task_keys"],
            "note": (
                "#174/#271 P1：任务准确率、耗时/免手操任务 id、超预算与合规计数、独立审计都按 "
                "(condition_id, question_id) 二元组唯一标识；同一道题在 A/B 两个条件下是两个任务；"
                "condition_id 或 question_id 本身含 '::' 时展示串可能相同，但计数不受影响。"
            ),
        },
        "formal_whitelist": {
            "applied": formal_mode,
            "rule": (
                "正式模式（未加 --fixture-selftest）采用严格白名单：显式正式集 + 真实来源 + 非 synthetic/non_formal；"
                "included_in_formal_stats 必须严格等于 true；字段缺失、字符串冒充布尔、标记冲突、"
                "input_mode 与 plan 冲突、非正式标记任一出现即排除，不默认放行。"
            ),
            "plan_row_must_explicitly_have": {
                "split": "eval_test 或 test（eval_test 归一为 test）",
                "non_formal": False,
                "synthetic_fixture": False,
                "is_synthetic/synthetic_audio": "不得为 true",
                "source/audio_source/input_audio_source": "不得是合成来源",
                "included_in_formal_stats": "必须严格为 true（缺失/false/字符串伪布尔都排除）",
                "counts_as_formal/counts_in_formal_stats": "若给出必须严格为 true；false/字符串均排除",
            },
            "record_must_explicitly_have": {
                "split": "eval_test 或 test",
                "non_formal": False,
                "synthetic_fixture": False,
                "is_synthetic": False,
                "input_audio_source": "voice 题必须 human_recorded；audio_source 是它的兼容别名，两者都写必须一致",
                "input_mode": "必须与 plan.input_mode 完全一致；冲突记录 -> excluded_by_reason.input_mode_conflict",
                "execution_mode": "live",
                "record_kind": "live_measurement",
                "included_in_formal_stats": "必须严格为 true（缺失/false/字符串伪布尔都排除）",
                "counts_as_formal/counts_in_formal_stats": "若给出必须严格为 true；false/字符串均排除",
            },
            "exclusion_behavior": (
                "不满足白名单的行逐条排除并计数（record_accounting.excluded_by_reason），不进正式分子/分母；"
                "plan 行不满足则整题排除并计数 plan_rows_excluded_by_formal_whitelist；"
                "plan 被排除时其记录仍做记录级排除分类并计入 excluded_by_reason，同时计入 records_for_excluded_plan_tasks；"
                "任一输入行 synthetic_fixture=true 仍整批 exit 2 拒绝正式模式。"
            ),
        },
        "pending_team_decisions": [
            "任务准确率：拒答/超时/缺失的计分规则及分母；答案匹配、单位换算与容差。",
            "术语 CER：术语标注范围、规范化规则、是否采用人工改写前文本（本脚本现固定为改写前）。",
            "TTFA：三种口径各自的起止事件、时钟来源、失败/超时是否纳入统计。",
            "免手操完成率：两种定义措辞、分母口径、浏览器 TTS 兜底/纯语音澄清是否计入。",
            "账本：网关实扣与缓存扣费规则、预算边界；语音单列（本脚本现单列）。",
            "记录字段/事件名/错误码与三号位正式契约对齐；本脚本使用临时离线字段名。",
        ],
    }
    return report


def build_report(plan_path: str, records_path: str, fixture_selftest: bool) -> Dict[str, Any]:
    plan_rows, plan_hash = _load_jsonl(plan_path, "plan")
    record_rows, record_hash = _load_jsonl(records_path, "records")
    report = summarize(plan_rows, record_rows, fixture_selftest=fixture_selftest)
    report["inputs"] = {
        "plan": {"path": str(plan_path), "sha256": plan_hash},
        "records": {"path": str(records_path), "sha256": record_hash},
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
        description="LastPixel benchmark 离线统计汇总（标准库；按逐题记录复算；不调用语音服务）"
    )
    ap.add_argument("--plan", required=True, help="计划 plan JSONL")
    ap.add_argument("--records", required=True, help="逐题尝试记录 records JSONL")
    ap.add_argument("--out", help="汇总 JSON 输出路径")
    ap.add_argument(
        "--fixture-selftest",
        action="store_true",
        help="仅用于 synthetic_fixture 夹具自测；输出仍标非正式，不是正式统计",
    )
    args = ap.parse_args(argv)

    try:
        report = build_report(args.plan, args.records, args.fixture_selftest)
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
            print(f"写汇总失败：{exc}", file=sys.stderr)
            return 2

    if report["synthetic_fixture"]:
        print("⚠ synthetic_fixture｜非正式夹具自测场景，不是正式统计，不是实测。")
    a = report["task_accuracy"]["overall"]
    print(
        "任务准确率（暂定）：planned={planned} attempted={attempted} correct={correct} "
        "wrong={wrong} abstain={abstain} timeout={timeout} missing={missing}".format(**a)
    )
    for name in ("accuracy_all_planned", "accuracy_attempted", "accuracy_scored"):
        print(f"  {name} = {a[name]!r}")
    tc = report["term_cer"]["overall"]
    print(f"术语 CER（暂定）：{tc['edits']}/{tc['reference_chars']} = {tc['cer']!r}；S={tc['substitutions']} D={tc['deletions']} I={tc['insertions']}")
    for k in ("ttfa_tts_request_to_first_valid_chunk", "ttfa_answer_complete_to_first_audible", "end_to_end_total"):
        b = report["latency"][k]
        extra = f" no_first_chunk_n={b['no_first_chunk_n']}" if k == "ttfa_tts_request_to_first_valid_chunk" else ""
        print(f"{k}（暂定，ms）：n={b['observed_n']} missing={b['missing_n']} median={b['median']!r} p95={b['p95']!r}{extra}")
    hf = report["hands_free_completion"]
    for k in ("strict_no_manual_action", "no_keyboard_typing"):
        d = hf["definitions"][k]
        print(f"免手操（暂定）{k}：{d['numerator']}/{d['denominator']} = {d['rate']!r}")
    led = report["ledger_charged_bytes"]
    print(
        "账本实扣（暂定）：image_sum={img!r} bytes n={n} missing={m}；speech_sum={sp!r} bytes n={sn} missing={sm}".format(
            img=led["image_bytes"]["sum"], n=led["image_bytes"]["observed_n"], m=led["image_bytes"]["missing_n"],
            sp=led["speech_bytes"]["sum"], sn=led["speech_bytes"]["observed_n"], sm=led["speech_bytes"]["missing_n"],
        )
    )
    if report["anomalies"]:
        print("数据质量异常（不影响已明示口径的复算；详见 anomalies）：", [x["code"] for x in report["anomalies"]])
    if args.out:
        print(f"汇总：{args.out}")
    print("提示：全部统计口径为「暂定，待团队确认」；未调用任何语音服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
