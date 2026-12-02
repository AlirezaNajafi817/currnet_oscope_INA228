# -*- coding: utf-8 -*-
"""
Pre-Allocated 2,000,000-Sample Circular Buffer, Float64 Coulomb/Energy Engine
& Direct-to-Disk Background CSV Streamer
=============================================================================
Holds ~3-5 minutes of continuous full-rate telemetry in pre-allocated float64
NumPy arrays for instant oscilloscope zooming, while optionally streaming
unlimited multi-hour (time_s, current_uA, vbus_V, power_mW) chunks directly
to disk on a background writer thread with near-zero RAM overhead.
"""

from __future__ import annotations

import csv
import queue
import threading
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np


# Status flag bit masks from 491-byte ESP32 firmware header
STATUS_BIT_SENSOR_ACTIVE = 1 << 0
STATUS_BIT_HW_ALERT = 1 << 1
STATUS_BIT_HIGH_PREC_RANGE = 1 << 2
STATUS_BIT_I2C_1MHZ_OK = 1 << 3


@dataclass
class TelemetrySnapshot:
    """Immutable snapshot passed to the 60 FPS renderer each frame."""
    connected: bool
    port_name: str
    chip_id: int
    chip_name: str
    sample_rate_hz: float
    live_uA: float
    peak_uA: float
    avg_uA: float
    total_uAh: float
    total_mWh: float
    vbus_v: float
    vbus_min_v: float
    power_mw: float
    die_temp_c: float
    status_flags: int
    elapsed_s: float
    total_samples: int
    clip_detected: bool
    crc_errors: int
    latest_time_s: float


class DirectDiskCSVStreamer:
    """
    Asynchronous background CSV writer that flushes raw timestamped
    (time_s, current_uA, vbus_V, power_mW) chunks directly to disk so
    multi-hour battery tests consume near-zero RAM.
    """

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Optional[Tuple[np.ndarray, np.ndarray, float]]] = queue.SimpleQueue()
        self._thread: Optional[threading.Thread] = None
        self._active: bool = False
        self.file_path: str = ""
        self.samples_written: int = 0

    @property
    def is_recording(self) -> bool:
        return self._active

    def start(self, file_path: str, metadata_header: str = "") -> None:
        if self._active:
            self.stop()
        self.file_path = file_path
        self.samples_written = 0
        self._active = True
        self._thread = threading.Thread(
            target=self._writer_loop,
            args=(file_path, metadata_header),
            daemon=True,
            name="DirectDiskCSVWriter",
        )
        self._thread.start()

    def enqueue_chunk(self, t_arr: np.ndarray, i_uA_arr: np.ndarray, vbus_v: float) -> None:
        if self._active:
            self._queue.put((t_arr.copy(), i_uA_arr.copy(), float(vbus_v)))

    def stop(self) -> int:
        if not self._active:
            return self.samples_written
        self._active = False
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        return self.samples_written

    def _writer_loop(self, file_path: str, metadata_header: str) -> None:
        try:
            with open(file_path, mode="w", encoding="utf-8", buffering=65536) as f:
                if metadata_header:
                    f.write(f"# {metadata_header}\n")
                f.write("time_s,current_uA,vbus_V,power_mW\n")
                chunks_since_flush = 0
                while True:
                    item = self._queue.get()
                    if item is None:
                        break
                    t_arr, i_arr, vbus_v = item
                    p_mw_arr = (i_arr * vbus_v) / 1000.0
                    v_str = f"{vbus_v:.4f}"
                    lines = [
                        f"{t_arr[k]:.6f},{i_arr[k]:.3f},{v_str},{p_mw_arr[k]:.5f}\n"
                        for k in range(len(t_arr))
                    ]
                    f.writelines(lines)
                    self.samples_written += len(t_arr)
                    chunks_since_flush += 1
                    if chunks_since_flush >= 25:
                        f.flush()
                        chunks_since_flush = 0
                f.flush()
        except Exception:
            self._active = False


