// Copy this file to secrets.h (same directory) and fill in your real values.
// secrets.h is gitignored — never commit WiFi credentials.

#pragma once

#define WIFI_SSID        "your-ssid"
#define WIFI_PASSWORD    "your-wifi-password"

#define MQTT_HOST        "192.168.1.10"   // laptop running Mosquitto
#define MQTT_PORT        1883

// Per-board hostname (used for mDNS and the MQTT client id)
#define NODE1_HOSTNAME   "node1-drone"
#define NODE2_HOSTNAME   "node2-mine"
#define CAM_HOSTNAME     "cam-drone"
