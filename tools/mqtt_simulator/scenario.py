"""
MQTT scenario simulator for the UAV demining drone demo.

Publishes realistic telemetry for all three fake boards (drone, cam, mine)
so the dashboard can be reviewed end-to-end without any physical hardware:

  * drone/status, drone/telemetry, drone/altitude, drone/thermal/stats
  * cam/status
  * mine/status, mine/proximity   (the critical one — triggers MINE_DETECTED)
  * Listens to drone/fan/set and drone/gate/set, echoes drone/fan/state and
    drone/gate/state so the operator UI reflects "device-reported" state.

Scenario timeline (default):
    0–15 s : drone cruises at ~60 cm, mine far away
   15–30 s : drone approaches the mine, overhead becomes true at ~20 s
   30 s+  : waits for operator to CLEAR DUST, RELEASE, etc.
   On RESET the scenario replays from 0.

Usage:
    python tools/mqtt_simulator/scenario.py                # loops forever
    python tools/mqtt_simulator/scenario.py --host 192.168.1.5
    python tools/mqtt_simulator/scenario.py --no-reset-loop  # one pass then exit
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import random
import signal
import sys
import threading
import time

import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s simulator: %(message)s")
logger = logging.getLogger("simulator")


# Shared mutable state updated by inbound command topics
state = {
    "fan":   False,
    "gate_open": False,
    "gate_angle": 30,
    "mission_state": "SEARCHING",
}


def _on_connect(client, userdata, flags, reason_code, properties=None):
    logger.info("simulator connected (reason=%s)", reason_code)
    # Last-will-equivalent retained status messages
    client.publish("drone/status", "online", retain=True)
    client.publish("cam/status",   json.dumps({"rssi": -58, "heap": 92000, "ip": "192.168.8.22", "uptime_s": 10}), retain=True)
    client.publish("mine/status",  "online", retain=True)

    client.subscribe("drone/fan/set",  qos=0)
    client.subscribe("drone/gate/set", qos=0)
    client.subscribe("mission/state",  qos=0)


def _on_message(client, userdata, msg):
    try:
        if msg.topic == "drone/fan/set":
            d = json.loads(msg.payload.decode())
            state["fan"] = bool(d.get("on"))
            client.publish("drone/fan/state", json.dumps({"on": state["fan"]}))
            logger.info("fan → %s (echoed)", state["fan"])
        elif msg.topic == "drone/gate/set":
            d = json.loads(msg.payload.decode())
            if "open" in d:
                state["gate_open"]  = bool(d["open"])
                state["gate_angle"] = int(d.get("angle", 120 if state["gate_open"] else 30))
            else:
                state["gate_angle"] = int(d.get("angle", state["gate_angle"]))
                state["gate_open"]  = state["gate_angle"] >= 90
            client.publish("drone/gate/state",
                           json.dumps({"open": state["gate_open"], "angle": state["gate_angle"]}))
            logger.info("gate → open=%s angle=%s (echoed)", state["gate_open"], state["gate_angle"])
        elif msg.topic == "mission/state":
            d = json.loads(msg.payload.decode())
            state["mission_state"] = d.get("state", state["mission_state"])
            logger.info("mission_state=%s", state["mission_state"])
    except Exception as exc:
        logger.warning("inbound handler error on %s: %s", msg.topic, exc)


def _publish_tick(client, t0: float, overhead_t0: float, overhead: bool) -> None:
    t = time.time() - t0

    # Altitude: cruise around 60 cm with slow sine + small noise
    altitude = 60 + 15 * math.sin(t * 0.25) + random.uniform(-1.5, 1.5)
    client.publish("drone/altitude", json.dumps({"cm": round(altitude, 1)}))

    # Telemetry every ~1 s (publish on every tick, broker/UI can rate-limit)
    client.publish("drone/telemetry",
                   json.dumps({"rssi": -55 + random.randint(-4, 4),
                               "heap": 180000 + random.randint(-2000, 2000),
                               "ip":   "192.168.8.21",
                               "uptime_s": int(t)}))

    # Thermal stats — warmer when the drone is "over" the mine
    base = 24 + 2 * math.sin(t * 0.5)
    hot  = base + (12 if overhead else 4) + random.uniform(-0.3, 0.3)
    client.publish("drone/thermal/stats",
                   json.dumps({"min": round(base - 1, 1),
                               "max": round(hot, 1),
                               "avg": round((base + hot) / 2, 1),
                               "max_x": 16 + random.randint(-2, 2),
                               "max_y": 12 + random.randint(-1, 1)}))

    # Mine proximity — drone approaches the mine around overhead_t0..overhead_t0+5
    mine_cm = 150 - min(max(0, (t - overhead_t0) * 15), 110)
    mine_overhead = overhead or mine_cm < 50
    client.publish("mine/proximity",
                   json.dumps({"cm": round(mine_cm, 0), "overhead": mine_overhead}))

    # Mine-sim telemetry
    client.publish("mine/status", json.dumps({"rssi": -70, "heap": 214000, "ip": "192.168.8.23",
                                               "uptime_s": int(t)}))


def run_scenario(host: str, port: int, reset_loop: bool) -> None:
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="uav-simulator",
    )
    client.on_connect = _on_connect
    client.on_message = _on_message
    client.will_set("drone/status", "offline", retain=True)

    logger.info("connecting to %s:%s …", host, port)
    client.connect(host, port, keepalive=30)
    client.loop_start()

    def _handle_sigint(*_):
        logger.info("stopping — publishing offline statuses")
        client.publish("drone/status", "offline", retain=True)
        client.publish("mine/status",  "offline", retain=True)
        client.loop_stop()
        client.disconnect()
        sys.exit(0)
    signal.signal(signal.SIGINT, _handle_sigint)

    while True:
        t0 = time.time()
        overhead_t0 = 20   # mine becomes overhead at t=~20s
        overhead_latched = False

        while True:
            t = time.time() - t0
            if t > overhead_t0 and not overhead_latched:
                logger.info("scenario: drone is now over the mine")
                overhead_latched = True

            # If operator resets, restart the scenario
            if state["mission_state"] == "SEARCHING" and t > 60 and overhead_latched:
                logger.info("scenario: mission reset detected — replay")
                break
            if state["mission_state"] == "NEUTRALIZED" and t > 90:
                logger.info("scenario: mission completed — replay in 5 s")
                time.sleep(5)
                break

            _publish_tick(client, t0, overhead_t0, overhead_latched and t < overhead_t0 + 30)
            time.sleep(0.5)

        if not reset_loop:
            break


def main() -> None:
    ap = argparse.ArgumentParser(description="MQTT scenario simulator for the demining-drone demo")
    ap.add_argument("--host", default="127.0.0.1", help="MQTT broker host (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=1883, help="MQTT broker port (default 1883)")
    ap.add_argument("--no-reset-loop", action="store_true",
                    help="run one scenario pass and exit (default: loop forever)")
    args = ap.parse_args()
    run_scenario(args.host, args.port, reset_loop=not args.no_reset_loop)


if __name__ == "__main__":
    main()
