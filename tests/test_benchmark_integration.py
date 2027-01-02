import json

import pytest
from fastapi.testclient import TestClient

from benchmark.publish_report import aggregate, CONDITIONS
from communication import benchmark_api
from communication.server import app


def sample():
    questions, refs, records = [], [], []
    for i in range(60):
        q = dict(question_id=str(i), image_id="img", depends_on_question_id=str(i-1) if i%2 else None)
        questions.append(q)
        refs.append(dict(q, split="eval_test", reference_answer="PRIVATE", acceptable_variants=[]))
        for condition in CONDITIONS:
            records.append(dict(q, condition=condition, split="test", input_mode="text",
                non_formal=True, included_in_formal_stats=False, execution_mode="configured",
                session_root=str(i-i%2), bytes=10240, incremental_bytes=0 if i%2 else 10240,
                source="gateway_ledger" if condition=="active" else "baseline_encoded_bytes",
                answer="PRIVATE" if i%2 else None))
    return records, questions, refs


def test_aggregate_counts_sessions_and_preserves_no_answer_denominator():
    records, questions, refs = sample()
    result = aggregate(records, questions, refs)
    assert "PRIVATE" not in json.dumps(result)
    for r in result.values():
        assert r["sessions"] == 30 and r["unanswered"] == 30 and r["non_formal"]
        assert r["task_accuracy"]["overall"]["accuracy_all_planned"] == .5
    for row in records:
        row["execution_mode"] = "offline"
    assert aggregate(records, questions, refs)["active"]["matched"] is None


@pytest.mark.parametrize("change", ["duplicate", "missing", "over", "mixed", "invalid_delta", "synthetic", "abstained_with_answer"])
def test_reject_bad_batches(change):
    records, questions, refs = sample()
    if change == "duplicate":
        records[-1] = records[0]
    elif change == "missing":
        records.pop()
    elif change == "over":
        records[-1]["bytes"] = 10241
    elif change == "mixed":
        records[-1]["execution_mode"] = "offline"
    elif change == "synthetic":
        records[0]["synthetic_fixture"] = True
    elif change == "abstained_with_answer":
        records[2]["abstained"] = True
    else:
        records[-1]["incremental_bytes"] = 10240
    with pytest.raises(ValueError):
        aggregate(records, questions, refs)


def test_whitespace_only_answer_counts_as_unanswered_and_multi_tier_aggregate():
    from benchmark.publish_report import aggregate_tiers

    records, questions, refs = sample()
    records[0]["answer"] = "   \t\n "
    out = aggregate(records, questions, refs)
    assert out["active"]["unanswered"] == 30
    assert out["active"]["matched"] == 30

    by_budget = {}
    for b in (1024, 10240, 20480):
        tier_recs, qs, rs = sample()
        for r in tier_recs:
            r["bytes"] = min(b, 900 if b == 1024 else b)
            r["incremental_bytes"] = 0 if int(r["question_id"]) % 2 else r["bytes"]
            r["budget_bytes"] = b
            r["execution_mode"] = "offline"
            r["answer"] = None
        by_budget[b] = tier_recs
    multi = aggregate_tiers(by_budget, questions, refs, commit="abc1234", generated_at="2027-01-02T00:00:00Z")
    assert multi["report_schema"] == "lastpixel.benchmark.budget_tiers.v0.1"
    assert [t["budget_kb"] for t in multi["tiers"]] == [1, 10, 20]
    assert multi["tiers"][0]["experiment"] is False
    assert multi["tiers"][2]["experiment"] is True
    assert multi["tiers"][2]["excluded_from_formal_10kb"] is True
    assert multi["tiers"][1]["active"]["task_accuracy"]["overall"]["accuracy_all_planned"] is None


def test_no_remote_trigger_or_answer_fields(monkeypatch, tmp_path):
    path = tmp_path / "latest.json"
    monkeypatch.setattr(benchmark_api, "REPORT", path)
    with TestClient(app) as client:
        assert client.get("/api/benchmark").json() == {"reports": None, "can_run_offline": False}
        assert client.post("/api/benchmark/offline").status_code == 403
        path.write_text(json.dumps(aggregate(*sample())), encoding="utf8")
        data = client.get("/api/benchmark").json()
        assert data["reports"]["active"]["matched"] == 30
        assert "PRIVATE" not in json.dumps(data)


def test_rejected_steps_do_not_count_as_received_images():
    records, questions, refs = sample()
    for row in records:
        if row["condition"] == "active":
            row.update(steps=1, accepted_crops=0)
    assert aggregate(records, questions, refs)["active"]["sessions_with_crop"] == 0
    records[0]["accepted_crops"] = 1
    assert aggregate(records, questions, refs)["active"]["sessions_with_crop"] == 1
    records[0]["accepted_crops"] = 2
    with pytest.raises(ValueError):
        aggregate(records, questions, refs)
