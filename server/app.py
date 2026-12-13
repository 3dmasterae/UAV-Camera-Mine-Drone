"""
UAV Camera Mine Drone — Flask backend
"""

import datetime
import ipaddress
import json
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
import thermal
import mqtt_bus
import mission
import mdns_advertise
import broker
import netscan
import node_logger
from flask_sock import Sock

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
)
sock = Sock(app)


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
            buf = b""
            cache_enabled = (name == "cam1")
            for chunk in resp.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                yield chunk
                # Scan the passing bytes for complete JPEGs and push the latest
                # one to thermal.py's cache — lets the thermal view re-use this
                # same upstream connection instead of opening a second one that
                # the ESP32-CAM can't serve concurrently.
                if cache_enabled:
                    buf += chunk
                    while True:
                        s = buf.find(b"\xff\xd8")
                        if s < 0:
                            if len(buf) > 8192:
                                buf = buf[-4096:]
                            break
                        e = buf.find(b"\xff\xd9", s + 2)
                        if e < 0:
                            buf = buf[s:]
                            break
                        thermal.push_cam_jpeg(buf[s:e + 2])
                        buf = buf[e + 2:]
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
        camera_url="/stream/cam1",      # the single ESP32-CAM
        thermal_url="/stream/thermal",  # MLX90640 on node1 (the "second" camera)
        safe_alt_min_cm=config.SAFE_ALT_MIN_CM,
        safe_alt_max_cm=config.SAFE_ALT_MAX_CM,
        clear_dust_secs=config.CLEAR_DUST_SECS,
        gate_open_secs=config.GATE_OPEN_SECS,
    )


@app.route("/settings")
@auth.login_required
def settings():
    return render_template(
        "settings.html",
        cam1_url=config.CAMERA_1_URL,
    )


# ---------------------------------------------------------------------------
# Routes — camera streams
# ---------------------------------------------------------------------------

@app.route("/stream/cam1")
def stream_cam1():
    """The single ESP32-CAM (MJPEG HTTP proxy).

    Source URL resolution, in priority order:
      1. The cam's live IP reported via MQTT cam/status — guaranteed to be on
         the current LAN; survives router/subnet changes with zero config.
      2. config.CAMERA_1_URL from .env — the manual override / fallback.
    """
    bus_ip = (mqtt_bus.snapshot().get("cam") or {}).get("ip")
    if bus_ip:
        url = f"http://{bus_ip}/stream"
    else:
        url = config.CAMERA_1_URL
    return _stream_route("cam1", url)


@app.route("/stream/thermal")
def stream_thermal():
    """MLX90640 thermal camera on node1 (local JPEG stream, not an HTTP proxy)."""
    return Response(
        stream_with_context(thermal.mjpeg_frames()),
        content_type="multipart/x-mixed-replace; boundary=frame",
    )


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
        "simulation_mode":    config.SIMULATION_MODE,
        "safe_alt_min_cm":    config.SAFE_ALT_MIN_CM,
        "safe_alt_max_cm":    config.SAFE_ALT_MAX_CM,
        "clear_dust_secs":    config.CLEAR_DUST_SECS,
        "gate_open_secs":     config.GATE_OPEN_SECS,
        "detect_streak":      config.DETECT_STREAK,
        "mine_detect_min_cm": config.MINE_DETECT_MIN_CM,
        "mine_detect_max_cm": config.MINE_DETECT_MAX_CM,
        "mine_clear_secs":    config.MINE_CLEAR_SECS,
        "gate_angle_open":    config.GATE_ANGLE_OPEN,
        "gate_angle_closed":  config.GATE_ANGLE_CLOSED,
        "poll_interval_ms":   2000,
        "cam1_url":           config.CAMERA_1_URL,
        "cam2_url":           "/stream/cam2",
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
# Mission REST + WebSocket
# ---------------------------------------------------------------------------

@app.route("/api/scan-network")
@auth.login_required
def api_scan_network():
    """Full /24 scan — TCP probes a handful of well-known ports per host,
    enriches with MAC + reverse-DNS + a likely-identity label. Typical runtime
    on a /24 is 5–15 s depending on how many hosts are up."""
    try:
        result = netscan.scan()
        log_event("system",
                  f"Network scan found {result.get('open_hosts', 0)} host(s) "
                  f"with open ports on {result.get('subnet', '?')}")
        return jsonify(result)
    except Exception as exc:
        logger.error("network scan failed: %s", exc)
        return jsonify({"error": str(exc)}), 500


@app.route("/api/mission/state")
@auth.login_required
def api_mission_state():
    return jsonify({
        "mission_state": mission.current_state(),
        "bus":           mqtt_bus.snapshot(),
    })


@app.route("/api/mission/clear-dust", methods=["POST"])
@auth.login_required
def api_mission_clear_dust():
    return jsonify(mission.clear_dust())


@app.route("/api/mission/release", methods=["POST"])
@auth.login_required
def api_mission_release():
    return jsonify(mission.release_neutralizer())


@app.route("/api/mission/reset", methods=["POST"])
@auth.login_required
def api_mission_reset():
    return jsonify(mission.reset_mission())


@app.route("/api/mission/stop-all", methods=["POST"])
@auth.login_required
def api_mission_stop_all():
    return jsonify(mission.stop_all())


@app.route("/api/mission/manual-fan", methods=["POST"])
@auth.login_required
def api_mission_manual_fan():
    body = request.get_json(silent=True) or {}
    return jsonify(mission.manual_fan(bool(body.get("on"))))


