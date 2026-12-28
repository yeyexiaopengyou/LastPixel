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


def check_upload_memory(page, width):
    import random
    from receiver.perception import Observation, PerceptionEngine

    class Sensor:
        def analyze(self, image, *, question, **kwargs):
            answer = "直流" if question == "这个仪表显示的是直流还是交流？" else "6.72V"
            return Observation(target="数字万用表", answer=answer, confidence=.96,
                               bbox_norm=(.22,.32,.65,.75), evidence_text=answer)
        recognize = analyze

    def check_budget():
        assert page.input_value("#budget-slider") == "10"
        assert page.inner_text("#budget-label") == "10,240 B"
        assert page.inner_text("#budget-text") == "10,240"
        assert page.locator("#budget-presets .is-active").get_attribute("data-kb") == "10"

    page.click('[data-target="page-explorer"]')
    cards = page.locator("#replay-cards-container [data-replay-id]")
    page.wait_for_selector("#replay-cards-container [data-replay-id]")
    assert cards.count() == 3 and all("模拟回放" in s for s in cards.all_inner_texts())
    assert page.evaluate("""() => {
        const box = document.createElement('div');
        ReplayCard.renderReplayCard(box, {final_reveal:{confidence:null}});
        return box.textContent.includes("置信度未知") && !box.textContent.includes("已核验");
    }""")
    page.click('[data-target="page-demo"]')
    page.click('[data-kb="50"]')
    page.wait_for_function("LastPixelApp.state.lastSessionInit.budget_bytes===51200")
    page.click("#btn-gateway-demo")
    page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')")
    check_budget()
    print("lab", width, page.inner_text("#used-bytes"), "B")
    page.click("#btn-reset")
    page.wait_for_function("!LastPixelApp.state.archived && !!LastPixelApp.state.sessionId")
    page.click('[data-kb="50"]')
    page.wait_for_function("LastPixelApp.state.lastSessionInit.budget_bytes===51200")
    buf = io.BytesIO()
    Image.frombytes("L", (720,540), random.Random(422).randbytes(720*540)).save(buf, "PNG")
    engine = PerceptionEngine(vlm_client=Sensor(), ocr_client=Sensor())
    with patch("communication.receiver_bridge.PerceptionEngine", return_value=engine):
        page.set_input_files("#file-input", dict(name="noise.png", mimeType="image/png", buffer=buf.getvalue()))
        page.wait_for_function("LastPixelApp.state.remote?.readyState===1 && LastPixelApp.state.wsOnline")
        check_budget()
        canvas = page.locator("#active-stage-host canvas").first
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        canvas.click(position={"x":box["width"]*.56, "y":box["height"]*.45})
        assert page.evaluate("!!LastPixelApp.state.pointerHint")
        page.fill("#query-input", "这里的万用表电压是多少？")
        page.click("#btn-send-text")
        page.wait_for_selector("#btn-confirm-reveal:visible")
        assert page.evaluate("LastPixelApp.state.pointerHint===null")
        ledger = "async () => {const s=LastPixelApp.state; const r=await fetch('/api/sessions/'+s.sessionId);" \
                 "return [(await r.json()).budget.used_bytes,s.trace.length,s.usedBytes]}"
        before = page.evaluate(ledger)
        assert before[1] == 1 and before[0] == before[2]
        for kind, expected in (("repeat", "6.72V"), ("memory", "直流")):
            page.click("[data-followup="+kind+"]")
            page.wait_for_function("""answer => {
              const text=document.querySelector('#answer-banner-host').innerText;
              return text.includes(answer) && text.includes('新增 0 B');
            }""", arg=expected)
            assert page.evaluate(ledger) == before
        page.click("#btn-confirm-reveal")
        page.wait_for_function("LastPixelApp.state.archived && LastPixelApp.state.truthUrl")
        page.click("[data-followup=memory]")
        assert page.evaluate(ledger) == before
        print(width, "budget, simulated cards, repeat + attribute + freeze", before)
        page.evaluate("LastPixelApp.state.remote?.close()")
        page.wait_for_function("!LastPixelApp.state.wsOnline")


