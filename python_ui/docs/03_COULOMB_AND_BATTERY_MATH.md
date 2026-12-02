# 03 — Coulomb/Energy Integration, Time-Weighted Average & Battery Lifetime Math

## 1. Continuous Float64 Coulomb & Energy Integration (`core/ring_buffer.py`)

Because sampling intervals (`dt_us`) vary across ADC conversion/averaging configurations (`INA226` vs `INA228`), simple unweighted sample averaging produces inaccurate charge and average current figures.

Instead, every sample $k$ carries its exact elapsed microsecond interval $\Delta t_k\,(\mu\text{s})$ and calibrated current $I_k\,(\mu\text{A})$:

1. **Incremental Charge ($\Delta Q_k$) in Microamp-Hours (`µAh`):**
   - Since $1\text{ hour} = 3,600\text{ seconds} = 3,600,000,000\,\mu\text{s}$:
     $$\Delta Q_k\,(\mu\text{Ah}) = \frac{I_k\,(\mu\text{A}) \cdot \Delta t_k\,(\mu\text{s})}{3{,}600{,}000{,}000.0}$$
2. **Total Consumed Charge (`total_uAh`):**
   $$Q_{\text{total}}\,(\mu\text{Ah}) = \sum_{k=1}^{N} \frac{I_k\,(\mu\text{A}) \cdot \Delta t_k\,(\mu\text{s})}{3{,}600{,}000{,}000.0}$$
   - Auto-scales in the UI (`format_charge_si`) across **nanoamp-hours (`nAh`)**, **microamp-hours (`µAh`)**, and **milliamp-hours (`mAh`)**.
3. **Total Consumed Energy (`total_mWh`):**
   - Using the frame's active bus voltage $V_{\text{BUS}}$ (clamped to `0.0 V` when `< 80 mV` to reject unwired floating ADC noise):
     $$\Delta E_{\text{batch}}\,(\text{mWh}) = \frac{\Delta Q_{\text{batch}}\,(\mu\text{Ah}) \cdot V_{\text{BUS}}\,(\text{V})}{1000.0}$$
   - Auto-scales in the UI (`format_energy_si`) across **`nWh`**, **`µWh`**, **`mWh`**, and **`Wh`**.

---

## 2. Exact Time-Weighted Average Current ($I_{\text{avg}}$)

The true time-weighted average current over any acquisition period (or imported CSV scope log) is the integrated current-time product divided by total elapsed time:

$$I_{\text{avg}}\,(\mu\text{A}) = \frac{\sum_{k=1}^{N} \left(I_k\,(\mu\text{A}) \cdot \Delta t_k\,(\mu\text{s})\right)}{\sum_{k=1}^{N} \Delta t_k\,(\mu\text{s})}$$

- Maintained in 64-bit IEEE floating point (`self.accum_i_dt_uA_us / self.accum_dt_us`) so multi-hour runs never suffer `float32` precision loss.

---

## 3. Dual-Cursor Caliper Integration (`CURSOR A` & `CURSOR B`)

When the user enables **`CURSORS A/B`** and drags `CURSOR A` ($t_A$) and `CURSOR B` ($t_B$) across a transient event (e.g., a 4.5 ms BLE advertising burst or a full sleep+wake duty-cycle period):
- The exact subset of samples $k \in [t_{\min}, t_{\max}]$ is located in $O(\log N)$ time via `np.searchsorted`.
- `GlassmorphicHUD` displays:
  - $\Delta T = |t_B - t_A|$ (formatted in `µs`, `ms`, or `s`)
  - $\Delta I = I(t_B) - I(t_A)$
  - $I_{\text{avg}}(A \leftrightarrow B) = \frac{\sum_{k \in [A,B]} I_k \cdot \Delta t_k}{\sum_{k \in [A,B]} \Delta t_k}$
  - $I_{\text{peak}}(A \leftrightarrow B) = \max_{k \in [A,B]} I_k$
  - $\text{Pulse Charge } Q_{\text{pulse}} = \frac{\sum_{k \in [A,B]} I_k \cdot \Delta t_k}{3{,}600{,}000{,}000.0}\,\mu\text{Ah} = Q_{\text{pulse}}\,(\mu\text{Ah}) \times 1000\,\text{nAh}$

---

## 4. Battery Lifetime & Runway Calculation (`core/math_utils.py` & `ui/battery_gauge.py`)

### Three Telemetry Sources
1. **Live Oscilloscope Stream:** Continuously uses the session's time-weighted average current ($I_{\text{avg}}$) and consumed charge ($Q_{\text{total}}$).
2. **Imported CSV Scope Logs (`IMPORT` button):** Loads any exported ring-buffer CSV or Direct-to-Disk stream CSV into the engine, computes exact time-weighted $I_{\text{avg}}$, and projects battery life across any selected chemistry.
3. **Cursor A↔B Duty-Cycle Window:** When `CURSORS A/B` are active, the Battery Runway subtitle appends `│ A↔B: <Runway>`, showing projected battery life if the device repeats the exact cycle bracketed between `CURSOR A` and `CURSOR B`.

### Governing Electrochemistry Equations

Given nominal battery capacity $C_{\text{nominal (mAh)}}$ and usable discharge efficiency $\eta_{\%}$ (accounting for cutoff voltage, temperature, and pulse IR drop), plus a practical `~2%/year` chemical self-discharge rate and a `10-year` (`87,660 h`) shelf-life ceiling:

$$C_{\text{effective (mAh)}} = C_{\text{nominal (mAh)}} \times \frac{\eta_{\%}}{100.0}$$

$$I_{\text{self-discharge}}\,(\text{mA}) = \frac{0.02 \times C_{\text{nominal}}\,(\text{mAh})}{8766.0}, \quad I_{\text{drain}}\,(\text{mA}) = \frac{|I_{\text{avg}}\,(\mu\text{A})|}{1000.0} + I_{\text{self-discharge}}\,(\text{mA})$$

$$\text{Runway}_{\text{hours}} = \min\!\left(87{,}660.0,\; \frac{C_{\text{effective (mAh)}}}{I_{\text{drain (mA)}}}\right)$$

### Built-In Battery Presets (`ui/battery_gauge.py`)

| Preset Pill | Nominal Capacity ($C_{\text{nominal}}$) | Usable Efficiency ($\eta$) | Effective Capacity ($C_{\text{effective}}$) | Typical Use Case |
| :--- | :--- | :--- | :--- | :--- |
| **`LiPo 5000`** | `5000.0 mAh` | `90%` | `4500.0 mAh` | High-capacity cellular / GPS / Industrial IoT pack |
| **`LiPo 3000`** | `3000.0 mAh` | `90%` | `2700.0 mAh` | Medium-capacity rechargeable Sub-GHz / BLE IoT node |
| **`CR2450`** | `620.0 mAh` | `80%` | `496.0 mAh` | Long-range BLE beacon / Industrial coin-cell sensor |
| **`CR2032`** | `220.0 mAh` | `75%` | `165.0 mAh` | Compact BLE tag / Wearable coin-cell device |
| **`Custom`** | User-editable (`1 – 500,000 mAh`) | User-editable (`10 – 100%`) | $C \times \eta$ | Any custom primary or rechargeable battery pack |
