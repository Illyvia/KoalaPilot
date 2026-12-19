#!/usr/bin/env python3

import struct
import unittest
from unittest.mock import Mock, call, patch

from opendbc.car import gen_empty_fingerprint
from opendbc.car.honda.interface import CarInterface
from opendbc.car.honda.values import CAR, HondaSafetyFlags
from openpilot.selfdrive.pandad import pandad
from openpilot.common.koala_hardware import (
  KOALA_HARDWARE_INFO_LENGTH,
  KOALA_HARDWARE_INFO_SELECTOR,
  KOALA_USB_REQUEST,
  KoalaIdentityError,
  KoalaHardwareInfo,
  identify_koala_hardware,
  is_koala_firmware_version,
  probe_koala_hardware,
)


VALID_RECORD = bytes.fromhex("4B4F414C01010003010101037F00000001020000")


class FakeHandle:
  def __init__(self, response: bytes):
    self.response = response
    self.request = None

  def controlRead(self, request_type, request, value, index, length, timeout):
    self.request = (request_type, request, value, index, length, timeout)
    return self.response


class FakePanda:
  REQUEST_IN = 0xC0

  def __init__(self, response: bytes, bootstub: bool = False):
    self.bootstub = bootstub
    self._handle = FakeHandle(response)


class TestKoalaHardwareInfo(unittest.TestCase):
  def test_parse_live_rev03_record(self):
    info = KoalaHardwareInfo.from_bytes(VALID_RECORD)

    self.assertEqual(info.schema_version, 1)
    self.assertEqual(info.product_id, 1)
    self.assertEqual(info.pcb_revision, "0.3")
    self.assertEqual(info.mcu_id, 1)
    self.assertEqual(info.can_controller_id, 1)
    self.assertEqual(info.can_transceiver_id, 1)
    self.assertEqual(info.can_channel_count, 3)
    self.assertEqual(info.capabilities, 0x7F)
    self.assertEqual(info.identity_source, 1)
    self.assertEqual(info.pico_variant, 2)

  def test_unknown_schema_still_identifies_koala(self):
    record = bytearray(VALID_RECORD)
    record[4] = 2

    self.assertEqual(KoalaHardwareInfo.from_bytes(record).schema_version, 2)

  def test_bad_magic_is_not_koala(self):
    record = bytearray(VALID_RECORD)
    record[:4] = b"PAND"

    with self.assertRaises(ValueError):
      KoalaHardwareInfo.from_bytes(record)

  def test_wrong_length_is_not_koala(self):
    with self.assertRaises(ValueError):
      KoalaHardwareInfo.from_bytes(VALID_RECORD[:-1])

  def test_probe_uses_koala_vendor_extension(self):
    panda = FakePanda(VALID_RECORD)
    info = probe_koala_hardware(panda)

    self.assertIsNotNone(info)
    self.assertEqual(
      panda._handle.request,
      (FakePanda.REQUEST_IN, KOALA_USB_REQUEST, KOALA_HARDWARE_INFO_SELECTOR, 0, KOALA_HARDWARE_INFO_LENGTH, 1000),
    )

  def test_probe_rejects_unrelated_response(self):
    panda = FakePanda(struct.pack("<5I", 0, 1, 2, 3, 4))
    self.assertIsNone(probe_koala_hardware(panda))

  def test_bootstub_is_not_probed(self):
    panda = FakePanda(VALID_RECORD, bootstub=True)
    self.assertIsNone(probe_koala_hardware(panda))
    self.assertIsNone(panda._handle.request)

  def test_firmware_version_failsafe(self):
    self.assertTrue(is_koala_firmware_version("KOALA-rev0.3-DEV"))
    self.assertFalse(is_koala_firmware_version("0.11.2-release"))

  def test_identified_koala_bypasses_panda_update_path(self):
    panda = FakePanda(VALID_RECORD)
    info = identify_koala_hardware(panda, "KOALA-rev0.3-DEV")
    self.assertIsInstance(info, KoalaHardwareInfo)

  def test_koala_version_with_broken_identity_blocks_panda_update_path(self):
    panda = FakePanda(b"")
    with self.assertRaises(KoalaIdentityError):
      identify_koala_hardware(panda, "KOALA-rev0.3-DEV")

  def test_standard_panda_uses_existing_update_path(self):
    panda = FakePanda(b"")
    self.assertIsNone(identify_koala_hardware(panda, "0.11.2-release"))


class TestKoalaCarParams(unittest.TestCase):
  def test_crv_5g_preserves_both_bosch_flags(self):
    # Use the actual pinned car interface. The longitudinal bit alone is not the CR-V configuration.
    for alpha in (False, True):
      with self.subTest(alpha=alpha):
        cp = CarInterface.get_params(CAR.HONDA_CRV_5G, gen_empty_fingerprint(), [], alpha, False, False)
        self.assertTrue(cp.alphaLongitudinalAvailable)
        self.assertEqual(cp.openpilotLongitudinalControl, alpha)
        self.assertEqual(cp.pcmCruise, not alpha)
        self.assertEqual(len(cp.safetyConfigs), 1)
        config = cp.safetyConfigs[0]
        self.assertEqual(config.safetyModel.raw, 20)
        self.assertEqual(config.safetyParam, 3 if alpha else 1)
        self.assertTrue(config.safetyParam & HondaSafetyFlags.ALT_BRAKE)
        self.assertEqual(bool(config.safetyParam & HondaSafetyFlags.BOSCH_LONG), alpha)


