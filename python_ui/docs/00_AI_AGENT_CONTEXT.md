# 00 — AI Agent Context & Project Handoff Guide

> **Purpose of this Document:** This file is the primary entry point for any AI Coding Agent or software engineer maintaining, debugging, or extending **Obsidian Precision Lab — Real-Time Current Oscilloscope & Battery Profiler**. Read this file first before modifying any code.

---

## 1. Project Overview

This desktop application is a high-throughput **Current Oscilloscope, Coulomb/Energy Counter, and Battery Lifetime Profiler** built using **Python 3.10+**, **PyQt6**, **pyqtgraph**, **pyserial**, and **NumPy**.

It interfaces with an **ESP32-WROOM-32 + TI INA228 (20-bit) / INA226 (16-bit)** dual-core current-sense DAQ frontend over `UART0` at **921,600 baud (`921.6 kbps`)** (with optional `2 Mbps` / `3 Mbps` host selection for high-speed USB-UART bridges), allowing embedded engineers to simultaneously inspect:
- **Ultra-low sleep currents** (`1–5 µA`)
- **Microsecond/millisecond radio wake-up bursts** (`10–300+ mA` BLE / LoRa / Sub-GHz TX spikes)
- **Continuous 64-bit Coulomb charge (`nAh` / `µAh` / `mAh`) & Energy (`nWh` / `µWh` / `mWh`) consumption**
- **Bus Voltage (`VBUS`), Minimum Voltage Droop (`V_min`), Power (`µW` / `mW`), and Die Temperature (`°C`)**
- **Estimated Battery Lifetime** across standard and custom battery chemistries (`LiPo 5000`, `LiPo 3000`, `CR2450`, `CR2032`, `Custom`), from live streams, dual-cursor `A↔B` windows, or imported CSV logs.

---

## 2. Directory & Module Map

```text
currnet_oscope_INA228/
├── esp32-wroom/
│   ├── CMakeLists.txt              # ESP-IDF v5.2+ project configuration
│   ├── sdkconfig.defaults          # 240 MHz CPU, -O2 perf, 1 kHz FreeRTOS tick, 4 MB flash
│   └── main/main.c                 # Core 1 sticky-I2C0 DAQ (1 MHz / 400 kHz) + Core 0 ASCII parser
└── python_ui/
    ├── current_scope.py            # Main executable entrypoint (launches CurrentScopeWindow)
    ├── requirements.txt            # Pip dependencies (PyQt6, pyqtgraph, pyserial, numpy)
    ├── core/                       # Backend DAQ, Ring Buffer, Direct CSV Streamer, CRC-16 & Math
    │   ├── __init__.py             # Exports core classes and functions
    │   ├── crc16.py                # Precomputed 256-entry lookup-table CRC-16 (Modbus & CCITT)
    │   ├── math_utils.py           # SI auto-scaling formatters, symlog10 transform, Battery Runway math
    │   ├── ring_buffer.py          # 2,000,000-sample float64 ring buffer + DirectDiskCSVStreamer
    │   └── serial_worker.py        # QThread 921.6 kbps 491-byte reader, ASCII TX queue & SIM engine
    ├── ui/                         # Frontend "Obsidian Precision Lab" Custom Widgets & Viewport
    │   ├── __init__.py             # Exports UI classes
    │   ├── theme.py                # Color palette tokens, font resolver, and complete custom QSS
    │   ├── status_pill.py          # Custom QPainter pulsing radial-glow LED status capsule
    │   ├── kpi_card.py             # Custom QPainter Bento KPI cards (6 live telemetry cards)
    │   ├── battery_gauge.py        # Custom QPainter 3D battery cell visual + Runway profiler & presets
    │   ├── scope_axes.py           # Custom pyqtgraph Y/X axes for tabular monospace SI & Symlog10 ticks
    │   ├── glass_hud.py            # Translucent floating crosshair & Dual Cursor A/B caliper overlay
    │   └── main_window.py          # Main oscilloscope window, live hardware strip, and trigger engine
    └── docs/                       # Engineering & AI Context Documentation
        ├── 00_AI_AGENT_CONTEXT.md            # (This file) Master AI handoff & architectural invariants
        ├── 01_ARCHITECTURE_AND_DATAFLOW.md   # Dual-thread concurrency, ring buffer & render pipeline
        ├── 02_BINARY_PROTOCOL_AND_HARDWARE.md # 491-byte binary frame spec, CRC-16, I2C & ASCII commands
        ├── 03_COULOMB_AND_BATTERY_MATH.md    # Float64 Coulomb/Energy math & electrochemistry runway model
        └── 04_UI_UX_DESIGN_SYSTEM.md         # "Obsidian Precision Lab" palette, typography & QPainter specs
```

