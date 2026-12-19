#include <algorithm>
#include <cstring>
#include <vector>

#include "common/tests/native_test.h"
#include "selfdrive/pandad/koala_device.h"
#include "selfdrive/pandad/panda.h"
#include "selfdrive/pandad/panda_comms.h"


class FakeKoalaHandle final : public PandaCommsHandle {
public:
  explicit FakeKoalaHandle(std::vector<uint8_t> response, uint8_t expected_request = KoalaDevice::USB_REQUEST)
      : response(std::move(response)), expected_request(expected_request) {}

  int control_write(uint8_t, uint16_t, uint16_t, unsigned int) override { return 0; }
  int bulk_write(unsigned char, unsigned char *, int, unsigned int) override { return 0; }
  int bulk_read(unsigned char, unsigned char *, int, unsigned int) override { return 0; }
  const char *transport_name() const override { return "fake"; }

  int control_read(uint8_t request, uint16_t param1, uint16_t param2,
                   unsigned char *data, uint16_t length, unsigned int timeout) override {
    CHECK(request == expected_request);
    CHECK(param1 == (request == KoalaDevice::USB_REQUEST ? KoalaDevice::HARDWARE_INFO_SELECTOR : 0));
    CHECK(param2 == 0);
    CHECK(length == (request == 0xd2 ? 63 : request == 0xdd ? 8 : sizeof(KoalaHardwareRecord)));
    CHECK(timeout == (request == 0xd2 ? 100 : 1000));
    std::memcpy(data, response.data(), std::min<size_t>(length, response.size()));
    return response.size();
  }

private:
  std::vector<uint8_t> response;
  uint8_t expected_request;
};


void test_valid_hardware_record() {
  const std::vector<uint8_t> record = {
    'K', 'O', 'A', 'L',
    1, 1, 0, 3, 1, 1, 1, 3,
    0x7f, 0x00, 0x00, 0x00,
    1, 2, 0, 0,
  };
  FakeKoalaHandle handle(record);

  const auto koala = KoalaDevice::probe(handle);
  REQUIRE(koala.has_value());
  CHECK(koala->pcb_revision() == "0.3");
  CHECK(koala->hardware_info().can_channel_count == 3);
  CHECK(koala->hardware_info().capabilities == 0x7f);
  CHECK(koala->hardware_info().pico_variant == 2);
  for (size_t offset : {4, 5, 11}) {
    auto unsupported = record;
    unsupported[offset] = 0;
    FakeKoalaHandle other(unsupported);
    CHECK(!KoalaDevice::probe(other).has_value());
  }
}

void test_non_koala_record() {
  std::vector<uint8_t> record(sizeof(KoalaHardwareRecord), 0);
  FakeKoalaHandle handle(record);
  CHECK(!KoalaDevice::probe(handle).has_value());
}

void test_truncated_koala_record() {
  const std::vector<uint8_t> record = {'K', 'O', 'A', 'L'};
  FakeKoalaHandle handle(record);
  CHECK(!KoalaDevice::probe(handle).has_value());
}

void test_koala_skips_panda_firmware_signature() {
  CHECK(!requires_panda_firmware_signature(true));
  CHECK(requires_panda_firmware_signature(false));
}

void test_protocol_versions() {
  const KoalaDevice koala(KoalaHardwareRecord{});
  std::vector<uint8_t> versions = {0x03, 0xae, 0x0d, 0x29, 0x76, 0xf2, 0xab, 0x75};
  FakeKoalaHandle valid(versions, 0xdd);
  CHECK(koala.supports_protocol(valid));
  for (size_t offset : {0, 4}) {
    auto other = versions;
    other[offset] ^= 0x01;
    FakeKoalaHandle mismatched(other, 0xdd);
    CHECK(!koala.supports_protocol(mismatched));
  }
  versions.pop_back();
  FakeKoalaHandle truncated(versions, 0xdd);
  CHECK(!koala.supports_protocol(truncated));
}

