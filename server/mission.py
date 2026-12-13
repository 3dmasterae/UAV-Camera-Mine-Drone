"""
Mission engine — the server-side state machine for the UAV demining drone.

Responsibilities:
  * Consume raw mine/proximity events from the MQTT bus, debounce, decide when
    the drone has detected a mine (operator-visible), and transition state.
  * Expose operator commands (clear_dust, release_neutralizer, reset, stop_all)
    as pure Python functions — the HTTP layer in app.py wraps them.
  * Publish `mission/state` (retained) and `mission/event` (unretained) to MQTT
    so other subscribers (future UIs, loggers) can follow along.
  * Persist each mission event to a JSON file on disk, with an optional JPEG
    snapshot captured from the ESP32-CAM HTTP endpoint at transition time.

State is strictly: SEARCHING → MINE_DETECTED → CLEARING_DUST → NEUTRALIZING
→ NEUTRALIZED. "Reset mission" returns to SEARCHING from any state. STOP_ALL
cuts fan + gate without changing state.
"""

from __future__ import annotations

import datetime
import io
import json
import logging
import os
import threading
import time
import urllib.request
from typing import Any, Callable, Optional

import config
import mqtt_bus

logger = logging.getLogger(__name__)

STATES = ("SEARCHING", "MINE_DETECTED", "CLEARING_DUST", "NEUTRALIZING", "NEUTRALIZED")


# ── Engine state ────────────────────────────────────────────────────────────

_lock = threading.Lock()
_state = "SEARCHING"
_mission_id: Optional[str] = None
_overhead_streak = 0
# Timer that auto-dismisses the MINE_DETECTED alert after MINE_CLEAR_SECS,
# regardless of whether the object is still in range. Replaces the older
# "out-of-range for N seconds" logic — the alert is now a fixed-duration
# pulse so the operator always gets a predictable 5-second visual + sound.
_alert_dismiss_timer: Optional[threading.Timer] = None

_log: list[dict] = []           # per-process copy, flushed to disk on every append

# WebSocket fanout — the Flask layer registers a callback here for push.
_listeners: list[Callable[[dict], None]] = []

# Timers so we can cancel on reset / stop_all
_fan_timer: Optional[threading.Timer] = None
_gate_timer: Optional[threading.Timer] = None


# ── Persistence ─────────────────────────────────────────────────────────────

def _ensure_mission_id() -> str:
    global _mission_id
    if _mission_id is None:
        _mission_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        os.makedirs(os.path.join(config.SNAPSHOT_DIR, _mission_id), exist_ok=True)
    return _mission_id


def _load_log() -> None:
    try:
        with open(config.MISSION_LOG_PATH, "r") as f:
            _log.extend(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning("mission log load failed: %s", exc)


def _save_log() -> None:
    try:
        with open(config.MISSION_LOG_PATH, "w") as f:
            json.dump(_log, f, indent=2, default=str)
    except Exception as exc:
        logger.warning("mission log save failed: %s", exc)


# ── Snapshots ───────────────────────────────────────────────────────────────

def _capture_snapshot(state_name: str) -> Optional[str]:
    """Pull one JPEG from the ESP32-CAM /capture endpoint and store it."""
    url = config.CAMERA_1_URL.rstrip("/")
    if url.endswith("/mjpeg"):
        url = url[:-6] + "/capture"
    elif not url.endswith("/capture"):
        url = url + "/capture"
    mid = _ensure_mission_id()
    fname = f"{int(time.time())}_{state_name}.jpg"
    out_path = os.path.join(config.SNAPSHOT_DIR, mid, fname)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "uav-server/1.0"})
        with urllib.request.urlopen(req, timeout=2) as r, open(out_path, "wb") as f:
            f.write(r.read())
        return os.path.relpath(out_path, start=os.path.dirname(config.MISSION_LOG_PATH))
    except Exception as exc:
        logger.info("snapshot fetch skipped (%s): %s", url, exc)
        return None


# ── Event emission ──────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _emit(kind: str, note: str, extra: Optional[dict] = None,
          state: Optional[str] = None, take_snapshot: bool = False) -> dict:
    snap = _capture_snapshot(state or _state) if take_snapshot else None
    bus_state = mqtt_bus.snapshot()
    event = {
        "ts":          _now_iso(),
        "mission_id":  _mission_id,
        "kind":        kind,
        "state":       state or _state,
        "note":        note,
        "alt_cm":      bus_state["drone"].get("altitude_cm"),
        "thermal_max": bus_state["drone"]["thermal"].get("max"),
        "snapshot":    snap,
    }
    if extra:
        event.update(extra)
    _log.append(event)
    _save_log()
    mqtt_bus.publish(mqtt_bus.T_MISSION_EVENT, event)
    for cb in list(_listeners):
        try:
            cb({"type": "mission_event", "event": event})
        except Exception as exc:
            logger.debug("listener error: %s", exc)
    return event


