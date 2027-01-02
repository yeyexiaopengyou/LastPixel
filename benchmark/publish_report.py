"""Post-inference only. Publish aggregates without prompts, answers, or identifiers."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
LATEST = ROOT / "benchmark/results/latest.json"
TIERS_LATEST = ROOT / "benchmark/results/tiers.json"
CONDITIONS = ("active", "whole_image")
FORMAL_LIMIT = 10240


def _git_commit() -> str | None:
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL)
        return out.strip() or None
    except Exception:
        return None


def aggregate(records, questions, references, *, budget_bytes=FORMAL_LIMIT):
    if type(budget_bytes) is not int or not 1024 <= budget_bytes <= 102400:
        raise ValueError("Invalid budget_bytes")
    plan = {q["question_id"]: q for q in questions}
    refs = {r["question_id"]: r for r in references}
    if (len(plan) != 60 or len(questions) != 60 or len(references) != 60
            or refs.keys() != plan.keys()):
        raise ValueError("Expected all 60 evaluation questions and matching references")
    pairs = {}
    modes = set()
    for r in records:
        key = (r["condition"], r["question_id"])
        ref = refs[key[1]]
        rec_budget = r.get("budget_bytes")
        if rec_budget is not None and (type(rec_budget) is not int or rec_budget != budget_bytes):
            raise ValueError("Mismatched budget_bytes in record")
        if (key in pairs or key[0] not in CONDITIONS or r["split"] != "test"
                or r["input_mode"] != "text" or r["non_formal"] is not True
                or r["included_in_formal_stats"] is not False
                or r.get("synthetic_fixture", False) is not False
                or any(type(r.get(flag, False)) is not bool for flag in ("abstained", "refused"))
                or r["image_id"] != ref["image_id"] or ref["split"] != "eval_test"):
            raise ValueError("Invalid, mixed or duplicate evaluation record")
        if "experiment" in r and r["experiment"] is not (budget_bytes > FORMAL_LIMIT):
            raise ValueError("Incorrect experiment marker")
        accepted = r.get("accepted_crops")
        if accepted is not None and (type(accepted) is not int or not 0 <= accepted <= r["steps"]):
            raise ValueError("Invalid accepted crop count")
        raw_answer = r.get("answer")
        if raw_answer is not None and not isinstance(raw_answer, str):
            raise ValueError("Invalid answer field type")
        clean_answer = raw_answer.strip() if isinstance(raw_answer, str) else ""
        abstained_flag = (
            r.get("abstained") is True
            or r.get("refused") is True
            or r.get("status") in {
                "abstained", "refused", "budget_exhausted",
                "additional_budget_required", "clarify_or_add_budget",
                "no_new_evidence", "no_safe_region", "max_rounds_reached",
            }
        )
        if abstained_flag and clean_answer:
            raise ValueError("Abstained or refused record cannot carry a non-empty answer")
        modes.add(r["execution_mode"])
        pairs[key] = r
    if len(pairs) != 120 or len(modes) != 1 or not modes <= {"offline", "configured"}:
        raise ValueError("Incomplete or mixed batch")
    mode = modes.pop()
    reports = {}
    for condition in CONDITIONS:
        charges, roots, counts = {}, {}, Counter()
        abstain_reasons = Counter()
        fetched_sessions = set()
        for qid, q in plan.items():
            row = pairs[condition, qid]
            parent = q.get("depends_on_question_id")
            root = roots[parent] if parent else qid
            roots[qid] = root
            prior = charges.get(root, 0)
            used = row["bytes"]
            source = "gateway_ledger" if condition == "active" else "baseline_encoded_bytes"
            if (row["session_root"] != root or row["image_id"] != q["image_id"]
                    or row["source"] != source or type(used) is not int or not 0 < used <= budget_bytes
                    or type(row["incremental_bytes"]) is not int or used < prior
                    or used - prior != row["incremental_bytes"]
                    or (condition == "whole_image" and prior and used != prior)):
                raise ValueError("Invalid session ledger")
            charges[root] = used
            if condition == "active" and type(row.get("accepted_crops")) is int and row["accepted_crops"] > 0:
                fetched_sessions.add(root)
            raw_answer = row.get("answer")
            answer = raw_answer.strip() if isinstance(raw_answer, str) else ""
            ref = refs[qid]
            if not answer:
                counts["unanswered"] += 1
                if row.get("status"):
                    abstain_reasons[str(row["status"])] += 1
            elif answer in {ref["reference_answer"], *ref["acceptable_variants"]}:
                counts["matched"] += 1
            else:
                counts["other"] += 1
        values = list(charges.values())
        entry = {
            "report_schema": "lastpixel.benchmark.offline_summary.v0.1",
            "mode": "visual_text_preview", "execution_mode": mode, "condition": condition,
            "budget_bytes": budget_bytes, "experiment": budget_bytes > FORMAL_LIMIT,
            "non_formal": True, "synthetic_fixture": False, "split": "test",
            "scoring": "listed_variants" if mode == "configured" else None,
            "sessions": len(values), "questions": len(plan), "source": source,
            "matched": counts["matched"] if mode == "configured" else None,
            "unanswered": counts["unanswered"], "responses_with_answer": 60 - counts["unanswered"],
            "task_accuracy": {"overall": {"accuracy_all_planned":
                counts["matched"] / 60 if mode == "configured" else None}},
            "ledger_charged_bytes": {"image_bytes": {
                "min": min(values), "median": median(values), "max": max(values)}},
        }
        if abstain_reasons:
            entry["abstained_reasons"] = dict(sorted(abstain_reasons.items()))
        if condition == "active" and all(type(pairs[condition, qid].get("accepted_crops")) is int for qid in plan):
            entry["sessions_with_crop"] = len(fetched_sessions)
        reports[condition] = entry
    return reports


def aggregate_tiers(records_by_budget, questions, references, *, commit=None, model=None, generated_at=None, dataset_version="eval_test_v1"):
    if not records_by_budget:
        raise ValueError("Expected at least one budget tier")
    tiers = []
    modes = set()
    for budget_bytes in sorted(records_by_budget):
        paired = aggregate(records_by_budget[budget_bytes], questions, references, budget_bytes=budget_bytes)
        modes.add(paired["active"]["execution_mode"])
        tiers.append({
            "budget_kb": round(budget_bytes / 1024, 2) if budget_bytes % 1024 else budget_bytes // 1024,
            "budget_bytes": budget_bytes,
            "experiment": budget_bytes > FORMAL_LIMIT,
            "excluded_from_formal_10kb": budget_bytes > FORMAL_LIMIT,
            "active": paired["active"],
            "whole_image": paired["whole_image"],
        })
    if len(modes) != 1:
        raise ValueError("Mixed execution modes across budget tiers")
    return {
        "report_schema": "lastpixel.benchmark.budget_tiers.v0.1",
        "generated_at_utc": generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": commit if commit is not None else _git_commit(),
        "dataset_version": dataset_version,
        "execution_mode": modes.pop(),
        "model": model,
        "non_formal": True,
        "synthetic_fixture": False,
        "formal_budget_bytes": FORMAL_LIMIT,
        "tiers": tiers,
    }


def _load_eval_plan():
    def items(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))["items"]
    data = ROOT / "datasets/images"
    questions = [q for q in items(data / "questions.json") if q["split"] == "eval_test"]
    references = items(data / "eval_test/annotations_offline_only/annotations.json")
    return questions, references


def _write_atomic(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf8", dir=output.parent, delete=False) as f:
        json.dump(report, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    os.replace(f.name, output)


def publish(folder, output):
    questions, references = _load_eval_plan()
    files = [folder / "records.jsonl"] if (folder / "records.jsonl").is_file() else sorted(folder.glob("*/records.jsonl"))
    records = [json.loads(line) for file in files for line in file.read_text(encoding="utf8").splitlines() if line.strip()]
    report = aggregate(records, questions, references)
    _write_atomic(output, report)


def publish_tiers(folder, output, *, model=None):
    questions, references = _load_eval_plan()
    files = sorted(folder.glob("budget_*b/records.jsonl"))
    if not files:
        raise ValueError("No budget_*b/records.jsonl files found")
    by_budget = {}
    for file in files:
        rows = [json.loads(line) for line in file.read_text(encoding="utf8").splitlines() if line.strip()]
        if not rows:
            raise ValueError(f"Empty records file: {file}")
        budgets = {r.get("budget_bytes") for r in rows}
        if len(budgets) != 1 or not isinstance(next(iter(budgets)), int):
            raise ValueError(f"Invalid budget_bytes in {file}")
        b = next(iter(budgets))
        if b in by_budget:
            raise ValueError(f"Duplicate budget tier: {b}")
        by_budget[b] = rows
    report = aggregate_tiers(by_budget, questions, references, model=model)
    _write_atomic(output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--tiers", action="store_true", help="Publish multi-tier budget report from budget_*b subfolders")
    parser.add_argument("--model", default=None, help="Optional model label for online runs")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    if args.tiers:
        publish_tiers(args.folder, args.output or TIERS_LATEST, model=args.model)
    else:
        publish(args.folder, args.output or LATEST)
