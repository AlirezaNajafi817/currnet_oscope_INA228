# -*- coding: utf-8 -*-
"""
Core data acquisition, circular buffer, CRC-16, and mathematical utilities
for the Obsidian Precision Lab Current Oscilloscope & Battery Profiler.
"""

from .crc16 import crc16_ccitt, crc16_modbus, validate_packet_crc
from .math_utils import (
    BatteryRunwayResult,
    calculate_battery_runway,
    format_charge_si,
    format_current_inline,
    format_current_si,
    format_energy_si,
    format_power_si,
    format_time_delta,
    symlog_forward,
    symlog_inverse,
)
from .ring_buffer import (
    STATUS_BIT_HIGH_PREC_RANGE,
    STATUS_BIT_HW_ALERT,
    STATUS_BIT_I2C_1MHZ_OK,
    STATUS_BIT_SENSOR_ACTIVE,
    DirectDiskCSVStreamer,
    RingBufferCoulombEngine,
    TelemetrySnapshot,
)
from .serial_worker import SerialDAQWorker

__all__ = [
    "BatteryRunwayResult",
    "DirectDiskCSVStreamer",
    "RingBufferCoulombEngine",
    "STATUS_BIT_HIGH_PREC_RANGE",
    "STATUS_BIT_HW_ALERT",
    "STATUS_BIT_I2C_1MHZ_OK",
    "STATUS_BIT_SENSOR_ACTIVE",
    "SerialDAQWorker",
    "TelemetrySnapshot",
    "calculate_battery_runway",
    "crc16_ccitt",
    "crc16_modbus",
    "format_charge_si",
    "format_current_inline",
    "format_current_si",
    "format_energy_si",
    "format_power_si",
    "format_time_delta",
    "symlog_forward",
    "symlog_inverse",
    "validate_packet_crc",
]
