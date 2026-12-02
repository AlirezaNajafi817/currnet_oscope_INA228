/**
 * @file main.c
 * @brief High-speed, zero-bottleneck Current Oscilloscope DAQ firmware for
 * ESP32-WROOM-32.
 *
 * Streams 491-byte binary frames (80 samples + VBUS, die temperature,
 * hardware alert flags, and CRC-16/MODBUS) over UART0 at 921,600 baud (maximum
 * native hardware rate of classic CP2102 USB-UART bridges; zero aliasing) from
 * an INA226 (16-bit) or INA228 (20-bit) current sensor over I2C (1 MHz
 * Fast-Mode Plus with automatic 400 kHz fallback and 0x40..0x4F auto-scan).
 *
 * Dual-core partitioning:
 *   - Core 1 (daq_acquisition_task): Owns I2C master & ISR, tight shunt
 * polling, microsecond timestamping, once-per-packet auxiliary telemetry, and
 * framing.
 *   - Core 0 (uart_rx_command_task): Owns UART0 ISR & non-blocking ASCII
 * command parser.
 */

#include <inttypes.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/uart.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "hal/i2c_ll.h"
#include "soc/i2c_struct.h"

/* -------------------------------------------------------------------------- */
/* Hardware & Protocol Constants                                              */
/* -------------------------------------------------------------------------- */

#define I2C_PORT_NUM I2C_NUM_0
#define I2C_SDA_PIN GPIO_NUM_21
#define I2C_SCL_PIN GPIO_NUM_22
#define I2C_FREQ_FAST_PLUS_HZ 1000000U
#define I2C_FREQ_FAST_HZ 400000U
#define I2C_PRIMARY_ADDR 0x40U
#define I2C_INA_ADDR_MIN 0x40U
#define I2C_INA_ADDR_MAX 0x4FU
#define I2C_GLITCH_IGNORE_CNT 7U
#define I2C_INIT_TIMEOUT_MS 25
#define I2C_STREAM_TIMEOUT_MS 10
#define I2C_MAX_CONSEC_ERRS 5U
#define I2C_RECONNECT_WAIT_MS 250U

#define UART_PORT_NUM UART_NUM_0
#define UART_BAUD_RATE 921600
#define UART_TX_RING_SIZE 16384
#define UART_RX_RING_SIZE 2048
#define UART_RX_CMD_MAX_LEN 64U

/* Minimum start-to-start sample period (us): ~13.2 kSPS (~81 KB/s), safely
 * under 921,600 baud (92.16 KB/s) with zero UART backpressure and >50 us INA228
 * VSHCT. */
#define MIN_SAMPLE_PERIOD_US 74U

#define FRAME_SYNC_0 0xAAU
#define FRAME_SYNC_1 0x55U
#define FRAME_SAMPLES 80U

#define CHIP_TYPE_NONE 0x00U
#define CHIP_TYPE_INA226 0x26U
#define CHIP_TYPE_INA228 0x28U

/* Packet status_flags bitfield */
#define STATUS_BIT_SENSOR_ACTIVE (1U << 0U)
#define STATUS_BIT_HW_ALERT (1U << 1U)
#define STATUS_BIT_HIGH_PREC_RANGE (1U << 2U)
#define STATUS_BIT_I2C_1MHZ_OK (1U << 3U)

/* Common ID Register Probes */
#define INA_REG_SPEC_ID 0xFFU
#define INA228_REG_DEVICE_ID                                                   \
  0x3FU /* TI INA228 datasheet DEVICE_ID register                              \
         */
#define INA226_ID_MASK 0xFFF0U
#define INA226_ID_PREFIX 0x2260U
#define INA228_ID_MASK 0xFFF0U
#define INA228_ID_PREFIX 0x2280U

/* INA226 Register Map & Constants */
#define INA226_REG_CONFIG 0x00U
#define INA226_REG_VSHUNT 0x01U
#define INA226_REG_VBUS 0x02U
#define INA226_REG_MASK_ENABLE 0x06U
#define INA226_REG_ALERT_LIMIT 0x07U
#define INA226_CFG_RESET 0x8000U
#define INA226_CFG_BASE 0x4000U
#define INA226_MODE_POWER_DOWN 0x0000U
#define INA226_MODE_BUS_TRIG 0x0002U
#define INA226_MODE_SHUNT_CONT 0x0005U
#define INA226_MASK_SOL 0x8000U /* Alert on Shunt Over-Voltage */
#define INA226_MASK_AFF 0x0010U /* Alert Function Flag */
#define INA226_MASK_CVRF 0x0008U /* Conversion Ready Flag */
#define INA226_MASK_OVF 0x0004U /* Math Overflow Flag */
#define INA226_LSB_NV 2500      /* 2.5 uV / LSB = 2500 nV */

/* INA228 Register Map & Constants */
#define INA228_REG_CONFIG 0x00U
#define INA228_REG_ADC_CONFIG 0x01U
#define INA228_REG_VSHUNT 0x04U
#define INA228_REG_VBUS 0x05U
#define INA228_REG_DIETEMP 0x06U
#define INA228_REG_DIAG_ALRT 0x0BU
#define INA228_REG_SOVL 0x0CU
#define INA228_CFG_RESET 0x8000U
#define INA228_CFG_RSTACC 0x4000U
#define INA228_CFG_ADCRANGE_1 0x0010U /* +/-40.96 mV,  78.125 nV/LSB */
#define INA228_CFG_ADCRANGE_0 0x0000U /* +/-163.84 mV, 312.5 nV/LSB */
#define INA228_ADC_MODE_POWER_DOWN 0x0000U
#define INA228_ADC_MODE_BUS_TEMP_TR 0x5000U /* Triggered VBUS + DIETEMP, 50us, AVG=1 */
#define INA228_ADC_MODE_SHUNT_CONT 0xB000U /* Continuous Shunt Only */
#define INA228_DIAG_MATHOF 0x0200U
#define INA228_DIAG_SHNTOL 0x0040U
#define INA228_DIAG_SHNTUL 0x0020U
#define INA228_DIAG_CNVRF 0x0002U
#define INA228_SOVL_DISABLED 0x7FFFU

/* FreeRTOS Task Parameters */
#define DAQ_TASK_STACK_BYTES 4096U
#define DAQ_TASK_PRIO (configMAX_PRIORITIES - 2)
#define CMD_TASK_STACK_BYTES 3072U
#define CMD_TASK_PRIO 5U

/* -------------------------------------------------------------------------- */
/* CP2102N-Aligned 491-Byte Binary Frame (Packed, Little-Endian)              */
/* -------------------------------------------------------------------------- */

typedef struct __attribute__((packed)) {
  uint16_t dt_us;
  int32_t shunt_nv;
} daq_sample_t;

typedef struct __attribute__((packed)) {
  uint8_t sync[2];
  uint8_t chip_type;
  uint8_t status_flags;
  uint16_t vbus_mv;
  int16_t die_temp_c10;
  uint8_t sample_count;
  daq_sample_t samples[FRAME_SAMPLES];
  uint16_t crc16;
} daq_frame_t;

_Static_assert(sizeof(daq_sample_t) == 6, "daq_sample_t must be 6 bytes");
_Static_assert(sizeof(daq_frame_t) == 491, "daq_frame_t must be 491 bytes");
_Static_assert(offsetof(daq_frame_t, crc16) == 489, "crc16 offset must be 489");

/* -------------------------------------------------------------------------- */
/* Runtime State & Cross-Core Command Flags                                   */
/* -------------------------------------------------------------------------- */

