// ============================================================================
// TEST: Servo on GPIO 13 (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: confirm the servo moves end-to-end, then accept angles over Serial.
//
// Library: "ESP32Servo" (Library Manager, by Kevin Harrington)
//
// Wiring (SG90 / MG90 class):
//   Servo signal  -> GPIO 13
//   Servo VCC     -> 5V EXTERNAL (NOT the ESP32 5V pin — servos pull 500+ mA)
//   Servo GND     -> common ground with ESP32 GND
//
// Behaviour:
//   On boot: sweep 0 -> 180 -> 0 once (so you can hear/see it's alive)
//   After:   type "90" + Enter into Serial Monitor (115200) to set angle
//            typing "180" or "0" also works; "sweep" repeats the boot sweep
//            clamps to 0..180
//
// Serial: 115200 baud
// ============================================================================

#include <ESP32Servo.h>

#define SERVO_PIN 13
#define SERVO_MIN_US 500     // SG90 rough endpoints
#define SERVO_MAX_US 2400

Servo servo;
String rxBuf;

static void sweepOnce() {
  Serial.println(F("  sweep 0 -> 180"));
  for (int a = 0; a <= 180; a += 5) {
    servo.write(a);
    delay(20);
  }
  Serial.println(F("  sweep 180 -> 0"));
  for (int a = 180; a >= 0; a -= 5) {
    servo.write(a);
    delay(20);
  }
}

static void setAngle(int angle) {
  if (angle < 0)   angle = 0;
  if (angle > 180) angle = 180;
  servo.write(angle);
  Serial.printf("  -> angle %d\n", angle);
}

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  SERVO test — GPIO 13"));
  Serial.println(F("  type an angle 0..180 + Enter, or 'sweep'"));
  Serial.println(F("=============================================="));

  ESP32PWM::allocateTimer(0);
  servo.setPeriodHertz(50);
  servo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);

  sweepOnce();
  servo.write(90);
  Serial.println(F("  RESULT: PASS if the horn moved end-to-end during the sweep"));
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      rxBuf.trim();
      if (rxBuf.length() == 0) continue;
      if (rxBuf.equalsIgnoreCase("sweep")) {
        sweepOnce();
        servo.write(90);
      } else {
        int a = rxBuf.toInt();
        setAngle(a);
      }
      rxBuf = "";
    } else {
      rxBuf += c;
    }
  }
}
