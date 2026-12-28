"""Offline Edge regression for the opt-in AgentExplore transport."""
import io
import random
from PIL import Image
from playwright.sync_api import sync_playwright
from tools.check_workbench import server


def main():
    buf = io.BytesIO()
    Image.frombytes("L", (720, 540), random.Random(422).randbytes(720*540)).save(buf, "PNG")
    with server() as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            for width in (1440, 390):
                page = browser.new_page(viewport={"width": width, "height": 844 if width == 390 else 960})
                page.set_default_timeout(9000)
                errors, prompts = [], []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text[:100]) if m.type == "error" else None)
                page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin+"/") else r.abort())
                page.on("dialog", lambda d: (prompts.append(d.message), d.accept()))
                page.goto(origin+"/app/?agent=1&experiment=1", wait_until="networkidle")
                page.click("#btn-tour-skip")
                page.select_option("#tts-mode-select", "mute")
                page.click('[data-target="page-demo"]')
                page.click('[data-mode="copilot"]')
                page.click('[data-kb="1"]')
                page.wait_for_function("LastPixelApp.state.lastSessionInit.budget_bytes===1024")
                page.set_input_files("#file-input", dict(name="meter.png", mimeType="image/png", buffer=buf.getvalue()))
                page.wait_for_function("LastPixelApp.state.wsOnline && LastPixelApp.state.remoteMode==='copilot'")
                sid = page.evaluate("LastPixelApp.state.sessionId")
                page.fill("#query-input", "右上角仪表的电压是多少？")
                page.click("#btn-send-text")
                page.wait_for_selector("#copilot-bar.is-open")
                assert prompts and page.evaluate("LastPixelApp.state.trace.length===0")
                page.click("#btn-copilot-confirm")
                page.wait_for_function("LastPixelApp.state.archived && LastPixelApp.state.truthUrl")
                result = page.evaluate("async id => (await fetch('/api/sessions/'+id)).json()", sid)
                assert result["status"] == "revealed" and result["step_count"] == 1
                assert result["transcript_count"] == 1 and result["budget"]["budget_bytes"] > 1024
                assert page.evaluate("LastPixelApp.state.usedBytes") == result["budget"]["used_bytes"]
                assert page.evaluate("LastPixelApp.state.contractErrors") == 0
                page.evaluate("LastPixelApp.state.remote.close()")
                page.wait_for_function("!LastPixelApp.state.wsOnline")
                page.close()
                assert not errors, errors
                print(width, "agent top-up, resume, confirm and reveal", result["budget"]["used_bytes"])
        finally:
            browser.close()


if __name__ == "__main__":
    main()
