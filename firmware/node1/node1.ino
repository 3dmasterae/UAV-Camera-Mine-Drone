// ============================================================================
// node1 — DRONE controller
// ----------------------------------------------------------------------------
// Owns:
//   * MLX90640 thermal camera (I2C 0x33)  -> drone/thermal/stats
//                                         -> drone/thermal/frame (binary ~4 Hz)
//   * HC-SR04 downward distance            -> drone/altitude (10 Hz)
//   * Servo on GPIO 13 (gate)              -> drone/gate/state  (echoes drone/gate/set)
//   * Relay on GPIO 26 (dust-clearing fan) -> drone/fan/state   (echoes drone/fan/set)
//
// ----------------------------------------------------------------------------
// WIRING
// ----------------------------------------------------------------------------
//
//   Power rails (REQUIRED):
//     * ESP32 USB-5V OR a separate 5V BEC
//     * A common GND rail that ties:
//         - ESP32 GND
//         - 5V external supply GND (servo + fan)
//         - MLX90640 GND
//         - HC-SR04 GND
//       Shared ground is NOT optional — the servo and fan draw enough
//       current to brown out an ESP32 if their returns aren't tied.
//
//   MLX90640 thermal camera  (I2C, addr 0x33, 3.3 V logic)
//     VIN  --- 3.3V        (breakout has a regulator; 5V in is fine, logic is 3.3 V)
//     GND  --- GND
//     SDA  --- GPIO 21
//     SCL  --- GPIO 22
//     (pull-ups usually on the breakout; if not, 4.7k to 3.3 V on SDA + SCL)
//
//   HC-SR04 ultrasonic  (downward distance = drone altitude, 5 V sensor)
//     VCC  --- 5V
//     GND  --- GND
//     TRIG --- GPIO 5                 (3.3 V out is enough for the 5 V TRIG input)
//     ECHO --- 1 kΩ --+-- GPIO 18     (MANDATORY divider — ECHO is 5 V!)
//                     |
//                     +-- 2 kΩ --- GND
//
//   Servo (gate, SG90 / MG90-class)
//     signal --- GPIO 13
//     VCC    --- 5V EXTERNAL supply   (NOT the ESP32 5V pin — servos pull 500+ mA)
//     GND    --- common GND rail
//
//   Relay module  (dust-clearing fan — ACTIVE-LOW on most breakouts)
//     IN   --- GPIO 26
//     VCC  --- 5V (usually from ESP32 5V pin is fine for the coil — relay draws <80 mA)
//     GND  --- common GND rail
//     COM  --- fan +
//     NO   --- 5V external supply +   (pick NO so the fan is OFF at rest)
//     fan - --- 5V external supply -  (which is the common GND rail)
//     -> if the fan runs when you expect it OFF, flip RELAY_ACTIVE_LOW below.
//
//   Avoid as outputs: GPIO 0, 2, 12, 15 (boot straps) and 34..39 (input-only).
//   None of the pins above collide with those.
//
// ----------------------------------------------------------------------------
// Safety:
//   * NO auto-fan rule. Fan runs ONLY on explicit drone/fan/set or local STOP.
//   * Failsafe: if the MQTT or WiFi connection is lost for FAILSAFE_MS,
//     close the gate and turn the fan OFF. Both are re-published on reconnect.
//
// Dependencies (Library Manager):
//   Adafruit MLX90640, ESP32Servo, PubSubClient, ArduinoJson
//
// Secrets:
//   Copy firmware/include/secrets.example.h to firmware/include/secrets.h
//   and fill in your WiFi / broker details. secrets.h is gitignored.
// ============================================================================

#include <WiFi.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <Wire.h>
#include <Adafruit_MLX90640.h>
#include <ESP32Servo.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

#include "../include/secrets.h"

// ── Pinout (see hardware table in README.md) ───────────────────────────────
#define SDA_PIN         21
#define SCL_PIN         22
#define SERVO_PIN       13
#define RELAY_PIN       26
#define HCSR04_TRIG     5
#define HCSR04_ECHO     18
#define RELAY_ACTIVE_LOW  true

// ── Tunables ───────────────────────────────────────────────────────────────
#define MLX_RATE          MLX90640_8_HZ    // 8 Hz is safe at 400 kHz I2C
#define THERMAL_PUB_HZ    4                // downsample what we publish
#define ALT_SAMPLE_HZ     10
#define TELEMETRY_MS      1000
#define FAILSAFE_MS       5000             // lose connection > this -> safe pose
#define GATE_ANGLE_OPEN_DEFAULT   120
#define GATE_ANGLE_CLOSED_DEFAULT 30

