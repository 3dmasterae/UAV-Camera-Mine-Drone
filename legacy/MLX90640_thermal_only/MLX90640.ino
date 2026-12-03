
#include <WiFi.h>
#include <ESPmDNS.h>
#include <Wire.h>
#include <Adafruit_MLX90640.h>

// =====================================
// WIFI SETTINGS
// =====================================

const char* WIFI_SSID = "iot";
const char* WIFI_PASSWORD = "project1234";

const char* HOSTNAME = "esp32-thermal";

#define TCP_PORT 5000

// =====================================
// SENSOR SETTINGS
// =====================================

#define SDA_PIN 21
#define SCL_PIN 22
#define SENSOR_ADDRESS 0x33
#define PIXELS 768

Adafruit_MLX90640 mlx;

float frame[PIXELS];

// =====================================
// TCP SERVER
// =====================================

WiFiServer server(TCP_PORT);
WiFiClient client;

uint32_t frameNumber = 0;

bool mdnsStarted = false;

// =====================================
// SEND ALL BYTES
// =====================================

bool sendAll(
  WiFiClient& connection,
  const uint8_t* data,
  size_t length
) {
  size_t sent = 0;

  while (sent < length) {

    if (!connection.connected()) {
      return false;
    }

    size_t written = connection.write(
      data + sent,
      length - sent
    );

    if (written == 0) {
      delay(1);
      continue;
    }

    sent += written;
  }

  return true;
}

// =====================================
// SENSOR INITIALIZATION
// =====================================

bool initializeSensor() {

  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(400000);

  Serial.println("Initializing MLX90640...");

  if (!mlx.begin(SENSOR_ADDRESS, &Wire)) {

    Serial.println("MLX90640 NOT FOUND!");

    return false;
  }

  mlx.setMode(MLX90640_CHESS);

  mlx.setResolution(
    MLX90640_ADC_18BIT
  );

  mlx.setRefreshRate(
    MLX90640_2_HZ
  );

  Serial.println("MLX90640 READY!");

  return true;
}

// =====================================
// WIFI INITIALIZATION
// =====================================

bool initializeWiFi() {

  WiFi.mode(WIFI_STA);

  WiFi.setHostname(HOSTNAME);

  WiFi.begin(
    WIFI_SSID,
    WIFI_PASSWORD
  );

  Serial.print("Connecting to WiFi");

  unsigned long start = millis();

  while (WiFi.status() != WL_CONNECTED) {

    delay(500);
    Serial.print(".");

    if (millis() - start > 30000) {

      Serial.println("\nWiFi connection timeout!");

      return false;
    }
  }

  Serial.println("\nWiFi connected!");

  Serial.print("ESP32 IP: ");
  Serial.println(WiFi.localIP());

  // Register local hostname
  if (MDNS.begin(HOSTNAME)) {

    MDNS.addService("thermal", "tcp", TCP_PORT);

    mdnsStarted = true;

    Serial.println("mDNS started!");

    Serial.print("Hostname: http://");
    Serial.print(HOSTNAME);
    Serial.println(".local");

  } else {

    Serial.println("mDNS initialization failed!");
  }

  return true;
}

// =====================================
// SEND ONE THERMAL FRAME
// =====================================

bool sendFrame() {

  if (mlx.getFrame(frame) != 0) {
    Serial.println("Thermal frame read failed!");
    return false;
  }

  // Packet:
  // 4 bytes magic: THRM
  // 4 bytes frame number
  // 3072 bytes temperature values

  uint8_t header[8] = {
    'T', 'H', 'R', 'M',
    (uint8_t)(frameNumber),
    (uint8_t)(frameNumber >> 8),
    (uint8_t)(frameNumber >> 16),
    (uint8_t)(frameNumber >> 24)
  };

  if (!sendAll(
    client,
    header,
    sizeof(header)
  )) {
    return false;
  }

  if (!sendAll(
    client,
    (const uint8_t*)frame,
    sizeof(frame)
  )) {
    return false;
  }

  frameNumber++;

  return true;
}

// =====================================
// SETUP
// =====================================

void setup() {

  Serial.begin(115200);

  delay(1000);

  Serial.println();
  Serial.println("==============================");
  Serial.println("ESP32 MLX90640 THERMAL SERVER");
  Serial.println("==============================");

  if (!initializeSensor()) {

    Serial.println("Check sensor wiring!");

    while (true) {
      delay(1000);
    }
  }

  while (!initializeWiFi()) {

    Serial.println("Retrying WiFi in 3 seconds...");

    delay(3000);
  }

  server.begin();

  Serial.println();
  Serial.println("TCP SERVER STARTED");
  Serial.println("Waiting for Python client...");
}

// =====================================
// MAIN LOOP
// =====================================

void loop() {

  // Reconnect Wi-Fi if disconnected
  if (WiFi.status() != WL_CONNECTED) {

    if (client) {
      client.stop();
    }

    Serial.println("WiFi disconnected. Reconnecting...");

    WiFi.disconnect();

    if (!initializeWiFi()) {
      delay(1000);
      return;
    }
  }

  // Accept a new Python client
  if (!client || !client.connected()) {

    if (client) {
      client.stop();
    }

    WiFiClient newClient = server.available();

    if (newClient) {

      client = newClient;

      client.setNoDelay(true);

      Serial.println("PYTHON CLIENT CONNECTED!");
    }

    delay(5);

    return;
  }

  // Stream thermal frame
  if (!sendFrame()) {

    Serial.println("Client disconnected!");

    client.stop();
  }
}
