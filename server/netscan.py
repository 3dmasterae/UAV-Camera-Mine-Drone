"""
Full-network device scanner.

Probes every host on the laptop's current /24 subnet for a short list of
well-known TCP ports in parallel, then enriches each hit with the MAC (from
the OS ARP cache populated during the probe) and a reverse-DNS hostname
when available. Known ports get a human-readable "likely identity" label so
an ESP32-CAM or a Mosquitto broker is easy to spot in the results.

Intentionally narrower than nmap — no OS fingerprinting, no UDP, no SYN
scanning. Pure TCP connect probes so it works without elevated privileges
on any OS.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

logger = logging.getLogger(__name__)

# Ports to probe per host (keep small to bound total scan time)
PORTS: list[tuple[int, str]] = [
    (22,   "SSH"),
    (80,   "HTTP"),
    (81,   "HTTP (ESP32-CAM alt)"),
    (443,  "HTTPS"),
    (554,  "RTSP"),
    (1883, "MQTT"),
    (5000, "Flask / dev server"),
    (5001, "Flask / dev server"),
    (8080, "HTTP alt"),
    (8883, "MQTT (TLS)"),
    (9001, "MQTT (WebSockets)"),
]

CONNECT_TIMEOUT_S = 0.4
MAX_WORKERS       = 128


def _detect_local_subnet() -> Optional[str]:
    """Return the laptop's current /24 subnet (e.g. '192.168.8.0/24')."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        try:
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
        finally:
            s.close()
        return str(ipaddress.ip_network(f"{local_ip}/24", strict=False))
    except OSError:
        return None


def _arp_table() -> dict[str, str]:
    """Parse `arp -a` into {ip: mac}. Cross-platform."""
    try:
        out = subprocess.run(
            ["arp", "-a"], capture_output=True, text=True, timeout=5,
        ).stdout
    except Exception as exc:
        logger.warning("arp -a failed: %s", exc)
        return {}
    macs: dict[str, str] = {}
    mac_re = re.compile(
        r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}([:\-])"
        r"[0-9a-fA-F]{2}\3[0-9a-fA-F]{2}\3[0-9a-fA-F]{2}\3[0-9a-fA-F]{2}\3[0-9a-fA-F]{2})"
    )
    for line in out.splitlines():
        m = mac_re.search(line)
        if m:
            macs[m.group(1)] = m.group(2).replace("-", ":").upper()
    return macs


def _reverse_dns(ip: str) -> Optional[str]:
    """Best-effort reverse DNS; returns None if it doesn't resolve quickly."""
    try:
        socket.setdefaulttimeout(0.5)
        name, _, _ = socket.gethostbyaddr(ip)
        return name
    except (socket.herror, socket.gaierror, OSError):
        return None
    finally:
        socket.setdefaulttimeout(None)


def _probe_port(ip: str, port: int) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=CONNECT_TIMEOUT_S):
            return True
    except (OSError, socket.timeout):
        return False


def _probe_host(ip: str) -> dict:
    """Scan a single host for the full port list. Returns dict only if open."""
    open_ports: list[dict] = []
    for port, label in PORTS:
        if _probe_port(ip, port):
            open_ports.append({"port": port, "label": label})
    if not open_ports:
        return {}
    return {"ip": ip, "ports": open_ports}


def _guess_identity(ports: list[dict]) -> str:
    """Rough human-readable label from the open-port fingerprint."""
    port_set = {p["port"] for p in ports}
    if 1883 in port_set and 9001 in port_set:   return "MQTT broker (Mosquitto / amqtt)"
    if 1883 in port_set:                        return "MQTT broker"
    if 81   in port_set and 80 in port_set:     return "ESP32-CAM (web + MJPEG)"
    if 81   in port_set:                        return "ESP32-CAM"
    if 5001 in port_set and 80 not in port_set: return "Flask dev server (this laptop?)"
    if 22   in port_set and len(port_set) >= 3: return "Linux host / server"
    if 443  in port_set or 80 in port_set:      return "Web device (router / IoT)"
    return ""


def scan(subnet: Optional[str] = None) -> dict:
    """Run a full /24 scan. Returns {subnet, found: [...], scanned_hosts, open_hosts}."""
    subnet = subnet or _detect_local_subnet()
    if subnet is None:
        return {"error": "Cannot determine local subnet"}
    hosts = [str(h) for h in ipaddress.ip_network(subnet, strict=False).hosts()]

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(_probe_host, ip): ip for ip in hosts}
        for fut in as_completed(futures):
            try:
                r = fut.result()
                if r:
                    results.append(r)
            except Exception as exc:
                logger.debug("probe error: %s", exc)

    # Enrich with ARP (populated by the probe attempts) + reverse DNS
    arp = _arp_table()
    with ThreadPoolExecutor(max_workers=32) as ex:
        hosts_for_dns = {r["ip"]: ex.submit(_reverse_dns, r["ip"]) for r in results}
        for r in results:
            r["mac"]      = arp.get(r["ip"], "—")
            r["hostname"] = hosts_for_dns[r["ip"]].result() or ""
            r["identity"] = _guess_identity(r["ports"])

    results.sort(key=lambda r: tuple(int(x) for x in r["ip"].split(".")))
    return {
        "subnet":        subnet,
        "scanned_hosts": len(hosts),
        "open_hosts":    len(results),
        "ports_probed":  [p[0] for p in PORTS],
        "found":         results,
    }
