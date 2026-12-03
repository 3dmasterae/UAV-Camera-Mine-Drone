"""Verify the camera fullscreen feature end-to-end."""

from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:5001/"
AUTH = {"username": "admin", "password": "admin"}

with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=True,
        args=["--autoplay-policy=no-user-gesture-required"],
    )
    context = browser.new_context(http_credentials=AUTH)
    page = context.new_page()

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    page.goto(URL, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)  # let the thermal frame arrive

    # Check the fullscreen buttons exist
    for cam in ("cam1", "cam2"):
        btn_exists = page.evaluate(
            """(cam) => !!document.querySelector(
                '.panel:has(#' + cam + '-viewport) .cam-fs-btn'
            )""",
            cam,
        )
        print(f"{cam} fullscreen button present: {btn_exists}")

    # Force cam2 into fullscreen programmatically (requestFullscreen needs a user
    # gesture in real Chrome, but the F11-style path via element.requestFullscreen
    # is permitted in Playwright because headless Chromium allows it when the page
    # was opened by automation).
    page.evaluate("document.getElementById('cam2-viewport').requestFullscreen()")
    page.wait_for_timeout(600)

    in_fs = page.evaluate(
        "document.fullscreenElement && document.fullscreenElement.id"
    )
    print(f"fullscreenElement id: {in_fs!r}")

    exit_visible = page.evaluate(
        """() => {
            const b = document.querySelector('#cam2-viewport .cam-fs-exit');
            if (!b) return 'missing';
            return getComputedStyle(b).display;
        }"""
    )
    print(f"exit button display while fullscreen: {exit_visible}")

    page.screenshot(path="tests/debug_fullscreen.png", full_page=False)

    # Exit
    page.evaluate("document.exitFullscreen()")
    page.wait_for_timeout(400)

    post = page.evaluate(
        "document.fullscreenElement ? document.fullscreenElement.id : null"
    )
    print(f"fullscreenElement after exit: {post!r}")

    print("\nJS errors:", errors if errors else "(none)")
    browser.close()
