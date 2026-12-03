// ============================================================================
// TEST: I2C bus scanner (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: list every I2C device currently responding on the bus. Use this
//          before test_mlx90640 / test_vl53l0x to confirm wiring is right.
//
// Wiring (ESP32 DevKit default I2C):
//   SDA -> GPIO 21
//   SCL -> GPIO 22
//   plus 3.3V + GND to every I2C device, and pull-ups (most breakouts have them)
//
// Expected output when MLX90640 is wired:    one device at 0x33
// Expected output when VL53L0X is wired:     one device at 0x29
// Nothing responding -> bad wiring, missing pull-ups, or sensor not powered.
//
// Serial: 115200 baud
// ============================================================================

#include <Wire.h>

#define SDA_PIN 21
#define SCL_PIN 22
#define I2C_HZ  100000  // slow for scanning; real sketches use 400 kHz+

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  I2C BUS SCANNER"));
  Serial.println(F("  SDA=GPIO21  SCL=GPIO22  @ 100 kHz"));
  Serial.println(F("=============================================="));

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(I2C_HZ);
}

void loop() {
  Serial.println(F("\nScanning 0x08..0x77..."));

  uint8_t found = 0;
  for (uint8_t addr = 0x08; addr <= 0x77; addr++) {
    Wire.beginTransmission(addr);
    uint8_t err = Wire.endTransmission();
    if (err == 0) {
      Serial.printf("  FOUND  0x%02X", addr);
      if      (addr == 0x33) Serial.print(F("   (likely MLX90640)"));
      else if (addr == 0x29) Serial.print(F("   (likely VL53L0X / VL53L1X)"));
      else if (addr == 0x68) Serial.print(F("   (likely MPU-6050 / DS3231)"));
      else if (addr == 0x3C) Serial.print(F("   (likely SSD1306 OLED)"));
      Serial.println();
      found++;
    } else if (err == 4) {
      Serial.printf("  ERROR  0x%02X  (unknown bus error)\n", addr);
    }
  }

  if (found == 0) {
    Serial.println(F("  -> no devices found. Check SDA/SCL wiring, 3.3V, pull-ups."));
    Serial.println(F("  -> RESULT: FAIL"));
  } else {
    Serial.printf("  -> %u device(s) found\n", found);
    Serial.println(F("  -> RESULT: PASS"));
  }

  delay(5000);
}
