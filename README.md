# UAV Camera Mine Drone

A real-time monitoring dashboard for a UAV-based mine inspection system. Two ESP32-CAM boards stream live MJPEG video; a Flask web server provides the dashboard with sensor data, camera discovery, and manual controls.

## Project Overview

![Overview](./docs/overview.jpg)

**System components:**

| Component | Role |
|---|---|
| 2× ESP32-CAM (AI-Thinker) | MJPEG video stream over Wi-Fi |
| ESP32-S3 controller | UWB distance, ultrasonic sensors, servo, LEDs, buzzer |
| Flask server (Windows / Linux) | Dashboard, API, camera management |
| PM2 | Process manager — keeps the server running |

![Sequence](./docs/seq.jpg)

## Dashboard Features

- Live dual-camera MJPEG streams (direct browser → camera, no proxy bottleneck)
- Auto-reconnect with retry counter — cameras recover automatically after a drop
- Network scanner — scans the local /24 subnet for devices on port 80, shows MAC addresses, one-click camera assignment
- UWB distance chart with trend (CLOSER / STABLE / FARTHER)
- Ultrasonic sensor readings (drone downward + target upward)
- Hardware status panel (ESP32, UWB, sensors, servo, LEDs, Wi-Fi RSSI)
- Manual demo controls — servo enable, demo release, emergency stop
- Event log with type filter
- HTTP Basic Auth on all routes
- Simulation mode — runs without any hardware connected

## Hardware Requirements

- 2× ESP32-CAM (AI-Thinker)
- ESP32-S3 controller board (sensors + servo)
- HC-SR04 ultrasonic sensors ×2
- UWB modules (DWM1000 or similar) ×2
- SG90 servo
- Router with DHCP reservation support (recommended — lock camera IPs by MAC)

## Quick Start

### 1. Flash the camera firmware

Open `embedded/cam/cam.ino` in Arduino IDE.

Copy `embedded/cam/Config_Template.h` → `embedded/cam/Config.h` and set your Wi-Fi credentials:

```c
#define WIFI_SSID  "your-ssid"
#define WIFI_PASS  "your-password"
```

Board settings:
- Board: **AI Thinker ESP32-CAM**
- Flash size: **4MB**
- Partition: **Huge APP (3MB No OTA / 1MB SPIFFS)**
- PSRAM: **OPI PSRAM**

Flash the same firmware to both boards — cameras are identified by IP address, not hostname.

After boot, the Serial Monitor prints the MAC address and assigned IP:
```
MAC address: A0:A3:B3:2A:01:98
Connected! IP: 192.168.8.13
```

Reserve those IPs in your router's DHCP settings so they never change.

### 2. Configure the server

```bash
cd server
cp .env.example .env
```

Edit `.env`:

```env
HTTP_AUTH_USERNAME=admin
HTTP_AUTH_PASSWORD=your-password

CAMERA_1_URL=http://192.168.8.13/mjpeg
CAMERA_2_URL=http://192.168.8.16/mjpeg

CONTROLLER_URL=http://192.168.x.x
SIMULATION_MODE=true   # set false when hardware is connected

HOST=127.0.0.1
PORT=5001
```

### 3. Install Python dependencies

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r server/requirements.txt
```

### 4. Run with PM2

```powershell
pm2 start ecosystem.config.js
pm2 save
pm2 startup
```

Or run directly for development:

```powershell
cd server
python app.py
```

Open `http://127.0.0.1:5001` in your browser.

## Camera Discovery

If you don't know your cameras' IP addresses, use the **Camera Discovery** panel in the dashboard:

1. Click **Scan Network** — scans the local /24 subnet for devices on port 80
2. Results show IP and MAC address
3. Click **→ CAM1** or **→ CAM2** to assign a camera instantly

The new URL is saved to `.env` and persists across server restarts.

## Project Structure

```
├── ecosystem.config.js       PM2 config
├── embedded/
│   ├── cam/
│   │   ├── cam.ino           ESP32-CAM firmware
│   │   ├── CameraPins.h      AI-Thinker pin mapping
│   │   └── Config_Template.h Copy → Config.h and fill credentials
│   └── embedded.ino          ESP32 controller firmware (sensors, servo, UWB)
├── server/
│   ├── app.py                Flask application
│   ├── config.py             Settings loaded from .env
│   ├── hardware.py           ESP32 controller API client
│   ├── static/
│   │   ├── app.js            Dashboard frontend
│   │   └── style.css
│   ├── templates/index.html  Dashboard page
│   ├── .env.example          Configuration template
│   └── requirements.txt
└── docs/
    ├── overview.jpg
    └── seq.jpg
```

## Notes

- `Config.h` and `server/.env` are excluded from the repository — they contain Wi-Fi credentials and passwords. Use `Config_Template.h` and `.env.example` as starting points.
- Port 5000 is blocked on Windows by Hyper-V (PID 4). Use PORT=5001 or higher.
- The ESP32-CAM HTTP server handles one MJPEG connection at a time. The dashboard connects directly from the browser to each camera — no Flask proxy — so both streams are independent.
