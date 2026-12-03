// ============================================================================
// TEST: HC-SR04 ultrasonic distance (ESP32 DevKit — node1 or node2)
// ----------------------------------------------------------------------------
// Purpose: read distance at 10 Hz. HC-SR04 is a 5V sensor; its ECHO line MUST
//          go through a divider before touching an ESP32 3.3V input.
//
// Wiring:
//   HC-SR04 VCC  -> 5V
//   HC-SR04 GND  -> GND (common with ESP32 GND)
//   HC-SR04 TRIG -> GPIO 5    (3.3V output is fine for TRIG, it's a 5V input)
//   HC-SR04 ECHO -> divider   -> GPIO 18
//
//   ECHO divider (must drop 5V -> ~3.3V):
//       ECHO ---[ 1 kΩ ]---+--- GPIO 18
//                          |
//                       [ 2 kΩ ]
//                          |
//                         GND
//
// Expected:
//   Printed distance in cm at ~10 Hz, in the 2..400 cm range.
//   "out of range" when no echo returns within the pulseIn timeout.
//
// Serial: 115200 baud
// ============================================================================

#define TRIG_PIN  5
#define ECHO_PIN  18

#define SAMPLE_INTERVAL_MS  100            // 10 Hz
#define ECHO_TIMEOUT_US     (long)30000    // 30 ms => ~5 m one-way max

unsigned long lastSampleMs = 0;

static float readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long us = pulseIn(ECHO_PIN, HIGH, ECHO_TIMEOUT_US);
  if (us == 0) return -1.0f;       // timeout / out of range

  // sound in air: ~343 m/s = 0.0343 cm/us, round-trip divide by 2
  return (us * 0.0343f) / 2.0f;
}

void setup() {
  Serial.begin(115200);
  delay(500);

  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  HC-SR04 ultrasonic test"));
  Serial.println(F("  TRIG=GPIO5  ECHO=GPIO18 (via 1k/2k divider)"));
  Serial.println(F("  sample rate: 10 Hz   timeout: 30 ms"));
  Serial.println(F("=============================================="));
  Serial.println(F("  RESULT: PASS if numbers move when you move your hand"));
}

void loop() {
  if (millis() - lastSampleMs < SAMPLE_INTERVAL_MS) return;
  lastSampleMs = millis();

  float cm = readDistanceCm();
  if (cm < 0) {
    Serial.println(F("  distance: -- (out of range / no echo)"));
  } else if (cm < 2.0f || cm > 400.0f) {
    Serial.printf("  distance: %6.1f cm  (outside rated 2..400 range)\n", cm);
  } else {
    Serial.printf("  distance: %6.1f cm\n", cm);
  }
}