typedef struct {
  bool connected;
  bool sleep_mode;
  bool hw_alert_triggered;
  bool shunt_ptr_armed;
  uint8_t chip_type;
  uint8_t i2c_addr;
  uint16_t device_id;
  uint32_t scl_freq_hz;
  uint8_t vshct_idx;
  uint8_t avg_idx;
  uint8_t ina228_range;
  uint32_t alert_uv;
  uint16_t last_vbus_mv;
  int16_t last_die_temp_c10;
  i2c_master_dev_handle_t active_dev;
} sensor_state_t;

static i2c_master_bus_handle_t s_i2c_bus = NULL;
static i2c_master_dev_handle_t s_dev_1mhz = NULL;
static i2c_master_dev_handle_t s_dev_400k = NULL;

static SemaphoreHandle_t s_uart_tx_mutex = NULL;
static TaskHandle_t s_daq_task_handle = NULL;

static sensor_state_t s_sensor = {
    .connected = false,
    .sleep_mode = false,
    .hw_alert_triggered = false,
    .shunt_ptr_armed = false,
    .chip_type = CHIP_TYPE_NONE,
    .i2c_addr = I2C_PRIMARY_ADDR,
    .device_id = 0,
    .scl_freq_hz = 0,
    .vshct_idx = 2, /* Default 150us (INA228) / 332us (INA226) for low-noise accuracy */
    .avg_idx = 1,   /* Default AVG 4x (5x lower sigma-delta noise than raw 50us) */
    .ina228_range = 1,
    .alert_uv = 0,
    .last_vbus_mv = 0,
    .last_die_temp_c10 = 0,
    .active_dev = NULL,
};

/* Cross-core atomic command staging (written by Core 0, consumed by Core 1) */
static atomic_bool s_req_cfg = false;
static atomic_uint_fast8_t s_req_vshct = 0;
static atomic_uint_fast8_t s_req_avg = 0;

static atomic_bool s_req_range = false;
static atomic_uint_fast8_t s_req_range_val = 1;

static atomic_bool s_req_alert = false;
static atomic_uint_fast32_t s_req_alert_uv = 0;

static atomic_bool s_req_sleep = false;
static atomic_bool s_req_sleep_val = false;

static atomic_bool s_req_rst_chip = false;

/* -------------------------------------------------------------------------- */
/* Utility & UART TX Helpers                                                  */
/* -------------------------------------------------------------------------- */

/**
 * @brief Compute CRC-16/MODBUS (poly 0x8005 reflected -> 0xA001, init 0xFFFF).
 */
static uint16_t crc16_modbus(const uint8_t *data, size_t len) {
  uint16_t crc = 0xFFFFU;
  for (size_t i = 0; i < len; i++) {
    crc ^= (uint16_t)data[i];
    for (int bit = 0; bit < 8; bit++) {
      if (crc & 0x0001U) {
        crc = (uint16_t)((crc >> 1U) ^ 0xA001U);
      } else {
        crc >>= 1U;
      }
    }
  }
  return crc;
}

static void uart_tx_atomic(const void *data, size_t len) {
  if (data == NULL || len == 0U) {
    return;
  }
  if (s_uart_tx_mutex != NULL) {
    xSemaphoreTake(s_uart_tx_mutex, portMAX_DELAY);
    uart_write_bytes(UART_PORT_NUM, data, len);
    xSemaphoreGive(s_uart_tx_mutex);
  } else {
    uart_write_bytes(UART_PORT_NUM, data, len);
  }
}

static void uart_tx_text(const char *text) {
  if (text != NULL) {
    uart_tx_atomic(text, strlen(text));
  }
}

static const char *chip_type_name(uint8_t chip_type) {
  switch (chip_type) {
  case CHIP_TYPE_INA226:
    return "INA226";
  case CHIP_TYPE_INA228:
    return "INA228";
  default:
    return "NONE";
  }
}

/* -------------------------------------------------------------------------- */
/* I2C Register Access Helpers                                                */
/* -------------------------------------------------------------------------- */

static esp_err_t i2c_write_reg16(i2c_master_dev_handle_t dev, uint8_t reg,
                                 uint16_t value) {
  s_sensor.shunt_ptr_armed = false;
  const uint8_t tx[3] = {
      reg,
      (uint8_t)((value >> 8U) & 0xFFU),
      (uint8_t)(value & 0xFFU),
  };
  return i2c_master_transmit(dev, tx, sizeof(tx), I2C_INIT_TIMEOUT_MS);
}

static esp_err_t i2c_read_reg16(i2c_master_dev_handle_t dev, uint8_t reg,
                                uint16_t *out_val, int timeout_ms) {
  s_sensor.shunt_ptr_armed = false;
  uint8_t rx[2] = {0};
  esp_err_t err =
      i2c_master_transmit_receive(dev, &reg, 1, rx, sizeof(rx), timeout_ms);
  if (err == ESP_OK) {
    *out_val = (uint16_t)(((uint16_t)rx[0] << 8U) | (uint16_t)rx[1]);
  }
  return err;
}

static esp_err_t i2c_read_reg24(i2c_master_dev_handle_t dev, uint8_t reg,
                                uint32_t *out_val, int timeout_ms) {
  s_sensor.shunt_ptr_armed = false;
  uint8_t rx[3] = {0};
  esp_err_t err =
      i2c_master_transmit_receive(dev, &reg, 1, rx, sizeof(rx), timeout_ms);
  if (err == ESP_OK) {
    *out_val =
        ((uint32_t)rx[0] << 16U) | ((uint32_t)rx[1] << 8U) | (uint32_t)rx[2];
  }
  return err;
}

static esp_err_t i2c_set_target_addr(uint8_t addr) {
  esp_err_t err =
      i2c_master_device_change_address(s_dev_1mhz, addr, I2C_INIT_TIMEOUT_MS);
  if (err != ESP_OK) {
    return err;
  }
  return i2c_master_device_change_address(s_dev_400k, addr,
                                          I2C_INIT_TIMEOUT_MS);
}

/* -------------------------------------------------------------------------- */
/* Sensor Configuration & Register Helpers                                    */
/* -------------------------------------------------------------------------- */

static uint16_t ina226_build_config(uint8_t vshct_idx, uint8_t avg_idx,
                                    bool sleep_mode) {
  const uint16_t mode =
      sleep_mode ? INA226_MODE_POWER_DOWN : INA226_MODE_SHUNT_CONT;
  return (uint16_t)(INA226_CFG_BASE | (((uint16_t)(avg_idx & 0x07U)) << 9U) |
                    (((uint16_t)(vshct_idx & 0x07U)) << 3U) | mode);
}

static uint16_t ina228_build_config(uint8_t range, bool reset_acc) {
  uint16_t cfg = (range != 0U) ? INA228_CFG_ADCRANGE_1 : INA228_CFG_ADCRANGE_0;
  if (reset_acc) {
    cfg |= INA228_CFG_RSTACC;
  }
  return cfg;
}

static uint16_t ina228_build_adc_config(uint8_t vshct_idx, uint8_t avg_idx,
                                        bool sleep_mode) {
  const uint16_t mode =
      sleep_mode ? INA228_ADC_MODE_POWER_DOWN : INA228_ADC_MODE_SHUNT_CONT;
  return (uint16_t)(mode | (((uint16_t)(vshct_idx & 0x07U)) << 6U) |
                    ((uint16_t)(avg_idx & 0x07U)));
}

