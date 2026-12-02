# -*- coding: utf-8 -*-
"""
Custom QPainter 3D Battery Runway & Profiler Gauge Widget
=========================================================
Features:
  - 3D-styled metallic/glass battery cell visual with animated fill bar and
    dynamic drain stress indicator (Emerald < 100 uA, Amber < 2 mA, Coral > 2 mA)
  - Quick Preset Pills:
      * LiPo 5000 (5000 mAh • 90%)
      * LiPo 3000 (3000 mAh • 90%)
      * CR2450 (620 mAh • 80%)
      * CR2032 (220 mAh • 75%)
      * Custom
  - Editable Capacity (mAh) & Efficiency (%) spinboxes
  - Live and Offline Log Estimated Battery Life calculation with rich tooltips
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.math_utils import calculate_battery_runway
from .theme import ObsidianTheme


class BatteryCellVisualWidget(QWidget):
    """
    Bespoke QPainter 3D-styled laboratory battery cell visual with animated
    charge fill bar, internal segmented grid, specular glass reflection, and
    dynamic drain stress coloring:
      - Emerald (#10B981) for < 100 uA average drain (Ultra-Low Power)
      - Amber   (#F59E0B) for 100 uA - 2 mA average drain (Moderate Load)
      - Coral   (#FB7185) for > 2 mA average drain (Heavy Drain)
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(86, 52)
        self.setMaximumSize(96, 66)

        self._avg_uA: float = 0.0
        self._consumed_mAh: float = 0.0
        self._capacity_mAh: float = 5000.0
        self._efficiency_pct: float = 90.0

        self.setToolTip(
            "<b>3D Battery Drain Stress & Depletion Gauge</b><br/>"
            "• <b>Emerald (&lt; 100 µA avg):</b> Ultra-low-power regime; ideal for multi-month/year coin or LiPo life.<br/>"
            "• <b>Amber (100 µA – 2 mA avg):</b> Moderate active drain.<br/>"
            "• <b>Coral (&gt; 2 mA avg):</b> High current drain; causes internal IR drop on coin cells."
        )

    def update_state(
        self,
        avg_uA: float,
        consumed_uAh: float,
        capacity_mAh: float,
        efficiency_pct: float,
    ) -> None:
        self._avg_uA = abs(avg_uA)
        self._consumed_mAh = abs(consumed_uAh) / 1000.0
        self._capacity_mAh = max(0.1, capacity_mAh)
        self._efficiency_pct = max(1.0, min(100.0, efficiency_pct))
        self.update()

    def paintEvent(self, event) -> None:
        w = float(self.width())
        h = float(self.height())
        if w < 32.0 or h < 20.0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self._avg_uA < 100.0:
            primary_color = QColor("#10B981")
            secondary_color = QColor("#00F5D4")
            stress_label = "OPTIMAL"
        elif self._avg_uA < 2000.0:
            primary_color = QColor("#F59E0B")
            secondary_color = QColor("#FBBF24")
            stress_label = "MODERATE"
        else:
            primary_color = QColor("#FB7185")
            secondary_color = QColor("#F43F5E")
            stress_label = "HIGH LOAD"

        body_x = 3.0
        body_y = 5.0
        nub_w = 6.0
        body_w = w - nub_w - 10.0
        body_h = h - 10.0

        nub_h = body_h * 0.42
        nub_y = body_y + (body_h - nub_h) / 2.0
        nub_rect = QRectF(body_x + body_w + 1.0, nub_y, nub_w, nub_h)
        nub_path = QPainterPath()
        nub_path.addRoundedRect(nub_rect, 2.0, 2.0)
        painter.fillPath(nub_path, QBrush(QColor(148, 163, 184, 90)))

        shell_rect = QRectF(body_x, body_y, body_w, body_h)
        shell_path = QPainterPath()
        shell_path.addRoundedRect(shell_rect, 7.0, 7.0)

        shell_grad = QLinearGradient(QPointF(body_x, body_y), QPointF(body_x, body_y + body_h))
        shell_grad.setColorAt(0.0, QColor("#182230"))
        shell_grad.setColorAt(0.5, QColor("#0B0F17"))
        shell_grad.setColorAt(1.0, QColor("#151D2A"))
        painter.fillPath(shell_path, QBrush(shell_grad))

        border_pen = QPen(primary_color)
        border_pen.setWidthF(1.3)
        painter.setPen(border_pen)
        painter.drawPath(shell_path)

        eff_ratio = self._efficiency_pct / 100.0
        effective_cap = max(0.01, self._capacity_mAh * eff_ratio)
        rem_ratio = max(0.06, min(1.0, (effective_cap - self._consumed_mAh) / self._capacity_mAh))

        inner_pad = 3.5
        max_fill_w = body_w - 2.0 * inner_pad
        fill_w = max_fill_w * rem_ratio
        fill_rect = QRectF(body_x + inner_pad, body_y + inner_pad, fill_w, body_h - 2.0 * inner_pad)

        fill_grad = QLinearGradient(
            QPointF(fill_rect.left(), fill_rect.top()),
            QPointF(fill_rect.right(), fill_rect.bottom()),
        )
        c1 = QColor(primary_color)
        c1.setAlpha(200)
        c2 = QColor(secondary_color)
        c2.setAlpha(155)
        fill_grad.setColorAt(0.0, c1)
        fill_grad.setColorAt(1.0, c2)

        fill_path = QPainterPath()
        fill_path.addRoundedRect(fill_rect, 4.5, 4.5)
        painter.fillPath(fill_path, QBrush(fill_grad))

        painter.setPen(QPen(QColor(8, 11, 16, 130), 1.1))
        segments = 6
        seg_step = max_fill_w / segments
        for s in range(1, segments):
            sx = body_x + inner_pad + s * seg_step
            painter.drawLine(QPointF(sx, body_y + inner_pad + 1.0), QPointF(sx, body_y + body_h - inner_pad - 1.0))

        highlight_rect = QRectF(body_x + 3.5, body_y + 2.5, body_w - 7.0, (body_h - 7.0) * 0.35)
        hl_path = QPainterPath()
        hl_path.addRoundedRect(highlight_rect, 3.5, 3.5)
        hl_grad = QLinearGradient(
            QPointF(highlight_rect.left(), highlight_rect.top()),
            QPointF(highlight_rect.left(), highlight_rect.bottom()),
        )
        hl_grad.setColorAt(0.0, QColor(255, 255, 255, 45))
        hl_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(hl_path, QBrush(hl_grad))

        painter.setFont(ObsidianTheme.mono_font(8, bold=True))
        painter.setPen(QPen(QColor("#F8FAFC")))
        painter.drawText(
            shell_rect,
            Qt.AlignmentFlag.AlignCenter,
            f"{stress_label} ({self._efficiency_pct:0.0f}%)",
        )
        painter.end()


class BatteryGaugeWidget(QFrame):
    """
    Custom-Painted Battery Runway & Profiler Card (Bento Dock Right Card).
    Includes presets for:
      - LiPo 5000 (5000 mAh • 90%)
      - LiPo 3000 (3000 mAh • 90%)
      - CR2450 (620 mAh • 80%)
      - CR2032 (220 mAh • 75%)
      - Custom
    """

    PRESETS = [
        (
            "LiPo 5000",
            5000.0,
            90.0,
            "<b>LiPo 5000 mAh Pack (90% Usable Efficiency)</b><br/>"
            "Effective capacity: 4,500 mAh. Ideal for cellular IoT, GPS trackers, and long-life field gateways.",
        ),
        (
            "LiPo 3000",
            3000.0,
            90.0,
            "<b>LiPo 3000 mAh Cell (90% Usable Efficiency)</b><br/>"
            "Effective capacity: 2,700 mAh. Common for rechargeable Sub-GHz / BLE industrial sensors.",
        ),
        (
            "CR2450",
            620.0,
            80.0,
            "<b>CR2450 Lithium Coin Cell (620 mAh • 80% Efficiency)</b><br/>"
            "Effective capacity: 496 mAh. Accounts for pulsed radio TX internal resistance derating.",
        ),
        (
            "CR2032",
            220.0,
            75.0,
            "<b>CR2032 Lithium Coin Cell (220 mAh • 75% Efficiency)</b><br/>"
            "Effective capacity: 165 mAh. Standard compact BLE beacon cell (keep TX peaks &lt; 15 mA).",
        ),
        (
            "Custom",
            1000.0,
            85.0,
            "<b>Custom Battery Profile</b><br/>"
            "Manually enter any nominal Capacity (mAh) and usable discharge Efficiency (%) on the right.",
        ),
    ]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("BatteryProfilerCard")

        self._avg_uA: float = 0.0
        self._consumed_uAh: float = 0.0
        self._cursor_avg_uA: Optional[float] = None
        self._updating_preset: bool = False

        self.setToolTip(
            "<b>Real-Time &amp; Offline Scope Log Battery Runway Calculator</b><br/>"
            "Computes projected battery life from exact time-weighted average current "
            "(<i>I_avg</i>) and usable cell capacity: <code>Runway = (Capacity × Efficiency) / I_avg</code>."
        )

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 7, 10, 7)
        root.setSpacing(5)

        header_row = QHBoxLayout()
        header_row.setSpacing(3)

        title_lbl = QLabel("BATTERY RUNWAY")
        title_lbl.setObjectName("CardHeaderLabel")
        header_row.addWidget(title_lbl)
        header_row.addStretch(1)

        self.preset_group = QButtonGroup(self)
        self.preset_group.setExclusive(True)
        self.preset_buttons: list[QPushButton] = []

        for idx, (short_name, cap, eff, tip_html) in enumerate(self.PRESETS):
            btn = QPushButton(short_name)
            btn.setCheckable(True)
            btn.setObjectName("PresetPillButton")
            btn.setToolTip(tip_html)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda checked, i=idx: self._on_preset_selected(i))
            self.preset_group.addButton(btn, idx)
            self.preset_buttons.append(btn)
            header_row.addWidget(btn)

        root.addLayout(header_row)

        body_row = QHBoxLayout()
        body_row.setSpacing(8)

        self.cell_visual = BatteryCellVisualWidget(self)
        body_row.addWidget(self.cell_visual, stretch=2)

        runway_col = QVBoxLayout()
        runway_col.setSpacing(1)

        est_caption = QLabel("ESTIMATED BATTERY LIFE")
        est_caption.setObjectName("SubtleMetricCaption")
        est_caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        runway_col.addWidget(est_caption)

        self.hero_life_lbl = QLabel("— Days — Hours")
        self.hero_life_lbl.setFont(ObsidianTheme.mono_font(11, bold=True))
        self.hero_life_lbl.setStyleSheet(f"color: {ObsidianTheme.TRACE_CYAN};")
        self.hero_life_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        runway_col.addWidget(self.hero_life_lbl)

        self.sub_life_lbl = QLabel("Eff: 4500 mAh • Awaiting load...")
        self.sub_life_lbl.setFont(ObsidianTheme.mono_font(8, bold=False))
        self.sub_life_lbl.setStyleSheet(f"color: {ObsidianTheme.TEXT_SECONDARY};")
        self.sub_life_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        runway_col.addWidget(self.sub_life_lbl)

        body_row.addLayout(runway_col, stretch=6)

        inputs_grid = QGridLayout()
        inputs_grid.setHorizontalSpacing(5)
        inputs_grid.setVerticalSpacing(3)

        cap_lbl = QLabel("Cap")
        cap_lbl.setObjectName("SubtleMetricCaption")
        self.cap_spin = QDoubleSpinBox()
        self.cap_spin.setRange(1.0, 500_000.0)
        self.cap_spin.setDecimals(0)
        self.cap_spin.setSingleStep(50.0)
        self.cap_spin.setValue(5000.0)
        self.cap_spin.setSuffix(" mAh")
        self.cap_spin.setMaximumWidth(88)
        self.cap_spin.setFont(ObsidianTheme.mono_font(9, bold=True))
        self.cap_spin.setToolTip(
            "<b>Nominal Battery Capacity (mAh)</b><br/>"
            "Enter datasheet rated capacity in milliamp-hours (e.g., 5000 for LiPo, 620 for CR2450, 220 for CR2032)."
        )
        self.cap_spin.valueChanged.connect(self._on_manual_input_changed)

        eff_lbl = QLabel("Eff")
        eff_lbl.setObjectName("SubtleMetricCaption")
        self.eff_spin = QDoubleSpinBox()
        self.eff_spin.setRange(10.0, 100.0)
        self.eff_spin.setDecimals(0)
        self.eff_spin.setSingleStep(5.0)
        self.eff_spin.setValue(90.0)
        self.eff_spin.setSuffix(" %")
        self.eff_spin.setMaximumWidth(88)
        self.eff_spin.setFont(ObsidianTheme.mono_font(9, bold=True))
        self.eff_spin.setToolTip(
            "<b>Usable Discharge Efficiency (%)</b><br/>"
            "Derates nominal capacity for cutoff voltage, temperature, self-discharge, and pulse load IR drop "
            "(typical: 90% for LiPo, 75–80% for coin cells)."
        )
        self.eff_spin.valueChanged.connect(self._on_manual_input_changed)

        inputs_grid.addWidget(cap_lbl, 0, 0)
        inputs_grid.addWidget(self.cap_spin, 0, 1)
        inputs_grid.addWidget(eff_lbl, 1, 0)
        inputs_grid.addWidget(self.eff_spin, 1, 1)

        body_row.addLayout(inputs_grid, stretch=2)
        root.addLayout(body_row)

    def _on_preset_selected(self, idx: int) -> None:
        _, cap, eff, _ = self.PRESETS[idx]
        self._updating_preset = True
        if idx != len(self.PRESETS) - 1:
            self.cap_spin.setValue(cap)
            self.eff_spin.setValue(eff)
        self._updating_preset = False
        self._recalculate_runway()

    def _on_manual_input_changed(self) -> None:
        if not self._updating_preset:
            cap = self.cap_spin.value()
            eff = self.eff_spin.value()
            matched = False
            for idx in range(len(self.PRESETS) - 1):
                _, p_cap, p_eff, _ = self.PRESETS[idx]
                if abs(cap - p_cap) < 0.05 and abs(eff - p_eff) < 0.05:
                    self.preset_buttons[idx].setChecked(True)
                    matched = True
                    break
            if not matched:
                self.preset_buttons[-1].setChecked(True)
        self._recalculate_runway()

    def update_telemetry(
        self,
        avg_uA: float,
        consumed_uAh: float,
        cursor_avg_uA: Optional[float] = None,
    ) -> None:
        self._avg_uA = avg_uA
        self._consumed_uAh = consumed_uAh
        self._cursor_avg_uA = cursor_avg_uA
        self._recalculate_runway()

    def _recalculate_runway(self) -> None:
        cap_mAh = self.cap_spin.value()
        eff_pct = self.eff_spin.value()

        self.cell_visual.update_state(
            avg_uA=self._avg_uA,
            consumed_uAh=self._consumed_uAh,
            capacity_mAh=cap_mAh,
            efficiency_pct=eff_pct,
        )

        res = calculate_battery_runway(
            avg_uA=self._avg_uA,
            capacity_mAh=cap_mAh,
            efficiency_pct=eff_pct,
        )

        if res.severity_level == "LOW":
            color = ObsidianTheme.CHARGE_EMERALD
        elif res.severity_level == "MODERATE":
            color = ObsidianTheme.TRIGGER_AMBER
        else:
            color = ObsidianTheme.CLIP_CORAL

        self.hero_life_lbl.setStyleSheet(f"color: {color};")
        self.hero_life_lbl.setText(res.hero_text)

        if self._cursor_avg_uA is not None and abs(self._cursor_avg_uA) > 1e-3:
            c_res = calculate_battery_runway(
                avg_uA=self._cursor_avg_uA,
                capacity_mAh=cap_mAh,
                efficiency_pct=eff_pct,
            )
            self.sub_life_lbl.setText(f"{res.subtitle_text} │ A↔B: {c_res.hero_text}")
        else:
            self.sub_life_lbl.setText(res.subtitle_text)
