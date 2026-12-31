"""Round-2 Tester audit: real 60-question artifacts and publication guards.

These tests only read the committed datasets and latest report; they never
call a model, upload an image, or write into datasets/.
"""
import json
from pathlib import Path

import pytest

from benchmark import publish_report as publication
from benchmark import run_benchmark as runner
from benchmark.eval_inputs import OFFLINE_GRADING_ONLY_FIELDS


ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "datasets"


@pytest.mark.parametrize(
    "split, question_count, image_count, session_count",
    [("eval_test", 60, 20, 40), ("dev", 12, 6, 8)],
)
def test_real_dataset_prepare_scope_privacy_and_sessions(
    split, question_count, image_count, session_count
):
    rows, files = runner.prepare(DATASETS, split)
    assert len(rows) == question_count
    assert len(files) == image_count
    roots = runner.assign_sessions(rows)
    assert len(set(roots.values())) == session_count
    assert {row["split"] for row in rows} == {"test" if split == "eval_test" else "dev"}
    for row in rows:
        assert row["prompt_text"]
        assert row["image_id"] in files
        assert not (set(OFFLINE_GRADING_ONLY_FIELDS) & set(row))


def _sample_records():
    questions, refs, records = [], [], []
    for i in range(60):
        q = dict(question_id=str(i), image_id="img",
                 depends_on_question_id=str(i - 1) if i % 2 else None)
        questions.append(q)
        refs.append(dict(q, split="eval_test", reference_answer="PRIVATE",
                         acceptable_variants=[]))
        for condition in publication.CONDITIONS:
            records.append(dict(
                q, condition=condition, split="test", input_mode="text",
                non_formal=True, included_in_formal_stats=False,
                execution_mode="configured", session_root=str(i - i % 2),
                bytes=10240, incremental_bytes=0 if i % 2 else 10240,
                source=("gateway_ledger" if condition == "active"
                        else "baseline_encoded_bytes"),
                answer="PRIVATE" if i % 2 else None,
            ))
    return records, questions, refs


@pytest.mark.parametrize(
    "change",
    [
        "wrong_source", "wrong_session_root", "changed_whole_image", "zero_charge",
        "wrong_image", "wrong_input_mode", "included_true", "non_formal_false",
        "wrong_split",
    ],
)
def test_aggregate_rejects_additional_invalid_records(change):
    records, questions, refs = _sample_records()
    if change == "wrong_source":
        records[-1]["source"] = "gateway_ledger"
    elif change == "wrong_session_root":
        records[-1]["session_root"] = "x"
    elif change == "changed_whole_image":
        records[1]["bytes"] = 10239
    elif change == "zero_charge":
        records[0].update(bytes=0, incremental_bytes=0)
    elif change == "wrong_image":
        records[0]["image_id"] = "other"
    elif change == "wrong_input_mode":
        records[0]["input_mode"] = "voice"
    elif change == "included_true":
        records[0]["included_in_formal_stats"] = True
    elif change == "non_formal_false":
        records[0]["non_formal"] = False
    elif change == "wrong_split":
        records[0]["split"] = "dev"
    with pytest.raises(ValueError):
        publication.aggregate(records, questions, refs)


def test_aggregate_exact_variant_strips_outer_whitespace_only():
    records, questions, refs = _sample_records()
    for row in records:
        if row["condition"] == "active" and row["question_id"] == "0":
            row["answer"] = "  PRIVATE \n"
        if row["condition"] == "active" and row["question_id"] == "1":
            row["answer"] = "private"  # case is not normalized by the stated rule
    report = publication.aggregate(records, questions, refs)["active"]
    assert report["questions"] == 60
    assert report["matched"] == 30
    assert report["unanswered"] == 29
    assert report["responses_with_answer"] == 31
    # 60 = matched 30 + other 1 + unanswered 29
    assert 60 - report["matched"] - report["unanswered"] == 1


def test_publish_reads_real_60_question_inputs_and_never_writes_on_failure(tmp_path):
    questions = [q for q in json.loads(
        (DATASETS / "images/questions.json").read_text(encoding="utf-8-sig")
    )["items"] if q["split"] == "eval_test"]
    assert len(questions) == 60
    roots = {}
    for q in questions:
        parent = q.get("depends_on_question_id")
        roots[q["question_id"]] = roots[parent] if parent else q["question_id"]
    records = []
    for condition in publication.CONDITIONS:
        root_bytes = {}
        for q in questions:
            qid = q["question_id"]
            root = roots[qid]
            used = 10240 if condition == "active" else 9060
            prior = root_bytes.get(root, 0)
            root_bytes[root] = used
            records.append(dict(
                condition=condition, question_id=qid, image_id=q["image_id"],
                split="test", input_mode="text", non_formal=True,
                included_in_formal_stats=False, execution_mode="offline",
                session_root=root, bytes=used, incremental_bytes=used - prior,
                source=("gateway_ledger" if condition == "active"
                        else "baseline_encoded_bytes"),
                answer=None,
            ))
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "records.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
    out = tmp_path / "published.json"
    publication.publish(folder, out)
    report = json.loads(out.read_text(encoding="utf-8"))
    for condition in publication.CONDITIONS:
        assert report[condition]["questions"] == 60
        assert report[condition]["sessions"] == 40
        assert report[condition]["unanswered"] == 60
        assert report[condition]["task_accuracy"]["overall"]["accuracy_all_planned"] is None
        assert report[condition]["non_formal"] is True

    existing = tmp_path / "keep.json"
    existing.write_text('{"keep": true}', encoding="utf-8")
    empty = tmp_path / "empty-run"
    empty.mkdir()
    (empty / "records.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        publication.publish(empty, existing)
    assert existing.read_text(encoding="utf-8") == '{"keep": true}'


def test_committed_latest_report_is_aggregate_only_and_within_budget():
    report = json.loads(
        (ROOT / "benchmark/results/latest.json").read_text(encoding="utf-8")
    )
    assert set(report) == set(publication.CONDITIONS)

    def keys(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                yield key
                yield from keys(value)
        elif isinstance(obj, list):
            for value in obj:
                yield from keys(value)

    forbidden = {"question_id", "image_id", "prompt_text", "reference_answer",
                 "acceptable_variants", "answer", "answer_text", "records"}
    for condition in publication.CONDITIONS:
        block = report[condition]
        assert block["condition"] == condition
        assert block["questions"] == 60
        assert block["sessions"] == 40
        assert block["non_formal"] is True
        assert block["synthetic_fixture"] is False
        assert block["split"] == "test"
        assert block["source"] == ("gateway_ledger" if condition == "active"
                                   else "baseline_encoded_bytes")
        assert block["responses_with_answer"] == 60 - block["unanswered"]
        image_bytes = block["ledger_charged_bytes"]["image_bytes"]
        assert 0 < image_bytes["min"] <= image_bytes["median"] <= image_bytes["max"] <= 10240
        assert not (forbidden & set(keys(block)))
