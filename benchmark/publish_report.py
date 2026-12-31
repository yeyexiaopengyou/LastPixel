"""Post-inference only. Publish aggregates without prompts, answers, or identifiers."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
LATEST = ROOT / "benchmark/results/latest.json"
CONDITIONS = ("active", "whole_image")


def aggregate(records, questions, references):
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
        if (key in pairs or key[0] not in CONDITIONS or r["split"] != "test"
                or r["input_mode"] != "text" or r["non_formal"] is not True
                or r["included_in_formal_stats"] is not False
                or r["image_id"] != ref["image_id"] or ref["split"] != "eval_test"):
            raise ValueError("Invalid, mixed or duplicate evaluation record")
        modes.add(r["execution_mode"])
        pairs[key] = r
    if len(pairs) != 120 or len(modes) != 1 or not modes <= {"offline", "configured"}:
        raise ValueError("Incomplete or mixed batch")
    mode = modes.pop()
    reports = {}
    for condition in CONDITIONS:
        charges, roots, counts = {}, {}, Counter()
        for qid, q in plan.items():
            row = pairs[condition, qid]
            parent = q.get("depends_on_question_id")
            root = roots[parent] if parent else qid
            roots[qid] = root
            prior = charges.get(root, 0)
            used = row["bytes"]
            source = "gateway_ledger" if condition == "active" else "baseline_encoded_bytes"
            if (row["session_root"] != root or row["image_id"] != q["image_id"]
                    or row["source"] != source or type(used) is not int or not 0 < used <= 10240
                    or type(row["incremental_bytes"]) is not int or used < prior
                    or used - prior != row["incremental_bytes"]
                    or (condition == "whole_image" and prior and used != prior)):
                raise ValueError("Invalid session ledger")
            charges[root] = used
            answer = row["answer"]
            ref = refs[qid]
            if not answer:
                counts["unanswered"] += 1
            elif answer.strip() in {ref["reference_answer"], *ref["acceptable_variants"]}:
                counts["matched"] += 1
            else:
                counts["other"] += 1
        values = list(charges.values())
        reports[condition] = {
            "report_schema": "lastpixel.benchmark.offline_summary.v0.1",
            "mode": "visual_text_preview", "execution_mode": mode, "condition": condition,
            "non_formal": True, "synthetic_fixture": False, "split": "test",
            "scoring": "listed_variants" if mode == "configured" else None,
            "sessions": len(values), "questions": len(plan), "source": source,
            "matched": counts["matched"] if mode == "configured" else None,
            "unanswered": counts["unanswered"], "responses_with_answer": 60-counts["unanswered"],
            "task_accuracy": {"overall": {"accuracy_all_planned":
                counts["matched"]/60 if mode == "configured" else None}},
            "ledger_charged_bytes": {"image_bytes": {
                "min": min(values), "median": median(values), "max": max(values)}},
        }
    return reports


def publish(folder, output):
    def items(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))["items"]
    data = ROOT / "datasets/images"
    questions = [q for q in items(data / "questions.json") if q["split"] == "eval_test"]
    references = items(data / "eval_test/annotations_offline_only/annotations.json")
    files = [folder / "records.jsonl"] if (folder / "records.jsonl").is_file() else sorted(folder.glob("*/records.jsonl"))
    records = [json.loads(line) for file in files for line in file.read_text(encoding="utf8").splitlines()]
    report = aggregate(records, questions, references)
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf8", dir=output.parent, delete=False) as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    os.replace(f.name, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, default=LATEST)
    args = parser.parse_args()
    publish(args.folder, args.output)
