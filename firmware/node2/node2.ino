// ============================================================================
// node2 — MINE (ultrasonic in a mock mine prototype)
// ----------------------------------------------------------------------------
// Publishes mine/proximity at 10 Hz with hysteresis on the overhead flag so
// edge jitter doesn't cause false trigger/release in the server-side detector.
//
//   overhead = true   when distance < OVERHEAD_ON_CM  for OVERHEAD_STREAK readings
//   overhead = false  when distance > OVERHEAD_OFF_CM for OVERHEAD_STREAK readings
//
// The operator UI must NOT present this as "mine reported" — the server
// re-frames it as the drone's own detection. See docs/CONTENT framing.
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

#define OVERHEAD_ON_CM     60     // closer than this = overhead
#define OVERHEAD_OFF_CM    80     // farther than this = clear  (hysteresis gap)
#define OVERHEAD_STREAK    3      // consecutive readings required

#define T_STATUS         "mine/status"
#define T_PROXIMITY      "mine/proximity"

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

unsigned long lastSampleMs = 0, lastTelemetryMs = 0;
bool overhead = false;
int onStreak = 0, offStreak = 0;

static float readCm() {
  digitalWrite(HCSR04_TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(HCSR04_TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(HCSR04_TRIG, LOW);
  unsigned long us = pulseIn(HCSR04_ECHO, HIGH, 30000UL);
  if (us == 0) return -1.0f;
  return (us * 0.0343f) / 2.0f;
}

static bool mqttReconnect() {
  if (mqtt.connected()) return true;
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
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
  StaticJsonDocument<64> d;
  d["cm"]       = cm;
  d["overhead"] = overhead;
  char buf[64]; size_t n = serializeJson(d, buf);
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

  if (MDNS.begin(NODE2_HOSTNAME)) MDNS.addService("mqtt", "tcp", 1883);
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
    if (cm < 0) {
      // Out of range -> not overhead
      onStreak = 0; offStreak++;
      if (overhead && offStreak >= OVERHEAD_STREAK) { overhead = false; }
      publishProximity(999.0f);
    } else {
      if (cm < OVERHEAD_ON_CM) { onStreak++; offStreak = 0;
        if (!overhead && onStreak >= OVERHEAD_STREAK) { overhead = true;  Serial.println("overhead=true"); }
      } else if (cm > OVERHEAD_OFF_CM) { offStreak++; onStreak = 0;
        if (overhead && offStreak >= OVERHEAD_STREAK) { overhead = false; Serial.println("overhead=false"); }
      } else { onStreak = 0; offStreak = 0; }   // dead band — no change
      publishProximity(cm);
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
