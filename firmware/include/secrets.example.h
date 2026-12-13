// Copy this file to secrets.h (same directory) and fill in your WiFi values.
// secrets.h is gitignored — never commit WiFi credentials.

#pragma once

// -- WiFi (REQUIRED — this is the only thing that forces a reflash) --
// Keep the SSID + password stable and you never need to reflash again
// across router/subnet/broker-IP changes.
#define WIFI_SSID        "your-ssid"
#define WIFI_PASSWORD    "your-wifi-password"

// -- MQTT broker (optional fallback) --
// The firmware DISCOVERS the broker at runtime via mDNS (_mqtt._tcp.local.)
// published by the Flask server. These values are only used if mDNS can't
// find a broker for some reason (server down, mDNS blocked on the LAN).
// Safe to leave MQTT_HOST as "" — then the ESP32 just keeps retrying mDNS.
#define MQTT_HOST        ""         // "" = mDNS-only; or e.g. "192.168.1.10"
#define MQTT_PORT        1883

// -- Per-board hostname (used for mDNS and the MQTT client id) --
#define NODE1_HOSTNAME   "node1-drone"
#define NODE2_HOSTNAME   "node2-mine"
#define CAM_HOSTNAME     "cam-drone"
