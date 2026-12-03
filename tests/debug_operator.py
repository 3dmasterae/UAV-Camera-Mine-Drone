"""Verify the new operator dashboard: layout, state machine, mocked data."""

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5001"
AUTH = {"username": "admin", "password": "admin"}

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    # 1. Load dashboard
    page.goto(f"{BASE}/", wait_until="domcontentloaded")
    page.wait_for_timeout(2500)

    # 2. Check the key new elements exist
    checks = {
        "state badge":        "!!document.getElementById('mission-state-badge')",
        "alert banner":       "!!document.getElementById('mission-alert')",
        "drone view":         "!!document.getElementById('drone-view-viewport')",
        "altitude number":    "!!document.getElementById('alt-cm')",
        "altitude chart":     "!!document.getElementById('alt-chart')",
        "action: clear dust": "!!document.getElementById('btn-clear-dust')",
        "action: neutralize": "!!document.getElementById('btn-neutralize')",
        "action: reset":      "!!document.getElementById('btn-reset')",
        "STOP ALL":           "!!document.getElementById('btn-stop-all')",
        "mission log":        "!!document.getElementById('mission-log')",
        "engineering panel":  "!!document.querySelector('.engineering-panel')",
    }
    for name, expr in checks.items():
        print(f"  {name:22s} {page.evaluate(expr)}")

    # 3. State transitions
    initial_state = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    print(f"\nInitial state: {initial_state}")
    alt_value = page.evaluate("document.getElementById('alt-cm').textContent")
    print(f"Altitude after 2.5s mock: {alt_value} cm")

    # 4. Trigger the detection by rewinding the mock schedule (since detection is at ~12s)
    page.evaluate("mockDetectAt = Date.now() - 1")
    page.wait_for_timeout(1200)
    after = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    alert_visible = page.evaluate(
        "!document.getElementById('mission-alert').hidden"
    )
    print(f"After forced mock detect: state={after}  alert visible={alert_visible}")

    # 5. Clear dust (should transition to CLEARING_DUST)
    page.click("#btn-clear-dust")
    page.wait_for_timeout(300)
    after_dust = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    fan = page.evaluate("document.getElementById('fan-state').textContent")
    print(f"After Clear Dust: state={after_dust}  fan={fan}")

    # 6. Neutralize — must handle the confirm modal
    page.click("#btn-neutralize")
    page.wait_for_timeout(200)
    page.click("#btn-modal-confirm")
    page.wait_for_timeout(400)
    after_neut = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    gate = page.evaluate("document.getElementById('gate-state').textContent")
    print(f"After Release Neutralizer (confirmed): state={after_neut}  gate={gate}")

    # 7. Wait for gate cycle to finish → NEUTRALIZED
    page.wait_for_timeout(3000)
    final = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    print(f"After gate cycle: state={final}")

    # 8. Reset
    page.click("#btn-reset")
    page.wait_for_timeout(400)
    reset_state = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    print(f"After Reset: state={reset_state}")

    # 9. Mission log content
    log_count = page.evaluate("document.querySelectorAll('#mission-log .log-entry').length")
    print(f"\nMission log entries: {log_count}")

    page.screenshot(path="tests/debug_operator.png", full_page=True)
    print("\nJS errors:", errors if errors else "(none)")
    browser.close()