static esp_err_t sensor_apply_alert_threshold(i2c_master_dev_handle_t dev,
                                              uint8_t chip_type,
                                              uint8_t ina228_range,
                                              uint32_t shunt_uv) {
  if (chip_type == CHIP_TYPE_INA226) {
    if (shunt_uv == 0U) {
      esp_err_t err = i2c_write_reg16(dev, INA226_REG_MASK_ENABLE, 0x0000U);
      if (err != ESP_OK) {
        return err;
      }
      return i2c_write_reg16(dev, INA226_REG_ALERT_LIMIT, 0x0000U);
    }

    /* INA226 Shunt Alert Limit LSB = 2.5 uV */
    uint64_t counts = ((uint64_t)shunt_uv * 10ULL + 12ULL) / 25ULL;
    if (counts == 0ULL) {
      counts = 1ULL;
    } else if (counts > 32767ULL) {
      counts = 32767ULL;
    }

    esp_err_t err =
        i2c_write_reg16(dev, INA226_REG_ALERT_LIMIT, (uint16_t)counts);
    if (err != ESP_OK) {
      return err;
    }
    return i2c_write_reg16(dev, INA226_REG_MASK_ENABLE, INA226_MASK_SOL);
  }

  if (chip_type == CHIP_TYPE_INA228) {
    if (shunt_uv == 0U) {
      return i2c_write_reg16(dev, INA228_REG_SOVL, INA228_SOVL_DISABLED);
    }

    /* INA228 SOVL LSB = 1.25 uV (ADCRANGE=1) or 5.0 uV (ADCRANGE=0) */
    uint64_t counts = (ina228_range != 0U)
                          ? (((uint64_t)shunt_uv * 4ULL + 2ULL) / 5ULL)
                          : (((uint64_t)shunt_uv + 2ULL) / 5ULL);
    if (counts == 0ULL) {
      counts = 1ULL;
    } else if (counts > 32767ULL) {
      counts = 32767ULL;
    }
    return i2c_write_reg16(dev, INA228_REG_SOVL, (uint16_t)counts);
  }

  return ESP_ERR_NOT_SUPPORTED;
}

static esp_err_t sensor_apply_all_registers(i2c_master_dev_handle_t dev,
                                            uint8_t chip_type, bool reset_acc) {
  if (chip_type == CHIP_TYPE_INA226) {
    const uint16_t cfg = ina226_build_config(
        s_sensor.vshct_idx, s_sensor.avg_idx, s_sensor.sleep_mode);
    esp_err_t err = i2c_write_reg16(dev, INA226_REG_CONFIG, cfg);
    if (err != ESP_OK) {
      return err;
    }
    return sensor_apply_alert_threshold(dev, chip_type, s_sensor.ina228_range,
                                        s_sensor.alert_uv);
  }

  if (chip_type == CHIP_TYPE_INA228) {
    const uint16_t cfg = ina228_build_config(s_sensor.ina228_range, reset_acc);
    esp_err_t err = i2c_write_reg16(dev, INA228_REG_CONFIG, cfg);
    if (err != ESP_OK) {
      return err;
    }
    const uint16_t adc_cfg = ina228_build_adc_config(
        s_sensor.vshct_idx, s_sensor.avg_idx, s_sensor.sleep_mode);
    err = i2c_write_reg16(dev, INA228_REG_ADC_CONFIG, adc_cfg);
    if (err != ESP_OK) {
      return err;
    }
    return sensor_apply_alert_threshold(dev, chip_type, s_sensor.ina228_range,
                                        s_sensor.alert_uv);
  }

  return ESP_ERR_NOT_SUPPORTED;
}

static bool is_known_ina_id(uint16_t dev_id, uint8_t *out_chip_type) {
  if ((dev_id & INA226_ID_MASK) == INA226_ID_PREFIX) {
    *out_chip_type = CHIP_TYPE_INA226;
    return true;
  }
  if ((dev_id & INA228_ID_MASK) == INA228_ID_PREFIX) {
    *out_chip_type = CHIP_TYPE_INA228;
    return true;
  }
  return false;
}

/**
 * @brief Read 0xFF first per prompt; fall back to 0x3F if 0xFF NACKs or
 * mismatches (real TI INA228).
 */
static bool sensor_identify_at_handle(i2c_master_dev_handle_t dev,
                                      uint8_t *out_chip_type,
                                      uint16_t *out_dev_id) {
  uint16_t id = 0;
  uint8_t chip = CHIP_TYPE_NONE;

  if (i2c_read_reg16(dev, INA_REG_SPEC_ID, &id, I2C_INIT_TIMEOUT_MS) ==
      ESP_OK) {
    if (is_known_ina_id(id, &chip)) {
      *out_chip_type = chip;
      *out_dev_id = id;
      return true;
    }
  } else {
    (void)i2c_master_bus_reset(s_i2c_bus);
  }

  if (i2c_read_reg16(dev, INA228_REG_DEVICE_ID, &id, I2C_INIT_TIMEOUT_MS) ==
      ESP_OK) {
    if ((id & INA228_ID_MASK) == INA228_ID_PREFIX) {
      *out_chip_type = CHIP_TYPE_INA228;
      *out_dev_id = id;
      return true;
    }
  } else {
    (void)i2c_master_bus_reset(s_i2c_bus);
  }

  return false;
}

static bool sensor_try_init_at_addr(uint8_t addr, bool do_soft_reset) {
  if (i2c_set_target_addr(addr) != ESP_OK) {
    return false;
  }

  const struct {
    i2c_master_dev_handle_t handle;
    uint32_t freq_hz;
  } speed_candidates[2] = {
      {s_dev_1mhz, I2C_FREQ_FAST_PLUS_HZ},
      {s_dev_400k, I2C_FREQ_FAST_HZ},
  };

  for (size_t i = 0; i < 2; i++) {
    uint8_t chip = CHIP_TYPE_NONE;
    uint16_t dev_id = 0;

    if (!sensor_identify_at_handle(speed_candidates[i].handle, &chip,
                                   &dev_id)) {
      (void)i2c_master_bus_reset(s_i2c_bus);
      continue;
    }

    if (do_soft_reset) {
      const uint8_t cfg_reg =
          (chip == CHIP_TYPE_INA226) ? INA226_REG_CONFIG : INA228_REG_CONFIG;
      const uint16_t rst_val =
          (chip == CHIP_TYPE_INA226) ? INA226_CFG_RESET : INA228_CFG_RESET;
      (void)i2c_write_reg16(speed_candidates[i].handle, cfg_reg, rst_val);
      esp_rom_delay_us(2000);
    }

    if (sensor_apply_all_registers(speed_candidates[i].handle, chip, true) !=
        ESP_OK) {
      (void)i2c_master_bus_reset(s_i2c_bus);
      continue;
    }

    s_sensor.connected = true;
    s_sensor.chip_type = chip;
    s_sensor.i2c_addr = addr;
    s_sensor.device_id = dev_id;
    s_sensor.scl_freq_hz = speed_candidates[i].freq_hz;
    s_sensor.active_dev = speed_candidates[i].handle;
    return true;
  }

  return false;
}

