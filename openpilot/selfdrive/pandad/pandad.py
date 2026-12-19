#!/usr/bin/env python3
# Identify the external Koala before considering internal Panda recovery.
import os
import signal
import time
import subprocess

from panda import Panda, PandaDFU
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.hardware import HARDWARE, PC
from openpilot.common.koala_hardware import KoalaIdentityError, is_koala_firmware_version, probe_koala_handle
from openpilot.common.swaglog import cloudlog


def panda_ready() -> bool:
  """Is the panda up and running the firmware we ship?"""
  try:
    # a healthy panda answers on SPI within ~200ms of reset
    if not Panda.wait_for_panda(None, timeout=1):
      cloudlog.warning("no panda found")
      return False
    with Panda(cli=False) as p:
      if p.bootstub:
        cloudlog.warning(f"panda stuck in bootstub, version {p.get_version()}")
        return False
      if not p.up_to_date():
        cloudlog.warning(f"panda firmware out of date, version {p.get_version()}")
        return False
      return True
  except Exception:
    # e.g. SPI protocol mismatch with old firmware
    cloudlog.exception("pandad.panda_check_failed")
    return False


def flash_panda() -> None:
  """Reflash bootstub + app from the ST bootloader. Works from any state the panda can be in."""
  cloudlog.warning("flashing panda")
  HARDWARE.recover_internal_panda()
  assert Panda.wait_for_dfu(None, timeout=5), "panda didn't enter DFU"
  with PandaDFU(None) as dfu:
    dfu.recover()

  assert Panda.wait_for_panda(None, timeout=5), "panda didn't boot into bootstub"
  with Panda(cli=False) as p:
    p.flash()
  cloudlog.warning("done flashing panda")


def find_koala() -> str | None:
  """Probe USB without constructing Panda, which writes heartbeat and CAN settings on connect."""
  serials = Panda.list(usb_only=True)
  if not serials:
    return None
  if len(serials) != 1:
    raise KoalaIdentityError("Ambiguous USB interfaces. Connect one Koala at a time.")
  context, handle, serial, bootstub = Panda.usb_connect(serials[0])
  if handle is None or context is None:
    raise KoalaIdentityError("Could not open USB interface for identification")
  try:
    if not serial or serial != serials[0]:
      raise KoalaIdentityError("USB serial changed during identification")
    if bootstub:
      raise KoalaIdentityError("USB bootloader detected. Automatic recovery is disabled for external devices.")
    info = probe_koala_handle(handle)
    version = bytes(handle.controlRead(Panda.REQUEST_IN, 0xd6, 0, 0, 64, timeout=1000)).rstrip(b"\x00").decode("ascii")
    if info is None:
      if is_koala_firmware_version(version):
        raise KoalaIdentityError("Koala hardware identity missing. Blocking Panda update.")
      raise KoalaIdentityError("External USB device did not return a KOAL record")
    # Unknown records still identify Koala for update protection. Only start the
    # native driver when the schema and three CAN channels are understood.
    if (info.schema_version, info.product_id, info.can_channel_count) != (1, 1, 3):
      raise KoalaIdentityError("Unsupported Koala hardware record")
    cloudlog.event("koalapilot.koala_connected", serial=serial, version=version, **info.log_fields())
    return serial
  finally:
    try:
      handle.close()
    finally:
      context.close()


def prepare_device(koala_requested: bool) -> tuple[list[str], dict[str, str]] | None:
  env = dict(os.environ, MANAGER_DAEMON="pandad")
  serial = find_koala()
  if serial:
    env["KOALAPILOT_DEVICE"] = "koala"
    return ["./pandad", serial], env
  if PC or koala_requested:
    # A missing or reconnecting Koala must never trigger STM32 recovery.
    return None

  HARDWARE.reset_internal_panda()
  if not panda_ready():
    flash_panda()
    assert panda_ready(), "panda not ready after flashing"
  return ["./pandad"], env


def main() -> None:
  # signal pandad to close the relay and exit
  def signal_handler(signum, frame):
    cloudlog.info(f"Caught signal {signum}, exiting")
    nonlocal do_exit
    do_exit = True
    if process is not None:
      process.send_signal(signal.SIGINT)

  process = None
  do_exit = False
  signal.signal(signal.SIGINT, signal_handler)

  koala_requested = os.environ.get("KOALAPILOT_DEVICE") == "koala"
  # Check the internal SPI device only. USB Koala has a different health ABI.
  try:
    for s in ([] if PC or koala_requested else Panda.spi_list()):
      with Panda(s) as p:
        health = p.health()
        if p.is_internal() and health["heartbeat_lost"]:
          Params().put_bool("PandaHeartbeatLost", True, block=True)
          cloudlog.event("heartbeat lost", deviceState=health)
  except Exception:
    cloudlog.exception("pandad.uncaught_exception")

  count = 0
  while not do_exit:
    try:
      cloudlog.event("pandad.flash_and_connect", count=count)
      count += 1

      device = prepare_device(koala_requested)
      if device is None:
        time.sleep(0.5)
        continue
      if do_exit:
        break
      command, env = device
      process = subprocess.Popen(command, cwd=os.path.join(BASEDIR, "openpilot/selfdrive/pandad"), env=env)
      process.wait()
    except Exception:
      cloudlog.exception("pandad.uncaught_exception")
      time.sleep(1)


if __name__ == "__main__":
  main()
