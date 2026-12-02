#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OBSIDIAN PRECISION LAB — Real-Time 921.6 kbps Current Oscilloscope & Battery Profiler
=====================================================================================
Main application entry point for ESP32-WROOM-32 + INA226/INA228 hardware DAQ
streaming 491-byte binary packets at 921,600 baud (921.6 kbps).

Project Module Structure:
  - core/crc16.py         : Fast lookup-table CRC-16 validator (Modbus & CCITT)
  - core/math_utils.py    : SI auto-scaling formatters, symlog10 transform, Battery Runway math
  - core/ring_buffer.py   : 2,000,000-sample float64 NumPy ring buffer, Coulomb/Energy engine
                            & Direct-to-Disk background CSV streamer
  - core/serial_worker.py : 921,600 baud 491-byte binary DAQ QThread, live ASCII hardware
                            command queue & built-in 921.6k BLE/IoT simulator
  - ui/theme.py           : Obsidian Precision Lab color tokens, QToolTip QSS & full stylesheet
  - ui/status_pill.py     : Custom QPainter live hardware badge (Chip, I2C 1MHz, kSPS, LED)
  - ui/kpi_card.py        : Custom QPainter Bento KPI telemetry cards (6 live cards)
  - ui/battery_gauge.py   : Custom QPainter 3D battery cell visual & Runway profiler card
  - ui/scope_axes.py      : Custom tabular monospace SI and Symmetric-Log (symlog10) axes
  - ui/glass_hud.py       : Translucent glassmorphic crosshair & dual-cursor A/B caliper HUD
  - ui/main_window.py     : Main 60 FPS oscilloscope window, hardware register control strip
                            & trigger engine
  - docs/*.md             : Comprehensive architecture, protocol, math & AI handoff documentation
"""

from __future__ import annotations

import sys
from pathlib import Path

_APP_DIR = str(Path(__file__).resolve().parent)
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication

from core import (
    STATUS_BIT_HIGH_PREC_RANGE,
    STATUS_BIT_HW_ALERT,
    STATUS_BIT_I2C_1MHZ_OK,
    STATUS_BIT_SENSOR_ACTIVE,
    BatteryRunwayResult,
    DirectDiskCSVStreamer,
    RingBufferCoulombEngine,
    SerialDAQWorker,
    TelemetrySnapshot,
    calculate_battery_runway,
    crc16_ccitt,
    crc16_modbus,
    format_charge_si,
    format_current_inline,
    format_current_si,
    format_energy_si,
    format_power_si,
    format_time_delta,
    symlog_forward,
    symlog_inverse,
    validate_packet_crc,
)
from ui import (
    BatteryCellVisualWidget,
    BatteryGaugeWidget,
    CurrentScopeWindow,
    CurrentYAxisItem,
    GlassmorphicHUD,
    KPIMetricCard,
    ObsidianTheme,
    StatusPillWidget,
    TimeXAxisItem,
    build_obsidian_stylesheet,
)


def main() -> int:
    """Initialize Fusion style, dark palette, and launch CurrentScopeWindow."""
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    ObsidianTheme.init_fonts()

    palette = app.palette()
    palette.setColor(palette.ColorRole.Window, QColor(ObsidianTheme.BG_CANVAS))
    palette.setColor(palette.ColorRole.WindowText, QColor(ObsidianTheme.TEXT_PRIMARY))
    palette.setColor(palette.ColorRole.Base, QColor(ObsidianTheme.BG_INPUT))
    palette.setColor(palette.ColorRole.AlternateBase, QColor(ObsidianTheme.BG_CARD))
    palette.setColor(palette.ColorRole.Text, QColor(ObsidianTheme.TEXT_PRIMARY))
    palette.setColor(palette.ColorRole.Button, QColor(ObsidianTheme.BG_CARD_ELEVATED))
    palette.setColor(palette.ColorRole.ButtonText, QColor(ObsidianTheme.TEXT_PRIMARY))
    palette.setColor(palette.ColorRole.Highlight, QColor(ObsidianTheme.TRACE_CYAN))
    palette.setColor(palette.ColorRole.HighlightedText, QColor("#080B10"))
    app.setPalette(palette)

    window = CurrentScopeWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
