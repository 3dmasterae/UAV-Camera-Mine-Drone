"""
MQTT bus for the UAV demining drone.

Owns the single paho-mqtt client used by the Flask server. Subscribes to the
canonical `drone/#`, `cam/#`, `mine/#` topics and the legacy `lab/#` topics
(bridged to the same handlers so Phase 1 firmware without the rename still
works during the transition). Publishes commands (fan/gate/mission) back out.

State is kept in memory. The MissionEngine (`server/mission.py`) consumes
updates from here and publishes state transitions back out.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Optional

import paho.mqtt.client as mqtt

import config

logger = logging.getLogger(__name__)

# ── Topic constants ──────────────────────────────────────────────────────────

T_DRONE_STATUS       = "drone/status"
T_DRONE_TELEMETRY    = "drone/telemetry"
T_DRONE_ALTITUDE     = "drone/altitude"
T_DRONE_THERMAL_FRAME = "drone/thermal/frame"
T_DRONE_THERMAL_STATS = "drone/thermal/stats"
T_DRONE_FAN_SET      = "drone/fan/set"
T_DRONE_FAN_STATE    = "drone/fan/state"
T_DRONE_GATE_SET     = "drone/gate/set"
T_DRONE_GATE_STATE   = "drone/gate/state"
T_CAM_STATUS         = "cam/status"
T_MINE_STATUS        = "mine/status"
T_MINE_PROXIMITY     = "mine/proximity"
T_MISSION_STATE      = "mission/state"
T_MISSION_EVENT      = "mission/event"

# Legacy alias map (old lab/* → new drone/mine/cam)
LEGACY_ALIASES = {
    "lab/node1/status":           T_DRONE_STATUS,
    "lab/node1/telemetry":        T_DRONE_TELEMETRY,
    "lab/node1/distance":         T_DRONE_ALTITUDE,
    "lab/node1/thermal/frame":    T_DRONE_THERMAL_FRAME,
    "lab/node1/thermal/stats":    T_DRONE_THERMAL_STATS,
    "lab/node1/fan/set":          T_DRONE_FAN_SET,
    "lab/node1/fan/state":        T_DRONE_FAN_STATE,
    "lab/node1/servo/set":        T_DRONE_GATE_SET,
    "lab/node1/servo/state":      T_DRONE_GATE_STATE,
    "lab/cam/status":             T_CAM_STATUS,
    "lab/node2/status":           T_MINE_STATUS,
    "lab/node2/distance":         T_MINE_PROXIMITY,
}

SUBSCRIBE_FILTERS = [
    ("drone/#", 0),
    ("cam/#",   0),
    ("mine/#",  0),
    ("mission/#", 0),
    ("lab/#",   0),
]


# ── In-memory state ─────────────────────────────────────────────────────────

_state_lock = threading.Lock()
_latest_state: dict[str, Any] = {
    "drone":  {"online": False, "altitude_cm": None, "fan": False, "gate_open": False,
               "gate_angle": None, "rssi": None, "heap": None, "ip": None, "uptime_s": None,
               "thermal": {"min": None, "max": None, "avg": None, "max_x": None, "max_y": None},
               "last_frame_ts": None},
    "cam":    {"online": False, "rssi": None, "heap": None, "ip": None, "uptime_s": None},
    "mine":   {"online": False, "cm": None, "overhead": False,
               "rssi": None, "heap": None, "ip": None, "uptime_s": None},
    "mqtt":   {"connected": False, "last_messages": []},  # ring of (ts, topic, payload)
}

# Callbacks the mission engine registers to react to raw topic updates
_topic_callbacks: dict[str, list[Callable[[str, bytes], None]]] = {}


def on_topic(topic_or_pattern: str, callback: Callable[[str, bytes], None]) -> None:
    _topic_callbacks.setdefault(topic_or_pattern, []).append(callback)


def snapshot() -> dict[str, Any]:
    with _state_lock:
        # Shallow-copy top level so the caller can serialize safely.
        return json.loads(json.dumps(_latest_state, default=str))


# ── paho client ─────────────────────────────────────────────────────────────

_client: Optional[mqtt.Client] = None


def _normalize_topic(topic: str) -> str:
    return LEGACY_ALIASES.get(topic, topic)


def _decode_json(payload: bytes) -> Optional[dict]:
    try:
        return json.loads(payload.decode())
    except Exception:
        return None


def _push_mqtt_log(topic: str, payload: bytes) -> None:
    with _state_lock:
        log = _latest_state["mqtt"]["last_messages"]
        log.append({
            "ts": time.time(),
            "topic": topic,
            "preview": payload[:60].decode(errors="replace") if payload else "",
            "len": len(payload),
        })
        if len(log) > 50:
            del log[: len(log) - 50]


def _handle_message(topic: str, payload: bytes) -> None:
    _push_mqtt_log(topic, payload)

    canonical = _normalize_topic(topic)

    if canonical == T_DRONE_STATUS:
        with _state_lock:
            _latest_state["drone"]["online"] = (payload.decode(errors="replace").strip() == "online")

    elif canonical == T_DRONE_TELEMETRY:
        d = _decode_json(payload)
        if d:
            with _state_lock:
                for k in ("rssi", "heap", "ip", "uptime_s"):
                    if k in d:
                        _latest_state["drone"][k] = d[k]

    elif canonical == T_DRONE_ALTITUDE:
        d = _decode_json(payload)
        if d and "cm" in d:
            with _state_lock:
                _latest_state["drone"]["altitude_cm"] = float(d["cm"])

    elif canonical == T_DRONE_THERMAL_STATS:
        d = _decode_json(payload)
        if d:
            with _state_lock:
                _latest_state["drone"]["thermal"].update({
                    k: d.get(k) for k in ("min", "max", "avg", "max_x", "max_y") if k in d
                })

    elif canonical == T_DRONE_THERMAL_FRAME:
        # Binary — stored only as "last frame received" marker; the frame
        # itself is consumed by a different pipeline in a later commit.
        with _state_lock:
            _latest_state["drone"]["last_frame_ts"] = time.time()

    elif canonical == T_DRONE_FAN_STATE:
        d = _decode_json(payload)
        if d is not None:
            with _state_lock:
                _latest_state["drone"]["fan"] = bool(d.get("on"))

    elif canonical == T_DRONE_GATE_STATE:
        d = _decode_json(payload)
        if d is not None:
            with _state_lock:
                _latest_state["drone"]["gate_open"] = bool(d.get("open"))
                if "angle" in d:
                    _latest_state["drone"]["gate_angle"] = d["angle"]

    elif canonical == T_CAM_STATUS:
        d = _decode_json(payload)
        if d is not None:
            with _state_lock:
                _latest_state["cam"].update({
                    "online": True,
                    **{k: d.get(k) for k in ("rssi", "heap", "ip", "uptime_s") if k in d},
                })
        else:
            txt = payload.decode(errors="replace").strip()
            with _state_lock:
                _latest_state["cam"]["online"] = (txt == "online")

    elif canonical == T_MINE_STATUS:
        with _state_lock:
            _latest_state["mine"]["online"] = (payload.decode(errors="replace").strip() == "online")

    elif canonical == T_MINE_PROXIMITY:
        d = _decode_json(payload)
        if d:
            with _state_lock:
                if "cm" in d:
                    _latest_state["mine"]["cm"] = float(d["cm"])
                if "overhead" in d:
                    _latest_state["mine"]["overhead"] = bool(d["overhead"])

    # Fire any specific callbacks (mission engine, ws fanout)
    for pattern, cbs in _topic_callbacks.items():
        if pattern == canonical or pattern == "*":
            for cb in cbs:
                try:
                    cb(canonical, payload)
                except Exception as exc:
                    logger.warning("topic callback for %s failed: %s", pattern, exc)


# ── paho callbacks ──────────────────────────────────────────────────────────

def _on_connect(client, userdata, flags, reason_code, properties=None):
    logger.info("MQTT connected: reason=%s", reason_code)
    with _state_lock:
        _latest_state["mqtt"]["connected"] = True
    for topic, qos in SUBSCRIBE_FILTERS:
        client.subscribe(topic, qos)


def _on_disconnect(client, userdata, flags, reason_code, properties=None):
    logger.warning("MQTT disconnected: reason=%s", reason_code)
    with _state_lock:
        _latest_state["mqtt"]["connected"] = False


def _on_message(client, userdata, msg):
    _handle_message(msg.topic, msg.payload or b"")


# ── Public API ──────────────────────────────────────────────────────────────

def start() -> None:
    """Idempotently start the MQTT loop in a background thread."""
    global _client
    if _client is not None:
        return
    if not config.MQTT_ENABLED:
        logger.warning("MQTT disabled by MQTT_ENABLED=false; server runs without broker")
        return

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="uav-server",
        clean_session=True,
    )
    client.on_connect    = _on_connect
    client.on_disconnect = _on_disconnect
    client.on_message    = _on_message
    client.reconnect_delay_set(min_delay=1, max_delay=15)

    try:
        client.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    except Exception as exc:
        logger.warning("MQTT initial connect to %s:%s failed: %s — will retry in loop",
                       config.MQTT_HOST, config.MQTT_PORT, exc)

    client.loop_start()
    _client = client


def publish(topic: str, payload: Any, retain: bool = False, qos: int = 0) -> None:
    if _client is None:
        logger.debug("publish skipped (no MQTT client): %s", topic)
        return
    if isinstance(payload, (dict, list)):
        body = json.dumps(payload).encode()
    elif isinstance(payload, bytes):
        body = payload
    else:
        body = str(payload).encode()
    try:
        _client.publish(topic, body, qos=qos, retain=retain)
    except Exception as exc:
        logger.warning("publish failed for %s: %s", topic, exc)


def is_connected() -> bool:
    with _state_lock:
        return _latest_state["mqtt"]["connected"]
