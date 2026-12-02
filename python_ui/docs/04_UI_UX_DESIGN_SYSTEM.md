# 04 — "Obsidian Precision Lab" UI/UX Design System

## 1. Color Palette Tokens (`ui/theme.py`)

| Token Name | Hex / RGBA | Role in Instrument UI |
| :--- | :--- | :--- |
| `BG_CANVAS` | `#080B10` | Deep Obsidian main window and oscilloscope plot canvas background |
| `BG_CARD` | `#0E131B` | Elevated Carbon Bento cards, `46px` top header bar, `42px` hardware bar, and `42px` soft-key strip |
| `BG_CARD_ELEVATED` | `#131A24` | Standard pushbuttons and combo dropdown views |
| `BG_INPUT` | `#0A0E14` | Spinboxes, combo inputs, hardware alert badge, and unselected pill buttons |
| `BG_HOVER` | `#182232` | Interactive pushbutton hover state |
| `BORDER_SUBTLE` | `rgba(148, 163, 184, 0.14)` | `1px solid` crisp hairline borders around all `10px` rounded cards |
| `BORDER_FOCUS` | `rgba(0, 245, 212, 0.45)` | Hover/focus highlight border |
| `BORDER_HUD` | `rgba(0, 245, 212, 0.25)` | Cyan-tinted border around the translucent floating glassmorphic HUD |
| `TRACE_CYAN` | `#00F5D4` | Primary phosphor waveform trace, `LIVE CURRENT` KPI, active pills, and `CURSOR A` |
| `TRIGGER_AMBER` | `#F59E0B` | Draggable trigger line, `PEAK MAX` KPI, peak callouts, moderate battery load, and trigger pills |
| `CLIP_CORAL` | `#FB7185` | ADC saturation/clip alert, `REC STREAM` active state, `HW ALERT` badge, and high battery drain stress |
| `AVG_SKY` | `#38BDF8` | `TRUE AVERAGE (I_avg)` KPI accent and offline CSV `LOG ANALYZER` status pill |
| `CHARGE_EMERALD` | `#10B981` | `CHARGE & ENERGY` KPI accent and ultra-low-power (`< 100 µA`) battery indicator |
| `CURSOR_B_VIOLET` | `#C084FC` | Measurement `CURSOR B` vertical line and `POWER & TEMP` KPI accent (`VOLTAGE (VBUS)` uses `#818CF8`) |
| `GRID_LINE` | `#1A2230` | Oscilloscope division graticule token (`#151D2A` fast `QGraphicsPathItem` grid) |

---

## 2. Typography Rules

- **Live Telemetry & Axis Ticks (`ObsidianTheme.MONO_FAMILY`):**
  - Priority chain: `Cascadia Code` $\rightarrow$ `JetBrains Mono` $\rightarrow$ `Consolas` $\rightarrow$ `Courier New`.
  - Enforces `QFont.StyleHint.Monospace` and `setFixedPitch(True)` so rapidly updating numbers never cause horizontal text jitter.
- **Section Headers & Control Labels (`ObsidianTheme.UI_FAMILY`):**
  - Priority chain: `Segoe UI Variable Display` $\rightarrow$ `Segoe UI Variable Text` $\rightarrow$ `Segoe UI` $\rightarrow$ `Inter` $\rightarrow$ `Arial`.
  - Uppercase tracking (`letter-spacing: 0.6px - 0.7px`, bold `10px`).

---

## 3. Custom `QPainter` Widgets

1. **`StatusPillWidget` (`ui/status_pill.py`):**
   - Renders a rounded `248 × 32 px` capsule (`15px` radius) with a pulsing radial-gradient LED dot (`QRadialGradient`) that changes color based on instrument state:
     - **Electric Cyan (`#00F5D4`):** Live hardware or simulator streaming (`INA228 20-BIT • I2C 1MHz • ...`)
     - **Sky Blue (`#38BDF8`):** Offline CSV Log Analyzer active (`LOG ANALYZER • ...`)
     - **Warm Amber (`#F59E0B`):** Scope in `PAUSED`, `ARMED (SINGLE)`, or `STANDBY (2µA)`
     - **Coral Red (`#FB7185`):** Shunt ADC saturation / clipping detected (`CLIP ALERT`)
2. **`BatteryCellVisualWidget` (`ui/battery_gauge.py`):**
   - Draws a 3D metallic battery shell with a positive terminal nub, 6 internal cell segments, top glass specular highlight, and a dynamic fill bar colored by average current stress (`< 100 µA` Emerald `OPTIMAL`, `100 µA – 2 mA` Amber `MODERATE`, `> 2 mA` Coral `HIGH LOAD`).
3. **`KPIMetricCard` (`ui/kpi_card.py`):**
   - Overrides `paintEvent` to render a rounded vertical accent strip (`3.5px` wide) along the inner left edge of all 6 Bento telemetry cards (`LIVE CURRENT`, `PEAK MAX`, `TRUE AVERAGE`, `CHARGE & ENERGY`, `VOLTAGE (VBUS)`, `POWER & TEMP`).

---

## 4. Symmetric Logarithmic (`symlog10`) Vertical Scale (`ui/scope_axes.py`)

To inspect `2.4 µA` sleep currents and `15+ mA` radio TX bursts simultaneously without switching vertical ranges:
- Forward transform (`core/math_utils.py`):
  $$y = \text{sign}(I_{\mu\text{A}}) \cdot \log_{10}\left(1.0 + |I_{\mu\text{A}}|\right)$$
- Inverse transform:
  $$I_{\mu\text{A}} = \text{sign}(y) \cdot \left(10^{|y|} - 1.0\right)$$
- Clicking the `LIN` pill button toggles it to `LOG`, switching `CurrentYAxisItem` major tick placement to exact physical decades (`-100 mA` .. `-1 µA`, `0 µA`, `1 µA` .. `1 A`) while keeping linear SI ticks in `LIN` mode.