---

## 3. Critical Architectural Invariants (DO NOT BREAK)

When modifying this codebase, you **must** preserve the following engineering invariants:

1. **Never Mutate `bytearray` While Holding a `memoryview` or `np.frombuffer` Reference:**
   - In `core/serial_worker.py` (`_consume_byte_buffer`), always copy a candidate packet slice as `cand491 = bytes(rx_buf[pos:pos + self.PACKET_SIZE_491])` before passing it to `np.frombuffer`, and advance a single-pass cursor `pos` before deleting consumed bytes once via `del rx_buf[:pos]`.
2. **Never Assert `DTR` or `RTS` When Opening Real Serial Ports:**
   - ESP32 dev boards (`CP210x`, `CH34x`) wire `DTR` and `RTS` to `EN` and `GPIO0`. In `SerialDAQWorker.run()`, `ser.dtr = False` and `ser.rts = False` **must** be set prior to `ser.open()`, otherwise opening the port resets or holds the ESP32 in bootloader mode.
3. **Always Decimate Waveform Points Before Passing to `pyqtgraph` / `fillLevel`:**
   - Qt's software polygon fill stalls when given tens of thousands of points per frame. Keep the vectorized peak-preserving min/max decimation in `CurrentScopeWindow._draw_waveform_arrays` (`max_trace_bins = 600` → max `1,200` min/max points on `self.trace_curve`, and `::3` sub-sampled points on `self.fill_curve`).
4. **Always Use `symlog_forward` / `symlog_inverse` Instead of `PlotItem.setLogMode`:**
   - Real current measurements with tare offset or noise occasionally cross `0.0 µA` or dip slightly negative. Standard `log10(I)` produces `NaN` / `-inf` for $\le 0$ values. Our symmetric transform $y = \text{sign}(I_{\mu\text{A}})\cdot\log_{10}(1 + |I_{\mu\text{A}}|)$ in `core/math_utils.py` paired with `CurrentYAxisItem` in `ui/scope_axes.py` smoothly spans negative, zero, microamp, and milliamp currents across 6 decades.
5. **Enforce Fixed-Width Tabular Monospace Fonts on All Live Numbers:**
   - Never use proportional fonts (`Segoe UI`, `Arial`) on live-updating numbers (KPI cards, axis ticks, crosshair HUD, trigger badges), or digits will jitter horizontally. Always use `ObsidianTheme.mono_font()`.

---

## 4. Common Extension Recipes for AI Agents

- **Adding a New Battery Preset:**
  - Open `ui/battery_gauge.py` and add an entry `(short_name, capacity_mAh, efficiency_pct, tooltip_html)` to `BatteryGaugeWidget.PRESETS`. The UI pill buttons and auto-matching logic adjust automatically.
- **Adding a New Hardware Chip ID (e.g., INA238):**
  - Update `esp32-wroom/main/main.c` (`CHIP_TYPE_*` and register accessors) and `python_ui/core/serial_worker.py`:
    1. Add the hex ID to `if chip_byte in (0x26, 0x28, ...):` in `_consume_byte_buffer()`.
    2. Add its display string in `SerialDAQWorker.chip_label()`.
    3. Set its full-scale saturation threshold in `_process_valid_packet()`.
- **Adding Live Hardware Control Commands (`PC → ESP32`):**
  - Enqueue newline-terminated ASCII commands from the UI via `self.worker.send_command("CMD:...\n")` (which feeds `SerialDAQWorker._tx_cmd_queue`) and add the matching parser branch in `process_ascii_command()` on Core 0 of `esp32-wroom/main/main.c`.
