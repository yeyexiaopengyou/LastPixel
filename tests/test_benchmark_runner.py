import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from benchmark import run_benchmark as runner


def question(name, parent=None, image="img"):
    return dict(question_id=name, depends_on_question_id=parent, image_id=image,
                split="dev", prompt_text="电压？", reference_answer="PRIVATE")


def test_reject_out_of_order_and_cross_image():
    for rows in ([question("b", "a")], [question("a"), question("b", "a", "other")],
                 [question("a"), question("b", "a"), question("c", "a")]):
        with pytest.raises(ValueError):
            runner.assign_sessions(rows)


def gateway(charges, calls):
    costs = iter(charges)

    def handle(req):
        path = req.url.path
        calls.append(path)
        assert b"PRIVATE" not in req.content
        if path == "/api/scenes/upload":
            data = {"scene": {"scene_id": "s"}}
        elif path == "/api/sessions":
            data = {"session_id": "u", "used_bytes": 512,
                    "traditional_baseline_10kb": {"format": "jpeg", "encoded_bytes": 3,
                                                "data_base64": base64.b64encode(b"abc").decode()}}
        elif path.endswith("/agent/explore"):
            assert json.loads(req.content) == {"text": "电压？"}
            data = {"session_id": "u", "status": "final_reveal_ready", "abstained": True}
        else:
            cost = next(costs)
            data = {"session_id": "u", "step_count": 1, "budget": {
                "budget_bytes": 10240, "used_bytes": cost, "remaining_bytes": 10240-cost}}
        return httpx.Response(200, json=data)

    return httpx.Client(transport=httpx.MockTransport(handle), base_url="http://test")


def test_pairing_reuse_and_nonformal_report(tmp_path):
    calls = []
    out = tmp_path / "run"
    engine = SimpleNamespace(perceive=lambda req: SimpleNamespace(status="insufficient_evidence"))
    with gateway([10240, 10240], calls) as client:
        runner.run(client, [question("a"), question("b", "a")], {"img": runner.Path(__file__)}, out, engine)
        with pytest.raises(FileExistsError):
            runner.run(client, [question("a")], {}, out)
    assert calls.count("/api/sessions") == 1
    records = [json.loads(line) for line in (out/"records.jsonl").read_text().splitlines()]
    assert [r["incremental_bytes"] for r in records] == [10240, 3, 0, 0]
    for file in ("benchmark_report.json", "whole_image.json"):
        report = json.loads((out/file).read_text())
        assert report["non_formal"] and report["sessions"] == 1 and report["questions"] == 2
        assert report["task_accuracy"]["overall"]["accuracy_all_planned"] is None


@pytest.mark.parametrize("costs", [[10241], [3000, 2999]])
def test_invalid_ledger_never_publishes_summary(tmp_path, costs):
    out = tmp_path / "run"
    with gateway(costs, []) as client, pytest.raises(ValueError):
        runner.run(client, [question("a"), question("b", "a")][:len(costs)], {"img": runner.Path(__file__)}, out)
    assert not (out / "benchmark_report.json").exists()


def test_live_requires_ocr_before_billing():
    from receiver.perception.ocr_client import NullOCRClient
    with pytest.raises(RuntimeError, match="requires OCR"):
        runner.check_live_engine(SimpleNamespace(vlm_client=object(), _ocr=NullOCRClient()))


def test_dev_grading_rejects_missing_conditions_and_unlisted_readings():
    from benchmark.score_dev import grade
    refs = [dict(question_id="a", image_id="img", split="dev",
                 reference_answer="0.00 A", acceptable_variants=["0.00A"])]
    rows = [dict(question_id="a", image_id="img", split="dev", non_formal=True,
                 condition=c, answer=a) for c, a in (("active", "000"), ("whole_image", "0.00A"))]
    with pytest.raises(ValueError):
        grade(rows[:1], refs)
    scores = grade(rows, refs)["totals"]
    assert scores["active"]["other"] == scores["whole_image"]["exact_match"] == 1
    rows[0]["answer"] = None
    assert grade(rows, refs)["totals"]["active"]["no_answer"] == 1
