// ============================================================================
// node2 — MINE (ultrasonic in a mock mine prototype)
// ----------------------------------------------------------------------------
// DUMB SENSOR DESIGN: node2 only measures distance and publishes it. ALL
// detection logic — thresholds, hysteresis, debounce, auto-clear — lives on
// the server (see server/mission.py + MINE_DETECT_*_CM in .env). That way
// the operator can retune the detection window at any time without
// reflashing this board.
//
// Payload is {"cm": <float>} at 10 Hz on topic mine/proximity.
//
// The operator UI must NOT present this as "mine reported" — the server
// re-frames it as the drone's own detection.
// ============================================================================

#include <WiFi.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

#include "../include/secrets.h"

#define HCSR04_TRIG     5
#define HCSR04_ECHO     18

#define SAMPLE_HZ       10
#define TELEMETRY_MS    1000

#define T_STATUS         "mine/status"
#define T_PROXIMITY      "mine/proximity"

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

unsigned long lastSampleMs = 0, lastTelemetryMs = 0;

static float readCm() {
  digitalWrite(HCSR04_TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(HCSR04_TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(HCSR04_TRIG, LOW);
  unsigned long us = pulseIn(HCSR04_ECHO, HIGH, 30000UL);
  if (us == 0) return -1.0f;
  return (us * 0.0343f) / 2.0f;
}

// mDNS-discovered broker — re-queried on every disconnect so the ESP32
// never needs a reflash just because the router handed out a new subnet.
IPAddress brokerIp;
uint16_t  brokerPort = MQTT_PORT;

static bool discoverBroker() {
  Serial.println("mDNS: querying _mqtt._tcp.local ...");
  int n = MDNS.queryService("mqtt", "tcp");
  int pick = -1;
  for (int i = 0; i < n; i++) {
    String host = MDNS.hostname(i);
    host.toLowerCase();
    if (host.startsWith("esp32") || host.startsWith("node") || host.startsWith("cam")) {
      Serial.printf("mDNS: skipping bogus broker %s at %s:%u\n",
                    host.c_str(), MDNS.address(i).toString().c_str(), MDNS.port(i));
      continue;
    }
    pick = i; break;
  }
  if (pick < 0 && n > 0) pick = 0;
  if (pick >= 0) {
    brokerIp   = MDNS.address(pick);
    brokerPort = MDNS.port(pick);
    Serial.printf("mDNS: broker %s at %s:%u\n",
                  MDNS.hostname(pick).c_str(), brokerIp.toString().c_str(), brokerPort);
    return true;
  }
  if (strlen(MQTT_HOST) > 0 && brokerIp.fromString(MQTT_HOST)) {
    brokerPort = MQTT_PORT;
    Serial.printf("mDNS failed — fallback to hardcoded %s:%u\n",
                  MQTT_HOST, MQTT_PORT);
    return true;
  }
  Serial.println("mDNS failed and no usable fallback — will retry");
  return false;
}

static bool mqttReconnect() {
  if (mqtt.connected()) return true;
  if (!discoverBroker()) return false;
  mqtt.setServer(brokerIp, brokerPort);
  mqtt.setKeepAlive(5);                   // detect dead broker in 5s not 15s
  mqtt.setSocketTimeout(5);               // don't hang on half-open sockets
  if (!mqtt.connect(NODE2_HOSTNAME, nullptr, nullptr,
                    T_STATUS, 0, true, "offline")) {
    Serial.printf("mqtt connect failed state=%d\n", mqtt.state());
    return false;
  }
  mqtt.publish(T_STATUS, "online", true);
  Serial.println("mqtt connected");
  return true;
}

static void publishProximity(float cm) {
  // Dumb sensor: just publish the raw distance. Server does all thresholding.
  StaticJsonDocument<32> d;
  d["cm"] = cm;
  char buf[32]; size_t n = serializeJson(d, buf);
  mqtt.publish(T_PROXIMITY, (uint8_t*)buf, n, false);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\nnode2 — mine prototype");

  pinMode(HCSR04_TRIG, OUTPUT); digitalWrite(HCSR04_TRIG, LOW);
  pinMode(HCSR04_ECHO, INPUT);

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(NODE2_HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  WiFi.setSleep(false);
  Serial.print("WiFi ");
  while (WiFi.status() != WL_CONNECTED) { delay(300); Serial.print("."); }
  Serial.printf("\nIP=%s\n", WiFi.localIP().toString().c_str());

  // mDNS hostname only — do NOT advertise an "mqtt" service here! This is a
  // CLIENT, not a broker. (Was previously making other boards try to connect
  // to this one thinking it was the broker.)
  MDNS.begin(NODE2_HOSTNAME);
  ArduinoOTA.setHostname(NODE2_HOSTNAME);
  ArduinoOTA.begin();

  mqttReconnect();
}

void loop() {
  ArduinoOTA.handle();
  if (WiFi.status() != WL_CONNECTED) { delay(200); WiFi.reconnect(); return; }
  if (!mqtt.connected()) mqttReconnect();
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastSampleMs >= (1000 / SAMPLE_HZ)) {
    lastSampleMs = now;
    float cm = readCm();
    // Out-of-range echo (no reflection returned within 30 ms) publishes 999 cm
    // so the server sees it as "clearly far away" rather than silence.
    publishProximity(cm < 0 ? 999.0f : cm);
    if ((int)now / 1000 != (int)(now - 100) / 1000) {        // once per second
      Serial.printf("distance: %.1f cm\n", cm < 0 ? 999.0f : cm);
    }
  }

  if (now - lastTelemetryMs >= TELEMETRY_MS) {
    lastTelemetryMs = now;
    StaticJsonDocument<192> d;
    d["rssi"]     = WiFi.RSSI();
    d["heap"]     = (uint32_t)ESP.getFreeHeap();
    d["ip"]       = WiFi.localIP().toString();
    d["uptime_s"] = (uint32_t)(millis() / 1000);
    char buf[192]; size_t n = serializeJson(d, buf);
    mqtt.publish(T_STATUS, (uint8_t*)buf, n, true);
  }
}
