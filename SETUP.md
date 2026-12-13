# Setup guide — UAV Camera Mine Drone

Full installation from a fresh machine. Takes ~30 minutes if you have the hardware ready.

---

## 1. Prerequisites

`setup.ps1` **auto-installs** Git, Python 3.12, and Node.js LTS via `winget` (built into Windows 10/11). You only need to install Arduino IDE yourself.

| Tool | Version | Auto-installed? | Why |
|---|---|---|---|
| [Git](https://git-scm.com/) | any recent | ✅ yes | clone the repo |
| [Python](https://www.python.org/downloads/) | **3.11 or 3.12** | ✅ yes | Flask server + MQTT broker |
| [Node.js](https://nodejs.org/) + `pm2` | LTS | ✅ yes | process manager |
| [Arduino IDE 2.x](https://www.arduino.cc/en/software) | latest | ❌ **install this yourself** | flash the three ESP32 boards |

If `winget` isn't available (older Windows / Server), install the auto tools manually from the links above and re-run `setup.ps1`.

Verify after setup runs:
```powershell
python --version      # 3.11.x or 3.12.x
node --version        # v18+ or v20+
pm2 --version         # 5.x+
```

> **If the script says "close this window and open a new PowerShell"** — do that. Newly-installed tools need a fresh shell for Windows to pick up the updated PATH. Then just re-run `.\setup.ps1`.

---

## 2. Clone the repo

```powershell
cd E:\your\projects\dir
git clone git@github.com:3dmasterae/UAV-Camera-Mine-Drone.git
cd UAV-Camera-Mine-Drone
```

(Or `https://github.com/3dmasterae/UAV-Camera-Mine-Drone.git` if you don't have SSH set up.)

---

## 3. Server (Python / Flask)

### 3.1  Create a virtualenv

Must be named `.venv311` (PM2's `ecosystem.config.js` points at this exact path):

```powershell
python -m venv .venv311
.\.venv311\Scripts\activate
python -m pip install --upgrade pip
pip install -r server\requirements.txt
```

### 3.2  Create the `.env` file

```powershell
copy server\.env.example server\.env
notepad server\.env
```

Set at minimum:
```
HTTP_AUTH_USERNAME=admin
HTTP_AUTH_PASSWORD=<pick-a-password>
SIMULATION_MODE=false          # true = fake sensors, no hardware needed
HOST=127.0.0.1
PORT=5001
CAMERA_1_URL=http://192.168.x.x/mjpeg    # fallback only; mDNS auto-discovers
```

> `server/.env` is **git-ignored** — never commit it.

### 3.3  Smoke-test the server (optional, verifies the install)

```powershell
.\.venv311\Scripts\python.exe server\app.py
```
Open http://127.0.0.1:5001 — log in with the credentials above. Kill with **Ctrl+C**.

### 3.4  Run under PM2 (production)

```powershell
pm2 start ecosystem.config.js
pm2 save                       # persist across reboots
pm2 startup                    # follow the printed instructions
```

Useful commands:
```powershell
pm2 logs uav-camera-mine-drone --lines 50
pm2 restart uav-camera-mine-drone
pm2 stop uav-camera-mine-drone
pm2 delete uav-camera-mine-drone
```

---

## 4. Firmware (three ESP32 boards)

### 4.1  Arduino IDE setup

1. **Add the ESP32 board package**
   - File → Preferences → Additional boards manager URLs
   - Add: `https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json`
   - Tools → Board → Boards Manager → search **esp32** → install (use version **3.2.x**).

2. **Install libraries** (Library Manager — `Ctrl+Shift+I`)

   | Library | Used by |
   |---|---|
   | `PubSubClient` by Nick O'Leary | node1, node2, cam |
   | `ArduinoJson` by Benoit Blanchon (v7) | node1, node2 |
   | `ESP32Servo` by Kevin Harrington | node1 |
   | `Adafruit MLX90640` | node1 (thermal — once new chip arrives) |
   | `Adafruit BusIO` (dependency) | auto-installed with MLX90640 |

### 4.2  Create `secrets.h`

```powershell
copy firmware\include\secrets.example.h firmware\include\secrets.h
notepad firmware\include\secrets.h
```

Fill in your WiFi SSID + password. Leave `MQTT_HOST=""` — the firmware discovers the broker via mDNS automatically.

> `firmware/include/secrets.h` is **git-ignored** — never commit it.

### 4.3  Board select + upload

Open each sketch, pick the board, and upload. All three boards use the same flash settings:

| Sketch | Open in Arduino IDE | Board setting |
|---|---|---|
| **node1** (drone controller) | `firmware/node1/node1.ino` | *ESP32 Dev Module* |
| **node2** (mine simulator) | `firmware/node2/node2.ino` | *ESP32 Dev Module* |
| **cam** (ESP32-CAM) | `firmware/cam/cam.ino` | *AI Thinker ESP32-CAM* |

Common Arduino IDE settings for all three:
- Upload Speed: `921600`
- Flash Frequency: `80 MHz`
- Partition Scheme: `Default 4MB with spiffs`
- PSRAM: **Enabled** (critical for ESP32-CAM)

> **ESP32-CAM upload tip:** it has no USB chip. Use an FTDI adapter. GPIO0 → GND during upload, then disconnect GPIO0 and press RESET to run.

---

## 5. Wiring reference

See the inline comments at the top of each `.ino` file for pin assignments. Quick summary:

### node1 (drone controller)
| Peripheral | Pin |
|---|---|
| HC-SR04 altitude — TRIG / ECHO | GPIO 25 / 26 |
| MLX90640 thermal — SDA / SCL | GPIO 21 / 22 + **external 4.7 kΩ pull-ups to 3.3 V** |
| Servo (gate) | GPIO 13 |
| Relay (fan) | GPIO 14 |

### node2 (mine simulator)
| Peripheral | Pin |
|---|---|
| HC-SR04 proximity — TRIG / ECHO | GPIO 25 / 26 |

### cam (ESP32-CAM)
Standard AI-Thinker pinout — no external peripherals.

### Power (very important)
ESP32-CAM + node1 on the same 5 V supply causes brownouts. Use **separate 2 A supplies** with a shared ground, or add a **470 µF electrolytic across each board's VIN**.

---

## 6. Verify end-to-end

1. Start the server: `pm2 start ecosystem.config.js`
2. Open http://127.0.0.1:5001 and log in.
3. Power the three ESP32 boards.
4. Within ~10 seconds the dashboard's **NETWORK** panel should show all three boards as **online** with IPs.
5. Hold something within 50 cm of node2's HC-SR04 — the **MINE DETECTED** banner fires and stays on while the object is there; clears 5 s after you remove it.

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| Board shows `offline` in dashboard | Check WiFi in `secrets.h`; check serial monitor — it logs `[boot]`, `[wifi]`, `[mqtt]` events. |
| Thermal panel is black | Expected right now — MLX90640 chip is pending replacement; code falls back to a colormapped cam frame once re-enabled. |
| Camera stream dies after a few seconds | Power issue — ESP32-CAM is brownout-sensitive; use its own 2 A supply. |
| `No module named amqtt` | You're not in the venv. Re-run `.\.venv311\Scripts\activate` then `pip install -r server\requirements.txt`. |
| `pm2: command not found` | `npm i -g pm2` (may need admin on Windows). |
| mDNS not discovering the broker | Make sure the laptop and ESP32s are on the **same WiFi/VLAN** and no AP isolation. As a fallback, set `MQTT_HOST` in `secrets.h` to the laptop's IP and reflash. |

---

## 8. File map (what lives where)

```
UAV-Camera-Mine-Drone/
├── server/                    Python Flask dashboard + MQTT broker
│   ├── app.py                 Flask routes
│   ├── broker.py              In-process amqtt broker (no Mosquitto needed)
│   ├── mqtt_bus.py            Server-side MQTT client + state snapshot
│   ├── mission.py             Mission state machine (SEARCHING → DETECTED → …)
│   ├── thermal.py             Cam-sourced false-color heat view
│   ├── mdns_advertise.py      Publishes _mqtt._tcp.local for ESP32 auto-discover
│   ├── netscan.py             Network scanner (dashboard)
│   ├── node_logger.py         Per-board message log
│   ├── templates/             index.html + settings.html
│   ├── static/                app.js + style.css
│   ├── requirements.txt
│   └── .env                   (git-ignored — your config)
├── firmware/
│   ├── node1/node1.ino        Drone controller (altitude + servo + relay + thermal)
│   ├── node2/node2.ino        Mine simulator (HC-SR04)
│   ├── cam/cam.ino            ESP32-CAM MJPEG streamer
│   ├── include/
│   │   ├── secrets.example.h  Template
│   │   └── secrets.h          (git-ignored — your WiFi credentials)
│   └── tests/                 Standalone diagnostic sketches
├── ecosystem.config.js        PM2 process definition
└── SETUP.md                   This file
```
