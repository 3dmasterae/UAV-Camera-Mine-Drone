// ============================================================================
// TEST: VL53L0X time-of-flight distance (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: alternative to HC-SR04 if you chose VL53L0X as the distance sensor.
//          Runs continuous ranging at ~10 Hz.
//
// Library: "Adafruit VL53L0X" (Library Manager) + Adafruit BusIO
//
// Wiring:
//   VIN  -> 3.3V       (NOT 5V unless the breakout has a regulator — most do)
//   GND  -> GND
//   SDA  -> GPIO 21
//   SCL  -> GPIO 22
//   XSHUT, GPIO1 -> leave unconnected for this single-sensor test
//
// Expected:
//   Distance printed in mm at ~10 Hz. Range about 30..2000 mm indoors,
//   tops out at ~1.2 m under bright sunlight.
//   "out of range" when the reading exceeds the sensor's confident range.
//
// Serial: 115200 baud
// ============================================================================

#include <Wire.h>
#include <Adafruit_VL53L0X.h>

#define SDA_PIN 21
#define SCL_PIN 22
#define SAMPLE_INTERVAL_MS 100   // 10 Hz

Adafruit_VL53L0X lox;
unsigned long lastSampleMs = 0;

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  VL53L0X time-of-flight test"));
  Serial.println(F("  SDA=21 SCL=22   sample rate: 10 Hz"));
  Serial.println(F("=============================================="));

  Wire.begin(SDA_PIN, SCL_PIN);

  if (!lox.begin()) {
    Serial.println(F("  RESULT: FAIL — VL53L0X not responding at 0x29"));
    Serial.println(F("  check wiring, 3.3V power, and run test_i2c_scan"));
    while (true) delay(1000);
  }

  Serial.println(F("  VL53L0X ready"));
  Serial.println(F("  RESULT: PASS if numbers move when something enters/leaves the beam"));
}

void loop() {
  if (millis() - lastSampleMs < SAMPLE_INTERVAL_MS) return;
  lastSampleMs = millis();

  VL53L0X_RangingMeasurementData_t m;
  lox.rangingTest(&m, false);

  // RangeStatus 0 = valid; 4 = out of range; anything else = bad measurement
  if (m.RangeStatus == 0) {
    Serial.printf("  distance: %4u mm\n", (unsigned)m.RangeMilliMeter);
  } else if (m.RangeStatus == 4) {
    Serial.println(F("  distance: -- (out of range)"));
  } else {
    Serial.printf("  distance: -- (bad reading, status=%u)\n", (unsigned)m.RangeStatus);
  }
}
