# -*- coding: utf-8 -*-
"""
Custom KPI Metric Card (6 Hero Telemetry Cards with Left Accent Strip)
======================================================================
Elevated Carbon Bento Card (#0E131B) with a custom QPainter colored left
accent bar, fixed-width tabular hero digits, auto-scaling unit badge,
secondary diagnostic readout, and rich interactive hover tooltip.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QBrush, QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .theme import ObsidianTheme


class KPIMetricCard(QFrame):
    """
    Elevated Carbon Bento Card (#0E131B) with a custom QPainter colored left
    accent bar, fixed-width tabular hero digits, auto-scaling unit badge,
    and secondary diagnostic readout.
    """

    def __init__(
        self,
        title: str,
        accent_hex: str,
        initial_value: str = "0.00",
        initial_unit: str = "µA",
        subtitle: str = "Ready",
        tooltip_text: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("KPIMetricCard")
        self._accent_color = QColor(accent_hex)
        self._accent_hex = accent_hex
        self.setMinimumWidth(104)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if tooltip_text:
            self.setToolTip(tooltip_text)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(2)

        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("CardHeaderLabel")
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.title_lbl)

        val_row = QHBoxLayout()
        val_row.setSpacing(4)

        self.value_lbl = QLabel(initial_value)
        self.value_lbl.setFont(ObsidianTheme.mono_font(16, bold=True))
        self.value_lbl.setStyleSheet(f"color: {ObsidianTheme.TEXT_PRIMARY};")
        val_row.addWidget(self.value_lbl)

        self.unit_lbl = QLabel(initial_unit)
        self.unit_lbl.setFont(ObsidianTheme.mono_font(10, bold=True))
        self.unit_lbl.setStyleSheet(f"color: {self._accent_hex}; padding-top: 4px;")
        val_row.addWidget(self.unit_lbl)
        val_row.addStretch(1)

        layout.addLayout(val_row)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setFont(ObsidianTheme.mono_font(8, bold=False))
        self.sub_lbl.setStyleSheet(f"color: {ObsidianTheme.TEXT_SECONDARY};")
        self.sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.sub_lbl)

    def set_metric(self, value_str: str, unit_str: str, subtitle: Optional[str] = None) -> None:
        if self.value_lbl.text() != value_str:
            self.value_lbl.setText(value_str)
        if self.unit_lbl.text() != unit_str:
            self.unit_lbl.setText(unit_str)
        if subtitle is not None and self.sub_lbl.text() != subtitle:
            self.sub_lbl.setText(subtitle)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.height() <= 24 or self.width() <= 10:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        strip_rect = QRectF(3.0, 9.0, 3.5, self.height() - 18.0)
        path = QPainterPath()
        path.addRoundedRect(strip_rect, 1.8, 1.8)
        painter.fillPath(path, QBrush(self._accent_color))
        painter.end()
