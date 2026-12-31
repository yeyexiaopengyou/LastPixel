"""Offline dev-only exact-match audit. Never load this module in inference."""
import argparse
from collections import Counter
import json
from pathlib import Path


def grade(rows, annotations):
    refs = {a["question_id"]: a for a in annotations}
    if len(refs) != len(annotations) or not rows:
        raise ValueError("Missing data or duplicate references")
    seen = set()
    totals = {"active": Counter(), "whole_image": Counter()}
    details = []
    for row in rows:
        qid, condition = row["question_id"], row["condition"]
        key = (qid, condition)
        ref = refs[qid]
        if (key in seen or row["split"] != "dev" or ref["split"] != "dev"
                or row["image_id"] != ref["image_id"] or row["non_formal"] is not True):
            raise ValueError("Invalid dev pair")
        seen.add(key)
        answer = row["answer"]
        allowed = {ref["reference_answer"], *ref["acceptable_variants"]}
        outcome = "no_answer" if not answer else "exact_match" if answer.strip() in allowed else "other"
        totals[condition][outcome] += 1
        details.append(dict(question_id=qid, condition=condition, outcome=outcome))
    if any((qid, c) not in seen for qid, _ in seen for c in totals):
        raise ValueError("Missing comparison condition")
    return dict(non_formal=True, questions=len(seen)//2, reference_count=len(refs),
                rule="exact listed variants only", totals=totals, details=details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("records", type=Path)
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "datasets/images/dev/annotations_offline_only/annotations.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = [json.loads(line) for line in args.records.read_text(encoding="utf8").splitlines()]
    print(json.dumps(grade(rows, data["items"]), ensure_ascii=False, indent=2))