@app.route("/api/mission/manual-gate", methods=["POST"])
@auth.login_required
def api_mission_manual_gate():
    body = request.get_json(silent=True) or {}
    return jsonify(mission.manual_gate(int(body.get("angle", 90))))


@app.route("/api/mission/force-state", methods=["POST"])
@auth.login_required
def api_mission_force_state():
    """Debug — force a mission state transition without using sensors."""
    body = request.get_json(silent=True) or {}
    return jsonify(mission.force_state(body.get("state", "SEARCHING")))


@app.route("/api/node-logs")
@auth.login_required
def api_node_logs_list():
    """List per-node log files currently on disk."""
    return jsonify({"files": node_logger.file_list(), "dir": node_logger.LOG_DIR})


@app.route("/api/node-logs/<path:name>")
@auth.login_required
def api_node_logs_download(name):
    """Download one per-node log file."""
    from flask import send_from_directory
    # send_from_directory rejects paths containing '..' or starting with /
    return send_from_directory(node_logger.LOG_DIR, name, as_attachment=True)


@app.route("/api/mission/log")
@auth.login_required
def api_mission_log():
    return jsonify(mission.log_snapshot())


@app.route("/api/mission/export")
@auth.login_required
def api_mission_export():
    fmt = request.args.get("fmt", "json")
    log = mission.log_snapshot()
    if fmt == "csv":
        import csv, io
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["ts", "mission_id", "kind", "state", "note", "alt_cm", "thermal_max", "snapshot"])
        for e in log:
            writer.writerow([e.get(k, "") for k in ("ts", "mission_id", "kind", "state",
                                                     "note", "alt_cm", "thermal_max", "snapshot")])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=mission.csv"})
    if fmt == "zip":
        import zipfile, io as _io
        buf = _io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("mission.json", json.dumps(log, indent=2, default=str))
            # Bundle every snapshot that still exists on disk
            snap_root = config.SNAPSHOT_DIR
            for root, _, files in os.walk(snap_root):
                for fn in files:
                    if fn.endswith(".jpg"):
                        p = os.path.join(root, fn)
                        arc = os.path.relpath(p, snap_root)
                        zf.write(p, arcname=f"snapshots/{arc}")
        buf.seek(0)
        return Response(buf.getvalue(), mimetype="application/zip",
                        headers={"Content-Disposition": "attachment; filename=mission.zip"})
    return Response(json.dumps(log, indent=2, default=str), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=mission.json"})


@app.route("/snapshots/<path:relpath>")
@auth.login_required
def serve_snapshot(relpath):
    """Serve a snapshot file for download/display from the mission log."""
    from flask import send_from_directory
    return send_from_directory(config.SNAPSHOT_DIR, relpath)


# ── WebSocket: push live bus + mission state to the browser ────────────────

_ws_clients: list = []
_ws_lock = threading.Lock()


def _fanout_to_ws(msg: dict) -> None:
    import json as _json
    body = _json.dumps(msg, default=str)
    with _ws_lock:
        stale = []
        for ws in _ws_clients:
            try:
                ws.send(body)
            except Exception:
                stale.append(ws)
        for ws in stale:
            try:
                _ws_clients.remove(ws)
            except ValueError:
                pass


def _bus_tick() -> None:
    """Every 500 ms broadcast the latest bus snapshot (altitude, mine, thermal, dots)."""
    import json as _json
    while True:
        time.sleep(0.5)
        try:
            msg = {
                "type":          "bus",
                "bus":           mqtt_bus.snapshot(),
                "mission_state": mission.current_state(),
            }
            _fanout_to_ws(msg)
        except Exception as exc:
            logger.debug("bus tick failed: %s", exc)


@sock.route("/ws")
def ws_route(ws):
    import json as _json
    with _ws_lock:
        _ws_clients.append(ws)
    # Push the current snapshot immediately so the UI doesn't start empty.
    try:
        ws.send(_json.dumps({
            "type":          "bootstrap",
            "bus":           mqtt_bus.snapshot(),
            "mission_state": mission.current_state(),
            "log":           mission.log_snapshot(limit=100),
        }, default=str))
    except Exception:
        pass
    try:
        while True:
            # Receive is only used to detect client disconnect; UI uses REST for commands.
            msg = ws.receive(timeout=30)
            if msg is None:
                break
    except Exception:
        pass
    finally:
        with _ws_lock:
            try:
                _ws_clients.remove(ws)
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _bootstrap_background():
    """Start in-process MQTT broker, bus, mission engine, mDNS advertiser."""
    # Broker FIRST so mqtt_bus.start() can connect to it on localhost.
    if broker.start(wait_until_ready=5.0):
        log_event("system", "In-process MQTT broker up on tcp://0.0.0.0:1883")
    else:
        log_event("system", "In-process MQTT broker failed to start — check logs", "error")
    mqtt_bus.start()
    mission.start()
    mission.register_listener(_fanout_to_ws)
    threading.Thread(target=_esp32_monitor, daemon=True, name="esp32-monitor").start()
    threading.Thread(target=_bus_tick,      daemon=True, name="ws-bus-tick").start()
    thermal.start()
    mdns_advertise.start()   # advertises _mqtt._tcp.local. so ESP32s find the broker


if __name__ == "__main__":
    log_event("system", "Dashboard server started")
    _bootstrap_background()
    log_event("system", f"MQTT broker: {config.MQTT_HOST}:{config.MQTT_PORT} (enabled={config.MQTT_ENABLED})")
    log_event("camera", "MLX90640 thermal worker started (mDNS: _thermal._tcp.local.)")
    app.run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
