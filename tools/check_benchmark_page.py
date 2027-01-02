"""Run with python -m tools.check_benchmark_page. No network model calls."""
from pathlib import Path

from playwright.sync_api import sync_playwright
from tools.check_workbench import server


def main():
    out = Path("tmp/benchmark-ui")
    out.mkdir(parents=True, exist_ok=True)
    with server() as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text[:120]) if m.type == "error" else None)
            page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin+"/") else r.abort())
            page.goto(origin+"/app/", wait_until="networkidle")
            if page.is_visible("#btn-tour-skip"):
                page.click("#btn-tour-skip")
            page.click('[data-target="page-benchmark"]')
            for width in (1440, 390):
                page.set_viewport_size({"width": width, "height": 900})
                for condition, title in (("active","主动探索"), ("whole_image","整图压缩")):
                    page.click(f'[data-bench="{condition}"]')
                    assert title in page.inner_text("#benchmark-charts-root")
                    assert "60 道" in page.inner_text("#bench-status")
                    assert page.evaluate("document.documentElement.scrollWidth") <= width
                    print(width, title, page.inner_text("#kpi-acc"), page.inner_text("#kpi-bytes"))
                    if Path("benchmark/results/tiers.json").exists():
                        card = page.locator(".lp-bench-tiers")
                        assert card.locator("tbody tr").count() == 6
                        assert card.locator("svg").first.locator("circle").count() == 12
                        card.locator("button").last.click()
                        assert "100%" in card.locator("svg").first.text_content()
                        card.locator("button").first.click()
                    page.screenshot(path=out/f"{width}-{condition}.png")
            page.click("#btn-reset-bench")
            assert page.evaluate("LastPixelApp.state.exampleSelected")
            page.click("#bench-latest")
            page.wait_for_selector('[data-bench="active"]:visible')
            saved = page.inner_text("#bench-status")
            page.click("#bench-offline")
            page.wait_for_function("document.querySelector('#bench-status').innerText.includes('离线流程验证')",
                                   timeout=610000)
            assert page.inner_text("#kpi-acc") == "未知"
            page.click("#bench-latest")
            page.wait_for_function("s => document.querySelector('#bench-status').innerText===s", arg=saved)
            assert not errors, errors
            print("Offline rerun and restore passed", saved)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
