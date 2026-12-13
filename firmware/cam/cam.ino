// ============================================================================
// cam — ESP32-CAM (AI-Thinker) drone camera
// ----------------------------------------------------------------------------
// Exposes:
//   GET  /stream       MJPEG video on port 80 (also port 81 in AI-Thinker refs;
//                      we put /stream on 80 so the Flask proxy is a simple URL)
//   GET  /capture      single JPEG frame
//   GET  /status       JSON {rssi, heap, ip, uptime_s, psram}
//
// Also publishes cam/status to MQTT with the same JSON every 1 s and keeps a
// Last-Will "offline" so the operator UI's CAMERA dot reflects actual state.
//
// Board: "AI Thinker ESP32-CAM", Partition "Huge APP (3MB)".
// ============================================================================

#include <WiFi.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <WebServer.h>
#include "esp_camera.h"

#include "../include/secrets.h"

// AI-Thinker pinout
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

#define T_STATUS "cam/status"

WebServer server(80);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

bool cameraOk = false;              // set true in setup() if camera initialized
unsigned long lastTelemetryMs = 0;

// ── Camera init ────────────────────────────────────────────────────────────
static bool initCamera() {
  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0; config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0=Y2_GPIO_NUM; config.pin_d1=Y3_GPIO_NUM; config.pin_d2=Y4_GPIO_NUM;
  config.pin_d3=Y5_GPIO_NUM; config.pin_d4=Y6_GPIO_NUM; config.pin_d5=Y7_GPIO_NUM;
  config.pin_d6=Y8_GPIO_NUM; config.pin_d7=Y9_GPIO_NUM;
  config.pin_xclk=XCLK_GPIO_NUM; config.pin_pclk=PCLK_GPIO_NUM;
  config.pin_vsync=VSYNC_GPIO_NUM; config.pin_href=HREF_GPIO_NUM;
  config.pin_sccb_sda=SIOD_GPIO_NUM; config.pin_sccb_scl=SIOC_GPIO_NUM;
  config.pin_pwdn=PWDN_GPIO_NUM; config.pin_reset=RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  if (psramFound()) { config.frame_size = FRAMESIZE_VGA; config.jpeg_quality = 10; config.fb_count = 2; }
  else              { config.frame_size = FRAMESIZE_QVGA; config.jpeg_quality = 12; config.fb_count = 1; }
  return esp_camera_init(&config) == ESP_OK;
}

// ── HTTP handlers ──────────────────────────────────────────────────────────
// CRITICAL: handleStream runs a long-lived inner loop. We MUST keep servicing
// mqtt.loop() inside it, otherwise the MQTT keepalive times out after ~15-30s
// and the broker drops the cam even though it's actively streaming. We also
// re-publish cam/status inside the loop so the server's presence sweep sees us.
static void handleStream() {
  if (!cameraOk) {
    server.send(503, "text/plain", "camera init failed — see Serial Monitor for cause");
    return;
  }
  WiFiClient client = server.client();
  server.sendContent_P(PSTR(
    "HTTP/1.1 200 OK\r\n"
    "Content-Type: multipart/x-mixed-replace; boundary=frame\r\n\r\n"
  ));
  unsigned long lastMqttKeepaliveMs = 0;
  unsigned long lastTelemetryInStreamMs = 0;
  while (client.connected()) {
    camera_fb_t *fb = esp_camera_fb_get();
    if (!fb) break;
    client.printf("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", (unsigned)fb->len);
    client.write(fb->buf, fb->len);
    client.print("\r\n");
    esp_camera_fb_return(fb);
    if (!client.connected()) break;

    // Service MQTT every ~100 ms so keepalive doesn't time out
    unsigned long now = millis();
    if (now - lastMqttKeepaliveMs > 100) {
      lastMqttKeepaliveMs = now;
      if (mqtt.connected()) mqtt.loop(); else mqttReconnect();
    }
    // Re-publish status every 2 s during streaming so the dashboard's
    // presence sweep (10 s timeout) sees us alive while we stream.
    if (now - lastTelemetryInStreamMs > 2000) {
      lastTelemetryInStreamMs = now;
      if (mqtt.connected()) mqtt.publish(T_STATUS, statusJson().c_str(), true);
    }
  }
}
static void handleCapture() {
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) { server.send(500, "text/plain", "capture failed"); return; }
  server.sendHeader("Content-Type", "image/jpeg");
  server.sendHeader("Content-Length", String(fb->len));
  server.send(200);
  WiFiClient client = server.client();
  client.write(fb->buf, fb->len);
  esp_camera_fb_return(fb);
}
static String statusJson() {
  StaticJsonDocument<192> d;
  d["rssi"] = WiFi.RSSI();
  d["heap"] = (uint32_t)ESP.getFreeHeap();
  d["ip"]   = WiFi.localIP().toString();
  d["uptime_s"] = (uint32_t)(millis() / 1000);
  d["psram"] = psramFound();
  String out; serializeJson(d, out); return out;
}
static void handleStatus() { server.send(200, "application/json", statusJson()); }

