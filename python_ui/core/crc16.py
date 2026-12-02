# -*- coding: utf-8 -*-
"""
Fast Lookup-Table CRC-16 Engine (Modbus / IBM & CCITT Auto-Support)
===================================================================
Validates 491-byte (80-sample + VBUS + DieTemp + StatusFlags) binary frames
arriving at 921,600 baud (921.6 kbps) from ESP32 + INA226/INA228 frontends,
as well as legacy 306-byte and 305-byte frames.
"""

from __future__ import annotations

import binascii
from typing import Tuple


def _build_crc16_modbus_table() -> Tuple[int, ...]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
        table.append(crc & 0xFFFF)
    return tuple(table)


_CRC16_MODBUS_TABLE = _build_crc16_modbus_table()


def crc16_ccitt(data: bytes | memoryview, init: int = 0xFFFF) -> int:
    """Compute 16-bit CRC-CCITT (polynomial 0x1021) using C-accelerated binascii."""
    return binascii.crc_hqx(data, init) & 0xFFFF


def crc16_modbus(data: bytes | memoryview, init: int = 0xFFFF) -> int:
    """Compute 16-bit CRC-IBM / Modbus (reflected polynomial 0xA001, init 0xFFFF)."""
    crc = init
    tbl = _CRC16_MODBUS_TABLE
    for b in data:
        crc = (crc >> 8) ^ tbl[(crc ^ b) & 0xFF]
    return crc


def validate_packet_crc(packet: bytes | memoryview) -> bool:
    """
    Validate a binary telemetry frame:
      - 491-byte frame (921.6 kbps ESP32 daq_frame_t):
          [0:2]   = 0xAA 0x55
          [2]     = chip_type (0x26 or 0x28)
          [3]     = status_flags
          [4:6]   = uint16 vbus_mv
          [6:8]   = int16 die_temp_c10
          [8]     = sample_count (80)
          [9:489] = 80x (uint16 dt_us, int32 shunt_nv)
          [489:491] = CRC-16/MODBUS (little-endian)
      - Also supports 306-byte and 305-byte 50-sample frames.
    """
    plen = len(packet)
    if plen < 305:
        return False

    crc_off = plen - 2
    rx_le = packet[crc_off] | (packet[crc_off + 1] << 8)

    # Fast path for primary 491-byte ESP32 frame (always Modbus little-endian over [0:489])
    if plen == 491:
        return crc16_modbus(packet[0:489], 0xFFFF) == rx_le

    rx_be = (packet[crc_off] << 8) | packet[crc_off + 1]
    for view in (packet[0:crc_off], packet[2:crc_off]):
        c_modbus = crc16_modbus(view, 0xFFFF)
        if c_modbus == rx_le or c_modbus == rx_be:
            return True
        c_ccitt = binascii.crc_hqx(view, 0xFFFF) & 0xFFFF
        if c_ccitt == rx_le or c_ccitt == rx_be:
            return True
        c_xmodem = binascii.crc_hqx(view, 0x0000) & 0xFFFF
        if c_xmodem == rx_le or c_xmodem == rx_be:
            return True
    return False
