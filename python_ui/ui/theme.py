# -*- coding: utf-8 -*-
"""
Obsidian Precision Lab Design Tokens, Font Manager & Custom Qt Style Sheet (QSS)
================================================================================
Eliminates native Windows gray controls completely, styles interactive hover
QToolTips, and enforces tabular monospace typography for zero-jitter 60 FPS
telemetry readouts.
"""

from __future__ import annotations

from PyQt6.QtGui import QFont, QFontDatabase


class ObsidianTheme:
    """Color palette and typography definitions for Obsidian Precision Lab."""

    BG_CANVAS = "#080B10"
    BG_CARD = "#0E131B"
    BG_CARD_ELEVATED = "#131A24"
    BG_INPUT = "#0A0E14"
    BG_HOVER = "#182232"

    BORDER_SUBTLE = "rgba(148, 163, 184, 0.14)"
    BORDER_FOCUS = "rgba(0, 245, 212, 0.45)"
    BORDER_HUD = "rgba(0, 245, 212, 0.25)"

    TEXT_PRIMARY = "#F1F5F9"
    TEXT_SECONDARY = "#94A3B8"
    TEXT_MUTED = "#64748B"

    TRACE_CYAN = "#00F5D4"
    TRACE_CYAN_DIM = "#00B8A0"
    TRIGGER_AMBER = "#F59E0B"
    CLIP_CORAL = "#FB7185"
    AVG_SKY = "#38BDF8"
    CHARGE_EMERALD = "#10B981"
    CURSOR_B_VIOLET = "#C084FC"
    GRID_LINE = "#1A2230"

    MONO_FAMILY = "Cascadia Code"
    UI_FAMILY = "Segoe UI"

    @classmethod
    def init_fonts(cls) -> None:
        """Select best available fixed-width tabular and UI fonts on the host OS."""
        available = set(QFontDatabase.families())
        for candidate in ("Cascadia Code", "JetBrains Mono", "Consolas", "Courier New"):
            if candidate in available:
                cls.MONO_FAMILY = candidate
                break
        for candidate in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", "Inter", "Arial"):
            if candidate in available:
                cls.UI_FAMILY = candidate
                break

    @classmethod
    def mono_font(cls, size_pt: int = 10, bold: bool = False) -> QFont:
        font = QFont(cls.MONO_FAMILY, size_pt)
        font.setBold(bold)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        return font

    @classmethod
    def ui_font(cls, size_pt: int = 9, bold: bool = False) -> QFont:
        font = QFont(cls.UI_FAMILY, size_pt)
        font.setBold(bold)
        return font


