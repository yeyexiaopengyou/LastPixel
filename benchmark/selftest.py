#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜benchmark 离线自测（仅标准库）。

跑法：在正式工作区根目录执行  python benchmark\\selftest.py
本自测的统计与反例全部使用 benchmark/fixtures/ 下的 synthetic_fixture 合成夹具；
仅另外以只读方式校验当前真实 datasets 清单（26 图/72 题/53 录音，不修改 datasets/）。
它验证的是“校验脚本/汇总脚本/反例夹具”本身，不是生产语音代码，不是正式实验，
没有调用任何语音 API，也没有真实 60 题/真人录音参与。
"""
from __future__ import annotations

import copy
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent          # .../benchmark
WORKSPACE = ROOT.parent                         # .../香江黑客松——正式项目
FIX = ROOT / "fixtures"
RES = ROOT / "results"
RES.mkdir(parents=True, exist_ok=True)

from summarize import (  # noqa: E402
    InputProblem,
    edit_operation_counts,
    summarize as summarize_rows,
)
from validate_data import _load_rows as load_manifest_rows, validate as validate_rows  # noqa: E402
from eval_inputs import (  # noqa: E402
    OFFLINE_GRADING_ONLY_FIELDS,
    build_eval_inputs,
    to_plan_row,
    to_record_base,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def rel(path: Path) -> str:
    return path.resolve().relative_to(WORKSPACE.resolve()).as_posix()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{lineno} not object")
        rows.append(obj)
    return rows


CHECKS: List[Dict[str, Any]] = []


def check(cid: str, ok: bool, detail: str) -> bool:
    ok = bool(ok)
    CHECKS.append({"id": cid, "ok": ok, "detail": detail})
    print(("[PASS] " if ok else "[FAIL] ") + cid + " | " + detail)
    return ok


def is_close(actual: Any, expected: float) -> bool:
    return isinstance(actual, (int, float)) and not isinstance(actual, bool) and math.isclose(
        float(actual), float(expected), rel_tol=0.0, abs_tol=1e-12
    )


def run_script(script: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(WORKSPACE),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


SUBPROCESS_COMMANDS: List[Dict[str, Any]] = []


def run_and_log(script: Path, *args: str, label: str) -> subprocess.CompletedProcess:
    cp = run_script(script, *args)
    SUBPROCESS_COMMANDS.append({
        "label": label,
        "command": " ".join([rel(script), *args]),
        "returncode": cp.returncode,
    })
    return cp


def main() -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("=" * 78)
    print("LastPixel benchmark 离线自测｜全部为 synthetic_fixture 夹具，非正式实测")
    print("=" * 78)

    # ======================================================================
    # 1) 夹具标记与内容 lint（读法金标准 / 误纠反例 / 异常清单）
    # ======================================================================
    json_files = sorted(FIX.rglob("*.json"))
    jsonl_files = sorted(FIX.rglob("*.jsonl"))
    bad_marked: List[str] = []
    for p in json_files:
        try:
            obj = read_json(p)
            if not (obj.get("synthetic_fixture") is True and obj.get("non_formal") is True):
                bad_marked.append(str(p.relative_to(FIX)))
        except Exception as exc:
            bad_marked.append(f"{p.relative_to(FIX)} ({exc})")
    for p in jsonl_files:
        try:
            rows = read_jsonl(p)
            if not rows or not all(
                r.get("synthetic_fixture") is True and r.get("non_formal") is True for r in rows
            ):
                bad_marked.append(str(p.relative_to(FIX)))
        except Exception as exc:
            bad_marked.append(f"{p.relative_to(FIX)} ({exc})")
    check(
        "all_fixture_files_marked_synthetic_nonformal",
        not bad_marked,
        f"{len(json_files)} 个 JSON + {len(jsonl_files)} 个 JSONL 全部带 synthetic_fixture/non_formal；坏文件={bad_marked}",
    )

    rg = read_json(FIX / "readings_gold.json")
    gold = rg.get("gold_cases", [])
    literals = [g.get("original_answer", {}).get("literal") for g in gold]
    expected_literals = ["12.36V", "-0.05 A", "3.30 V", "STM32F103", "CH02"]
    check(
        "reading_gold_exact_five_inputs",
        literals == expected_literals,
        f"五类输入字面量={literals}",
    )
    gold_shape_ok = len(gold) == 5 and len({g.get("case_id") for g in gold}) == 5
    for g in gold:
        spoken = g.get("spoken_expected_provisional", "")
        gold_shape_ok = gold_shape_ok and bool(spoken) and bool(g.get("protected_invariants"))
        gold_shape_ok = gold_shape_ok and g.get("original_must_remain") == g["original_answer"]["literal"]
        gold_shape_ok = gold_shape_ok and all(bad != spoken for bad in g.get("forbidden_spoken_examples", []))
    check("reading_gold_fixture_shape_ok", gold_shape_ok, "每条均有暂定读法、原答案保留要求、不变量与禁止示例")

    by_lit = {g["original_answer"]["literal"]: g for g in gold}
    inv_ok = (
        by_lit["12.36V"]["spoken_expected_provisional"] == "十二点三六伏"
        and by_lit["-0.05 A"]["spoken_expected_provisional"].startswith("负")
        and "零点零五" in by_lit["-0.05 A"]["spoken_expected_provisional"]
        and "三零" in by_lit["3.30 V"]["spoken_expected_provisional"]
        and by_lit["STM32F103"]["spoken_expected_provisional"].replace(" ", "") == "STM三二F一零三"
        and by_lit["CH02"]["spoken_expected_provisional"].replace(" ", "") == "CH零二"
    )
    check(
        "reading_gold_critical_invariants_present",
        inv_ok,
        "负号/前导零/尾零/型号字符顺序与前导零均在暂定读法中体现（仅文本金标，不是听感验收）",
    )

    groups = rg.get("miscorrection_guards", {}).get("groups", [])
    group_names = [g.get("name") for g in groups]
    group_ok = group_names == ["左/右", "有/没有", "伏/毫伏"]
    misc_cases = 0
    for g in groups:
        cases = g.get("cases", [])
        group_ok = group_ok and len(cases) >= 2
        for c in cases:
            misc_cases += 1
            group_ok = (
                group_ok
                and c.get("changed") is False
                and c.get("expected_corrected_text") == c.get("raw_transcript")
                and c.get("forbidden_corrected_text") != c.get("expected_corrected_text")
                and all(tok in c.get("expected_corrected_text", "") for tok in c.get("must_preserve", []))
            )
    check(
        "miscorrection_three_groups_guarded",
        group_ok,
        f"三组={group_names}，每组的期望=原文未改动且禁止改成易混词；反例共 {misc_cases} 条",
    )

    ac = read_json(FIX / "anomaly_cases.json")
    cases = ac.get("cases", [])
    required_categories = {
        "empty_audio", "silence", "corrupt_audio", "timeout", "disconnect",
        "repeated_interruption", "two_sessions_same_turn_id", "late_asr_after_manual_edit",
        "tts_failure_before_first_chunk", "tts_failure_after_first_chunk",
    }
    categories = {c.get("category") for c in cases}
    check(
        "anomaly_checklist_required_categories_present",
        required_categories.issubset(categories),
        f"覆盖必列 {len(required_categories)} 类；清单共 {len(cases)} 条，额外含 {sorted(categories - required_categories)}",
    )
    checklist_ok = bool(cases) and all(
        c.get("status") == "checklist_only_not_executed"
        and c.get("synthetic_fixture") is True
        and c.get("non_formal") is True
        and bool(c.get("expected_semantics"))
        and bool(c.get("must_not"))
        and "actual_result" not in c and "passed" not in c
        for c in cases
    )
    check(
        "anomaly_checklist_is_only_checklist_not_results",
        checklist_ok,
        "所有用例 status=checklist_only_not_executed，无伪造 passed/actual_result；尚未对生产代码执行",
    )

    # ======================================================================
    # 2) 数据校验脚本：干净夹具应通过，泄漏夹具应被拦截
    # ======================================================================
    clean_dir = FIX / "dataset_clean"
    leak_dir = FIX / "dataset_leak"
    clean_out = RES / "validate_clean.json"
    leak_out = RES / "validate_leak.json"

    cp = run_and_log(
        ROOT / "validate_data.py",
        "--images", rel(clean_dir / "images.jsonl"),
        "--questions", rel(clean_dir / "questions.jsonl"),
        "--audio", rel(clean_dir / "audio.jsonl"),
        "--out", rel(clean_out),
        label="validate_clean",
    )
    check("validate_clean_exit_0", cp.returncode == 0, f"exit={cp.returncode} stderr={cp.stderr.strip()[:160]!r}")
    clean = read_json(clean_out)
    check(
        "validate_clean_ok_and_counts",
        clean.get("ok") is True and clean.get("error_count") == 0
        and clean["stats"]["images_total"] == 5 and clean["stats"]["questions_total"] == 5
        and clean["stats"]["audio_total"] == 5,
        f"ok={clean.get('ok')} errors={clean.get('error_count')} counts=5/5/5",
    )
    check(
        "validate_clean_group_intersection_zero",
        clean["stats"]["source_groups"]["dev_test_intersection"] == [],
        f"dev/test 同源组交集={clean['stats']['source_groups']['dev_test_intersection']}",
    )
    check(
        "validate_clean_filename_check_ran_and_passed",
        clean["stats"]["filenames_checked"] == 10 and clean["stats"]["filename_sensitive_hits"] == []
        and clean["checks"]["filenames_safe_and_nonsemantic"]["ok"] is True,
        f"检查了 {clean['stats']['filenames_checked']} 个文件名，敏感命中 0",
    )
    check(
        "validate_clean_synthetic_debug_allowed_but_not_formal",
        clean["synthetic_fixture"] is True and clean["non_formal"] is True
        and clean["stats"]["splits"]["audio"]["debug"] == 1
        and clean["checks"]["synthetic_not_in_formal"]["ok"] is True,
        "clean 夹具的 debug 合成音频被允许；dev/test 未见合成样本；整份报告仍标非正式夹具",
    )

    cp = run_and_log(
        ROOT / "validate_data.py",
        "--images", rel(leak_dir / "images.jsonl"),
        "--questions", rel(leak_dir / "questions.jsonl"),
        "--audio", rel(leak_dir / "audio.jsonl"),
        "--out", rel(leak_out),
        label="validate_leak",
    )
    leak = read_json(leak_out)
    check(
        "validate_leak_exit_1_and_not_ok",
        cp.returncode == 1 and leak.get("ok") is False and leak.get("error_count", 0) > 0,
        f"exit={cp.returncode} ok={leak.get('ok')} error_count={leak.get('error_count')}",
    )
    expected_leak_codes = {
        "E_GROUP_OVERLAP", "E_FILENAME_SENSITIVE_TOKEN", "E_FILENAME_NOT_ALLOWLISTED",
        "E_QUESTION_SPLIT_MISMATCH", "E_AUDIO_SPLIT_MISMATCH",
        "E_AUDIO_SHARED_CROSS_SPLIT", "E_AUDIO_SHARED_BY_MULTIPLE_QUESTIONS",
        "E_AUDIO_QUESTION_MISMATCH", "E_AUDIO_IMAGE_MISMATCH",
        "E_SYNTHETIC_IN_FORMAL", "E_UNKNOWN_IMAGE",
    }
    actual_leak_codes = {e.get("code") for e in leak.get("errors", [])}
    check(
        "validate_leak_caught_expected_codes",
        actual_leak_codes == expected_leak_codes,
        f"命中码={sorted(actual_leak_codes)}",
    )
    check(
        "validate_leak_required_three_checks_failed",
        leak["checks"]["dev_test_source_group_disjoint"]["ok"] is False
        and leak["checks"]["filenames_safe_and_nonsemantic"]["ok"] is False
        and leak["checks"]["synthetic_not_in_formal"]["ok"] is False,
        "同源组跨 dev/test、敏感文件名、合成样本进 test 三项均被拦下",
    )

    # 追加覆盖校验器的其他负分支（仍全是 synthetic_fixture 行）
    base_img = {
        "image_id": "IMG-T-01", "filename": "IMG-LAB-93.jpg", "split": "dev",
        "source_group_id": "SG-T-01", "synthetic_fixture": True, "non_formal": True,
    }
    base_q = {
        "question_id": "Q-T-01", "image_id": "IMG-T-01", "split": "dev",
        "audio_id": "AUD-T-01", "synthetic_fixture": True, "non_formal": True,
    }
    base_a = {
        "audio_id": "AUD-T-01", "filename": "AUD-DEV-093.wav", "split": "dev",
        "question_id": "Q-T-01", "image_id": "IMG-T-01",
        "source": "human_recorded", "synthetic_fixture": True, "non_formal": True,
    }
    base_rep = validate_rows([base_img], [base_q], [base_a])
    branches = [
        ("unsafe_filename", [dict(base_img, filename="../IMG-LAB-93.jpg")], [base_q], [base_a], "E_FILENAME_UNSAFE_PATH"),
        ("fixture_marked_formal", [dict(base_img, included_in_formal_stats=True)], [base_q], [base_a], "E_FIXTURE_MARKED_FORMAL"),
        ("duplicate_image_id", [base_img, dict(base_img)], [base_q], [base_a], "E_DUPLICATE_IMAGE_ID"),
        ("image_id_cross_split", [base_img, dict(base_img, split="test")], [base_q], [base_a], "E_IMAGE_ID_CROSS_SPLIT"),
        ("invalid_split", [base_img], [dict(base_q, question_id="Q-T-99", split="train")], [base_a], "E_INVALID_SPLIT"),
        ("unknown_audio", [base_img], [dict(base_q, question_id="Q-T-98", audio_id="AUD-NOPE")], [base_a], "E_UNKNOWN_AUDIO"),
    ]
    branch_missing: List[str] = []
    for name, imgs, qs, aud, want in branches:
        got = {e["code"] for e in validate_rows(imgs, qs, aud)["errors"]}
        if want not in got:
            branch_missing.append(f"{name}:{want}")
    check(
        "validator_base_clean_passes_and_extra_negative_branches",
        base_rep["ok"] is True and not branch_missing,
        f"最小干净样例通过={base_rep['ok']}；额外负分支缺失={branch_missing}",
    )

    # 与 Engineer 当前草模板的字段别名兼容（只读模板字段名：eval_test / scene_group_id /
    # raw_filename_sender_only / relative_path）。这几行仍是内存里的测试行，不写 datasets/。
    alias_img = {
        "image_id": "IMG-A-01", "raw_filename_sender_only": "IMG-LAB-94.jpg",
        "split": "eval_test", "scene_group_id": "SG-A-01",
        "source": "human_captured", "review_status": "pending_review",
    }
    alias_q = {
        "question_id": "Q-A-01", "image_id": "IMG-A-01", "split": "eval_test",
        "scene_group_id": "SG-A-01", "audio_id": "AUD-A-01", "audio_source": "human_recorded",
    }
    alias_a = {
        "audio_id": "AUD-A-01", "question_id": "Q-A-01", "image_id": "IMG-A-01",
        "scene_group_id": "SG-A-01", "split": "eval_test", "source": "human_recorded",
        "relative_path": "eval_test/human_recorded/AUD-EVAL-094.wav",
    }
    alias_rep = validate_rows([alias_img], [alias_q], [alias_a])
    bad_group_q = dict(alias_q, scene_group_id="SG-A-OTHER")
    bad_group_codes = {e["code"] for e in validate_rows([alias_img], [bad_group_q], [alias_a])["errors"]}
    alias_ok = (
        alias_rep["ok"] is True
        and alias_rep["stats"]["splits"]["images"]["test"] == 1
        and alias_rep["stats"]["source_groups"]["dev_test_intersection"] == []
        and "E_QUESTION_GROUP_MISMATCH" in bad_group_codes
    )
    dev_img = dict(
        alias_img, image_id="IMG-A-02", raw_filename_sender_only="IMG-LAB-95.jpg",
        split="dev", scene_group_id="SG-A-DEV",
    )
    dev_q = dict(
        alias_q, question_id="Q-A-DEV", image_id="IMG-A-02", split="dev",
        scene_group_id="SG-A-DEV", audio_id="AUD-A-02-01", audio_source="tts_synthetic",
    )
    dev_a = dict(
        alias_a, audio_id="AUD-A-02-01", question_id="Q-A-DEV", image_id="IMG-A-02",
        scene_group_id="SG-A-DEV", split="dev", source="tts_synthetic",
        relative_path="dev/tts_synthetic_non_eval/AUD-DEV-SYN-094.wav",
    )
    dev_rep = validate_rows([dev_img], [dev_q], [dev_a])
    dev_synthetic_ok = (
        dev_rep["ok"] is True
        and any(w["code"] == "W_SYNTHETIC_IN_DEV" for w in dev_rep["warnings"])
        and dev_rep["stats"]["synthetic_rows_in_formal"] == 0
    )
    check(
        "validator_engineer_draft_aliases_and_dev_synthetic_policy",
        alias_ok and dev_synthetic_ok,
        "兼容 eval_test→test、scene_group_id、raw_filename_sender_only、relative_path；"
        "dev 的 tts_synthetic 仅暂定允许调试并告警、不计正式；eval_test 中合成仍被拦",
    )

    # ---- 2.1 P2 CSV 清单：与 JSONL 干净夹具等价 ----
    csv_dir = FIX / "dataset_csv_clean"
    csv_clean_out = RES / "validate_csv_clean.json"
    cp = run_and_log(
        ROOT / "validate_data.py",
        "--images", rel(csv_dir / "images.csv"),
        "--questions", rel(csv_dir / "questions.csv"),
        "--audio", rel(csv_dir / "audio.csv"),
        "--out", rel(csv_clean_out),
        label="validate_csv_clean",
    )
    csv_clean = read_json(csv_clean_out)
    check(
        "validate_csv_clean_exit_0_and_same_counts_as_jsonl",
        cp.returncode == 0 and csv_clean.get("ok") is True and csv_clean.get("error_count") == 0
        and csv_clean["stats"]["images_total"] == 5 and csv_clean["stats"]["questions_total"] == 5
        and csv_clean["stats"]["audio_total"] == 5
        and csv_clean["stats"]["filenames_checked"] == 10,
        f"CSV（含 bool/int/JSON 单元格与 relative_path）exit={cp.returncode} ok={csv_clean.get('ok')} counts=5/5/5",
    )

    # ---- 2.2 现存 datasets/ 空白 JSON 与 CSV 模板必须都能校验通过 ----
    dataset_templates = {
        "json": {
            "images": "datasets/images/manifest.template.json",
            "questions": "datasets/images/questions.template.json",
            "audio": "datasets/audio_samples/audio_manifest.template.json",
        },
        "csv": {
            "images": "datasets/images/manifest.template.csv",
            "questions": "datasets/images/questions.template.csv",
            "audio": "datasets/audio_samples/audio_manifest.template.csv",
        },
    }
    blank_ok: Dict[str, bool] = {}
    blank_details: List[str] = []
    for fmt, paths in dataset_templates.items():
        out = RES / f"validate_datasets_blank_{fmt}.json"
        cp = run_and_log(
            ROOT / "validate_data.py",
            "--images", paths["images"], "--questions", paths["questions"],
            "--audio", paths["audio"], "--out", rel(out),
            label=f"validate_datasets_blank_{fmt}",
        )
        rep = read_json(out)
        ok = (
            cp.returncode == 0 and rep.get("ok") is True and rep.get("error_count") == 0
            and rep.get("warning_count") == 3
            and {w["code"] for w in rep.get("warnings", [])} == {"W_EMPTY_MANIFEST"}
            and all(rep["stats"][f"{role}_total"] == 0 for role in ("images", "questions", "audio"))
            and rep.get("synthetic_fixture") is False
        )
        blank_ok[fmt] = ok
        blank_details.append(f"{fmt}:exit={cp.returncode},ok={rep.get('ok')},err={rep.get('error_count')},warn={rep.get('warning_count')}")
    check(
        "validate_datasets_blank_templates_json_csv_all_pass",
        all(blank_ok.values()),
        "现存 datasets/ 空白模板 JSON/CSV 均 exit0、0 错误、3 条预期空清单警告： " + "；".join(blank_details),
    )

    # ---- 2.2.1 #174 收紧白名单后：已入库 datasets/images 的 JSON 与 CSV 清单仍必须 0 错误（只读） ----
    current_image_manifests = {
        "json": ("datasets/images/manifest.json", "datasets/images/questions.template.json",
                 "datasets/audio_samples/audio_manifest.template.json"),
        "csv": ("datasets/images/manifest.csv", "datasets/images/questions.template.csv",
                "datasets/audio_samples/audio_manifest.template.csv"),
    }
    current_img_ok = True
    current_img_details: List[str] = []
    for fmt, (img_p, q_p, a_p) in current_image_manifests.items():
        out = RES / f"validate_datasets_images_{fmt}.json"
        cp = run_and_log(
            ROOT / "validate_data.py",
            "--images", img_p, "--questions", q_p, "--audio", a_p, "--out", rel(out),
            label=f"validate_datasets_images_{fmt}",
        )
        rep = read_json(out)
        ok = (
            cp.returncode == 0 and rep.get("ok") is True and rep.get("error_count") == 0
            and rep.get("warning_count") == 2
            and {w["code"] for w in rep.get("warnings", [])} == {"W_EMPTY_MANIFEST"}
            and rep["stats"]["images_total"] >= 26
            and rep.get("synthetic_fixture") is False
        )
        current_img_ok = current_img_ok and ok
        current_img_details.append(
            f"{fmt}:images={rep['stats']['images_total']},ok={rep.get('ok')},err={rep.get('error_count')},warn={rep.get('warning_count')}"
        )
    check(
        "validate_datasets_images_manifest_json_csv_still_zero_errors",
        current_img_ok,
        "#174 收紧文件名白名单/别名/路径后，只读校验当前 datasets/images/manifest.json 与 manifest.csv："
        + "；".join(current_img_details),
    )

    # ---- 2.2.2 真实项目全量清单只读核验（三份 JSON + 三份 CSV；不是夹具，不改 datasets/） ----
    full_manifest_paths = {
        "json": {
            "images": "datasets/images/manifest.json",
            "questions": "datasets/images/questions.json",
            "audio": "datasets/audio_samples/audio_manifest.json",
        },
        "csv": {
            "images": "datasets/images/manifest.csv",
            "questions": "datasets/images/questions.csv",
            "audio": "datasets/audio_samples/audio_manifest.csv",
        },
    }
    full_real_ok = True
    full_real_details: List[str] = []
    full_real_stats: Dict[str, Any] = {}
    for fmt, paths in full_manifest_paths.items():
        out = RES / f"validate_datasets_full_{fmt}.json"
        cp = run_and_log(
            ROOT / "validate_data.py",
            "--images", paths["images"], "--questions", paths["questions"],
            "--audio", paths["audio"], "--out", rel(out),
            label=f"validate_datasets_full_{fmt}",
        )
        rep = read_json(out)
        fstats = rep.get("stats", {})
        fwarn = rep.get("warnings", [])
        fcodes = {w["code"] for w in fwarn}
        full_real_stats[fmt] = fstats
        ok = (
            cp.returncode == 0 and rep.get("ok") is True and rep.get("error_count") == 0
            and rep.get("synthetic_fixture") is False
            and fstats.get("images_total", 0) >= 26
            and fstats.get("questions_total", 0) >= 72
            and fstats.get("audio_total", 0) >= 53
            and fstats.get("splits", {}).get("questions", {}).get("test", 0) >= 60
            and fcodes <= {"W_QUESTION_WITHOUT_AUDIO"}
            and rep.get("warning_count") == len(fwarn)
        )
        full_real_ok = full_real_ok and ok
        missing_audio = fstats.get("questions_total", 0) - fstats.get("audio_total", 0)
        full_real_details.append(
            f"{fmt}:images={fstats.get('images_total')},questions={fstats.get('questions_total')},"
            f"audio={fstats.get('audio_total')},missing_audio={missing_audio},"
            f"err={rep.get('error_count')},warn={rep.get('warning_count')}({sorted(fcodes)})"
        )
    full_rows_equal = True
    for role in ("images", "questions", "audio"):
        jrows = load_manifest_rows(str(WORKSPACE / full_manifest_paths["json"][role]), role)[0]
        crows = load_manifest_rows(str(WORKSPACE / full_manifest_paths["csv"][role]), role)[0]
        if len(jrows) != len(crows):
            full_rows_equal = False
            continue
        for jrow, crow in zip(jrows, crows):
            for fld in set(jrow) | set(crow):
                jv, cv = jrow.get(fld), crow.get(fld)
                if jv == cv:
                    continue
                # CSV 空单元格常被读成 ""，JSON 缺失/null 为 None；语义上等价。
                if jv in (None, "") and cv in (None, ""):
                    continue
                full_rows_equal = False
                break
            if not full_rows_equal:
                break
        if not full_rows_equal:
            break
    check(
        "validate_datasets_full_real_json_csv_zero_errors_read_only",
        full_real_ok and full_rows_equal,
        "真实项目三份清单（不是夹具）JSON/CSV 只读校验均 exit0、0 错误；且逐角色加载后的行完全一致："
        + "；".join(full_real_details)
        + "；当前录音覆盖缺口以 W_QUESTION_WITHOUT_AUDIO 如实告警（不伪造通过覆盖）。",
    )

    # ---- 2.3 validator_regressions.json：逐条 P1/P2 反例必须被对应错误码拦下 ----
    vreg = read_json(FIX / "validator_regressions.json")
    vbase = vreg["base_clean"]
    vbase_rep = validate_rows(vbase["images"], vbase["questions"], vbase["audio"])
    check(
        "validator_regressions_base_clean_passes",
        vbase_rep["ok"] is True and vbase_rep["error_count"] == 0,
        f"一一对应（含 audio.question_id 回指）的最小干净夹具应通过；errors={[e['code'] for e in vbase_rep['errors']]}",
    )
    for case in vreg["cases"]:
        rep = validate_rows(case["images"], case["questions"], case["audio"])
        codes = {e["code"] for e in rep["errors"]}
        missing = sorted(set(case["expect_error_codes"]) - codes)
        check(
            "validator_regression__" + case["case_id"],
            rep["ok"] is False and not missing,
            f"{case['covers']}；必需错误码={case['expect_error_codes']}；缺失={missing}",
        )
    vpos_ok = True
    for pc in vreg.get("positive_controls", []):
        rep = validate_rows(pc["images"], pc["questions"], pc["audio"])
        vpos_ok = vpos_ok and rep["ok"] is True
    check(
        "validator_regression_positive_controls_still_pass",
        vpos_ok,
        "DEV-IMG-LAB-01.jpg 这类白名单无语义编号仍通过；不是一刀切拒绝所有文件名",
    )

    # ======================================================================
    # 2.3.1 #174 复审回归：录音复用、严格布尔/标记冲突、文件名字段/路径
    # ======================================================================
    vreg_174 = [c for c in vreg["cases"] if c["case_id"].startswith("V174-")]
    vreg_174_bad: List[str] = []
    for c in vreg_174:
        rep = validate_rows(c["images"], c["questions"], c["audio"])
        got = {e["code"] for e in rep["errors"]}
        missing = sorted(set(c["expect_error_codes"]) - got)
        bridge_try = build_eval_inputs(c["images"], c["questions"], c["audio"])
        export_refused = bridge_try.get("ok") is False and bridge_try.get("row_count") == 0
        if rep["ok"] is not False or missing or not export_refused:
            vreg_174_bad.append(f"{c['case_id']}(ok={rep['ok']},missing={missing},export_refused={export_refused})")
    check(
        "validator_174_new_counterexamples_blocked_and_export_refused",
        len(vreg_174) == 19 and not vreg_174_bad,
        f"#174 新增校验反例 {len(vreg_174)} 条（原 14 条→共 {len(vreg['cases'])} 条）：每条 ok=False、必需错误码齐、"
        f"build_eval_inputs 全部拒绝导出；坏条目={vreg_174_bad}",
    )

    v174_by_id = {c["case_id"]: c for c in vreg["cases"]}
    v174_reuse_rep = validate_rows(
        v174_by_id["V174-P1-AUDIO-FILE-REUSE-SAME-PATH"]["images"],
        v174_by_id["V174-P1-AUDIO-FILE-REUSE-SAME-PATH"]["questions"],
        v174_by_id["V174-P1-AUDIO-FILE-REUSE-SAME-PATH"]["audio"],
    )
    v174_hash_rep = validate_rows(
        v174_by_id["V174-P1-AUDIO-CONTENT-HASH-REUSE-MANIFEST"]["images"],
        v174_by_id["V174-P1-AUDIO-CONTENT-HASH-REUSE-MANIFEST"]["questions"],
        v174_by_id["V174-P1-AUDIO-CONTENT-HASH-REUSE-MANIFEST"]["audio"],
    )
    check(
        "validator_174_file_reuse_and_content_hash_counters",
        v174_reuse_rep["stats"]["audio_file_duplicate_count"] >= 1
        and v174_hash_rep["stats"]["audio_content_duplicate_count"] >= 1
        and v174_hash_rep["stats"]["audio_sha256_checked"] == 2,
        f"同一路径复用计数={v174_reuse_rep['stats']['audio_file_duplicate_count']}；"
        f"清单 sha256 查重计数={v174_hash_rep['stats']['audio_content_duplicate_count']}"
        f"（检查 {v174_hash_rep['stats']['audio_sha256_checked']} 条 sha256）",
    )

    # 磁盘真实文件哈希查重（两个不同路径/AUDIO ID 的占位文件字节完全相同）
    disk_dir = FIX / "audio_disk_duplicate"
    disk_out = RES / "validate_audio_disk_duplicate.json"
    cp = run_and_log(
        ROOT / "validate_data.py",
        "--images", rel(disk_dir / "images.jsonl"),
        "--questions", rel(disk_dir / "questions.jsonl"),
        "--audio", rel(disk_dir / "audio.jsonl"),
        "--out", rel(disk_out),
        label="validate_audio_disk_duplicate",
    )
    disk_rep = read_json(disk_out)
    disk_codes = {e["code"] for e in disk_rep.get("errors", [])}
    disk_stats = disk_rep.get("stats", {})
    disk_ok = (
        cp.returncode == 1 and disk_rep.get("ok") is False
        and "E_AUDIO_CONTENT_DUPLICATE" in disk_codes
        and "E_AUDIO_FILE_DUPLICATE" not in disk_codes
        and disk_stats.get("audio_disk_files_hashed") == 2
        and disk_stats.get("audio_sha256_checked") == 0
        and disk_stats.get("audio_content_duplicate_count", 0) >= 1
    )
    check(
        "validator_174_disk_sha256_duplicate_detected",
        disk_ok,
        f"磁盘占位录音文件哈希：hashed={disk_stats.get('audio_disk_files_hashed')} "
        f"manifest_sha_checked={disk_stats.get('audio_sha256_checked')} "
        f"content_duplicate={disk_stats.get('audio_content_duplicate_count')} "
        f"codes={sorted(disk_codes)} exit={cp.returncode}",
    )
    disk_rows = [load_manifest_rows(str(disk_dir / f"{role}.jsonl"), role)[0] for role in ("images", "questions", "audio")]
    disk_single_rep = validate_rows(
        [disk_rows[0][0]], [disk_rows[1][0]], [disk_rows[2][0]],
        audio_base_dir=str(disk_dir),
    )
    check(
        "validator_174_disk_sha256_single_file_positive",
        disk_single_rep["ok"] is True
        and disk_single_rep["stats"]["audio_disk_files_hashed"] == 1
        and disk_single_rep["stats"]["audio_content_duplicate_count"] == 0,
        "拆成单条 audio 后磁盘哈希检查 ran=1 且通过（不是见 sha 就报错）；同一夹具的另一半才构成内容重复",
    )

    # ---- #174 JSON + CSV 清单：audio.included_in_formal_stats=false 必须一路保留到 plan/record ----
    fe_dir = FIX / "formal_exclusion"
    fe_loaded: Dict[str, List[List[Dict[str, Any]]]] = {}
    fe_inputs: Dict[str, Dict[str, Any]] = {}
    fe_validate_ok = True
    for fmt, ext in (("json", ".json"), ("csv", ".csv")):
        fe_loaded[fmt] = [
            load_manifest_rows(str(fe_dir / f"{role}{ext}"), role)[0]
            for role in ("images", "questions", "audio")
        ]
        fe_validate_ok = fe_validate_ok and validate_rows(*fe_loaded[fmt])["ok"] is True
        fe_inputs[fmt] = build_eval_inputs(*fe_loaded[fmt])
    fe_row = fe_inputs["json"]["rows"][0] if fe_inputs["json"].get("rows") else {}
    fe_flag_ok = all(
        fe_inputs[fmt].get("ok") is True and fe_inputs[fmt].get("row_count") == 1
        for fmt in ("json", "csv")
    ) and fe_inputs["json"].get("rows") == fe_inputs["csv"].get("rows")
    fe_flag_ok = fe_flag_ok and (
        fe_row.get("included_in_formal_stats") is False
        and "included_in_formal_stats=false" in fe_row.get("formal_exclusion_markers", [])
        and "counts_as_formal=missing" in fe_row.get("formal_exclusion_markers", [])
        and fe_row.get("non_formal") is False and fe_row.get("synthetic_fixture") is False
        and fe_row.get("is_synthetic") is False
    )
    check(
        "bridge174_included_in_formal_stats_false_preserved_json_and_csv",
        fe_validate_ok and fe_flag_ok,
        "audio 行 included_in_formal_stats=false：JSON/CSV 清单均校验通过，导出的 1 条 eval input 完全一致，"
        f"保留 excluded_in_formal_stats=False / markers={fe_row.get('formal_exclusion_markers')}",
    )

    def _fe_live_record(ev: Dict[str, Any], run_batch: str, data_version: str, cond: str) -> Dict[str, Any]:
        rec = to_record_base(ev, run_batch=run_batch, data_version=data_version, condition_id=cond)
        rec.update({
            "attempt_no": 1, "final_attempt": True, "execution_mode": "live",
            "record_kind": "live_measurement", "outcome": "correct",
        })
        return rec

    fe_sum_ok = True
    fe_bridge_fields_ok = True
    fe_details: List[str] = []
    for fmt in ("json", "csv"):
        ev = fe_inputs[fmt]["rows"][0]
        fe_plan = to_plan_row(ev, run_batch="SYN-BRIDGE174-v1",
                              data_version="synthetic-bridge174-0.1", condition_id="D-Bridge")
        fe_rec = _fe_live_record(ev, "SYN-BRIDGE174-v1", "synthetic-bridge174-0.1", "D-Bridge")
        fe_bridge_fields_ok = fe_bridge_fields_ok and (
            fe_plan.get("included_in_formal_stats") is False
            and fe_rec.get("included_in_formal_stats") is False
            and "included_in_formal_stats=false" in fe_plan.get("formal_exclusion_markers", [])
            and "included_in_formal_stats=false" in fe_rec.get("formal_exclusion_markers", [])
        )
        fs = summarize_rows([fe_plan], [fe_rec])
        fa = fs["task_accuracy"]["overall"]
        fra = fs["record_accounting"]
        this_ok = (
            fa["planned"] == 0 and fa["attempted"] == 0 and fa["correct"] == 0
            and fra["plan_rows_excluded_by_formal_whitelist"] == {"plan_marked_not_formal": 1}
            and fra["records_for_excluded_plan_tasks"] == 1
            and fra["excluded_by_reason"] == {"marked_not_formal": 1}
        )
        fe_sum_ok = fe_sum_ok and this_ok
        fe_details.append(
            f"{fmt}:planned={fa['planned']},correct={fa['correct']},"
            f"excluded={fra['excluded_by_reason']}"
        )
    check(
        "bridge174_included_false_cannot_count_in_formal_accuracy_json_csv",
        fe_bridge_fields_ok and fe_sum_ok,
        "#174 原始反例：audio included_in_formal_stats=false 经 eval_inputs→to_plan_row/to_record_base 后进 summarize "
        "正式模式，JSON/CSV 都 planned=0 correct=0，plan 与 record 排除原因分别可见；" + "；".join(fe_details),
    )

    # 即使调用方把 plan 误改成 included=true，record 的 included=false 仍被正式模式直接排除并写入 excluded_by_reason
    fe_reason_ok = True
    fe_reason_details: List[str] = []
    for fmt in ("json", "csv"):
        ev = fe_inputs[fmt]["rows"][0]
        fe_plan = to_plan_row(ev, run_batch="SYN-BRIDGE174-v1",
                              data_version="synthetic-bridge174-0.1", condition_id="D-Bridge")
        fe_plan.update({"included_in_formal_stats": True, "counts_as_formal": True,
                        "counts_in_formal_stats": True})
        fe_rec = _fe_live_record(ev, "SYN-BRIDGE174-v1", "synthetic-bridge174-0.1", "D-Bridge")
        fs = summarize_rows([fe_plan], [fe_rec])
        fa = fs["task_accuracy"]["overall"]
        fra = fs["record_accounting"]
        this_ok = (
            fa["planned"] == 1 and fa["attempted"] == 0 and fa["correct"] == 0
            and fra["excluded_by_reason"] == {"marked_not_formal": 1}
            and fra["excluded_non_formal_records"] == 1
        )
        fe_reason_ok = fe_reason_ok and this_ok
        fe_reason_details.append(f"{fmt}:{fra['excluded_by_reason']}")
    check(
        "bridge174_record_included_false_excluded_by_reason_when_plan_true",
        fe_reason_ok,
        "plan 就算被判为可纳入，record 的 included_in_formal_stats=false 仍直接排除："
        "attempted=0 correct=0 并写入 record_accounting.excluded_by_reason：" + "；".join(fe_reason_details),
    )

    # ---- bridge_guard_cases.json：跨组成行标记冲突必须拒绝导出；全 true 正控照常导出 ----
    bg = read_json(FIX / "bridge_guard_cases.json")
    for bcase in bg["cases"]:
        bres = build_eval_inputs(bcase["images"], bcase["questions"], bcase["audio"])
        bcodes = {e.get("code") for e in bres.get("errors", [])}
        if bcase["expect_build_ok"]:
            marks = bcase["expect_export_markers"]
            brow = bres["rows"][0] if bres.get("rows") else {}
            want_markers = bcase.get("expect_exclusion_markers_include", [])
            got_markers = brow.get("formal_exclusion_markers") or []
            bok = (
                bres.get("ok") is True and bres.get("row_count") == 1
                and all(brow.get(k) is v for k, v in marks.items())
                and all(m in got_markers for m in want_markers)
                and (want_markers or got_markers == [])
            )
        else:
            bok = (
                bres.get("ok") is False and bres.get("row_count") == 0
                and set(bcase["expect_error_codes"]).issubset(bcodes)
            )
        check(
            "bridge_guard__" + bcase["case_id"], bok,
            f"{bcase['covers']}；ok={bres.get('ok')} row_count={bres.get('row_count')} error_codes={sorted(bcodes)}",
        )

    # ======================================================================
    # 2.3.2 #271 复审回归：别名类型、非法路径不读盘、导出入口磁盘哈希查重
    # ======================================================================
    vreg_271 = [c for c in vreg["cases"] if c["case_id"].startswith("V271-")]
    vreg_271_bad: List[str] = []
    for c in vreg_271:
        rep = validate_rows(c["images"], c["questions"], c["audio"])
        got = {e["code"] for e in rep["errors"]}
        missing = sorted(set(c["expect_error_codes"]) - got)
        bridge_try = build_eval_inputs(c["images"], c["questions"], c["audio"])
        export_refused = bridge_try.get("ok") is False and bridge_try.get("row_count") == 0
        if rep["ok"] is not False or missing or not export_refused:
            vreg_271_bad.append(f"{c['case_id']}(ok={rep['ok']},missing={missing},export_refused={export_refused})")
    check(
        "validator_271_alias_types_unicode_digits_and_traversal_blocked",
        len(vreg_271) == 8 and not vreg_271_bad,
        f"#271 新增校验反例 {len(vreg_271)} 条（共 {len(vreg['cases'])} 条）：list/int/bool/dict/float/空 list 别名、"
        f"全角数字编号、../ 越界路径全部拒绝且 build_eval_inputs 拒绝导出；坏条目={vreg_271_bad}",
    )
    v271_type_rep = validate_rows(
        v174_by_id.get("V271-P2-ALIAS-TYPE-INT-IMAGE-RAW", {}).get("images", []),
        v174_by_id.get("V271-P2-ALIAS-TYPE-INT-IMAGE-RAW", {}).get("questions", []),
        v174_by_id.get("V271-P2-ALIAS-TYPE-INT-IMAGE-RAW", {}).get("audio", []),
    )
    v271_type_hits = v271_type_rep.get("stats", {}).get("filename_alias_invalid_type_hits", [])
    check(
        "validator_271_alias_invalid_type_reports_field_and_type",
        v271_type_rep.get("stats", {}).get("filename_alias_invalid_type_count", 0) >= 1
        and any(h.get("type") == "int" and h.get("field") == "raw_filename_sender_only" for h in v271_type_hits),
        f"类型错误计数={v271_type_rep.get('stats', {}).get('filename_alias_invalid_type_count')}，命中={v271_type_hits}",
    )

    # 非法/越界路径不得读取磁盘；同一清单里的合法行仍照常哈希（只哈希 1 个合法文件）
    escape_dir = FIX / "audio_path_escape"
    escape_out = RES / "validate_audio_path_escape.json"
    cp = run_and_log(
        ROOT / "validate_data.py",
        "--images", rel(escape_dir / "inner" / "images.jsonl"),
        "--questions", rel(escape_dir / "inner" / "questions.jsonl"),
        "--audio", rel(escape_dir / "inner" / "audio.jsonl"),
        "--out", rel(escape_out),
        label="validate_audio_path_escape",
    )
    escape_rep = read_json(escape_out)
    escape_codes = {e["code"] for e in escape_rep.get("errors", [])}
    escape_stats = escape_rep.get("stats", {})
    escape_ok = (
        cp.returncode == 1 and escape_rep.get("ok") is False
        and {"E_FILENAME_UNSAFE_PATH", "E_AUDIO_PATH_NOT_ALLOWED"}.issubset(escape_codes)
        and escape_stats.get("audio_disk_files_hashed") == 1
        and escape_stats.get("audio_disk_files_skipped_unsafe_path") == 2
        and escape_stats.get("audio_disk_files_skipped_outside_root") == 0
        and escape_stats.get("audio_content_duplicate_count") == 0
    )
    check(
        "validator_271_invalid_or_nonstandard_paths_skipped_without_disk_read",
        escape_ok,
        "越界 ../outside/... 与非标准 extra/ 子目录两条违规路径："
        f"hashed={escape_stats.get('audio_disk_files_hashed')}（仅合法 AUD-DEV-083 被哈希），"
        f"skipped_unsafe_path={escape_stats.get('audio_disk_files_skipped_unsafe_path')}，"
        f"content_duplicate={escape_stats.get('audio_content_duplicate_count')}，"
        f"codes={sorted(escape_codes)}",
    )

    # 路径格式/布局本身合法、但解析符号链接/junction 后越出根目录：边界检查必须拒绝读盘。
    boundary_base: Optional[Path] = None
    boundary_link: Optional[Path] = None
    boundary_ok = False
    boundary_detail = ""
    try:
        boundary_base = Path(tempfile.mkdtemp(prefix="_audio_root_boundary_", dir=str(RES)))
        b_root = boundary_base / "root"
        b_outside = boundary_base / "outside"
        (b_root / "dev").mkdir(parents=True, exist_ok=True)
        b_outside.mkdir(parents=True, exist_ok=True)
        (b_outside / "AUD-DEV-084.wav").write_bytes(
            b"LASTPIXEL_BENCHMARK_SYNTHETIC_ROOT_BOUNDARY_PLACEHOLDER_NOT_REAL_AUDIO\n"
        )
        boundary_link = b_root / "dev" / "human_recorded"
        link_note = ""
        made_link = False
        if os.name == "nt":
            mk = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(boundary_link), str(b_outside)],
                capture_output=True, text=True, errors="replace",
            )
            made_link = boundary_link.exists()
            link_note = ((mk.stdout or "") + (mk.stderr or "")).strip()[:160]
        else:
            try:
                os.symlink(str(b_outside), str(boundary_link), target_is_directory=True)
                made_link = boundary_link.exists()
            except OSError as exc:
                link_note = str(exc)
        if made_link:
            b_img = {
                "image_id": "IMG-LAB-64", "filename": "IMG-LAB-64.jpg", "split": "dev",
                "source_group_id": "SG-BND-64", "synthetic_fixture": True, "non_formal": True,
            }
            b_q = {
                "question_id": "Q-BND-084", "image_id": "IMG-LAB-64", "split": "dev",
                "audio_id": "AUD-DEV-084", "synthetic_fixture": True, "non_formal": True,
            }
            b_audio = {
                "audio_id": "AUD-DEV-084", "question_id": "Q-BND-084", "image_id": "IMG-LAB-64",
                "split": "dev", "source": "human_recorded",
                "relative_path": "dev/human_recorded/AUD-DEV-084.wav",
                "synthetic_fixture": True, "non_formal": True,
            }
            brep = validate_rows([b_img], [b_q], [b_audio], audio_base_dir=str(b_root))
            bstat = brep.get("stats", {})
            boundary_ok = (
                brep.get("ok") is False
                and bstat.get("audio_disk_files_hashed") == 0
                and bstat.get("audio_disk_files_skipped_outside_root") == 1
                and bstat.get("audio_disk_files_skipped_unsafe_path") == 0
            )
            boundary_detail = (
                "格式/目录布局合法的 dev/human_recorded/AUD-DEV-084.wav 经 junction 解析到根外："
                f"ok={brep.get('ok')} hashed={bstat.get('audio_disk_files_hashed')} "
                f"skipped_outside_root={bstat.get('audio_disk_files_skipped_outside_root')}"
            )
        else:
            boundary_detail = f"无法创建 junction/symlink，未能验证根目录边界：{link_note}"
    except Exception as exc:
        boundary_detail = f"根目录边界用例构造失败：{type(exc).__name__}: {exc}"
    finally:
        try:
            if boundary_link is not None and os.path.lexists(str(boundary_link)):
                try:
                    os.rmdir(boundary_link)
                except OSError:
                    subprocess.run(["cmd", "/c", "rmdir", str(boundary_link)], capture_output=True)
            if boundary_base is not None and boundary_base.exists():
                shutil.rmtree(boundary_base, ignore_errors=True)
        except Exception:
            pass
    check(
        "validator_271_root_boundary_junction_escape_never_hashed",
        boundary_ok,
        boundary_detail,
    )

    # P1 #271：eval_inputs 的 CLI 入口必须和 validate_data.py 一样按录音清单目录做磁盘 SHA256 查重并阻断导出。
    disk_export_out = RES / "eval_inputs_disk_duplicate_should_be_empty.jsonl"
    if disk_export_out.exists():
        disk_export_out.unlink()
    cp = run_and_log(
        ROOT / "eval_inputs.py",
        "--images", rel(disk_dir / "images.jsonl"),
        "--questions", rel(disk_dir / "questions.jsonl"),
        "--audio", rel(disk_dir / "audio.jsonl"),
        "--out", rel(disk_export_out),
        label="eval_inputs_cli_disk_duplicate_blocked",
    )
    disk_combined = (cp.stdout or "") + (cp.stderr or "")
    disk_rows_271 = [
        load_manifest_rows(str(disk_dir / f"{role}.jsonl"), role)[0]
        for role in ("images", "questions", "audio")
    ]
    disk_api = build_eval_inputs(*disk_rows_271, audio_base_dir=str(disk_dir))
    disk_api_codes = {e.get("code") for e in disk_api.get("errors", [])}
    disk_cli_ok = (
        cp.returncode == 1
        and not disk_export_out.exists()
        and "E_AUDIO_CONTENT_DUPLICATE" in disk_combined
        and "拒绝导出" in disk_combined
    )
    disk_api_ok = (
        disk_api.get("ok") is False and disk_api.get("row_count") == 0
        and "E_AUDIO_CONTENT_DUPLICATE" in disk_api_codes
        and disk_api.get("error_count") == disk_rep.get("error_count")
    )
    check(
        "eval_inputs_271_cli_and_api_block_disk_hash_duplicate_export",
        disk_cli_ok and disk_api_ok,
        "#271 P1 原始反例：两个不同文件名但内容相同的合法占位 WAV，validate_data.py 报 E_AUDIO_CONTENT_DUPLICATE；"
        f"eval_inputs.py CLI 现在 exit={cp.returncode}、未生成导出文件={not disk_export_out.exists()}、"
        f"API ok={disk_api.get('ok')} row_count={disk_api.get('row_count')} errors={sorted(disk_api_codes)}",
    )

    # ---- 2.4 清单 JSON/CSV -> 评测输入记录 桥接（P2 模板衔接） ----
    clean_json_triplet = [
        load_manifest_rows(str(clean_dir / "images.jsonl"), "images")[0],
        load_manifest_rows(str(clean_dir / "questions.jsonl"), "questions")[0],
        load_manifest_rows(str(clean_dir / "audio.jsonl"), "audio")[0],
    ]
    clean_csv_triplet = [
        load_manifest_rows(str(csv_dir / "images.csv"), "images")[0],
        load_manifest_rows(str(csv_dir / "questions.csv"), "questions")[0],
        load_manifest_rows(str(csv_dir / "audio.csv"), "audio")[0],
    ]
    json_inputs = build_eval_inputs(*clean_json_triplet)
    csv_inputs = build_eval_inputs(*clean_csv_triplet)
    grading_fields = set(OFFLINE_GRADING_ONLY_FIELDS)
    bridge_rows = json_inputs.get("rows", [])
    bridge_rows_ok = (
        json_inputs.get("ok") is True and csv_inputs.get("ok") is True
        and json_inputs.get("row_count") == 5 and csv_inputs.get("row_count") == 5
        and bridge_rows == csv_inputs.get("rows")
        and [r["input_audio_source"] for r in bridge_rows]
        == ["human_recorded", "human_recorded", "human_recorded", "human_recorded", "tts_synthetic"]
        and [r["split"] for r in bridge_rows] == ["dev", "dev", "test", "test", "debug"]
        and all("input_audio_source" in r and "audio_source" not in r for r in bridge_rows)
        and all(not (grading_fields & set(r)) for r in bridge_rows)
        and bridge_rows[4]["is_synthetic"] is True and bridge_rows[4]["input_mode"] == "voice"
        and bridge_rows[0]["audio_path"] == "dev/human_recorded/AUD-DEV-001.wav"
    )
    check(
        "eval_inputs_json_csv_bridge_unifies_audio_source_and_hides_grading_fields",
        bridge_rows_ok,
        "JSONL 与 CSV 夹具导出 5 条评测输入完全一致；audio_source 统一成 input_audio_source；"
        "无 reference_answer 等离线评分字段；split/来源/is_synthetic 正确",
    )

    bridge_out = RES / "eval_inputs_fixture.jsonl"
    cp = run_and_log(
        ROOT / "eval_inputs.py",
        "--images", rel(clean_dir / "images.jsonl"),
        "--questions", rel(clean_dir / "questions.jsonl"),
        "--audio", rel(clean_dir / "audio.jsonl"),
        "--out", rel(bridge_out),
        label="eval_inputs_cli_clean",
    )
    exported_rows = read_jsonl(bridge_out)
    check(
        "eval_inputs_cli_exports_inference_safe_rows",
        cp.returncode == 0 and exported_rows == bridge_rows,
        f"eval_inputs.py exit={cp.returncode}，导出 {len(exported_rows)} 条且与函数导出逐字段一致（无答案字段）",
    )

    blank_export_ok = True
    blank_export_detail: List[str] = []
    for fmt, paths in dataset_templates.items():
        loaded = [
            load_manifest_rows(str(WORKSPACE / paths[role]), role)[0]
            for role in ("images", "questions", "audio")
        ]
        res = build_eval_inputs(*loaded)
        blank_export_ok = blank_export_ok and res.get("ok") is True and res.get("row_count") == 0
        blank_export_detail.append(f"{fmt}:ok={res.get('ok')},rows={res.get('row_count')}")
    check(
        "eval_inputs_blank_templates_json_csv_export_zero_rows",
        blank_export_ok,
        "空白模板 JSON/CSV 经桥接层均校验通过并导出 0 条；0 条不代表已覆盖：" + "；".join(blank_export_detail),
    )

    bridge_run = "SYN-FIXTURE-EVALINPUT-v1"
    bridge_ver = "synthetic-fixture-evalinput-0.1"
    bridge_plan_rows = [
        to_plan_row(
            r, run_batch=bridge_run, data_version=bridge_ver,
            condition_id="D-Voice", budget_bytes=10240, included_in_evaluation=True,
        )
        for r in bridge_rows
    ]
    bridge_rec = to_record_base(
        bridge_rows[0], run_batch=bridge_run, data_version=bridge_ver, condition_id="D-Voice"
    )
    bridge_rec.update({
        "fixture_role": "simulated_formal", "execution_mode": "simulated_for_fixture",
        "record_kind": "synthetic_fixture", "attempt_no": 1, "final_attempt": True,
        "outcome": "correct",
    })
    bridge_sum = summarize_rows(bridge_plan_rows, [bridge_rec], fixture_selftest=True)
    ba = bridge_sum["task_accuracy"]["overall"]
    check(
        "eval_inputs_bridge_feeds_summarize_plan_records_schema",
        ba["planned"] == 5 and ba["attempted"] == 1 and ba["correct"] == 1
        and bridge_sum["record_accounting"]["formal_whitelist_applied"] is False
        and bridge_sum["synthetic_fixture"] is True
        and bridge_sum["record_accounting"]["excluded_non_formal_records"] == 0,
        f"评测输入经 to_plan_row/to_record_base 接入 summarize（夹具模式）：planned=5 attempted=1 correct=1，"
        "清单侧 input_audio_source/split 直接贯通到记录",
    )

    # ======================================================================
    # 3) 汇总脚本：对统计真实性反例夹具复算并逐项核对期望
    # ======================================================================
    summary_out = RES / "summary_fixture_selftest.json"
    cp = run_and_log(
        ROOT / "summarize.py",
        "--plan", rel(FIX / "stats_plan.jsonl"),
        "--records", rel(FIX / "stats_records.jsonl"),
        "--fixture-selftest",
        "--out", rel(summary_out),
        label="summarize_fixture_selftest",
    )
    check("summary_fixture_exit_0", cp.returncode == 0, f"exit={cp.returncode} stderr={cp.stderr.strip()[:160]!r}")
    s = read_json(summary_out)

    check(
        "summary_fixture_labeled_nonformal",
        s.get("synthetic_fixture") is True and s.get("non_formal") is True
        and s.get("mode") == "fixture_selftest_simulated_scenario"
        and "synthetic_fixture" in s.get("notice", "")
        and "不是正式" in s.get("notice", ""),
        f"mode={s.get('mode')} synthetic_fixture={s.get('synthetic_fixture')} non_formal={s.get('non_formal')}",
    )
    statuses = {
        "metric_status": s.get("metric_status"),
        "task_accuracy.status": s["task_accuracy"].get("status"),
        "term_cer.status": s["term_cer"].get("status"),
        "latency.status": s["latency"].get("status"),
        "ttfa1.status": s["latency"]["ttfa_tts_request_to_first_valid_chunk"].get("status"),
        "ttfa2.status": s["latency"]["ttfa_answer_complete_to_first_audible"].get("status"),
        "e2e.status": s["latency"]["end_to_end_total"].get("status"),
        "hands_free.status": s["hands_free_completion"].get("status"),
        "ledger.status": s["ledger_charged_bytes"].get("status"),
    }
    check(
        "all_metric_status_provisional",
        all(v == "暂定，待团队确认" for v in statuses.values()),
        f"{len(statuses)} 处口径/模块状态均为「暂定，待团队确认」",
    )

    ra = s["record_accounting"]
    expected_ra = {
        "plan_rows_total": 10, "plan_rows_included": 10, "plan_rows_excluded": 0,
        "record_rows_total": 12, "eligible_attempts_for_planned_tasks": 10,
        "final_attempts_selected": 9, "superseded_attempts": 1, "tasks_with_retry": 1,
        "excluded_non_formal_records": 2,
        "excluded_by_reason": {"mock_execution": 1, "synthetic_source": 1},
        "tasks_with_only_excluded_records": ["D-Voice::Q-SYN-09"],
        "unplanned_records": 0, "records_for_excluded_plan_tasks": 0,
    }
    check(
        "record_accounting_retry_and_nonformal_isolation",
        all(ra.get(k) == v for k, v in expected_ra.items()),
        "12 条尝试→10 条纳入场景（含 1 条被重试替代）→9 个最终尝试；2 条合成/mock 被隔离；Q-SYN-09 只剩被排除记录",
    )
    acc = s["task_accuracy"]["overall"]
    expected_counts = {
        "planned": 10, "attempted": 9, "correct": 5, "wrong": 1, "abstain": 1,
        "timeout": 1, "missing": 2, "scored": 8,
        "accuracy_all_planned": 0.5, "accuracy_attempted": 5 / 9, "accuracy_scored": 0.625,
        "missing_detail": {"no_attempt_record": 1, "attempted_without_terminal_outcome": 1},
    }
    counts_ok = all(
        (is_close(acc.get(k), v) if isinstance(v, float) else acc.get(k) == v)
        for k, v in expected_counts.items()
    )
    check(
        "task_accuracy_counts_and_denominators",
        counts_ok,
        "planned=10 attempted=9 correct=5 wrong=1 abstain=1 timeout=1 missing=2；"
        "accuracy_all_planned=0.5 / attempted=5/9 / scored=0.625",
    )
    check(
        "task_accuracy_missing_ids_and_retry_dedup",
        acc["task_ids_by_outcome"]["correct"] == ["D-Voice::Q-SYN-01", "D-Voice::Q-SYN-02", "D-Voice::Q-SYN-03", "D-Voice::Q-SYN-04", "D-Voice::Q-SYN-08"]
        and acc["task_ids_by_outcome"]["missing"] == ["D-Voice::Q-SYN-09", "D-Voice::Q-SYN-10"]
        and s["task_accuracy"]["by_condition"]["D-Voice"]["correct"] == 5,
        "重试 Q-SYN-08 只按最终尝试算正确 1 次；Q-SYN-09 未被合成记录填成正确；Q-SYN-10 有记录无终态算缺失",
    )

    term = s["term_cer"]["overall"]
    expected_term = {
        "reference_chars": 28, "substitutions": 2, "deletions": 1, "insertions": 2,
        "edits": 5, "terms_observed": 8, "term_observations_missing": 1,
        "records_with_observed_terms": 6, "records_with_term_observations_missing": 1,
        "records_without_term_annotation": 1, "records_with_wrong_stage_skipped": 0,
    }
    check(
        "term_cer_recomputed_s_d_i_and_missing",
        all(term.get(k) == v for k, v in expected_term.items()) and is_close(term.get("cer"), 5 / 28),
        "CER=5/28：S=2 D=1 I=2，参考术语共 28 字符；8 个术语有观测、1 个缺失观测、1 条无术语标注；仅取人工改写前 ASR 文本",
    )

    latency_expected = {
        "ttfa_tts_request_to_first_valid_chunk": {
            "observed_n": 7, "missing_n": 3, "median": 850, "p95": 950, "no_first_chunk_n": 1,
        },
        "ttfa_answer_complete_to_first_audible": {
            "observed_n": 7, "missing_n": 3, "median": 1250, "p95": 1400,
        },
        "end_to_end_total": {
            "observed_n": 7, "missing_n": 3, "median": 5100, "p95": 5600,
        },
    }
    for metric_key, want in latency_expected.items():
        block = s["latency"][metric_key]
        got = {k: block.get(k) for k in want}
        check(
            f"latency_{metric_key}",
            got == want,
            f"n=7 missing=3 median={want['median']} p95={want['p95']}"
            + (f" no_first_chunk_n={want['no_first_chunk_n']}" if "no_first_chunk_n" in want else ""),
        )
    check(
        "latency_three_conventions_not_mixed",
        "no_first_chunk_n" not in s["latency"]["ttfa_answer_complete_to_first_audible"]
        and "no_first_chunk_n" not in s["latency"]["end_to_end_total"]
        and "三口径分别独立统计" in s["latency"]["note"],
        "TTFA①/答案完成→发声/端到端各自取自己的字段；无首包只归口径①；中位数 850/1250/5100 互不相同",
    )

    hf = s["hands_free_completion"]
    strict = hf["definitions"]["strict_no_manual_action"]
    nokb = hf["definitions"]["no_keyboard_typing"]
    expected_events = {
        "manual_edit_tasks": 1, "manual_confirm_tasks": 1, "manual_box_select_tasks": 1,
        "keyboard_typed_tasks": 2, "human_takeover_tasks": 1,
        "voice_only_clarification_tasks": 1, "text_fallback_tasks": 1, "browser_tts_fallback_tasks": 1,
    }
    check(
        "hands_free_two_definitions_separate",
        strict["numerator"] == 3 and strict["denominator"] == 10 and is_close(strict["rate"], 0.3)
        and strict["numerator_task_ids"] == ["D-Voice::Q-SYN-01", "D-Voice::Q-SYN-04", "D-Voice::Q-SYN-08"]
        and nokb["numerator"] == 4 and nokb["denominator"] == 10 and is_close(nokb["rate"], 0.4)
        and nokb["numerator_task_ids"] == ["D-Voice::Q-SYN-01", "D-Voice::Q-SYN-03", "D-Voice::Q-SYN-04", "D-Voice::Q-SYN-08"],
        "严格免手操=3/10（排除了手改/确认/框选/键盘/接管/文本降级）；无需键盘=4/10（框选的 Q-SYN-03 可计）",
    )
    check(
        "hands_free_interaction_event_counts",
        hf["event_counts"] == expected_events,
        f"手改/确认/框选/接管/纯语音澄清/文本降级/浏览器 TTS 兜底均已分列计数: {expected_events}",
    )

    led = s["ledger_charged_bytes"]
    img = led["image_bytes"]
    sp = led["speech_bytes"]
    bud = led["budget"]
    check(
        "ledger_image_bytes_only_gateway_actual",
        img["observed_n"] == 7 and img["missing_n"] == 3 and img["sum"] == 58128
        and led["ignored_non_gateway_ledger_records"] == 1
        and img["missing_detail"] == {
            "attempted_without_terminal_outcome": 1,
            "ledger_missing_or_not_gateway": 1,
            "no_attempt_record": 1,
        },
        "视觉实扣合计=58128B（n=7, missing=3）；Q-SYN-07 的 file_size_estimate 估算 2048B 被忽略，不冒充账本",
    )
    check(
        "ledger_speech_bytes_separate",
        sp["observed_n"] == 7 and sp["missing_n"] == 3 and sp["sum"] == 323000
        and sp is not img and "speech" in sp.get("note", ""),
        "语音实扣=323000B（n=7, missing=3），单列，不计入 10KB 视觉预算",
    )
    check(
        "ledger_budget_boundary_counts",
        bud["limit_bytes_values"] == [10240] and bud["over_budget_n"] == 0
        and bud["exactly_at_limit_n"] == 2
        and bud["exactly_at_limit_task_ids"] == ["D-Voice::Q-SYN-01", "D-Voice::Q-SYN-03"]
        and bud["max_image_charged_bytes"] == 10240 and bud["missing_ledger_n"] == 3,
        "预算上限 10240B：0 条超预算、2 条恰好等于上限（Q-SYN-01/Q-SYN-03）、3 条缺账本观测（不填 0）",
    )

    anomaly_codes = [a["code"] for a in s["anomalies"]]
    check(
        "summary_anomalies_match_fixture_traps",
        anomaly_codes == ["MISSING_TERMINAL_OUTCOME", "LEDGER_SOURCE_NOT_GATEWAY"],
        f"预期数据质量异常: {anomaly_codes}",
    )

    # ======================================================================
    # 3.1 summary_guard_cases.json：正式严格白名单 / 无首包0ms / 独立超预算
    #     文件级 synthetic_fixture/non_formal=true；内部 formal-looking 行仍是夹具构造
    # ======================================================================
    sguard = read_json(FIX / "summary_guard_cases.json")
    for case in sguard["cases"]:
        cid = case["case_id"]
        group = case["group"]
        exp = case["expect"]
        gplan = copy.deepcopy(case["plan"])
        grecs = copy.deepcopy(case["records"])
        if exp.get("input_problem"):
            raised = False
            try:
                summarize_rows(gplan, grecs)
            except InputProblem:
                raised = True
            check(
                "summary_guard__" + cid,
                raised,
                f"{case['covers']}；正式模式整批拒绝（InputProblem）",
            )
            continue

        gout = summarize_rows(gplan, grecs)
        gacc = gout["task_accuracy"]["overall"]
        gra = gout["record_accounting"]
        gcodes = [a["code"] for a in gout["anomalies"]]

        if group == "formal_whitelist":
            if "included" in exp:
                ok = (
                    gacc["correct"] == exp["correct"] and gacc["attempted"] == 1
                    and gra["eligible_attempts_for_planned_tasks"] == 1
                    and gra["excluded_non_formal_records"] == 0
                    and gout["mode"] == "formal_only" and gout["synthetic_fixture"] is False
                    and gout["formal_whitelist"]["applied"] is True
                )
                detail = (
                    f"{case['covers']}；correct={gacc['correct']} attempted={gacc['attempted']} "
                    f"excluded={gra['excluded_by_reason']}"
                )
            else:
                ok = (
                    gra["excluded_by_reason"] == {exp["excluded_reason"]: 1}
                    and gacc["planned"] == 1 and gacc["attempted"] == 0 and gacc["correct"] == 0
                    and gra["excluded_non_formal_records"] == 1
                )
                detail = (
                    f"{case['covers']}；excluded_by_reason={gra['excluded_by_reason']} "
                    f"correct={gacc['correct']} attempted={gacc['attempted']}"
                )
        elif group == "formal_plan":
            ok = (
                gra["plan_rows_excluded_by_formal_whitelist"] == {exp["plan_excluded_reason"]: 1}
                and gacc["planned"] == exp["planned"]
                and gra["records_for_excluded_plan_tasks"] == exp["records_for_excluded_plan_tasks"]
                and gacc["correct"] == 0
                and "PLAN_EXCLUDED_NOT_FORMAL_WHITELIST" in gcodes
            )
            detail = (
                f"{case['covers']}；plan_excluded={gra['plan_rows_excluded_by_formal_whitelist']} "
                f"planned={gacc['planned']} records_for_excluded_plan={gra['records_for_excluded_plan_tasks']}"
            )
        elif group == "latency":
            glat = gout["latency"]
            if "observed" in exp:
                ok = True
                for mk, (want_n, want_median) in exp["observed"].items():
                    ok = ok and glat[mk]["observed_n"] == want_n and glat[mk]["median"] == want_median
                ok = ok and not any(c.startswith("TIMING_IGNORED") for c in gcodes)
                detail = (
                    f"{case['covers']}；observed="
                    + ", ".join(f"{k}:n={v['observed_n']},median={v['median']}" for k, v in glat.items() if isinstance(v, dict) and "observed_n" in v)
                )
            else:
                ok = True
                acc_detail = []
                for mk in ("ttfa_tts_request_to_first_valid_chunk",
                           "ttfa_answer_complete_to_first_audible", "end_to_end_total"):
                    b = glat[mk]
                    ok = ok and (
                        b["observed_n"] == 0 and b["median"] is None and b["p95"] is None
                        and b["observed_task_ids"] == []
                        and b["missing_detail"].get(exp["missing_reason"]) == 1
                    )
                    acc_detail.append(f"{mk}:n={b['observed_n']},missing={b['missing_detail']}")
                ok = ok and (
                    glat["ttfa_tts_request_to_first_valid_chunk"].get("no_first_chunk_n")
                    == exp["no_first_chunk_n"]
                )
                ok = ok and gcodes.count(exp["anomaly_code"]) == exp["timing_anomaly_count"]
                detail = (
                    f"{case['covers']}；" + "；".join(acc_detail)
                    + f"；anomaly={exp['anomaly_code']}×{gcodes.count(exp['anomaly_code'])}"
                )
        elif group == "budget":
            gled = gout["ledger_charged_bytes"]
            gimg = gled["image_bytes"]
            gbud = gled["budget"]
            gaud = gbud["independent_audit"]
            ok = True
            pairs = [
                ("over_budget_n", gbud["over_budget_n"]),
                ("over_budget_task_ids", gbud["over_budget_task_ids"]),
                ("over_budget_task_keys", gbud.get("over_budget_task_keys")),
                ("exactly_at_limit_n", gbud["exactly_at_limit_n"]),
                ("exactly_at_limit_task_ids", gbud["exactly_at_limit_task_ids"]),
                ("exactly_at_limit_task_keys", gbud.get("exactly_at_limit_task_keys")),
                ("at_or_below_limit_n", gbud["at_or_below_limit_n"]),
                ("observed_image_tasks", gbud["observed_image_tasks"]),
                ("independent_over_budget_attempts_n", gaud["over_budget_attempts_n"]),
                ("independent_over_budget_task_ids", gaud["over_budget_task_ids"]),
                ("independent_over_budget_task_keys", gaud.get("over_budget_task_keys")),
                ("image_bytes_sum", gimg["sum"]),
                ("image_bytes_observed_n", gimg["observed_n"]),
            ]
            for k, actual in pairs:
                if k in exp:
                    ok = ok and actual == exp[k]
            if "image_missing_detail" in exp:
                ok = ok and gimg["missing_detail"] == exp["image_missing_detail"]
            for c in exp.get("anomaly_codes_include", []):
                ok = ok and c in gcodes
            for c in exp.get("anomaly_codes_exclude", []):
                ok = ok and c not in gcodes
            detail = (
                f"{case['covers']}；over_budget_n={gbud['over_budget_n']} "
                f"independent_audit_over={gaud['over_budget_attempts_n']} image_sum={gimg['sum']} "
                f"anomalies={gcodes}"
            )
        else:
            ok = False
            detail = f"未知 group={group!r}"
        check("summary_guard__" + cid, ok, detail)

    # ======================================================================
    # 4) 反例保护：正式模式拒绝夹具；空输入不得填零
    # ======================================================================
    cp = run_and_log(
        ROOT / "summarize.py",
        "--plan", rel(FIX / "stats_plan.jsonl"),
        "--records", rel(FIX / "stats_records.jsonl"),
        label="summarize_formal_guard",
    )
    combined = (cp.stdout or "") + (cp.stderr or "")
    check(
        "summarizer_formal_mode_refuses_fixture_input",
        cp.returncode == 2 and "synthetic_fixture" in combined,
        f"未加 --fixture-selftest 时 exit={cp.returncode}，拒绝把夹具计入正式统计；stderr 含 synthetic_fixture",
    )

    blank = summarize_rows([], [], fixture_selftest=True)
    blank_acc = blank["task_accuracy"]["overall"]
    blank_lat = blank["latency"]
    blank_hf = blank["hands_free_completion"]["definitions"]
    blank_led = blank["ledger_charged_bytes"]
    zero_guard_ok = (
        blank_acc["planned"] == 0
        and blank_acc["accuracy_all_planned"] is None
        and blank_acc["accuracy_attempted"] is None
        and blank_acc["accuracy_scored"] is None
        and blank["term_cer"]["overall"]["cer"] is None
        and blank_lat["ttfa_tts_request_to_first_valid_chunk"]["median"] is None
        and blank_lat["ttfa_tts_request_to_first_valid_chunk"]["p95"] is None
        and blank_lat["ttfa_answer_complete_to_first_audible"]["median"] is None
        and blank_lat["end_to_end_total"]["median"] is None
        and blank_hf["strict_no_manual_action"]["rate"] is None
        and blank_hf["no_keyboard_typing"]["rate"] is None
        and blank_led["image_bytes"]["sum"] is None
        and blank_led["speech_bytes"]["sum"] is None
    )
    check(
        "summarizer_empty_input_stays_null_never_zero",
        zero_guard_ok,
        "0 计划题时准确率/CER/中位/P95/免手操率/账本合计均为 null，不是 0 或 0.0",
    )

    op_ok = (
        edit_operation_counts("毫伏", "毫福") == (1, 0, 0)
        and edit_operation_counts("直流电源", "直流电") == (0, 1, 0)
        and edit_operation_counts("有", "没有") == (0, 0, 1)
    )
    check("edit_operation_alignment_known_cases", op_ok, "S/D/I 回溯已知小例：毫伏→毫福=S1；直流电源→直流电=D1；有→没有=I1")

    # ======================================================================
    # 5) 写自测报告
    # ======================================================================
    passed = sum(1 for c in CHECKS if c["ok"])
    failed = len(CHECKS) - passed
    artifacts = [
        rel(clean_out), rel(leak_out), rel(csv_clean_out),
        rel(RES / "validate_datasets_blank_json.json"),
        rel(RES / "validate_datasets_blank_csv.json"),
        rel(RES / "validate_datasets_images_json.json"),
        rel(RES / "validate_datasets_images_csv.json"),
        rel(RES / "validate_datasets_full_json.json"),
        rel(RES / "validate_datasets_full_csv.json"),
        rel(disk_out),
        rel(escape_out),
        rel(summary_out), rel(bridge_out), rel(RES / "selftest_report.json"),
    ]
    report = {
        "report_schema": "lastpixel.benchmark.selftest.v0.1",
        "generated_by": "benchmark/selftest.py",
        "generated_at_utc": utc_now(),
        "synthetic_fixture": True,
        "non_formal": True,
        "notice": "全部基于 synthetic_fixture 合成夹具的离线自测；不是正式统计、不是真实语音服务实测、未验证生产代码。",
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "command": "python benchmark/selftest.py",
        "total_checks": len(CHECKS),
        "passed": passed,
        "failed": failed,
        "all_passed": failed == 0,
        "checks": CHECKS,
        "subprocess_runs": SUBPROCESS_COMMANDS,
        "artifacts": artifacts,
        "boundary_notes": [
            "没有调用任何付费或免费语音 API；没有写入密钥。",
            "全部统计/反例夹具均为 synthetic_fixture。真实项目清单只做只读核验：当前三份清单 JSON 与 CSV 均"
            "26 图（6 dev + 20 eval_test）/ 72 题（12 dev + 60 eval_test）/ 53 录音（5 dev + 48 eval_test），"
            "0 错误、19 条 W_QUESTION_WITHOUT_AUDIO（录音覆盖缺口如实告警），且 JSON 与 CSV 逐行一致；"
            "没有修改 datasets/ 或 receiver/，没有真实 TTS 音频参与，也没有把真实数据当作合成统计期望。",
            "异常与并发清单只是待执行清单（checklist_only_not_executed），不是回归通过证据。",
            "读法金标只约束送入 TTS 的文本与保护原答案，未做听感验收。",
            "summary_guard_cases.json 文件级标 synthetic_fixture/non_formal=true；内部 formal-looking 行（non_formal=false、split=eval_test、"
            "included_in_formal_stats=true 等）"
            "是故意构造的白名单反例，用于验证非正式/缺字段/冲突行绝不能计入正式统计，不代表任何真实实验或成绩。",
            "#174 新增：validator_regressions.json 的 V174-* 19 条；summary_guard_cases.json 的 WF174-*/BG174-* 20 条；"
            "bridge_guard_cases.json 5 条；formal_exclusion/ 的 JSON+CSV 双格式清单；audio_disk_duplicate/ 的磁盘哈希占位夹具。"
            "全部是合成夹具或反例构造，不代表真实成绩。",
            "audio_disk_duplicate/ 的两个 .wav 是相同字节的合成占位文件，不是可播放录音，只用于磁盘 SHA256 查重回归。",
            "#271 新增：validator_regressions.json 的 V271-* 8 条（别名类型 list/int/bool/dict/float/空 list、"
            "全角数字编号、../ 越界路径）；summary_guard_cases.json 的 BG271-* 2 条（展示串碰撞的二元组预算 key）；"
            "audio_path_escape/ 的越界与非标准目录占位夹具；selftest 在 results/ 下临时创建 junction 验证根目录边界"
            "（跳过且不哈希，随后清理，不读取越界目标文件）。全部是合成夹具或反例构造，不代表真实成绩。",
            "#271 P1：eval_inputs.py CLI 与 build_eval_inputs(..., audio_base_dir=...) 会把录音清单所在目录传入校验器，"
            "对 audio_disk_duplicate/ 的磁盘同内容 WAV 拒绝导出；测试先删除同名旧输出并断言失败后不生成 "
            "eval_inputs_disk_duplicate_should_be_empty.jsonl。",
        ],
    }
    report_path = RES / "selftest_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("-" * 78)
    if failed:
        print(f"自测失败：{passed}/{len(CHECKS)} 通过，{failed} 项失败。报告：{rel(report_path)}")
        return 1
    print(f"自测通过：{passed}/{len(CHECKS)} 项全部通过。报告：{rel(report_path)}")
    print("提醒：以上全部是 synthetic_fixture 夹具自测，不是正式实验、不是实测、不是生产代码已验收。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