def check_budget_lock(page, width):
    page.click('[data-target="page-demo"]')
    page.click("#btn-start")
    page.wait_for_function("LastPixelApp.state.busy && LastPixelApp.state.trace.length === 1")
    # Capture the actual in-flight state at the instant of the click.
    page.evaluate("""document.querySelector('[data-kb="1"]').addEventListener('click', () => {
        const s = LastPixelApp.state;
        window.budgetClick = [s.sessionId, s.busy, s.usedBytes, s.trace.length];
    }, {capture:true, once:true})""")
    page.click('[data-kb="1"]')
    sid, busy, used, slices = page.evaluate("budgetClick")
    assert busy and used > 1024 and slices == 1, (width, busy, used, slices)

    def check_controls():
        assert page.evaluate("""id => {
            const s = LastPixelApp.state;
            return s.sessionId === id && s.budgetBytes === 10240 &&
                s.lastSessionInit.budget_bytes === 10240 && s.contractErrors === 0;
        }""", sid)
        assert page.input_value("#budget-slider") == "10"
        assert page.inner_text("#budget-label") == "10,240 B"
        assert page.inner_text("#budget-text") == "10,240"
        assert page.locator("#budget-presets .is-active").get_attribute("data-kb") == "10"

    check_controls()
    page.wait_for_selector("#btn-stage-truth:visible")
    assert page.evaluate("LastPixelApp.state.archived")
    assert "模拟" in page.inner_text("#answer-banner-host")
    page.press("#budget-slider", "ArrowRight")
    check_controls()
    print(width, "busy 1 KB rejected at", used, "B, archived", page.inner_text("#used-bytes"), "B")