static bool sensor_detect_and_init(bool emit_scan_report, bool do_soft_reset) {
  s_sensor.connected = false;
  s_sensor.chip_type = CHIP_TYPE_NONE;
  s_sensor.device_id = 0;
  s_sensor.scl_freq_hz = 0;
  s_sensor.active_dev = NULL;

  if (sensor_try_init_at_addr(I2C_PRIMARY_ADDR, do_soft_reset)) {
    return true;
  }

  char report[160];
  int pos = snprintf(report, sizeof(report), "STATUS:I2C_SCAN=");
  uint8_t found_cnt = 0;
  uint8_t first_candidate = 0;

  for (uint8_t addr = I2C_INA_ADDR_MIN; addr <= I2C_INA_ADDR_MAX; addr++) {
    if (i2c_master_probe(s_i2c_bus, addr, I2C_INIT_TIMEOUT_MS) == ESP_OK) {
      if (first_candidate == 0U && addr != I2C_PRIMARY_ADDR) {
        first_candidate = addr;
      }
      if (pos > 0 && (size_t)pos < (sizeof(report) - 8U)) {
        pos += snprintf(&report[pos], sizeof(report) - (size_t)pos, "%s0x%02X",
                        (found_cnt > 0U) ? "," : "", addr);
      }
      found_cnt++;
    }
  }

  if (emit_scan_report && pos > 0) {
    if (found_cnt == 0U) {
      snprintf(&report[pos], sizeof(report) - (size_t)pos, "NONE\n");
    } else {
      snprintf(&report[pos], sizeof(report) - (size_t)pos, "\n");
    }
    uart_tx_text(report);
  }

  if (first_candidate != 0U) {
    return sensor_try_init_at_addr(first_candidate, do_soft_reset);
  }

  return false;
}

/* -------------------------------------------------------------------------- */
/* Shunt Sample Acquisition & Once-Per-Packet Auxiliary Telemetry             */
/* -------------------------------------------------------------------------- */

/**
 * @brief Latch INA VSHUNT register pointer once and ensure I2C0 hardware timing
 * is active.
 */
static esp_err_t sensor_arm_shunt_pointer(void) {
  const uint8_t reg = (s_sensor.chip_type == CHIP_TYPE_INA228)
                          ? INA228_REG_VSHUNT
                          : INA226_REG_VSHUNT;
  const esp_err_t err =
      i2c_master_transmit(s_sensor.active_dev, &reg, 1, I2C_STREAM_TIMEOUT_MS);
  if (err == ESP_OK) {
    s_sensor.shunt_ptr_armed = true;
  }
  return err;
}

/**
 * @brief Ultra-low-overhead direct hardware I2C0 read using the latched sticky
 * register pointer.
 *
 * Eliminates ~110 us per-sample driver mutex/clock-recalc/context-switch
 * overhead on Core 1. Requires sensor_arm_shunt_pointer() to have configured
 * I2C0 timing and disabled I2C IRQs.
 */
static esp_err_t i2c0_fast_read_sticky(uint8_t dev_addr, uint8_t *rx,
                                       uint8_t len) {
  i2c_dev_t *const hw = &I2C0;

  i2c_ll_txfifo_rst(hw);
  i2c_ll_rxfifo_rst(hw);
  i2c_ll_clear_intr_mask(hw, I2C_LL_INTR_MASK);

  const uint8_t addr_r = (uint8_t)((dev_addr << 1U) | 1U);
  i2c_ll_write_txfifo(hw, &addr_r, 1);

  /* cmd[0]: START */
  hw->command[0].val = 0;
  hw->command[0].op_code = I2C_LL_CMD_RESTART;

  /* cmd[1]: WRITE 7-bit address + R, verify ACK */
  hw->command[1].val = 0;
  hw->command[1].op_code = I2C_LL_CMD_WRITE;
  hw->command[1].byte_num = 1;
  hw->command[1].ack_en = 1;

  /* cmd[2]: READ (len - 1) bytes with ACK */
  hw->command[2].val = 0;
  hw->command[2].op_code = I2C_LL_CMD_READ;
  hw->command[2].byte_num = (uint8_t)(len - 1U);
  hw->command[2].ack_val = 0;

  /* cmd[3]: READ final byte with NACK */
  hw->command[3].val = 0;
  hw->command[3].op_code = I2C_LL_CMD_READ;
  hw->command[3].byte_num = 1;
  hw->command[3].ack_val = 1;

  /* cmd[4]: STOP */
  hw->command[4].val = 0;
  hw->command[4].op_code = I2C_LL_CMD_STOP;

  i2c_ll_start_trans(hw);

  const int64_t deadline = esp_timer_get_time() + 2000;
  for (;;) {
    const uint32_t raw = hw->int_raw.val;
    if (raw &
        (I2C_LL_INTR_NACK | I2C_LL_INTR_TIMEOUT | I2C_LL_INTR_ARBITRATION)) {
      i2c_ll_clear_intr_mask(hw, I2C_LL_INTR_MASK);
      s_sensor.shunt_ptr_armed = false;
      return ESP_ERR_INVALID_STATE;
    }
    if (raw & I2C_LL_INTR_MST_COMPLETE) {
      i2c_ll_clear_intr_mask(hw, I2C_LL_INTR_MASK);
      i2c_ll_read_rxfifo(hw, rx, len);
      return ESP_OK;
    }
    if (esp_timer_get_time() > deadline) {
      i2c_ll_clear_intr_mask(hw, I2C_LL_INTR_MASK);
      s_sensor.shunt_ptr_armed = false;
      return ESP_ERR_TIMEOUT;
    }
  }
}

static esp_err_t sensor_read_shunt_nv(int32_t *out_shunt_nv) {
  if (!s_sensor.shunt_ptr_armed) {
    const esp_err_t arm_err = sensor_arm_shunt_pointer();
    if (arm_err != ESP_OK) {
      return arm_err;
    }
  }

  if (s_sensor.chip_type == CHIP_TYPE_INA226) {
    uint8_t rx[2] = {0};
    const esp_err_t err =
        i2c0_fast_read_sticky(s_sensor.i2c_addr, rx, sizeof(rx));
    if (err != ESP_OK) {
      return err;
    }
    const int16_t raw16 = (int16_t)(((uint16_t)rx[0] << 8U) | (uint16_t)rx[1]);
    *out_shunt_nv = (int32_t)raw16 * INA226_LSB_NV;
    return ESP_OK;
  }

  if (s_sensor.chip_type == CHIP_TYPE_INA228) {
    uint8_t rx[3] = {0};
    const esp_err_t err =
        i2c0_fast_read_sticky(s_sensor.i2c_addr, rx, sizeof(rx));
    if (err != ESP_OK) {
      return err;
    }
    const uint32_t raw24 =
        ((uint32_t)rx[0] << 16U) | ((uint32_t)rx[1] << 8U) | (uint32_t)rx[2];
    int32_t raw20 = (int32_t)(raw24 >> 4U);
    if (raw20 & 0x00080000L) {
      raw20 |= (int32_t)0xFFF00000UL;
    }

    /* Exact integer conversion: 78.125 nV = 625/8, 312.5 nV = 625/2 */
    const int64_t num = (int64_t)raw20 * 625LL;
    if (s_sensor.ina228_range != 0U) {
      *out_shunt_nv =
          (int32_t)((num >= 0) ? ((num + 4LL) / 8LL) : ((num - 4LL) / 8LL));
    } else {
      *out_shunt_nv =
          (int32_t)((num >= 0) ? ((num + 1LL) / 2LL) : ((num - 1LL) / 2LL));
    }
    return ESP_OK;
  }

  return ESP_ERR_INVALID_STATE;
}

/**
 * @brief Trigger a single VBUS (+ DIETEMP on INA228) reading and check alert
 * flags once per packet.
 *
 * Uses a single triggered conversion while reading status flags during the
 * conversion delay, then immediately restores Continuous Shunt mode so average
 * shunt sample rate remains high.
 */
