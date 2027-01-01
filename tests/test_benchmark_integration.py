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


@pytest.mark.parametrize("change", ["duplicate", "missing", "over", "mixed", "invalid_delta"])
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
    else:
        records[-1]["incremental_bytes"] = 10240
    with pytest.raises(ValueError):
        aggregate(records, questions, refs)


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