// ── Topics ─────────────────────────────────────────────────────────────────
#define T_STATUS         "drone/status"
#define T_TELEMETRY      "drone/telemetry"
#define T_ALTITUDE       "drone/altitude"
#define T_THERMAL_FRAME  "drone/thermal/frame"
#define T_THERMAL_STATS  "drone/thermal/stats"
#define T_FAN_SET        "drone/fan/set"
#define T_FAN_STATE      "drone/fan/state"
#define T_GATE_SET       "drone/gate/set"
#define T_GATE_STATE     "drone/gate/state"

// ── Globals ────────────────────────────────────────────────────────────────
Adafruit_MLX90640 mlx;
float frame[32 * 24];

Servo gateServo;
int gateAngleOpen   = GATE_ANGLE_OPEN_DEFAULT;
int gateAngleClosed = GATE_ANGLE_CLOSED_DEFAULT;
int currentAngle    = GATE_ANGLE_CLOSED_DEFAULT;
bool gateOpen       = false;
bool fanOn          = false;

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

unsigned long lastThermalMs = 0, lastAltMs = 0, lastTelemetryMs = 0, lastMqttOkMs = 0;

// ── Fan helpers ────────────────────────────────────────────────────────────
static void writeFanPin(bool on) {
  digitalWrite(RELAY_PIN, on ? (RELAY_ACTIVE_LOW ? LOW : HIGH)
                             : (RELAY_ACTIVE_LOW ? HIGH : LOW));
}

static void setFan(bool on, const char* reason) {
  fanOn = on;
  writeFanPin(on);
  StaticJsonDocument<96> d;
  d["on"] = on;
  d["reason"] = reason;
  char buf[96];
  size_t n = serializeJson(d, buf);
  mqtt.publish(T_FAN_STATE, (uint8_t*)buf, n, true);  // retained
  Serial.printf("fan=%s (%s)\n", on ? "ON" : "OFF", reason);
}

// ── Gate helpers ───────────────────────────────────────────────────────────
static void writeGate(int angle) {
  angle = constrain(angle, 0, 180);
  gateServo.write(angle);
  currentAngle = angle;
  gateOpen = (angle >= (gateAngleOpen + gateAngleClosed) / 2);
}

static void publishGateState(const char* reason) {
  StaticJsonDocument<128> d;
  d["open"]   = gateOpen;
  d["angle"]  = currentAngle;
  d["reason"] = reason;
  char buf[128];
  size_t n = serializeJson(d, buf);
  mqtt.publish(T_GATE_STATE, (uint8_t*)buf, n, true);
  Serial.printf("gate=%s angle=%d (%s)\n", gateOpen ? "OPEN" : "CLOSED", currentAngle, reason);
}

static void setGate(bool open, const char* reason) {
  writeGate(open ? gateAngleOpen : gateAngleClosed);
  publishGateState(reason);
}

// ── Failsafe ───────────────────────────────────────────────────────────────
static void enterFailsafe() {
  Serial.println("FAILSAFE: closing gate, fan off");
  writeFanPin(false);
  fanOn = false;
  writeGate(gateAngleClosed);
  // Can't publish — connection is gone. On reconnect we re-publish actual state.
}

// ── MQTT ──────────────────────────────────────────────────────────────────
static void mqttCallback(char* topic, byte* payload, unsigned int len) {
  StaticJsonDocument<128> d;
  if (deserializeJson(d, payload, len)) {
    Serial.printf("mqtt: bad JSON on %s\n", topic);
    return;
  }
  if (!strcmp(topic, T_FAN_SET)) {
    setFan(d["on"] | false, "command");
  } else if (!strcmp(topic, T_GATE_SET)) {
    if (d.containsKey("open")) {
      setGate(d["open"] | false, "command");
    } else if (d.containsKey("angle")) {
      writeGate((int)(d["angle"] | 90));
      publishGateState("manual angle");
    }
  }
}

static bool mqttReconnect() {
  if (mqtt.connected()) return true;
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(mqttCallback);
  mqtt.setBufferSize(4096);               // thermal frame = ~3080 B
  if (!mqtt.connect(NODE1_HOSTNAME, nullptr, nullptr,
                    T_STATUS, 0, true, "offline")) {
    Serial.printf("mqtt connect failed, state=%d\n", mqtt.state());
    return false;
  }
  mqtt.publish(T_STATUS, "online", true);
  mqtt.subscribe(T_FAN_SET);
  mqtt.subscribe(T_GATE_SET);
  // Re-announce current fan/gate state on reconnect
  publishGateState("reconnect");
  StaticJsonDocument<48> d; d["on"] = fanOn;
  char buf[48]; size_t n = serializeJson(d, buf);
  mqtt.publish(T_FAN_STATE, (uint8_t*)buf, n, true);
  Serial.println("mqtt connected");
  return true;
}