def _publish_state(reason: str, take_snapshot: bool) -> None:
    mqtt_bus.publish(mqtt_bus.T_MISSION_STATE, {"state": _state}, retain=True)
    _emit(kind="state", note=reason, state=_state, take_snapshot=take_snapshot)
    for cb in list(_listeners):
        try:
            cb({"type": "mission_state", "state": _state})
        except Exception as exc:
            logger.debug("listener error: %s", exc)


def _refresh_alert_dismiss_timer() -> None:
    """(Re-)arm the MINE_DETECTED auto-dismiss timer for MINE_CLEAR_SECS seconds.
    Caller MUST already hold _lock."""
    global _alert_dismiss_timer
    if _alert_dismiss_timer is not None:
        _alert_dismiss_timer.cancel()
    def _auto_dismiss():
        with _lock:
            if _state == "MINE_DETECTED":
                _transition("SEARCHING",
                            f"mine out of range for {config.MINE_CLEAR_SECS}s",
                            take_snapshot=False)
    _alert_dismiss_timer = threading.Timer(config.MINE_CLEAR_SECS, _auto_dismiss)
    _alert_dismiss_timer.daemon = True
    _alert_dismiss_timer.start()


def _transition(new_state: str, reason: str, take_snapshot: bool = True) -> None:
    global _state, _alert_dismiss_timer
    if new_state not in STATES:
        raise ValueError(f"bad state {new_state}")
    _state = new_state

    # Cancel any pending auto-dismiss from a previous MINE_DETECTED
    if _alert_dismiss_timer is not None:
        _alert_dismiss_timer.cancel()
        _alert_dismiss_timer = None

    if new_state == "SEARCHING":
        global _mission_id, _overhead_streak
        _mission_id = None
        _overhead_streak = 0
    elif new_state == "MINE_DETECTED":
        # Arm the auto-dismiss timer. Every subsequent in-range proximity
        # reading refreshes it (see _on_mine_proximity), so the alert stays
        # until the mine has been OUT of range for MINE_CLEAR_SECS seconds.
        _refresh_alert_dismiss_timer()

    _publish_state(reason, take_snapshot=take_snapshot)


# ── Detection pump ──────────────────────────────────────────────────────────

def _on_mine_offline() -> None:
    """When the mine ESP32 goes offline, we can't trust any pending detection.
    Clear any active MINE_DETECTED state so the operator doesn't see a stale
    alarm from the last reading before the board dropped."""
    with _lock:
        if _state == "MINE_DETECTED":
            _transition("SEARCHING",
                        "mine sensor went OFFLINE — alert auto-cleared",
                        take_snapshot=False)
        global _overhead_streak
        _overhead_streak = 0


def _on_mine_proximity(topic: str, payload: bytes) -> None:
    global _overhead_streak
    # Ignore proximity readings when the mine board isn't currently online.
    # A stale reading from a dropped board must NEVER trigger an alert.
    snap = mqtt_bus.snapshot()
    if not snap.get("mine", {}).get("online", False):
        with _lock:
            _overhead_streak = 0
        return

    try:
        d = json.loads(payload.decode())
    except Exception:
        return
    cm = d.get("cm")
    if cm is None:
        return
    cm = float(cm)
    overhead = (cm > config.MINE_DETECT_MIN_CM and cm <= config.MINE_DETECT_MAX_CM)

    with _lock:
        # While MINE_DETECTED: every in-range reading refreshes the dismiss
        # timer so the alert stays on for MINE_CLEAR_SECS past the LAST
        # in-range reading, not a fixed 5-second pulse from first detection.
        if _state == "MINE_DETECTED":
            if overhead:
                _refresh_alert_dismiss_timer()
            return
        if _state != "SEARCHING":
            return
        _overhead_streak = (_overhead_streak + 1) if overhead else 0
        if _overhead_streak >= config.DETECT_STREAK:
            _overhead_streak = 0
            _transition("MINE_DETECTED",
                        f"overhead streak hit {config.DETECT_STREAK}")


# ── Operator commands ───────────────────────────────────────────────────────

def _cancel_timers() -> None:
    global _fan_timer, _gate_timer
    if _fan_timer:  _fan_timer.cancel();  _fan_timer  = None
    if _gate_timer: _gate_timer.cancel(); _gate_timer = None


def _publish_fan(on: bool, reason: str) -> None:
    mqtt_bus.publish(mqtt_bus.T_DRONE_FAN_SET, {"on": on})
    _emit(kind="action", note=f"Fan {'ON' if on else 'OFF'} ({reason})")


