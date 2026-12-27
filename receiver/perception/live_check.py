"""Live self-check for real VLM/OCR wiring.

Generates synthetic images in memory (never reads sender images or disk photos)
and runs the full Perception pipeline:
    .env -> real VLM/OCR clients -> fusion -> FinalReveal (answered/abstained)

Usage:
    python -m receiver.perception.live_check
    python -m receiver.perception.live_check --ocr vlm --model qwen3-vl:4b-instruct
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import sys

from .bootstrap import build_perception_engine, describe_perception_config, load_environment
from .engine import PerceptionEngine
from .schemas import PerceptionRequest, VisualInput


def make_image(text: str, *, with_meter: bool = True) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=72)
        small = ImageFont.load_default(size=48)
    except TypeError:  # older Pillow
        font = small = ImageFont.load_default()
    if with_meter:
        draw.rectangle([110, 40, 530, 230], outline="black", width=7)
        draw.text((150, 90), text, fill="black", font=font)
        draw.text((280, 265), "DC", fill="black", font=small)
    # with_meter=False intentionally leaves a plain white image (honest-abstain check).
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _run(engine: PerceptionEngine, image_bytes: bytes, question: str):
    visual = VisualInput(image_bytes, "thumbnail")
    result = engine.perceive(PerceptionRequest(question=question, visual=visual, target_hint="数字仪表"))
    return result


def _crop_png(image_bytes: bytes, bbox_norm) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as source:
        width, height = source.size
        left = max(0, min(width - 1, int(bbox_norm[0] * width)))
        top = max(0, min(height - 1, int(bbox_norm[1] * height)))
        right = max(left + 1, min(width, int(bbox_norm[2] * width)))
        bottom = max(top + 1, min(height, int(bbox_norm[3] * height)))
        crop = source.crop((left, top, right, bottom))
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")
    return buffer.getvalue()


def run_explorer_check(env: dict, question: str = "仪表的电压是多少？") -> int:
    """Real multi-round loop with a fake in-memory gateway that crops the synthetic image."""
    from ..decision import SessionExplorer

    png = make_image("12.36V")
    encoded = base64.b64encode(png).decode("ascii")
    budget = 10240
    used, remaining = 2000, budget - 2000
    session = {"type": "SessionInit", "session_id": "live_explorer", "control_mode": "autonomous",
               "budget_bytes": budget, "used_bytes": used, "remaining_bytes": remaining,
               "thumbnail": {"format": "png", "data_base64": encoded, "encoded_bytes": len(png), "meta_bytes": 0}}
    transcript = {"type": "VoiceTranscript", "session_id": "live_explorer", "is_final": True, "text": question,
                  "raw_asr_text": question, "confidence": 0.98, "hotword_corrected": False,
                  "audio_duration_ms": 1500, "asr_latency_ms": 120, "user_edited": False,
                  "pointer_hint": None, "intent_type": "visual_qa"}
    explorer = SessionExplorer.from_env(env, max_rounds=4)
    requests = []

    def request_region(request):
        nonlocal used, remaining
        requests.append(dict(request))
        used = min(budget, used + 1500)
        remaining = budget - used
        crop = _crop_png(png, request["bbox_norm"])
        crop_b64 = base64.b64encode(crop).decode("ascii")
        return {"type": "RegionPacket", "session_id": "live_explorer", "round_index": request["round_index"],
                "accepted": True, "reject_reason": None, "cache_hit": False,
                "bbox_norm": list(request["bbox_norm"]),
                "crop": {"format": "png", "visual_mode": request["visual_mode"], "data_base64": crop_b64,
                         "encoded_bytes": len(crop), "meta_bytes": 0},
                "used_bytes": used, "remaining_bytes": remaining}

    hints: list[str] = []
    outcome = explorer.run(session, transcript, request_region, on_progress=hints.append)
    print("\n== multi-round explorer (fake in-memory gateway, real VLM/OCR) ==")
    print("requests:", json.dumps(requests, ensure_ascii=False, indent=2))
    print("progress:", hints)
    print("status history:", outcome.status_history)
    print("rounds:", outcome.rounds, "used:", outcome.used_bytes, "remaining:", outcome.remaining_bytes)
    print("final status:", outcome.status.value)
    print("FinalReveal:", json.dumps(outcome.final_reveal, ensure_ascii=False, indent=2))
    ok = outcome.final_reveal is not None and outcome.final_reveal.get("status") == "answered" \
        and "12.36" in (outcome.final_reveal.get("answer_text") or "")
    print("EXPLORER CHECK:", "PASS" if ok else "FAIL")
    return 0 if ok else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LastPixel perception live check")
    parser.add_argument("--ocr", choices=("rapidocr", "vlm", "none"), default=None, help="override OCR_PROVIDER")
    parser.add_argument("--model", default=None, help="override VLM_MODEL_NAME")
    parser.add_argument("--question", default="屏幕上的电压读数是多少？")
    parser.add_argument("--skip-blank", action="store_true", help="skip the honest-abstain blank-image check")
    parser.add_argument("--explorer", action="store_true", help="also run the multi-round SessionExplorer loop")
    args = parser.parse_args(argv)

    env = load_environment()
    if args.ocr:
        env["OCR_PROVIDER"] = args.ocr
    if args.model:
        env["VLM_MODEL_NAME"] = args.model

    print("== perception config ==")
    print(json.dumps(describe_perception_config(env), ensure_ascii=False, indent=2))
    try:
        engine = build_perception_engine(env, verify=True)
    except Exception as exc:
        print(f"CONFIG ERROR: {exc}")
        return 3

    answered_ok = False
    print("\n== readable synthetic gauge (expects '12.36V') ==")
    result = _run(engine, make_image("12.36V"), args.question)
    print(json.dumps(result._debug_dict(), ensure_ascii=False, indent=2))
    if result.vlm:
        print("vlm:", json.dumps({"target": result.vlm.target, "answer": result.vlm.answer,
                                  "bbox_norm": result.vlm.bbox_norm, "confidence": result.vlm.confidence}, ensure_ascii=False))
    if result.ocr:
        print("ocr:", json.dumps({"answer": result.ocr.answer, "text": result.ocr.text,
                                  "bbox_norm": result.ocr.bbox_norm, "confidence": result.ocr.confidence}, ensure_ascii=False))
    else:
        print("ocr: <no result; see ambiguities>")
    answered_ok = result.status == "answered" and "12.36" in (result.answer_candidate or "")

    # Public FinalReveal mapping (requires a session in MemoryEngine).
    from ..memory.memory_engine import MemoryEngine

    memory = MemoryEngine()
    image_b64 = base64.b64encode(make_image("12.36V")).decode("ascii")
    session = {"type": "SessionInit", "session_id": "live_check", "control_mode": "autonomous",
               "budget_bytes": 10240, "used_bytes": 1228, "remaining_bytes": 9012,
               "thumbnail": {"format": "png", "data_base64": image_b64, "encoded_bytes": len(base64.b64decode(image_b64))}}
    memory.start_session(session)
    reveal = PerceptionEngine.to_final_reveal(result, memory_engine=memory, session_id="live_check",
                                              used_bytes=1228, remaining_bytes=9012, request_count=1)
    print("\n== FinalReveal ==")
    print(json.dumps(reveal, ensure_ascii=False, indent=2))

    honest = True
    if not args.skip_blank:
        print("\n== blank image (expects abstain, never a made-up reading) ==")
        blank = _run(engine, make_image("", with_meter=False), args.question)
        print(json.dumps(blank._debug_dict(), ensure_ascii=False, indent=2))
        honest = blank.status != "answered"
        print("abstain check:", "PASS" if honest else "FAIL - model claimed an answer on a blank image")

    explorer_ok = True
    if args.explorer:
        explorer_ok = run_explorer_check(env, "仪表的电压是多少？") == 0

    print(f"\nREADABLE CHECK: {'PASS' if answered_ok else 'FAIL'}  ABSTAIN CHECK: {'PASS' if honest else 'FAIL'}"
          f"  EXPLORER CHECK: {'PASS' if explorer_ok else 'FAIL'}")
    return 0 if answered_ok and honest and explorer_ok else 2


if __name__ == "__main__":
    sys.exit(main())
