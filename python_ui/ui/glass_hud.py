# -*- coding: utf-8 -*-
"""
Floating Glassmorphic Crosshair & Dual-Caliper HUD Overlay
==========================================================
Translucent Glassmorphic Floating HUD positioned inside the top-left of the
Hero Oscilloscope Viewport. Displays live mouse crosshair (Time, Current) and,
when Dual Cursors A & B are active, real-time ΔT (ms), ΔI, I_avg(A↔B), and
integrated Pulse Charge (nAh / µAh).
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from core.math_utils import format_current_inline, format_time_delta
from .theme import ObsidianTheme


class GlassmorphicHUD(QFrame):
    """
    Translucent Glassmorphic Floating HUD overlay:
      background: rgba(14, 19, 27, 0.82)
      border: 1px solid rgba(0, 245, 212, 0.25)
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("GlassmorphicHUD")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)

        self.crosshair_lbl = QLabel("CROSSHAIR  │  Hover plot to inspect (Time, Current)")
        self.crosshair_lbl.setFont(ObsidianTheme.mono_font(9, bold=True))
        self.crosshair_lbl.setStyleSheet(f"color: {ObsidianTheme.TEXT_PRIMARY}; background: transparent;")
        layout.addWidget(self.crosshair_lbl)

        self.caliper_lbl = QLabel(
            "CALIPERS   │  Enable [CURSORS A/B] below to measure BLE pulse ΔT, ΔI & Pulse Charge"
        )
        self.caliper_lbl.setFont(ObsidianTheme.mono_font(9, bold=True))
        self.caliper_lbl.setStyleSheet(f"color: {ObsidianTheme.TRACE_CYAN}; background: transparent;")
        layout.addWidget(self.caliper_lbl)

        self.adjustSize()

    def set_crosshair_readout(self, t_s: Optional[float], i_uA: Optional[float], trig_uA: float) -> None:
        trig_str = format_current_inline(trig_uA)
        if t_s is None or i_uA is None:
            self.crosshair_lbl.setText(
                f"CROSSHAIR  │  t =   ---.--- s   │  I =     ---.-- µA   │  TRIG = {trig_str}"
            )
        else:
            i_str = format_current_inline(i_uA)
            self.crosshair_lbl.setText(
                f"CROSSHAIR  │  t = {t_s:10.4f} s  │  I = {i_str:>11s}  │  TRIG = {trig_str}"
            )
        self.adjustSize()

    def set_caliper_readout(
        self,
        enabled: bool,
        dt_s: float = 0.0,
        di_uA: float = 0.0,
        avg_uA: float = 0.0,
        peak_uA: float = 0.0,
        charge_uAh: float = 0.0,
    ) -> None:
        if not enabled:
            self.caliper_lbl.setText(
                "CALIPERS   │  Cursors OFF — Click [CURSORS A/B] to measure wake-up spike ΔT & Charge"
            )
            self.caliper_lbl.setStyleSheet(f"color: {ObsidianTheme.TEXT_SECONDARY}; background: transparent;")
        else:
            dt_str = format_time_delta(abs(dt_s))
            di_str = format_current_inline(di_uA, signed=True)
            avg_str = format_current_inline(avg_uA)
            pk_str = format_current_inline(peak_uA)

            abs_uAh = abs(charge_uAh)
            nAh = charge_uAh * 1000.0
            if abs_uAh < 1.0:
                q_str = f"{nAh:0.2f} nAh ({charge_uAh:0.4f} µAh)"
            else:
                q_str = f"{charge_uAh:0.3f} µAh ({nAh:0.1f} nAh)"

            self.caliper_lbl.setText(
                f"CURSOR A↔B │  ΔT = {dt_str:>10s}  │  ΔI = {di_str:>11s}  │  "
                f"I_avg = {avg_str:>10s} (Pk {pk_str})  │  Pulse Q = {q_str}"
            )
            self.caliper_lbl.setStyleSheet(f"color: {ObsidianTheme.TRACE_CYAN}; background: transparent;")
        self.adjustSize()
