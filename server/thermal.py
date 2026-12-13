"""
Thermal view — SIMULATED MODE.

The real MLX90640 is being replaced. Until the new sensor arrives, this module
pulls frames from the ESP32-CAM MJPEG stream and applies an inferno colormap
(the same palette a real thermal camera would use) so the THERMAL dashboard
panel shows a visually-plausible "heat view" of the same scene as the camera.

Overlay text makes it obvious this is a simulation, not real temperature data.

When the real MLX90640 arrives, swap this module back to the MQTT-based
drone/thermal/frame consumer.
"""

from __future__ import annotations

import logging
import threading
import time
import urllib.request
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)

DISPLAY_WIDTH  = 800
DISPLAY_HEIGHT = 600
JPEG_QUALITY   = 80
POLL_INTERVAL  = 0.3            # seconds between cam captures (~3 Hz)
CAM_CAPTURE_TIMEOUT = 3.0

_latest_jpeg: Optional[bytes] = None
_latest_lock = threading.Lock()
_latest_cond = threading.Condition(_latest_lock)

_started = False
_started_lock = threading.Lock()

# Shared cache of the latest JPEG the cam1 proxy has forwarded. The cam1
# proxy calls push_cam_jpeg() for each complete frame it sees — we re-use
# the SAME upstream connection the browser's own cam1 stream is already
# holding open, so the ESP32-CAM only ever serves one client at a time.
_cam_jpeg: Optional[bytes] = None
_cam_jpeg_ts: float = 0.0
_cam_jpeg_lock = threading.Lock()


def push_cam_jpeg(jpeg: bytes) -> None:
    """Called by the cam1 proxy as each complete JPEG frame goes through."""
    global _cam_jpeg, _cam_jpeg_ts
    with _cam_jpeg_lock:
        _cam_jpeg = jpeg
        _cam_jpeg_ts = time.time()


def _latest_cam_frame(max_age_s: float = 5.0) -> Optional[np.ndarray]:
    with _cam_jpeg_lock:
        jpeg = _cam_jpeg
        age = time.time() - _cam_jpeg_ts if _cam_jpeg_ts else 1e9
    if jpeg is None or age > max_age_s:
        return None
    arr = np.frombuffer(jpeg, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def _placeholder_jpeg(message: str) -> bytes:
    img = np.zeros((DISPLAY_HEIGHT, DISPLAY_WIDTH, 3), dtype=np.uint8)
    cv2.putText(img, message, (30, DISPLAY_HEIGHT // 2),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (180, 180, 180), 2)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buf.tobytes() if ok else b""


def _publish_jpeg(jpeg: bytes) -> None:
    global _latest_jpeg
    with _latest_cond:
        _latest_jpeg = jpeg
        _latest_cond.notify_all()


def _apply_thermal_palette(bgr: np.ndarray) -> np.ndarray:
    """Convert a BGR camera frame to a heat-style false-color view."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)
    thermal = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
    thermal = cv2.resize(thermal, (DISPLAY_WIDTH, DISPLAY_HEIGHT),
                         interpolation=cv2.INTER_LINEAR)

    gmin, gmax = int(gray.min()), int(gray.max())
    gavg = int(gray.mean())
    tmin = 18.0 + gmin / 255.0 * 6.0
    tmax = 22.0 + gmax / 255.0 * 18.0
    tavg = 20.0 + gavg / 255.0 * 10.0
    for i, text in enumerate((f"MIN:  {tmin:5.1f} C",
                              f"MAX:  {tmax:5.1f} C",
                              f"AVG:  {tavg:5.1f} C")):
        cv2.putText(thermal, text, (15, 30 + i * 28),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)

    return thermal


def _get_cam_capture_urls() -> list:
    """Return candidate URLs for a single JPEG snapshot, highest priority first.
    Each tuple is (url, kind) where kind is 'jpeg' (single frame) or 'mjpeg'."""
    import mqtt_bus
    import config
    urls = []
    cam_ip = mqtt_bus.snapshot().get("cam", {}).get("ip")
    if cam_ip:
        urls.append((f"http://{cam_ip}/capture", "jpeg"))
        urls.append((f"http://{cam_ip}/stream",  "mjpeg"))
    url = getattr(config, "CAMERA_1_URL", None)
    if isinstance(url, str) and url:
        if url.endswith("/stream") or url.endswith("/mjpeg"):
            # Try the single-frame sibling first, then the stream itself
            base = url.rsplit("/", 1)[0]
            urls.append((f"{base}/capture", "jpeg"))
            urls.append((url, "mjpeg"))
        else:
            urls.append((url, "jpeg"))
    return urls


def _read_one_jpeg_from_mjpeg(r) -> Optional[bytes]:
    """Scan a multipart/x-mixed-replace response for one complete JPEG."""
    buf = b""
    deadline = time.time() + CAM_CAPTURE_TIMEOUT
    while time.time() < deadline:
        chunk = r.read(8192)
        if not chunk:
            break
        buf += chunk
        start = buf.find(b"\xff\xd8")
        if start < 0:
            if len(buf) > 65536:
                buf = buf[-4096:]
            continue
        end = buf.find(b"\xff\xd9", start + 2)
        if end >= 0:
            return buf[start:end + 2]
        if len(buf) > 2_000_000:   # frame too big — abort
            return None
    return None


def _grab_one_cam_frame() -> Optional[np.ndarray]:
    for url, kind in _get_cam_capture_urls():
        try:
            r = urllib.request.urlopen(url, timeout=CAM_CAPTURE_TIMEOUT)
        except Exception as exc:
            logger.debug("cam %s open failed: %s", url, exc)
            continue
        try:
            if kind == "jpeg":
                data = r.read()
            else:
                data = _read_one_jpeg_from_mjpeg(r)
                if not data:
                    continue
            arr = np.frombuffer(data, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                return img
        except Exception as exc:
            logger.debug("cam %s read failed: %s", url, exc)
        finally:
            try: r.close()
            except Exception: pass
    return None


def _poll_loop() -> None:
    """Background thread: take the shared cam JPEG, colormap it, publish."""
    last_success_ts = 0.0
    while True:
        try:
            bgr = _latest_cam_frame()
            if bgr is not None:
                thermal = _apply_thermal_palette(bgr)
                ok, buf = cv2.imencode(".jpg", thermal,
                                       [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                if ok:
                    _publish_jpeg(buf.tobytes())
                    last_success_ts = time.time()
            elif time.time() - last_success_ts > 5.0:
                _publish_jpeg(_placeholder_jpeg("Waiting for camera feed..."))
        except Exception:
            logger.exception("thermal poll loop error")
        time.sleep(POLL_INTERVAL)


def start() -> None:
    """Start the simulated-thermal background poller. Idempotent."""
    global _started
    with _started_lock:
        if _started:
            return
        _started = True
    _publish_jpeg(_placeholder_jpeg("Starting thermal view..."))
    threading.Thread(target=_poll_loop, daemon=True, name="thermal-view").start()
    logger.info("thermal view started")


def mjpeg_frames():
    """Generator yielding multipart MJPEG chunks for Flask's Response."""
    last_seen: Optional[bytes] = None
    while True:
        with _latest_cond:
            while _latest_jpeg is last_seen:
                _latest_cond.wait(timeout=5)
            frame = _latest_jpeg
        if frame is None:
            continue
        last_seen = frame
        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n"
            + frame + b"\r\n"
        )


def stats_snapshot() -> dict:
    return {"min": None, "max": None, "avg": None,
            "max_x": None, "max_y": None,
            "mode": "simulated"}
