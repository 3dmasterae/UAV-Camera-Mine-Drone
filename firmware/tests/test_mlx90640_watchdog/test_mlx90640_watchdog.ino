// ============================================================================
// TEST: MLX90640 with ESP32 Task Watchdog Timer around getFrame()
// ----------------------------------------------------------------------------
// The Adafruit MLX90640 library's getFrame() can hang indefinitely on ESP32.
// This test wraps it with a hardware watchdog: if getFrame doesn't return in
// 3 seconds, the ESP32 resets. On the next boot, we try again. Not elegant
// but it proves/disproves whether the sensor is capable of producing data.
//
// Wiring: VIN->3.3V  GND->GND  SDA->GPIO21  SCL->GPIO22
// Serial: 115200 baud
// ============================================================================

#include <Wire.h>
#include <Adafruit_MLX90640.h>
#include "esp_task_wdt.h"

#define SDA_PIN     21
#define SCL_PIN     22
#define WDT_TIMEOUT 5  // seconds — getFrame has 5s before hardware reset

Adafruit_MLX90640 mlx;
float frame[32 * 24];

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println("==================================================");
  Serial.println("  MLX90640 + WATCHDOG TIMER test");
  Serial.println("  (if getFrame hangs > 5 seconds, chip resets)");
  Serial.println("==================================================");

  // Print the reset reason so we can see if we just came out of a WDT reset
  esp_reset_reason_t reason = esp_reset_reason();
  const char* reasons[] = {"UNKNOWN", "POWERON", "EXT", "SW", "PANIC", "INT_WDT",
                           "TASK_WDT", "WDT", "DEEPSLEEP", "BROWNOUT", "SDIO"};
  Serial.printf("  reset_reason: %s\n",
                (reason < sizeof(reasons)/sizeof(reasons[0])) ? reasons[reason] : "?");

  pinMode(SDA_PIN, INPUT_PULLUP);
  pinMode(SCL_PIN, INPUT_PULLUP);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(100000);

  // Scan to prime bus
  Serial.println("  I2C scan:");
  for (uint8_t a = 0x08; a <= 0x77; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("    0x%02X%s\n", a, a == 0x33 ? "  (MLX90640)" : "");
    }
  }

  if (!mlx.begin(0x33, &Wire)) {
    Serial.println("  mlx.begin() FAILED");
    while (1) delay(1000);
  }
  mlx.setMode(MLX90640_CHESS);
  mlx.setResolution(MLX90640_ADC_18BIT);
  mlx.setRefreshRate(MLX90640_4_HZ);
  Serial.println("  mlx.begin() OK");

  // Set up the task watchdog timer — ESP-IDF v5 API
  esp_task_wdt_config_t wdt_config = {
    .timeout_ms = WDT_TIMEOUT * 1000,
    .idle_core_mask = (1 << portNUM_PROCESSORS) - 1,
    .trigger_panic = true,
  };
  esp_task_wdt_init(&wdt_config);
  esp_task_wdt_add(NULL);
  Serial.printf("  watchdog armed: %d s\n", WDT_TIMEOUT);
  Serial.println("");
}

void loop() {
  esp_task_wdt_reset();     // reset watchdog BEFORE the potentially-hanging call

  unsigned long t0 = millis();
  Serial.printf("[t=%lums] calling getFrame()...\n", t0);
  Serial.flush();            // ensure the print lands before a possible hang

  int rc = mlx.getFrame(frame);
  unsigned long dt = millis() - t0;

  esp_task_wdt_reset();

  if (rc != 0) {
    Serial.printf("  getFrame rc=%d after %lu ms\n", rc, dt);
  } else {
    float mn = 1e9f, mx = -1e9f, sum = 0;
    for (int i = 0; i < 768; i++) {
      sum += frame[i];
      if (frame[i] < mn) mn = frame[i];
      if (frame[i] > mx) mx = frame[i];
    }
    Serial.printf("  getFrame OK (%lu ms)  min=%.1f max=%.1f avg=%.1f\n",
                  dt, mn, mx, sum/768.0f);
  }

  delay(200);
}
