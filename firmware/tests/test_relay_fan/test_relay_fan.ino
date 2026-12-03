// ============================================================================
// TEST: 5V fan via relay module on GPIO 26 (ESP32 DevKit — node1)
// ----------------------------------------------------------------------------
// Purpose: confirm the relay switches, and that your polarity constant matches
//          your physical module. Many cheap relay boards are ACTIVE-LOW:
//          writing LOW energizes the coil and closes the contact.
//
// Wiring:
//   Relay IN   -> GPIO 26
//   Relay VCC  -> 5V external (NOT the ESP32 5V pin for the relay coil)
//   Relay GND  -> common ground with ESP32 GND
//   Fan +      -> 5V external
//   Fan -      -> relay COM (common)
//   NO or NC   -> GND external                       (use NO for "off at rest")
//
// How to check your polarity:
//   If the fan is OFF when RELAY_ACTIVE_LOW=true and setFan(false) is called,
//   you have the right setting. If it's inverted, flip the constant below.
//
// Behaviour:
//   Boot: toggle every 3s
//   Serial: "on" / "off" / "auto" (resumes 3s toggle)
//           prints the actual GPIO level after each change
//
// Serial: 115200 baud
// ============================================================================

#define RELAY_PIN          26
#define RELAY_ACTIVE_LOW   true    // <-- flip to false if your module is active-HIGH
#define TOGGLE_MS          3000

bool autoMode = true;
bool fanOn    = false;
unsigned long lastToggleMs = 0;
String rxBuf;

static void writeFan(bool on) {
  int level = on ? (RELAY_ACTIVE_LOW ? LOW : HIGH)
                 : (RELAY_ACTIVE_LOW ? HIGH : LOW);
  digitalWrite(RELAY_PIN, level);
  int readback = digitalRead(RELAY_PIN);
  Serial.printf("  fan=%s   wrote %s   pin reads %s   (active-%s)\n",
                on ? "ON " : "OFF",
                level == HIGH ? "HIGH" : "LOW ",
                readback == HIGH ? "HIGH" : "LOW ",
                RELAY_ACTIVE_LOW ? "LOW" : "HIGH");
}

void setup() {
  Serial.begin(115200);
  delay(500);

  Serial.println();
  Serial.println(F("=============================================="));
  Serial.println(F("  RELAY / FAN test — GPIO 26"));
  Serial.printf (F("  RELAY_ACTIVE_LOW = %s\n"), RELAY_ACTIVE_LOW ? "true" : "false");
  Serial.println(F("  commands: on | off | auto"));
  Serial.println(F("=============================================="));

  pinMode(RELAY_PIN, OUTPUT);
  writeFan(false);
  Serial.println(F("  RESULT: PASS if the fan audibly starts/stops with each toggle"));
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      rxBuf.trim();
      if (rxBuf.equalsIgnoreCase("on"))   { autoMode = false; fanOn = true;  writeFan(true);  }
      else if (rxBuf.equalsIgnoreCase("off")) { autoMode = false; fanOn = false; writeFan(false); }
      else if (rxBuf.equalsIgnoreCase("auto")) { autoMode = true; Serial.println(F("  auto mode on")); }
      else if (rxBuf.length() > 0) Serial.printf("  unknown: '%s'\n", rxBuf.c_str());
      rxBuf = "";
    } else {
      rxBuf += c;
    }
  }

  if (autoMode && millis() - lastToggleMs >= TOGGLE_MS) {
    lastToggleMs = millis();
    fanOn = !fanOn;
    writeFan(fanOn);
  }
}
