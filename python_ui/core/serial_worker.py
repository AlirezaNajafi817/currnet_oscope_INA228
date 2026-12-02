# -*- coding: utf-8 -*-
"""
Thread 1: High-Throughput Serial DAQ Worker (921,600 Baud / 921.6 kbps Stream)
==============================================================================
Reads 491-byte ESP32 binary frames at 921,600 baud:
  - [0:2]     Sync Header:   0xAA 0x55 (2 bytes)
  - [2]       Chip ID:       0x26 (INA226 16-BIT) or 0x28 (INA228 20-BIT)
  - [3]       Status Flags:  bit0=ACTIVE, bit1=HW_ALERT, bit2=HI_RES_RANGE, bit3=I2C_1MHZ
  - [4:6]     VBUS (mV):     uint16 little-endian bus voltage in millivolts
  - [6:8]     Die Temp:      int16 little-endian die temperature in 0.1 °C
  - [8]       Sample Count:  uint8 (80 samples)
  - [9:489]   Payload:       80 samples of [uint16 dt_us, int32 shunt_nv] (480 bytes)
  - [489:491] Checksum:      uint16 little-endian CRC-16/MODBUS (2 bytes)
  - Total Frame:             491 bytes (also supports 306/305-byte legacy frames)

Provides thread-safe live ASCII command transmission to ESP32:
  - CFG:<vshct_idx>,<avg_idx>\n
  - RANGE:<0|1>\n
  - ALERT_UV:<shunt_uv>\n
  - SLEEP:<0|1>\n
  - RST_CHIP\n
"""

from __future__ import annotations

import queue
import struct
import threading
import time
from typing import Optional

import numpy as np
import serial
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QWidget

from .crc16 import crc16_modbus, validate_packet_crc
from .ring_buffer import (
    STATUS_BIT_HIGH_PREC_RANGE,
    STATUS_BIT_HW_ALERT,
    STATUS_BIT_I2C_1MHZ_OK,
    STATUS_BIT_SENSOR_ACTIVE,
    RingBufferCoulombEngine,
)


