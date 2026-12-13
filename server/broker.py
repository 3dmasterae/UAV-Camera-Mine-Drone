"""
In-process MQTT broker (amqtt) — pure Python, no Docker, no Mosquitto.

Runs on the same Python process as the Flask server, in its own thread with
its own asyncio event loop. Listens on:

  tcp://0.0.0.0:1883  — MQTT over TCP (ESP32 boards, Python clients)
  ws://0.0.0.0:9001   — MQTT over WebSockets (optional direct-browser use)

The Flask server's own paho-mqtt client (server/mqtt_bus.py) connects to this
broker over localhost:1883 just like any other client. That keeps the broker
decoupled from the rest of the code — if we ever swap back to an external
Mosquitto, nothing in mqtt_bus.py / mission.py changes.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Optional

from amqtt.broker import Broker

import config

logger = logging.getLogger(__name__)

_thread: Optional[threading.Thread] = None
_loop:   Optional[asyncio.AbstractEventLoop] = None
_broker: Optional[Broker] = None
_started = threading.Event()

_BROKER_CONFIG = {
    "listeners": {
        "default": {"type": "tcp"},
        "tcp": {
            "type": "tcp",
            "bind": f"0.0.0.0:{config.MQTT_PORT}",
            "max_connections": 100,
        },
        # Note: no MQTT-over-WebSockets listener. The browser dashboard gets
        # live state via Flask's own /ws route (flask-sock), not direct MQTT.
    },
    "sys_interval": 20,
    "auth": {
        # Anonymous LAN access — matches the original Mosquitto config. Do NOT
        # expose this broker to the public internet without adding auth.
        "allow-anonymous": True,
    },
    "topic-check": {"enabled": False},
}


def _run_broker() -> None:
    global _loop, _broker
    _loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_loop)

    async def _start():
        global _broker
        _broker = Broker(_BROKER_CONFIG)
        await _broker.start()
        logger.info(
            "amqtt broker listening on tcp://0.0.0.0:%s and ws://0.0.0.0:9001",
            config.MQTT_PORT,
        )
        _started.set()

    try:
        _loop.run_until_complete(_start())
        _loop.run_forever()
    except Exception as exc:
        logger.exception("broker thread crashed: %s", exc)
    finally:
        try:
            _loop.close()
        except Exception:
            pass


def start(wait_until_ready: float = 3.0) -> bool:
    """Idempotently start the broker in a background thread.

    Returns True once the broker is accepting connections (or already was).
    Returns False if it didn't come up within wait_until_ready seconds.
    """
    global _thread
    if _thread and _thread.is_alive():
        return True
    _thread = threading.Thread(target=_run_broker, daemon=True, name="amqtt-broker")
    _thread.start()
    return _started.wait(timeout=wait_until_ready)


def is_running() -> bool:
    return _thread is not None and _thread.is_alive() and _started.is_set()
