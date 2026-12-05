# Ambient Light Control

A desktop screen-sync ambient lighting control application (similar to MageeLife / Ambilight software).
Built with **Python (FastAPI + WebSockets + mss + numpy)** for the backend capture/render engine and a **dark-mode HTML/CSS/JS** web dashboard for real-time visualization and control.

---

## Features

- **Screen Sync (~30 FPS)** — Captures your selected monitor via `mss`, downscales frames with `numpy`, and maps screen border colours to per-LED zones in real time.
- **Preset Lighting Effects** — Switch between `Screen Sync`, `Solid Color`, `Breathing`, `Rainbow Wave`, and `Fire`.
- **Smooth Colour Processing** — Temporal lerp smoothing (anti-flicker), HSV saturation boost, gamma correction, and brightness scaling.
- **Live Virtual LED Preview** — Dark-mode web dashboard with a real-time glowing monitor frame preview streamed over WebSockets.
- **Hardware Output Targets** — Supports `Virtual Simulator Only`, `WLED (IP/UDP)` using the WLED DRGB protocol, and `Serial Port` output.
- **Persistent Settings** — All UI changes automatically update `config.json`.

---

## Project Structure

```text
├── main.py                    # Entry point (30 FPS capture/render loop + FastAPI server)
├── config.json                # Default & persistent runtime settings
├── requirements.txt           # Python dependencies
├── capture/
│   ├── screen_grabber.py      # Monitor capture (mss) and low-CPU numpy downscaling
│   └── zone_mapper.py         # Splits top/left/right/bottom borders into LED RGB zones
├── engine/
│   ├── color_processor.py     # Temporal lerp smoothing, gamma, saturation, brightness
│   └── scene_effects.py       # Preset modes: solid, breathing, rainbow_wave, fire
├── output/
│   └── hardware_sender.py     # Output drivers: simulator, wled_udp (DRGB), serial
├── server/
│   └── api.py                 # REST endpoints (/api/*) + WebSocket broadcaster (/ws/leds)
├── ui/
│   ├── index.html             # Dark-mode dashboard layout
│   ├── styles.css             # Styling and responsive layout
│   └── app.js                 # WebSocket client, canvas LED renderer, UI bindings
└── tests/
    ├── test_zone_mapper.py    # Unit tests for border zone slicing & RGB ranges
    ├── test_processor.py      # Unit tests for lerp, gamma, saturation, brightness
    └── test_effects_and_api.py # Unit tests for effects, output packing, and API validation
```

---

## Prerequisites

- **Python 3.10+** (tested on Python 3.14)
- **pip** (Python package manager)
- **Modern web browser** (Chrome, Edge, Firefox, etc.)

---

## Installation & Setup

### 1. Clone the repository

```bash
git clone https://github.com/Chirag55555/ambient-light-control.git
cd "Abient Light Project"
```

### 2. Create and activate a virtual environment (recommended)

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

---

## Usage Instructions

### 1. Start the application

Run from a standard desktop terminal (PowerShell, Command Prompt, or Terminal):

```bash
python main.py
```

When ready, the terminal logs:
```text
INFO  ambient.main: Components initialised | mode=screen_sync leds=96 output=simulator
INFO  ambient.main: Ambient Light server running → http://localhost:8000
```

### 2. Open the Dashboard

Open your browser and go to:

**http://localhost:8000**

### 3. Dashboard Controls

1. **Virtual LED Preview (Top Canvas)**
   - Shows a live 16:9 monitor border with glowing LED segments updating in real time over WebSocket (`/ws/leds`).
   - Status chips in the top-right show live FPS, total LED count, active mode, and WebSocket connection state.
2. **Lighting Mode**
   - **Screen Sync**: Mirrors the colours around the edges of your selected monitor.
   - **Solid Color**: Displays a static colour chosen with the **Base Colour** picker.
   - **Breathing**: Pulses the chosen Base Colour smoothly with a sine wave.
   - **Rainbow Wave**: Smooth rolling rainbow around the LED perimeter.
   - **Fire**: 1-D cellular automaton flame animation.
3. **Adjustments (Sliders)**
   - **Brightness** (`0%` – `100%`): Global brightness scale.
   - **Smoothing** (`1%` – `100%`): Temporal lerp factor (lower = smoother transitions, higher = faster reaction).
   - **Saturation** (`0.50×` – `3.00×`): Boosts colour vibrancy in HSV space.
   - **Effect Speed** (`0.1×` – `5.0×`): Controls animation speed for Breathing, Rainbow Wave, and Fire.