// ── Sensor reads ──────────────────────────────────────────────────────────
static float readUltrasonicCm() {
  digitalWrite(HCSR04_TRIG, LOW);  delayMicroseconds(2);
  digitalWrite(HCSR04_TRIG, HIGH); delayMicroseconds(10);
  digitalWrite(HCSR04_TRIG, LOW);
  unsigned long us = pulseIn(HCSR04_ECHO, HIGH, 30000UL);
  if (us == 0) return -1.0f;
  return (us * 0.0343f) / 2.0f;
}

static void publishThermal() {
  if (mlx.getFrame(frame) != 0) return;

  // Stats (JSON)
  float mn = 1e9f, mx = -1e9f, sum = 0;
  int mxX = 0, mxY = 0;
  for (int y = 0; y < 24; y++) for (int x = 0; x < 32; x++) {
    float t = frame[y * 32 + x];
    sum += t;
    if (t < mn) mn = t;
    if (t > mx) { mx = t; mxX = x; mxY = y; }
  }
  StaticJsonDocument<192> d;
  d["min"] = mn; d["max"] = mx; d["avg"] = sum / 768.0f;
  d["max_x"] = mxX; d["max_y"] = mxY;
  char statsBuf[192];
  size_t n = serializeJson(d, statsBuf);
  mqtt.publish(T_THERMAL_STATS, (uint8_t*)statsBuf, n, false);

  // Binary frame: 768 x uint16 (°C * 100), little-endian
  static uint16_t pack[768];
  for (int i = 0; i < 768; i++) {
    int v = (int)(frame[i] * 100.0f);
    if (v < 0) v = 0; if (v > 65535) v = 65535;
    pack[i] = (uint16_t)v;
  }
  mqtt.publish(T_THERMAL_FRAME, (uint8_t*)pack, sizeof(pack), false);
}

static void publishAltitude() {
  float cm = readUltrasonicCm();
  if (cm < 0) return;
  StaticJsonDocument<48> d; d["cm"] = cm;
  char buf[48]; size_t n = serializeJson(d, buf);
  mqtt.publish(T_ALTITUDE, (uint8_t*)buf, n, false);
}

static void publishTelemetry() {
  StaticJsonDocument<192> d;
  d["rssi"]     = WiFi.RSSI();
  d["heap"]     = (uint32_t)ESP.getFreeHeap();
  d["ip"]       = WiFi.localIP().toString();
  d["uptime_s"] = (uint32_t)(millis() / 1000);
  char buf[192]; size_t n = serializeJson(d, buf);
  mqtt.publish(T_TELEMETRY, (uint8_t*)buf, n, false);
}

// ── Setup / loop ──────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\nnode1 — drone controller");

  pinMode(RELAY_PIN, OUTPUT); writeFanPin(false);
  pinMode(HCSR04_TRIG, OUTPUT); digitalWrite(HCSR04_TRIG, LOW);
  pinMode(HCSR04_ECHO, INPUT);

  ESP32PWM::allocateTimer(0);
  gateServo.setPeriodHertz(50);
  gateServo.attach(SERVO_PIN, 500, 2400);
  writeGate(gateAngleClosed);

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(400000);
  if (!mlx.begin(0x33, &Wire)) {
    Serial.println("MLX90640 NOT FOUND — halting");
    while (true) delay(1000);
  }
  mlx.setMode(MLX90640_CHESS);
  mlx.setResolution(MLX90640_ADC_18BIT);
  mlx.setRefreshRate(MLX_RATE);

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(NODE1_HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  WiFi.setSleep(false);
  Serial.print("WiFi ");
  while (WiFi.status() != WL_CONNECTED) { delay(300); Serial.print("."); }
  Serial.printf("\nIP=%s\n", WiFi.localIP().toString().c_str());

  if (MDNS.begin(NODE1_HOSTNAME)) MDNS.addService("mqtt", "tcp", 1883);
  ArduinoOTA.setHostname(NODE1_HOSTNAME);
  ArduinoOTA.begin();

  mqttReconnect();
  lastMqttOkMs = millis();
}

void loop() {
  ArduinoOTA.handle();

  if (WiFi.status() != WL_CONNECTED) {
    if (millis() - lastMqttOkMs > FAILSAFE_MS) enterFailsafe();
    delay(200);
    WiFi.reconnect();
    return;
  }
  if (!mqtt.connected()) {
    if (millis() - lastMqttOkMs > FAILSAFE_MS) enterFailsafe();
    mqttReconnect();
  } else {
    lastMqttOkMs = millis();
  }
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastAltMs >= (1000 / ALT_SAMPLE_HZ))  { lastAltMs      = now; publishAltitude(); }
  if (now - lastThermalMs >= (1000 / THERMAL_PUB_HZ)) { lastThermalMs = now; publishThermal(); }
  if (now - lastTelemetryMs >= TELEMETRY_MS)     { lastTelemetryMs = now; publishTelemetry(); }
}
