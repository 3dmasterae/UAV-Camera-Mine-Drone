/*
 * UAV Camera Mine Drone — Camera firmware
 * Board : AI-Thinker ESP32-CAM
 * Role  : Stream MJPEG video over Wi-Fi.  No servo, no sensors.
 *
 * Setup:
 *   1. Copy Config_Template.h → Config.h and set:
 *        WIFI_SSID / WIFI_PASS  — your network credentials
 *        CAMERA_HOSTNAME        — "cam1" or "cam2"
 *   2. Open this sketch in Arduino IDE.
 *   3. Select board "AI Thinker ESP32-CAM".
 *   4. Set:  Flash size  → 4MB
 *            Partition   → Huge APP (3MB No OTA / 1MB SPIFFS)
 *   5. Upload (GPIO 0 to GND during flash, remove after reset).
 *
 * Endpoints served:
 *   GET http://cam1.local/mjpeg   →  MJPEG stream (multipart/x-mixed-replace)
 */

#include "Config.h"
#include "CameraPins.h"

#include "esp_camera.h"
#include "esp_http_server.h"
#include "WiFi.h"
#include <ESPmDNS.h>
#include <esp_wifi.h>
#include <string.h>

// ─────────────────────────────────────────────────────────────────────────────
// Wi-Fi
// ─────────────────────────────────────────────────────────────────────────────
const char* wifiStatusStr(wl_status_t s) {
  switch (s) {
    case WL_IDLE_STATUS:      return "IDLE";
    case WL_NO_SSID_AVAIL:    return "SSID NOT FOUND — check name or 2.4GHz band";
    case WL_CONNECT_FAILED:   return "WRONG PASSWORD";
    case WL_CONNECTION_LOST:  return "CONNECTION LOST";
    case WL_DISCONNECTED:     return "DISCONNECTED";
    default:                  return "UNKNOWN";
  }
}

