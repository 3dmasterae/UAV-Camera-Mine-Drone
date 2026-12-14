# UAV Demining Drone — prototype

A three-board prototype of a demining drone with an operator dashboard.

## Install on a new machine — one command

```powershell
git clone git@github.com:3dmasterae/UAV-Camera-Mine-Drone.git
cd UAV-Camera-Mine-Drone
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1` **auto-installs** Git, Python 3.11, Node.js LTS via `winget` if they're missing, then creates `.venv311`, installs `server/requirements.txt`, drops `server/.env` + `firmware/include/secrets.h` from templates, installs `pm2`, and starts the server under pm2 on http://127.0.0.1:5001. The only thing you still install by hand is **Arduino IDE 2.x** (to flash the ESP32 boards).

**After it runs** the server is already up at http://127.0.0.1:5001 (login `admin` / `changeme`; change it in `server/.env` any time). To flash the boards, put your WiFi name and password in `firmware/include/secrets.h`, then upload the three sketches from Arduino IDE.

Full walkthrough with prerequisite installers, Arduino library list, wiring, and troubleshooting: **[SETUP.md](SETUP.md)**.

---

- **node1 (ESP32)** — the drone controller: MLX90640 thermal camera, HC-SR04 downward distance (altitude), SG90 servo (neutralizer gate), 5 V relay (dust-clearing fan).
- **cam (ESP32-CAM)** — the drone's visible camera (MJPEG over HTTP).
- **node2 (ESP32)** — a mock mine with an HC-SR04 that reports when the drone is overhead.
- **server (Flask)** — operator dashboard, mission state machine, in-process amqtt broker (no Docker), snapshot/log, WebSocket push to the UI.

## Framing discipline

The operator never sees node2 presented as "the mine reported X." The server consumes node2's data silently and re-frames every detection as the drone's own finding (`⚠ MINE DETECTED BELOW DRONE`). The raw mine-sim data is kept only in the collapsed Engineering panel of the dashboard.

## Hardware wiring

| Function                | Board | Pin(s)                        | Notes                                               |
|-------------------------|-------|-------------------------------|-----------------------------------------------------|
| MLX90640 thermal (I²C)  | node1 | SDA 21, SCL 22                | 3.3 V, addr 0x33, I²C at 400 kHz, refresh 8 Hz      |
| HC-SR04 (altitude)      | node1 | TRIG 5, ECHO 18 via 1k/2k div | ECHO is 5 V — divider is mandatory                  |
| Servo (gate)            | node1 | signal 13                     | **5 V EXTERNAL** power, common ground with ESP32    |
| Relay / dust-fan        | node1 | IN 26                         | module usually ACTIVE-LOW — see `RELAY_ACTIVE_LOW`  |
| ESP32-CAM (OV2640)      | cam   | AI-Thinker pinout             | Huge-APP partition; no USB (TTL adapter + GPIO0)    |
| HC-SR04 (mine-sim)      | node2 | TRIG 5, ECHO 18 via 1k/2k div | same divider rule                                   |

Avoid GPIOs 0, 2, 12, 15 (boot straps) and 34–39 (input-only) for outputs.

## Repository layout

```
UAV-Camera-Mine-Drone/
├── firmware/
│   ├── tests/                    Phase 1 — standalone test sketches, flash one at a time
│   ├── node1/node1.ino           Phase 2 — drone controller
│   ├── node2/node2.ino           Phase 2 — mine prototype
│   ├── cam/cam.ino               Phase 2 — ESP32-CAM
│   └── include/secrets.example.h copy to secrets.h, gitignored
├── server/                       Flask dashboard + MQTT bus + mission engine
│   ├── app.py config.py hardware.py mission.py mqtt_bus.py thermal.py
│   ├── static/{app.js, style.css}
│   └── templates/{index.html, settings.html}
├── infra/
│   ├── docker-compose.yml        Mosquitto 2.0 on 1883 + 9001
│   └── mosquitto/config/mosquitto.conf
├── tools/
│   └── mqtt_simulator/scenario.py   fakes all three boards for UI demos
├── tests/                        Python debug scripts (Playwright)
└── legacy/                       old thermal-only firmware, kept as a fallback
```

## Phase 1 — bench-test the hardware first

Before flashing the Phase 2 firmware, verify each sensor/actuator with the standalone sketches under `firmware/tests/`. See `firmware/tests/README.md` for the sketch-to-board mapping and library list. **Report back which tests pass before flashing node1/node2/cam** — the networked firmware assumes the wiring is correct.

## Phase 2 — flash the networked firmware

1. `cp firmware/include/secrets.example.h firmware/include/secrets.h` and fill in your WiFi + broker host.
2. In Arduino IDE 2.x install: **Adafruit MLX90640**, **ESP32Servo**, **PubSubClient**, **ArduinoJson**. The cam sketch also needs the standard **esp32** board support package.
3. For each board select Tools → Board (`ESP32 Dev Module` for node1/node2, `AI Thinker ESP32-CAM` + partition `Huge APP` for cam), Tools → Port, Upload.
4. After the first flash, subsequent updates go over the air (`ArduinoOTA`) — select `node1-drone.local` / `node2-mine.local` / `cam-drone.local` in the IDE's Network Ports.

## Phase 3 — run the server

The MQTT broker now runs **in-process** inside the Flask server (amqtt, pure Python — no Docker, no Mosquitto). Nothing else to start.