// ── MQTT ──────────────────────────────────────────────────────────────────
// mDNS-discovered broker — never trust a baked-in IP; re-query on disconnect.
IPAddress brokerIp;
uint16_t  brokerPort = MQTT_PORT;

static bool discoverBroker() {
  int n = MDNS.queryService("mqtt", "tcp");
  // Prefer a hostname that looks like a real server (not another ESP32 that
  // mistakenly re-advertised itself as a broker). Fallback to the first hit.
  int pick = -1;
  for (int i = 0; i < n; i++) {
    String host = MDNS.hostname(i);
    host.toLowerCase();
    if (host.startsWith("esp32") || host.startsWith("node") || host.startsWith("cam")) {
      Serial.printf("mDNS: skipping bogus broker %s at %s:%u\n",
                    host.c_str(), MDNS.address(i).toString().c_str(), MDNS.port(i));
      continue;
    }
    pick = i;
    break;
  }
  if (pick < 0 && n > 0) pick = 0;   // last-resort: take whatever we got
  if (pick >= 0) {
    brokerIp   = MDNS.address(pick);
    brokerPort = MDNS.port(pick);
    Serial.printf("mDNS: broker %s at %s:%u\n",
                  MDNS.hostname(pick).c_str(), brokerIp.toString().c_str(), brokerPort);
    return true;
  }
  if (strlen(MQTT_HOST) > 0 && brokerIp.fromString(MQTT_HOST)) {
    brokerPort = MQTT_PORT;
    Serial.printf("mDNS failed — fallback %s:%u\n", MQTT_HOST, MQTT_PORT);
    return true;
  }
  return false;
}

static bool mqttReconnect() {
  if (mqtt.connected()) return true;
  if (!discoverBroker()) return false;
  mqtt.setServer(brokerIp, brokerPort);
  mqtt.setKeepAlive(5);                   // detect dead broker in 5s not 15s
  mqtt.setSocketTimeout(5);               // don't hang on half-open sockets
  if (!mqtt.connect(CAM_HOSTNAME, nullptr, nullptr, T_STATUS, 0, true, "offline")) return false;
  mqtt.publish(T_STATUS, statusJson().c_str(), true);
  return true;
}

// ── Setup / loop ──────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\ncam — ESP32-CAM drone camera");

  cameraOk = initCamera();
  if (!cameraOk) {
    // Don't halt. Keep WiFi + MQTT alive so the board is visible in
    // Discovered Devices and we can diagnose the camera issue from the UI.
    Serial.println("camera init FAILED — continuing without camera");
    Serial.println("  likely causes: wrong board selected in Arduino IDE");
    Serial.println("  (must be 'AI Thinker ESP32-CAM'), bad ribbon cable,");
    Serial.println("  or camera module not seated properly");
  }

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(CAM_HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  WiFi.setSleep(false);
  Serial.print("WiFi ");
  while (WiFi.status() != WL_CONNECTED) { delay(300); Serial.print("."); }
  Serial.printf("\nIP=%s\n", WiFi.localIP().toString().c_str());

  if (MDNS.begin(CAM_HOSTNAME)) MDNS.addService("http", "tcp", 80);
  ArduinoOTA.setHostname(CAM_HOSTNAME);
  ArduinoOTA.begin();

  server.on("/stream",  handleStream);
  server.on("/mjpeg",   handleStream);     // alias for the Flask proxy
  server.on("/capture", handleCapture);
  server.on("/status",  handleStatus);
  server.begin();

  mqttReconnect();
}

void loop() {
  ArduinoOTA.handle();
  server.handleClient();
  if (WiFi.status() != WL_CONNECTED) { delay(200); WiFi.reconnect(); return; }
  if (!mqtt.connected()) mqttReconnect(); else mqtt.loop();

  if (millis() - lastTelemetryMs >= 1000) {
    lastTelemetryMs = millis();
    if (mqtt.connected()) mqtt.publish(T_STATUS, statusJson().c_str(), true);
  }
}