void test_rev03_health() {
  const KoalaDevice koala(KoalaHardwareRecord{});
  // Captured 0xd2 response. Test wire offsets independently of the packed host structure.
  std::vector<uint8_t> packet = {
    0x1f, 0x03, 0x00, 0x00, 0xe0, 0x2e, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xba, 0xe1, 0x07, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00,
    0x14, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00,
  };
  FakeKoalaHandle handle(packet, 0xd2);
  const auto health = koala.read_health(handle);
  REQUIRE(health.has_value());
  CHECK(health->uptime_pkt == 799);
  CHECK(health->voltage_pkt == 12000);
  CHECK(health->rx_buffer_overflow_pkt == 0x7e1ba);
  CHECK(health->flags_pkt == HEALTH_FLAG_IGNITION_CAN);
  CHECK(health->safety_mode_pkt == 20);
  CHECK(health->safety_param_pkt == 2);
  CHECK(health->temperature_pkt == 40);
  CHECK(health->interrupt_load_pkt == 0);

  for (size_t offset : {44, 59}) {
    auto invalid = packet;
    invalid[offset + 2] = 0xc0;
    invalid[offset + 3] = 0x7f;  // NaN
    FakeKoalaHandle nonfinite(invalid, 0xd2);
    CHECK(!koala.read_health(nonfinite).has_value());
  }
  packet.pop_back();
  FakeKoalaHandle truncated(packet, 0xd2);
  CHECK(!koala.read_health(truncated).has_value());
}

void test_packed_flags_and_scaling() {
  const KoalaDevice koala(KoalaHardwareRecord{});
  // Synthetic legacy packet, with nonzero counters and all seven original flags set.
  FakeKoalaHandle handle({
    0x7b, 0x00, 0x00, 0x00, 0x42, 0x16, 0x01, 0x00, 0xff, 0x2a, 0x01, 0x00,
    0x0b, 0x00, 0x00, 0x00, 0x0c, 0x00, 0x00, 0x00, 0x0d, 0x00, 0x00, 0x00,
    0x0e, 0x00, 0x00, 0x00, 0x01, 0x04, 0x00, 0x00, 0x01, 0x01, 0x01, 0x02,
    0x14, 0x02, 0x01, 0x02, 0x01, 0x01, 0x01, 0x02, 0x00, 0x00, 0x00, 0x3f,
    0x4b, 0x01, 0x15, 0x00, 0x16, 0x00, 0x17, 0x00, 0x01, 0x18, 0x00, 0x00,
    0x00, 0x17, 0x42,
  }, 0xd2);
  const auto h = koala.read_health(handle);
  REQUIRE(h.has_value());
  CHECK(h->flags_pkt == 0x7f);
  CHECK(h->voltage_pkt == UINT16_MAX);
  CHECK(h->current_pkt == UINT16_MAX);
  CHECK(h->safety_tx_blocked_pkt == 11);
  CHECK(h->safety_rx_invalid_pkt == 12);
  CHECK(h->tx_buffer_overflow_pkt == 13);
  CHECK(h->rx_buffer_overflow_pkt == 14);
  CHECK(h->faults_pkt == 0x401);
  CHECK(h->car_harness_status_pkt == 2);
  CHECK(h->safety_param_pkt == 0x102);
  CHECK(h->fault_status_pkt == 2);
  CHECK(h->alternative_experience_pkt == 0x201);
  CHECK(h->interrupt_load_pkt == 128);
  CHECK(h->fan_power == 75);
  CHECK(h->spi_error_count_pkt == 21);
  CHECK(h->sbu1_voltage_mV == 22);
  CHECK(h->sbu2_voltage_mV == 23);
  CHECK(h->sound_output_level_pkt == 24);
  CHECK(h->temperature_pkt == 78);
}

void test_koala_device() {
  test_protocol_versions();
  test_rev03_health();
  test_packed_flags_and_scaling();
  test_valid_hardware_record();
  test_non_koala_record();
  test_truncated_koala_record();
  test_koala_skips_panda_firmware_signature();
}

int main() {
  return run_native_test(test_koala_device);
}
