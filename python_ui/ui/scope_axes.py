# -*- coding: utf-8 -*-
"""
Custom Oscilloscope Axis Items for Tabular Monospace & Symlog / SI Ticks
========================================================================
Renders fixed-width tabular SI current labels ('µA', 'mA', 'A') in both
Linear mode and Symmetric Logarithmic (symlog10) mode, plus tabular time ticks.
"""

from __future__ import annotations

import math

import pyqtgraph as pg

from core.math_utils import symlog_forward, symlog_inverse
from .theme import ObsidianTheme


class CurrentYAxisItem(pg.AxisItem):
    """
    Custom Y-Axis that renders fixed-width tabular SI current labels ('µA', 'mA', 'A')
    in both Linear mode and Symmetric Logarithmic (symlog10) mode.
    """

    SYMLOG_MAJOR_UA = (
        -100_000.0,
        -10_000.0,
        -1_000.0,
        -100.0,
        -10.0,
        -1.0,
        0.0,
        1.0,
        10.0,
        100.0,
        1_000.0,
        10_000.0,
        100_000.0,
        1_000_000.0,
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.is_symlog: bool = False
        self.setStyle(tickFont=ObsidianTheme.mono_font(8, bold=False), tickTextOffset=6)

    def set_symlog_mode(self, enabled: bool) -> None:
        self.is_symlog = enabled
        self.picture = None
        self.update()

    def tickValues(self, minVal: float, maxVal: float, size: float):
        if not self.is_symlog:
            return super().tickValues(minVal, maxVal, size)

        major_ticks = []
        for uA in self.SYMLOG_MAJOR_UA:
            y = float(symlog_forward(uA))
            if minVal <= y <= maxVal:
                major_ticks.append(y)
        if not major_ticks:
            return super().tickValues(minVal, maxVal, size)
        return [(1.0, major_ticks)]

    def tickStrings(self, values, scale, spacing):
        strings = []
        for v in values:
            if v is None or not math.isfinite(float(v)):
                strings.append("")
                continue
            uA = float(symlog_inverse(float(v))) if self.is_symlog else float(v)
            if not math.isfinite(uA):
                strings.append("")
                continue
            abs_uA = abs(uA)
            if abs_uA < 0.005:
                strings.append("0 µA")
            elif abs_uA >= 1_000_000.0:
                strings.append(f"{uA / 1_000_000.0:0.2g} A")
            elif abs_uA >= 1_000.0:
                if self.is_symlog:
                    strings.append(f"{uA / 1_000.0:0.0f} mA")
                else:
                    strings.append(f"{uA / 1_000.0:0.2f} mA")
            else:
                if self.is_symlog:
                    strings.append(f"{uA:0.0f} µA")
                elif abs_uA >= 100.0:
                    strings.append(f"{uA:0.0f} µA")
                else:
                    strings.append(f"{uA:0.1f} µA")
        return strings


class TimeXAxisItem(pg.AxisItem):
    """Custom X-Axis with fixed-width tabular time ticks."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setStyle(tickFont=ObsidianTheme.mono_font(8, bold=False), tickTextOffset=6)

    def tickStrings(self, values, scale, spacing):
        sp = float(spacing) if spacing is not None and math.isfinite(float(spacing)) else 0.1
        out = []
        for v in values:
            if v is None or not math.isfinite(float(v)):
                out.append("")
                continue
            fv = float(v)
            if abs(fv) < 1e-9:
                fv = 0.0
            if sp < 0.05:
                out.append(f"{fv * 1000.0:0.2f} ms")
            elif sp < 0.5:
                out.append(f"{fv:0.3f} s")
            else:
                out.append(f"{fv:0.2f} s")
        return out
