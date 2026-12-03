"""
MLX90640 thermal stream worker.

Discovers an ESP32 running the Adafruit_MLX90640 firmware
(embedded/MLX90640/MLX90640.ino) via mDNS service type `_thermal._tcp.local.`,
maintains a persistent TCP connection, reads 32x24 float32 frames, and keeps
the most recent JPEG-encoded, inferno-colormapped frame in memory for the
Flask MJPEG route to consume.
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from typing import Optional

import cv2
import numpy as np
from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

logger = logging.getLogger(__name__)

WIDTH = 32
HEIGHT = 24
PIXELS = WIDTH * HEIGHT

HEADER_SIZE = 8
FRAME_SIZE = PIXELS * 4

MAGIC = b"THRM"

DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 600

TEMP_MIN = 15.0
TEMP_MAX = 45.0

SERVICE_TYPE = "_thermal._tcp.local."
JPEG_QUALITY = 80


_latest_jpeg: Optional[bytes] = None
_latest_lock = threading.Lock()
_latest_cond = threading.Condition(_latest_lock)
_frame_number = 0

_discovered: dict[str, tuple[str, int]] = {}
_discovered_lock = threading.Lock()


def _placeholder_jpeg(message: str) -> bytes:
    """Dark frame with a status line — shown before the ESP32 connects."""
    img = np.zeros((DISPLAY_HEIGHT, DISPLAY_WIDTH, 3), dtype=np.uint8)
    cv2.putText(
        img, message, (30, DISPLAY_HEIGHT // 2),
        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (180, 180, 180), 2,
    )
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buf.tobytes() if ok else b""


class _ThermalListener(ServiceListener):

    def add_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
        info = zc.get_service_info(service_type, name)
        if info is None:
            return
        addresses = info.parsed_addresses()
        if not addresses:
            return
        with _discovered_lock:
            _discovered[name] = (addresses[0], info.port)
        logger.info("Thermal ESP32 discovered: %s:%s", addresses[0], info.port)

    def update_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
        self.add_service(zc, service_type, name)

    def remove_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
        with _discovered_lock:
            _discovered.pop(name, None)
        logger.info("Thermal ESP32 removed: %s", name)


def _get_device() -> Optional[tuple[str, int]]:
    with _discovered_lock:
        if _discovered:
            return next(iter(_discovered.values()))
    return None


def _receive_exact(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("ESP32 disconnected")
        data.extend(chunk)
    return bytes(data)


def _render_jpeg(temperatures: np.ndarray, frame_num: int) -> bytes:
    frame = temperatures.reshape(HEIGHT, WIDTH)
    minimum = float(frame.min())
    maximum = float(frame.max())
    center = float(frame[12, 16])

    normalized = (frame - TEMP_MIN) / max(TEMP_MAX - TEMP_MIN, 0.1)
    normalized = np.clip(normalized, 0, 1)
    gray = (normalized * 255).astype(np.uint8)

    thermal = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
    thermal = cv2.resize(
        thermal, (DISPLAY_WIDTH, DISPLAY_HEIGHT), interpolation=cv2.INTER_CUBIC,
    )

    for i, text in enumerate((
        f"MIN:    {minimum:.1f} C",
        f"MAX:    {maximum:.1f} C",
        f"CENTER: {center:.1f} C",
        f"FRAME:  {frame_num}",
    )):
        cv2.putText(
            thermal, text, (15, 30 + i * 30),
            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2,
        )

    ok, buf = cv2.imencode(".jpg", thermal, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buf.tobytes() if ok else b""


def _publish(jpeg: bytes) -> None:
    global _latest_jpeg
    with _latest_cond:
        _latest_jpeg = jpeg
        _latest_cond.notify_all()


def _stream_forever() -> None:
    _publish(_placeholder_jpeg("Searching for MLX90640 ESP32..."))

    while True:
        device = _get_device()
        if device is None:
            time.sleep(1)
            continue

        ip, port = device
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        try:
            logger.info("Connecting to MLX90640 ESP32 at %s:%s", ip, port)
            _publish(_placeholder_jpeg(f"Connecting to {ip}:{port}..."))
            sock.connect((ip, port))
            sock.settimeout(None)
            logger.info("MLX90640 ESP32 connected")
        except OSError as exc:
            logger.warning("MLX90640 connect failed: %s", exc)
            sock.close()
            _publish(_placeholder_jpeg(f"Connect failed: {exc}"))
            time.sleep(2)
            continue

        global _frame_number
        try:
            while True:
                header = _receive_exact(sock, HEADER_SIZE)
                magic, frame_num = struct.unpack("<4sI", header)
                if magic != MAGIC:
                    raise ValueError("Invalid frame header")
                raw = _receive_exact(sock, FRAME_SIZE)
                temps = np.frombuffer(raw, dtype="<f4").copy()
                if not np.isfinite(temps).all():
                    continue
                _frame_number = frame_num
                _publish(_render_jpeg(temps, frame_num))
        except (OSError, ConnectionError, ValueError) as exc:
            logger.warning("MLX90640 stream error: %s", exc)
            _publish(_placeholder_jpeg(f"Stream dropped: {exc}"))
        finally:
            try:
                sock.close()
            except OSError:
                pass
        time.sleep(1)


_started = False
_started_lock = threading.Lock()


def start() -> None:
    """Idempotently start mDNS discovery and the TCP reader thread."""
    global _started
    with _started_lock:
        if _started:
            return
        _started = True

    zc = Zeroconf()
    ServiceBrowser(zc, SERVICE_TYPE, _ThermalListener())

    threading.Thread(
        target=_stream_forever, daemon=True, name="mlx90640-reader",
    ).start()


def mjpeg_frames():
    """Generator yielding multipart MJPEG chunks for a Flask Response."""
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


def current_frame_number() -> int:
    return _frame_number


def is_connected() -> bool:
    with _discovered_lock:
        return bool(_discovered)
