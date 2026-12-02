# 02 — 921.6 kbps Binary Serial Protocol & Hardware Control Specification

## 1. Hardware Wiring & Physical Layer (`ESP32-WROOM-32` + `INA228` / `INA226`)

### I2C0 & High-Side Shunt Pinout (30-Pin ESP32-WROOM-32 DevKit V1)
- **`SDA`:** `GPIO 21` (`D21`) ↔ INA228 `SDA` (Pin 3 from left on bottom 4-pin header)
- **`SCL`:** `GPIO 22` (`D22`) ↔ INA228 `SCL` (Pin 2 from left on bottom 4-pin header)
- **`VCC`:** `3V3` (`3.3 V` strictly — **never 5V**) ↔ INA228 `VCC` (Pin 4 from left)
- **`GND`:** `GND` ↔ INA228 `GND` (Pin 1 from left) + shared **Common GND** with Power Supply `(-)` and DUT `GND`
- **`ALERT`:** Unwired (`HW_ALERT` is polled digitally over I2C via `DIAG_ALRT` `0x0B` on INA228 / `MASK_ENABLE` `0x06` on INA226)
- **Shunt Path (`R500 = 0.500 Ω` default):** Power Supply `(+)` → **Green Screw Terminal (`IN+`)** → `R500` → **Blue Screw Terminal (`IN-`)** → Load / DUT `(+)`
- **I2C Clock & Address:** Boots at **1,000,000 Hz (`1 MHz` Fast-Mode Plus)** on primary address `0x40` with automatic fallback to `400 kHz` and bus scan across `0x40..0x4F`.

### UART0 Physical Layer Configuration
- **Default Baud Rate:** `921,600` bps (`921.6 kbps` — maximum zero-aliasing native speed of classic CP2102 USB-UART bridges; UI dropdown also exposes `2 Mbps` and `3 Mbps` for custom high-speed bridge builds)
- **Framing:** `8N1` (8 Data Bits, No Parity, 1 Stop Bit, No Hardware Flow Control)
- **Windows Serial Buffer Tuning:** `ser.set_buffer_size(rx_size=131072, tx_size=16384)`
- **ESP32 Auto-Reset Protection:**
  - In `core/serial_worker.py`, `ser.dtr = False` and `ser.rts = False` are set **before** `ser.open()`. This prevents the CP210x/CH34x dual-transistor auto-reset circuit on ESP32 DevKits from pulling `EN` low when the desktop app connects.

---

## 2. 491-Byte Binary Telemetry Frame (`daq_frame_t`)

Every telemetry packet transmitted by `esp32-wroom/main/main.c` is **491 bytes** (`daq_frame_t`) in packed little-endian format (`SerialDAQWorker` also retains backward compatibility with legacy 306-byte and 305-byte 50-sample frames):

| Byte Offset | Field Name | Data Type | Size (Bytes) | Description |
| :--- | :--- | :--- | :--- | :--- |
| `0..1` | `sync` | `uint8[2]` | `2` | Fixed magic sync bytes: `0xAA`, `0x55` |
| `2` | `chip_type` | `uint8` | `1` | `0x26` = **INA226 (16-Bit)**, `0x28` = **INA228 (20-Bit)** |
| `3` | `status_flags` | `uint8` | `1` | Bit0=`SENSOR_ACTIVE`, Bit1=`HW_ALERT`, Bit2=`HIGH_PREC_RANGE`, Bit3=`I2C_1MHZ_OK` |
| `4..5` | `vbus_mv` | `uint16` | `2` | Bus voltage in millivolts (`mV`, little-endian) |
| `6..7` | `die_temp_c10` | `int16` | `2` | Sensor die temperature in `0.1 °C` (`265` = `26.5 °C`; `0` on INA226) |
| `8` | `sample_count` | `uint8` | `1` | Number of valid samples in payload (`1..80`; unused tail zero-padded) |
| `9..488` | `samples[80]` | `Sample[80]` | `480` | Up to 80 consecutive samples, 6 bytes each (`<Hi`: `uint16 dt_us, int32 shunt_nv`) |
| `489..490` | `crc16` | `uint16` | `2` | 16-bit **CRC-16/MODBUS** (`poly 0xA001`, `init 0xFFFF`) over bytes `[0..488]` |

---

## 3. Bidirectional ASCII Hardware Control Commands (`PC → ESP32`)

The UI Hardware Sensor Mode & Filter Strip transmits newline-terminated ASCII commands (`\n`) over `UART0` at `921,600 baud` to Core 0 of the ESP32 (`uart_rx_command_task`):

| Command Format | Example | Description & Firmware Response |
| :--- | :--- | :--- |
| `CFG:<vshct>,<avg>\n` | `CFG:0,0\n` / `CFG:4,2\n` | Sets Shunt Conversion Time index (`0..7`) and Hardware Averaging index (`0..7`). `CFG:0,0` = Spike Hunt (`140µs`/`50µs`, `AVG=1`); `CFG:4,2` = Deep Sleep (`1.10ms`/`540µs`, `AVG=16`). Replies `ACK:CFG=<v>,<a>\n`. |
| `RANGE:<0\|1>\n` | `RANGE:1\n` | Switches INA228 input PGA gain between `1` (`±40.96 mV` Hi-Res, `78.125 nV/LSB`) and `0` (`±163.84 mV` Hi-Peak, `312.5 nV/LSB`). Replies `ACK:RANGE=<r>\n`. |
| `ALERT_UV:<shunt_uv>\n` | `ALERT_UV:10000\n` | Programs the sensor's internal hardware over-current comparator (`SOL` on INA226, `SOVL` on INA228) in microvolts ($\mu\text{V} = I_{\text{mA}} \times R_{\text{shunt}} \times 1000$). `ALERT_UV:0` disables the comparator. Replies `ACK:ALERT_UV=<uv>\n`. |
| `SLEEP:<0\|1>\n` | `SLEEP:1\n` | Places the INA226/INA228 into `< 2 µA` hardware power-down standby mode (`1`) or wakes into continuous shunt mode (`0`). Replies `ACK:SLEEP=<s>\n`. |
| `RST_CHIP\n` | `RST_CHIP\n` | Soft-resets all sensor registers, restores defaults, clears alert latches, and re-probes the 1 MHz I2C bus. Replies `ACK:RST_CHIP,CHIP=...,ID=...,ADDR=...,CLK=...\n`. |
