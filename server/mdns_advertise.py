"""
mDNS service advertisement for broker + dashboard.

Advertises two services on the local network so the ESP32 boards can find
us without any hardcoded IP:

  _mqtt._tcp.local.         port 1883   (Mosquitto broker)
  _uav-server._tcp.local.   port 5001   (Flask dashboard)

The broker and this server run on the same laptop, so the server's own
LAN IP is also the broker's IP.

The advertisement is refreshed on IP change (e.g. if you move between
networks) so the devices keep finding us as long as they can reach the
laptop on the new LAN.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Optional

from zeroconf import IPVersion, ServiceInfo, Zeroconf

import config

logger = logging.getLogger(__name__)

_zc: Optional[Zeroconf] = None
_registered: dict[str, ServiceInfo] = {}
_watch_thread: Optional[threading.Thread] = None
_last_ip: Optional[str] = None


def _detect_lan_ip() -> Optional[str]:
    """Best-effort pick of the LAN-facing IP by connecting to 8.8.8.8:80."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None


# Fixed project hostname advertised via mDNS. Deliberately NOT the OS's
# socket.gethostname() — that exposes the laptop user's Windows account name
# ("amralbarr", etc.) to every device on the LAN. Using a neutral project
# name keeps personal info off the wire.
SERVER_HOSTNAME = "uav-server"


def _info(service_type: str, name: str, port: int, ip: str) -> ServiceInfo:
    return ServiceInfo(
        type_=service_type,
        name=f"{name}.{service_type}",
        addresses=[socket.inet_aton(ip)],
        port=port,
        server=f"{SERVER_HOSTNAME}.local.",
        properties={
            "project": "uav-demining-drone",
            "role":    name,
        },
    )


def _register_services(ip: str) -> None:
    global _registered
    assert _zc is not None
    services = [
        ("_mqtt._tcp.local.",       "uav-mosquitto",   config.MQTT_PORT),
        ("_uav-server._tcp.local.", "uav-flask",       config.PORT),
    ]
    for stype, sname, port in services:
        info = _info(stype, sname, port, ip)
        try:
            _zc.register_service(info, allow_name_change=True)
            _registered[stype] = info
            logger.info("mDNS advertised: %s on %s:%s", stype, ip, port)
        except Exception as exc:
            logger.warning("mDNS register failed for %s: %s", stype, exc)


def _unregister_services() -> None:
    assert _zc is not None
    for info in list(_registered.values()):
        try:
            _zc.unregister_service(info)
        except Exception:
            pass
    _registered.clear()


def _watch_ip_changes() -> None:
    """If the laptop's LAN IP changes, re-register on the new address."""
    global _last_ip
    while True:
        time.sleep(10)
        ip = _detect_lan_ip()
        if ip and ip != _last_ip:
            logger.info("LAN IP changed %s -> %s, re-advertising mDNS", _last_ip, ip)
            _unregister_services()
            _register_services(ip)
            _last_ip = ip


def start() -> None:
    """Idempotently start zeroconf + service registration + IP-change watcher."""
    global _zc, _last_ip, _watch_thread
    if _zc is not None:
        return
    ip = _detect_lan_ip()
    if ip is None:
        logger.warning("mDNS: no LAN IP detected — skipping advertise")
        return
    _zc = Zeroconf(ip_version=IPVersion.V4Only)
    _last_ip = ip
    _register_services(ip)
    _watch_thread = threading.Thread(
        target=_watch_ip_changes, daemon=True, name="mdns-ip-watch",
    )
    _watch_thread.start()


def stop() -> None:
    global _zc
    if _zc is None:
        return
    _unregister_services()
    _zc.close()
    _zc = None
