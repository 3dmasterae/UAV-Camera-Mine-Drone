// ============================================================================
// TEST: MLX90640 thermal camera (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: confirm the sensor is wired, communicating, and producing plausible
//          temperature readings. Prints per-frame min/max/avg to Serial, and
//          every N frames prints a small ASCII heatmap.
//
// Library: "Adafruit MLX90640" (Library Manager) + Adafruit BusIO
//
// Wiring:
//   VIN -> 3.3V       (NOT 5V — the breakout regulator is fine but logic is 3.3V)
//   GND -> GND
//   SDA -> GPIO 21
//   SCL -> GPIO 22
//
// Expected:
//   "MLX90640 ready at 0x33" at startup
//   Frames at ~4 Hz, min/max/avg in a reasonable range (15-35 °C indoors)
//   If init fails -> runs an I2C scan to help diagnose wiring
//
// Serial: 115200 baud
// ============================================================================

#include <Wire.h>
#include <Adafruit_MLX90640.h>

#define SDA_PIN 21
#define SCL_PIN 22
#define I2C_HZ  400000     // 400 kHz supports up to MLX90640_8_HZ reliably
#define SENSOR_ADDR 0x33

#define HEATMAP_EVERY_N_FRAMES 10
#define HEATMAP_WIDTH          32
#define HEATMAP_HEIGHT         12   // subsample 24 rows -> 12 (every other row)

Adafruit_MLX90640 mlx;
float frame[32 * 24];
uint32_t frameCount = 0;

static void i2cScanOnFailure() {
  Serial.println(F("\n-- running fallback I2C scan --"));
  uint8_t found = 0;
  for (uint8_t addr = 0x08; addr <= 0x77; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      Serial.printf("   seen at 0x%02X\n", addr);
      found++;
    }
  }
  if (found == 0) {
    Serial.println(F("   NO devices on the bus — check wiring and 3.3V power"));
  } else {
    Serial.printf("   %u device(s) seen. Expected MLX90640 at 0x33.\n", found);
  }
}

// Map a temperature to a single ASCII character for the heatmap.
// Lower = cooler, denser = hotter.
static char tempToChar(float t, float lo, float hi) {
  static const char ramp[] = " .:-=+*#%@";       // 10 levels
  if (hi - lo < 0.5f) return ramp[0];
  float x = (t - lo) / (hi - lo);
  if (x < 0) x = 0;
  if (x > 1) x = 1;
  int idx = (int)(x * (sizeof(ramp) - 2));
  return ramp[idx];
}

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  MLX90640 thermal camera — hardware test"));
  Serial.println(F("  SDA=21 SCL=22 @ 400 kHz, addr 0x33"));
  Serial.println(F("=============================================="));

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(I2C_HZ);

  if (!mlx.begin(SENSOR_ADDR, &Wire)) {
    Serial.println(F("  RESULT: FAIL — MLX90640 not responding"));
    i2cScanOnFailure();
    while (true) delay(1000);
  }

  mlx.setMode(MLX90640_CHESS);
  mlx.setResolution(MLX90640_ADC_18BIT);
  mlx.setRefreshRate(MLX90640_8_HZ);  // can drop to _2_HZ if I2C unreliable

  Serial.println(F("  MLX90640 ready at 0x33"));
  Serial.printf ("  heatmap every %d frames\n\n", HEATMAP_EVERY_N_FRAMES);
}

void loop() {
  if (mlx.getFrame(frame) != 0) {
    Serial.println(F("  getFrame() failed — I2C noise or rate too high"));
    delay(100);
    return;
  }
  frameCount++;

  float mn =  1e9f, mx = -1e9f, sum = 0.0f;
  int mxX = 0, mxY = 0;
  for (int y = 0; y < 24; y++) {
    for (int x = 0; x < 32; x++) {
      float t = frame[y * 32 + x];
      sum += t;
      if (t < mn) mn = t;
      if (t > mx) { mx = t; mxX = x; mxY = y; }
    }
  }
  float avg = sum / 768.0f;

  Serial.printf(
    "frame %6lu  min %5.1f  max %5.1f  avg %5.1f  hotpx (%2d,%2d)\n",
    (unsigned long)frameCount, mn, mx, avg, mxX, mxY
  );

  if (frameCount % HEATMAP_EVERY_N_FRAMES == 0) {
    Serial.println(F("  ASCII heatmap (cool  .:-=+*#%@  hot):"));
    for (int y = 0; y < 24; y += 2) {               // subsample rows
      Serial.print(F("    "));
      for (int x = 0; x < 32; x++) {
        Serial.print(tempToChar(frame[y * 32 + x], mn, mx));
      }
      Serial.println();
    }
    Serial.println();
  }
}
