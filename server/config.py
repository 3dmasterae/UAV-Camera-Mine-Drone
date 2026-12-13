import environ

env = environ.Env()
environ.Env.read_env()

# Camera MJPEG stream URLs
CAMERA_1_URL = env("CAMERA_1_URL", default="http://192.168.1.100/mjpeg")
CAMERA_2_URL = env("CAMERA_2_URL", default="http://192.168.1.101/mjpeg")

# Main ESP32 controller base URL
CONTROLLER_URL = env("CONTROLLER_URL", default="http://192.168.1.102")
CONTROLLER_TIMEOUT = int(env("CONTROLLER_TIMEOUT", default="3"))

# HTTP Basic Auth
HTTP_AUTH_USERNAME = env("HTTP_AUTH_USERNAME", default="admin")
HTTP_AUTH_PASSWORD = env("HTTP_AUTH_PASSWORD", default="admin")

# Simulation mode — True = fake sensor data, no hardware needed
SIMULATION_MODE = env.bool("SIMULATION_MODE", default=True)

# Flask server binding
HOST = env("HOST", default="127.0.0.1")
PORT = int(env("PORT", default="5001"))

# Mission tuning — read by the operator dashboard
SAFE_ALT_MIN_CM  = int(env("SAFE_ALT_MIN_CM",  default="30"))
SAFE_ALT_MAX_CM  = int(env("SAFE_ALT_MAX_CM",  default="80"))
CLEAR_DUST_SECS  = int(env("CLEAR_DUST_SECS",  default="5"))
GATE_OPEN_SECS   = int(env("GATE_OPEN_SECS",   default="2"))
DETECT_STREAK    = int(env("DETECT_STREAK",    default="5"))
DETECT_REQUIRE_THERMAL = env.bool("DETECT_REQUIRE_THERMAL", default=False)

# Detection range — the "mine detected" state fires when node2's distance
# reading falls inside [MINE_DETECT_MIN_CM, MINE_DETECT_MAX_CM] for
# DETECT_STREAK consecutive readings. Edit either value here or in .env and
# restart the server — no firmware reflash required.
MINE_DETECT_MIN_CM = int(env("MINE_DETECT_MIN_CM", default="0"))
MINE_DETECT_MAX_CM = int(env("MINE_DETECT_MAX_CM", default="50"))

# Auto-clear the MINE_DETECTED alert and return to SEARCHING when the drone
# moves back out of the detection range for this many seconds. Only applies
# while state == MINE_DETECTED — once the operator has started CLEARING_DUST
# or later, the mission continues and never auto-resets.
MINE_CLEAR_SECS = int(env("MINE_CLEAR_SECS", default="5"))
GATE_ANGLE_OPEN   = int(env("GATE_ANGLE_OPEN",   default="120"))
GATE_ANGLE_CLOSED = int(env("GATE_ANGLE_CLOSED", default="30"))

# MQTT broker — Mosquitto in infra/docker-compose.yml by default
MQTT_HOST = env("MQTT_HOST", default="127.0.0.1")
MQTT_PORT = int(env("MQTT_PORT", default="1883"))
MQTT_ENABLED = env.bool("MQTT_ENABLED", default=True)

# Where mission snapshots (one JPEG per state transition) are saved
import os as _os
SNAPSHOT_DIR = env("SNAPSHOT_DIR", default=_os.path.join(_os.path.dirname(__file__), "snapshots"))
_os.makedirs(SNAPSHOT_DIR, exist_ok=True)

# Mission log persistence (JSON file next to snapshots)
MISSION_LOG_PATH = env("MISSION_LOG_PATH", default=_os.path.join(SNAPSHOT_DIR, "mission_log.json"))
