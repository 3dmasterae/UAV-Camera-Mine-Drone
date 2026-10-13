#ifndef Config_H
#define Config_H

// ── Board model (selects camera pin mapping in CameraPins.h) ────────────────
// Options: CAMERA_MODEL_AI_THINKER  /  CAMERA_MODEL_ESP32S3_EYE
#define CAMERA_MODEL_AI_THINKER

// ── Wi-Fi ───────────────────────────────────────────────────────────────────
#define WIFI_SSID       "iot"
#define WIFI_PASS       "project1234"

// ── mDNS hostname ────────────────────────────────────────────────────────────
// Optional — both boards use the same firmware and are identified by IP, not hostname.
// Change this if you want to reach a board by name (e.g. http://cam1.local/mjpeg).
#define CAMERA_HOSTNAME "cam"

// ── HTTP stream port ─────────────────────────────────────────────────────────
#define SERVER_STREAM_PORT   80

// ── Serial debug ─────────────────────────────────────────────────────────────
#define BAUD_RATE       115200

#endif
