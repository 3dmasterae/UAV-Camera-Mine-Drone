"""
UAV Camera Mine Drone — Flask backend
"""

import datetime
import ipaddress
import logging
import os
import socket as _socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests as _requests
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from flask_httpauth import HTTPBasicAuth
from werkzeug.security import check_password_hash, generate_password_hash

import config
import hardware

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
)


@app.context_processor
def _static_ver():
    """Inject static_v() into templates for cache-busting query strings."""
    def static_v(filename):
        path = os.path.join(app.static_folder, filename)
        try:
            mtime = int(os.path.getmtime(path))
        except OSError:
            mtime = 0
        return f"/static/{filename}?v={mtime}"
    return {"static_v": static_v}
auth = HTTPBasicAuth()
_users = {config.HTTP_AUTH_USERNAME: generate_password_hash(config.HTTP_AUTH_PASSWORD)}


@auth.verify_password
def verify_password(username, password):
    if username in _users and check_password_hash(_users[username], password):
        return username


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------

_events: list = []
_events_lock = threading.Lock()


def log_event(event_type: str, message: str, level: str = "info"):
    entry = {
        "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
        "type":      event_type,
        "message":   message,
        "level":     level,
    }
    with _events_lock:
        _events.append(entry)
        if len(_events) > 500:
            _events.pop(0)


def _esp32_monitor():
    """Background thread: pre-fetch ESP32 status every 5 s so API responses
    are instant rather than blocking on a hardware HTTP call."""
    while True:
        try:
            hardware.get_status()
        except Exception:
            pass
        time.sleep(5)


def _stream_route(name: str, url: str):
    def generate():
        try:
            resp = _requests.get(url, stream=True, timeout=(5, None))
            log_event("camera", f"{name} proxy stream connected")
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    yield chunk
        except Exception as exc:
            log_event("camera", f"{name} proxy stream error: {exc}", "error")
            logger.warning("%s stream error: %s", name, exc)

    return Response(
        stream_with_context(generate()),
        content_type="multipart/x-mixed-replace; boundary=frame",
    )


# ---------------------------------------------------------------------------
# Routes — pages
# ---------------------------------------------------------------------------

@app.route("/")
@auth.login_required
def index():
    return render_template(
        "index.html",
        simulation_mode=config.SIMULATION_MODE,
        cam1_url=config.CAMERA_1_URL,
        cam2_url=config.CAMERA_2_URL,
    )


# ---------------------------------------------------------------------------
# Routes — camera streams
# ---------------------------------------------------------------------------

@app.route("/stream/cam1")
def stream_cam1():
    return _stream_route("cam1", config.CAMERA_1_URL)


@app.route("/stream/cam2")
def stream_cam2():
    return _stream_route("cam2", config.CAMERA_2_URL)


# ---------------------------------------------------------------------------
# Routes — API
# ---------------------------------------------------------------------------

@app.route("/api/status")
@auth.login_required
def api_status():
    return jsonify(hardware.get_status())


@app.route("/api/sensors")
@auth.login_required
def api_sensors():
    return jsonify(hardware.get_sensors())


@app.route("/api/events")
@auth.login_required
def api_events():
    filter_type = request.args.get("type", "")
    with _events_lock:
        entries = list(_events)
    if filter_type:
        entries = [e for e in entries if e["type"] == filter_type]
    return jsonify(list(reversed(entries[-100:])))


@app.route("/api/config")
@auth.login_required
def api_config():
    return jsonify({
        "simulation_mode":       config.SIMULATION_MODE,
        "near_threshold_m":      config.NEAR_THRESHOLD_M,
        "far_threshold_m":       config.FAR_THRESHOLD_M,
        "stability_threshold_m": config.STABILITY_THRESHOLD_M,
        "poll_interval_ms":      2000,
        "cam1_url":              config.CAMERA_1_URL,
        "cam2_url":              config.CAMERA_2_URL,
    })


import re as _re
import subprocess as _subprocess

