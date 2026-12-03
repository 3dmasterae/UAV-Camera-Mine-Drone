"""
Headless-browser debug run against the live dashboard.
Verifies cam1/cam2 image feeds, console errors, network failures.
"""

from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:5001/"
AUTH = {"username": "admin", "password": "admin"}

console_messages = []
network_failures = []
request_summary = []

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    page.on("console", lambda m: console_messages.append(f"[{m.type}] {m.text}"))
    page.on("pageerror", lambda e: console_messages.append(f"[pageerror] {e}"))
    page.on(
        "requestfailed",
        lambda r: network_failures.append(f"{r.method} {r.url} :: {r.failure}"),
    )
    page.on(
        "response",
        lambda r: request_summary.append((r.status, r.url)),
    )

    page.goto(URL, wait_until="domcontentloaded")

    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception as exc:
        print(f"networkidle timeout (expected — MJPEG streams never idle): {exc}")

    # Give the MJPEG <img> tags a few seconds to actually receive a frame.
    page.wait_for_timeout(4000)

    print("\n=== PAGE TITLE ===")
    print(page.title())

    print("\n=== CAMERA IMAGE STATE ===")
    for cam in ("cam1", "cam2"):
        info = page.evaluate(
            """(id) => {
                const el = document.getElementById(id + '-feed');
                if (!el) return {missing: true};
                return {
                    src: el.currentSrc || el.src,
                    complete: el.complete,
                    naturalWidth: el.naturalWidth,
                    naturalHeight: el.naturalHeight,
                };
            }""",
            cam,
        )
        print(f"{cam}: {info}")

    print("\n=== STATUS DOT CLASSES ===")
    for dot in ("dot-cam1", "dot-cam2", "dot-cam1-footer", "dot-cam2-footer"):
        klass = page.evaluate(
            "(id) => { const el = document.getElementById(id); return el ? el.className : null; }",
            dot,
        )
        print(f"{dot}: {klass}")

    print("\n=== CONSOLE ===")
    for m in console_messages[-30:]:
        print(" ", m)

    print("\n=== FAILED REQUESTS ===")
    if not network_failures:
        print("  (none)")
    for f in network_failures:
        print(" ", f)

    print("\n=== RESPONSE STATUS SUMMARY ===")
    bad = [(s, u) for s, u in request_summary if s >= 400]
    if not bad:
        print("  (all 2xx/3xx)")
    for s, u in bad:
        print(f"  {s} {u}")

    page.screenshot(path="tests/debug_dashboard.png", full_page=True)
    print("\nscreenshot -> tests/debug_dashboard.png")

    browser.close()
