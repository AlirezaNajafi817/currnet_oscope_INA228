# -*- coding: utf-8 -*-
"""
Custom QPainter Live Hardware Status Pill Widget
================================================
Displays a glowing pulsing LED dot and crisp tabular telemetry badge in the
Top Instrument Header Bar:
  e.g. 'INA226 16-BIT • I2C 1MHz • 7.14 kSPS' or 'SENSOR SLEEP (2µA)'
"""

from __future__ import annotations

import math
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QSizePolicy, QWidget

from core.ring_buffer import STATUS_BIT_I2C_1MHZ_OK, STATUS_BIT_SENSOR_ACTIVE
from .theme import ObsidianTheme


class StatusPillWidget(QWidget):
    """
    Custom QPainter Live Status Pill for the Instrument Header Bar.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
        self._font = ObsidianTheme.mono_font(8, bold=True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedWidth(248)

        self._connected: bool = False
        self._frozen: bool = False
        self._single_armed: bool = False
        self._clipped: bool = False
        self._log_loaded: bool = False
        self._sensor_sleeping: bool = False
        self._text: str = "DISCONNECTED • 921.6k READY"
        self._pulse_phase: float = 0.0

        self.setToolTip(
            "<b>Live Hardware Link & Sensor Telemetry Badge</b><br/>"
            "• <b>Cyan LED:</b> Actively streaming 491-byte binary packets at 921,600 baud (921.6 kbps).<br/>"
            "• <b>Chip ID:</b> Auto-detected INA226 (16-Bit) or INA228 (20-Bit) over I2C.<br/>"
            "• <b>I2C Clock:</b> Shows 1MHz Fast-Mode Plus (or 400kHz fallback).<br/>"
            "• <b>kSPS:</b> Real-time effective sample throughput arriving from the sensor."
        )

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick_pulse)
        self._anim_timer.start(350)

    def sizeHint(self) -> QSize:
        return QSize(248, 32)

    def minimumSizeHint(self) -> QSize:
        return QSize(230, 32)

    def _tick_pulse(self) -> None:
        if self._connected or self._log_loaded:
            self._pulse_phase = (self._pulse_phase + 0.45) % (2.0 * math.pi)
            self.update()

    def set_status(
        self,
        connected: bool,
        chip_name: str,
        rate_hz: float,
        frozen: bool = False,
        single_armed: bool = False,
        clipped: bool = False,
        log_loaded: bool = False,
        status_flags: int = STATUS_BIT_SENSOR_ACTIVE | STATUS_BIT_I2C_1MHZ_OK,
    ) -> None:
        ksps = rate_hz / 1000.0
        i2c_str = "I2C 1MHz" if (status_flags & STATUS_BIT_I2C_1MHZ_OK) else "I2C 400k"
        sensor_active = bool(status_flags & STATUS_BIT_SENSOR_ACTIVE)
        sleeping = connected and not sensor_active

        if not connected and log_loaded:
            new_text = f"LOG ANALYZER • {chip_name} • {ksps:0.1f} kSPS"
        elif not connected:
            new_text = "DISCONNECTED • 921.6k READY"
        elif sleeping:
            new_text = f"STANDBY (2µA) • {chip_name} • {i2c_str}"
        elif single_armed:
            new_text = f"ARMED (SINGLE) • {chip_name} • {ksps:0.1f} kSPS"
        elif frozen:
            new_text = f"PAUSED • {chip_name} • {i2c_str} • {ksps:0.1f} kSPS"
        elif clipped:
            new_text = f"CLIP ALERT • {chip_name} • {ksps:0.1f} kSPS"
        else:
            new_text = f"{chip_name} • {i2c_str} • {ksps:0.1f} kSPS"

        state_changed = (
            self._connected != connected
            or self._frozen != frozen
            or self._single_armed != single_armed
            or self._clipped != clipped
            or self._log_loaded != log_loaded
            or self._sensor_sleeping != sleeping
            or self._text != new_text
        )
        self._connected = connected
        self._frozen = frozen
        self._single_armed = single_armed
        self._clipped = clipped
        self._log_loaded = log_loaded
        self._sensor_sleeping = sleeping
        self._text = new_text
        if state_changed:
            self.update()

    def paintEvent(self, event) -> None:
        if self.width() < 24 or self.height() < 12:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        if not self._connected and self._log_loaded:
            accent = QColor(ObsidianTheme.AVG_SKY)
            bg_color = QColor(12, 22, 34, 230)
            border_color = QColor(56, 189, 248, 110)
        elif not self._connected:
            accent = QColor("#64748B")
            bg_color = QColor(14, 19, 27, 230)
            border_color = QColor(148, 163, 184, 45)
        elif self._clipped:
            accent = QColor(ObsidianTheme.CLIP_CORAL)
            bg_color = QColor(36, 14, 22, 230)
            border_color = QColor(251, 113, 133, 120)
        elif self._sensor_sleeping or self._single_armed or self._frozen:
            accent = QColor(ObsidianTheme.TRIGGER_AMBER)
            bg_color = QColor(28, 22, 12, 230)
            border_color = QColor(245, 158, 11, 110)
        else:
            accent = QColor(ObsidianTheme.TRACE_CYAN)
            bg_color = QColor(10, 24, 28, 230)
            border_color = QColor(0, 245, 212, 95)

        path = QPainterPath()
        path.addRoundedRect(rect, 15.0, 15.0)
        painter.fillPath(path, QBrush(bg_color))
        painter.setPen(QPen(border_color, 1.0))
        painter.drawPath(path)

        cx = 15.0
        cy = self.height() / 2.0
        pulse = 0.5 + 0.5 * math.sin(self._pulse_phase)
        if self._connected or self._log_loaded:
            glow_radius = 6.0 + 3.2 * pulse
            radial = QRadialGradient(QPointF(cx, cy), glow_radius)
            c_glow = QColor(accent)
            c_glow.setAlpha(int(120 + 80 * pulse))
            c_outer = QColor(accent)
            c_outer.setAlpha(0)
            radial.setColorAt(0.0, c_glow)
            radial.setColorAt(1.0, c_outer)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(radial))
            painter.drawEllipse(QPointF(cx, cy), glow_radius, glow_radius)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(accent))
        painter.drawEllipse(QPointF(cx, cy), 3.8, 3.8)

        painter.setFont(self._font)
        text_color = (
            QColor(ObsidianTheme.TEXT_PRIMARY)
            if (self._connected or self._log_loaded)
            else QColor(ObsidianTheme.TEXT_SECONDARY)
        )
        painter.setPen(QPen(text_color))
        text_rect = QRectF(26.0, 0.0, self.width() - 32.0, self.height())
        elided = QFontMetrics(self._font).elidedText(
            self._text, Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )
        painter.end()