class TestKoalaStartup(unittest.TestCase):
  def setUp(self):
    self.panda = self.enterContext(patch.object(pandad, "Panda"))
    self.panda.REQUEST_IN = 0xc0
    self.hardware = self.enterContext(patch.object(pandad, "HARDWARE"))
    self.flash = self.enterContext(patch.object(pandad, "flash_panda"))
    self.enterContext(patch.object(pandad, "PC", True))
    self.handle, self.context = Mock(), Mock()
    self.serial = "0123456789abcdef01234567"
    self.panda.list.return_value = [self.serial]
    self.panda.usb_connect.return_value = (self.context, self.handle, self.serial, False)
    self.handle.controlRead.side_effect = [VALID_RECORD, b"KOALA-rev0.3-DEV-70b2e6d3cd540aef\x00"]

  def tearDown(self):
    self.panda.assert_not_called()
    self.handle.controlWrite.assert_not_called()
    self.handle.bulkWrite.assert_not_called()
    self.flash.assert_not_called()
    self.hardware.recover_internal_panda.assert_not_called()

  def test_koala_probe_is_read_only_and_passes_serial(self):
    with patch.dict(pandad.os.environ, {}, clear=True):
      result = pandad.prepare_device(False)
      assert result is not None
      command, env = result
      self.assertNotIn("KOALAPILOT_DEVICE", pandad.os.environ)
    self.assertEqual(command, ["./pandad", self.serial])
    self.assertEqual(env["KOALAPILOT_DEVICE"], "koala")
    self.panda.list.assert_called_once_with(usb_only=True)
    self.panda.usb_connect.assert_called_once_with(self.serial)
    self.assertEqual(self.handle.controlRead.call_args_list,
                     [call(0xc0, 0xfe, 1, 0, 20, timeout=1000), call(0xc0, 0xd6, 0, 0, 64, timeout=1000)])
    self.handle.close.assert_called_once()
    self.context.close.assert_called_once()
    self.hardware.reset_internal_panda.assert_not_called()

  def test_missing_usb_waits_on_desktop_or_when_requested(self):
    self.panda.list.return_value = []
    self.assertIsNone(pandad.prepare_device(False))
    with patch.object(pandad, "PC", False):
      self.assertIsNone(pandad.prepare_device(True))
    self.hardware.reset_internal_panda.assert_not_called()

  def test_ambiguous_usb_and_bootloader_fail_closed(self):
    self.panda.list.return_value = [self.serial, "second"]
    with self.assertRaises(KoalaIdentityError):
      pandad.prepare_device(False)
    self.panda.usb_connect.assert_not_called()
    self.panda.list.return_value = [self.serial]
    self.panda.usb_connect.return_value = (self.context, self.handle, self.serial, True)
    with self.assertRaises(KoalaIdentityError):
      pandad.prepare_device(False)
    self.handle.controlRead.assert_not_called()
    self.context.close.assert_called_once()
    self.hardware.reset_internal_panda.assert_not_called()

  def test_invalid_usb_records_block_recovery_even_on_embedded_host(self):
    for record in (b"", VALID_RECORD[:-1], VALID_RECORD[:4] + bytes(16), b"xxxx" + VALID_RECORD[4:]):
      with self.subTest(record=record), patch.object(pandad, "PC", False):
        self.handle.controlRead.side_effect = [record, b"KOALA-rev0.3-DEV"]
        with self.assertRaises(KoalaIdentityError):
          pandad.prepare_device(False)
    self.hardware.reset_internal_panda.assert_not_called()

  def test_changed_serial_or_unsupported_schema_does_not_start_driver(self):
    self.panda.usb_connect.return_value = (self.context, self.handle, "other", False)
    with self.assertRaises(KoalaIdentityError):
      pandad.prepare_device(True)
    self.handle.controlRead.assert_not_called()
    self.panda.usb_connect.return_value = (self.context, self.handle, self.serial, False)
    self.handle.controlRead.side_effect = [VALID_RECORD[:4] + b"\x02" + VALID_RECORD[5:], b"KOALA-unknown"]
    with self.assertRaises(KoalaIdentityError):
      pandad.prepare_device(True)
    self.assertEqual(self.context.close.call_count, 2)

  def test_normal_internal_spi_startup(self):
    self.panda.list.return_value = []
    with patch.object(pandad, "PC", False), patch.object(pandad, "panda_ready", return_value=True):
      result = pandad.prepare_device(False)
      assert result is not None
      command, _ = result
    self.assertEqual(command, ["./pandad"])
    self.hardware.reset_internal_panda.assert_called_once()


if __name__ == "__main__":
  unittest.main()
