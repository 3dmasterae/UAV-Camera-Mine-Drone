"""
Verify the MINE_DETECTED alert actually appears in the browser when forced.
Clicks the Engineering-panel 'Force MINE_DETECTED' button, watches for banner
visibility + alarm start, takes screenshots, and reports exact state at each
checkpoint.
"""

from playwright.sync_api import sync_playwright

URL  = "http://127.0.0.1:5001/"
AUTH = {"username": "admin", "password": "admin"}

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    console_messages = []
    page.on("console",   lambda m: console_messages.append(f"[{m.type}] {m.text}"))
    page.on("pageerror", lambda e: console_messages.append(f"[pageerror] {e}"))

    page.goto(URL, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)   # let WS connect + first bus tick arrive

    def snapshot(label):
        state = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
        alert_hidden = page.evaluate("document.getElementById('mission-alert').hidden")
        ws_badge = page.evaluate("document.getElementById('hdr-ws-status').textContent")
        alarm_timer = page.evaluate("typeof alarmTimer !== 'undefined' && alarmTimer != null")
        return {
            "state": state, "alert_hidden": alert_hidden,
            "ws_badge": ws_badge, "alarm_timer_active": alarm_timer,
        }

    print("=== Before forcing ===")
    before = snapshot("before")
    for k, v in before.items(): print(f"  {k:22s} {v}")

    # Expand Engineering panel so the force button is in the DOM reachably
    page.evaluate("document.querySelector('.engineering-panel').open = true")
    page.wait_for_timeout(300)

    # Click the force-MINE_DETECTED button via the global postMission helper
    page.evaluate("postMission('force-state', {state: 'MINE_DETECTED'})")
    page.wait_for_timeout(1200)    # give WS push time to arrive

    print("\n=== 1.2 s after forcing MINE_DETECTED ===")
    during = snapshot("during")
    for k, v in during.items(): print(f"  {k:22s} {v}")
    page.screenshot(path="tests/debug_alert_pulse_DURING.png", full_page=True)

    # Wait for the server's auto-dismiss (5 s from force)
    page.wait_for_timeout(5000)

    print("\n=== 6 s after forcing (should be auto-dismissed) ===")
    after = snapshot("after")
    for k, v in after.items(): print(f"  {k:22s} {v}")
    page.screenshot(path="tests/debug_alert_pulse_AFTER.png", full_page=True)

    print("\n=== Verdict ===")
    if during["state"] == "MINE_DETECTED" and not during["alert_hidden"]:
        print("  ✓ Alert banner DID appear in the browser when forced.")
    else:
        print("  ✗ Alert banner did NOT appear. Something is broken in the UI.")
    if after["state"] == "SEARCHING" and after["alert_hidden"]:
        print("  ✓ Alert auto-dismissed after 5s as expected.")
    else:
        print("  ✗ Alert did NOT auto-dismiss.")

    print("\n=== Console messages ===")
    for m in console_messages[-20:]:
        print(" ", m)

    browser.close()