def check_copilot_budget(page, width):
    import random
    buf = io.BytesIO()
    Image.frombytes("L", (720,540), random.Random(422).randbytes(720*540)).save(buf, "PNG")
    page.click('[data-mode="copilot"]')
    for change in (False, True):
        old = page.evaluate("LastPixelApp.state.sessionId")
        page.set_input_files("#file-input", dict(name="meter.png", mimeType="image/png", buffer=buf.getvalue()))
        page.wait_for_function("""old => LastPixelApp.state.sessionId !== old &&
            LastPixelApp.state.wsOnline && LastPixelApp.state.remoteMode === 'copilot'""", arg=old)
        sid = page.evaluate("LastPixelApp.state.sessionId")
        page.fill("#query-input", "这个仪表读数是多少？")
        page.click("#btn-send-text")
        page.click("#btn-copilot-confirm")
        page.wait_for_selector("#copilot-bar.is-open")

        def check_ledger(status):
            gateway = page.evaluate("async id => (await fetch('/api/sessions/'+id)).json()", sid)
            used = gateway["budget"]["used_bytes"]
            assert gateway["status"] == status and gateway["step_count"] == 1
            assert used > 1024 and gateway["budget"]["remaining_bytes"] == 10240 - used
            assert page.evaluate("""() => {const s=LastPixelApp.state;
                return [s.sessionId,s.busy,s.budgetBytes,s.usedBytes,s.trace.length,s.contractErrors]}""") == [
                    sid, status == "active", 10240, used, 1, 0]
            assert page.inner_text("#used-bytes") == f"{used:,}"
            assert page.inner_text("#remaining-bytes") == f"{10240-used:,}"
            assert page.inner_text("#round-text") == "1 / 3"
            return used

        used = check_ledger("active")
        if change:
            page.click('[data-kb="1"]')
            page.press("#budget-slider", "ArrowLeft")
            assert page.input_value("#budget-slider") == "10"
            assert page.inner_text("#budget-label") == "10,240 B"
            assert page.locator("#budget-presets .is-active").get_attribute("data-kb") == "10"
            assert page.is_visible("#copilot-bar.is-open")
            assert check_ledger("active") == used
        page.click("#btn-copilot-skip")
        page.click("#btn-copilot-skip")
        page.wait_for_function("LastPixelApp.state.archived && LastPixelApp.state.truthUrl")
        assert check_ledger("revealed") == used
        print(width, "Copilot budget attempt" if change else "Copilot control", used, "B, same session revealed")
        page.evaluate("LastPixelApp.state.remote.close()")
        page.wait_for_function("!LastPixelApp.state.wsOnline")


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
            print("Edge", browser.version)
            for width in (1440, 390):
                page.set_viewport_size({"width":width, "height":844 if width == 390 else 960})
                for tab in ("demo", "explorer", "benchmark"):
                    page.click(f'[data-target="page-{tab}"]')
                    assert page.evaluate("document.documentElement.scrollWidth") <= width
                print("demo/explorer/benchmark", width, "no overflow")
                check_upload_memory(page, width)
                page.reload(wait_until="networkidle")
                if page.is_visible("#btn-tour-skip"):
                    page.click("#btn-tour-skip")
                page.select_option("#tts-mode-select", "mute")
                check_budget_lock(page, width)
                check_copilot_budget(page, width)
                page.reload(wait_until="networkidle")
                if page.is_visible("#btn-tour-skip"):
                    page.click("#btn-tour-skip")
                page.select_option("#tts-mode-select", "mute")
            page.set_viewport_size({"width":1440, "height":960})
            page.click('[data-target="page-demo"]')
            page.click("#btn-start")
            page.wait_for_selector("#btn-stage-truth:visible")
            page.click("#btn-stage-truth")
            snapshot = "() => {const s=LastPixelApp.state;return [s.sessionId,s.usedBytes,s.trace.length,s.archived]}"
            frozen = page.evaluate(snapshot)
            assert frozen[3] and "模拟" in page.inner_text("#answer-banner-host")
            page.click("[data-followup=adjacent]")
            page.wait_for_timeout(1800)
            assert page.evaluate(snapshot) == frozen
            print("preset frozen", frozen[1:])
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
            page.click("#btn-reset-bench")
            page.wait_for_selector("#benchmark-charts-root canvas")
            for bad in (None, False, 0, "", [], {}, {"report_schema":"lastpixel.benchmark.offline_summary.v0.1"},
                        {"report_schema":"lastpixel.benchmark.offline_summary.v0.1",
                         "task_accuracy":{"overall":{"accuracy_all_planned":1.01}}}):
                page.evaluate("document.querySelector('#toast').textContent=''")
                page.set_input_files("#bench-file-input", dict(name="bad.json", mimeType="application/json",
                                                              buffer=json.dumps(bad).encode()))
                page.wait_for_function("document.querySelector('#toast').textContent.includes('导入失败')")
                assert page.evaluate("LastPixelApp.state.exampleSelected")
            page.set_input_files("#bench-file-input","benchmark/results/summary_fixture_selftest.json")
            page.wait_for_function("document.querySelector('#kpi-acc').innerText==='50%'")
            assert "非正式" in page.inner_text("#benchmark-charts-root")
            assert not page.evaluate("LastPixelApp.state.exampleSelected")
            assert page.locator("#benchmark-charts-root svg").count() == 5
            assert "5100 ms" in page.inner_text("#benchmark-charts-root")
            assert page.evaluate("""() => {
                const host = document.createElement('div');
                const partial = {report_schema:'lastpixel.benchmark.offline_summary.v0.1',
                                 task_accuracy:{overall:{accuracy_all_planned:0}}};
                BenchmarkCharts.renderAll(host, partial);
                try { BenchmarkCharts.renderAll(host, null); return false; }
                catch { return host.querySelectorAll('svg').length === 1 &&
                               !host.querySelector('canvas') && host.textContent.includes('0%'); }
            }""")
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= 390")
            assert page.evaluate("""[...document.querySelectorAll('#benchmark-charts-root svg')]
                .every(svg => svg.getBoundingClientRect().width > 0 && svg.querySelector('rect'))""")
            page.set_viewport_size({"width":1440,"height":960})
            print("invalid imports rejected, five SVG charts")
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
            assert page.locator("#benchmark-charts-root svg").count() == 1
            assert page.inner_text("#benchmark-charts-root").count("暂无数据") == 4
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

            def upload_again():
                old = page.evaluate(snapshot)[0]
                page.set_input_files("#file-input", upload)
                page.wait_for_function("id=>LastPixelApp.state.wsOnline && LastPixelApp.state.sessionId!==id", arg=old)

            def drag():
                canvas = page.locator("#active-stage-host canvas").first
                canvas.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                box = canvas.bounding_box()
                def point(x, y):
                    return box["x"] + x*box["width"], box["y"] + y*box["height"]
                page.mouse.move(*point(.25, .29))
                page.mouse.down()
                page.mouse.move(*point(.65, .64), steps=12)
                page.mouse.up()
                assert page.is_enabled("#btn-manual-send")

            upload_again()
            drag()
            noise = io.BytesIO()
            Image.effect_noise((720, 540), 80).save(noise, "PNG")
            upload["buffer"] = noise.getvalue()
            upload_again()
            assert page.is_disabled("#btn-manual-send")
            assert "已选区" not in page.inner_text("#manual-bbox-text")
            page.dispatch_event("#btn-manual-send", "click")
            page.wait_for_timeout(300)
            assert page.evaluate(snapshot)[2] == 0
            upload["buffer"] = white.getvalue()
            upload_again()
            drag()
            page.select_option("#manual-visual-mode", "binary")
            page.click("#btn-manual-send")
            page.wait_for_function("LastPixelApp.state.trace.length === 1")
            page.click("#btn-manual-send")
            page.wait_for_function("LastPixelApp.state.trace.length === 2")
            assert page.evaluate("""() => {
              const s=LastPixelApp.state, [a,b]=s.trace.map(x=>x.packet);
              return b.cache_hit && a.patch_id === b.patch_id && a.used_bytes === b.used_bytes &&
                b.crop.encoded_bytes === 0 && b.crop.meta_bytes === 0 && b.crop.data_base64 === '' &&
                s.contractErrors === 0;
            }""")
            print("same-name reupload cleared, binary cache 0 B, 0 ERR")
            page.click("#btn-manual-final")
            page.wait_for_function("LastPixelApp.state.archived")
            page.click('[data-target="page-explorer"]')
            with page.expect_download() as download:
                page.locator('#replay-cards-container [data-act="export"]').first.click()
            exported = json.loads(download.value.path().read_text(encoding="utf-8-sig"))
            cached = exported["steps"][-1]["packet"]
            assert cached["cache_hit"] and cached["crop"]["data_base64"] == ""
            assert cached["crop"]["encoded_bytes"] == cached["crop"]["meta_bytes"] == 0
            page.locator('#replay-cards-container [data-act="replay"]').first.click()
            page.wait_for_function("LastPixelApp.state.cacheHits===1 && LastPixelApp.state.truthUrl")
            assert page.evaluate("LastPixelApp.state.contractErrors===0")
            print("export and replay preserved zero-byte cache packet")
            page.click('[data-mode="autonomous"]')
            from receiver.perception import Observation, PerceptionEngine

            class Fake:
                def analyze(self, image, **kwargs):
                    return Observation(target="数字万用表", answer="8.88V", confidence=.99,
                                       bbox_norm=(.2,.2,.8,.8), evidence_text="8.88 V")
                recognize = analyze

            engine = PerceptionEngine(vlm_client=Fake(), ocr_client=Fake())
            with patch("communication.receiver_bridge.PerceptionEngine", return_value=engine):
                upload_again()
                page.fill("#query-input", "万用表电压是多少？")
                page.click("#btn-send-text")
                page.wait_for_selector("#btn-confirm-reveal:visible")
                turn = page.evaluate(snapshot)
                assert not turn[3] and "8.88V" in page.inner_text("#answer-banner-host")
                page.fill("#query-input", "再说一遍")
                page.click("#btn-send-text")
                page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('新增 0 B')")
                assert turn == page.evaluate(snapshot)
                page.click("#btn-confirm-reveal")
                page.wait_for_function("LastPixelApp.state.archived")
                assert "8.88V" in page.inner_text("#answer-banner-host")
                print("fake perception answer, follow-up 0 B, explicit reveal", page.evaluate(snapshot)[1:])
            page.click("#btn-offline-pack")
            page.wait_for_function("LastPixelApp.state.trace.length===5 && LastPixelApp.state.truthUrl")
            assert page.evaluate("LastPixelApp.state.cacheHits===1 && LastPixelApp.state.contractErrors===0")
            assert "模拟" in page.inner_text("#answer-banner-host")
            print("sample replay five packets, one cache hit, 0 ERR")
        finally:
            print("browser errors", errors)
            browser.close()
        assert not errors, errors


if __name__ == "__main__":
    main()
