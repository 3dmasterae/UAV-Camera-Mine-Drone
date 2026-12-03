// ============================================================================
// TEST: ESP32-CAM (AI-Thinker) — one-shot capture + diagnostics
// ----------------------------------------------------------------------------
// Purpose: confirm the ESP32-CAM board initializes its OV2640, grabs a single
//          frame, and reports JPEG size, resolution, free heap, and PSRAM.
//          No WiFi, no streaming — that's Phase 2.
//
// Board selection (Arduino IDE):
//   Tools -> Board -> "AI Thinker ESP32-CAM"
//   Partition Scheme: "Huge APP (3MB No OTA/1MB SPIFFS)"
//
// Wiring:
//   ESP32-CAM has NO USB. Use a USB-to-TTL adapter:
//     adapter 5V  -> 5V
//     adapter GND -> GND
//     adapter TX  -> U0R
//     adapter RX  -> U0T
//   To flash: short GPIO 0 to GND, then power-cycle. Release after upload.
//
// Serial: 115200 baud
// ============================================================================

#include "esp_camera.h"

// AI-Thinker ESP32-CAM pinout
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26   // SDA for camera (not the general I2C bus)
#define SIOC_GPIO_NUM     27   // SCL for camera
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  ESP32-CAM test — one-shot capture"));
  Serial.println(F("=============================================="));

  Serial.printf("  PSRAM found: %s\n", psramFound() ? "yes" : "NO (expected on AI-Thinker)");
  Serial.printf("  free heap before init: %u bytes\n", ESP.getFreeHeap());

  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  if (psramFound()) {
    config.frame_size   = FRAMESIZE_VGA;     // 640x480
    config.jpeg_quality = 10;                // lower = higher quality
    config.fb_count     = 2;
  } else {
    config.frame_size   = FRAMESIZE_QVGA;    // 320x240
    config.jpeg_quality = 12;
    config.fb_count     = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("  RESULT: FAIL — camera init error 0x%X\n", err);
    Serial.println(F("  check: AI-Thinker board selected, ribbon seated, 5V power stable"));
    while (true) delay(1000);
  }
  Serial.println(F("  camera init OK"));

  // Discard first frame (OV2640 often returns garbage on the very first grab)
  camera_fb_t *fb = esp_camera_fb_get();
  if (fb) esp_camera_fb_return(fb);

  fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println(F("  RESULT: FAIL — esp_camera_fb_get() returned NULL"));
    while (true) delay(1000);
  }

  Serial.printf("  captured %u bytes, %ux%u, format=%d\n",
                (unsigned)fb->len, fb->width, fb->height, fb->format);
  Serial.printf("  free heap after capture: %u bytes\n", ESP.getFreeHeap());
  esp_camera_fb_return(fb);

  Serial.println(F("  RESULT: PASS"));
}

void loop() {
  delay(1000);
}
