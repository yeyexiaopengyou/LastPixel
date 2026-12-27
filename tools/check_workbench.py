"""Offline smoke check. Run from repository root with -m tools.check_workbench."""
import os
import socket
import threading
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
            page.click("#btn-gateway-demo")
            page.wait_for_function("document.querySelector('#answer-banner-host').innerText.includes('12.36V')")
            page.wait_for_selector("#btn-gateway-demo:enabled")
            print(page.inner_text("#answer-banner-host"))
            page.click('[data-target="page-benchmark"]')
            page.wait_for_selector("#page-benchmark canvas")
            page.click('[data-target="page-explorer"]')
            page.wait_for_selector("#replay-cards-container button")
            print("gallery", page.locator(".wb-gallery-item").count())
            page.locator("#replay-cards-container button").first.click()
            page.wait_for_selector("#page-demo")
            page.wait_for_timeout(2000)
        finally:
            print("browser errors", errors)
            browser.close()
        assert not errors, errors


if __name__ == "__main__":
    main()
