# 01 — System Architecture & High-Speed Dataflow Pipeline

## 1. Dual-Core Firmware & Multi-Threaded Desktop Architecture

To achieve **zero packet drops at 921,600 baud** while keeping the oscilloscope UI responsive, acquisition and rendering are decoupled across both cores of the ESP32-WROOM-32 and multiple threads in the Python desktop application:

```mermaid
flowchart LR
    subgraph Hardware ["ESP32-WROOM-32 + INA226/INA228 DAQ"]
        C1["Core 1: daq_acquisition_task\n1 MHz I2C0 Sticky-Ptr Polling"]
        C0["Core 0: uart_rx_command_task\nASCII Command Parser"]
    end

    subgraph Thread1 ["Thread 1: SerialDAQWorker (QThread)"]
        RX["Single-Pass Stream Resync\n(0xAA 0x55 + ASCII Extractor)"]
        CRC["Lookup-Table CRC-16/MODBUS\n491-Byte Frame Validator"]
        CAL["Vectorized NumPy Unpack\nR_shunt + Polarity + 200-pt Tare"]
    end

    subgraph SharedEngine ["RingBufferCoulombEngine (Pre-Allocated 2M float64)"]
        RING["Circular Arrays (2,000,000 pts)\ntime_ring | curr_ring | dt_ring"]
        COULOMB["Float64 Accumulators\ntotal_uAh | total_mWh | I_avg | V_min"]
        CSV["DirectDiskCSVStreamer\nDaemon Thread Disk Writer"]
    end

    subgraph Thread2 ["Thread 2: CurrentScopeWindow (25 ms QTimer / 40 FPS)"]
        TRIG["Trigger Engine\nPLAY (RUN) | PAUSE (FREEZE) | SINGLE"]
        PLOT["pyqtgraph Viewport\n600-Bin Min/Max Decimation + Symlog10"]
        HUD["Glassmorphic HUD\nDual Cursors A & B Integrator"]
        BATT["6 KPI Cards + BatteryGaugeWidget\nLive, CSV & Cursor Runway"]
    end

    C1 ==>|"UART0 TX @ 921.6 kbps"| RX
    RX --> CRC --> CAL --> RING
    CAL --> COULOMB
    RING --> CSV
    RING --> TRIG --> PLOT
    PLOT --> HUD
    COULOMB --> BATT
    Thread2 -.->|"UART0 RX ASCII Ctrl"| C0
    C0 -.->|"C11 Atomics"| C1
```

---

## 2. Memory Layout of `RingBufferCoulombEngine` (`core/ring_buffer.py`)

Dynamic list appending (`list.append`) or repeated `np.concatenate` on every serial packet causes Python garbage-collection pauses and memory fragmentation during extended profiling sessions.

Instead, `RingBufferCoulombEngine` pre-allocates three contiguous `float64` NumPy arrays at startup (`CAPACITY = 2_000_000` samples, ~48 MB fixed RAM):
- `self.time_ring`: Monotonically increasing cumulative timestamp in seconds (`float64`).
- `self.curr_ring`: Calibrated instantaneous current in microamps (`µA`, `float64`).
- `self.dt_ring`: Per-sample delta time $\Delta t$ in microseconds (`µs`, `float64`).

### O(1) Batch Ring Insertion (`push_batch`)
- Each valid 491-byte serial frame delivers $N = 1..80$ samples (`80` in fast modes; adaptively reduced in slow averaging modes so packet rate stays $\ge 25\text{ Hz}$), plus header telemetry (`vbus_mv`, `die_temp_c10`, `status_flags`).
- `push_batch` computes cumulative timestamps in vectorized NumPy (`np.cumsum(dt_s) + self.cursor_time_s`), acquires `self._lock` briefly, writes the batch into `write_idx : write_idx + n` (wrapping cleanly around `CAPACITY`), and updates scalar `float64` accumulators (`total_uAh`, `total_mWh`, `accum_i_dt_uA_us`, `accum_dt_us`, `peak_uA`, `live_uA`, `vbus_v`, `vbus_min_v`, `die_temp_c`).
- If **`● REC STREAM TO CSV`** is active, `push_batch` enqueues `(t_offsets, i_f64, active_vbus)` to `DirectDiskCSVStreamer`, which flushes buffered CSV chunks (`time_s,current_uA,vbus_V,power_mW`) asynchronously to disk.

### Fast Viewport Slicing & Peak-Preserving Decimation
- On each 25 ms render tick (`40 FPS`, with KPI text updates throttled every 4th tick / `~10 Hz`), `get_recent_window()` estimates the needed tail length from `self.sample_rate_hz`, copies only that slice under `self._lock`, and trims via `np.searchsorted` outside the lock.
- `_draw_waveform_arrays()` reshapes large windows into `max_trace_bins = 600` buckets and extracts exact chronological `(min, max)` pairs (`1,200` vertices max) before applying `symlog_forward` and updating `pyqtgraph`, guaranteeing narrow microsecond radio spikes are never lost to naive subsampling.

---

## 3. Trigger Engine (`▶ PLAY` | `⏸ PAUSE` | `⚡ SINGLE`)

Implemented in `CurrentScopeWindow._find_trigger_crossing` and `_render_frame_60fps` (`ui/main_window.py`):
1. **`RUN` (`▶ PLAY` Button):**
   - For timebases `≤ 2.0 s` (`5 ms`, `20 ms`, `100 ms`, `500 ms`, `2 s`), searches the recent lookback window for a Rising (`↗ RISING`: $I_{k-1} < I_{\text{trig}} \le I_k$) or Falling (`↘ FALLING`: $I_{k-1} > I_{\text{trig}} \ge I_k$) edge crossing `self.trigger_level_uA`.
   - Aligns the crossing at `Pre-Trigger %` (`5%–90%`, default `25%`) of the horizontal viewport width and places the vertical $T_0$ marker (`self.pre_trigger_vline`) at `0.0 s`.
   - If no edge crossing exists in the lookback buffer (or on `10 s` / `60 s` timebases), smoothly rolls the latest samples so the trace never freezes unexpectedly.
2. **`FREEZE` (`⏸ PAUSE` Button):**
   - Holds the captured waveform arrays (`self._vis_time`, `self._vis_curr_uA`, `self._vis_dt_us`) stationary on screen and unlocks full mouse X/Y zoom and pan on the `ViewBox`.
   - Users can toggle `LIN / LOG`, adjust `R_SHUNT` or `POLARITY`, drag `CURSOR A` and `CURSOR B` across spikes, and switch battery presets while paused.
3. **`SINGLE` (`⚡ SINGLE` Button):**
   - Records `self.single_trigger_time_s` upon arming, latches the very first valid crossing occurring at or after that timestamp, accumulates the full `(100% - Pre-Trigger %)` post-trigger duration, and automatically transitions to `FREEZE` (`⏸ PAUSE`).