static esp_err_t sensor_poll_aux_telemetry(void) {
  if (s_sensor.chip_type == CHIP_TYPE_INA226) {
    /* Start single 140 us Bus Voltage triggered conversion (AVG=1,
     * VBUSCT=140us, MODE=010) */
    esp_err_t err = i2c_write_reg16(s_sensor.active_dev, INA226_REG_CONFIG,
                                    INA226_CFG_BASE | INA226_MODE_BUS_TRIG);
    if (err != ESP_OK) {
      return err;
    }

    uint16_t mask_en = 0;
    err = i2c_read_reg16(s_sensor.active_dev, INA226_REG_MASK_ENABLE, &mask_en,
                         I2C_STREAM_TIMEOUT_MS);
    if (err != ESP_OK) {
      return err;
    }
    s_sensor.hw_alert_triggered =
        ((mask_en & (INA226_MASK_AFF | INA226_MASK_OVF)) != 0U);

    esp_rom_delay_us(120);

    uint16_t raw_vbus = 0;
    err = i2c_read_reg16(s_sensor.active_dev, INA226_REG_VBUS, &raw_vbus,
                         I2C_STREAM_TIMEOUT_MS);
    if (err != ESP_OK) {
      return err;
    }
    /* INA226 VBUS LSB = 1.25 mV (5/4 mV) */
    s_sensor.last_vbus_mv =
        (uint16_t)((((uint32_t)(raw_vbus & 0x7FFFU) * 5U) + 2U) / 4U);
    s_sensor.last_die_temp_c10 = 0;

    /* Restore active Continuous Shunt mode */
    const uint16_t active_cfg =
        ina226_build_config(s_sensor.vshct_idx, s_sensor.avg_idx, false);
    return i2c_write_reg16(s_sensor.active_dev, INA226_REG_CONFIG, active_cfg);
  }

  if (s_sensor.chip_type == CHIP_TYPE_INA228) {
    /* Start single 100 us Bus + Temp triggered conversion (50us + 50us, AVG=1)
     */
    esp_err_t err = i2c_write_reg16(s_sensor.active_dev, INA228_REG_ADC_CONFIG,
                                    INA228_ADC_MODE_BUS_TEMP_TR);
    if (err != ESP_OK) {
      return err;
    }

    uint16_t diag = 0;
    err = i2c_read_reg16(s_sensor.active_dev, INA228_REG_DIAG_ALRT, &diag,
                         I2C_STREAM_TIMEOUT_MS);
    if (err != ESP_OK) {
      return err;
    }
    s_sensor.hw_alert_triggered =
        ((diag & (INA228_DIAG_SHNTOL | INA228_DIAG_SHNTUL |
                  INA228_DIAG_MATHOF)) != 0U);

    esp_rom_delay_us(80);

    uint32_t raw24_vbus = 0;
    err = i2c_read_reg24(s_sensor.active_dev, INA228_REG_VBUS, &raw24_vbus,
                         I2C_STREAM_TIMEOUT_MS);
    if (err != ESP_OK) {
      return err;
    }
    int32_t vbus20 = (int32_t)(raw24_vbus >> 4U);
    if (vbus20 & 0x00080000L) {
      vbus20 |= (int32_t)0xFFF00000UL;
    }
    if (vbus20 <= 0) {
      s_sensor.last_vbus_mv = 0;
    } else {
      /* 195.3125 uV/LSB = 25/128 mV/LSB */
      const uint64_t mv = (((uint64_t)vbus20 * 25ULL) + 64ULL) / 128ULL;
      s_sensor.last_vbus_mv = (mv > UINT16_MAX) ? UINT16_MAX : (uint16_t)mv;
    }

    uint16_t raw_temp = 0;
    err = i2c_read_reg16(s_sensor.active_dev, INA228_REG_DIETEMP, &raw_temp,
                         I2C_STREAM_TIMEOUT_MS);
    if (err != ESP_OK) {
      return err;
    }
    /* 7.8125 mC/LSB = 5/64 of 0.1 C */
    const int32_t num_temp = (int32_t)((int16_t)raw_temp) * 5;
    s_sensor.last_die_temp_c10 =
        (int16_t)((num_temp >= 0) ? ((num_temp + 32) / 64)
                                  : ((num_temp - 32) / 64));

    /* Restore active Continuous Shunt Only mode */
    const uint16_t active_adc_cfg =
        ina228_build_adc_config(s_sensor.vshct_idx, s_sensor.avg_idx, false);
    return i2c_write_reg16(s_sensor.active_dev, INA228_REG_ADC_CONFIG,
                           active_adc_cfg);
  }

  return ESP_ERR_INVALID_STATE;
}

static uint8_t build_status_flags(void) {
  uint8_t flags = 0;
  if (s_sensor.connected && !s_sensor.sleep_mode) {
    flags |= STATUS_BIT_SENSOR_ACTIVE;
  }
  if (s_sensor.hw_alert_triggered) {
    flags |= STATUS_BIT_HW_ALERT;
  }
  if (s_sensor.chip_type == CHIP_TYPE_INA228 && s_sensor.ina228_range != 0U) {
    flags |= STATUS_BIT_HIGH_PREC_RANGE;
  }
  if (s_sensor.scl_freq_hz >= I2C_FREQ_FAST_PLUS_HZ) {
    flags |= STATUS_BIT_I2C_1MHZ_OK;
  }
  return flags;
}

/**
 * @brief Return nominal hardware conversion period (us) for active VSHCT and AVG settings.
 */
static uint32_t sensor_get_conv_period_us(void) {
  static const uint32_t k_ina226_vshct_us[8] = {140,  204,  332,  588,
                                                1100, 2116, 4156, 8244};
  static const uint32_t k_ina228_vshct_us[8] = {50,  84,   150,  280,
                                                540, 1052, 2074, 4120};
  static const uint32_t k_avg_factors[8] = {1, 4, 16, 64, 128, 256, 512, 1024};

  const uint32_t base_us =
      (s_sensor.chip_type == CHIP_TYPE_INA228)
          ? k_ina228_vshct_us[s_sensor.vshct_idx & 0x07U]
          : k_ina226_vshct_us[s_sensor.vshct_idx & 0x07U];
  const uint32_t period_us = base_us * k_avg_factors[s_sensor.avg_idx & 0x07U];
  return (period_us < MIN_SAMPLE_PERIOD_US) ? MIN_SAMPLE_PERIOD_US : period_us;
}

/**
 * @brief Choose samples per packet (1..80) so UI refresh stays >= ~25 Hz in slow averaging modes.
 */
static uint8_t sensor_get_batch_target(uint32_t conv_period_us) {
  if (conv_period_us <= 500U) {
    return FRAME_SAMPLES;
  }
  const uint32_t target = 40000U / conv_period_us;
  if (target < 1U) {
    return 1U;
  }
  if (target > FRAME_SAMPLES) {
    return FRAME_SAMPLES;
  }
  return (uint8_t)target;
}

/**
 * @brief Synchronize to hardware Conversion Ready Flag (CNVRF/CVRF) when conv_period_us >= 250 us.
 *
 * Prevents reading duplicate stale registers or aborting in-progress averaged conversions.
 */
