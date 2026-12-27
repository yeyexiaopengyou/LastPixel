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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LastPixel perception live check")
    parser.add_argument("--ocr", choices=("rapidocr", "vlm", "none"), default=None, help="override OCR_PROVIDER")
    parser.add_argument("--model", default=None, help="override VLM_MODEL_NAME")
    parser.add_argument("--question", default="屏幕上的电压读数是多少？")
    parser.add_argument("--skip-blank", action="store_true", help="skip the honest-abstain blank-image check")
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

    print(f"\nREADABLE CHECK: {'PASS' if answered_ok else 'FAIL'}  ABSTAIN CHECK: {'PASS' if honest else 'FAIL'}")
    return 0 if answered_ok and honest else 2


if __name__ == "__main__":
    sys.exit(main())
