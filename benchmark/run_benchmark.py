"""Paired visual benchmark. All outputs are non-formal until independent review."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __package__:
    from . import eval_inputs as inputs
else:
    sys.path.insert(0, str(ROOT))
    import eval_inputs as inputs

LIMIT = 10240


def assign_sessions(rows):
    roots, last = {}, {}
    for row in rows:
        qid = row["question_id"]
        parent = row.get("depends_on_question_id")
        root = roots.get(parent) if parent else qid
        if qid in roots or (parent and (not root or last[root] != (parent, row["image_id"]))):
            raise ValueError("Missing, branched, reversed or cross-image dependency")
        roots[qid] = root
        last[root] = (qid, row["image_id"])
    return roots


def prepare(root, split):
    images, questions, audio = [
        inputs.vd._load_rows(str(root / name), role)[0]
        for name, role in (("images/manifest.json", "images"), ("images/questions.json", "questions"),
                           ("audio_samples/audio_manifest.json", "audio"))
    ]
    result = inputs.build_eval_inputs(images, questions, audio, audio_base_dir=root / "audio_samples")
    if not result["ok"]:
        raise ValueError(f"Invalid manifests: {len(result['errors'])} errors")
    rows = [q for q in result["rows"] if q["split"] == ("test" if split == "eval_test" else "dev")]
    if not rows:
        raise ValueError("Empty split")
    assign_sessions(rows)
    folder = (root / "images" / split / "raw_images_sender_only").resolve(strict=True)
    if not folder.is_relative_to(root.resolve()):
        raise ValueError("Sender directory outside dataset")
    files = {}
    for image in images:
        if image["split"] != split:
            continue
        p = (folder / image["raw_filename_sender_only"]).resolve(strict=True)
        if p.parent != folder or hashlib.sha256(p.read_bytes()).hexdigest() != image["sha256"]:
            raise ValueError("Sender image path or hash mismatch")
        files[image["image_id"]] = p
    if not all(q["image_id"] in files for q in rows):
        raise ValueError("Missing image in selected split")
    return rows, files


def response(r):
    r.raise_for_status()
    return r.json()


def baseline(result, question, engine):
    from receiver.perception import PerceptionRequest, VisualInput
    data = base64.b64decode(result["data_base64"], validate=True)
    if len(data) != result["encoded_bytes"] or not 0 < len(data) <= LIMIT:
        raise ValueError("Invalid baseline charge")
    visual = VisualInput(data, "thumbnail", mime_type="image/" + result["format"])
    answer = engine.perceive(PerceptionRequest(question=question, visual=visual))
    return {"condition": "whole_image", "bytes": len(data), "source": "baseline_encoded_bytes",
            "status": answer.status, "answer": answer.answer_candidate if answer.status == "answered" else None}


def run_one(client, init, q, engine):
    url = "/api/sessions/" + init["session_id"]
    prompt = q["prompt_text"]
    result = response(client.post(url + "/agent/explore", json={"text": prompt}))
    state = response(client.get(url))
    budget = state["budget"]
    used = budget["used_bytes"]
    if (result["session_id"] != init["session_id"] or state["session_id"] != init["session_id"]
            or budget["budget_bytes"] != LIMIT or type(used) is not int
            or not 0 < init["used_bytes"] <= used <= LIMIT or budget["remaining_bytes"] != LIMIT - used):
        raise ValueError("Inconsistent session ledger")
    if result["status"] in {"aborted", "invalid_input", "integration_error", "gateway_unavailable"}:
        raise ValueError("Agent did not complete the request")
    records = [{"condition": "active", "bytes": used, "source": "gateway_ledger",
                "steps": state["step_count"], "abstained": result["abstained"], "status": result["status"],
                "answer": result["answer_text"] if result["abstained"] is False else None}]
    if engine is not None:
        records.append(baseline(init["traditional_baseline_10kb"], prompt, engine))
    return [dict(r, question_id=q["question_id"], image_id=q["image_id"], input_mode="text",
                 non_formal=True, included_in_formal_stats=False) for r in records]


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def run(client, rows, files, out, engine=None, execution="offline"):
    roots = assign_sessions(rows)
    out.mkdir(parents=True, exist_ok=False)
    sessions, charges_by_session = {}, {}
    scenes = {}
    results = []
    with (out / "records.jsonl").open("x", encoding="utf8") as log:
        for q in rows:
            key = q["image_id"]
            if key not in scenes:
                raw = files[key].read_bytes()
                upload = response(client.post("/api/scenes/upload", json={
                    "image_base64": base64.b64encode(raw).decode("ascii")}))
                scenes[key] = upload["scene"]["scene_id"]
            root = roots[q["question_id"]]
            if root not in sessions:
                sessions[root] = response(client.post("/api/sessions", json={
                    "scene_id": scenes[key], "budget_bytes": LIMIT,
                    "control_mode": "autonomous", "voice_mode": "mute"}))
            for record in run_one(client, sessions[root], q, engine):
                pair = (root, record["condition"])
                delta = record["bytes"] - charges_by_session.get(pair, 0)
                if delta < 0:
                    raise ValueError("Session ledger decreased")
                charges_by_session[pair] = record["bytes"]
                record.update(session_root=root, incremental_bytes=delta, split=q["split"], execution_mode=execution)
                log.write(json.dumps(record, ensure_ascii=False) + "\n")
                log.flush()
                results.append(record)
    for condition in sorted({r["condition"] for r in results}):
        subset = [r for r in results if r["condition"] == condition]
        charges = [v for (_, c), v in charges_by_session.items() if c == condition]
        report = {"report_schema": "lastpixel.benchmark.offline_summary.v0.1",
                  "mode": "visual_text_preview", "execution_mode": execution, "split": rows[0]["split"], "non_formal": True, "synthetic_fixture": False,
                  "sessions": len(charges), "condition": condition, "source": subset[0]["source"], "questions": len(subset),
                  "responses_with_answer": sum(bool(r["answer"]) for r in subset),
                  "task_accuracy": {"overall": {"accuracy_all_planned": None}},
                  "ledger_charged_bytes": {"image_bytes": {
                      "min": min(charges), "median": median(charges), "max": max(charges)}}}
        save(out / ("benchmark_report.json" if condition == "active" else "whole_image.json"), report)
        print(condition, len(subset), "median bytes", median(charges), "non-formal")


def check_live_engine(engine):
    """Check both fusion inputs before the first billable VLM request."""
    from receiver.perception.ocr_client import NullOCRClient, RapidOCRClient
    from receiver.perception.vlm_client import NullVLMClient
    if engine.vlm_client is None or isinstance(engine.vlm_client, NullVLMClient):
        raise RuntimeError("Live run requires a configured VLM")
    ocr = engine._ocr
    if ocr is None or isinstance(ocr, NullOCRClient):
        raise RuntimeError("Fusion requires OCR. Configure OCR_PROVIDER and verify it first.")
    if isinstance(ocr, RapidOCRClient):
        ocr._get_runner()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, default=ROOT / "datasets")
    parser.add_argument("--split", choices=("dev", "eval_test"), default="dev")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--url", help="Explicit remote gateway, active condition only")
    parser.add_argument("--live", action="store_true", help="Allow configured models and explicit remote upload")
    args = parser.parse_args()
    if args.url:
        url = urlsplit(args.url)
        local = url.hostname in ("127.0.0.1", "localhost", "::1") and url.scheme == "http"
        if (not args.live or not url.hostname or url.username or url.password or url.query or url.fragment
                or (not local and url.scheme != "https")):
            parser.error("Remote run requires --live and HTTPS (HTTP on loopback only)")
    rows, files = prepare(args.datasets, args.split)
    if args.url:
        import httpx
        with httpx.Client(base_url=args.url, timeout=120, trust_env=False) as client:
            run(client, rows, files, args.out, execution="remote")
    else:
        if not args.live:
            os.environ["LASTPIXEL_OFFLINE"] = "1"
        elif os.environ.get("LASTPIXEL_OFFLINE") == "1":
            parser.error("--live conflicts with LASTPIXEL_OFFLINE=1")
        from fastapi.testclient import TestClient
        from communication.server import app
        with TestClient(app) as client:
            engine = app.state.agent_bridge.explorer().perception
            if args.live:
                check_live_engine(engine)
            run(client, rows, files, args.out, engine,
                execution="offline" if os.environ.get("LASTPIXEL_OFFLINE") == "1" else "configured")


if __name__ == "__main__":
    main()