class SerialDAQWorker(QThread):
    """
    High-throughput 921,600 baud (921.6 kbps) Serial DAQ Worker Thread with bidirectional
    ASCII hardware register control and built-in 491-byte packet simulator.
    """

    status_changed = pyqtSignal(bool, str)
    tare_completed = pyqtSignal(float)
    error_occurred = pyqtSignal(str)
    hw_message_received = pyqtSignal(str)

    PACKET_SIZE_491 = 491
    PACKET_SIZE_306 = 306
    PACKET_SIZE_305 = 305
    PACKET_SIZE = 491
    SYNC_BYTES = b"\xAA\x55"
    SAMPLES_PER_PACKET_80 = 80
    SAMPLES_PER_PACKET_50 = 50
    SAMPLE_DTYPE = np.dtype([("dt_us", "<u2"), ("shunt_nv", "<i4")])

    SIM_PORT_INA226 = "SIM: BLE Sensor Node (INA226 • 921.6k)"
    SIM_PORT_INA228 = "SIM: Sub-GHz IoT Profiler (INA228 • 921.6k)"

    # Nominal conversion times (us) by vshct_idx (0..7)
    INA226_CONV_US = (140, 204, 332, 588, 1100, 2116, 4156, 8244)
    INA228_CONV_US = (50, 84, 150, 280, 540, 1052, 2074, 4120)
    AVG_FACTORS = (1, 4, 16, 64, 128, 256, 512, 1024)

    def __init__(self, engine: RingBufferCoulombEngine, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.engine = engine

        self._running = False
        self._port_name = ""
        self._baudrate = 921_600

        # Outgoing ASCII command queue to ESP32
        self._tx_cmd_queue: queue.SimpleQueue[bytes] = queue.SimpleQueue()

        # Live front-end calibration parameters (atomic / lock-protected)
        self._param_lock = threading.Lock()
        self._r_shunt_ohm: float = 0.500
        self._invert_polarity: bool = False
        self._tare_offset_uA: float = 0.0

        # 200-sample tare accumulation state
        self._tare_active: bool = False
        self._tare_target_count: int = 200
        self._tare_buffer: list[float] = []

        # Stream diagnostic state
        self.chip_id: int = 0x26
        self.valid_packets: int = 0
        self.crc_errors: int = 0
        self.connected: bool = False

        # Simulated sensor hardware register state (mirrors ESP32 main.c)
        self._sim_vshct_idx: int = 2
        self._sim_avg_idx: int = 1
        self._sim_ina228_range: int = 1
        self._sim_alert_uv: int = 0
        self._sim_sleep_mode: bool = False
        self._sim_time_us: int = 0
        self._sim_rng = np.random.default_rng(42)

    def configure_connection(self, port_name: str, baudrate: int = 921_600) -> None:
        self._port_name = port_name
        self._baudrate = baudrate

    def send_command(self, cmd: str) -> None:
        """Queue an ASCII command line (e.g. 'CFG:0,0\\n') to be transmitted to the ESP32."""
        clean = cmd.strip()
        if not clean:
            return
        payload = (clean + "\n").encode("ascii", errors="ignore")
        self._tx_cmd_queue.put(payload)

    def set_r_shunt(self, r_ohm: float) -> None:
        with self._param_lock:
            self._r_shunt_ohm = max(0.0001, float(r_ohm))

    def set_invert_polarity(self, invert: bool) -> None:
        with self._param_lock:
            new_inv = bool(invert)
            if self._invert_polarity != new_inv:
                self._invert_polarity = new_inv
                self._tare_offset_uA = -self._tare_offset_uA

    def request_tare(self, num_samples: int = 200) -> None:
        """Trigger a 200-sample tare offset calibration on the live stream."""
        with self._param_lock:
            self._tare_buffer = []
            self._tare_target_count = num_samples
            self._tare_active = True

    def clear_tare(self) -> None:
        with self._param_lock:
            self._tare_offset_uA = 0.0
            self._tare_active = False
            self._tare_buffer = []

    def get_tare_offset_uA(self) -> float:
        with self._param_lock:
            return self._tare_offset_uA

    def get_drop_rate_pct(self) -> float:
        total = self.valid_packets + self.crc_errors
        if total <= 0:
            return 0.0
        return (self.crc_errors * 100.0) / float(total)

    def stop_worker(self) -> None:
        self._running = False
        self.wait(3000)

    @staticmethod
    def chip_label(chip_id: int) -> str:
        if chip_id == 0x26:
            return "INA226 16-BIT"
        elif chip_id == 0x28:
            return "INA228 20-BIT"
        elif chip_id == 0xFF:
            return "CSV LOG REPLAY"
        return f"INA-0x{chip_id:02X}"

    # ---- Simulator ASCII Command Handler ----

    def _handle_sim_commands(self) -> None:
        while not self._tx_cmd_queue.empty():
            try:
                raw = self._tx_cmd_queue.get_nowait()
            except Exception:
                break
            cmd = raw.decode("ascii", errors="ignore").strip()
            if not cmd:
                continue

            if cmd.startswith("CFG:"):
                parts = cmd[4:].split(",")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    self._sim_vshct_idx = min(7, max(0, int(parts[0])))
                    self._sim_avg_idx = min(7, max(0, int(parts[1])))
                    self.hw_message_received.emit(f"ACK:CFG={self._sim_vshct_idx},{self._sim_avg_idx}")
            elif cmd in ("RANGE:0", "RANGE:1"):
                self._sim_ina228_range = int(cmd[6])
                self.hw_message_received.emit(f"ACK:RANGE={self._sim_ina228_range}")
            elif cmd.startswith("ALERT_UV:"):
                val_str = cmd[9:].strip()
                if val_str.isdigit():
                    self._sim_alert_uv = int(val_str)
                    self.hw_message_received.emit(f"ACK:ALERT_UV={self._sim_alert_uv}")
            elif cmd in ("SLEEP:0", "SLEEP:1"):
                self._sim_sleep_mode = (cmd[6] == "1")
                self.hw_message_received.emit(f"ACK:SLEEP={1 if self._sim_sleep_mode else 0}")
            elif cmd == "RST_CHIP":
                self._sim_vshct_idx = 0
                self._sim_avg_idx = 0
                self._sim_ina228_range = 1
                self._sim_alert_uv = 0
                self._sim_sleep_mode = False
                self.hw_message_received.emit(
                    f"ACK:RST_CHIP,CHIP={'INA226' if self.chip_id == 0x26 else 'INA228'},CLK=1000000"
                )

    def _generate_simulated_packet_491(self, chip_id: int) -> bytes:
        """
        Synthesize an authentic 491-byte CP2102N-aligned binary packet matching
        esp32-wroom/main/main.c (80 samples + status_flags + vbus_mv + die_temp_c10 + CRC-16/MODBUS).
        """
        with self._param_lock:
            r_shunt = self._r_shunt_ohm
            invert = self._invert_polarity

        base_conv = (
            self.INA226_CONV_US[self._sim_vshct_idx]
            if chip_id == 0x26
            else self.INA228_CONV_US[self._sim_vshct_idx]
        )
        # Effective sample spacing reflects conversion time & hardware averaging
        avg_factor = self.AVG_FACTORS[self._sim_avg_idx]
        dt_us = int(min(32000, max(50, base_conv * min(avg_factor, 16))))

        n_samples = self.SAMPLES_PER_PACKET_80
        dt_arr = np.full(n_samples, dt_us, dtype=np.uint16)

        t_us_vec = self._sim_time_us + np.arange(1, n_samples + 1, dtype=np.int64) * dt_us
        self._sim_time_us = int(t_us_vec[-1])

        if self._sim_sleep_mode:
            current_uA = np.zeros(n_samples, dtype=np.float64)
        else:
            phase_ms = (t_us_vec % 500_000) / 1000.0
            current_uA = np.full(n_samples, 2.4, dtype=np.float64)

            m1 = (phase_ms >= 0.0) & (phase_ms < 0.8)
            current_uA[m1] = 1800.0 + 2200.0 * (phase_ms[m1] / 0.8)

            m2 = (phase_ms >= 0.8) & (phase_ms < 1.3)
            current_uA[m2] = 5400.0

            m3_tx = (phase_ms >= 1.3) & (phase_ms < 1.75)
            current_uA[m3_tx] = 14_650.0
            m3_rx = (phase_ms >= 1.75) & (phase_ms < 2.15)
            current_uA[m3_rx] = 6_200.0

            m4_tx = (phase_ms >= 2.25) & (phase_ms < 2.70)
            current_uA[m4_tx] = 15_100.0
            m4_rx = (phase_ms >= 2.70) & (phase_ms < 3.10)
            current_uA[m4_rx] = 6_150.0

            m5_tx = (phase_ms >= 3.20) & (phase_ms < 3.65)
            current_uA[m5_tx] = 14_400.0
            m5_rx = (phase_ms >= 3.65) & (phase_ms < 4.05)
            current_uA[m5_rx] = 6_100.0

            m6 = (phase_ms >= 4.05) & (phase_ms < 4.80)
            decay = np.exp(-(phase_ms[m6] - 4.05) / 0.25)
            current_uA[m6] = 2.4 + 3400.0 * decay

            sub_100 = phase_ms % 100.0
            m_sens = (phase_ms > 50.0) & (sub_100 >= 0.0) & (sub_100 < 1.6)
            current_uA[m_sens] = 440.0

            base_noise = 0.30 if chip_id == 0x26 else 0.08
            noise_sigma = base_noise / np.sqrt(float(avg_factor))
            current_uA += self._sim_rng.normal(0.0, noise_sigma, size=n_samples)

        sign = -1.0 if invert else 1.0
        shunt_nv = np.round(current_uA * sign * r_shunt * 1000.0).astype(np.int32)

        # Simulate battery VBUS droop proportional to peak load current (3300 mV nominal, 5.5 Ohm internal R)
        peak_mA = float(np.max(current_uA)) / 1000.0
        vbus_mv = int(round(max(2500.0, 3300.0 - peak_mA * 5.2 + self._sim_rng.normal(0.0, 0.4))))
        die_temp_c10 = int(265 + round(self._sim_rng.normal(0.0, 1.0))) if chip_id == 0x28 else 254

        # Build status_flags bitfield matching main.c
        flags = STATUS_BIT_I2C_1MHZ_OK
        if not self._sim_sleep_mode:
            flags |= STATUS_BIT_SENSOR_ACTIVE
        if chip_id == 0x28 and self._sim_ina228_range != 0:
            flags |= STATUS_BIT_HIGH_PREC_RANGE
        max_shunt_uv = float(np.max(np.abs(shunt_nv))) / 1000.0
        if self._sim_alert_uv > 0 and max_shunt_uv >= float(self._sim_alert_uv):
            flags |= STATUS_BIT_HW_ALERT

        payload_arr = np.empty(n_samples, dtype=self.SAMPLE_DTYPE)
        payload_arr["dt_us"] = dt_arr
        payload_arr["shunt_nv"] = shunt_nv

        header = struct.pack(
            "<BBBBHhB",
            0xAA,
            0x55,
            chip_id,
            flags,
            vbus_mv,
            die_temp_c10,
            n_samples,
        )
        frame_body = header + payload_arr.tobytes()
        crc = crc16_modbus(frame_body, 0xFFFF)
        return frame_body + struct.pack("<H", crc)

    def _process_valid_packet(
        self,
        packet: bytes,
        payload_offset: int,
        sample_count: int,
        vbus_mv: Optional[int] = None,
        die_temp_c10: Optional[int] = None,
        status_flags: Optional[int] = None,
    ) -> None:
        """Unpack samples, apply R_shunt, polarity, and Tare, and push to ring buffer."""
        self.chip_id = int(packet[2])
        self.valid_packets += 1
        samples = np.frombuffer(
            packet,
            dtype=self.SAMPLE_DTYPE,
            count=sample_count,
            offset=payload_offset,
        )

        dt_us = samples["dt_us"].astype(np.float64)
        shunt_nv = samples["shunt_nv"].astype(np.float64)

        if self.chip_id == 0x26:
            fs_limit_nv = 81_500_000.0
        else:
            hi_prec = bool(status_flags & STATUS_BIT_HIGH_PREC_RANGE) if status_flags is not None else False
            fs_limit_nv = 40_800_000.0 if hi_prec else 163_000_000.0
        clipped = bool(np.any(np.abs(shunt_nv) >= fs_limit_nv))

        with self._param_lock:
            r_shunt = self._r_shunt_ohm
            polarity = -1.0 if self._invert_polarity else 1.0
            tare_active = self._tare_active
            tare_offset = self._tare_offset_uA

        raw_uA = (shunt_nv / (r_shunt * 1000.0)) * polarity

        if tare_active:
            with self._param_lock:
                self._tare_buffer.extend(raw_uA.tolist())
                if len(self._tare_buffer) >= self._tare_target_count:
                    new_offset = float(np.mean(self._tare_buffer[:self._tare_target_count]))
                    self._tare_offset_uA = new_offset
                    self._tare_active = False
                    self._tare_buffer = []
                    tare_offset = new_offset
                    self.tare_completed.emit(new_offset)

        calibrated_uA = raw_uA - tare_offset
        self.engine.push_batch(
            dt_us,
            calibrated_uA,
            clipped=clipped,
            vbus_mv=vbus_mv,
            die_temp_c10=die_temp_c10,
            status_flags=status_flags,
        )

    def _extract_ascii_messages(self, prefix_bytes: bytes) -> None:
        """Parse any ASCII ACK:/STATUS:/ERR: lines preceding a binary sync header."""
        try:
            text = prefix_bytes.decode("ascii", errors="ignore")
            for line in text.splitlines():
                clean = line.strip()
                if clean.startswith(("ACK:", "STATUS:", "ERR:", "PONG:")):
                    self.hw_message_received.emit(clean)
        except Exception:
            pass

    def _consume_byte_buffer(self, rx_buf: bytearray, strict_crc: bool = True) -> None:
        """
        Scan incoming bytearray for 0xAA 0x55 sync headers using a single-pass
        cursor `pos` (avoiding O(N^2) bytearray shifts), validate 491-byte
        (921.6 kbps ESP32 daq_frame_t) or 306/305-byte legacy frames, and
        automatically resynchronize on byte drops or interleaved ASCII responses.
        """
        buf_len = len(rx_buf)
        pos = 0
        while buf_len - pos >= self.PACKET_SIZE_305:
            sync_pos = rx_buf.find(self.SYNC_BYTES, pos)
            if sync_pos < 0:
                if buf_len - pos > 4:
                    self._extract_ascii_messages(bytes(rx_buf[pos:buf_len - 1]))
                if rx_buf[buf_len - 1] == 0xAA:
                    pos = buf_len - 1
                else:
                    pos = buf_len
                break

            if sync_pos > pos:
                self._extract_ascii_messages(bytes(rx_buf[pos:sync_pos]))
                pos = sync_pos
                if buf_len - pos < self.PACKET_SIZE_305:
                    break

            chip_byte = rx_buf[pos + 2]
            if chip_byte in (0x26, 0x28):
                # 1. Primary 491-byte CP2102N-aligned frame (1..80 valid samples at offset 8)
                if buf_len - pos >= 9 and 1 <= rx_buf[pos + 8] <= self.SAMPLES_PER_PACKET_80:
                    if buf_len - pos < self.PACKET_SIZE_491:
                        break
                    cand491 = bytes(rx_buf[pos:pos + self.PACKET_SIZE_491])
                    if validate_packet_crc(cand491) or not strict_crc:
                        _, _, _, flags, vbus_mv, temp_c10, scnt = struct.unpack_from("<BBBBHhB", cand491, 0)
                        self._process_valid_packet(
                            cand491,
                            payload_offset=9,
                            sample_count=scnt,
                            vbus_mv=vbus_mv,
                            die_temp_c10=temp_c10,
                            status_flags=flags,
                        )
                        pos += self.PACKET_SIZE_491
                        continue
                    if (
                        buf_len - pos >= self.PACKET_SIZE_491 + 2
                        and rx_buf[pos + self.PACKET_SIZE_491] == 0xAA
                        and rx_buf[pos + self.PACKET_SIZE_491 + 1] == 0x55
                    ):
                        _, _, _, flags, vbus_mv, temp_c10, scnt = struct.unpack_from("<BBBBHhB", cand491, 0)
                        self._process_valid_packet(
                            cand491,
                            payload_offset=9,
                            sample_count=scnt,
                            vbus_mv=vbus_mv,
                            die_temp_c10=temp_c10,
                            status_flags=flags,
                        )
                        pos += self.PACKET_SIZE_491
                        continue

                # 2. Fallback 306-byte 50-sample frame (sample_count == 50 at offset 3)
                if rx_buf[pos + 3] == self.SAMPLES_PER_PACKET_50:
                    if buf_len - pos < self.PACKET_SIZE_306:
                        break
                    cand306 = bytes(rx_buf[pos:pos + self.PACKET_SIZE_306])
                    if validate_packet_crc(cand306) or not strict_crc:
                        self._process_valid_packet(
                            cand306,
                            payload_offset=4,
                            sample_count=self.SAMPLES_PER_PACKET_50,
                        )
                        pos += self.PACKET_SIZE_306
                        continue

                # 3. Fallback 305-byte 50-sample frame
                cand305 = bytes(rx_buf[pos:pos + self.PACKET_SIZE_305])
                if validate_packet_crc(cand305) or not strict_crc:
                    self._process_valid_packet(
                        cand305,
                        payload_offset=3,
                        sample_count=self.SAMPLES_PER_PACKET_50,
                    )
                    pos += self.PACKET_SIZE_305
                    continue

                self.crc_errors += 1

            pos += 2

        if pos > 0:
            del rx_buf[:pos]

    def run(self) -> None:
        self._running = True
        self.valid_packets = 0
        self.crc_errors = 0
        rx_buf = bytearray()

        is_sim = self._port_name in (self.SIM_PORT_INA226, self.SIM_PORT_INA228)
        if is_sim:
            sim_chip = 0x26 if self._port_name == self.SIM_PORT_INA226 else 0x28
            self.chip_id = sim_chip
            self._sim_vshct_idx = 0
            self._sim_avg_idx = 0
            self._sim_ina228_range = 1
            self._sim_alert_uv = 0
            self._sim_sleep_mode = False
            self.connected = True
            self.status_changed.emit(True, self._port_name)
            next_t = time.perf_counter()

            while self._running:
                self._handle_sim_commands()
                base_conv = (
                    self.INA226_CONV_US[self._sim_vshct_idx]
                    if sim_chip == 0x26
                    else self.INA228_CONV_US[self._sim_vshct_idx]
                )
                avg_f = min(16, self.AVG_FACTORS[self._sim_avg_idx])
                dt_us = min(32000, max(50, base_conv * avg_f))
                pkt_interval_s = (self.SAMPLES_PER_PACKET_80 * dt_us) / 1_000_000.0

                now = time.perf_counter()
                if now >= next_t:
                    loops = 0
                    while next_t <= now and self._running and loops < 6:
                        pkt = self._generate_simulated_packet_491(sim_chip)
                        rx_buf.extend(pkt)
                        next_t += pkt_interval_s
                        loops += 1
                    if next_t < now:
                        next_t = now
                    self._consume_byte_buffer(rx_buf, strict_crc=True)
                else:
                    time.sleep(0.002)

            self.connected = False
            self.status_changed.emit(False, "DISCONNECTED")
            return

        # Real Hardware Serial Port (default 921,600 baud / 921.6 kbps)
        ser: Optional[serial.Serial] = None
        try:
            ser = serial.Serial()
            ser.port = self._port_name
            ser.baudrate = self._baudrate
            ser.bytesize = serial.EIGHTBITS
            ser.parity = serial.PARITY_NONE
            ser.stopbits = serial.STOPBITS_ONE
            ser.timeout = 0.004
            # Prevent Windows DTR/RTS assertion from holding ESP32 in reset/bootloader
            ser.dtr = False
            ser.rts = False
            ser.open()
            try:
                ser.set_buffer_size(rx_size=131072, tx_size=16384)
            except Exception:
                pass
            ser.reset_input_buffer()
            self.connected = True
            self.status_changed.emit(True, self._port_name)

            while self._running and ser.is_open:
                # Drain any outgoing ASCII commands queued by UI controls
                while not self._tx_cmd_queue.empty():
                    try:
                        cmd_bytes = self._tx_cmd_queue.get_nowait()
                        ser.write(cmd_bytes)
                    except Exception:
                        break

                waiting = ser.in_waiting
                if waiting > 0:
                    chunk = ser.read(min(waiting, 65536))
                    if chunk:
                        rx_buf.extend(chunk)
                        self._consume_byte_buffer(rx_buf, strict_crc=True)
                    # Yield GIL briefly so the PyQt6 UI thread always stays ultra-responsive
                    time.sleep(0.001)
                else:
                    time.sleep(0.002)
        except Exception as exc:
            self.error_occurred.emit(f"Serial Error ({self._port_name}): {exc}")
        finally:
            if ser is not None and ser.is_open:
                try:
                    ser.close()
                except Exception:
                    pass
            self.connected = False
            self.status_changed.emit(False, "DISCONNECTED")
