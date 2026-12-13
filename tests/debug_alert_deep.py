"""Deeper diagnostic: capture every WebSocket message and track state source."""

from playwright.sync_api import sync_playwright
import json, time

URL  = "http://127.0.0.1:5001/"
AUTH = {"username": "admin", "password": "admin"}

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    console = []
    page.on("console",   lambda m: console.append(f"[{m.type}] {m.text}"))
    page.on("pageerror", lambda e: console.append(f"[pageerror] {e}"))

    # Capture every WebSocket frame
    ws_log = []
    def on_ws(ws):
        ws_log.append(f"WS OPEN {ws.url}")
        ws.on("framereceived", lambda p: ws_log.append(f"RX {p.payload[:300]}"))
        ws.on("framesent",     lambda p: ws_log.append(f"TX {p.payload[:300]}"))
        ws.on("close",         lambda:   ws_log.append("WS CLOSED"))
    page.on("websocket", on_ws)

    page.goto(URL, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)

    print("=== WS frames received in first 3 s ===")
    for m in ws_log[:5]:
        print(" ", m[:200])
    print(f"  (total {len(ws_log)} frames so far)")

    print("\n=== Hitting /api/mission/force-state DIRECTLY (not via JS) ===")
    import base64, urllib.request
    auth_hdr = 'Basic ' + base64.b64encode(b'admin:admin').decode()
    r = urllib.request.Request('http://127.0.0.1:5001/api/mission/force-state',
        method='POST',
        headers={'Content-Type':'application/json', 'Authorization': auth_hdr},
        data=b'{"state": "MINE_DETECTED"}')
    resp = urllib.request.urlopen(r, timeout=5).read()
    print("  server response:", resp.decode())

    # Give the server a moment to publish + WS to deliver
    page.wait_for_timeout(1500)

    state = page.evaluate("document.getElementById('mission-state-badge').dataset.state")
    hidden = page.evaluate("document.getElementById('mission-alert').hidden")
    mjs_state = page.evaluate("window.mission && window.mission.state")
    print(f"\n  badge state   = {state}")
    print(f"  alert hidden  = {hidden}")
    print(f"  JS mission.state = {mjs_state}")

    print("\n=== Last 10 WS frames (should include a bus or mission_state msg with MINE_DETECTED) ===")
    for m in ws_log[-10:]:
        msg = m[:250]
        marker = " <-- MINE!" if "MINE_DETECTED" in m else ""
        print(f"  {msg}{marker}")

    print(f"\n  console errors: {len([m for m in console if 'error' in m.lower() or 'pageerror' in m.lower()])}")
    for m in console[-10:]:
        print(" ", m[:200])

    browser.close()
