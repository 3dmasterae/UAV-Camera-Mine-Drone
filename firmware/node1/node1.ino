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
#define SERVO_PIN       26
#define RELAY_PIN       13
#define HCSR04_TRIG     5
#define HCSR04_ECHO     18
#define RELAY_ACTIVE_LOW  true

// ── Tunables ───────────────────────────────────────────────────────────────
// Lowered from 8 Hz -> 2 Hz after seeing brownout-induced I2C NACK + chip
// reset when the servo and MLX were both active. At 2 Hz the MLX library's
// read cycle is much shorter, reducing the window where a servo current
// spike can corrupt I2C transfers. Hardware fix is still a bigger cap on
// the 5V rail, but this makes the firmware tolerant of a marginal supply.
#define MLX_RATE          MLX90640_2_HZ
// LOWERED RATES — serialize everything and reduce total load so MLX read,
// altitude ping, and MQTT can never collide. Was 2/10/1000.
#define THERMAL_PUB_HZ    1       // 1 Hz (was 2) — one thermal frame per second
#define ALT_SAMPLE_HZ     2       // 2 Hz (was 10) — altitude every 500ms
#define TELEMETRY_MS      2000    // 2s (was 1s) — telemetry every 2s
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
bool  mlxOk = false;      // set true in setup() if the sensor initialized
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
unsigned long lastMlxRetryMs = 0;   // for periodic MLX re-init while offline

// mDNS-discovered broker (re-queried on every disconnect — IP can change
// across networks). Falls back to secrets.h MQTT_HOST only if discovery fails.
IPAddress brokerIp;
uint16_t  brokerPort = MQTT_PORT;
bool      brokerKnown = false;