4. **Hardware & Output**
   - **Output Target**: Choose `Virtual Simulator Only`, `WLED (UDP)`, or `Serial Port`.
   - **WLED IP Address**: Enter your WLED device IP (default port `21324`, DRGB protocol) when using `WLED (UDP)`.
   - **Serial Port**: Enter your controller port (e.g., `COM3` on Windows or `/dev/ttyUSB0` on Linux) when using `Serial Port`.
   - **Monitor**: Select which connected display to capture in Screen Sync mode.
   - **LED Counts (`Top`, `Bottom`, `Left`, `Right`)**: Set the exact number of LEDs on each edge of your monitor.
   - Click **Apply Hardware Settings** to save and reinitialise the capture/output pipeline.

---

## Configuration (`config.json`)

All settings persist automatically in `config.json`:

| Key | Default | Description |
|-----|---------|-------------|
| `monitor_index` | `1` | 1-based monitor index (`1` = primary monitor) |
| `led_top` | `30` | Number of LEDs along the top edge |
| `led_bottom` | `30` | Number of LEDs along the bottom edge |
| `led_left` | `18` | Number of LEDs along the left edge |
| `led_right` | `18` | Number of LEDs along the right edge |
| `smoothing` | `0.25` | Temporal lerp alpha (`0` = frozen, `1` = instant) |
| `brightness` | `1.0` | Global brightness multiplier |
| `saturation` | `1.3` | HSV saturation multiplier |
| `gamma` | `2.2` | Gamma correction exponent |
| `mode` | `"screen_sync"` | Active mode (`screen_sync`, `solid`, `breathing`, `rainbow_wave`, `fire`) |
| `solid_color` | `[255, 100, 20]` | RGB colour used by `solid` and `breathing` modes |
| `effect_speed` | `1.0` | Speed multiplier for animated presets |
| `output_target` | `"simulator"` | Output driver (`simulator`, `wled_udp`, `serial`) |
| `wled_ip` | `"192.168.1.100"` | Target WLED controller IP address |
| `wled_port` | `21324` | WLED UDP port (DRGB protocol) |
| `serial_port` | `"COM3"` | Serial device port name |
| `serial_baud` | `115200` | Serial baud rate |
| `capture_fps` | `30` | Target capture/render loop FPS |
| `capture_scale` | `0.1` | Screen frame downscale factor (`0.1` = 10% resolution) |

---

## Hardware & LED Ordering Details

### LED Ordering Convention
LEDs are ordered **clockwise starting from the bottom-right corner moving along the bottom edge**, matching standard LED strip wiring:

1. **Bottom**: Right → Left
2. **Left**: Bottom → Top
3. **Top**: Left → Right
4. **Right**: Top → Bottom

```text
          top (L → R)
       ┌───────────────┐
left   │               │ right
(B → T)│               │ (T → B)
       └───────────────┘
         bottom (R → L)
```

### WLED (UDP DRGB)
- Select `WLED (UDP)` in the UI (or set `"output_target": "wled_udp"` in `config.json`).
- Sends standard WLED DRGB packets: `0x02 0xFF` followed by `R, G, B` bytes for every LED to UDP port `21324`.

### Serial Protocol
- Select `Serial Port` in the UI (or set `"output_target": "serial"` in `config.json`).
- Sends framed packets: `0x02` (start) + `2-byte big-endian payload length` + `RGB bytes` + `0x03` (end).

---

## API & WebSocket Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | `GET` | Serves the web dashboard (`ui/index.html`) |
| `/api/config` | `GET` | Returns the current `config.json` |
| `/api/config` | `POST` | Partially updates `config.json` and notifies running components |
| `/api/monitors` | `GET` | Lists detected monitors with dimensions |
| `/api/status` | `GET` | Returns live FPS, total LED count, and active mode |
| `/ws/leds` | `WebSocket` | Streams `{"leds": [[R, G, B], ...], "fps": 30.0}` at ~30 FPS |

---

## Running Unit Tests

Verify zone mapping and colour processing math with `pytest`:

```bash
pytest tests/ -v
```

---

## Troubleshooting

- **`Frame error: Windows graphics function failed: BitBlt` (Windows)**:
  Screen capture via `mss` requires an active desktop session with GDI access. Run `python main.py` from a normal user terminal (not a restricted/headless shell or locked session). Preset modes (`Solid`, `Breathing`, `Rainbow Wave`, `Fire`) continue to work even without screen capture.
- **WebSocket shows `Disconnected`**:
  Make sure `python main.py` is running and no firewall or other service is blocking port `8000`.
- **WLED not lighting up**:
  Verify both your PC and the WLED controller are on the same network, the WLED IP is correct, and WLED's **Sync Interfaces → UDP Port** is set to `21324`.

# ambient-light-control

