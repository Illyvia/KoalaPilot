#include "selfdrive/pandad/koala_device.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>

#include "selfdrive/pandad/panda_comms.h"


bool KoalaDevice::requested() {
  const char *device = std::getenv("KOALAPILOT_DEVICE");
  return device != nullptr && std::string(device) == "koala";
}

bool KoalaDevice::valid_record(const uint8_t *data, size_t length) {
  return data != nullptr &&
         length == sizeof(KoalaHardwareRecord) &&
         std::memcmp(data, "KOAL", 4) == 0 &&
         data[offsetof(KoalaHardwareRecord, schema_version)] == 1 &&
         data[offsetof(KoalaHardwareRecord, product_id)] == 1 &&
         data[offsetof(KoalaHardwareRecord, can_channel_count)] == 3;
}

std::optional<KoalaDevice> KoalaDevice::probe(PandaCommsHandle &handle) {
  KoalaHardwareRecord record = {};
  const int length = handle.control_read(USB_REQUEST, HARDWARE_INFO_SELECTOR, 0,
                                         reinterpret_cast<uint8_t *>(&record), sizeof(record), 1000);
  if (!valid_record(reinterpret_cast<const uint8_t *>(&record), length)) {
    return std::nullopt;
  }
  return KoalaDevice(record);
}

std::string KoalaDevice::pcb_revision() const {
  return std::to_string(hardware.pcb_revision_major) + "." + std::to_string(hardware.pcb_revision_minor);
}


// Koala Rev0.3 retains the 63-byte USB health ABI from before Panda packed
// its flags and narrowed its current, voltage, temperature and load fields.
// See koala_panda/board/health.h and board/koala/tools/gen_koala_metadata.py.
namespace {
constexpr uint32_t KOALA_HEALTH_VERSION = 0x290dae03U;
constexpr uint32_t KOALA_CAN_VERSION = 0x75abf276U;

struct __attribute__((packed)) KoalaHealth {
  uint32_t uptime, voltage, current;
  uint32_t tx_blocked, rx_invalid, tx_overflow, rx_overflow, faults;
  uint8_t ignition_line, ignition_can, controls_allowed, harness, safety_mode;
  uint16_t safety_param;
  uint8_t fault_status, power_save, heartbeat_lost;
  uint16_t alternative_experience;
  float interrupt_load;
  uint8_t fan_power, rx_checks_invalid;
  uint16_t spi_errors, sbu1_mv, sbu2_mv;
  uint8_t som_reset;
  uint16_t sound_level;
  float temperature;
};
static_assert(sizeof(KoalaHealth) == 63);
static_assert(sizeof(can_health_t) == 64);
}  // namespace

bool KoalaDevice::supports_protocol(PandaCommsHandle &handle) const {
  uint32_t versions[2] = {};
  const int n = handle.control_read(0xdd, 0, 0, reinterpret_cast<uint8_t *>(versions), sizeof(versions), 1000);
  return n == sizeof(versions) && versions[0] == KOALA_HEALTH_VERSION && versions[1] == KOALA_CAN_VERSION;
}

std::optional<health_t> KoalaDevice::read_health(PandaCommsHandle &handle) const {
  KoalaHealth raw = {};
  const int n = handle.control_read(0xd2, 0, 0, reinterpret_cast<uint8_t *>(&raw), sizeof(raw), 100);
  if (n != sizeof(raw) || !std::isfinite(raw.interrupt_load) || !std::isfinite(raw.temperature)) {
    return std::nullopt;
  }
  health_t h = {};
  h.uptime_pkt = raw.uptime;
  h.voltage_pkt = std::min<uint32_t>(raw.voltage, UINT16_MAX);
  h.current_pkt = std::min<uint32_t>(raw.current, UINT16_MAX);
  h.safety_tx_blocked_pkt = raw.tx_blocked;
  h.safety_rx_invalid_pkt = raw.rx_invalid;
  h.tx_buffer_overflow_pkt = raw.tx_overflow;
  h.rx_buffer_overflow_pkt = raw.rx_overflow;
  h.faults_pkt = raw.faults;
  if (raw.ignition_line) h.flags_pkt |= HEALTH_FLAG_IGNITION_LINE;
  if (raw.ignition_can) h.flags_pkt |= HEALTH_FLAG_IGNITION_CAN;
  if (raw.controls_allowed) h.flags_pkt |= HEALTH_FLAG_CONTROLS_ALLOWED;
  if (raw.power_save) h.flags_pkt |= HEALTH_FLAG_POWER_SAVE_ENABLED;
  if (raw.heartbeat_lost) h.flags_pkt |= HEALTH_FLAG_HEARTBEAT_LOST;
  if (raw.rx_checks_invalid) h.flags_pkt |= HEALTH_FLAG_SAFETY_RX_CHECKS_INVALID;
  if (raw.som_reset) h.flags_pkt |= HEALTH_FLAG_SOM_RESET_TRIGGERED;
  h.car_harness_status_pkt = raw.harness;
  h.safety_mode_pkt = raw.safety_mode;
  h.safety_param_pkt = raw.safety_param;
  h.fault_status_pkt = raw.fault_status;
  h.alternative_experience_pkt = raw.alternative_experience;
  h.interrupt_load_pkt = static_cast<uint8_t>(std::clamp(raw.interrupt_load, 0.0f, 1.0f) * 255.0f + 0.5f);
  h.fan_power = raw.fan_power;
  h.spi_error_count_pkt = raw.spi_errors;
  h.sbu1_voltage_mV = raw.sbu1_mv;
  h.sbu2_voltage_mV = raw.sbu2_mv;
  h.sound_output_level_pkt = raw.sound_level;
  h.temperature_pkt = static_cast<uint8_t>(std::clamp(raw.temperature, -40.0f, 214.5f) + 40.5f);
  return h;
}