def build_obsidian_stylesheet() -> str:
    """Return the complete custom Qt Style Sheet (QSS) for Obsidian Precision Lab."""
    c = ObsidianTheme
    return f"""
    QMainWindow, QWidget#CentralCanvas {{
        background-color: {c.BG_CANVAS};
        color: {c.TEXT_PRIMARY};
        font-family: "{c.UI_FAMILY}";
    }}

    /* Mandatory Rich Hover Tooltips */
    QToolTip {{
        background-color: #141B26;
        color: #F8FAFC;
        border: 1px solid #00F5D4;
        border-radius: 6px;
        padding: 8px 10px;
        font-family: "{c.UI_FAMILY}";
        font-size: 12px;
    }}

    /* Top Instrument Header & Hardware Control Bars */
    QFrame#TopHeaderBar,
    QFrame#HardwareControlBar {{
        background-color: {c.BG_CARD};
        border: 1px solid {c.BORDER_SUBTLE};
        border-radius: 10px;
    }}

    /* Elevated Carbon Cards */
    QFrame#ScopeViewportFrame,
    QFrame#SoftKeyStripFrame,
    QFrame#KPIMetricCard,
    QFrame#BatteryProfilerCard {{
        background-color: {c.BG_CARD};
        border: 1px solid {c.BORDER_SUBTLE};
        border-radius: 10px;
    }}

    /* Translucent Glassmorphic Floating HUD */
    QFrame#GlassmorphicHUD {{
        background-color: rgba(14, 19, 27, 210);
        border: 1px solid {c.BORDER_HUD};
        border-radius: 8px;
    }}

    /* Section & Card Header Typography */
    QLabel#CardHeaderLabel {{
        color: {c.TEXT_SECONDARY};
        font-family: "{c.UI_FAMILY}";
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 0.7px;
    }}

    QLabel#ControlGroupLabel {{
        color: {c.TEXT_MUTED};
        font-family: "{c.UI_FAMILY}";
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 0.6px;
    }}

    QLabel#SubtleMetricCaption {{
        color: {c.TEXT_SECONDARY};
        font-family: "{c.UI_FAMILY}";
        font-size: 10px;
        font-weight: 600;
    }}

    /* Hardware Alert Status Badge */
    QLabel#HwAlertBadge {{
        background-color: {c.BG_INPUT};
        color: {c.TEXT_MUTED};
        border: 1px solid rgba(148, 163, 184, 0.18);
        border-radius: 6px;
        padding: 3px 8px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        font-weight: 700;
    }}
    QLabel#HwAlertBadge[alert="true"] {{
        background-color: rgba(251, 113, 133, 0.22);
        color: {c.CLIP_CORAL};
        border: 1px solid {c.CLIP_CORAL};
    }}

    /* Standard Instrument PushButtons */
    QPushButton {{
        background-color: {c.BG_CARD_ELEVATED};
        color: {c.TEXT_PRIMARY};
        border: 1px solid rgba(148, 163, 184, 0.20);
        border-radius: 6px;
        padding: 4px 8px;
        font-family: "{c.UI_FAMILY}";
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: {c.BG_HOVER};
        border: 1px solid rgba(0, 245, 212, 0.45);
    }}
    QPushButton:pressed {{
        background-color: #0B1622;
    }}
    QPushButton:checked {{
        background-color: rgba(0, 245, 212, 0.16);
        color: {c.TRACE_CYAN};
        border: 1px solid {c.TRACE_CYAN};
    }}

    /* Connect / Disconnect Accent Button */
    QPushButton#ConnectAccentButton {{
        background-color: rgba(0, 245, 212, 0.15);
        color: {c.TRACE_CYAN};
        border: 1px solid {c.TRACE_CYAN};
        font-weight: 700;
        padding: 4px 10px;
    }}
    QPushButton#ConnectAccentButton:hover {{
        background-color: rgba(0, 245, 212, 0.26);
    }}
    QPushButton#ConnectAccentButton[connected="true"] {{
        background-color: rgba(251, 113, 133, 0.16);
        color: {c.CLIP_CORAL};
        border: 1px solid {c.CLIP_CORAL};
    }}

    /* Direct-to-Disk REC Stream Button */
    QPushButton#RecStreamButton {{
        background-color: {c.BG_CARD_ELEVATED};
        color: {c.TEXT_PRIMARY};
        border: 1px solid rgba(251, 113, 133, 0.35);
        border-radius: 6px;
        padding: 4px 9px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        font-weight: 700;
    }}
    QPushButton#RecStreamButton:hover {{
        border: 1px solid {c.CLIP_CORAL};
    }}
    QPushButton#RecStreamButton:checked {{
        background-color: rgba(251, 113, 133, 0.22);
        color: {c.CLIP_CORAL};
        border: 1px solid {c.CLIP_CORAL};
    }}

    /* Segmented Pill Buttons (Timebase, Trigger, Battery Presets, HW Presets) */
    QPushButton#SegmentedPillButton,
    QPushButton#PresetPillButton {{
        background-color: {c.BG_INPUT};
        color: {c.TEXT_SECONDARY};
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-radius: 6px;
        padding: 3px 7px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        font-weight: 600;
    }}
    QPushButton#SegmentedPillButton:hover,
    QPushButton#PresetPillButton:hover {{
        color: {c.TEXT_PRIMARY};
        border: 1px solid rgba(0, 245, 212, 0.35);
    }}
    QPushButton#SegmentedPillButton:checked,
    QPushButton#PresetPillButton:checked {{
        background-color: rgba(0, 245, 212, 0.18);
        color: {c.TRACE_CYAN};
        border: 1px solid {c.TRACE_CYAN};
        font-weight: 700;
    }}

    /* Amber Trigger Mode Buttons when checked */
    QPushButton#TriggerSegmentedButton {{
        background-color: {c.BG_INPUT};
        color: {c.TEXT_SECONDARY};
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-radius: 6px;
        padding: 3px 7px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        font-weight: 600;
    }}
    QPushButton#TriggerSegmentedButton:hover {{
        color: {c.TEXT_PRIMARY};
        border: 1px solid rgba(245, 158, 11, 0.45);
    }}
    QPushButton#TriggerSegmentedButton:checked {{
        background-color: rgba(245, 158, 11, 0.18);
        color: {c.TRIGGER_AMBER};
        border: 1px solid {c.TRIGGER_AMBER};
        font-weight: 700;
    }}

    /* Custom QComboBox */
    QComboBox {{
        background-color: {c.BG_INPUT};
        color: {c.TEXT_PRIMARY};
        border: 1px solid rgba(148, 163, 184, 0.22);
        border-radius: 6px;
        padding: 3px 8px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        min-width: 140px;
        max-width: 245px;
    }}
    QComboBox#CompactComboBox {{
        min-width: 72px;
        max-width: 118px;
        padding: 3px 6px;
    }}
    QComboBox:hover {{
        border: 1px solid {c.BORDER_FOCUS};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 18px;
        border-left: 1px solid rgba(148, 163, 184, 0.14);
    }}
    QComboBox::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {c.TEXT_SECONDARY};
    }}
    QComboBox QAbstractItemView {{
        background-color: {c.BG_CARD_ELEVATED};
        color: {c.TEXT_PRIMARY};
        border: 1px solid {c.TRACE_CYAN};
        selection-background-color: rgba(0, 245, 212, 0.22);
        selection-color: {c.TRACE_CYAN};
        outline: 0;
    }}

    /* Custom QDoubleSpinBox */
    QDoubleSpinBox {{
        background-color: {c.BG_INPUT};
        color: {c.TRACE_CYAN};
        border: 1px solid rgba(148, 163, 184, 0.22);
        border-radius: 6px;
        padding: 3px 6px;
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
        font-weight: 700;
    }}
    QDoubleSpinBox:focus {{
        border: 1px solid {c.TRACE_CYAN};
    }}
    QDoubleSpinBox:disabled {{
        color: {c.TEXT_MUTED};
        background-color: #070A0E;
        border: 1px solid rgba(148, 163, 184, 0.08);
    }}
    QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
        background-color: {c.BG_CARD_ELEVATED};
        border-left: 1px solid rgba(148, 163, 184, 0.14);
        width: 15px;
    }}
    QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
        background-color: {c.BG_HOVER};
    }}
    QDoubleSpinBox::up-arrow {{
        width: 0px;
        height: 0px;
        border-left: 3px solid transparent;
        border-right: 3px solid transparent;
        border-bottom: 4px solid {c.TEXT_SECONDARY};
    }}
    QDoubleSpinBox::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 3px solid transparent;
        border-right: 3px solid transparent;
        border-top: 4px solid {c.TEXT_SECONDARY};
    }}
    QDoubleSpinBox::up-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
        border-bottom-color: {c.TEXT_MUTED};
        border-top-color: {c.TEXT_MUTED};
    }}

    /* Custom QSlider */
    QSlider::groove:horizontal {{
        border: 1px solid rgba(148, 163, 184, 0.18);
        height: 6px;
        background: {c.BG_INPUT};
        border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: rgba(245, 158, 11, 0.55);
        border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        background: {c.TRIGGER_AMBER};
        border: 1px solid #FFFBEB;
        width: 14px;
        margin: -5px 0;
        border-radius: 7px;
    }}
    QSlider::handle:horizontal:hover {{
        background: #FBBF24;
    }}

    /* Status Bar */
    QStatusBar {{
        background-color: {c.BG_CARD};
        color: {c.TEXT_SECONDARY};
        border-top: 1px solid {c.BORDER_SUBTLE};
        font-family: "{c.MONO_FAMILY}";
        font-size: 10px;
    }}

    /* Subtle Vertical Dividers */
    QFrame#VerticalDivider {{
        background-color: rgba(148, 163, 184, 0.14);
        max-width: 1px;
        min-width: 1px;
    }}
    """
