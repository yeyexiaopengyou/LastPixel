"""Serve only aggregate reports. Local reruns cannot use a model or a caller-supplied path."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

from fastapi import HTTPException, Request

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmark/results/latest.json"


def local(request):
    return (request.client is not None and request.client.host in {"127.0.0.1", "::1"}
            and request.url.hostname in {"127.0.0.1", "::1", "localhost"})


def install_benchmark(app):
    lock = asyncio.Lock()

    @app.get("/api/benchmark")
    async def latest(request: Request):
        payload = {
            "reports": json.loads(REPORT.read_text(encoding="utf8")) if REPORT.is_file() else None,
            "can_run_offline": local(request),
        }
        tiers_path = REPORT.parent / "tiers.json"
        if tiers_path.is_file():
            payload["tiers"] = json.loads(tiers_path.read_text(encoding="utf8"))
        return payload

    @app.post("/api/benchmark/offline")
    async def offline(request: Request):
        if not local(request) or request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Local same-origin request required")
        if lock.locked():
            raise HTTPException(409, "Benchmark already running")
        async with lock:
            env = dict(os.environ, LASTPIXEL_OFFLINE="1", LASTPIXEL_LIVE_OCR="0", LASTPIXEL_LIVE_VLM="0")
            with tempfile.TemporaryDirectory(prefix="lastpixel-eval-") as tmp:
                folder = Path(tmp) / "batch"
                output = Path(tmp) / "preview.json"
                for args in (("benchmark.run_benchmark", "--split", "eval_test", "--out", str(folder)),
                             ("benchmark.publish_report", str(folder), "--output", str(output))):
                    process = await asyncio.create_subprocess_exec(
                        sys.executable, "-B", "-m", *args, cwd=ROOT, env=env,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    try:
                        if await asyncio.wait_for(process.wait(), timeout=600):
                            raise HTTPException(500, "Offline benchmark failed")
                    except asyncio.TimeoutError:
                        raise HTTPException(504, "Benchmark timed out") from None
                    finally:
                        if process.returncode is None:
                            process.kill()
                            await process.wait()
                return {"reports": json.loads(output.read_text(encoding="utf8"))}
