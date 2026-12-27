"""Offline smoke check. Run from repository root with -m tools.check_workbench."""
import os
import io
from PIL import Image
import socket
import threading
import asyncio
import json
from unittest.mock import patch
from contextlib import contextmanager
from time import monotonic, sleep

import uvicorn
from playwright.sync_api import sync_playwright


@contextmanager
def server():
    os.environ["LASTPIXEL_OFFLINE"] = "1"
    from communication.server import app
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        service = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        worker = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not service.started:
                if not worker.is_alive() or monotonic() > deadline:
                    raise RuntimeError("Server did not start")
                sleep(.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            service.should_exit = True
            worker.join(5)


def main():
    with server() as origin, sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text[:180]) if m.type == "error" else None)
        page.on("response", lambda r: errors.append(r.url) if r.status >= 400 else None)
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        try:
            page.goto(origin + "/app/", wait_until="networkidle")
            if page.is_visible("#btn-tour-skip"):
                page.click("#btn-tour-skip")
            page.select_option("#tts-mode-select", "mute")
            white = io.BytesIO()
            Image.new("RGB", (640, 480), "white").save(white, "PNG")
            upload = {"name":"blank.png","mimeType":"image/png","buffer":white.getvalue()}
            messages = []
            page.on("websocket", lambda w: w.on("framereceived", lambda data: messages.append(data[:150])))
            def send_image():
                page.set_input_files("#file-input", upload)
                page.wait_for_function("document.querySelector('#ws-text').textContent.includes('在线')")
                page.fill("#query-input","图里有几只猫？")
                page.click("#btn-send-text")
            refused = "document.querySelector('#answer-banner-host').innerText.includes('证据不足')"
            send_image()
            page.wait_for_function(refused)
            assert any("RegionPacket" in x for x in messages), messages
            # Deliberately block synthesis in this in-process test server only.
            from communication.server import app
            started, cancelled = threading.Event(), threading.Event()

            async def blocked(**kwargs):
                started.set()
                try:
                    await asyncio.sleep(10)
                finally:
                    cancelled.set()

            with patch.object(app.state.gateway, "synthesize", blocked):
                page.evaluate("""async () => {
                    const init = await (await fetch('/api/sessions',{method:'POST',
                      headers:{'Content-Type':'application/json'},body:'{}'})).json();
                    window.events = [];
                    window.testSocket = new WebSocket(location.origin.replace('http','ws')+'/ws/sessions/'+init.session_id);
                    testSocket.onmessage = ev => {
                      const packet = JSON.parse(ev.data);
                      events.push(packet);
                      if(packet.type==='SessionState') testSocket.send(JSON.stringify({
                        type:'RequestReveal',status:'abstained',abstained:true,abstention_reason:'test'}));
                    };
                }""")
                assert started.wait(3)
                page.evaluate("testSocket.send(JSON.stringify({type:'BargeIn'}))")
                page.wait_for_function("events.some(e=>e.type==='BargeInAck' && e.stopped_tts)")
                assert cancelled.wait(1)
                page.wait_for_function("events.some(e=>e.type==='TurnStopped')")
                assert page.evaluate("!events.some(e=>e.type==='FinalReveal')")
                page.evaluate("testSocket.close()")
            page.click("#btn-gateway-demo")
            page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')")
            page.wait_for_selector("#btn-gateway-demo:enabled")
            print(page.inner_text("#answer-banner-host"))
            page.click("#btn-stage-truth")
            page.wait_for_function("PixelCanvas.stages().active.state.groundTruth?.naturalWidth > 640")
            assert page.evaluate("PixelCanvas.stages().active.state.groundTruth.src === LastPixelApp.state.truthUrl")
            assert page.evaluate("LastPixelApp.state.archived")
            assert page.evaluate("""async () => {
                const samples = await (await fetch('/api/replays/sample')).json();
                return samples.replays.every(r => JSON.stringify(ReplayCard.normalize(r).transcripts)
                   === JSON.stringify(r.transcripts));
            }""")
            assert page.evaluate("""async () => {
                const init = await (await fetch('/api/sessions',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();
                const ws = new WebSocket(location.origin.replace('http','ws')+'/ws/sessions/'+init.session_id);
                return await new Promise(resolve => {
                  setTimeout(() => resolve(false),4000);
                  ws.onmessage = ({data}) => {
                    const m = JSON.parse(data);
                    if(m.type==='SessionState') ws.send(JSON.stringify({type:'VoiceInput',mime_type:'audio/wav',audio_base64:btoa('not-wav')}));
                    else if(m.type==='Error') ws.send(JSON.stringify({type:'BargeIn'}));
                    else {ws.close();resolve(m.type==='BargeInAck' && !m.stopped_tts);}
                  };
                });
            }""")
            page.click('[data-target="page-benchmark"]')
            page.set_input_files("#bench-file-input","benchmark/results/summary_fixture_selftest.json")
            page.wait_for_function("document.querySelector('#kpi-acc').innerText==='50%'")
            assert "非正式" in page.inner_text("#benchmark-charts-root")
            assert page.inner_text("#kpi-ttfa") == "850 ms"
            assert page.inner_text("#kpi-handsfree") == "30%"
            assert page.inner_text("#kpi-bytes") == "9216 B"
            page.set_input_files("#bench-file-input", {
                "name":"partial.json", "mimeType":"application/json",
                "buffer":json.dumps({"report_schema":"lastpixel.benchmark.offline_summary.v0.1",
                                     "task_accuracy":{"overall":{"accuracy_all_planned":0}}}).encode()
            })
            page.wait_for_function("document.querySelector('#kpi-acc').innerText==='0%'")
            assert page.inner_text("#kpi-ttfa") == "未知"
            assert page.inner_text("#kpi-handsfree") == "未知"
            page.click("#btn-reset-bench")
            page.wait_for_selector("#page-benchmark canvas")
            page.click('[data-target="page-explorer"]')
            page.wait_for_selector("#replay-cards-container button")
            print("gallery", page.locator(".wb-gallery-item").count())
            with page.expect_download() as pending:
                page.locator('#replay-cards-container [data-act="export"]').first.click()
            with pending.value.path().open(encoding="utf8") as f:
                exported = json.load(f)
            assert exported["transcripts"]
            page.locator('#replay-cards-container [data-act="replay"]').first.click()
            page.wait_for_selector("#page-demo")
            page.wait_for_timeout(2000)
            page.set_viewport_size({"width":390,"height":844})
            for tab in ("demo","explorer","benchmark"):
                page.click(f'[data-target="page-{tab}"]')
                width = page.evaluate("document.documentElement.scrollWidth")
                print(tab, width)
                assert width <= 390
            page.set_viewport_size({"width":1440,"height":960})
            page.click('[data-target="page-demo"]')
            page.click('[data-mode="copilot"]')
            send_image()
            for _ in range(3):
                page.click("#btn-copilot-skip")
            page.wait_for_function(refused)
            assert "置信度" not in page.inner_text("#answer-banner-host")
            assert page.evaluate("LastPixelApp.state.trace.length") == 0
            page.click('[data-mode="manual"]')
            send_image()
            page.evaluate("PixelCanvas.stages().active.opts.onSelect({},[0.1,0.1,0.6,0.6])")
            page.select_option("#manual-visual-mode","grayscale")
            page.click("#btn-manual-send")
            page.wait_for_function("LastPixelApp.state.trace.length===1")
            assert page.evaluate("LastPixelApp.state.trace[0].packet.crop.visual_mode") == "grayscale"
        finally:
            print("browser errors", errors)
            browser.close()
        assert not errors, errors


if __name__ == "__main__":
    main()
