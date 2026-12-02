# Obsidian Precision Lab — Real-Time Current Oscilloscope & Battery Profiler

[![ESP-IDF](https://img.shields.io/badge/ESP--IDF-v5.2%2B-E7352C?logo=espressif&logoColor=white)](https://docs.espressif.com/projects/esp-idf/en/latest/esp32/)
[![MCU](https://img.shields.io/badge/MCU-ESP32--WROOM--32%20%40%20240%20MHz-1E293B?logo=espressif&logoColor=white)](esp32-wroom/main/main.c)
[![Sensor](https://img.shields.io/badge/ADC-TI%20INA228%20(20--Bit)%20%7C%20INA226%20(16--Bit)-CC0000)](esp32-wroom/main/main.c)
[![UART](https://img.shields.io/badge/UART0-921%2C600%20bps%20%E2%80%A2%20CRC--16%2FMODBUS-0284C7)](python_ui/core/serial_worker.py)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%E2%80%A2%20PyQt6-3776AB?logo=python&logoColor=white)](python_ui/requirements.txt)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

**Obsidian Precision Lab** is an open-source, high-speed **Current Oscilloscope, Coulomb Counter, and Battery Lifetime Profiler** built around an **ESP32-WROOM-32** dual-core data acquisition (DAQ) frontend and a **TI INA228 (20-bit) / INA226 (16-bit)** high-side current monitor, paired with a hardware-optimized **PyQt6 + pyqtgraph** desktop instrument.

Designed for embedded, IoT, BLE, LoRa, and Sub-GHz hardware engineers, it captures **microampere deep-sleep baselines** (`1–5 µA`) and **millisecond radio transmit spikes** (`10–300+ mA`) simultaneously in a single continuous sweep, integrates exact time-weighted charge (`nAh` / `µAh` / `mAh`) and energy (`nWh` / `µWh` / `mWh`) in 64-bit floating point, and projects real-world battery life from live streams, dual-cursor duty-cycle windows, or recorded CSV logs.

<p align="center">
  <img src="docs/app.jpg" alt="Obsidian Precision Lab Desktop Oscilloscope & Battery Profiler UI" width="100%"/>
</p>

---

## Table of Contents

1. [System Overview & Verified Capabilities](#1-system-overview--verified-capabilities)
2. [System Architecture](#2-system-architecture)
3. [Hardware Setup & Verified Wiring Guide](#3-hardware-setup--verified-wiring-guide)
4. [Quick Start (Build, Flash & Run)](#4-quick-start-build-flash--run)
5. [Using the System (Complete Operational Guide)](#5-using-the-system-complete-operational-guide)
6. [Binary Protocol & Live Control Commands Reference](#6-binary-protocol--live-control-commands-reference)
7. [Repository Structure](#7-repository-structure)
8. [Troubleshooting](#8-troubleshooting)
9. [Author & Contact](#9-author--contact)
10. [License](#10-license)

---

## 1. System Overview & Verified Capabilities

### Dual-Core ESP32-WROOM-32 DAQ Firmware (`esp32-wroom/`)
- **Automatic Sensor & Address Discovery:** Probes primary address `0x40` on boot and automatically scans `0x40..0x4F` if needed, identifying **TI INA228 (20-bit)** (`0x228x` via `0xFF` / `0x3F`) and **TI INA226 (16-bit)** (`0x226x` via `0xFF`) without recompiling firmware.
- **1 MHz I2C Fast-Mode Plus with Automatic Fallback:** Initializes `I2C_NUM_0` at **1,000,000 Hz (1 MHz)** for maximum throughput and seamlessly falls back to **400,000 Hz (400 kHz)** if bus capacitance or pull-ups cannot sustain Fast-Mode Plus.
- **Zero-Driver-Overhead Sticky Register Polling (`Core 1`):** Pins `daq_acquisition_task` to **Core 1** at `240 MHz`, arms the `VSHUNT` register pointer once, and executes direct low-level `I2C0` hardware FIFO reads (`i2c0_fast_read_sticky`), eliminating ~110 µs of per-sample RTOS driver/mutex overhead and achieving up to **~13.2 kSPS** (`MIN_SAMPLE_PERIOD_US = 74 µs`).
- **Hardware Conversion-Ready Synchronization & Adaptive Batching:** Synchronizes directly to the chip's `CNVRF` / `CVRF` flag when conversion periods are `≥ 250 µs` (preventing duplicate/stale reads in heavy averaging modes) and dynamically scales samples per frame (`1..80`) so UI refresh stays responsive (`≥ ~25 Hz`) even at `AVG 1024x`.
- **Interleaved Auxiliary Telemetry:** Performs a fast triggered `VBUS` (`+ DIETEMP` on INA228) conversion and hardware comparator check (`DIAG_ALRT` / `MASK_ENABLE`) once per packet while immediately restoring continuous shunt conversion.
- **Lock-Free Live Hardware Control (`Core 0`):** Runs `uart_rx_command_task` on **Core 0** to parse newline-terminated ASCII commands (`CFG`, `RANGE`, `ALERT_UV`, `SLEEP`, `RST_CHIP`) over `UART0` and stage updates via C11 atomics without stalling Core 1 sampling.
- **Integrity-Protected 491-Byte Binary Framing:** Streams packed little-endian `daq_frame_t` packets over `UART0` at **921,600 baud** (the maximum zero-aliasing native hardware rate of classic CP2102 bridges), protected by a **16-bit CRC-16/MODBUS** checksum.

### Obsidian Precision Lab Desktop Application (`python_ui/`)
- **Decoupled Multi-Threaded Pipeline:** Separates `SerialDAQWorker` (`QThread` with a 128 KB Windows RX buffer, single-pass `O(N)` frame resynchronizer, and `DTR=False` / `RTS=False` ESP32 auto-reset protection) from the GUI renderer.
- **6-Decade Symmetric Logarithmic (`symlog10`) Vertical Scale:** Switches seamlessly between linear (`LIN`) and NaN-proof symmetric logarithmic (`LOG`) scaling, $y = \text{sign}(I_{\mu\text{A}}) \cdot \log_{10}(1 + |I_{\mu\text{A}}|)$, allowing `2 µA` sleep currents and `15+ mA` TX bursts to be inspected simultaneously without clipping or `NaN` artifacts around `0 µA`.
- **Pre-Allocated 2,000,000-Sample `float64` Ring Buffer:** Stores ~3–5 minutes of full-rate history in fixed NumPy arrays (~48 MB RAM, zero garbage-collection pauses) with instant retrospective rescaling when `R_SHUNT` or `POLARITY` is toggled.
- **Direct-to-Disk Background CSV Streamer:** Streams unlimited multi-hour `(time_s, current_uA, vbus_V, power_mW)` logs directly to disk on a dedicated daemon writer thread with near-zero RAM growth.
- **Interactive DSO Trigger & Dual A/B Calipers:** Supports `▶ PLAY`, `⏸ PAUSE`, and `⚡ SINGLE` capture modes with Rising/Falling edge detection, adjustable `5%–90%` pre-trigger history, draggable trigger threshold, and `O(log N)` dual-cursor integration (`ΔT`, `ΔI`, `I_avg`, `I_peak`, and integrated pulse charge in `nAh` / `µAh`).
- **64-Bit Coulomb/Energy Engine & 3D Battery Runway Profiler:** Computes exact time-weighted $I_{\text{avg}}$, cumulative charge, cumulative energy, minimum `VBUS` droop, Crest Factor, and practical battery lifetime (modeling usable efficiency, ~2%/yr chemical self-discharge, and a 10-year shelf-life ceiling).
- **Built-In Hardware Simulator:** Includes two cycle-accurate 491-byte packet simulators (`INA226` BLE node & `INA228` Sub-GHz IoT profiler) that respond to live `CFG`, `RANGE`, `ALERT_UV`, `SLEEP`, and `RST_CHIP` commands for instant hardware-free evaluation.

---

## 2. System Architecture

```mermaid
flowchart LR
    subgraph PowerPath ["High-Side Sense Circuit"]
        PSU["DC Supply / Battery\n(0 – 85 V)"] -->|"PSU (+)"| INP["Green Terminal (IN+)\nR500 = 0.500 Ω Shunt"]
        INP --> INN["Blue Terminal (IN-)"]
        INN -->|"DUT (+)"| DUT["Device Under Test\n(IoT / BLE / MCU)"]
    end

    subgraph Frontend ["ESP32-WROOM-32 Dual-Core DAQ (240 MHz)"]
        INA["TI INA228 (20-Bit)\nor INA226 (16-Bit)"]
        CORE1["Core 1: daq_acquisition_task\n1 MHz I2C0 Sticky-Ptr Polling\n491-Byte CRC-16 Framing"]
        CORE0["Core 0: uart_rx_command_task\nNon-Blocking ASCII Parser\nAtomic Register Staging"]
        INP -.->|"V_shunt + VBUS"| INA
        INA <-->|"I2C0 (GPIO21/22)\n1 MHz / 400 kHz"| CORE1
        CORE0 -.->|"C11 Atomics"| CORE1
    end

    subgraph Desktop ["Python Desktop App (Obsidian Precision Lab)"]
        WORKER["Thread 1: SerialDAQWorker\n921,600 bps • CRC-16 Validator\nR_shunt + Polarity + 200-pt Tare"]
        RING["RingBufferCoulombEngine\n2,000,000-pt float64 Circular Buffer\nCoulomb / Energy / Droop Math"]
        DISK["DirectDiskCSVStreamer\nAsync Multi-Hour CSV Writer"]
        UI["Thread 2: CurrentScopeWindow\nPeak-Decimated Viewport • Symlog10\n6 KPI Cards • 3D Battery Profiler"]
    end

    CORE1 ==>|"UART0 TX @ 921.6 kbps\n491-Byte Binary Frames"| WORKER
    UI -.->|"UART0 RX @ 921.6 kbps\nCFG / RANGE / ALERT_UV / SLEEP"| CORE0
    WORKER --> RING
    RING --> DISK
    RING --> UI
```

---

## 3. Hardware Setup & Verified Wiring Guide

### Hardware Visual Reference

| INA228 Breakout Module (`R500 = 0.500 Ω`) | Verified 30-Pin ESP32-WROOM-32 Wiring Diagram |
| :---: | :---: |
| <img src="docs/ina228_module.jpg" alt="INA228 Hardware Module with R500 Shunt" width="360"/> | <img src="docs/wiring_diagram.png" alt="ESP32-WROOM-32 to INA228 Verified Wiring Diagram" width="100%"/> |

> **Vector Schematic:** A scalable vector version of the wiring diagram is also available at [`docs/wiring_diagram.svg`](docs/wiring_diagram.svg).

### Logic & Power Connections (`INA228` ↔ `ESP32-WROOM-32 30-Pin DevKit V1`)

Looking at the red INA228 breakout module from the front (screw terminals at top, 4-pin header at bottom), the bottom male header pins read **left to right: `GND` | `SCL` | `SDA` | `VCC`**. All four mating pins sit conveniently on the **right-hand header** of a standard 30-pin `ESP32-WROOM-32 DevKit V1`:

| INA228 Header Pin (Left → Right) | ESP32-WROOM-32 Pin (30-Pin DevKit V1) | Signal Role | Electrical Notes |
| :--- | :--- | :--- | :--- |
| **`1. GND`** | **`GND`** (Right Header, Pin 14) | Ground Reference | Must also tie to Power Supply `(-)` and DUT `GND` (**Common GND**). |
| **`2. SCL`** | **`GPIO 22` (`D22`)** (Right Header, Pin 2) | `I2C_NUM_0` Clock | 1 MHz Fast-Mode Plus (auto-fallback to 400 kHz); internal pull-up enabled. |
| **`3. SDA`** | **`GPIO 21` (`D21`)** (Right Header, Pin 5) | `I2C_NUM_0` Data | Default I2C address `0x40` (`A0=GND`, `A1=GND`); auto-scans `0x40..0x4F`. |
| **`4. VCC`** | **`3V3`** (Right Header, Pin 15) | `3.3 V` Logic Supply | **Connect strictly to `3V3` (`3.3 V`). NEVER connect to `5V` / `VIN`!** |
| **`ALERT`** *(unpopulated pad)* | *Not Connected* | Hardware Alert | **No GPIO wire required** — firmware polls `DIAG_ALRT` (`0x0B`) / `MASK_ENABLE` (`0x06`) over I2C. |

### High-Side Current Sense Connections (`PSU` → `INA228` → `DUT`)

The onboard **`R500` (`0.500 Ω` / `500 mΩ`)** precision shunt resistor sits directly in series between the **Green (`IN+`)** and **Blue (`IN-`)** screw terminal blocks:

| Terminal / Node | Connect To | Description |
| :--- | :--- | :--- |
| **Green Screw Terminal (`IN+`)** | **DC Power Supply / Battery `(+)`** | High-side current input entering the positive side of the `R500` shunt (`0–85 V` common-mode on INA228). |
| **Blue Screw Terminal (`IN-`)** | **Load / Device Under Test (`DUT V+`)** | Negative shunt sense output delivering measured supply current to the target device. |
| **Common Ground (`GND`)** | **`PSU (-)` + `DUT GND` + `ESP32/INA228 GND`** | Shared reference required for accurate `VBUS` bus voltage measurement and common-mode compliance. |

### Measurement Range & Resolution Reference (`R500 = 0.500 Ω` Default)

Firmware converts raw ADC counts to exact integer **shunt nanovolts (`shunt_nv`)**, and the desktop app scales current dynamically via $I_{\mu\text{A}} = \frac{V_{\text{shunt}}\,(\text{nV})}{R_{\text{shunt}}\,(\Omega) \times 1000}$. With the default **`0.5000 Ω` (`R500`)** shunt:

| Sensor & Gain Mode | Full-Scale Shunt Voltage | ADC LSB Step | Current Resolution (`@ 0.500 Ω`) | Max Full-Scale Current (`@ 0.500 Ω`) | UI Clip Alert Threshold |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **INA228 • `RANGE=1` (Hi-Res Default)** | `±40.96 mV` | `78.125 nV` | **`156.25 nA / LSB`** | **`±81.92 mA`** | `±40.80 mV` (`±81.60 mA`) |
| **INA228 • `RANGE=0` (Hi-Peak)** | `±163.84 mV` | `312.50 nV` | **`625.00 nA / LSB`** | **`±327.68 mA`** | `±163.00 mV` (`±326.00 mA`) |
| **INA226 (16-Bit Auto-Detected)** | `±81.92 mV` | `2,500.0 nV` | **`5.00 µA / LSB`** | **`±163.84 mA`** | `±81.50 mV` (`±163.00 mA`) |

> **Using Other Shunt Resistors:** If your breakout uses a different resistor — e.g., `R100` (`0.1000 Ω`, up to `±1.638 A` on INA228 `RANGE=0`) or `R015` (`0.0150 Ω`, up to `±10.92 A`) — simply enter its value in the **`R_SHUNT`** spinbox (`0.0001 Ω – 10,000 Ω`). All live readings and buffered history rescale immediately.

### Critical Hardware Safety & Signal Integrity Notes
1. **3.3 V Logic Only:** ESP32 GPIOs are **not 5 V tolerant**. Because breakout boards pull `SDA` and `SCL` up to `VCC`, powering the module from `5V`/`VIN` exposes `GPIO21` and `GPIO22` to 5 V and risks permanent MCU damage. Always wire `VCC` to **`3V3`**.
2. **Keep I2C Jumpers Short (`≤ 15–20 cm`):** Reliable **1 MHz Fast-Mode Plus** operation benefits from short, direct jumper wires between the ESP32 and INA228. If longer leads introduce bus capacitance, the firmware automatically detects NACKs and falls back cleanly to **400 kHz**.
3. **Floating `VBUS` Noise Floor Suppression:** When `VBUS` is unwired or `< 80 mV`, the engine clamps `VBUS` to `0.000 V` so floating ADC pick-up never corrupts power (`mW`) or energy (`mWh`) integration.

---

## 4. Quick Start (Build, Flash & Run)

### Prerequisites
- **Firmware (`esp32-wroom/`):** [ESP-IDF v5.2 or newer](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/get-started/) (required for the `driver/i2c_master.h` driver and `freertos/idf_additions.h`).
- **Desktop UI (`python_ui/`):** **Python 3.10+** on Windows/Linux/macOS and USB-UART bridge drivers (Silicon Labs `CP210x` or `CH34x`).

### Step 1 — Build & Flash the ESP32-WROOM-32 Firmware

Open an **ESP-IDF 5.x PowerShell / Terminal** environment and run:

```bash
cd esp32-wroom
idf.py set-target esp32
idf.py build
idf.py -p COM13 flash
```

*(Replace `COM13` with your ESP32's serial port, e.g., `/dev/ttyUSB0` on Linux.)*

> **Note on `idf.py monitor`:** Immediately upon boot, `init_uart0_cp2102n()` silences ESP-IDF console logs (`esp_log_level_set("*", ESP_LOG_NONE)`) and switches `UART0` to `921,600 baud` binary frame streaming. Do **not** leave `idf.py monitor` open when connecting the Python desktop app.

### Step 2 — Install & Launch the Desktop Oscilloscope UI

From the repository root:

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r python_ui/requirements.txt
python python_ui/current_scope.py
```

### Step 3 — Try Instantly Without Hardware (Built-In Simulator)

No hardware on your desk yet? Launch `python python_ui/current_scope.py`, open the **`PORT`** dropdown, select either built-in 491-byte hardware simulator, and click **`CONNECT`**:
- `SIM: Sub-GHz IoT Profiler (INA228 • 921.6k)` — 20-bit simulated Sub-GHz/BLE duty cycle (`2.4 µA` deep sleep, `440 µA` periodic sensor polls, `15.1 mA` multi-stage radio TX/RX bursts, realistic battery `VBUS` IR droop, and `26.5 °C` die telemetry).
- `SIM: BLE Sensor Node (INA226 • 921.6k)` — 16-bit simulated BLE sensor profile.

All live hardware controls (`⚡ Spike Hunt`, `🔬 Deep Sleep`, `ADC`, `AVG`, `Gain`, `ALERT`, `Sensor Sleep (2µA)`, and `RST Chip`) are fully interactive in simulator mode.

---

## 5. Using the System (Complete Operational Guide)

The **Obsidian Precision Lab** interface is organized into four instrumentation zones matching physical benchtop equipment:

### Zone 1 — Top Connection, Calibration & CSV Streamer Bar
- **Live Status Pill (Left):** Displays a pulsing radial LED and live hardware telemetry string (e.g., `INA228 20-BIT • I2C 1MHz • 3.2 kSPS`). Color-codes instrument state:
  - **Cyan:** Active hardware or simulator streaming
  - **Sky Blue:** Offline CSV Log Analyzer (`LOG ANALYZER`)
  - **Amber:** Display paused (`PAUSED`), single-shot waiting (`ARMED (SINGLE)`), or `STANDBY (2µA)`
  - **Coral Red:** Shunt ADC full-scale saturation (`CLIP ALERT`)
- **`PORT` / `⟳` / Baud Selector / `CONNECT`:** Scans USB serial ports (prioritizing USB-UART bridges over Bluetooth virtual ports). Default baud rate is **`921.6k`** (`921,600 bps`, matching firmware); `2 Mbps` and `3 Mbps` options are provided for custom high-speed `CP2102N`/`FT232H` firmware builds. Opening a port keeps `DTR=False` and `RTS=False` so the ESP32 never resets on connect.
- **`R_SHUNT` (`0.5000 Ω` default):** Sets physical sense resistance in Ohms (`0.0001 – 10,000 Ω`). Changing `R_SHUNT` proportionally rescales both incoming packets and all 2,000,000 buffered samples on screen.
- **`POLARITY: NORM` / `POLARITY: INV`:** Multiplies current, charge, energy, and buffered waveforms by `-1` instantaneously if `IN+` and `IN-` leads are swapped.
- **`ZERO / TARE`:** Averages the next **200 live samples** to measure static amplifier/board offset and subtracts it from all subsequent readings (displaying `TARE: +X.X µA`).
- **`RESET STATS`:** Resets `I_peak`, `I_avg`, cumulative charge/energy, `Min Droop`, alert latches, and the elapsed session timer without clearing waveform history.
- **`● REC STREAM TO CSV` / `■ STOP REC`:** Starts/stops `DirectDiskCSVStreamer`, flushing timestamped `(time_s, current_uA, vbus_V, power_mW)` rows directly to `stream_rec_YYYYMMDD_HHMMSS.csv` in the working directory with live sample count feedback.
- **`IMPORT` / `EXPORT`:** `EXPORT` writes the chronological in-memory circular buffer (up to 2,000,000 samples with cumulative `µAh` and summary metadata header) to CSV; `IMPORT` loads any recorded CSV log into the offline analyzer and recalculates exact `I_avg` and battery life.

### Zone 2 — Hardware Sensor Mode & Filter Control Strip
Every control in this strip transmits a live ASCII command to Core 0 of the ESP32:
- **`HW PRESET` (`⚡ Spike Hunt` / `🔬 Deep Sleep`):**
  - **`⚡ Spike Hunt` (`CFG:0,0`):** Fastest single-sample ADC conversion (`50 µs` on INA228 / `140 µs` on INA226) with `AVG 1x` for capturing narrow microsecond radio transients at maximum sample rate.
  - **`🔬 Deep Sleep` (`CFG:4,2`):** `540 µs` (INA228) / `1.10 ms` (INA226) conversion with `AVG 16x` on-chip hardware filtering to crush sigma-delta noise during sub-microamp sleep measurements.
- **`ADC` & `AVG` Dropdowns:** Fine-grain manual selection of conversion time index (`0..7`, from `140µs / 50µs` to `8.24ms / 4.12ms`, default `332µs / 150µs`) and on-chip averaging (`AVG 1x` to `AVG 1024x`, default `AVG 4x`).
- **`Gain: ±40.96mV (Hi-Res)` / `Gain: ±163.84mV (Hi-Peak)`:** Toggles INA228 `ADCRANGE` (`RANGE:1` vs `RANGE:0`) on the fly.
- **`ALERT` (`mA`) + `Set Alert` + `HW ALERT` Badge:** Converts the target current threshold into microvolts using the live `R_SHUNT` value and programs the sensor's internal hardware over-current comparator (`SOVL` on INA228 / `SOL` on INA226). Setting `0.00 mA` disables the comparator. When tripped, **`HW ALERT TRIGGERED`** latches in coral red.
- **`Sensor Sleep (2µA)` & `RST Chip`:** Places the INA228/INA226 into `< 2 µA` hardware power-down standby (`SLEEP:1` / `SLEEP:0`) or performs a full register soft-reset and 1 MHz I2C bus re-probe (`RST_CHIP`).

### Zone 3 — Oscilloscope Viewport, Calipers & Soft-Key Strip
- **Interactive Plot & Glassmorphic HUD:** Hover anywhere on the viewport for live `(t, I, TRIG)` crosshair readouts. Drag the dashed amber **`TRIG`** line vertically to adjust the trigger current threshold. Peak callouts (`PEAK: ...`) automatically track the highest visible transient.
- **`TIMEBASE` (`5 ms`, `20 ms`, `100 ms`, `500 ms`, `2 s`, `10 s`, `60 s`):** Locks horizontal window width. Timebases `≤ 2 s` lock onto edge crossings in `▶ PLAY` mode (with auto-roll fallback if untriggered); `10 s` and `60 s` provide smooth rolling trend views.
- **`VERT` (`AUTO`, `LIN` / `LOG`, `Min µA`, `Max µA`):** `AUTO` applies peak-hold hysteresis so periodic pulses never cause vertical scale bounce. Uncheck `AUTO` to unlock manual `Min`/`Max` spinboxes. Click `LIN` to switch into **`LOG` (`symlog10`)** mode.
- **`CURSORS A/B`:** Enables draggable cyan (`CURSOR A`) and violet (`CURSOR B`) vertical calipers. The HUD computes exact window **$\Delta T$**, **$\Delta I$**, time-weighted **$I_{\text{avg}}(A\leftrightarrow B)$**, **$I_{\text{peak}}$**, and integrated **Pulse Charge (`nAh` / `µAh`)** in $O(\log N)$ time.
- **`TRIG` (`▶ PLAY`, `⏸ PAUSE`, `⚡ SINGLE`, `↗ RISING` / `↘ FALLING`, `PRE` `5%–90%`):**
  - When **`⏸ PAUSE`** is active, full mouse X/Y zoom and pan are unlocked inside the plot for deep waveform inspection.
  - **`⚡ SINGLE`** arms the trigger, waits for the next Rising or Falling crossing after arming, records the full post-trigger screen window, places the `T₀` marker, and automatically transitions to `⏸ PAUSE`.

### Zone 4 — Bottom Bento Telemetry Dock & 3D Battery Runway Profiler
1. **`LIVE CURRENT`:** Latest batch current (`µA` / `mA` / `A`), active Tare offset, and `NORM`/`INV` polarity indicator.
2. **`PEAK MAX (I_peak)`:** Maximum captured transient since reset, **Crest Factor** ($I_{\text{peak}} / I_{\text{avg}}$), and `SATURATION / CLIP!` warning.
3. **`TRUE AVERAGE (I_avg)`:** Exact 64-bit time-weighted mean current, $I_{\text{avg}} = \frac{\sum I_k \cdot \Delta t_k}{\sum \Delta t_k}$, plus active `R_shunt`.
4. **`CHARGE & ENERGY`:** Cumulative charge (`nAh` / `µAh` / `mAh`), integrated energy (`nWh` / `µWh` / `mWh` / `Wh`), and `MM:SS` elapsed duration.
5. **`VOLTAGE (VBUS)`:** Live bus voltage (`V`) and **`Min Droop`** ($V_{\min}$) to catch coin-cell IR voltage sag during TX peaks.
6. **`POWER & TEMP`:** Instantaneous load power ($P = I \times V_{\text{BUS}}$), sensor die temperature (`°C`), and UART CRC-16 packet drop rate (`%`).
7. **`BATTERY RUNWAY` Profiler:**
   - **Presets:** `LiPo 5000` (`5000 mAh • 90%`), `LiPo 3000` (`3000 mAh • 90%`), `CR2450` (`620 mAh • 80%`), `CR2032` (`220 mAh • 75%`), and `Custom` (`1 – 500,000 mAh`, `10 – 100%` efficiency).
   - **Realistic Electrochemistry Model:** Computes effective capacity $C_{\text{eff}} = C_{\text{nom}} \times \eta$, adds a nominal `2%/year` chemical self-discharge floor, and caps practical shelf life at `10.0 years` (`87,660 hours`).
   - **Dual-Source Projection:** Projects battery life continuously from session/CSV $I_{\text{avg}}$, and simultaneously displays `│ A↔B: <Runway>` when `CURSORS A/B` bracket a single duty-cycle period.

---

## 6. Binary Protocol & Live Control Commands Reference

### 491-Byte Binary Telemetry Frame (`daq_frame_t`, Little-Endian)

Transmitted from `ESP32 UART0` → `Host PC` at `921,600 baud` (`8N1`):

| Byte Offset | Field | C / Struct Type | Size | Description |
| :--- | :--- | :--- | :--- | :--- |
| `0..1` | `sync[2]` | `uint8_t[2]` | `2 B` | Fixed frame sync magic bytes: `0xAA`, `0x55` |
| `2` | `chip_type` | `uint8_t` | `1 B` | `0x26` = **INA226 (16-Bit)**, `0x28` = **INA228 (20-Bit)** |
| `3` | `status_flags` | `uint8_t` | `1 B` | Bit0=`SENSOR_ACTIVE`, Bit1=`HW_ALERT`, Bit2=`HIGH_PREC_RANGE`, Bit3=`I2C_1MHZ_OK` |
| `4..5` | `vbus_mv` | `uint16_t` (`<H`) | `2 B` | Bus voltage in millivolts (`mV`) |
| `6..7` | `die_temp_c10` | `int16_t` (`<h`) | `2 B` | Die temperature in `0.1 °C` (`265` = `26.5 °C`; `0` on INA226) |
| `8` | `sample_count` | `uint8_t` (`<B`) | `1 B` | Number of valid samples in `samples[]` (`1..80`; unused tail zero-padded) |
| `9..488` | `samples[80]` | `daq_sample_t[80]` | `480 B` | 80 packed 6-byte records (`<Hi`): `uint16_t dt_us`, `int32_t shunt_nv` |
| `489..490` | `crc16` | `uint16_t` (`<H`) | `2 B` | **CRC-16/MODBUS** (`poly 0xA001`, `init 0xFFFF`) over bytes `[0..488]` |

### Live ASCII Hardware Control Commands (`Host PC` → `ESP32 UART0`)

| ASCII Command | Example | Firmware Action & Response (`ACK:` / `ERR:`) |
| :--- | :--- | :--- |
| `CFG:<vshct>,<avg>\n` | `CFG:0,0\n` | Sets conversion time index (`0..7`) & averaging index (`0..7`). Replies `ACK:CFG=<v>,<a>\n`. |
| `RANGE:<0\|1>\n` | `RANGE:1\n` | Sets INA228 PGA gain: `1` = `±40.96 mV` (`78.125 nV/LSB`), `0` = `±163.84 mV` (`312.5 nV/LSB`). Replies `ACK:RANGE=<r>\n` (or `ERR:RANGE_UNSUPPORTED\n` on INA226). |
| `ALERT_UV:<shunt_uv>\n` | `ALERT_UV:10000\n` | Programs hardware over-current comparator (`SOVL` / `SOL`) in `µV` (`0` disables). Replies `ACK:ALERT_UV=<uv>\n`. |
| `SLEEP:<0\|1>\n` | `SLEEP:1\n` | Enters `< 2 µA` hardware power-down (`1`) or resumes continuous shunt mode (`0`). Replies `ACK:SLEEP=<s>\n`. |
| `RST_CHIP\n` | `RST_CHIP\n` | Soft-resets sensor registers, restores defaults, and re-probes I2C. Replies `ACK:RST_CHIP,CHIP=...,ID=...,ADDR=...,CLK=...\n`. |

Asynchronous hardware events emitted by Core 1 include `STATUS:BOOT,...`, `STATUS:I2C_SCAN=...`, `STATUS:SENSOR_CONNECTED,...`, and `STATUS:SENSOR_DISCONNECTED`.

---

## 7. Repository Structure

```text
currnet_oscope_INA228/
├── README.md                           # Main project documentation (this file)
├── LICENSE                             # MIT License
├── docs/
│   ├── app.jpg                         # Obsidian Precision Lab desktop UI screenshot
│   ├── ina228_module.jpg               # Photograph of the R500 (0.500 Ω) INA228 module
│   ├── wiring_diagram.svg              # Scalable vector wiring diagram (30-pin ESP32 ↔ INA228)
│   └── wiring_diagram.png              # High-resolution rendered wiring diagram
├── esp32-wroom/                        # ESP-IDF v5.2+ Dual-Core DAQ Firmware
│   ├── CMakeLists.txt                  # Minimal ESP-IDF project configuration
│   ├── sdkconfig.defaults              # 240 MHz CPU, -O2 perf, 1 kHz RTOS tick, 4 MB flash
│   └── main/
│       ├── CMakeLists.txt              # Component registration
│       └── main.c                      # Core 1 sticky-I2C DAQ + Core 0 ASCII command parser
└── python_ui/                          # PyQt6 + pyqtgraph Desktop Oscilloscope & Profiler
    ├── current_scope.py                # Main application entry point
    ├── requirements.txt                # Python package dependencies
    ├── core/
    │   ├── crc16.py                    # Lookup-table CRC-16/MODBUS & CCITT validator
    │   ├── math_utils.py               # SI formatters, symlog10 transform, Battery Runway math
    │   ├── ring_buffer.py              # 2M-sample float64 ring buffer & DirectDiskCSVStreamer
    │   └── serial_worker.py            # 921.6 kbps DAQ QThread, ASCII TX queue & SIM engine
    ├── ui/
    │   ├── theme.py                    # Obsidian color palette tokens, font resolver & QSS
    │   ├── status_pill.py              # Custom QPainter pulsing status & kSPS capsule
    │   ├── kpi_card.py                 # Bento telemetry KPI cards with accent strips
    │   ├── battery_gauge.py            # Custom QPainter 3D battery cell & Runway profiler
    │   ├── scope_axes.py               # Tabular monospace SI & symlog10 pyqtgraph axes
    │   ├── glass_hud.py                # Floating crosshair & Cursor A/B caliper overlay
    │   └── main_window.py              # Main oscilloscope window, trigger & hardware strip
    └── docs/                           # Deep-dive internal architecture & engineering specs
        ├── 00_AI_AGENT_CONTEXT.md
        ├── 01_ARCHITECTURE_AND_DATAFLOW.md
        ├── 02_BINARY_PROTOCOL_AND_HARDWARE.md
        ├── 03_COULOMB_AND_BATTERY_MATH.md
        └── 04_UI_UX_DESIGN_SYSTEM.md
```

---

## 8. Troubleshooting

- **Connected to COM Port, Status Stays Offline or 0 Samples Arrive:**
  - Verify no other serial terminal (`idf.py monitor`, PuTTY, Arduino IDE) holds the COM port open.
  - Ensure the baud dropdown is set to **`921.6k`** (matching `UART_BAUD_RATE = 921600` in `main.c`).
  - Check status bar messages: if ESP32 reports `STATUS:I2C_SCAN=NONE`, inspect `3V3`, `GND`, `SDA (GPIO21)`, and `SCL (GPIO22)` continuity.
- **Measured Current Reads Negative (`-I`) During Normal Discharge:**
  - Either swap the `IN+` (Green) and `IN-` (Blue) leads across the shunt, or click **`POLARITY: NORM`** in the top bar to switch to **`POLARITY: INV`** (which flips both live and buffered samples instantaneously).
- **Current Amplitude Is Scaled Wrong by 5× or 33×:**
  - Confirm the **`R_SHUNT`** spinbox in the top bar matches the physical resistor code printed on your module (`R500` = `0.5000 Ω`, `R100` = `0.1000 Ω`, `R015` = `0.0150 Ω`).
- **`CLIP ALERT` / `SATURATION / CLIP!` Appears on Radio TX Peaks:**
  - On INA228, uncheck **`Gain: ±40.96mV (Hi-Res)`** to switch into **`Gain: ±163.84mV (Hi-Peak)`** (`±327.68 mA` full-scale with a `0.500 Ω` shunt), or use a lower-value shunt resistor for multi-ampere loads.
- **`VBUS` Reads `0.000 V` While Current Waveform Works Normally:**
  - Verify that the power supply / DUT ground is tied to the ESP32 & INA228 **`GND`** (**Common GND**) and that the module's `VBUS` sense pad/jumper is connected to the high-side supply rail if your breakout separates `VBUS` from `IN+`.

---

## 9. Author & Contact

Designed and maintained by **Alireza Najafi**.

[![Email](https://img.shields.io/badge/Email-a.najafi817%40gmail.com-0EA5E9?style=for-the-badge&logo=gmail&logoColor=white)](mailto:a.najafi817@gmail.com)

- **Author:** Alireza Najafi
- **Email:** [a.najafi817@gmail.com](mailto:a.najafi817@gmail.com)

Contributions, bug reports, hardware verification notes, and pull requests are welcome.

---

## 10. License

Released under the [MIT License](LICENSE) — Copyright © 2026 Alirez_Najafi.