class RingBufferCoulombEngine:
    """
    Pre-allocated 2,000,000-sample float64 NumPy ring buffer (~3-5 minutes of
    full-rate history) paired with continuous float64 Coulomb & Energy integration,
    auxiliary VBUS/Temperature/Alert tracking, and Direct-to-Disk CSV streaming.
    """

    CAPACITY = 2_000_000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.time_ring = np.zeros(self.CAPACITY, dtype=np.float64)
        self.curr_ring = np.zeros(self.CAPACITY, dtype=np.float64)
        self.dt_ring = np.zeros(self.CAPACITY, dtype=np.float64)

        self.write_idx: int = 0
        self.total_samples: int = 0
        self.cursor_time_s: float = 0.0
        self.data_version: int = 0

        # Float64 Coulomb, Energy & time-weighted average accumulators
        self.total_uAh: float = 0.0
        self.total_mWh: float = 0.0
        self.accum_i_dt_uA_us: float = 0.0
        self.accum_dt_us: float = 0.0

        self.live_uA: float = 0.0
        self.peak_uA: float = 0.0
        self.avg_uA: float = 0.0
        self.sample_rate_hz: float = 0.0

        # Auxiliary telemetry from 491-byte header
        self.vbus_v: float = 0.0
        self.vbus_min_v: float = 0.0
        self._has_vbus_sample: bool = False
        self.die_temp_c: float = 25.0
        self.power_mw: float = 0.0
        self.status_flags: int = STATUS_BIT_SENSOR_ACTIVE | STATUS_BIT_I2C_1MHZ_OK
        self.hw_alert_latched: bool = False

        self.clip_detected: bool = False
        self.last_clip_wall_time: float = 0.0

        # Direct-to-disk background CSV streamer
        self.disk_streamer = DirectDiskCSVStreamer()

    def reset_all(self) -> None:
        """Clear ring buffer history and reset Coulomb / Energy / Peak / Droop counters."""
        with self._lock:
            self.write_idx = 0
            self.total_samples = 0
            self.cursor_time_s = 0.0
            self.total_uAh = 0.0
            self.total_mWh = 0.0
            self.accum_i_dt_uA_us = 0.0
            self.accum_dt_us = 0.0
            self.live_uA = 0.0
            self.peak_uA = 0.0
            self.avg_uA = 0.0
            self.vbus_min_v = self.vbus_v if self._has_vbus_sample else 0.0
            self.power_mw = 0.0
            self.hw_alert_latched = False
            self.clip_detected = False
            self.data_version += 1

    def reset_counters_only(self) -> None:
        """Reset Peak Max, True Average, Consumed Charge/Energy, V_min droop, and timer."""
        with self._lock:
            self.total_uAh = 0.0
            self.total_mWh = 0.0
            self.accum_i_dt_uA_us = 0.0
            self.accum_dt_us = 0.0
            self.peak_uA = self.live_uA
            self.avg_uA = self.live_uA
            self.vbus_min_v = self.vbus_v
            self.hw_alert_latched = False
            self.clip_detected = False
            self.data_version += 1

    def invert_existing_data(self) -> None:
        """Flip the sign of all buffered current samples and accumulated signed stats."""
        with self._lock:
            avail = min(self.total_samples, self.CAPACITY)
            if avail > 0:
                if self.total_samples <= self.CAPACITY:
                    self.curr_ring[0:avail] *= -1.0
                    self.peak_uA = float(np.max(self.curr_ring[0:avail]))
                else:
                    self.curr_ring *= -1.0
                    self.peak_uA = float(np.max(self.curr_ring))
            else:
                self.peak_uA = 0.0
            self.total_uAh = -self.total_uAh
            self.total_mWh = -self.total_mWh
            self.accum_i_dt_uA_us = -self.accum_i_dt_uA_us
            self.live_uA = -self.live_uA
            self.avg_uA = -self.avg_uA
            self.power_mw = -self.power_mw
            self.data_version += 1

    def rescale_existing_data(self, scale: float) -> None:
        """Proportionally rescale buffered current, Peak, Avg, and Charge when R_shunt changes."""
        if not np.isfinite(scale) or scale <= 0.0:
            return
        with self._lock:
            avail = min(self.total_samples, self.CAPACITY)
            if avail > 0:
                if self.total_samples <= self.CAPACITY:
                    self.curr_ring[0:avail] *= scale
                else:
                    self.curr_ring *= scale
            self.peak_uA *= scale
            self.total_uAh *= scale
            self.total_mWh *= scale
            self.accum_i_dt_uA_us *= scale
            self.live_uA *= scale
            self.avg_uA *= scale
            self.power_mw *= scale
            self.data_version += 1

    def push_batch(
        self,
        dt_us_arr: np.ndarray,
        current_uA_arr: np.ndarray,
        clipped: bool = False,
        vbus_mv: Optional[int] = None,
        die_temp_c10: Optional[int] = None,
        status_flags: Optional[int] = None,
    ) -> None:
        """
        Append a batch of samples (80+ samples per read batch) into the
        2,000,000-sample circular buffer, update float64 Coulomb & Energy
        integration, and forward to the Direct-to-Disk CSV streamer if recording.
        """
        n = len(current_uA_arr)
        if n == 0:
            return

        dt_f64 = dt_us_arr.astype(np.float64, copy=False)
        if dt_f64[0] <= 0.0 or np.any(dt_f64 <= 0.0):
            valid_dt = (dt_f64 > 0.0) & (dt_f64 < 5_000_000.0) & np.isfinite(dt_f64)
            fallback_dt = float(dt_f64[valid_dt][0]) if np.any(valid_dt) else 140.0
            dt_f64 = np.where(valid_dt, dt_f64, fallback_dt)
        i_f64 = current_uA_arr.astype(np.float64, copy=False)
        if not np.all(np.isfinite(i_f64)):
            i_f64 = np.nan_to_num(i_f64, nan=0.0, posinf=0.0, neginf=0.0)

        dt_s = dt_f64 * 1e-6
        batch_dt_us_sum = float(np.sum(dt_f64))
        batch_i_dt_sum = float(np.sum(i_f64 * dt_f64))
        batch_uAh = batch_i_dt_sum / 3_600_000_000.0
        peak_idx = int(np.argmax(np.abs(i_f64)))
        batch_peak = float(i_f64[peak_idx])
        batch_live = float(np.mean(i_f64[-8:])) if n >= 8 else float(i_f64[-1])

        with self._lock:
            if vbus_mv is not None and vbus_mv >= 0:
                # Treat < 80 mV as unwired / ADC floating floor so noise never fakes VBUS
                v_volts = (float(vbus_mv) / 1000.0) if vbus_mv >= 80 else 0.0
                self.vbus_v = v_volts
                if v_volts >= 0.08:
                    if not self._has_vbus_sample or self.vbus_min_v < 0.08 or v_volts < self.vbus_min_v:
                        self.vbus_min_v = v_volts
                    self._has_vbus_sample = True

            if die_temp_c10 is not None:
                self.die_temp_c = float(die_temp_c10) / 10.0

            if status_flags is not None:
                self.status_flags = int(status_flags)
                if status_flags & STATUS_BIT_HW_ALERT:
                    self.hw_alert_latched = True

            active_vbus = self.vbus_v if self.vbus_v >= 0.08 else 0.0
            # Energy in mWh: uAh * V / 1000.0 (0 when VBUS is not connected)
            batch_mWh = (batch_uAh * active_vbus) / 1000.0
            self.power_mw = (batch_live * active_vbus) / 1000.0

            t_offsets = np.cumsum(dt_s) + self.cursor_time_s
            self.cursor_time_s = float(t_offsets[-1])

            end_idx = self.write_idx + n
            if end_idx <= self.CAPACITY:
                self.time_ring[self.write_idx:end_idx] = t_offsets
                self.curr_ring[self.write_idx:end_idx] = i_f64
                self.dt_ring[self.write_idx:end_idx] = dt_f64
            else:
                first_part = self.CAPACITY - self.write_idx
                second_part = n - first_part
                self.time_ring[self.write_idx:self.CAPACITY] = t_offsets[:first_part]
                self.curr_ring[self.write_idx:self.CAPACITY] = i_f64[:first_part]
                self.dt_ring[self.write_idx:self.CAPACITY] = dt_f64[:first_part]

                self.time_ring[0:second_part] = t_offsets[first_part:]
                self.curr_ring[0:second_part] = i_f64[first_part:]
                self.dt_ring[0:second_part] = dt_f64[first_part:]

            self.write_idx = end_idx % self.CAPACITY
            self.total_samples += n
            self.data_version += 1

            # Continuous float64 Coulomb & Energy integration
            self.total_uAh += batch_uAh
            self.total_mWh += batch_mWh
            self.accum_i_dt_uA_us += batch_i_dt_sum
            self.accum_dt_us += batch_dt_us_sum

            self.live_uA = batch_live
            if self.total_samples == n or abs(batch_peak) > abs(self.peak_uA):
                self.peak_uA = batch_peak

            if self.accum_dt_us > 0.0:
                self.avg_uA = self.accum_i_dt_uA_us / self.accum_dt_us

            if batch_dt_us_sum > 0.0:
                inst_rate = (n * 1_000_000.0) / batch_dt_us_sum
                if self.sample_rate_hz <= 0.0:
                    self.sample_rate_hz = inst_rate
                else:
                    self.sample_rate_hz = 0.85 * self.sample_rate_hz + 0.15 * inst_rate

            now = time.perf_counter()
            if clipped:
                self.clip_detected = True
                self.last_clip_wall_time = now
            elif self.clip_detected and (now - self.last_clip_wall_time > 1.5):
                self.clip_detected = False

        if self.disk_streamer.is_recording:
            self.disk_streamer.enqueue_chunk(t_offsets, i_f64, active_vbus)

    def get_recent_window(
        self,
        duration_s: float,
        max_samples: int = 1_500_000,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Return chronological (time_s, current_uA, dt_us) arrays covering the
        last `duration_s` seconds of captured data. Thread-safe and fast.
        """
        with self._lock:
            avail = min(self.total_samples, self.CAPACITY)
            if avail == 0:
                empty = np.empty(0, dtype=np.float64)
                return empty, empty, empty

            rate = max(self.sample_rate_hz, 7500.0)
            est_count = int(min(avail, max(2048, min(max_samples, duration_s * rate * 1.45))))

            w = self.write_idx
            if w >= est_count:
                t_slice = self.time_ring[w - est_count:w].copy()
                i_slice = self.curr_ring[w - est_count:w].copy()
                dt_slice = self.dt_ring[w - est_count:w].copy()
            else:
                part1 = est_count - w
                t_slice = np.concatenate((self.time_ring[self.CAPACITY - part1:self.CAPACITY], self.time_ring[0:w]))
                i_slice = np.concatenate((self.curr_ring[self.CAPACITY - part1:self.CAPACITY], self.curr_ring[0:w]))
                dt_slice = np.concatenate((self.dt_ring[self.CAPACITY - part1:self.CAPACITY], self.dt_ring[0:w]))

        if len(t_slice) == 0:
            return t_slice, i_slice, dt_slice

        t_end = t_slice[-1]
        t_min = t_end - duration_s
        idx0 = int(np.searchsorted(t_slice, t_min, side="left"))
        if idx0 > 0:
            idx0 = max(0, idx0 - 1)
        return t_slice[idx0:], i_slice[idx0:], dt_slice[idx0:]

    def export_all_chronological(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return all valid samples stored in the ring buffer in chronological order."""
        with self._lock:
            avail = min(self.total_samples, self.CAPACITY)
            if avail == 0:
                empty = np.empty(0, dtype=np.float64)
                return empty, empty, empty
            w = self.write_idx
            if self.total_samples <= self.CAPACITY:
                return (
                    self.time_ring[0:avail].copy(),
                    self.curr_ring[0:avail].copy(),
                    self.dt_ring[0:avail].copy(),
                )
            else:
                return (
                    np.concatenate((self.time_ring[w:self.CAPACITY], self.time_ring[0:w])),
                    np.concatenate((self.curr_ring[w:self.CAPACITY], self.curr_ring[0:w])),
                    np.concatenate((self.dt_ring[w:self.CAPACITY], self.dt_ring[0:w])),
                )

    def load_from_csv_log(self, file_path: str) -> int:
        """
        Load a recorded CSV scope log (either exported ring buffer CSV or
        Direct-to-Disk stream CSV) into the circular buffer and recompute
        exact Coulomb/Energy integration, True Average, and Peak Max.
        """
        dt_list: list[float] = []
        curr_list: list[float] = []
        ts_list: list[float] = []
        vbus_last_mv: int = 3300

        with open(file_path, mode="r", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f)
            header_map: dict[str, int] = {}
            for row in reader:
                if not row:
                    continue
                first = row[0].strip()
                if first.startswith("#"):
                    continue
                try:
                    float(first)
                except ValueError:
                    for idx, col_name in enumerate(row):
                        header_map[col_name.strip().lower()] = idx
                    continue

                if header_map:
                    t_idx = header_map.get("timestamp_s", header_map.get("time_s", 0))
                    dt_idx = header_map.get("dt_us", -1)
                    i_idx = header_map.get("current_ua", 1 if dt_idx < 0 else 2)
                    v_idx = header_map.get("vbus_v", -1)

                    t_val = float(row[t_idx]) if 0 <= t_idx < len(row) else 0.0
                    dt_val = float(row[dt_idx]) if 0 <= dt_idx < len(row) else 0.0
                    i_val = float(row[i_idx]) if 0 <= i_idx < len(row) else 0.0
                    if 0 <= v_idx < len(row):
                        vbus_last_mv = int(round(float(row[v_idx]) * 1000.0))
                else:
                    if len(row) >= 3:
                        t_val = float(row[0])
                        dt_val = float(row[1])
                        i_val = float(row[2])
                    elif len(row) == 2:
                        t_val = float(row[0])
                        dt_val = 0.0
                        i_val = float(row[1])
                    else:
                        continue

                ts_list.append(t_val)
                dt_list.append(dt_val)
                curr_list.append(i_val)

        if not curr_list:
            return 0

        curr_arr = np.asarray(curr_list, dtype=np.float64)
        dt_arr = np.asarray(dt_list, dtype=np.float64)
        ts_arr = np.asarray(ts_list, dtype=np.float64)

        if np.all(dt_arr <= 0.0) and len(ts_arr) > 1:
            diffs_s = np.diff(ts_arr)
            median_dt_s = float(np.median(diffs_s[diffs_s > 0])) if np.any(diffs_s > 0) else 0.00014
            dt_arr = np.empty_like(ts_arr)
            dt_arr[0] = median_dt_s * 1e6
            dt_arr[1:] = np.where(diffs_s > 0, diffs_s * 1e6, median_dt_s * 1e6)

        if len(curr_arr) > self.CAPACITY:
            curr_arr = curr_arr[-self.CAPACITY:]
            dt_arr = dt_arr[-self.CAPACITY:]

        self.reset_all()
        self.push_batch(dt_arr, curr_arr, clipped=False, vbus_mv=vbus_last_mv)
        return len(curr_arr)
