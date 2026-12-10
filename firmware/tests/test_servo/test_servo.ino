// ============================================================================
// TEST: Servo on GPIO 13 (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: standalone bench test — the servo cycles through the real
//          gate positions forever, with no PC / Serial input required.
//          Power the board from USB-OTG, a power bank, or any 5 V source
//          and watch the horn move on the breadboard.
//
// Library: "ESP32Servo" (Library Manager, by Kevin Harrington)
//
// Wiring (SG90 / MG90 class):
//   Servo signal  -> GPIO 13
//   Servo VCC     -> 5V EXTERNAL (NOT the ESP32 5V pin — servos pull 500+ mA)
//   Servo GND     -> common ground with ESP32 GND
//
// Cycle (repeats forever):
//   0° -> 30° -> 90° -> 120° -> 180° -> 120° -> 90° -> 30° -> 0°
//   with an 800 ms hold at each position.
//   The two middle ones (30° and 120°) are the real CLOSED and OPEN gate
//   angles the Phase 2 firmware uses — this test proves the servo can
//   reliably reach and hold both.
//
// Serial (optional, only useful when a PC is connected):
//   115200 baud — prints each position it moves to, so you can confirm
//   timing with a Serial Monitor if you want. Not required for operation.
// ============================================================================

#include <ESP32Servo.h>

#define SERVO_PIN      13
#define SERVO_MIN_US   500     // SG90 rough endpoints
#define SERVO_MAX_US   2400

#define HOLD_MS        800     // how long to hold each position

Servo servo;

static const int POSITIONS[] = { 0, 30, 90, 120, 180, 120, 90, 30, 0 };
static const size_t POSITIONS_LEN = sizeof(POSITIONS) / sizeof(int);

void setup() {
  Serial.begin(115200);
  delay(300);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  SERVO auto-cycle test — GPIO 13"));
  Serial.println(F("  0 -> 30 -> 90 -> 120 -> 180 -> 120 -> 90 -> 30 -> 0"));
  Serial.println(F("  (30 = closed gate, 120 = open gate)"));
  Serial.println(F("=============================================="));

  ESP32PWM::allocateTimer(0);
  servo.setPeriodHertz(50);
  servo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);

  // Start at 0° so the first step has somewhere to move from
  servo.write(0);
  delay(500);
}

void loop() {
  for (size_t i = 0; i < POSITIONS_LEN; i++) {
    int angle = POSITIONS[i];
    servo.write(angle);
    Serial.printf("  -> %3d deg\n", angle);
    delay(HOLD_MS);
  }
  // loop() re-enters automatically — the cycle repeats forever
}