def _publish_gate(open_: bool, reason: str) -> None:
    angle = config.GATE_ANGLE_OPEN if open_ else config.GATE_ANGLE_CLOSED
    mqtt_bus.publish(mqtt_bus.T_DRONE_GATE_SET, {"open": open_, "angle": angle})
    _emit(kind="action", note=f"Gate {'OPEN' if open_ else 'CLOSED'} ({reason})")


def clear_dust() -> dict:
    with _lock:
        # Always allow — operator can clear dust at any time, not just after
        # a detection. The state transition is informational, not a lock.
        if _state != "CLEARING_DUST":
            _transition("CLEARING_DUST", "operator: clear dust")
        _cancel_timers()
        _publish_fan(True, "clear-dust cycle")
        secs = config.CLEAR_DUST_SECS

        def _stop_fan():
            with _lock:
                _publish_fan(False, "cycle done")

        global _fan_timer
        _fan_timer = threading.Timer(secs, _stop_fan)
        _fan_timer.daemon = True
        _fan_timer.start()
        return {"ok": True, "state": _state, "duration_s": secs}


def release_neutralizer() -> dict:
    with _lock:
        # Always allow — operator can release the gate at any time.
        if _state != "NEUTRALIZING":
            _transition("NEUTRALIZING", "operator: release neutralizer")
        _cancel_timers()
        _publish_gate(True, "release")
        secs = config.GATE_OPEN_SECS

        def _close_gate():
            with _lock:
                _publish_gate(False, "cycle done")
                _transition("NEUTRALIZED", "gate cycle complete")

        global _gate_timer
        _gate_timer = threading.Timer(secs, _close_gate)
        _gate_timer.daemon = True
        _gate_timer.start()
        return {"ok": True, "state": _state, "duration_s": secs}


def reset_mission() -> dict:
    with _lock:
        _cancel_timers()
        _publish_fan(False, "reset")
        _publish_gate(False, "reset")
        _transition("SEARCHING", "operator: reset mission", take_snapshot=False)
        return {"ok": True, "state": _state}


def stop_all() -> dict:
    """Emergency STOP: fan off, gate closed, alert cleared.
    Also forces the state back to SEARCHING so the dashboard's alarm banner
    + sound immediately stop — operators should get silence when they hit
    the big red button, not a residual alarm from whatever state preceded it."""
    with _lock:
        _cancel_timers()
        _publish_fan(False, "STOP ALL")
        _publish_gate(False, "STOP ALL")
        _emit(kind="safety", note="STOP ALL triggered by operator")
        if _state != "SEARCHING":
            _transition("SEARCHING", "STOP ALL: alert cleared", take_snapshot=False)
        return {"ok": True, "state": _state}


def manual_fan(on: bool) -> dict:
    with _lock:
        _cancel_timers()
        _publish_fan(on, "manual toggle")
        return {"ok": True, "fan": on}


def manual_gate(angle: int) -> dict:
    angle = max(0, min(180, int(angle)))
    mqtt_bus.publish(mqtt_bus.T_DRONE_GATE_SET, {"angle": angle})
    _emit(kind="action", note=f"Manual servo → {angle}°")
    return {"ok": True, "angle": angle}


# ── Public accessors ────────────────────────────────────────────────────────

def current_state() -> str:
    return _state


def force_state(new_state: str) -> dict:
    """Debug endpoint — directly force a mission state transition, bypassing
    all sensor input. Used from the dashboard's Engineering panel to isolate
    UI-render bugs from detection-pipeline bugs."""
    if new_state not in STATES:
        return {"ok": False, "error": f"unknown state: {new_state}"}
    with _lock:
        _transition(new_state, f"forced by operator", take_snapshot=False)
    return {"ok": True, "state": new_state}


def log_snapshot(limit: int = 500) -> list[dict]:
    return list(_log[-limit:])


def register_listener(cb: Callable[[dict], None]) -> None:
    _listeners.append(cb)


def unregister_listener(cb: Callable[[dict], None]) -> None:
    try:
        _listeners.remove(cb)
    except ValueError:
        pass


def start() -> None:
    _load_log()
    mqtt_bus.on_topic(mqtt_bus.T_MINE_PROXIMITY, _on_mine_proximity)
    # Clear any active alert if the mine board drops offline mid-mission.
    mqtt_bus.on_board_offline("mine", _on_mine_offline)
    # Publish initial state so subscribers see something retained
    mqtt_bus.publish(mqtt_bus.T_MISSION_STATE, {"state": _state}, retain=True)
    logger.info("mission engine started; state=%s", _state)