```powershell
# Preferred — under pm2 (auto-restarts, survives reboot)
pm2 start ecosystem.config.js
pm2 save

# Or run it directly for debugging
.\.venv311\Scripts\python.exe server\app.py
```

Open http://127.0.0.1:5001 — log in with the credentials you set in `server/.env`.

To run with no hardware at all, set `SIMULATION_MODE=true` in `server/.env`.

## MQTT topic reference

Canonical (new) topics; the server also accepts the legacy `lab/*` aliases from Phase 1-era firmware.

| Topic                       | Direction | Payload                                 |
|-----------------------------|-----------|-----------------------------------------|
| `drone/status`              | pub       | `online` / `offline` (retained, LWT)    |
| `drone/telemetry`           | pub       | `{rssi, heap, ip, uptime_s}` (1 Hz)     |
| `drone/altitude`            | pub       | `{cm}` (10 Hz)                          |
| `drone/thermal/frame`       | pub       | binary: 768 × uint16 (°C × 100), LE     |
| `drone/thermal/stats`       | pub       | `{min, max, avg, max_x, max_y}`         |
| `drone/fan/set`             | sub       | `{on: bool}`                            |
| `drone/fan/state`           | pub       | `{on: bool}` (retained)                 |
| `drone/gate/set`            | sub       | `{open: bool}` or `{angle: 0-180}`      |
| `drone/gate/state`          | pub       | `{open: bool, angle: int}` (retained)   |
| `cam/status`                | pub       | `{rssi, heap, ip, uptime_s, psram}`     |
| `mine/status`               | pub       | `online` / `offline` (retained, LWT)    |
| `mine/proximity`            | pub       | `{cm, overhead: bool}` (10 Hz)          |
| `mission/state`             | pub       | `{state: SEARCHING..NEUTRALIZED}` (retained) |
| `mission/event`             | pub       | `{ts, kind, state, note, alt_cm, thermal_max, snapshot}` |

**Safety rules in the firmware:**
- node1 has no auto-fan rule. The fan runs only on explicit `drone/fan/set`.
- If node1 loses WiFi or MQTT for more than 5 s, it closes the gate and turns the fan off, then re-publishes the actual state on reconnect.

## Demo script — step-by-step presentation story

1. **Boot the demo.** `docker compose up -d` then `python tools/mqtt_simulator/scenario.py` in one terminal and `python server/app.py` in another. Open http://127.0.0.1:5001 in a browser.
2. **Point at the top bar.** The green dots show DRONE, CAMERA, and MINE-SIM are online. The badge reads `▶ SEARCHING`.
3. **Narrate the search.** "The drone is scanning at ~60 cm altitude. The altitude gauge on the right stays in the green safe band. The thermal panel shows the ambient floor temperature."
4. **~20 s in, detection fires.** The badge turns red (`⚠ MINE DETECTED`), a red banner appears with "MINE DETECTED BELOW DRONE — altitude 42 cm," the alert beeps, and the camera border starts pulsing red. Say: "The drone has detected a mine directly below. The operator decides what to do."
5. **Click "Clear dust."** Badge turns orange, the fan countdown begins (5 s), the mission log captures the state change and the fan on/off events.
6. **Click "Release neutralizer."** A confirmation dialog appears. Approve it. Badge turns yellow (`⚙ NEUTRALIZING`), the gate opens for 2 s, then closes, and the badge turns green (`✓ NEUTRALIZED`).
7. **Click "Reset mission."** State returns to SEARCHING, fan off, gate closed. The simulator replays the scenario.
8. **Open the ⚙ Settings page** to show the tunables (safe altitude range, clear-dust / gate-open durations, detection debounce).
9. **Open Engineering** at the bottom of the dashboard to show the operator-hidden raw mine-sim data, per-board diagnostics, MQTT message log, and manual-servo override.
10. **Hit STOP ALL** at any point — the fan goes off and the gate closes immediately, regardless of state.

## Troubleshooting

- **Brownout reset on node1 when the servo moves.** The servo must be powered from an external 5 V supply, not the ESP32 5 V rail. Share grounds.
- **MLX90640 not responding.** Run `firmware/tests/test_i2c_scan` first — if 0x33 doesn't appear, check SDA/SCL wiring and that VIN is on a rail that provides 3.3 V to the sensor side.
- **Fan runs when I expect it off.** Flip `RELAY_ACTIVE_LOW` in `firmware/node1/node1.ino` (and in `firmware/tests/test_relay_fan.ino`) to `false`.
- **HC-SR04 reads 0 / out of range.** Confirm the 1 kΩ / 2 kΩ divider on ECHO — a raw 5 V on the ESP32 input will give flaky readings for a while before damaging the pin.
- **Dashboard says CAMERA offline.** The Flask proxy pulls the ESP32-CAM MJPEG from the URL configured on the Settings page — update `CAMERA_1_URL` in `server/.env` to the cam's IP.
- **`/stream/cam2` 500s.** That's the MLX90640 raw-TCP legacy path (`server/thermal.py`) that discovers a thermal ESP32 via mDNS `_thermal._tcp.local.`. When node1 is publishing thermal over MQTT this path is unused; you can safely ignore the warning.

## Credentials

HTTP basic auth is set in `server/.env` via `HTTP_AUTH_USERNAME` / `HTTP_AUTH_PASSWORD`. The `.env.example` ships with `admin` / `changeme` — **change the password before exposing beyond localhost.** `server/.env` is git-ignored and never leaves your machine.
