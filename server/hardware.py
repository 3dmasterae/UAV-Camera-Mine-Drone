"""
Communication layer between the Flask server and the main ESP32-S3 controller.

Expected ESP32 endpoints (to be implemented in firmware):
  GET  /status   → JSON device + LED + servo state
  GET  /sensors  → JSON UWB + ultrasonic readings
  POST /control  → JSON {"command": "servo_enable"|"demo_release"|"emergency_stop", "value": ...}

When SIMULATION_MODE=True the module returns slowly-moving fake data so the
dashboard can be tested without any hardware connected.  Simulated readings are
always flagged with "simulation": true in every response.
"""

import requests
import datetime
import math
import logging
import config

logger = logging.getLogger(__name__)

# ---------- helpers ----------------------------------------------------------

def _now():
    return datetime.datetime.utcnow().isoformat() + "Z"


def _t():
    return datetime.datetime.utcnow().timestamp()


# ---------- public API -------------------------------------------------------

def get_status():
    """Return controller + peripheral device state."""
    if config.SIMULATION_MODE:
        return {
            "simulation":        True,
            "timestamp":         _now(),
            "controller_online": True,
            "uwb_connected":     True,
            "buzzer":            False,
            "led_green":         True,
            "led_yellow":        False,
            "led_red":           False,
            "servo_enabled":     False,
            "wifi_rssi":         -58,
        }

    try:
        r = requests.get(
            f"{config.CONTROLLER_URL}/status",
            timeout=config.CONTROLLER_TIMEOUT,
        )
        data = r.json()
        data["simulation"] = False
        data["timestamp"]  = _now()
        data.setdefault("controller_online", True)
        return data
    except Exception as exc:
        logger.warning("Controller /status failed: %s", exc)
        return {
            "simulation":        False,
            "timestamp":         _now(),
            "controller_online": False,
            "uwb_connected":     None,
            "buzzer":            None,
            "led_green":         None,
            "led_yellow":        None,
            "led_red":           None,
            "servo_enabled":     False,
            "wifi_rssi":         None,
        }


def get_sensors():
    """Return latest UWB + ultrasonic sensor readings."""
    if config.SIMULATION_MODE:
        t = _t()
        uwb   = round(1.0 + 0.6 * math.sin(t * 0.18),  3)
        drone = round(45  + 6   * math.sin(t * 0.27),   1)
        tgt   = round(42  + 5   * math.cos(t * 0.27),   1)
        return {
            "timestamp":  _now(),
            "simulation": True,
            "uwb": {
                "distance_m": uwb,
                "valid":      True,
                "quality":    "simulated",
            },
            "drone_ultrasonic": {
                "distance_cm": drone,
                "valid":       True,
            },
            "target_ultrasonic": {
                "distance_cm": tgt,
                "valid":       True,
            },
        }

    try:
        r = requests.get(
            f"{config.CONTROLLER_URL}/sensors",
            timeout=config.CONTROLLER_TIMEOUT,
        )
        data = r.json()
        data["simulation"] = False
        data["timestamp"]  = _now()
        return data
    except Exception as exc:
        logger.warning("Controller /sensors failed: %s", exc)
        return {
            "timestamp":  _now(),
            "simulation": False,
            "uwb":                {"distance_m":  None, "valid": False},
            "drone_ultrasonic":   {"distance_cm": None, "valid": False},
            "target_ultrasonic":  {"distance_cm": None, "valid": False},
        }


def send_control(command, value=None):
    """Send a control command to the ESP32 controller."""
    if config.SIMULATION_MODE:
        logger.info("[SIM] Control: command=%s value=%s", command, value)
        return {"success": True, "simulation": True, "command": command}

    try:
        payload = {"command": command}
        if value is not None:
            payload["value"] = value
        r = requests.post(
            f"{config.CONTROLLER_URL}/control",
            json=payload,
            timeout=config.CONTROLLER_TIMEOUT,
        )
        result = r.json()
        result["simulation"] = False
        return result
    except Exception as exc:
        logger.error("Control command %s failed: %s", command, exc)
        return {"success": False, "simulation": False, "error": str(exc)}
