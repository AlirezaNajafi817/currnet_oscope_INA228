# -*- coding: utf-8 -*-
"""
Mathematical Transforms, SI Engineering Formatters & Battery Runway Calculator
==============================================================================
Provides fixed-width tabular string formatters for 60 FPS UI readouts
(current, charge, energy, power, time), symmetric pseudo-logarithmic transforms
(symlog10), and battery lifetime estimation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np


def format_current_si(uA: float, signed: bool = False) -> Tuple[str, str]:
    """
    Auto-scale current in microamps (uA) to fixed-width tabular string & unit.
    Returns (formatted_value, unit_str).
    """
    if not np.isfinite(uA):
        return ("0.00", "µA")
    abs_val = abs(uA)
    sign_prefix = "+" if (signed and uA > 0) else ("" if uA >= 0 else "-")
    if abs_val >= 1_000_000.0:
        val = abs_val / 1_000_000.0
        return (f"{sign_prefix}{val:.3f}", "A")
    elif abs_val >= 1_000.0:
        val = abs_val / 1_000.0
        if val >= 10.0:
            return (f"{sign_prefix}{val:.2f}", "mA")
        else:
            return (f"{sign_prefix}{val:.3f}", "mA")
    else:
        if abs_val >= 100.0:
            return (f"{sign_prefix}{abs_val:.1f}", "µA")
        else:
            return (f"{sign_prefix}{abs_val:.2f}", "µA")


def format_current_inline(uA: float, signed: bool = False) -> str:
    """Format current in microamps as a single inline string (e.g., '14.82 mA')."""
    val_str, unit_str = format_current_si(uA, signed=signed)
    return f"{val_str} {unit_str}"


def format_charge_si(uAh: float) -> Tuple[str, str]:
    """Auto-scale charge in microamp-hours (uAh) to (value_str, unit_str)."""
    if not np.isfinite(uAh):
        return ("0.000", "µAh")
    abs_val = abs(uAh)
    sign = "-" if uAh < 0 else ""
    if abs_val >= 1_000.0:
        return (f"{sign}{abs_val / 1_000.0:.3f}", "mAh")
    elif abs_val >= 1.0:
        return (f"{sign}{abs_val:.3f}", "µAh")
    else:
        return (f"{sign}{abs_val * 1_000.0:.2f}", "nAh")


def format_energy_si(mWh: float) -> str:
    """Auto-scale energy in milliwatt-hours (mWh) to inline string (nWh, µWh, mWh, Wh)."""
    if not np.isfinite(mWh):
        return "0.00 µWh"
    abs_val = abs(mWh)
    sign = "-" if mWh < 0 else ""
    if abs_val >= 1_000.0:
        return f"{sign}{abs_val / 1_000.0:.3f} Wh"
    elif abs_val >= 1.0:
        return f"{sign}{abs_val:.3f} mWh"
    elif abs_val >= 1e-3:
        return f"{sign}{abs_val * 1_000.0:.2f} µWh"
    else:
        return f"{sign}{abs_val * 1_000_000.0:.1f} nWh"


def format_power_si(mW: float) -> Tuple[str, str]:
    """Auto-scale power in milliwatts (mW) to (value_str, unit_str)."""
    if not np.isfinite(mW):
        return ("0.00", "µW")
    abs_val = abs(mW)
    sign = "-" if mW < 0 else ""
    if abs_val >= 1_000.0:
        return (f"{sign}{abs_val / 1_000.0:.3f}", "W")
    elif abs_val >= 1.0:
        if abs_val >= 100.0:
            return (f"{sign}{abs_val:.1f}", "mW")
        return (f"{sign}{abs_val:.2f}", "mW")
    else:
        uw = abs_val * 1_000.0
        if uw >= 100.0:
            return (f"{sign}{uw:.1f}", "µW")
        return (f"{sign}{uw:.2f}", "µW")


def format_time_delta(seconds: float) -> str:
    """Format a duration in seconds to a clean engineering string (µs, ms, s)."""
    abs_s = abs(seconds)
    if abs_s < 1e-3:
        return f"{seconds * 1e6:.1f} µs"
    elif abs_s < 1.0:
        return f"{seconds * 1e3:.3f} ms"
    else:
        return f"{seconds:.4f} s"


def symlog_forward(uA: np.ndarray | float) -> np.ndarray | float:
    """
    Symmetric logarithmic transform for current in uA:
      y = sign(I_uA) * log10(1.0 + |I_uA|)
    Allows simultaneous viewing of 2 uA sleep currents and 16+ mA radio bursts
    while smoothly handling 0 uA and negative noise spikes without NaNs.
    """
    return np.sign(uA) * np.log10(1.0 + np.abs(uA))


def symlog_inverse(y: np.ndarray | float) -> np.ndarray | float:
    """Exact inverse of symlog_forward back to microamps (uA), overflow-safe."""
    clamped = np.clip(np.abs(y), 0.0, 12.0)
    return np.sign(y) * (np.power(10.0, clamped) - 1.0)


@dataclass
class BatteryRunwayResult:
    """Structured result of a battery lifetime calculation."""
    effective_capacity_mAh: float
    total_hours: float
    total_days: float
    total_months: float
    total_years: float
    hero_text: str
    subtitle_text: str
    severity_level: str  # "LOW", "MODERATE", "HIGH"


def calculate_battery_runway(
    avg_uA: float,
    capacity_mAh: float,
    efficiency_pct: float,
) -> BatteryRunwayResult:
    """
    Calculate estimated battery lifetime given time-weighted average current
    (in uA), nominal battery capacity (in mAh), and usable efficiency (%).
    If average current is negative (inverted shunt polarity), computes the
    projected lifetime from |I_avg| and warns the user in the subtitle.
    """
    cap_mAh = max(0.1, float(capacity_mAh))
    eff_pct = max(1.0, min(100.0, float(efficiency_pct)))
    effective_mAh = cap_mAh * (eff_pct / 100.0)

    is_inverted = (avg_uA < -0.001)
    mag_uA = abs(avg_uA) if is_inverted else avg_uA

    if mag_uA < 100.0:
        severity = "LOW"
    elif mag_uA < 2000.0:
        severity = "MODERATE"
    else:
        severity = "HIGH"

    avg_mA = mag_uA / 1000.0
    if avg_mA <= 1e-6:
        return BatteryRunwayResult(
            effective_capacity_mAh=effective_mAh,
            total_hours=float("inf"),
            total_days=float("inf"),
            total_months=float("inf"),
            total_years=float("inf"),
            hero_text="∞  (ZERO LOAD)",
            subtitle_text=f"Eff: {effective_mAh:0.0f} mAh • I_avg < 1 nA",
            severity_level="LOW",
        )

    # Include nominal ~2%/yr chemical self-discharge so sub-uA loads never claim 100+ years
    self_discharge_mA = (cap_mAh * 0.02) / 8766.0
    effective_drain_mA = avg_mA + self_discharge_mA

    total_hours = effective_mAh / effective_drain_mA
    # Cap practical chemical shelf life at 10 years (87,660 hours)
    shelf_capped = total_hours > 87_660.0
    if shelf_capped:
        total_hours = 87_660.0
    total_days = total_hours / 24.0
    months = total_days / 30.4375
    years = total_days / 365.25

    inv_prefix = "⚠ INV POL • " if is_inverted else ""
    if is_inverted and severity == "LOW":
        severity = "MODERATE"

    if total_hours < 1.0:
        mins = max(1, int(round(total_hours * 60.0)))
        hero = f"{mins} Mins"
        sub = f"{inv_prefix}{effective_mAh:0.0f}mAh @ {format_current_inline(mag_uA)}"
    elif total_hours < 48.0:
        whole_h = int(total_hours)
        mins = int((total_hours - whole_h) * 60.0)
        hero = f"{whole_h} Hrs {mins:02d} Mins"
        sub = f"{inv_prefix}{total_days:0.2f}d • {effective_mAh:0.0f}mAh @ {format_current_inline(mag_uA)}"
    elif total_days < 999.0:
        whole_d = int(total_days)
        rem_h = int((total_days - whole_d) * 24.0)
        if months >= 1.0:
            sub_span = f"{months:0.1f} Mos ({total_hours:,.0f}h)"
        else:
            sub_span = f"{total_hours:,.1f} Hrs"
        hero = f"{whole_d:,} Days {rem_h} Hrs"
        sub = f"{inv_prefix}{sub_span} • {effective_mAh:0.0f}mAh"
    else:
        whole_d = int(min(total_days, 999_999))
        hero = f"{years:0.1f} Yrs ({whole_d:,}d)"
        sub = f"{inv_prefix}{months:0.1f} Mos • {effective_mAh:0.0f}mAh @ {format_current_inline(mag_uA)}"

    return BatteryRunwayResult(
        effective_capacity_mAh=effective_mAh,
        total_hours=total_hours,
        total_days=total_days,
        total_months=months,
        total_years=years,
        hero_text=hero,
        subtitle_text=sub,
        severity_level=severity,
    )