static bool discoverBroker() {
  Serial.println("mDNS: querying _mqtt._tcp.local ...");
  int n = MDNS.queryService("mqtt", "tcp");
  // Skip bogus "brokers" advertised by other ESP32s on the LAN.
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
    brokerKnown = true;
    Serial.printf("mDNS: broker %s at %s:%u\n",
                  MDNS.hostname(pick).c_str(), brokerIp.toString().c_str(), brokerPort);
    return true;
  }
  if (strlen(MQTT_HOST) > 0 && brokerIp.fromString(MQTT_HOST)) {
    brokerPort = MQTT_PORT;
    brokerKnown = true;
    Serial.printf("mDNS failed — fallback to hardcoded %s:%u\n", MQTT_HOST, MQTT_PORT);
    return true;
  }
  Serial.println("mDNS failed and no usable fallback — will retry");
  return false;
}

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
// Attach servo → move → wait for mechanical settle → DETACH. Detaching stops
// the PWM signal, letting the servo relax (zero holding torque current).
// The gears lock the position mechanically so it doesn't drift.
// This frees ~150-300 mA of baseline current for the MLX90640 to use during
// its ~200 ms getFrame() reads without browning out the ESP32.
static void writeGate(int angle) {
  angle = constrain(angle, 0, 180);
  gateServo.attach(SERVO_PIN, 500, 2400);
  gateServo.write(angle);
  delay(500);                        // let servo reach position
  gateServo.detach();                // stop PWM — zero current draw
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
  // Log every inbound message so we can see what the broker routes to us
  Serial.printf("[RX] %s  ", topic);
  for (unsigned int i = 0; i < len && i < 100; i++) Serial.write(payload[i]);
  Serial.println();

  const bool isFan  = !strcmp(topic, T_FAN_SET);
  const bool isGate = !strcmp(topic, T_GATE_SET);
  if (!isFan && !isGate) return;

  StaticJsonDocument<128> d;
  if (deserializeJson(d, payload, len)) {
    Serial.printf("mqtt: bad JSON on %s\n", topic);
    return;
  }
  if (isFan) {
    setFan(d["on"] | false, "command");
  } else { // isGate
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
  // Re-discover the broker every time we're disconnected — IP may have
  // changed (new router, moved subnet, etc.). Nothing is hardcoded in flash
  // except the WiFi credentials and (optional) a last-resort fallback IP.
  if (!discoverBroker()) return false;
  mqtt.setServer(brokerIp, brokerPort);
  mqtt.setCallback(mqttCallback);
  mqtt.setBufferSize(4096);               // thermal frame = ~3080 B
  // 15s keepalive is the default; 5s was too aggressive and was dropping
  // the connection every time the servo caused a brief WiFi jitter. 15s
  // gives the TCP stack time to retransmit if a packet gets lost.
  mqtt.setKeepAlive(15);
  mqtt.setSocketTimeout(10);
  if (!mqtt.connect(NODE1_HOSTNAME, nullptr, nullptr,
                    T_STATUS, 0, true, "offline")) {
    Serial.printf("mqtt connect failed, state=%d\n", mqtt.state());
    brokerKnown = false;                  // force re-discovery next attempt
    return false;
  }
  mqtt.publish(T_STATUS, "online", true);
  mqtt.subscribe(T_FAN_SET);
  mqtt.subscribe(T_GATE_SET);

  // Re-announce current fan/gate state on reconnect (idempotent — no actual
  // hardware movement, just publishes the current retained state to the
  // broker so a fresh dashboard knows where things are).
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

static uint32_t thermalFrameCount = 0, thermalFailCount = 0;
static void publishThermal() {
  if (!mlxOk) { thermalFailCount++; return; }    // silent — summary will note it

  // IMPORTANT: service MQTT right before the long blocking I2C read so a
  // pending keepalive ACK doesn't get starved out during the ~200ms read.
  mqtt.loop();

  int rc = mlx.getFrame(frame);

  // Service MQTT again right after — eats any backlog built during the read.
  mqtt.loop();

  if (rc != 0) {
    thermalFailCount++;
    Serial.printf("[ISSUE] thermal getFrame failed rc=%d (I2C error)\n", rc);
    return;
  }

  float mn = 1e9f, mx = -1e9f, sum = 0;
  int mxX = 0, mxY = 0;
  for (int y = 0; y < 24; y++) for (int x = 0; x < 32; x++) {
    float t = frame[y * 32 + x];
    sum += t;
    if (t < mn) mn = t;
    if (t > mx) { mx = t; mxX = x; mxY = y; }
  }
  thermalFrameCount++;

  StaticJsonDocument<192> d;
  d["min"] = mn; d["max"] = mx; d["avg"] = sum / 768.0f;
  d["max_x"] = mxX; d["max_y"] = mxY;
  char statsBuf[192];
  size_t n = serializeJson(d, statsBuf);
  if (!mqtt.publish(T_THERMAL_STATS, (uint8_t*)statsBuf, n, false)) {
    Serial.println("[ISSUE] thermal/stats publish REFUSED — PubSubClient buffer too small?");
  }

  // Binary frame: 768 x uint16 (°C * 100), little-endian
  static uint16_t pack[768];
  for (int i = 0; i < 768; i++) {
    int v = (int)(frame[i] * 100.0f);
    if (v < 0) v = 0; if (v > 65535) v = 65535;
    pack[i] = (uint16_t)v;
  }
  if (!mqtt.publish(T_THERMAL_FRAME, (uint8_t*)pack, sizeof(pack), false)) {
    thermalFailCount++;
    Serial.printf("[ISSUE] thermal/frame publish REFUSED (%u bytes — buffer too small?)\n",
                  (unsigned)sizeof(pack));
  }
}

static uint32_t altCount = 0, altFailCount = 0, altBadReadCount = 0;
static void publishAltitude() {
  float cm = readUltrasonicCm();
  if (cm < 0) {
    altBadReadCount++;
    cm = 999.0f;
  }
  StaticJsonDocument<32> d;
  d["cm"] = cm;
  char buf[32]; size_t n = serializeJson(d, buf);
  bool ok = mqtt.publish(T_ALTITUDE, (uint8_t*)buf, n, false);
  altCount++;
  if (!ok) {
    altFailCount++;
    Serial.printf("[ISSUE] altitude publish REFUSED (cm=%.1f)\n", cm);
  }
}

static void publishTelemetry() {
  int rssi = WiFi.RSSI();
  uint32_t heap = (uint32_t)ESP.getFreeHeap();
  uint32_t up = (uint32_t)(millis() / 1000);
  StaticJsonDocument<192> d;
  d["rssi"]     = rssi;
  d["heap"]     = heap;
  d["ip"]       = WiFi.localIP().toString();
  d["uptime_s"] = up;
  char buf[192]; size_t n = serializeJson(d, buf);
  if (!mqtt.publish(T_TELEMETRY, (uint8_t*)buf, n, false)) {
    Serial.println("[ISSUE] telemetry publish REFUSED");
  }

  // ISSUES: low RSSI, low heap
  if (rssi < -80) Serial.printf("[ISSUE] weak WiFi: RSSI=%d dBm (expect >-70)\n", rssi);
  if (heap < 50000) Serial.printf("[ISSUE] low heap: %u B free (expect >100kB)\n", heap);

  // Compact health heartbeat every 10s so you know system is alive.
  static uint32_t tick = 0;
  tick++;
  if (tick % 10 == 0) {   // TELEMETRY_MS is 1000, so this fires every 10s
    Serial.printf("[health] up=%us  rssi=%d  heap=%uKB  wifi=%s  mqtt=%s  mlx=%s  fan=%s  gate=%d°  "
                  "alt=%u (%u fail, %u bad)  thermal=%u (%u fail)\n",
                  up, rssi, heap / 1024,
                  WiFi.isConnected() ? "UP" : "DOWN",
                  mqtt.connected() ? "UP" : "DOWN",
                  mlxOk ? "UP" : "DOWN",
                  fanOn ? "ON" : "OFF", currentAngle,
                  (unsigned)altCount, (unsigned)altFailCount, (unsigned)altBadReadCount,
                  (unsigned)thermalFrameCount, (unsigned)thermalFailCount);
    altCount = altFailCount = altBadReadCount = 0;
    thermalFrameCount = thermalFailCount = 0;
  }
}

// ── Setup / loop ──────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  // Longer delay — gives Serial Monitor time to re-attach after upload so
  // you don't miss the MLX boot check that prints a few lines later.
  delay(2500);
  Serial.println();
  Serial.println("================================================");
  Serial.println(" node1 — drone controller — FIRMWARE BOOT");
  Serial.println("================================================");

  // SAFE STARTUP STATE: fan OFF, gate CLOSED. Both are set BEFORE any WiFi
  // or networking so even if the board is in the middle of a brownout cycle
  // the hardware stays in a known-safe position.
  pinMode(RELAY_PIN, OUTPUT); writeFanPin(false);
  pinMode(HCSR04_TRIG, OUTPUT); digitalWrite(HCSR04_TRIG, LOW);
  pinMode(HCSR04_ECHO, INPUT);

  ESP32PWM::allocateTimer(0);
  gateServo.setPeriodHertz(50);
  // Attach, move to closed position, settle, then DETACH — same pattern as
  // writeGate(). Boot-time servo should not hold torque current after reaching
  // its initial safe position. Gear teeth lock the angle mechanically.
  gateServo.attach(SERVO_PIN, 500, 2400);
  gateServo.write(gateAngleClosed);
  delay(500);
  gateServo.detach();
  currentAngle = gateAngleClosed;
  gateOpen = false;
  fanOn = false;
  Serial.printf("[boot] safe state set: fan=OFF  gate=CLOSED (%d°)  servo=DETACHED\n", gateAngleClosed);

  // ─────────── MLX90640 THERMAL CAMERA — BOOT CHECK ───────────
  Serial.println();
  Serial.println("================================================");
  Serial.println(" MLX90640 THERMAL CAMERA — boot check");
  Serial.println("================================================");
  Serial.printf(" SDA pin: GPIO %d   SCL pin: GPIO %d\n", SDA_PIN, SCL_PIN);
  // ESP32 internal pull-ups — weak (~45 kΩ) backup if the breakout has
  // no external 4.7 kΩ pull-ups.
  pinMode(SDA_PIN, INPUT_PULLUP);
  pinMode(SCL_PIN, INPUT_PULLUP);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(100000);                       // slow + tolerant
  Wire.setTimeout(100);

  // Scan the bus BEFORE trying mlx.begin() so you see what's actually
  // responding, even if the MLX library errors out.
  Serial.println(" Scanning I2C bus 0x08..0x77 ...");
  int found = 0;
  for (uint8_t a = 0x08; a <= 0x77; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("   -> device at 0x%02X%s\n", a, a == 0x33 ? "  (MLX90640 — good!)" : "");
      found++;
    }
  }
  if (found == 0) {
    Serial.println("   NO devices on the I2C bus.");
    Serial.println("   DIAGNOSIS: either the MLX isn't powered, or SDA/SCL/GND");
    Serial.println("   wiring is wrong, or the sensor is damaged (did it get 5V");
    Serial.println("   on a breakout without a regulator?).");
  }
  Serial.println(" Calling mlx.begin(0x33) ...");
  mlxOk = mlx.begin(0x33, &Wire);
  if (mlxOk) {
    mlx.setMode(MLX90640_CHESS);
    mlx.setResolution(MLX90640_ADC_18BIT);
    mlx.setRefreshRate(MLX_RATE);
    Serial.println(" >>> MLX90640 READY — thermal publishing enabled <<<");
  } else {
    Serial.println(" >>> MLX90640 NOT FOUND — will retry every 30s <<<");
    Serial.println(" Checklist:");
    Serial.println("   1. VIN = 3.3V (NOT 5V) unless the breakout has a regulator");
    Serial.println("   2. SDA on GPIO 21, SCL on GPIO 22");
    Serial.println("   3. GND wire solid (loose ground = silent I2C failure)");
    Serial.println("   4. Pull-ups: 4.7 kΩ from SDA->3.3V and SCL->3.3V");
    Serial.println("   5. Address 0x33 shown in scan above means chip is alive");
  }
  Serial.println("================================================");
  Serial.println();

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(NODE1_HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  WiFi.setSleep(false);
  Serial.print("WiFi ");
  while (WiFi.status() != WL_CONNECTED) { delay(300); Serial.print("."); }
  Serial.printf("\nIP=%s\n", WiFi.localIP().toString().c_str());

  // ALSO print the MLX status here so even if you missed the boot banner
  // (Serial Monitor opened late) the result is visible in the captured log.
  Serial.printf("[boot] MLX90640 status: %s\n", mlxOk ? "READY" : "NOT FOUND (see boot banner for details)");

  // mDNS hostname only — do NOT advertise an "mqtt" service here! This is a
  // CLIENT, not a broker. Advertising mqtt._tcp made cam.ino try to connect
  // to node1 as if it were the broker, which obviously fails.
  MDNS.begin(NODE1_HOSTNAME);
  ArduinoOTA.setHostname(NODE1_HOSTNAME);
  ArduinoOTA.begin();

  mqttReconnect();
  lastMqttOkMs = millis();
}

void loop() {
  ArduinoOTA.handle();

  // Log WiFi state transitions (not every tick)
  static bool prevWifi = true;
  bool wifi = (WiFi.status() == WL_CONNECTED);
  if (wifi != prevWifi) {
    Serial.printf("[wifi] state change: %s\n", wifi ? "CONNECTED" : "DISCONNECTED");
    prevWifi = wifi;
  }

  if (!wifi) {
    if (millis() - lastMqttOkMs > FAILSAFE_MS) enterFailsafe();
    delay(200);
    WiFi.reconnect();
    return;
  }

  // Log MQTT state transitions
  static bool prevMqtt = false;
  bool mq = mqtt.connected();
  if (mq != prevMqtt) {
    Serial.printf("[mqtt] state change: %s  (state code=%d)\n",
                  mq ? "CONNECTED" : "DISCONNECTED", mqtt.state());
    prevMqtt = mq;
  }
  if (!mq) {
    if (millis() - lastMqttOkMs > FAILSAFE_MS) enterFailsafe();
    mqttReconnect();
  } else {
    lastMqttOkMs = millis();
  }
  mqtt.loop();

  // SERIALIZED TASK SCHEDULER — only ONE heavy task per loop iteration,
  // with mqtt.loop() between each so keepalive never starves. Priority
  // order: thermal (most expensive, lowest rate) > telemetry > altitude.
  unsigned long now = millis();
  bool didWork = false;

  if (!didWork && now - lastThermalMs >= 1000UL) {
    lastThermalMs = now;
    publishThermal();
    didWork = true;
  }
  mqtt.loop();   // service MQTT after heavy task

  if (!didWork && now - lastTelemetryMs >= TELEMETRY_MS) {
    lastTelemetryMs = now;
    publishTelemetry();
    didWork = true;
  }
  mqtt.loop();

  if (!didWork && now - lastAltMs >= (1000 / ALT_SAMPLE_HZ)) {
    lastAltMs = now;
    publishAltitude();
    didWork = true;
  }
  mqtt.loop();

  // If MLX failed at boot (or the I2C bus went bad after a brownout), retry
  // the init every 30 s. If the sensor comes back, thermal publishing resumes
  // automatically with no reboot required.
  if (!mlxOk && now - lastMlxRetryMs >= 30000UL) {
    lastMlxRetryMs = now;
    Serial.println("[mlx] retrying init — scanning I2C bus first:");
    Wire.end();
    delay(50);
    pinMode(SDA_PIN, INPUT_PULLUP);
    pinMode(SCL_PIN, INPUT_PULLUP);
    Wire.begin(SDA_PIN, SCL_PIN);
    Wire.setClock(100000);
    // Scan 0x08..0x77 so you can see what's actually on the bus right now.
    int found = 0;
    for (uint8_t a = 0x08; a <= 0x77; a++) {
      Wire.beginTransmission(a);
      if (Wire.endTransmission() == 0) {
        Serial.printf("  I2C device at 0x%02X%s\n", a, a == 0x33 ? "  <-- MLX90640" : "");
        found++;
      }
    }
    if (found == 0) {
      Serial.println("  NO I2C devices found — check SDA/SCL wiring, 3.3V, GND, pull-ups");
    }
    if (mlx.begin(0x33, &Wire)) {
      mlx.setMode(MLX90640_CHESS);
      mlx.setResolution(MLX90640_ADC_18BIT);
      mlx.setRefreshRate(MLX_RATE);
      mlxOk = true;
      Serial.println("[mlx] recovered! thermal publishing resumed");
    } else {
      Serial.println("[mlx] still not responding");
    }
  }
}
