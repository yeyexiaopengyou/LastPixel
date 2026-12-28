"""End-to-end latency probe for the Role #4 agent endpoint on a running gateway.

Usage (gateway must be running):
    python tests/measure_agent_latency.py --base-url http://127.0.0.1:8000
    python tests/measure_agent_latency.py --question "右上角第三个仪表的电压是多少？" --runs 3

Requires the project requirements (httpx). No API keys are read or printed.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from typing import Any

import httpx

DEFAULT_QUESTIONS = (
    ("electronics_lab_01", "右上角第三个仪表的电压是多少？"),
    ("equipment_nameplate_01", "设备的额定功率是多少？"),
    ("industrial_panel_01", "哪个开关处于断开状态？"),
)


def _post(client: httpx.Client, url: str, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
    started = time.perf_counter()
    response = client.post(url, json=payload)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.raise_for_status()
    return response.json(), elapsed_ms


def run_one(client: httpx.Client, base: str, scene_id: str, question: str, *, reveal: bool, voice_mode: str) -> dict[str, Any]:
    session, session_ms = _post(client, f"{base}/api/sessions", {
        "scene_id": scene_id, "control_mode": "autonomous", "voice_mode": voice_mode, "budget_bytes": 10240,
    })
    session_id = session["session_id"]
    result, agent_ms = _post(client, f"{base}/api/sessions/{session_id}/agent/explore", {"text": question})
    final = result.get("final_reveal") or {}
    entry: dict[str, Any] = {
        "scene_id": scene_id,
        "question": question,
        "session_ms": round(session_ms, 1),
        "agent_http_ms": round(agent_ms, 1),
        "agent_reported_ms": result.get("latency_ms"),
        "rounds": result.get("rounds"),
        "status": result.get("status"),
        "final_status": final.get("status"),
        "answer_text": final.get("answer_text"),
        "confidence": final.get("confidence"),
        "used_bytes": (final.get("summary_metrics") or {}).get("total_used_bytes", session.get("used_bytes")),
        "remaining_bytes": (final.get("summary_metrics") or {}).get("remaining_bytes", session.get("remaining_bytes")),
        "progress_hints": result.get("progress_hints"),
        "status_history": result.get("status_history"),
        "thumbnail_bytes": (session.get("thumbnail") or {}).get("encoded_bytes"),
    }
    if reveal and result.get("reveal_request") is not None:
        revealed, reveal_ms = _post(client, f"{base}/api/sessions/{session_id}/reveal", result["reveal_request"])
        entry["reveal_http_ms"] = round(reveal_ms, 1)
        entry["revealed_status"] = revealed.get("status")
        entry["ground_truth_base64_len"] = len(revealed.get("ground_truth_image_base64") or "")
        entry["tts_audio_base64_len"] = len(((revealed.get("speech_output") or {}).get("audio_base64")) or "")
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure LastPixel agent latency on a running gateway")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--question", default=None)
    parser.add_argument("--scene", default="electronics_lab_01")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--no-reveal", action="store_true")
    parser.add_argument("--voice-mode", default="mute", choices=("mute", "final_only", "full"))
    parser.add_argument("--output", default=None, help="optional path to write the JSON results")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    questions = ((args.scene, args.question),) * args.runs if args.question else DEFAULT_QUESTIONS[: args.runs]
    results: list[dict[str, Any]] = []
    with httpx.Client(timeout=180.0, trust_env=False) as client:
        health = client.get(f"{base}/api/health").json()
        print("agent health:", json.dumps(health.get("agent"), ensure_ascii=False))
        for scene_id, question in questions:
            entry = run_one(client, base, scene_id, question, reveal=not args.no_reveal, voice_mode=args.voice_mode)
            results.append(entry)
            print(json.dumps(entry, ensure_ascii=False))

    latencies = [(item.get("agent_reported_ms") or item["agent_http_ms"]) for item in results]
    summary = {
        "runs": len(results),
        "agent_latency_ms": latencies,
        "median_agent_latency_ms": round(statistics.median(latencies), 1) if latencies else None,
        "all_answered": all(item.get("final_status") == "answered" for item in results),
        "results": results,
    }
    print("\nSUMMARY")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
