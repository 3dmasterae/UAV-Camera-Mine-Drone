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

# Proximity label thresholds in meters
NEAR_THRESHOLD_M  = float(env("NEAR_THRESHOLD_M",  default="0.5"))
FAR_THRESHOLD_M   = float(env("FAR_THRESHOLD_M",   default="2.0"))
STABILITY_THRESHOLD_M = float(env("STABILITY_THRESHOLD_M", default="0.05"))

# Flask server binding
HOST = env("HOST", default="127.0.0.1")
PORT = int(env("PORT", default="5001"))