def _arp_table() -> dict:
    """Return {ip: mac} from the OS ARP cache (works on Windows and Linux)."""
    try:
        out = _subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5).stdout
        macs = {}
        for line in out.splitlines():
            m = _re.search(r'(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2})', line)
            if m:
                macs[m.group(1)] = m.group(2).replace("-", ":").upper()
        return macs
    except Exception:
        return {}


@app.route("/api/scan-cameras")
@auth.login_required
def api_scan_cameras():
    """Scan the local /24 subnet for hosts with port 80 open, include MAC addresses."""
    try:
        with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
        subnet = str(ipaddress.ip_network(f"{local_ip}/24", strict=False))
    except Exception as exc:
        return jsonify({"error": f"Cannot determine local subnet: {exc}"}), 500

    open_ips = []

    def probe(ip_str):
        try:
            with _socket.create_connection((ip_str, 80), timeout=0.6):
                return ip_str
        except Exception:
            return None

    hosts = [str(h) for h in ipaddress.ip_network(subnet, strict=False).hosts()]
    with ThreadPoolExecutor(max_workers=64) as ex:
        for result in ex.map(probe, hosts):
            if result:
                open_ips.append(result)

    # Probe populates ARP cache; read it now to get MAC addresses
    arp = _arp_table()

    found = sorted(
        [{"ip": ip, "mac": arp.get(ip, "—")} for ip in open_ips],
        key=lambda x: int(x["ip"].split(".")[-1])
    )

    log_event("system", f"Network scan found {len(found)} device(s) with port 80 open on {subnet}")
    return jsonify({"subnet": subnet, "found": found})


def _update_env_key(key: str, value: str) -> bool:
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    try:
        with open(env_path, "r") as f:
            lines = f.readlines()
        updated = False
        with open(env_path, "w") as f:
            for line in lines:
                stripped = line.strip()
                if stripped.startswith(f"{key}=") or stripped.startswith(f"{key} ="):
                    f.write(f"{key}={value}\n")
                    updated = True
                else:
                    f.write(line)
            if not updated:
                f.write(f"{key}={value}\n")
        return True
    except Exception as exc:
        logger.error("Failed to update .env: %s", exc)
        return False


@app.route("/api/set-camera", methods=["POST"])
@auth.login_required
def api_set_camera():
    body = request.get_json(silent=True) or {}
    cam  = body.get("cam", "")
    url  = body.get("url", "").strip()

    if cam not in ("cam1", "cam2") or not url.startswith("http"):
        return jsonify({"success": False, "error": "Invalid cam or url"}), 400

    if cam == "cam1":
        config.CAMERA_1_URL = url
        _update_env_key("CAMERA_1_URL", url)
    else:
        config.CAMERA_2_URL = url
        _update_env_key("CAMERA_2_URL", url)

    log_event("config", f"{cam} URL set to {url} by {auth.current_user()}")
    return jsonify({"success": True, "cam": cam, "url": url})


@app.route("/api/control/servo-enable", methods=["POST"])
@auth.login_required
def api_servo_enable():
    body  = request.get_json(silent=True) or {}
    value = bool(body.get("enable", False))
    result = hardware.send_control("servo_enable", value)
    log_event("control", f"servo_enable={value} by {auth.current_user()}")
    return jsonify(result)


@app.route("/api/control/demo-release", methods=["POST"])
@auth.login_required
def api_demo_release():
    result = hardware.send_control("demo_release")
    log_event("control", f"demo_release by {auth.current_user()}", "warning")
    return jsonify(result)


@app.route("/api/control/emergency-stop", methods=["POST"])
@auth.login_required
def api_emergency_stop():
    result = hardware.send_control("emergency_stop")
    log_event("control", f"EMERGENCY STOP by {auth.current_user()}", "critical")
    return jsonify(result)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    log_event("system", "Dashboard server started")

    threading.Thread(target=_esp32_monitor, daemon=True, name="esp32-monitor").start()

    app.run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