void scanNetworks() {
  Serial.println("\n── Wi-Fi Scan ──────────────────────────────");
  int n = WiFi.scanNetworks();
  if (n == 0) {
    Serial.println("No networks found at all.");
  } else {
    for (int i = 0; i < n; i++) {
      Serial.printf("  [%d] SSID: %-30s  Band: %s  RSSI: %d dBm\n",
        i + 1,
        WiFi.SSID(i).c_str(),
        WiFi.channel(i) <= 13 ? "2.4 GHz ✓" : "5 GHz  ✗",
        WiFi.RSSI(i));
    }
  }
  Serial.println("────────────────────────────────────────────\n");
  WiFi.scanDelete();
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  esp_wifi_set_ps(WIFI_PS_NONE);

  Serial.printf("MAC address: %s\n", WiFi.macAddress().c_str());
  scanNetworks();
  Serial.printf("Connecting to SSID: \"%s\"\n", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    attempts++;
    Serial.printf("  [%ds] status: %s\n", attempts / 2, wifiStatusStr(WiFi.status()));

    // After 20 s with no connection, print advice and retry
    if (attempts == 40) {
      Serial.println("---");
      Serial.println("Still not connected. Common causes:");
      Serial.println("  1. Router is 5 GHz only — ESP32 needs 2.4 GHz");
      Serial.println("  2. MAC filtering enabled — whitelist the MAC above in your router");
      Serial.println("  3. Wrong password");
      Serial.println("  4. SSID hidden — uncomment WiFi.begin with BSSID below");
      Serial.println("Retrying...");
      WiFi.disconnect();
      delay(1000);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      attempts = 0;
    }
  }

  Serial.printf("Connected! IP: %s  Signal: %d dBm\n",
                WiFi.localIP().toString().c_str(), WiFi.RSSI());

  if (MDNS.begin(CAMERA_HOSTNAME)) {
    Serial.printf("mDNS started — reachable as http://%s.local/mjpeg\n", CAMERA_HOSTNAME);
  } else {
    Serial.println("mDNS failed — use IP address directly");
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Camera init
// ─────────────────────────────────────────────────────────────────────────────
bool initCamera() {
  camera_config_t cfg;
  memset(&cfg, 0, sizeof(cfg));  // zero all fields — prevents garbage GPIO numbers

  cfg.ledc_channel  = LEDC_CHANNEL_0;
  cfg.ledc_timer    = LEDC_TIMER_0;
  cfg.pin_d0        = Y2_GPIO_NUM;
  cfg.pin_d1        = Y3_GPIO_NUM;
  cfg.pin_d2        = Y4_GPIO_NUM;
  cfg.pin_d3        = Y5_GPIO_NUM;
  cfg.pin_d4        = Y6_GPIO_NUM;
  cfg.pin_d5        = Y7_GPIO_NUM;
  cfg.pin_d6        = Y8_GPIO_NUM;
  cfg.pin_d7        = Y9_GPIO_NUM;
  cfg.pin_xclk      = XCLK_GPIO_NUM;
  cfg.pin_pclk      = PCLK_GPIO_NUM;
  cfg.pin_vsync     = VSYNC_GPIO_NUM;
  cfg.pin_href      = HREF_GPIO_NUM;
  cfg.pin_sscb_sda  = SIOD_GPIO_NUM;
  cfg.pin_sscb_scl  = SIOC_GPIO_NUM;
  cfg.pin_pwdn      = PWDN_GPIO_NUM;
  cfg.pin_reset     = RESET_GPIO_NUM;
  cfg.xclk_freq_hz  = 20000000;
  cfg.pixel_format  = PIXFORMAT_JPEG;
  cfg.frame_size    = FRAMESIZE_CIF;  // 352×288 — half the VGA bandwidth
  cfg.jpeg_quality  = 20;             // 12=best/large, 63=worst/small — 20 is a good balance
  cfg.fb_count      = 2;

  Serial.println("Initialising camera...");
  esp_err_t err = esp_camera_init(&cfg);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x\n", err);
    if (err == 0x20003) Serial.println("  → Check PSRAM is enabled: Tools → PSRAM → OPI PSRAM");
    if (err == 0x101)   Serial.println("  → Wrong pin config for this board");
    return false;
  }
  Serial.println("Camera ready");
  return true;
}

// ─────────────────────────────────────────────────────────────────────────────
// MJPEG stream
// Synchronous handler — blocks the server task while streaming, which is fine
// because esp_http_server assigns one task per connection and lru_purge_enable
// evicts the stale socket so a reconnect always gets through.
// ─────────────────────────────────────────────────────────────────────────────
#define BOUNDARY "frame"
static const char* CT  = "multipart/x-mixed-replace;boundary=" BOUNDARY;
static const char* BD  = "\r\n--" BOUNDARY "\r\n";
static const char* PT  = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

esp_err_t mjpegHandler(httpd_req_t* req) {
  httpd_resp_set_type(req, CT);
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");

  Serial.println("Stream client connected");

  char      part[64];
  int       nullFrames = 0;
  esp_err_t res        = ESP_OK;

  while (true) {
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) {
      if (++nullFrames >= 5) {
        Serial.println("Camera frame failed 5x — closing stream");
        break;
      }
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }
    nullFrames = 0;

    uint8_t* buf = fb->buf;
    size_t   len = fb->len;
    uint8_t* tmp = nullptr;

    if (fb->format != PIXFORMAT_JPEG) {
      if (!frame2jpg(fb, 80, &tmp, &len)) {
        esp_camera_fb_return(fb);
        break;
      }
      buf = tmp;
    }

    if (res == ESP_OK) res = httpd_resp_send_chunk(req, BD, strlen(BD));
    if (res == ESP_OK) {
      size_t hlen = snprintf(part, sizeof(part), PT, len);
      res = httpd_resp_send_chunk(req, part, hlen);
    }
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, (const char*)buf, len);

    if (tmp) free(tmp);
    esp_camera_fb_return(fb);

    if (res != ESP_OK) {
      Serial.println("Client disconnected");
      break;
    }

    // ~20 fps cap — keeps Wi-Fi from saturating when two cameras run simultaneously
    vTaskDelay(pdMS_TO_TICKS(50));
  }

  Serial.println("Stream ended — ready for new connection");
  return res;
}

// ─────────────────────────────────────────────────────────────────────────────
// HTTP server
// ─────────────────────────────────────────────────────────────────────────────
void startServer() {
  httpd_config_t cfg       = HTTPD_DEFAULT_CONFIG();
  cfg.server_port          = SERVER_STREAM_PORT;
  cfg.ctrl_port            = 32768;
  cfg.max_open_sockets     = 3;    // 1 active stream + 1 queued reconnect + 1 spare
  cfg.lru_purge_enable     = true; // auto-drop oldest socket when limit reached

  httpd_uri_t stream_uri = {
    .uri      = "/mjpeg",
    .method   = HTTP_GET,
    .handler  = mjpegHandler,
    .user_ctx = nullptr
  };

  httpd_handle_t server = nullptr;
  if (httpd_start(&server, &cfg) == ESP_OK) {
    httpd_register_uri_handler(server, &stream_uri);
    Serial.printf("Stream ready at http://%s.local/mjpeg  (IP: %s)\n",
                  CAMERA_HOSTNAME, WiFi.localIP().toString().c_str());
  } else {
    Serial.println("Failed to start HTTP server");
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Arduino entry points
// ─────────────────────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(BAUD_RATE);
  connectWifi();
  if (initCamera()) startServer();
}

void loop() {
  // Nothing — the HTTP server runs on its own FreeRTOS task
}
