# -*- coding: utf-8 -*-
"""
Main Instrument Window: CurrentScopeWindow (921.6 kbps ESP32 + INA226/INA228 Edition)
=====================================================================================
Orchestrates the 4 main instrumentation zones at 60 FPS:
  1. Top Strip 1: Connection, Calibration & Direct-to-Disk CSV Streamer Bar (48px)
  2. Top Strip 2: Hardware Sensor Mode, Filter, Gain, Alert & Sleep Control Bar (44px)
  3. Hero Oscilloscope Viewport with Floating Glassmorphic HUD, Draggable Trigger
     Line, Dual Measurement Cursors A/B, and Soft-Key Control Strip
  4. Bottom Telemetry Dock (6 Live KPI Cards + Custom 3D Battery Runway Profiler)
"""

from __future__ import annotations

import csv
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import pyqtgraph as pg
import serial.tools.list_ports
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QGuiApplication, QLinearGradient, QPainterPath
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.math_utils import (
    format_charge_si,
    format_current_inline,
    format_current_si,
    format_energy_si,
    format_power_si,
    format_time_delta,
    symlog_forward,
    symlog_inverse,
)
from core.ring_buffer import (
    STATUS_BIT_HIGH_PREC_RANGE,
    STATUS_BIT_HW_ALERT,
    RingBufferCoulombEngine,
)
from core.serial_worker import SerialDAQWorker
from .battery_gauge import BatteryGaugeWidget
from .glass_hud import GlassmorphicHUD
from .kpi_card import KPIMetricCard
from .scope_axes import CurrentYAxisItem, TimeXAxisItem
from .status_pill import StatusPillWidget
from .theme import ObsidianTheme, build_obsidian_stylesheet