static esp_err_t sensor_wait_conversion_ready(uint32_t conv_period_us) {
  const uint32_t pre_sleep_us = (conv_period_us * 80U) / 100U;
  if (pre_sleep_us >= 3000U) {
    const uint32_t sleep_ms = (pre_sleep_us - 1000U) / 1000U;
    if (sleep_ms > 0U) {
      (void)ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(sleep_ms));
      if (atomic_load(&s_req_cfg) || atomic_load(&s_req_range) ||
          atomic_load(&s_req_sleep) || atomic_load(&s_req_rst_chip)) {
        return ESP_OK;
      }
    }
  }

  const int64_t deadline =
      esp_timer_get_time() + (int64_t)(conv_period_us * 2U + 5000U);
  for (;;) {
    if (s_sensor.chip_type == CHIP_TYPE_INA228) {
      uint16_t diag = 0;
      const esp_err_t err = i2c_read_reg16(
          s_sensor.active_dev, INA228_REG_DIAG_ALRT, &diag, I2C_STREAM_TIMEOUT_MS);
      if (err != ESP_OK) {
        return err;
      }
      s_sensor.hw_alert_triggered =
          ((diag & (INA228_DIAG_SHNTOL | INA228_DIAG_SHNTUL |
                    INA228_DIAG_MATHOF)) != 0U);
      if ((diag & INA228_DIAG_CNVRF) != 0U) {
        return ESP_OK;
      }
    } else if (s_sensor.chip_type == CHIP_TYPE_INA226) {
      uint16_t mask_en = 0;
      const esp_err_t err =
          i2c_read_reg16(s_sensor.active_dev, INA226_REG_MASK_ENABLE, &mask_en,
                         I2C_STREAM_TIMEOUT_MS);
      if (err != ESP_OK) {
        return err;
      }
      s_sensor.hw_alert_triggered =
          ((mask_en & (INA226_MASK_AFF | INA226_MASK_OVF)) != 0U);
      if ((mask_en & INA226_MASK_CVRF) != 0U) {
        return ESP_OK;
      }
    } else {
      return ESP_ERR_INVALID_STATE;
    }

    if (esp_timer_get_time() > deadline) {
      return ESP_OK;
    }
    esp_rom_delay_us(40);
  }
}

static void transmit_frame(daq_frame_t *frame, uint8_t valid_count) {
  if (valid_count < 1U || valid_count > FRAME_SAMPLES) {
    valid_count = FRAME_SAMPLES;
  }
  if (valid_count < FRAME_SAMPLES) {
    memset(&frame->samples[valid_count], 0,
           (size_t)(FRAME_SAMPLES - valid_count) * sizeof(daq_sample_t));
  }
  frame->sync[0] = FRAME_SYNC_0;
  frame->sync[1] = FRAME_SYNC_1;
  frame->chip_type = s_sensor.chip_type;
  frame->status_flags = build_status_flags();
  frame->vbus_mv = s_sensor.last_vbus_mv;
  frame->die_temp_c10 = s_sensor.last_die_temp_c10;
  frame->sample_count = valid_count;
  frame->crc16 =
      crc16_modbus((const uint8_t *)frame, offsetof(daq_frame_t, crc16));
  uart_tx_atomic(frame, sizeof(*frame));
}

/* -------------------------------------------------------------------------- */
/* Command Execution on Core 1                                                */
/* -------------------------------------------------------------------------- */

