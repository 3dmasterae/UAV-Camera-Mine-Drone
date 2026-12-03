"""Verify dashboard stays clean (no Camera Discovery panel) and /settings renders."""

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5001"
AUTH = {"username": "admin", "password": "admin"}

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    # 1. Dashboard — should no longer contain the "CAMERA DISCOVERY" panel
    page.goto(f"{BASE}/", wait_until="domcontentloaded")
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    has_discovery_inline = "CAMERA DISCOVERY" in body
    has_settings_link = page.evaluate(
        "!!document.querySelector('a.hdr-settings-link[href=\"/settings\"]')"
    )
    print(f"Dashboard: CAMERA DISCOVERY inline present (should be False): {has_discovery_inline}")
    print(f"Dashboard: settings link in header (should be True):          {has_settings_link}")
    page.screenshot(path="tests/debug_dashboard_after.png", full_page=True)

    # 2. Settings page
    page.goto(f"{BASE}/settings", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    sbody = page.inner_text("body")
    has_cameras_title = "CAMERAS" in sbody
    has_proximity    = "PROXIMITY THRESHOLDS" in sbody
    has_cam1_input   = page.evaluate("!!document.getElementById('disc-cam1-url')")
    cam1_prefilled   = page.evaluate(
        "document.getElementById('disc-cam1-url') && document.getElementById('disc-cam1-url').value"
    )
    near_loaded = page.evaluate("document.getElementById('s-near').textContent")

    print(f"Settings: CAMERAS panel:                {has_cameras_title}")
    print(f"Settings: PROXIMITY THRESHOLDS panel:   {has_proximity}")
    print(f"Settings: CAM1 URL input present:       {has_cam1_input}")
    print(f"Settings: CAM1 pre-filled value:        {cam1_prefilled!r}")
    print(f"Settings: NEAR threshold loaded:        {near_loaded!r}")

    page.screenshot(path="tests/debug_settings.png", full_page=True)

    print("\nJS errors:", errors if errors else "(none)")
    browser.close()