class CurrentScopeWindow(QMainWindow):
    """
    Main Instrument Window implementing the Obsidian Precision Lab UI for
    921,600 baud (921.6 kbps) ESP32-WROOM-32 + INA226/INA228 hardware streaming.
    """

    TIMEBASE_PRESETS = [
        ("5 ms", 0.005),
        ("20 ms", 0.020),
        ("100 ms", 0.100),
        ("500 ms", 0.500),
        ("2 s", 2.0),
        ("10 s", 10.0),
        ("60 s", 60.0),
    ]

    CONV_TIME_ITEMS = [
        ("140µs / 50µs", 0),
        ("204µs / 84µs", 1),
        ("332µs / 150µs", 2),
        ("588µs / 280µs", 3),
        ("1.10ms / 540µs", 4),
        ("2.12ms / 1.05ms", 5),
        ("4.16ms / 2.07ms", 6),
        ("8.24ms / 4.12ms", 7),
    ]

    HW_AVG_ITEMS = [
        ("AVG 1x", 0),
        ("AVG 4x", 1),
        ("AVG 16x", 2),
        ("AVG 64x", 3),
        ("AVG 128x", 4),
        ("AVG 256x", 5),
        ("AVG 512x", 6),
        ("AVG 1024x", 7),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(
            "OBSIDIAN PRECISION LAB — Real-Time 921.6 kbps Current Oscilloscope & Battery Profiler"
        )

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            init_w = min(1460, max(1080, avail.width() - 36))
            init_h = min(830, max(640, avail.height() - 42))
        else:
            init_w, init_h = 1420, 810
        self.setMinimumSize(1024, 620)
        self.resize(init_w, init_h)

        # Core Data & 921.6 kbps DAQ Engine
        self.engine = RingBufferCoulombEngine()
        self.worker = SerialDAQWorker(self.engine, self)
        self.worker.status_changed.connect(self._on_daq_status_changed)
        self.worker.tare_completed.connect(self._on_tare_completed)
        self.worker.error_occurred.connect(self._on_daq_error)
        self.worker.hw_message_received.connect(self._on_hw_message_received)

        # Oscilloscope state
        self.timebase_s: float = 2.0
        self.auto_scale_y: bool = True
        self.symlog_y: bool = False
        self.manual_ymin_uA: float = -50.0
        self.manual_ymax_uA: float = 18_000.0

        # Anti-jitter Auto-Y hysteresis state
        self._auto_y_low: Optional[float] = None
        self._auto_y_high: Optional[float] = None
        self._auto_y_shrink_frames: int = 0

        self.trigger_mode: str = "RUN"
        self.trigger_rising: bool = True
        self.trigger_level_uA: float = 150.0
        self.pre_trigger_pct: float = 25.0
        self.single_armed: bool = False
        self.single_trigger_time_s: Optional[float] = None
        self.single_latched_trig_time_s: Optional[float] = None
        self._log_loaded_mode: bool = False

        # Dual Measurement Cursors state
        self.cursors_enabled: bool = False
        self.cursor_a_time: float = 0.0
        self.cursor_b_time: float = 0.0
        self._cursor_window_avg_uA: Optional[float] = None

        # Active visible waveform cache & display time origin
        self._vis_time: np.ndarray = np.empty(0, dtype=np.float64)
        self._vis_curr_uA: np.ndarray = np.empty(0, dtype=np.float64)
        self._vis_dt_us: np.ndarray = np.empty(0, dtype=np.float64)
        self._vis_origin_s: float = 0.0
        self._vis_x_range: Tuple[float, float] = (-2.0, 0.0)
        self._applied_x_range: Tuple[float, float] = (0.0, 0.0)
        self._applied_y_range: Tuple[float, float] = (0.0, 0.0)
        self._last_rendered_data_version: int = -1
        self._freeze_dirty: bool = True
        self._kpi_tick_counter: int = 0
        self._last_peak_text: str = ""
        self._last_trig_label_text: str = ""
        self._last_mouse_move_ts: float = 0.0
        self._last_trig_drag_hud_ts: float = 0.0
        self._last_hover_time: Optional[float] = None
        self._last_hover_uA: Optional[float] = None
        self._updating_trigger_line: bool = False
        self._updating_adc_combos: bool = False
        self._updating_viewbox_range: bool = False

        # Apply QSS and build layout
        self.setStyleSheet(build_obsidian_stylesheet())
        self._build_layout()
        self._populate_com_ports()

        # Start Hardware-Accelerated Renderer Timer (25 ms = 40 FPS with zero GUI starvation)
        self._render_timer = QTimer(self)
        self._render_timer.timeout.connect(self._render_frame_60fps)
        self._render_timer.start(25)

    @staticmethod
    def _make_vdivider() -> QFrame:
        div = QFrame()
        div.setObjectName("VerticalDivider")
        div.setFrameShape(QFrame.Shape.VLine)
        div.setFixedHeight(24)
        return div

    # =========================================================================
    # UI LAYOUT CONSTRUCTION
    # =========================================================================

    def _build_layout(self) -> None:
        central = QWidget(self)
        central.setObjectName("CentralCanvas")
        self.setCentralWidget(central)

        main_vbox = QVBoxLayout(central)
        main_vbox.setContentsMargins(8, 8, 8, 8)
        main_vbox.setSpacing(6)

        # 1. Top Strip 1: Connection, Calibration & Direct-to-Disk Streamer Bar
        header_bar = self._build_top_header_bar()
        main_vbox.addWidget(header_bar)

        # 2. Top Strip 2: Hardware Sensor Mode & Filter Strip (Live Register Control)
        hw_ctrl_bar = self._build_hardware_control_bar()
        main_vbox.addWidget(hw_ctrl_bar)

        # 3. Hero Oscilloscope Viewport (~70% height)
        scope_container = self._build_hero_oscilloscope_viewport()
        main_vbox.addWidget(scope_container, stretch=70)

        # 4. Bottom Telemetry & Battery Runway Dock (6 KPI Cards + Battery Profiler)
        bottom_dock = self._build_bottom_bento_dock()
        main_vbox.addWidget(bottom_dock, stretch=25)

    # ---- Top Strip 1: Connection, Calibration & Direct-to-Disk Streamer ----

    def _build_top_header_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("TopHeaderBar")
        bar.setFixedHeight(46)

        hbox = QHBoxLayout(bar)
        hbox.setContentsMargins(8, 5, 8, 5)
        hbox.setSpacing(6)

        self.status_pill = StatusPillWidget(bar)
        hbox.addWidget(self.status_pill)

        hbox.addWidget(self._make_vdivider())

        port_lbl = QLabel("PORT")
        port_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(port_lbl)

        self.port_combo = QComboBox(bar)
        self.port_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.port_combo.setMinimumContentsLength(10)
        self.port_combo.setMaximumWidth(168)
        self.port_combo.setToolTip(
            "<b>Serial DAQ Port Selector (921.6k – 3 Mbps)</b><br/>"
            "Select your physical CP210x/ESP32 COM port or use one of the built-in "
            "491-byte packet simulators (INA226 16-bit or INA228 20-bit) for offline bench testing."
        )
        hbox.addWidget(self.port_combo)

        self.refresh_btn = QPushButton("⟳")
        self.refresh_btn.setFixedWidth(26)
        self.refresh_btn.setToolTip(
            "<b>Refresh COM Ports</b><br/>"
            "Rescan Windows device manager for newly plugged USB-UART bridges (prioritizes CP210x/FTDI)."
        )
        self.refresh_btn.clicked.connect(self._populate_com_ports)
        hbox.addWidget(self.refresh_btn)

        self.baud_combo = QComboBox(bar)
        self.baud_combo.addItem("921.6k", 921_600)
        self.baud_combo.addItem("2 Mbps", 2_000_000)
        self.baud_combo.addItem("3 Mbps", 3_000_000)
        self.baud_combo.setCurrentIndex(0)
        self.baud_combo.setMaximumWidth(74)
        self.baud_combo.setToolTip(
            "<b>UART Baud Rate</b><br/>"
            "• <b>921.6k (Default):</b> Maximum native zero-error speed for classic CP2102 (supports up to 15 kSPS).<br/>"
            "• <b>2 / 3 Mbps:</b> For CP2102N, CH343, or FT232H high-speed bridges."
        )
        hbox.addWidget(self.baud_combo)

        self.connect_btn = QPushButton("CONNECT")
        self.connect_btn.setObjectName("ConnectAccentButton")
        self.connect_btn.setProperty("connected", "false")
        self.connect_btn.setToolTip(
            "<b>Open / Close High-Speed DAQ Stream</b><br/>"
            "Allocates a 128 KB Windows RX serial buffer with DTR/RTS de-asserted (so ESP32 never resets) "
            "and begins decoding 491-byte 80-sample CRC-16/MODBUS frames."
        )
        self.connect_btn.clicked.connect(self._toggle_connection)
        hbox.addWidget(self.connect_btn)

        hbox.addWidget(self._make_vdivider())

        rshunt_lbl = QLabel("R_SHUNT")
        rshunt_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(rshunt_lbl)

        self.rshunt_spin = QDoubleSpinBox(bar)
        self.rshunt_spin.setKeyboardTracking(False)
        self.rshunt_spin.setRange(0.0001, 10_000.0)
        self.rshunt_spin.setDecimals(4)
        self.rshunt_spin.setSingleStep(0.050)
        self.rshunt_spin.setValue(0.5000)
        self.rshunt_spin.setSuffix(" Ω")
        self.rshunt_spin.setMaximumWidth(96)
        self.rshunt_spin.setToolTip(
            "<b>Shunt Sense Resistance (Ω) — MUST Match Resistor on Module!</b><br/>"
            "Live-updates nanovolt-to-microamp conversion: <code>I_µA = V_shunt_nV / (R_shunt × 1000)</code>.<br/>"
            "• <b>0.5000 Ω (R500):</b> Current setup default<br/>"
            "• <b>0.1000 Ω (R100):</b> Common INA226/INA228 module<br/>"
            "• <b>0.0150 Ω (R015):</b> Adafruit INA228 breakout"
        )
        self._prev_rshunt_ohm: float = 0.5000
        self.rshunt_spin.valueChanged.connect(self._on_rshunt_changed)
        hbox.addWidget(self.rshunt_spin)

        self.polarity_btn = QPushButton("POLARITY: NORM")
        self.polarity_btn.setCheckable(True)
        self.polarity_btn.setChecked(False)
        self.polarity_btn.setToolTip(
            "<b>Invert Shunt Voltage Polarity</b><br/>"
            "• <b>NORM (Default):</b> Standard wiring (IN+ toward Battery/Supply, IN- toward Load/DUT).<br/>"
            "• <b>INV:</b> Multiplies measured current by <code>-1</code> if IN+ and IN- are wired in reverse. "
            "Toggling immediately flips existing waveform &amp; battery statistics."
        )
        self.polarity_btn.toggled.connect(self._on_polarity_toggled)
        hbox.addWidget(self.polarity_btn)

        self.tare_btn = QPushButton("ZERO / TARE")
        self.tare_btn.setMaximumWidth(115)
        self.tare_btn.setToolTip(
            "<b>200-Sample Zero / Offset Tare Calibration</b><br/>"
            "Averages the next 200 live samples (~25 ms) with load disconnected or in baseline state "
            "and subtracts the static amplifier offset from all subsequent readings."
        )
        self.tare_btn.clicked.connect(self._on_tare_clicked)
        hbox.addWidget(self.tare_btn)

        hbox.addStretch(1)
        hbox.addWidget(self._make_vdivider())

        self.reset_btn = QPushButton("RESET STATS")
        self.reset_btn.setToolTip(
            "<b>Reset All Accumulated Statistics</b><br/>"
            "Clears Peak Max (<i>I_peak</i>), Time-Weighted Average (<i>I_avg</i>), Consumed Charge (µAh), "
            "Energy (mWh), Minimum VBUS Droop (<i>V_min</i>), and Elapsed Timer."
        )
        self.reset_btn.clicked.connect(self._on_reset_counters)
        hbox.addWidget(self.reset_btn)

        self.rec_btn = QPushButton("● REC STREAM TO CSV")
        self.rec_btn.setObjectName("RecStreamButton")
        self.rec_btn.setCheckable(True)
        self.rec_btn.setToolTip(
            "<b>Direct-to-Disk Background CSV Streamer</b><br/>"
            "Streams raw timestamped <code>(time_s, current_uA, vbus_V, power_mW)</code> chunks directly "
            "to a CSV file on disk in a background thread so multi-hour battery discharge tests use near-zero RAM."
        )
        self.rec_btn.toggled.connect(self._on_rec_stream_toggled)
        hbox.addWidget(self.rec_btn)

        self.import_btn = QPushButton("IMPORT")
        self.import_btn.setToolTip(
            "<b>Import &amp; Analyze Recorded CSV Scope Log</b><br/>"
            "Load a previously saved CSV log to inspect its waveform, measure pulses with Cursor A/B, "
            "and compute exact Estimated Battery Life across any battery profile."
        )
        self.import_btn.clicked.connect(self._on_import_csv_log)
        hbox.addWidget(self.import_btn)

        self.export_btn = QPushButton("EXPORT")
        self.export_btn.setToolTip(
            "<b>Export 2,000,000-Sample Ring Buffer to CSV</b><br/>"
            "Saves the entire in-memory circular buffer history with metadata headers and cumulative µAh column."
        )
        self.export_btn.clicked.connect(self._on_export_csv)
        hbox.addWidget(self.export_btn)

        return bar

    # ---- Top Strip 2: Hardware Sensor Mode & Filter Strip (Live Register Control) ----

    def _build_hardware_control_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("HardwareControlBar")
        bar.setFixedHeight(42)

        hbox = QHBoxLayout(bar)
        hbox.setContentsMargins(8, 4, 8, 4)
        hbox.setSpacing(6)

        mode_lbl = QLabel("HW PRESET")
        mode_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(mode_lbl)

        self.spike_hunt_btn = QPushButton("⚡ Spike Hunt")
        self.spike_hunt_btn.setObjectName("SegmentedPillButton")
        self.spike_hunt_btn.setCheckable(True)
        self.spike_hunt_btn.setChecked(False)
        self.spike_hunt_btn.setToolTip(
            "<b>⚡ Spike Hunt Mode (Fastest ADC Conversion • AVG=1)</b><br/>"
            "Sends <code>CFG:0,0</code> to set conversion time to <b>140 µs (INA226) / 50 µs (INA228)</b> with "
            "<b>1x averaging</b>.<br/>"
            "• <b>Use when:</b> Capturing narrow microsecond/millisecond BLE, Wi-Fi, or LoRa TX current spikes.<br/>"
            "• <b>Trade-off:</b> Maximum temporal bandwidth (~7–14 kSPS) with slightly higher ADC quantization noise."
        )
        self.spike_hunt_btn.clicked.connect(self._on_spike_hunt_clicked)
        hbox.addWidget(self.spike_hunt_btn)

        self.deep_sleep_btn = QPushButton("🔬 Deep Sleep")
        self.deep_sleep_btn.setObjectName("SegmentedPillButton")
        self.deep_sleep_btn.setCheckable(True)
        self.deep_sleep_btn.setToolTip(
            "<b>🔬 Deep Sleep Precision Mode (1.1 ms Conversion • AVG=16)</b><br/>"
            "Sends <code>CFG:4,2</code> to enable <b>1.1 ms ADC integration + 16x hardware averaging</b> on the chip.<br/>"
            "• <b>Use when:</b> Measuring sub-microamp or low-microamp MCU standby/sleep currents.<br/>"
            "• <b>Trade-off:</b> Reduces noise floor by 4x (75% noise reduction), but smooths out sub-millisecond spikes."
        )
        self.deep_sleep_btn.clicked.connect(self._on_deep_sleep_clicked)
        hbox.addWidget(self.deep_sleep_btn)

        hbox.addWidget(self._make_vdivider())

        adc_lbl = QLabel("ADC")
        adc_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(adc_lbl)

        self.conv_combo = QComboBox(bar)
        self.conv_combo.setObjectName("CompactComboBox")
        for text, idx in self.CONV_TIME_ITEMS:
            self.conv_combo.addItem(text, userData=idx)
        self.conv_combo.setToolTip(
            "<b>Shunt ADC Conversion Time (VSHCT Register 0..7)</b><br/>"
            "Selects single-sample sigma-delta integration time (INA226 / INA228) and transmits "
            "<code>CFG:&lt;vshct&gt;,&lt;avg&gt;</code> live to the ESP32.<br/>"
            "• <b>Shorter (140µs / 50µs):</b> Captures fast radio transients.<br/>"
            "• <b>Longer (1.1ms – 8.2ms):</b> Rejects power-line &amp; switching regulator ripple."
        )
        self.conv_combo.setCurrentIndex(2)  # Default 150us (INA228) / 332us (INA226)
        self.conv_combo.currentIndexChanged.connect(self._on_manual_adc_cfg_changed)
        hbox.addWidget(self.conv_combo)

        self.avg_combo = QComboBox(bar)
        self.avg_combo.setObjectName("CompactComboBox")
        for text, idx in self.HW_AVG_ITEMS:
            self.avg_combo.addItem(text, userData=idx)
        self.avg_combo.setToolTip(
            "<b>On-Chip Hardware Sample Averaging (AVG Register 0..7)</b><br/>"
            "Configures the INA226/INA228 internal digital filter to average <code>1 to 1024</code> "
            "conversions before updating the output register.<br/>"
            "• <b>AVG 1x:</b> Full speed oscilloscope trace.<br/>"
            "• <b>AVG 4x (Default):</b> Balanced low-noise oscilloscope trace.<br/>"
            "• <b>AVG 16x–128x:</b> Ultra-clean DMM-grade sleep current baseline."
        )
        self.avg_combo.setCurrentIndex(1)  # Default AVG 4x
        self.avg_combo.currentIndexChanged.connect(self._on_manual_adc_cfg_changed)
        hbox.addWidget(self.avg_combo)

        hbox.addWidget(self._make_vdivider())

        self.range_btn = QPushButton("Gain: ±40.96mV (Hi-Res)")
        self.range_btn.setObjectName("SegmentedPillButton")
        self.range_btn.setCheckable(True)
        self.range_btn.setChecked(True)
        self.range_btn.setToolTip(
            "<b>INA228 Full-Scale Shunt Gain Range (ADCRANGE Bit)</b><br/>"
            "Sends <code>RANGE:1</code> or <code>RANGE:0</code> to switch the 20-bit INA228 input PGA:<br/>"
            "• <b>±40.96 mV (Hi-Res, Checked):</b> 78.125 nV/LSB (~23.6 nA resolution @ 3.3 Ω), max 12.4 mA.<br/>"
            "• <b>±163.84 mV (Hi-Peak, Unchecked):</b> 312.5 nV/LSB (~94.7 nA resolution @ 3.3 Ω), max 49.6 mA.<br/>"
            "<i>(Automatically active when an INA228 sensor is detected on I2C.)</i>"
        )
        self.range_btn.toggled.connect(self._on_range_toggled)
        hbox.addWidget(self.range_btn)

        hbox.addWidget(self._make_vdivider())

        alrt_lbl = QLabel("ALERT")
        alrt_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(alrt_lbl)

        self.alert_spin = QDoubleSpinBox(bar)
        self.alert_spin.setRange(0.0, 5000.0)
        self.alert_spin.setDecimals(2)
        self.alert_spin.setSingleStep(1.0)
        self.alert_spin.setValue(20.00)
        self.alert_spin.setSuffix(" mA")
        self.alert_spin.setMaximumWidth(90)
        self.alert_spin.setToolTip(
            "<b>Hardware Over-Current Comparator Limit (mA)</b><br/>"
            "Target current threshold for the sensor's internal hardware alert comparator "
            "(SOL on INA226 / SOVL on INA228). Set to <code>0.00 mA</code> to disable."
        )
        hbox.addWidget(self.alert_spin)

        self.set_alert_btn = QPushButton("Set Alert")
        self.set_alert_btn.setToolTip(
            "<b>Program Hardware Alert Limit Register</b><br/>"
            "Converts the mA threshold using live <i>R_shunt</i> to microvolts and transmits "
            "<code>ALERT_UV:&lt;shunt_uv&gt;</code> to the sensor's internal comparator."
        )
        self.set_alert_btn.clicked.connect(self._on_set_alert_clicked)
        hbox.addWidget(self.set_alert_btn)

        self.hw_alert_badge = QLabel("HW ALERT: OK")
        self.hw_alert_badge.setObjectName("HwAlertBadge")
        self.hw_alert_badge.setProperty("alert", "false")
        self.hw_alert_badge.setToolTip(
            "<b>Hardware Comparator Alert Status Indicator</b><br/>"
            "Monitors <code>STATUS_BIT_HW_ALERT</code> (bit 1 of packet status_flags).<br/>"
            "Glows <b>Coral Red (HW ALERT TRIGGERED)</b> when shunt voltage exceeds the programmed limit "
            "or ADC math overflow occurs."
        )
        hbox.addWidget(self.hw_alert_badge)

        hbox.addStretch(1)
        hbox.addWidget(self._make_vdivider())

        self.sleep_btn = QPushButton("Sensor Sleep (2µA)")
        self.sleep_btn.setObjectName("SegmentedPillButton")
        self.sleep_btn.setCheckable(True)
        self.sleep_btn.setToolTip(
            "<b>Sensor Power-Down Standby Mode (&lt; 2 µA Quiescent Drain)</b><br/>"
            "Sends <code>SLEEP:1</code> (or <code>SLEEP:0</code> to wake) to place the INA226/INA228 ADC "
            "into hardware power-down mode so the sensor itself draws negligible current."
        )
        self.sleep_btn.toggled.connect(self._on_sensor_sleep_toggled)
        hbox.addWidget(self.sleep_btn)

        self.rst_chip_btn = QPushButton("RST Chip")
        self.rst_chip_btn.setToolTip(
            "<b>Hardware Sensor Soft-Reset &amp; I2C Re-Probe</b><br/>"
            "Sends <code>RST_CHIP</code> to reset all INA226/INA228 internal registers, clear alert latches, "
            "and re-initialize the 1 MHz I2C bus."
        )
        self.rst_chip_btn.clicked.connect(self._on_rst_chip_clicked)
        hbox.addWidget(self.rst_chip_btn)

        return bar

    # ---- Hero Oscilloscope Viewport + Soft-Key Strip ----

    def _build_hero_oscilloscope_viewport(self) -> QWidget:
        container = QWidget(self)
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(5)

        plot_frame = QFrame(container)
        plot_frame.setObjectName("ScopeViewportFrame")
        plot_layout = QVBoxLayout(plot_frame)
        plot_layout.setContentsMargins(6, 6, 6, 6)
        plot_layout.setSpacing(0)

        pg.setConfigOptions(antialias=False, useOpenGL=False, background=ObsidianTheme.BG_CANVAS)

        self.y_axis = CurrentYAxisItem(orientation="left")
        self.x_axis = TimeXAxisItem(orientation="bottom")
        self.y_axis.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.x_axis.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

        self.plot_widget = pg.PlotWidget(
            axisItems={"left": self.y_axis, "bottom": self.x_axis},
            background=ObsidianTheme.BG_CANVAS,
        )
        self.plot_widget.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.plot_widget.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self.plot_widget.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontSavePainterState, True)
        self.plot_widget.setToolTip(
            "<b>60 FPS Hardware-Accelerated Current Oscilloscope Viewport</b><br/>"
            "• <b>Hover:</b> Live (Time, Current) crosshair inspection.<br/>"
            "• <b>Drag Amber Line:</b> Adjust hardware/software trigger threshold.<br/>"
            "• <b>Enable Cursors A/B:</b> Drag cyan/violet vertical calipers across a BLE spike to measure "
            "ΔT (ms), ΔI, and integrated Pulse Charge (nAh / µAh)."
        )
        self.plot_item = self.plot_widget.getPlotItem()
        self.plot_item.setContentsMargins(4, 4, 8, 4)
        self.plot_item.showGrid(x=False, y=False)
        self.plot_item.disableAutoRange()
        self.plot_item.setXRange(-self.timebase_s, 0.0, padding=0.0)
        self.plot_item.setYRange(-50.0, 18_000.0, padding=0.0)
        self._applied_x_range = (-self.timebase_s, 0.0)
        self._applied_y_range = (-50.0, 18_000.0)

        for ax_name in ("left", "bottom"):
            ax = self.plot_item.getAxis(ax_name)
            ax.setPen(pg.mkPen(color="#283548", width=1))
            ax.setTextPen(pg.mkPen(color=ObsidianTheme.TEXT_SECONDARY))
            ax.setGrid(False)

        # Ultra-fast 1px opaque graticule path inside ViewBox (avoids full-ViewBox AxisItem repaints)
        self.grid_path_item = QGraphicsPathItem()
        self.grid_path_item.setPen(pg.mkPen(color="#151D2A", width=1))
        self.grid_path_item.setZValue(-10)
        self.plot_item.addItem(self.grid_path_item, ignoreBounds=True)
        self._update_fast_graticule(-self.timebase_s, 0.0, -50.0, 18_000.0)
        self.plot_item.vb.sigRangeChanged.connect(self._on_viewbox_range_changed)
        self._sync_viewbox_mouse_mode()

        self.plot_item.setLabel(
            "left",
            "Current (I)",
            color=ObsidianTheme.TEXT_SECONDARY,
            **{"font-size": "10pt", "font-family": ObsidianTheme.UI_FAMILY},
        )
        self.plot_item.setLabel(
            "bottom",
            "Window Time (Locked to Timebase)",
            color=ObsidianTheme.TEXT_SECONDARY,
            **{"font-size": "10pt", "font-family": ObsidianTheme.UI_FAMILY},
        )

        self._trace_fill_brush = QBrush(QColor(0, 245, 212, 22))

        self.fill_curve = self.plot_item.plot(
            pen=pg.mkPen(None),
            fillLevel=0.0,
            brush=self._trace_fill_brush,
        )
        self.fill_curve.opts["antialias"] = False
        self.fill_curve.curve.opts["antialias"] = False
        self.fill_curve.setZValue(1)

        trace_pen = pg.mkPen(color=ObsidianTheme.TRACE_CYAN, width=1)
        self.trace_curve = self.plot_item.plot(pen=trace_pen)
        self.trace_curve.setClipToView(False)
        self.trace_curve.setDownsampling(auto=False)
        self.trace_curve.opts["antialias"] = False
        self.trace_curve.curve.opts["antialias"] = False
        self.trace_curve.setZValue(5)

        trig_pen = pg.mkPen(color=ObsidianTheme.TRIGGER_AMBER, width=1, style=Qt.PenStyle.DashLine)
        trig_hover_pen = pg.mkPen(color="#FBBF24", width=2)
        self.trigger_line = pg.InfiniteLine(
            pos=self.trigger_level_uA,
            angle=0,
            movable=True,
            pen=trig_pen,
            hoverPen=trig_hover_pen,
            label="TRIG: 150.0 µA",
            labelOpts={
                "position": 0.92,
                "color": QColor("#080B10"),
                "fill": QBrush(QColor(245, 158, 11, 235)),
                "movable": True,
            },
        )
        self.trigger_line.setZValue(12)
        self.trigger_line.sigPositionChanged.connect(self._on_trigger_line_dragged)
        self.plot_item.addItem(self.trigger_line, ignoreBounds=True)

        pretrig_pen = pg.mkPen(color=QColor(245, 158, 11, 130), width=1, style=Qt.PenStyle.DotLine)
        self.pre_trigger_vline = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=False,
            pen=pretrig_pen,
            label="T₀",
            labelOpts={
                "position": 0.06,
                "color": QColor(ObsidianTheme.TRIGGER_AMBER),
                "fill": QBrush(QColor(14, 19, 27, 200)),
            },
        )
        self.pre_trigger_vline.setZValue(8)
        self.pre_trigger_vline.setVisible(False)
        self.plot_item.addItem(self.pre_trigger_vline, ignoreBounds=True)

        self.peak_scatter = pg.ScatterPlotItem(
            size=7,
            pen=pg.mkPen(ObsidianTheme.TRIGGER_AMBER, width=1),
            brush=pg.mkBrush(245, 158, 11, 90),
        )
        self.peak_scatter.setZValue(10)
        self.plot_item.addItem(self.peak_scatter, ignoreBounds=True)

        self.peak_text_item = pg.TextItem(
            text="",
            color=ObsidianTheme.TRIGGER_AMBER,
            anchor=(0.5, 1.25),
            fill=pg.mkBrush(14, 19, 27, 210),
            border=pg.mkPen(245, 158, 11, 110),
        )
        self.peak_text_item.setFont(ObsidianTheme.mono_font(8, bold=True))
        self.peak_text_item.setZValue(11)
        self.plot_item.addItem(self.peak_text_item, ignoreBounds=True)

        self.cursor_region = pg.LinearRegionItem(
            values=(-1.2, -0.5),
            orientation="vertical",
            brush=pg.mkBrush(0, 245, 212, 22),
            pen=pg.mkPen(None),
            movable=False,
        )
        self.cursor_region.setZValue(3)
        self.cursor_region.setVisible(False)
        self.plot_item.addItem(self.cursor_region, ignoreBounds=True)

        self.cursor_a_line = pg.InfiniteLine(
            pos=-1.2,
            angle=90,
            movable=True,
            pen=pg.mkPen(color=ObsidianTheme.TRACE_CYAN, width=1, style=Qt.PenStyle.DashDotLine),
            hoverPen=pg.mkPen(color=ObsidianTheme.TRACE_CYAN, width=2),
            label="CURSOR A",
            labelOpts={
                "position": 0.88,
                "color": QColor("#080B10"),
                "fill": QBrush(QColor(0, 245, 212, 235)),
            },
        )
        self.cursor_a_line.setZValue(14)
        self.cursor_a_line.setVisible(False)
        self.cursor_a_line.sigPositionChanged.connect(self._on_measurement_cursor_moved)
        self.plot_item.addItem(self.cursor_a_line, ignoreBounds=True)

        self.cursor_b_line = pg.InfiniteLine(
            pos=-0.5,
            angle=90,
            movable=True,
            pen=pg.mkPen(color=ObsidianTheme.CURSOR_B_VIOLET, width=1, style=Qt.PenStyle.DashDotLine),
            hoverPen=pg.mkPen(color=ObsidianTheme.CURSOR_B_VIOLET, width=2),
            label="CURSOR B",
            labelOpts={
                "position": 0.82,
                "color": QColor("#080B10"),
                "fill": QBrush(QColor(192, 132, 252, 235)),
            },
        )
        self.cursor_b_line.setZValue(14)
        self.cursor_b_line.setVisible(False)
        self.cursor_b_line.sigPositionChanged.connect(self._on_measurement_cursor_moved)
        self.plot_item.addItem(self.cursor_b_line, ignoreBounds=True)

        cross_pen = pg.mkPen(color=QColor(148, 163, 184, 75), width=1, style=Qt.PenStyle.DotLine)
        self.hover_vline = pg.InfiniteLine(angle=90, movable=False, pen=cross_pen)
        self.hover_hline = pg.InfiniteLine(angle=0, movable=False, pen=cross_pen)
        self.hover_vline.setVisible(False)
        self.hover_hline.setVisible(False)
        self.plot_item.addItem(self.hover_vline, ignoreBounds=True)
        self.plot_item.addItem(self.hover_hline, ignoreBounds=True)

        self.plot_widget.scene().sigMouseMoved.connect(self._on_plot_mouse_moved)

        plot_layout.addWidget(self.plot_widget)

        self.glass_hud = GlassmorphicHUD(self.plot_widget)
        self.glass_hud.move(68, 12)
        self.glass_hud.raise_()

        vbox.addWidget(plot_frame, stretch=1)

        soft_key_strip = self._build_soft_key_control_strip()
        vbox.addWidget(soft_key_strip)

        return container

    def _build_soft_key_control_strip(self) -> QFrame:
        strip = QFrame(self)
        strip.setObjectName("SoftKeyStripFrame")
        strip.setFixedHeight(42)

        hbox = QHBoxLayout(strip)
        hbox.setContentsMargins(8, 4, 8, 4)
        hbox.setSpacing(5)

        tb_lbl = QLabel("TIMEBASE")
        tb_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(tb_lbl)

        self.timebase_group = QButtonGroup(self)
        self.timebase_group.setExclusive(True)
        for idx, (label, seconds) in enumerate(self.TIMEBASE_PRESETS):
            btn = QPushButton(label)
            btn.setObjectName("SegmentedPillButton")
            btn.setCheckable(True)
            if abs(seconds - self.timebase_s) < 1e-6:
                btn.setChecked(True)
            btn.setToolTip(
                f"<b>Horizontal Timebase Window: {label}</b><br/>"
                f"Locks the oscilloscope X-axis width to exactly <code>{label}</code>.<br/>"
                "• <b>5 ms – 500 ms:</b> Edge-triggered DSO mode to inspect individual wake-up bursts.<br/>"
                "• <b>2 s – 60 s:</b> Continuous rolling trend mode with peak-preserving downsampling."
            )
            btn.clicked.connect(lambda checked, s=seconds: self._on_timebase_selected(s))
            self.timebase_group.addButton(btn, idx)
            hbox.addWidget(btn)

        hbox.addWidget(self._make_vdivider())

        vs_lbl = QLabel("VERT")
        vs_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(vs_lbl)

        self.auto_y_btn = QPushButton("AUTO")
        self.auto_y_btn.setObjectName("SegmentedPillButton")
        self.auto_y_btn.setCheckable(True)
        self.auto_y_btn.setChecked(True)
        self.auto_y_btn.setToolTip(
            "<b>Auto-Scale Vertical Y-Axis (With Peak-Hold Hysteresis)</b><br/>"
            "Automatically expands vertical range when current spikes arrive and smoothly adapts "
            "without 60 Hz scale bouncing. Uncheck to enter manual Min/Max µA limits."
        )
        self.auto_y_btn.toggled.connect(self._on_auto_y_toggled)
        hbox.addWidget(self.auto_y_btn)

        self.log_lin_btn = QPushButton("LIN")
        self.log_lin_btn.setObjectName("SegmentedPillButton")
        self.log_lin_btn.setCheckable(True)
        self.log_lin_btn.setChecked(False)
        self.log_lin_btn.setToolTip(
            "<b>Symmetric Logarithmic (LOG) / Linear (LIN) Vertical Scale Toggle</b><br/>"
            "Uses a NaN-proof <code>symlog10(I_µA)</code> transform so <b>2 µA deep sleep</b> and "
            "<b>16+ mA radio TX spikes</b> are clearly visible at the same time across 6 decades."
        )
        self.log_lin_btn.toggled.connect(self._on_log_lin_toggled)
        hbox.addWidget(self.log_lin_btn)

        self.ymin_spin = QDoubleSpinBox(strip)
        self.ymin_spin.setRange(-5_000_000.0, 5_000_000.0)
        self.ymin_spin.setDecimals(0)
        self.ymin_spin.setSingleStep(50.0)
        self.ymin_spin.setValue(-50.0)
        self.ymin_spin.setPrefix("Min ")
        self.ymin_spin.setSuffix(" µA")
        self.ymin_spin.setMaximumWidth(102)
        self.ymin_spin.setEnabled(False)
        self.ymin_spin.setToolTip(
            "<b>Manual Y-Axis Minimum (µA)</b><br/>"
            "Sets bottom vertical scale limit when <code>AUTO</code> is unchecked."
        )
        self.ymin_spin.valueChanged.connect(self._on_manual_ylim_changed)
        hbox.addWidget(self.ymin_spin)

        self.ymax_spin = QDoubleSpinBox(strip)
        self.ymax_spin.setRange(-5_000_000.0, 5_000_000.0)
        self.ymax_spin.setDecimals(0)
        self.ymax_spin.setSingleStep(500.0)
        self.ymax_spin.setValue(18_000.0)
        self.ymax_spin.setPrefix("Max ")
        self.ymax_spin.setSuffix(" µA")
        self.ymax_spin.setMaximumWidth(110)
        self.ymax_spin.setEnabled(False)
        self.ymax_spin.setToolTip(
            "<b>Manual Y-Axis Maximum (µA)</b><br/>"
            "Sets top vertical scale limit when <code>AUTO</code> is unchecked (e.g., 500 µA to zoom into sleep floor)."
        )
        self.ymax_spin.valueChanged.connect(self._on_manual_ylim_changed)
        hbox.addWidget(self.ymax_spin)

        hbox.addWidget(self._make_vdivider())

        self.cursors_btn = QPushButton("CURSORS A/B")
        self.cursors_btn.setObjectName("SegmentedPillButton")
        self.cursors_btn.setCheckable(True)
        self.cursors_btn.setToolTip(
            "<b>Interactive Dual Measurement Calipers (Cursor A &amp; Cursor B)</b><br/>"
            "Places two draggable vertical cursors on the plot to measure exact pulse width <b>ΔT (ms)</b>, "
            "<b>ΔI</b>, window <b>I_avg</b>, <b>I_peak</b>, integrated <b>Pulse Charge (nAh / µAh)</b>, and "
            "window-projected Battery Life."
        )
        self.cursors_btn.toggled.connect(self._on_cursors_toggled)
        hbox.addWidget(self.cursors_btn)

        hbox.addStretch(1)
        hbox.addWidget(self._make_vdivider())

        trig_lbl = QLabel("TRIG")
        trig_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(trig_lbl)

        trig_tips = {
            "RUN": (
                "<b>▶ PLAY (Live Continuous / Auto-Triggered Sweep)</b><br/>"
                "Continuously streams and updates the live oscilloscope waveform. Locks onto trigger "
                "crossings on fast timebases (≤ 500 ms) and rolls smoothly on long timebases."
            ),
            "FREEZE": (
                "<b>⏸ PAUSE (Freeze / Hold Display)</b><br/>"
                "Pauses the oscilloscope display and holds the current waveform stationary on screen "
                "so you can inspect pulses with Cursor A &amp; Cursor B or zoom scales."
            ),
            "SINGLE": (
                "<b>⚡ SINGLE (Single-Shot Full-Window Capture)</b><br/>"
                "Arms the trigger and waits for the signal to cross the amber TRIG line. Once triggered, "
                "records the signal for the exact duration of the current screen timebase and automatically pauses."
            ),
        }

        trig_labels = {
            "RUN": "▶ PLAY",
            "FREEZE": "⏸ PAUSE",
            "SINGLE": "⚡ SINGLE",
        }

        self.trig_mode_group = QButtonGroup(self)
        self.trig_mode_group.setExclusive(True)
        self.trig_mode_buttons: dict[str, QPushButton] = {}
        for idx, mode in enumerate(("RUN", "FREEZE", "SINGLE")):
            btn = QPushButton(trig_labels[mode])
            btn.setObjectName("TriggerSegmentedButton")
            btn.setCheckable(True)
            btn.setToolTip(trig_tips[mode])
            if mode == "RUN":
                btn.setChecked(True)
            btn.clicked.connect(lambda checked, m=mode: self._on_trigger_mode_selected(m))
            self.trig_mode_group.addButton(btn, idx)
            self.trig_mode_buttons[mode] = btn
        self.trig_mode_buttons["PLAY"] = self.trig_mode_buttons["RUN"]
        self.trig_mode_buttons["PAUSE"] = self.trig_mode_buttons["FREEZE"]
        for mode in ("RUN", "FREEZE", "SINGLE"):
            hbox.addWidget(self.trig_mode_buttons[mode])

        self.edge_btn = QPushButton("↗ RISING")
        self.edge_btn.setObjectName("TriggerSegmentedButton")
        self.edge_btn.setCheckable(True)
        self.edge_btn.setChecked(True)
        self.edge_btn.setToolTip(
            "<b>Trigger Edge Slope Polarity (Rising ↗ / Falling ↘)</b><br/>"
            "• <b>↗ RISING:</b> Triggers when current rises across the amber TRIG threshold (wake-up start).<br/>"
            "• <b>↘ FALLING:</b> Triggers when current falls below the TRIG threshold (return to sleep)."
        )
        self.edge_btn.toggled.connect(self._on_trigger_edge_toggled)
        hbox.addWidget(self.edge_btn)

        pre_lbl = QLabel("PRE")
        pre_lbl.setObjectName("ControlGroupLabel")
        hbox.addWidget(pre_lbl)

        self.pretrig_slider = QSlider(Qt.Orientation.Horizontal, strip)
        self.pretrig_slider.setRange(5, 90)
        self.pretrig_slider.setValue(25)
        self.pretrig_slider.setFixedWidth(62)
        self.pretrig_slider.setToolTip(
            "<b>Pre-Trigger History Percentage (5% – 90%)</b><br/>"
            "Controls how much waveform history before the trigger point <i>T₀</i> is visible on screen "
            "(e.g., 25% shows pre-wakeup baseline on the left quarter of the plot)."
        )
        self.pretrig_slider.valueChanged.connect(self._on_pretrigger_changed)
        hbox.addWidget(self.pretrig_slider)

        self.pretrig_val_lbl = QLabel("25%")
        self.pretrig_val_lbl.setFont(ObsidianTheme.mono_font(9, bold=True))
        self.pretrig_val_lbl.setStyleSheet(f"color: {ObsidianTheme.TRIGGER_AMBER}; min-width: 28px;")
        hbox.addWidget(self.pretrig_val_lbl)

        return strip

    # ---- Bottom Bento Telemetry & Battery Runway Dock (6 KPI Cards + Battery Profiler) ----

    def _build_bottom_bento_dock(self) -> QWidget:
        dock = QWidget(self)
        hbox = QHBoxLayout(dock)
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(6)

        self.card_live = KPIMetricCard(
            title="LIVE CURRENT",
            accent_hex=ObsidianTheme.TRACE_CYAN,
            initial_value="0.00",
            initial_unit="µA",
            subtitle="Tare: +0.0 µA • NORM",
            tooltip_text=(
                "<b>Instantaneous Live Current (<i>I_inst</i>)</b><br/>"
                "Real-time current from the latest packet batch after R_shunt scaling, "
                "polarity inversion, and 200-sample Tare offset subtraction."
            ),
            parent=dock,
        )
        self.card_peak = KPIMetricCard(
            title="PEAK MAX (I_peak)",
            accent_hex=ObsidianTheme.TRIGGER_AMBER,
            initial_value="0.00",
            initial_unit="µA",
            subtitle="Crest Factor: 1.0x",
            tooltip_text=(
                "<b>Maximum Captured Peak Current (<i>I_peak</i>)</b><br/>"
                "Highest single-sample current transient observed since last Reset, plus "
                "<b>Crest Factor</b> (<i>I_peak / I_avg</i>) and ADC saturation detection."
            ),
            parent=dock,
        )
        self.card_avg = KPIMetricCard(
            title="TRUE AVERAGE (I_avg)",
            accent_hex=ObsidianTheme.AVG_SKY,
            initial_value="0.00",
            initial_unit="µA",
            subtitle="R_shunt: 3.300 Ω • Avg",
            tooltip_text=(
                "<b>Exact Time-Weighted Average Current (<i>I_avg</i>)</b><br/>"
                "Computed via 64-bit integration <code>∑(I_k × dt_k) / ∑(dt_k)</code> across all samples. "
                "Used directly to project Estimated Battery Life."
            ),
            parent=dock,
        )
        self.card_charge = KPIMetricCard(
            title="CHARGE & ENERGY",
            accent_hex=ObsidianTheme.CHARGE_EMERALD,
            initial_value="0.000",
            initial_unit="µAh",
            subtitle="0.00 µWh • 00:00",
            tooltip_text=(
                "<b>Cumulative Consumed Charge (µAh / mAh) &amp; Energy (mWh)</b><br/>"
                "Continuous float64 Coulomb integration <code>∑(I × dt) / 3.6e9</code> paired with "
                "real-time energy integration <code>∑(I × VBUS × dt)</code> and test duration."
            ),
            parent=dock,
        )
        self.card_vbus = KPIMetricCard(
            title="VOLTAGE (VBUS)",
            accent_hex="#818CF8",
            initial_value="3.300",
            initial_unit="V",
            subtitle="Min Droop: 3.300 V",
            tooltip_text=(
                "<b>Battery Bus Voltage (VBUS) &amp; Minimum Droop (<i>V_min</i>)</b><br/>"
                "Measured once per 80-sample frame via triggered bus conversion. "
                "Tracks <b>Min Droop (<i>V_min</i>)</b> to catch coin-cell brownouts during radio TX spikes."
            ),
            parent=dock,
        )
        self.card_power = KPIMetricCard(
            title="POWER & TEMP",
            accent_hex=ObsidianTheme.CURSOR_B_VIOLET,
            initial_value="0.00",
            initial_unit="µW",
            subtitle="Temp: 25.0 °C • Drop: 0.0%",
            tooltip_text=(
                "<b>Instantaneous Power (<i>P = I × VBUS</i>), Die Temp &amp; Packet Integrity</b><br/>"
                "Displays live power in µW/mW, sensor die temperature (°C on INA228), and "
                "921.6 kbps UART CRC-16 packet drop percentage."
            ),
            parent=dock,
        )

        hbox.addWidget(self.card_live, stretch=2)
        hbox.addWidget(self.card_peak, stretch=2)
        hbox.addWidget(self.card_avg, stretch=2)
        hbox.addWidget(self.card_charge, stretch=2)
        hbox.addWidget(self.card_vbus, stretch=2)
        hbox.addWidget(self.card_power, stretch=2)

        self.battery_card = BatteryGaugeWidget(dock)
        hbox.addWidget(self.battery_card, stretch=6)

        return dock

    # =========================================================================
    # INTERACTIVE CONTROLS & HARDWARE REGISTER COMMAND HANDLERS
    # =========================================================================

    def _populate_com_ports(self) -> None:
        current_selection = self.port_combo.currentText()
        self.port_combo.clear()

        usb_ports = []
        other_ports = []
        for p in serial.tools.list_ports.comports():
            hwid_upper = (p.hwid or "").upper()
            desc_upper = (p.description or "").upper()
            desc = f"{p.device} — {p.description}" if p.description else p.device
            if "BTHENUM" in hwid_upper or "BLUETOOTH" in desc_upper:
                other_ports.append((desc, p.device))
            else:
                usb_ports.append((desc, p.device))

        for desc, dev in usb_ports:
            self.port_combo.addItem(desc, userData=dev)

        self.port_combo.addItem(SerialDAQWorker.SIM_PORT_INA226, userData=SerialDAQWorker.SIM_PORT_INA226)
        self.port_combo.addItem(SerialDAQWorker.SIM_PORT_INA228, userData=SerialDAQWorker.SIM_PORT_INA228)

        for desc, dev in other_ports:
            self.port_combo.addItem(desc, userData=dev)

        if current_selection:
            idx = self.port_combo.findText(current_selection)
            if idx >= 0:
                self.port_combo.setCurrentIndex(idx)

    def _toggle_connection(self) -> None:
        if self.worker.isRunning():
            self.worker.stop_worker()
            return

        port_data = self.port_combo.currentData()
        if not port_data:
            port_data = self.port_combo.currentText().split("—")[0].strip()

        self._log_loaded_mode = False
        self._reset_auto_y_state()
        self._vis_time = np.empty(0, dtype=np.float64)
        self._vis_curr_uA = np.empty(0, dtype=np.float64)
        self._vis_dt_us = np.empty(0, dtype=np.float64)
        self._vis_origin_s = 0.0
        self._vis_x_range = (-self.timebase_s, 0.0)
        if self.trigger_mode == "FREEZE":
            self.trigger_mode = "RUN"
            self.trig_mode_buttons["RUN"].setChecked(True)

        self.engine.reset_all()
        baud = int(self.baud_combo.currentData() or 921_600)
        self.worker.configure_connection(str(port_data), baudrate=baud)
        self.worker.set_r_shunt(self.rshunt_spin.value())
        self.worker.set_invert_polarity(self.polarity_btn.isChecked())
        # Sync current UI ADC filter & PGA range to ESP32 immediately upon opening port
        vshct_idx = int(self.conv_combo.currentData() or 0)
        avg_idx = int(self.avg_combo.currentData() or 0)
        self.worker.send_command(f"CFG:{vshct_idx},{avg_idx}")
        self.worker.send_command(f"RANGE:{1 if self.range_btn.isChecked() else 0}")
        self.worker.start()

    def _on_daq_status_changed(self, connected: bool, port_info: str) -> None:
        self.connect_btn.setText("DISCONNECT" if connected else "CONNECT")
        self.connect_btn.setProperty("connected", "true" if connected else "false")
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        self.port_combo.setEnabled(not connected)
        self.refresh_btn.setEnabled(not connected)
        self.baud_combo.setEnabled(not connected)
        if connected:
            baud = int(self.baud_combo.currentData() or 921_600)
            self.statusBar().showMessage(f"Connected to {port_info} @ {baud:,} baud (491-byte frame protocol)", 5000)

    def _on_daq_error(self, msg: str) -> None:
        self.statusBar().showMessage(msg, 6000)

    def _on_hw_message_received(self, msg: str) -> None:
        self.statusBar().showMessage(f"ESP32 Hardware: {msg}", 5000)

    # ---- Hardware Sensor Mode & Filter Handlers ----

    def _on_spike_hunt_clicked(self) -> None:
        self.spike_hunt_btn.setChecked(True)
        self.deep_sleep_btn.setChecked(False)
        self._updating_adc_combos = True
        self.conv_combo.setCurrentIndex(0)  # 140us / 50us
        self.avg_combo.setCurrentIndex(0)   # AVG 1x
        self._updating_adc_combos = False
        self.worker.send_command("CFG:0,0")
        self.statusBar().showMessage("Sent CFG:0,0 — Spike Hunt Mode (Fastest ADC Conversion, AVG=1x)", 4000)

    def _on_deep_sleep_clicked(self) -> None:
        self.deep_sleep_btn.setChecked(True)
        self.spike_hunt_btn.setChecked(False)
        self._updating_adc_combos = True
        self.conv_combo.setCurrentIndex(4)  # 1.10ms / 540us
        self.avg_combo.setCurrentIndex(2)   # AVG 16x
        self._updating_adc_combos = False
        self.worker.send_command("CFG:4,2")
        self.statusBar().showMessage("Sent CFG:4,2 — Deep Sleep Mode (1.1ms Conversion, AVG=16x hardware filter)", 4000)

    def _on_manual_adc_cfg_changed(self) -> None:
        if self._updating_adc_combos:
            return
        vshct = int(self.conv_combo.currentData() or 0)
        avg = int(self.avg_combo.currentData() or 0)
        self.spike_hunt_btn.setChecked(vshct == 0 and avg == 0)
        self.deep_sleep_btn.setChecked(vshct == 4 and avg == 2)
        self.worker.send_command(f"CFG:{vshct},{avg}")
        self.statusBar().showMessage(f"Sent CFG:{vshct},{avg} to sensor ADC", 4000)

    def _on_range_toggled(self, hi_res: bool) -> None:
        self.range_btn.setText("Gain: ±40.96mV (Hi-Res)" if hi_res else "Gain: ±163.84mV (Hi-Peak)")
        val = 1 if hi_res else 0
        self.worker.send_command(f"RANGE:{val}")
        self.statusBar().showMessage(
            f"Sent RANGE:{val} — {'±40.96 mV High-Resolution' if hi_res else '±163.84 mV High-Peak'} PGA range",
            4000,
        )

    def _on_set_alert_clicked(self) -> None:
        limit_mA = self.alert_spin.value()
        r_shunt = self.rshunt_spin.value()
        # V_shunt (uV) = I (mA) * R (Ohm) * 1000
        shunt_uv = int(round(max(0.0, limit_mA * r_shunt * 1000.0)))
        self.engine.hw_alert_latched = False
        self.worker.send_command(f"ALERT_UV:{shunt_uv}")
        if shunt_uv == 0:
            self.statusBar().showMessage("Sent ALERT_UV:0 — Hardware over-current comparator disabled", 4000)
        else:
            self.statusBar().showMessage(
                f"Sent ALERT_UV:{shunt_uv} ({limit_mA:0.2f} mA @ {r_shunt:0.3f} Ω)",
                4000,
            )

    def _on_sensor_sleep_toggled(self, sleeping: bool) -> None:
        self.sleep_btn.setText("Sensor Wake (Active)" if sleeping else "Sensor Sleep (2µA)")
        val = 1 if sleeping else 0
        self.worker.send_command(f"SLEEP:{val}")
        self.statusBar().showMessage(
            f"Sent SLEEP:{val} — Sensor {'entered 2µA power-down mode' if sleeping else 'resumed continuous shunt conversion'}",
            4000,
        )

    def _on_rst_chip_clicked(self) -> None:
        self.engine.hw_alert_latched = False
        self._updating_adc_combos = True
        self.conv_combo.setCurrentIndex(0)
        self.avg_combo.setCurrentIndex(0)
        self._updating_adc_combos = False
        self.spike_hunt_btn.setChecked(True)
        self.deep_sleep_btn.setChecked(False)
        self.sleep_btn.blockSignals(True)
        self.sleep_btn.setChecked(False)
        self.sleep_btn.setText("Sensor Sleep (2µA)")
        self.sleep_btn.blockSignals(False)
        self.worker.send_command("RST_CHIP")
        self.statusBar().showMessage("Sent RST_CHIP — Re-initializing INA226/INA228 registers on 1 MHz I2C bus", 4000)

    def _on_rec_stream_toggled(self, checked: bool) -> None:
        if checked:
            default_name = f"stream_rec_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            out_path = str(Path.cwd() / default_name)
            meta = (
                f"Obsidian Precision Lab 921.6kbps Direct-to-Disk Stream | "
                f"Chip={self.worker.chip_label(self.worker.chip_id)} | R_shunt={self.rshunt_spin.value():.3f} Ohm"
            )
            self.engine.disk_streamer.start(out_path, metadata_header=meta)
            self.rec_btn.setText("■ STOP REC (0 pts)")
            self.statusBar().showMessage(f"Direct-to-Disk Recording started -> {out_path}", 6000)
        else:
            written = self.engine.disk_streamer.stop()
            saved_path = self.engine.disk_streamer.file_path
            self.rec_btn.setText("● REC STREAM TO CSV")
            self.statusBar().showMessage(
                f"Direct-to-Disk Recording stopped — Flushed {written:,} samples to {saved_path}",
                6000,
            )

    # ---- Calibration & Viewport Controls ----

    def _update_fast_graticule(self, x_min: float, x_max: float, y_min: float, y_max: float) -> None:
        """Build a lightweight 8x6 division graticule path inside ViewBox (0.04 ms paint cost)."""
        path = QPainterPath()
        dx = (x_max - x_min) / 8.0
        for k in range(1, 8):
            xv = x_min + k * dx
            path.moveTo(xv, y_min)
            path.lineTo(xv, y_max)
        dy = (y_max - y_min) / 6.0
        for k in range(1, 6):
            yv = y_min + k * dy
            path.moveTo(x_min, yv)
            path.lineTo(x_max, yv)
        self.grid_path_item.setPath(path)

    def _sync_viewbox_mouse_mode(self) -> None:
        """
        Lock X-axis mouse pan/zoom during live sweep (PLAY/SINGLE) so dragging
        the trigger line or scrolling never pushes the live waveform into a corner.
        Unlock full X/Y pan & zoom when PAUSED (FREEZE) for deep pulse inspection.
        """
        if not hasattr(self, "plot_item"):
            return
        if self.trigger_mode == "FREEZE":
            self.plot_item.vb.setMouseEnabled(x=True, y=True)
        else:
            self.plot_item.vb.setMouseEnabled(x=False, y=False)

    def _on_viewbox_range_changed(self, _vb, ranges) -> None:
        if self._updating_viewbox_range:
            return
        if ranges and len(ranges) == 2:
            xr, yr = ranges[0], ranges[1]
            if (
                math.isfinite(xr[0])
                and math.isfinite(xr[1])
                and xr[1] > xr[0]
                and math.isfinite(yr[0])
                and math.isfinite(yr[1])
                and yr[1] > yr[0]
            ):
                self._update_fast_graticule(float(xr[0]), float(xr[1]), float(yr[0]), float(yr[1]))

    def _reset_auto_y_state(self) -> None:
        self._auto_y_low = None
        self._auto_y_high = None
        self._auto_y_shrink_frames = 0
        self._freeze_dirty = True

    def _on_polarity_toggled(self, checked: bool) -> None:
        self.polarity_btn.setText("POLARITY: INV" if checked else "POLARITY: NORM")
        self.worker.set_invert_polarity(checked)
        self.engine.invert_existing_data()
        if len(self._vis_curr_uA) > 0:
            self._vis_curr_uA = -self._vis_curr_uA
        self._reset_auto_y_state()
        self._kpi_tick_counter = 0
        self._render_frame_60fps()

    def _on_rshunt_changed(self, new_r: float) -> None:
        clean_r = max(0.0001, float(new_r))
        old_r = getattr(self, "_prev_rshunt_ohm", clean_r)
        self._prev_rshunt_ohm = clean_r
        self.worker.set_r_shunt(clean_r)
        if old_r > 0.0 and abs(clean_r - old_r) > 1e-9:
            scale = old_r / clean_r
            self.engine.rescale_existing_data(scale)
            if len(self._vis_curr_uA) > 0:
                self._vis_curr_uA = self._vis_curr_uA * scale
            self._reset_auto_y_state()
            self._kpi_tick_counter = 0
            self._render_frame_60fps()

    def _on_tare_clicked(self) -> None:
        self.worker.request_tare(200)
        self.tare_btn.setText("TARING...")

    def _on_tare_completed(self, offset_uA: float) -> None:
        self.tare_btn.setText(f"TARE: {offset_uA:+0.1f} µA")

    def _on_reset_counters(self) -> None:
        self.engine.reset_counters_only()
        self._reset_auto_y_state()
        self._kpi_tick_counter = 0

    def _on_timebase_selected(self, seconds: float) -> None:
        self.timebase_s = seconds
        self._reset_auto_y_state()
        if self._log_loaded_mode:
            t_all, i_all, dt_all = self.engine.export_all_chronological()
            if len(t_all) > 1:
                t_end = float(t_all[-1])
                t0 = max(float(t_all[0]), t_end - seconds)
                idx0 = int(np.searchsorted(t_all, t0, side="left"))
                self._vis_time = t_all[idx0:]
                self._vis_curr_uA = i_all[idx0:]
                self._vis_dt_us = dt_all[idx0:]
                self._vis_origin_s = float(self._vis_time[0])
                span = max(seconds, float(self._vis_time[-1] - self._vis_time[0]))
                self._vis_x_range = (0.0, span)
        elif self.trigger_mode == "FREEZE":
            t_win, i_win, dt_win = self.engine.get_recent_window(seconds)
            if len(t_win) >= 2:
                self._vis_time = t_win.copy()
                self._vis_curr_uA = i_win.copy()
                self._vis_dt_us = dt_win.copy()
                self._vis_origin_s = float(t_win[-1])
                self._vis_x_range = (-seconds, 0.0)
                self.pre_trigger_vline.setVisible(False)
                self._freeze_dirty = True
                self._draw_waveform_arrays(self._vis_time, self._vis_curr_uA)
        else:
            self._vis_x_range = (-seconds, 0.0)
            self._updating_viewbox_range = True
            try:
                self.plot_item.setXRange(-seconds, 0.0, padding=0.0)
            finally:
                self._updating_viewbox_range = False
            self._applied_x_range = (-seconds, 0.0)
            self._update_fast_graticule(-seconds, 0.0, self._applied_y_range[0], self._applied_y_range[1])

        if self.cursors_enabled:
            x0, x1 = self._vis_x_range
            span = max(1e-6, x1 - x0)
            self.cursor_a_line.setValue(x0 + 0.30 * span)
            self.cursor_b_line.setValue(x0 + 0.65 * span)

    def _on_auto_y_toggled(self, checked: bool) -> None:
        self.auto_scale_y = checked
        self.ymin_spin.setEnabled(not checked)
        self.ymax_spin.setEnabled(not checked)
        self._reset_auto_y_state()
        self._sync_viewbox_mouse_mode()

    def _on_log_lin_toggled(self, checked: bool) -> None:
        self.symlog_y = checked
        self.log_lin_btn.setText("LOG" if checked else "LIN")
        self.y_axis.set_symlog_mode(checked)
        self._reset_auto_y_state()

        self._updating_trigger_line = True
        y_pos = float(symlog_forward(self.trigger_level_uA)) if checked else self.trigger_level_uA
        self.trigger_line.setValue(y_pos)
        self._updating_trigger_line = False

    def _on_manual_ylim_changed(self) -> None:
        self.manual_ymin_uA = self.ymin_spin.value()
        self.manual_ymax_uA = max(self.manual_ymin_uA + 1.0, self.ymax_spin.value())
        self._freeze_dirty = True

    def _on_trigger_line_dragged(self) -> None:
        if self._updating_trigger_line:
            return
        raw_y = float(self.trigger_line.value())
        self.trigger_level_uA = float(symlog_inverse(raw_y)) if self.symlog_y else raw_y
        now = time.perf_counter()
        if now - self._last_trig_drag_hud_ts >= 0.025:
            self._last_trig_drag_hud_ts = now
            new_lbl = f"TRIG: {format_current_inline(self.trigger_level_uA)}"
            if new_lbl != self._last_trig_label_text:
                self._last_trig_label_text = new_lbl
                self.trigger_line.label.setFormat(new_lbl)
            self.glass_hud.set_crosshair_readout(self._last_hover_time, self._last_hover_uA, self.trigger_level_uA)

    def _on_trigger_mode_selected(self, mode: str) -> None:
        if mode == "PLAY":
            mode = "RUN"
        elif mode == "PAUSE":
            mode = "FREEZE"

        self.trigger_mode = mode
        self._sync_viewbox_mouse_mode()
        if mode == "SINGLE":
            self._freeze_dirty = True
            self._log_loaded_mode = False
            self.single_armed = True
            self.single_trigger_time_s = float(self.engine.cursor_time_s)
            self.single_latched_trig_time_s = None
            self.statusBar().showMessage(
                f"SINGLE Armed — Waiting for {'Rising ↗' if self.trigger_rising else 'Falling ↘'} trigger crossing at {format_current_inline(self.trigger_level_uA)} (Window: {format_time_delta(self.timebase_s)})...",
                5000,
            )
        elif mode == "FREEZE":
            self.single_armed = False
            self.single_trigger_time_s = None
            self.single_latched_trig_time_s = None
            if len(self._vis_time) == 0:
                t_win, i_win, dt_win = self.engine.get_recent_window(self.timebase_s)
                if len(t_win) >= 2:
                    self._vis_time = t_win.copy()
                    self._vis_curr_uA = i_win.copy()
                    self._vis_dt_us = dt_win.copy()
                    self._vis_origin_s = float(t_win[-1])
                    self._vis_x_range = (-self.timebase_s, 0.0)
                    self._freeze_dirty = True
            self.statusBar().showMessage("Oscilloscope Display Paused (Hold — Mouse Zoom/Pan Enabled).", 4000)
        else:
            self._freeze_dirty = True
            self._log_loaded_mode = False
            self.single_armed = False
            self.single_trigger_time_s = None
            self.single_latched_trig_time_s = None
            self._last_rendered_data_version = -1
            self.statusBar().showMessage("Oscilloscope Live Sweep Resumed (Play).", 4000)

    def _on_trigger_edge_toggled(self, rising: bool) -> None:
        self.trigger_rising = rising
        self.edge_btn.setText("↗ RISING" if rising else "↘ FALLING")

    def _on_pretrigger_changed(self, val: int) -> None:
        self.pre_trigger_pct = float(val)
        self.pretrig_val_lbl.setText(f"{val}%")

    def _on_cursors_toggled(self, enabled: bool) -> None:
        self.cursors_enabled = enabled
        self.cursor_a_line.setVisible(enabled)
        self.cursor_b_line.setVisible(enabled)
        self.cursor_region.setVisible(enabled)

        if enabled:
            x0, x1 = self._vis_x_range
            span = max(1e-6, x1 - x0)
            self.cursor_a_line.setValue(x0 + 0.32 * span)
            self.cursor_b_line.setValue(x0 + 0.68 * span)
            self._update_cursor_calipers()
        else:
            self._cursor_window_avg_uA = None
            self.glass_hud.set_caliper_readout(False)

    def _on_measurement_cursor_moved(self) -> None:
        if not self.cursors_enabled:
            return
        self._update_cursor_calipers()

    def _update_cursor_calipers(self) -> None:
        ta = float(self.cursor_a_line.value())
        tb = float(self.cursor_b_line.value())
        self.cursor_region.setRegion((min(ta, tb), max(ta, tb)))

        n_pts = len(self._vis_time)
        if n_pts < 2:
            self.glass_hud.set_caliper_readout(True, dt_s=tb - ta)
            return

        # Zero-allocation O(log N) binary search in self._vis_time
        t_orig = self._vis_origin_s
        t_arr = self._vis_time
        i_arr = self._vis_curr_uA
        dt_arr = self._vis_dt_us

        ta_abs = ta + t_orig
        tb_abs = tb + t_orig
        idx_a = min(n_pts - 1, max(0, int(np.searchsorted(t_arr, ta_abs))))
        idx_b = min(n_pts - 1, max(0, int(np.searchsorted(t_arr, tb_abs))))
        ia = float(i_arr[idx_a])
        ib = float(i_arr[idx_b])
        dt_s = tb - ta
        di_uA = ib - ia

        t_low_abs, t_high_abs = (ta_abs, tb_abs) if ta_abs <= tb_abs else (tb_abs, ta_abs)
        idx0 = int(np.searchsorted(t_arr, t_low_abs, side="left"))
        idx1 = int(np.searchsorted(t_arr, t_high_abs, side="right"))

        if idx1 > idx0:
            sub_i = i_arr[idx0:idx1]
            sub_dt = dt_arr[idx0:idx1]
            dt_sum = float(np.sum(sub_dt))
            i_dt_sum = float(np.sum(sub_i * sub_dt))
            avg_uA = (i_dt_sum / dt_sum) if dt_sum > 0.0 else float(np.mean(sub_i))
            peak_uA = float(np.max(sub_i))
            charge_uAh = i_dt_sum / 3_600_000_000.0
        else:
            avg_uA = 0.5 * (ia + ib)
            peak_uA = max(ia, ib)
            charge_uAh = (avg_uA * abs(dt_s)) / 3600.0

        self._cursor_window_avg_uA = avg_uA
        self.cursor_a_line.label.setFormat(f"A: {format_current_inline(ia)}")
        self.cursor_b_line.label.setFormat(f"B: {format_current_inline(ib)}")

        self.glass_hud.set_caliper_readout(
            enabled=True,
            dt_s=dt_s,
            di_uA=di_uA,
            avg_uA=avg_uA,
            peak_uA=peak_uA,
            charge_uAh=charge_uAh,
        )

    def _on_plot_mouse_moved(self, scene_pos) -> None:
        now = time.perf_counter()
        if now - self._last_mouse_move_ts < 0.016:
            return
        self._last_mouse_move_ts = now

        vb = self.plot_item.vb
        if not self.plot_item.sceneBoundingRect().contains(scene_pos):
            self.hover_vline.setVisible(False)
            self.hover_hline.setVisible(False)
            return

        mouse_pt = vb.mapSceneToView(scene_pos)
        t_val = float(mouse_pt.x())
        y_val = float(mouse_pt.y())
        if not math.isfinite(t_val) or not math.isfinite(y_val):
            return
        i_uA = float(symlog_inverse(y_val)) if self.symlog_y else y_val

        n_pts = len(self._vis_time)
        if n_pts > 1:
            t_abs = t_val + self._vis_origin_s
            if self._vis_time[0] <= t_abs <= self._vis_time[-1]:
                idx = min(n_pts - 1, max(0, int(np.searchsorted(self._vis_time, t_abs))))
                i_uA = float(self._vis_curr_uA[idx])
                y_val = float(symlog_forward(i_uA)) if self.symlog_y else i_uA

        self.hover_vline.setPos(t_val)
        self.hover_hline.setPos(y_val)
        self.hover_vline.setVisible(True)
        self.hover_hline.setVisible(True)

        self._last_hover_time = t_val
        self._last_hover_uA = i_uA
        self.glass_hud.set_crosshair_readout(t_val, i_uA, self.trigger_level_uA)

    # =========================================================================
    # THREAD 2: HIGH-SPEED RENDERER & TRIGGER ENGINE
    # =========================================================================

    def _find_trigger_crossing(
        self,
        t_arr: np.ndarray,
        i_arr: np.ndarray,
        min_time_s: Optional[float] = None,
    ) -> Optional[int]:
        if len(i_arr) < 16:
            return None

        level = self.trigger_level_uA
        if self.trigger_rising:
            crossings = np.flatnonzero((i_arr[:-1] < level) & (i_arr[1:] >= level)) + 1
        else:
            crossings = np.flatnonzero((i_arr[:-1] > level) & (i_arr[1:] <= level)) + 1

        if len(crossings) == 0:
            return None

        pre_s = self.timebase_s * (self.pre_trigger_pct / 100.0)
        post_s = self.timebase_s - pre_s
        t_start = float(t_arr[0])
        t_end = float(t_arr[-1])

        valid_mask = (t_arr[crossings] - pre_s >= t_start) & (t_arr[crossings] + post_s <= t_end)
        if min_time_s is not None:
            valid_mask &= (t_arr[crossings] >= min_time_s)

        valid_crossings = crossings[valid_mask]
        if len(valid_crossings) == 0:
            return None

        return int(valid_crossings[0]) if self.single_armed else int(valid_crossings[-1])

    def _render_frame_60fps(self) -> None:
        self._kpi_tick_counter += 1
        update_kpis = (self._kpi_tick_counter % 4 == 1)

        if update_kpis:
            connected = self.worker.connected
            chip_id = 0xFF if self._log_loaded_mode else self.worker.chip_id
            chip_name = self.worker.chip_label(chip_id)
            rate_hz = self.engine.sample_rate_hz
            live_uA = self.engine.live_uA
            peak_uA = self.engine.peak_uA
            avg_uA = self.engine.avg_uA
            total_uAh = self.engine.total_uAh
            total_mWh = self.engine.total_mWh
            vbus_v = self.engine.vbus_v
            vbus_min_v = self.engine.vbus_min_v
            power_mw = self.engine.power_mw
            die_temp_c = self.engine.die_temp_c
            status_flags = self.engine.status_flags
            elapsed_s = self.engine.accum_dt_us * 1e-6
            clipped = self.engine.clip_detected

            self.status_pill.set_status(
                connected=connected,
                chip_name=chip_name,
                rate_hz=rate_hz,
                frozen=(self.trigger_mode == "FREEZE"),
                single_armed=self.single_armed,
                clipped=clipped,
                log_loaded=self._log_loaded_mode,
                status_flags=status_flags,
            )

            # Update Hardware Alert Indicator Badge
            hw_alert_active = bool(status_flags & STATUS_BIT_HW_ALERT) or self.engine.hw_alert_latched
            prev_alert_prop = self.hw_alert_badge.property("alert") == "true"
            if hw_alert_active != prev_alert_prop:
                self.hw_alert_badge.setProperty("alert", "true" if hw_alert_active else "false")
                self.hw_alert_badge.setText("HW ALERT TRIGGERED" if hw_alert_active else "HW ALERT: OK")
                self.hw_alert_badge.style().unpolish(self.hw_alert_badge)
                self.hw_alert_badge.style().polish(self.hw_alert_badge)

            # Update Direct-to-Disk REC button counter if recording
            if self.engine.disk_streamer.is_recording:
                rec_pts = self.engine.disk_streamer.samples_written
                self.rec_btn.setText(f"■ STOP REC ({rec_pts:,})")

            # Update 6 Hero KPI Metric Cards (throttled to ~10 Hz so digits are readable & zero window-wide repaint lag)
            live_val, live_unit = format_current_si(live_uA)
            tare_uA = self.worker.get_tare_offset_uA()
            pol_str = "INV" if self.polarity_btn.isChecked() else "NORM"
            self.card_live.set_metric(
                live_val,
                live_unit,
                f"Tare: {tare_uA:+0.1f}µA • {pol_str}",
            )

            pk_val, pk_unit = format_current_si(peak_uA)
            crest = (peak_uA / avg_uA) if avg_uA > 0.1 else 1.0
            pk_sub = "SATURATION / CLIP!" if clipped else f"Crest Factor: {crest:0.1f}x"
            self.card_peak.set_metric(pk_val, pk_unit, pk_sub)

            avg_val, avg_unit = format_current_si(avg_uA)
            self.card_avg.set_metric(
                avg_val,
                avg_unit,
                f"R_shunt: {self.rshunt_spin.value():0.3f} Ω • Avg",
            )

            q_val, q_unit = format_charge_si(total_uAh)
            e_str = format_energy_si(total_mWh)
            mins = int(elapsed_s // 60)
            secs = int(elapsed_s % 60)
            self.card_charge.set_metric(
                q_val,
                q_unit,
                f"{e_str} • {mins:02d}:{secs:02d}",
            )

            self.card_vbus.set_metric(
                f"{vbus_v:0.3f}",
                "V",
                f"Min Droop: {vbus_min_v:0.3f} V",
            )

            p_val, p_unit = format_power_si(power_mw)
            drop_pct = self.worker.get_drop_rate_pct()
            self.card_power.set_metric(
                p_val,
                p_unit,
                f"{die_temp_c:0.1f}°C • Drop: {drop_pct:0.1f}%",
            )

            self.battery_card.update_telemetry(
                avg_uA=avg_uA,
                consumed_uAh=total_uAh,
                cursor_avg_uA=self._cursor_window_avg_uA if self.cursors_enabled else None,
            )

        if self.trigger_mode == "FREEZE" and len(self._vis_time) > 0:
            if self._freeze_dirty:
                self._freeze_dirty = False
                self._draw_waveform_arrays(self._vis_time, self._vis_curr_uA)
                if self.cursors_enabled:
                    self._update_cursor_calipers()
            return

        cur_ver = self.engine.data_version
        if cur_ver == self._last_rendered_data_version and not self._freeze_dirty:
            return
        self._last_rendered_data_version = cur_ver
        self._freeze_dirty = False

        if self.trigger_mode == "SINGLE" and self.single_armed:
            lookback_s = max(self.timebase_s * 2.2, self.timebase_s + 0.5)
        elif self.timebase_s <= 2.0:
            lookback_s = self.timebase_s * 1.65
        else:
            lookback_s = self.timebase_s * 1.05

        t_win, i_win, dt_win = self.engine.get_recent_window(lookback_s)
        if len(t_win) < 2:
            return

        pre_s = self.timebase_s * (self.pre_trigger_pct / 100.0)
        post_s = self.timebase_s - pre_s

        if self.trigger_mode == "SINGLE" and self.single_armed:
            # Stage 1: Detect & latch the very first trigger crossing after SINGLE was armed
            if self.single_latched_trig_time_s is None:
                level = self.trigger_level_uA
                if self.trigger_rising:
                    crossings = np.flatnonzero((i_win[:-1] < level) & (i_win[1:] >= level)) + 1
                else:
                    crossings = np.flatnonzero((i_win[:-1] > level) & (i_win[1:] <= level)) + 1

                if self.single_trigger_time_s is not None and len(crossings) > 0:
                    crossings = crossings[t_win[crossings] >= self.single_trigger_time_s]

                if len(crossings) > 0:
                    self.single_latched_trig_time_s = float(t_win[int(crossings[0])])

            # Stage 2: Once triggered, record the full current screen timebase window (self.timebase_s)
            if self.single_latched_trig_time_s is not None:
                t_trig = self.single_latched_trig_time_s
                t_start = float(t_win[0])
                t_end = float(t_win[-1])

                t0 = t_trig - pre_s
                t1 = t_trig + post_s
                if t0 < t_start:
                    # Clamp to available buffer start while preserving full timebase_s capture duration
                    t0 = t_start
                    t1 = t0 + self.timebase_s

                i0 = int(np.searchsorted(t_win, t0, side="left"))
                i1 = int(np.searchsorted(t_win, t1, side="right"))
                self._vis_time = t_win[i0:i1].copy()
                self._vis_curr_uA = i_win[i0:i1].copy()
                self._vis_dt_us = dt_win[i0:i1].copy()
                self._vis_origin_s = t_trig
                self._vis_x_range = (t0 - t_trig, t1 - t_trig)
                self.pre_trigger_vline.setPos(0.0)
                self.pre_trigger_vline.setVisible(True)

                if t_end >= t1:
                    self.single_armed = False
                    self.single_latched_trig_time_s = None
                    self.trigger_mode = "FREEZE"
                    self.trig_mode_buttons["FREEZE"].setChecked(True)
                    self._sync_viewbox_mouse_mode()
                    self.statusBar().showMessage(
                        f"SINGLE Trigger Captured — Recorded full {format_time_delta(self.timebase_s)} screen window ({len(self._vis_time):,} samples) & Paused.",
                        5000,
                    )
            else:
                t1 = float(t_win[-1])
                t0 = t1 - self.timebase_s
                i0 = int(np.searchsorted(t_win, t0, side="left"))
                self._vis_time = t_win[i0:]
                self._vis_curr_uA = i_win[i0:]
                self._vis_dt_us = dt_win[i0:]
                self._vis_origin_s = t1
                self._vis_x_range = (-self.timebase_s, 0.0)
                self.pre_trigger_vline.setPos(-post_s)
                self.pre_trigger_vline.setVisible(True)
        else:
            trig_idx = None
            if self.timebase_s <= 2.0:
                trig_idx = self._find_trigger_crossing(t_win, i_win)

            if trig_idx is not None:
                t_trig = float(t_win[trig_idx])
                t0 = t_trig - pre_s
                t1 = t_trig + post_s
                i0 = int(np.searchsorted(t_win, t0, side="left"))
                i1 = int(np.searchsorted(t_win, t1, side="right"))
                self._vis_time = t_win[i0:i1]
                self._vis_curr_uA = i_win[i0:i1]
                self._vis_dt_us = dt_win[i0:i1]
                self._vis_origin_s = t_trig
                self._vis_x_range = (-pre_s, post_s)
                self.pre_trigger_vline.setPos(0.0)
                self.pre_trigger_vline.setVisible(True)
            else:
                t1 = float(t_win[-1])
                t0 = t1 - self.timebase_s
                i0 = int(np.searchsorted(t_win, t0, side="left"))
                self._vis_time = t_win[i0:]
                self._vis_curr_uA = i_win[i0:]
                self._vis_dt_us = dt_win[i0:]
                self._vis_origin_s = t1
                self._vis_x_range = (-self.timebase_s, 0.0)
                self.pre_trigger_vline.setVisible(False)

        self._draw_waveform_arrays(self._vis_time, self._vis_curr_uA)

        if self.cursors_enabled:
            x0, x1 = self._vis_x_range
            ca = float(self.cursor_a_line.value())
            cb = float(self.cursor_b_line.value())
            if ca < x0 or ca > x1 or cb < x0 or cb > x1:
                span = max(1e-6, x1 - x0)
                self.cursor_a_line.blockSignals(True)
                self.cursor_b_line.blockSignals(True)
                self.cursor_a_line.setValue(x0 + 0.30 * span)
                self.cursor_b_line.setValue(x0 + 0.65 * span)
                self.cursor_a_line.blockSignals(False)
                self.cursor_b_line.blockSignals(False)
            self._update_cursor_calipers()

    def _draw_waveform_arrays(self, t_arr: np.ndarray, i_uA_arr: np.ndarray) -> None:
        n = len(t_arr)
        if n < 2:
            return

        # Peak-preserving vectorized Min/Max decimation BEFORE display transform & QPainter
        max_trace_bins = 600
        if n <= max_trace_bins * 2:
            t_dec = t_arr - self._vis_origin_s
            i_dec = i_uA_arr
        else:
            trim_n = (n // max_trace_bins) * max_trace_bins
            t_reshaped = t_arr[:trim_n].reshape(max_trace_bins, -1)
            i_reshaped = i_uA_arr[:trim_n].reshape(max_trace_bins, -1)

            idx_min = np.argmin(i_reshaped, axis=1)
            idx_max = np.argmax(i_reshaped, axis=1)
            rows = np.arange(max_trace_bins)
            first_idx = np.minimum(idx_min, idx_max)
            second_idx = np.maximum(idx_min, idx_max)

            t_dec = np.empty(max_trace_bins * 2, dtype=np.float64)
            i_dec = np.empty(max_trace_bins * 2, dtype=np.float64)
            t_dec[0::2] = t_reshaped[rows, first_idx] - self._vis_origin_s
            t_dec[1::2] = t_reshaped[rows, second_idx] - self._vis_origin_s
            i_dec[0::2] = i_reshaped[rows, first_idx]
            i_dec[1::2] = i_reshaped[rows, second_idx]

        y_display = symlog_forward(i_dec) if self.symlog_y else i_dec

        self.trace_curve.setData(t_dec, y_display, skipFiniteCheck=True)
        if len(t_dec) > 400:
            self.fill_curve.setData(t_dec[::3], y_display[::3], skipFiniteCheck=True)
        else:
            self.fill_curve.setData(t_dec, y_display, skipFiniteCheck=True)

        x_min, x_max = self._vis_x_range
        if not math.isfinite(x_min) or not math.isfinite(x_max) or x_max <= x_min:
            x_min, x_max = -self.timebase_s, 0.0

        if self.auto_scale_y:
            y_min = float(np.min(y_display))
            y_max = float(np.max(y_display))
            if self.symlog_y:
                target_low = min(-0.35, y_min - 0.35)
                target_high = max(2.5, y_max + 0.55)
            else:
                span = max(20.0, y_max - y_min)
                target_low = min(-0.05 * span, y_min - 0.08 * span)
                target_high = y_max + 0.16 * span

            if self._auto_y_low is None or self._auto_y_high is None:
                self._auto_y_low = target_low
                self._auto_y_high = target_high
                self._auto_y_shrink_frames = 0
            else:
                if target_high > self._auto_y_high:
                    self._auto_y_high = target_high
                    self._auto_y_shrink_frames = 0
                if target_low < self._auto_y_low:
                    self._auto_y_low = target_low

                if target_high < 0.65 * self._auto_y_high:
                    self._auto_y_shrink_frames += 1
                    if self._auto_y_shrink_frames > 45:
                        self._auto_y_high += 0.08 * (target_high - self._auto_y_high)
                        self._auto_y_low += 0.08 * (target_low - self._auto_y_low)
                else:
                    self._auto_y_shrink_frames = 0

            low, high = self._auto_y_low, self._auto_y_high
        else:
            if self.symlog_y:
                low = float(symlog_forward(self.manual_ymin_uA))
                high = float(symlog_forward(self.manual_ymax_uA))
            else:
                low = self.manual_ymin_uA
                high = self.manual_ymax_uA

        if not math.isfinite(low) or not math.isfinite(high) or high <= low:
            low, high = -50.0, 18_000.0

        vb_xr, vb_yr = self.plot_item.vb.viewRange()
        x_tol = max(1e-6, abs(x_max - x_min) * 1e-4)
        y_tol = max(1e-3, abs(high - low) * 1e-4)

        range_changed = False
        self._updating_viewbox_range = True
        try:
            if abs(vb_xr[0] - x_min) > x_tol or abs(vb_xr[1] - x_max) > x_tol:
                self.plot_item.setXRange(x_min, x_max, padding=0.0)
                self._applied_x_range = (x_min, x_max)
                range_changed = True

            if abs(vb_yr[0] - low) > y_tol or abs(vb_yr[1] - high) > y_tol:
                self.plot_item.setYRange(low, high, padding=0.0)
                self._applied_y_range = (low, high)
                range_changed = True
        finally:
            self._updating_viewbox_range = False

        if range_changed:
            self._update_fast_graticule(x_min, x_max, low, high)

        pk_idx = int(np.argmax(i_dec))
        pk_x = float(t_dec[pk_idx])
        pk_uA = float(i_dec[pk_idx])
        pk_y = float(y_display[pk_idx])

        self.peak_scatter.setData([pk_x], [pk_y])
        new_pk_txt = f"PEAK: {format_current_inline(pk_uA)}"
        if new_pk_txt != self._last_peak_text:
            self._last_peak_text = new_pk_txt
            self.peak_text_item.setText(new_pk_txt)
        rel_x = (pk_x - x_min) / max(1e-9, x_max - x_min)
        if rel_x < 0.25:
            self.peak_text_item.setAnchor((0.0, 1.35))
        elif rel_x > 0.85:
            self.peak_text_item.setAnchor((1.0, 1.35))
        else:
            self.peak_text_item.setAnchor((0.5, 1.35))
        self.peak_text_item.setPos(pk_x, min(pk_y, low + 0.90 * (high - low)))

    # =========================================================================
    # CSV TELEMETRY IMPORT (LOG ANALYZER) & EXPORT
    # =========================================================================

    def _on_import_csv_log(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import CSV Current Scope Log for Battery Life Analysis",
            str(Path.cwd()),
            "CSV Files (*.csv);;All Files (*)",
        )
        if not file_path:
            return

        if self.worker.isRunning():
            self.worker.stop_worker()

        try:
            count = self.engine.load_from_csv_log(file_path)
            if count <= 0:
                self.statusBar().showMessage("Selected CSV file contained no valid current samples.", 5000)
                return

            self._log_loaded_mode = True
            self._reset_auto_y_state()
            t_all, i_all, dt_all = self.engine.export_all_chronological()
            self._vis_time = t_all
            self._vis_curr_uA = i_all
            self._vis_dt_us = dt_all
            self._vis_origin_s = float(t_all[0]) if len(t_all) > 0 else 0.0
            span = float(t_all[-1] - t_all[0]) if len(t_all) > 1 else self.timebase_s
            self._vis_x_range = (0.0, max(1e-3, span))
            self.pre_trigger_vline.setVisible(False)

            self.trigger_mode = "FREEZE"
            self.trig_mode_buttons["FREEZE"].setChecked(True)
            self._sync_viewbox_mouse_mode()
            self._kpi_tick_counter = 0
            self._render_frame_60fps()
            self.statusBar().showMessage(
                f"Loaded {count:,} samples from {Path(file_path).name} — Battery Runway updated from log I_avg.",
                6000,
            )
        except Exception as exc:
            self.statusBar().showMessage(f"CSV Log Import failed: {exc}", 6000)

    def _on_export_csv(self) -> None:
        t_all, i_all, dt_all = self.engine.export_all_chronological()
        if len(t_all) == 0:
            self.statusBar().showMessage("No telemetry samples available to export.", 4000)
            return

        default_name = f"current_profile_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export High-Resolution Current Profile to CSV",
            str(Path.cwd() / default_name),
            "CSV Files (*.csv)",
        )
        if not file_path:
            return

        try:
            vbus_v = self.engine.vbus_v
            p_mw = (i_all * vbus_v) / 1000.0
            cum_uAh = np.cumsum((i_all * dt_all) / 3_600_000_000.0)
            with open(file_path, mode="w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "# Obsidian Precision Lab - 921.6 kbps Current Oscilloscope & Battery Profiler Export",
                    f"Chip={self.worker.chip_label(self.worker.chip_id)}",
                    f"R_shunt_ohm={self.rshunt_spin.value():.4f}",
                    f"I_avg_uA={self.engine.avg_uA:.3f}",
                    f"I_peak_uA={self.engine.peak_uA:.3f}",
                    f"Total_uAh={self.engine.total_uAh:.6f}",
                    f"Total_mWh={self.engine.total_mWh:.6f}",
                    f"VBUS_V={vbus_v:.3f}",
                ])
                writer.writerow(["timestamp_s", "dt_us", "current_uA", "vbus_V", "power_mW", "cumulative_uAh"])
                for idx in range(len(t_all)):
                    writer.writerow([
                        f"{t_all[idx]:.6f}",
                        f"{dt_all[idx]:.1f}",
                        f"{i_all[idx]:.3f}",
                        f"{vbus_v:.4f}",
                        f"{p_mw[idx]:.5f}",
                        f"{cum_uAh[idx]:.8f}",
                    ])
            self.statusBar().showMessage(f"Exported {len(t_all):,} samples to {file_path}", 6000)
        except Exception as exc:
            self.statusBar().showMessage(f"CSV Export failed: {exc}", 6000)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "glass_hud"):
            self.glass_hud.move(68, 12)

    def closeEvent(self, event) -> None:
        self._render_timer.stop()
        if self.engine.disk_streamer.is_recording:
            self.engine.disk_streamer.stop()
        if self.worker.isRunning():
            self.worker.stop_worker()
        super().closeEvent(event)