static void apply_pending_commands(daq_frame_t *frame, uint8_t *sample_idx,
                                   bool *has_prev_ts, uint32_t *consec_errs) {
  if (atomic_exchange(&s_req_rst_chip, false)) {
    (void)atomic_exchange(&s_req_cfg, false);
    (void)atomic_exchange(&s_req_range, false);
    (void)atomic_exchange(&s_req_alert, false);
    (void)atomic_exchange(&s_req_sleep, false);

    s_sensor.vshct_idx = 2;
    s_sensor.avg_idx = 1;
    s_sensor.ina228_range = 1;
    s_sensor.alert_uv = 0;
    s_sensor.sleep_mode = false;
    s_sensor.hw_alert_triggered = false;

    *sample_idx = 0;
    *has_prev_ts = false;
    *consec_errs = 0;

    if (sensor_detect_and_init(true, true)) {
      char ack[96];
      snprintf(
          ack, sizeof(ack),
          "ACK:RST_CHIP,CHIP=%s,ID=0x%04X,ADDR=0x%02X,CLK=%lu\n",
          chip_type_name(s_sensor.chip_type), (unsigned int)s_sensor.device_id,
          (unsigned int)s_sensor.i2c_addr, (unsigned long)s_sensor.scl_freq_hz);
      uart_tx_text(ack);
    } else {
      uart_tx_text("ERR:RST_CHIP_NO_SENSOR\n");
    }
    return;
  }

  if (atomic_exchange(&s_req_cfg, false)) {
    s_sensor.vshct_idx = (uint8_t)(atomic_load(&s_req_vshct) & 0x07U);
    s_sensor.avg_idx = (uint8_t)(atomic_load(&s_req_avg) & 0x07U);

    if (s_sensor.connected) {
      const esp_err_t err = sensor_apply_all_registers(
          s_sensor.active_dev, s_sensor.chip_type, false);
      if (err == ESP_OK) {
        *sample_idx = 0;
        *has_prev_ts = false;
        char ack[48];
        snprintf(ack, sizeof(ack), "ACK:CFG=%u,%u\n",
                 (unsigned int)s_sensor.vshct_idx,
                 (unsigned int)s_sensor.avg_idx);
        uart_tx_text(ack);
      } else {
        (void)i2c_master_bus_reset(s_i2c_bus);
        uart_tx_text("ERR:CFG_I2C_FAIL\n");
      }
    } else {
      uart_tx_text("ACK:CFG_DEFERRED\n");
    }
  }

  if (atomic_exchange(&s_req_range, false)) {
    const uint8_t new_range = (atomic_load(&s_req_range_val) != 0U) ? 1U : 0U;
    s_sensor.ina228_range = new_range;

    if (!s_sensor.connected) {
      uart_tx_text("ACK:RANGE_DEFERRED\n");
    } else if (s_sensor.chip_type != CHIP_TYPE_INA228) {
      uart_tx_text("ERR:RANGE_UNSUPPORTED\n");
    } else {
      const uint16_t cfg = ina228_build_config(new_range, false);
      esp_err_t err =
          i2c_write_reg16(s_sensor.active_dev, INA228_REG_CONFIG, cfg);
      if (err == ESP_OK) {
        err = sensor_apply_alert_threshold(s_sensor.active_dev,
                                           s_sensor.chip_type, new_range,
                                           s_sensor.alert_uv);
      }
      if (err == ESP_OK) {
        *sample_idx = 0;
        *has_prev_ts = false;
        char ack[24];
        snprintf(ack, sizeof(ack), "ACK:RANGE=%u\n", (unsigned int)new_range);
        uart_tx_text(ack);
      } else {
        (void)i2c_master_bus_reset(s_i2c_bus);
        uart_tx_text("ERR:RANGE_I2C_FAIL\n");
      }
    }
  }

  if (atomic_exchange(&s_req_alert, false)) {
    s_sensor.alert_uv = (uint32_t)atomic_load(&s_req_alert_uv);
    if (s_sensor.connected) {
      if (sensor_apply_alert_threshold(s_sensor.active_dev, s_sensor.chip_type,
                                       s_sensor.ina228_range,
                                       s_sensor.alert_uv) == ESP_OK) {
        char ack[40];
        snprintf(ack, sizeof(ack), "ACK:ALERT_UV=%" PRIu32 "\n",
                 s_sensor.alert_uv);
        uart_tx_text(ack);
      } else {
        (void)i2c_master_bus_reset(s_i2c_bus);
        uart_tx_text("ERR:ALERT_I2C_FAIL\n");
      }
    } else {
      uart_tx_text("ACK:ALERT_DEFERRED\n");
    }
  }

  if (atomic_exchange(&s_req_sleep, false)) {
    const bool new_sleep = atomic_load(&s_req_sleep_val);
    s_sensor.sleep_mode = new_sleep;
    *sample_idx = 0;
    *has_prev_ts = false;

    if (s_sensor.connected) {
      if (sensor_apply_all_registers(s_sensor.active_dev, s_sensor.chip_type,
                                     false) == ESP_OK) {
        char ack[24];
        snprintf(ack, sizeof(ack), "ACK:SLEEP=%u\n", new_sleep ? 1U : 0U);
        uart_tx_text(ack);
        if (new_sleep) {
          /* Emit one status frame with sensor_active=0 so binary PC receiver
           * sees sleep state */
          memset(frame->samples, 0, sizeof(frame->samples));
          transmit_frame(frame, FRAME_SAMPLES);
        }
      } else {
        (void)i2c_master_bus_reset(s_i2c_bus);
        uart_tx_text("ERR:SLEEP_I2C_FAIL\n");
      }
    } else {
      uart_tx_text("ACK:SLEEP_DEFERRED\n");
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Core 1 Task: I2C Setup & High-Speed Acquisition                            */
/* -------------------------------------------------------------------------- */

static esp_err_t init_i2c_master_bus_and_devices(void) {
  const i2c_master_bus_config_t bus_cfg = {
      .i2c_port = I2C_PORT_NUM,
      .sda_io_num = I2C_SDA_PIN,
      .scl_io_num = I2C_SCL_PIN,
      .clk_source = I2C_CLK_SRC_DEFAULT,
      .glitch_ignore_cnt = I2C_GLITCH_IGNORE_CNT,
      .intr_priority = 0,
      .trans_queue_depth = 0,
      .flags =
          {
              .enable_internal_pullup = true,
              .allow_pd = false,
          },
  };
  esp_err_t err = i2c_new_master_bus(&bus_cfg, &s_i2c_bus);
  if (err != ESP_OK) {
    return err;
  }

  const i2c_device_config_t dev_1mhz_cfg = {
      .dev_addr_length = I2C_ADDR_BIT_LEN_7,
      .device_address = I2C_PRIMARY_ADDR,
      .scl_speed_hz = I2C_FREQ_FAST_PLUS_HZ,
      .scl_wait_us = 0,
      .flags = {.disable_ack_check = false},
  };
  err = i2c_master_bus_add_device(s_i2c_bus, &dev_1mhz_cfg, &s_dev_1mhz);
  if (err != ESP_OK) {
    return err;
  }

  const i2c_device_config_t dev_400k_cfg = {
      .dev_addr_length = I2C_ADDR_BIT_LEN_7,
      .device_address = I2C_PRIMARY_ADDR,
      .scl_speed_hz = I2C_FREQ_FAST_HZ,
      .scl_wait_us = 0,
      .flags = {.disable_ack_check = false},
  };
  return i2c_master_bus_add_device(s_i2c_bus, &dev_400k_cfg, &s_dev_400k);
}

static void daq_acquisition_task(void *arg) {
  (void)arg;

  TaskHandle_t idle1 = xTaskGetIdleTaskHandleForCore(1);
  if (idle1 != NULL) {
    (void)esp_task_wdt_delete(idle1);
  }

  /* Allocate I2C bus and interrupt on Core 1 for minimal acquisition latency */
  if (init_i2c_master_bus_and_devices() != ESP_OK) {
    uart_tx_text("ERR:I2C_INIT_FAIL\n");
    vTaskDelete(NULL);
    return;
  }

  daq_frame_t frame = {0};
  uint8_t sample_idx = 0;
  uint32_t consec_errs = 0;
  uint64_t prev_ts_us = 0;
  uint64_t next_sample_us = 0;
  bool has_prev_ts = false;
  bool scan_reported_while_offline = false;

  if (sensor_detect_and_init(true, false)) {
    (void)sensor_poll_aux_telemetry();
    char msg[128];
    snprintf(
        msg, sizeof(msg), "STATUS:BOOT,CHIP=%s,ID=0x%04X,ADDR=0x%02X,CLK=%lu\n",
        chip_type_name(s_sensor.chip_type), (unsigned int)s_sensor.device_id,
        (unsigned int)s_sensor.i2c_addr, (unsigned long)s_sensor.scl_freq_hz);
    uart_tx_text(msg);
  } else {
    scan_reported_while_offline = true;
  }

  for (;;) {
    apply_pending_commands(&frame, &sample_idx, &has_prev_ts, &consec_errs);

    if (!s_sensor.connected) {
      (void)ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(I2C_RECONNECT_WAIT_MS));
      apply_pending_commands(&frame, &sample_idx, &has_prev_ts, &consec_errs);

      if (!s_sensor.connected &&
          sensor_detect_and_init(!scan_reported_while_offline, false)) {
        sample_idx = 0;
        consec_errs = 0;
        has_prev_ts = false;
        scan_reported_while_offline = false;
        (void)sensor_poll_aux_telemetry();

        char msg[128];
        snprintf(
            msg, sizeof(msg),
            "STATUS:SENSOR_CONNECTED,CHIP=%s,ID=0x%04X,ADDR=0x%02X,CLK=%lu\n",
            chip_type_name(s_sensor.chip_type),
            (unsigned int)s_sensor.device_id, (unsigned int)s_sensor.i2c_addr,
            (unsigned long)s_sensor.scl_freq_hz);
        uart_tx_text(msg);
      } else if (!s_sensor.connected) {
        scan_reported_while_offline = true;
      }
      continue;
    }

    if (s_sensor.sleep_mode) {
      (void)ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(I2C_RECONNECT_WAIT_MS));
      continue;
    }

    const uint32_t conv_period_us = sensor_get_conv_period_us();
    const uint8_t batch_target = sensor_get_batch_target(conv_period_us);

    if (conv_period_us >= 250U) {
      /* Synchronize directly to hardware Conversion Ready Flag (CNVRF/CVRF) */
      if (sensor_wait_conversion_ready(conv_period_us) != ESP_OK) {
        consec_errs++;
        s_sensor.shunt_ptr_armed = false;
        (void)i2c_master_bus_reset(s_i2c_bus);
        if (consec_errs >= I2C_MAX_CONSEC_ERRS) {
          s_sensor.connected = false;
          s_sensor.chip_type = CHIP_TYPE_NONE;
          sample_idx = 0;
          has_prev_ts = false;
          scan_reported_while_offline = false;
          uart_tx_text("STATUS:SENSOR_DISCONNECTED\n");
        }
        continue;
      }
      if (atomic_load(&s_req_cfg) || atomic_load(&s_req_range) ||
          atomic_load(&s_req_sleep) || atomic_load(&s_req_rst_chip)) {
        continue;
      }
    } else {
      /* High-speed oscilloscope pacer (<= 204 us/sample, zero extra I2C overhead) */
      uint64_t now_start = (uint64_t)esp_timer_get_time();
      if (has_prev_ts && next_sample_us > now_start) {
        while ((uint64_t)esp_timer_get_time() < next_sample_us) {
        }
        now_start = next_sample_us;
      }
      next_sample_us = now_start + conv_period_us;
    }

    int32_t shunt_nv = 0;
    const esp_err_t read_err = sensor_read_shunt_nv(&shunt_nv);
    const uint64_t now_us = (uint64_t)esp_timer_get_time();

    if (read_err != ESP_OK) {
      consec_errs++;
      s_sensor.shunt_ptr_armed = false;
      (void)i2c_master_bus_reset(s_i2c_bus);

      if (consec_errs >= I2C_MAX_CONSEC_ERRS) {
        s_sensor.connected = false;
        s_sensor.chip_type = CHIP_TYPE_NONE;
        sample_idx = 0;
        has_prev_ts = false;
        scan_reported_while_offline = false;
        uart_tx_text("STATUS:SENSOR_DISCONNECTED\n");
      }
      continue;
    }

    consec_errs = 0;

    uint16_t dt_us = 0;
    if (has_prev_ts) {
      const uint64_t delta = now_us - prev_ts_us;
      dt_us = (delta > UINT16_MAX) ? UINT16_MAX : (uint16_t)delta;
    } else {
      has_prev_ts = true;
    }
    prev_ts_us = now_us;

    frame.samples[sample_idx].dt_us = dt_us;
    frame.samples[sample_idx].shunt_nv = shunt_nv;
    sample_idx++;

    if (sample_idx >= batch_target) {
      if (sensor_poll_aux_telemetry() != ESP_OK) {
        consec_errs++;
        s_sensor.shunt_ptr_armed = false;
        (void)i2c_master_bus_reset(s_i2c_bus);
        if (consec_errs >= I2C_MAX_CONSEC_ERRS) {
          s_sensor.connected = false;
          s_sensor.chip_type = CHIP_TYPE_NONE;
          sample_idx = 0;
          has_prev_ts = false;
          scan_reported_while_offline = false;
          uart_tx_text("STATUS:SENSOR_DISCONNECTED\n");
        }
        continue;
      }
      transmit_frame(&frame, sample_idx);
      sample_idx = 0;
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Core 0 Task: Non-Blocking Live Control Command Parser                      */
/* -------------------------------------------------------------------------- */

static bool parse_u32_strict(const char *str, uint32_t *out_val) {
  if (str == NULL || str[0] < '0' || str[0] > '9') {
    return false;
  }
  char *endptr = NULL;
  const unsigned long val = strtoul(str, &endptr, 10);
  if (endptr == str || *endptr != '\0' || val > UINT32_MAX) {
    return false;
  }
  *out_val = (uint32_t)val;
  return true;
}

static void wake_daq_task(void) {
  if (s_daq_task_handle != NULL) {
    xTaskNotifyGive(s_daq_task_handle);
  }
}

static void process_ascii_command(const char *cmd) {
  if (cmd[0] == '\0') {
    return;
  }

  if (strncmp(cmd, "CFG:", 4) == 0) {
    const char *comma = strchr(&cmd[4], ',');
    if (comma == NULL) {
      uart_tx_text("ERR:CFG_SYNTAX\n");
      return;
    }
    char vshct_str[8] = {0};
    const size_t first_len = (size_t)(comma - &cmd[4]);
    if (first_len == 0U || first_len >= sizeof(vshct_str)) {
      uart_tx_text("ERR:CFG_SYNTAX\n");
      return;
    }
    memcpy(vshct_str, &cmd[4], first_len);

    uint32_t vshct = 0;
    uint32_t avg = 0;
    if (!parse_u32_strict(vshct_str, &vshct) ||
        !parse_u32_strict(comma + 1, &avg) || vshct > 7U || avg > 7U) {
      uart_tx_text("ERR:CFG_RANGE\n");
      return;
    }
    atomic_store(&s_req_vshct, (uint8_t)vshct);
    atomic_store(&s_req_avg, (uint8_t)avg);
    atomic_store(&s_req_cfg, true);
    wake_daq_task();
    return;
  }

  if (strcmp(cmd, "RANGE:0") == 0 || strcmp(cmd, "RANGE:1") == 0) {
    atomic_store(&s_req_range_val, (uint8_t)(cmd[6] - '0'));
    atomic_store(&s_req_range, true);
    wake_daq_task();
    return;
  }

  if (strncmp(cmd, "ALERT_UV:", 9) == 0) {
    uint32_t uv = 0;
    if (!parse_u32_strict(&cmd[9], &uv)) {
      uart_tx_text("ERR:ALERT_UV_SYNTAX\n");
      return;
    }
    atomic_store(&s_req_alert_uv, uv);
    atomic_store(&s_req_alert, true);
    wake_daq_task();
    return;
  }

  if (strcmp(cmd, "SLEEP:0") == 0 || strcmp(cmd, "SLEEP:1") == 0) {
    atomic_store(&s_req_sleep_val, (cmd[6] == '1'));
    atomic_store(&s_req_sleep, true);
    wake_daq_task();
    return;
  }

  if (strcmp(cmd, "RST_CHIP") == 0) {
    atomic_store(&s_req_rst_chip, true);
    wake_daq_task();
    return;
  }

  uart_tx_text("ERR:UNKNOWN_CMD\n");
}

static void uart_rx_command_task(void *arg) {
  (void)arg;

  uint8_t rx_chunk[64];
  char line[UART_RX_CMD_MAX_LEN];
  size_t line_len = 0;
  bool overflowed = false;

  for (;;) {
    const int n = uart_read_bytes(UART_PORT_NUM, rx_chunk, sizeof(rx_chunk),
                                  pdMS_TO_TICKS(20));
    if (n <= 0) {
      continue;
    }

    for (int i = 0; i < n; i++) {
      const char c = (char)rx_chunk[i];
      if (c == '\r') {
        continue;
      }
      if (c == '\n') {
        if (!overflowed) {
          line[line_len] = '\0';
          process_ascii_command(line);
        }
        line_len = 0;
        overflowed = false;
        continue;
      }
      if (!overflowed) {
        if (line_len < (sizeof(line) - 1U)) {
          line[line_len++] = c;
        } else {
          overflowed = true;
        }
      }
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Application Entry Point (Core 0)                                           */
/* -------------------------------------------------------------------------- */

static esp_err_t init_uart0_cp2102n(void) {
  /* Silence ESP-IDF log output before switching UART0 to high-speed binary
   * framing */
  esp_log_level_set("*", ESP_LOG_NONE);
  (void)uart_wait_tx_done(UART_PORT_NUM, pdMS_TO_TICKS(50));

  const uart_config_t uart_cfg = {
      .baud_rate = UART_BAUD_RATE,
      .data_bits = UART_DATA_8_BITS,
      .parity = UART_PARITY_DISABLE,
      .stop_bits = UART_STOP_BITS_1,
      .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
      .rx_flow_ctrl_thresh = 0,
      .source_clk = UART_SCLK_DEFAULT,
      .flags = {0},
  };

  esp_err_t err = uart_driver_install(UART_PORT_NUM, UART_RX_RING_SIZE,
                                      UART_TX_RING_SIZE, 0, NULL, 0);
  if (err != ESP_OK) {
    return err;
  }

  err = uart_param_config(UART_PORT_NUM, &uart_cfg);
  if (err != ESP_OK) {
    return err;
  }

  return uart_set_pin(UART_PORT_NUM, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE,
                      UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
}

void app_main(void) {
  s_uart_tx_mutex = xSemaphoreCreateMutex();
  ESP_ERROR_CHECK((s_uart_tx_mutex != NULL) ? ESP_OK : ESP_ERR_NO_MEM);
  ESP_ERROR_CHECK(init_uart0_cp2102n());

  BaseType_t ok = xTaskCreatePinnedToCore(daq_acquisition_task, "daq_acq",
                                          DAQ_TASK_STACK_BYTES, NULL,
                                          DAQ_TASK_PRIO, &s_daq_task_handle, 1);
  ESP_ERROR_CHECK((ok == pdPASS) ? ESP_OK : ESP_ERR_NO_MEM);

  ok = xTaskCreatePinnedToCore(uart_rx_command_task, "uart_cmd",
                               CMD_TASK_STACK_BYTES, NULL, CMD_TASK_PRIO, NULL,
                               0);
  ESP_ERROR_CHECK((ok == pdPASS) ? ESP_OK : ESP_ERR_NO_MEM);
}
