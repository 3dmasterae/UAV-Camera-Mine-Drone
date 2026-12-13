// ============================================================================
// TEST: MLX90640 with the SparkFun library (as a cross-check vs. Adafruit)
// ----------------------------------------------------------------------------
// If this works but the Adafruit version hangs on getFrame(), the sensor is
// fine and the issue is the Adafruit library's polling behavior on ESP32.
//
// Install the library first:
//   Arduino IDE → Tools → Manage Libraries → search "SparkFun MLX90640"
//   Install "SparkFun_MLX90640_Arduino_Example" by SparkFun Electronics
//
// Wiring: same as Adafruit test
//   VIN -> 3.3V   GND -> GND   SDA -> GPIO 21   SCL -> GPIO 22
//
// Serial: 115200 baud
// ============================================================================

#include <Wire.h>
#include "MLX90640_API.h"
#include "MLX90640_I2C_Driver.h"

#define SDA_PIN     21
#define SCL_PIN     22
#define I2C_HZ      400000
#define MLX_ADDR    0x33

static float mlx90640To[768];
static paramsMLX90640 mlx90640;
static uint32_t frameCount = 0;

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println();
  Serial.println("================================================");
  Serial.println("  MLX90640 — SparkFun library test");
  Serial.println("================================================");

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(I2C_HZ);

  // Verify sensor is on bus
  Wire.beginTransmission(MLX_ADDR);
  if (Wire.endTransmission() != 0) {
    Serial.println("  FAIL: sensor not detected at 0x33");
    while (1) delay(1000);
  }
  Serial.println("  sensor detected at 0x33");

  // Read sensor calibration from internal EEPROM (832 words)
  Serial.println("  dumping EEPROM (832 words)...");
  uint16_t eeMLX90640[832];
  int ee = MLX90640_DumpEE(MLX_ADDR, eeMLX90640);
  if (ee != 0) {
    Serial.printf("  FAIL: EEPROM dump rc=%d\n", ee);
    while (1) delay(1000);
  }
  Serial.println("  EEPROM dumped OK");

  // Extract calibration parameters
  int status = MLX90640_ExtractParameters(eeMLX90640, &mlx90640);
  if (status != 0) {
    Serial.printf("  FAIL: ExtractParameters rc=%d\n", status);
    while (1) delay(1000);
  }
  Serial.println("  calibration extracted OK");

  // Set refresh rate to 4 Hz (rates: 0=0.5Hz, 1=1Hz, 2=2Hz, 3=4Hz, 4=8Hz)
  MLX90640_SetRefreshRate(MLX_ADDR, 0x03);
  MLX90640_SetChessMode(MLX_ADDR);

  Serial.println("  MLX90640 READY — starting frame loop\n");
}

void loop() {
  unsigned long t0 = millis();
  Serial.printf("[t=%lums] GetFrameData...\n", t0);

  uint16_t mlx90640Frame[834];
  int status = MLX90640_GetFrameData(MLX_ADDR, mlx90640Frame);
  unsigned long dt1 = millis() - t0;

  if (status < 0) {
    Serial.printf("  GetFrameData FAIL rc=%d after %lu ms\n", status, dt1);
    delay(500);
    return;
  }
  Serial.printf("  GetFrameData OK (took %lu ms)\n", dt1);

  // Process raw data into temperatures
  float vdd = MLX90640_GetVdd(mlx90640Frame, &mlx90640);
  float Ta = MLX90640_GetTa(mlx90640Frame, &mlx90640);
  float tr = Ta - 8.0f;        // reflected temperature offset
  float emissivity = 0.95f;
  MLX90640_CalculateTo(mlx90640Frame, &mlx90640, emissivity, tr, mlx90640To);

  // Stats
  float mn = 1e9f, mx = -1e9f, sum = 0;
  for (int i = 0; i < 768; i++) {
    sum += mlx90640To[i];
    if (mlx90640To[i] < mn) mn = mlx90640To[i];
    if (mlx90640To[i] > mx) mx = mlx90640To[i];
  }
  frameCount++;
  unsigned long dt2 = millis() - t0;
  Serial.printf("  frame %u  min=%.1f  max=%.1f  avg=%.1f   vdd=%.2f  Ta=%.1f   total=%lu ms\n",
                (unsigned)frameCount, mn, mx, sum/768.0f, vdd, Ta, dt2);
}
