# Phase 1 — standalone test sketches

Each sketch tests one component in isolation (no WiFi, no MQTT). Flash one at a
time, open Serial Monitor at **115200 baud**, read the header the sketch prints,
and watch for `RESULT: PASS` / `RESULT: FAIL`.

## Which sketch for which board

| Sketch               | Board            | Hardware under test              |
|----------------------|------------------|----------------------------------|
| `test_i2c_scan`      | node1 (ESP32)    | I²C bus wiring (SDA/SCL pull-ups) |
| `test_mlx90640`      | node1 (ESP32)    | MLX90640 thermal camera (I²C 0x33) |
| `test_vl53l0x`       | node1 (ESP32)    | VL53L0X time-of-flight (I²C 0x29) — only if you chose this sensor type |
| `test_servo`         | node1 (ESP32)    | Servo on GPIO 13                 |
| `test_relay_fan`     | node1 (ESP32)    | Relay/fan on GPIO 26             |
| `test_hcsr04`        | node1 **or** node2 | HC-SR04 on TRIG=5 / ECHO=18 (via divider) |
| `test_cam`           | cam (ESP32-CAM)  | OV2640 camera init + one capture |

## How to flash (Arduino IDE)

1. Install the **ESP32 board support** (Boards Manager → "esp32" by Espressif).
2. Open the `<sketch_name>.ino` file in Arduino IDE 2.x.
3. Tools → Board:
   - node1 / node2: **ESP32 Dev Module**
   - cam: **AI Thinker ESP32-CAM** (set partition scheme to "Huge APP")
4. Tools → Port: the serial port the board is on.
5. Install the libraries each sketch calls out at the top (Library Manager).
6. Upload, then open Serial Monitor at **115200 baud**.

## Required libraries

Install once from the Arduino Library Manager:
- `Adafruit MLX90640` (pulls in `Adafruit BusIO`) — for `test_mlx90640`
- `Adafruit VL53L0X` — for `test_vl53l0x`
- `ESP32Servo` by Kevin Harrington — for `test_servo`

The ESP32-CAM, HC-SR04, relay, and I²C-scanner sketches use only the built-in
`esp_camera.h` / `Wire.h` — no extra libraries.

## Common wiring gotchas

- **HC-SR04 ECHO is 5V** — always run it through a 1 kΩ / 2 kΩ divider to a
  3.3V-tolerant GPIO. Connecting ECHO straight to a 3.3V pin damages the pin
  over time.
- **Relay modules are usually active-LOW** (writing `LOW` turns the fan on).
  `test_relay_fan.ino` exposes this as `RELAY_ACTIVE_LOW` — flip it if the fan
  runs when you expect it off.
- **Servo 5V must be external**, not from the ESP32's 5V rail. Even an SG90
  pulls enough starting current to brown out the ESP32 and reset it.
- **MLX90640 and VL53L0X are 3.3V-logic I²C devices** — supplying VIN from 5V
  is OK on breakouts that have an onboard regulator, but logic lines are still
  3.3V. Don't add external pull-ups to 5V.
- **Avoid GPIOs 0, 2, 12, 15** (ESP32 boot straps) and **34–39** (input-only)
  for outputs. The pin choices in these sketches already respect this.

## After Phase 1 passes

Report which sketches went green on real hardware. Then I'll ask about the
MQTT architecture decision (unified MQTT vs. MQTT + raw TCP for thermal) and
start Phase 2 — the networked firmware under `firmware/node1`, `firmware/node2`,
`firmware/cam`.
