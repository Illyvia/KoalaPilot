#!/usr/bin/env python3
"""Exercise native locationd with a stationary iPhone in a private IPC namespace."""

import argparse
from contextlib import ExitStack
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def stop_child(process: subprocess.Popen) -> None:
  if process.poll() is None:
    process.send_signal(signal.SIGINT)
    try:
      process.wait(timeout=3)
    except subprocess.TimeoutExpired:
      process.kill()
      process.wait()


def run_test(bind: str, port: int, key: Path, timeout: float, transport: str = "udp") -> bool:
  from openpilot.common.hardware import PC
  from openpilot.common.prefix import OpenpilotPrefix
  from openpilot.system.sensord.phone_imu_protocol import read_pairing_key
  from openpilot.system.sensord.phoneimud import CONFIG_ENV, STATUS_SERVICE

  if not PC:
    raise RuntimeError("This tabletop test requires Linux PC hardware")
  read_pairing_key(key)
  for name in ("LOG_ROOT", "PARAMS_ROOT", "COMMA_CACHE", "SIMULATION", "REPLAY", "ZMQ"):
    os.environ.pop(name, None)

  with ExitStack() as stack:
    folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="koala-phone-locationd-")))
    profile = folder / "imu.json"
    profile.write_text(json.dumps({"transport": transport, "bind": bind, "port": port, "pairing_key_file": str(key),
                                   "phone_to_device": [[0, 1, 0], [1, 0, 0], [0, 0, -1]]}), encoding="utf-8")
    stack.enter_context(OpenpilotPrefix())
    os.environ[CONFIG_ENV] = str(profile)

    from openpilot.cereal import messaging
    messaging.reset_context()
    publisher = messaging.PubMaster(["carState", "deviceState", "extrinsicsCalibration", "cameraOdometry"])
    subscriber = messaging.SubMaster([STATUS_SERVICE, "deviceMotion"])

    logs = Path(tempfile.mkdtemp(prefix="koala-phone-bench-logs-"))
    children = {}
    for name, module in (("phoneimud", "openpilot.system.sensord.phoneimud"),
                         ("locationd", "openpilot.selfdrive.locationd.locationd")):
      stream = stack.enter_context((logs / f"{name}.log").open("w", encoding="utf-8"))
      child = subprocess.Popen([sys.executable, "-m", module], stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
      stack.callback(stop_child, child)
      children[name] = child

    print(f"Waiting for the phone via {transport.upper()} at {bind}:{port}. Logs at {logs}", flush=True)
    disconnect = "Unplug the USB cable for five seconds, then reconnect it." if transport == "usb" else "Pause the phone for five seconds, then resume."
    deadline = time.monotonic() + timeout
    next_tick = time.monotonic()
    frame = 0
    phase = 0
    since = None
    last_state = None
    while time.monotonic() < deadline:
      for name, child in children.items():
        if child.poll() is not None:
          raise RuntimeError(f"{name} exited with status {child.returncode}. See {logs / (name + '.log')}")
      frame += 1
      car = messaging.new_message("carState", valid=True)
      publisher.send("carState", car)
      if frame % 50 == 1:
        device = messaging.new_message("deviceState", valid=True)
        device.deviceState.started = True
        publisher.send("deviceState", device)
      if frame % 25 == 1:
        calibration = messaging.new_message("extrinsicsCalibration", valid=True)
        calibration.extrinsicsCalibration.rpyCalib = [0.0, 0.0, 0.0]
        publisher.send("extrinsicsCalibration", calibration)
      if frame % 5 == 1:
        odometry = messaging.new_message("cameraOdometry", valid=True)
        odometry.cameraOdometry.timestampEof = odometry.logMonoTime
        odometry.cameraOdometry.frameId = frame // 5
        odometry.cameraOdometry.rot = [0.0, 0.0, 0.0]
        odometry.cameraOdometry.trans = [0.0, 0.0, 0.0]
        odometry.cameraOdometry.rotStd = [0.1, 0.1, 0.1]
        odometry.cameraOdometry.transStd = [0.1, 0.1, 0.1]
        publisher.send("cameraOdometry", odometry)

      subscriber.update(0)
      now = time.monotonic()
      if subscriber.updated["deviceMotion"]:
        motion = subscriber["deviceMotion"]
        connection = subscriber[STATUS_SERVICE].connected and subscriber.valid[STATUS_SERVICE]
        valid = subscriber.valid["deviceMotion"]
        state = bool(connection), bool(valid), bool(motion.sensorsOK), bool(motion.inputsOK), bool(motion.posenetOK)
        if state != last_state:
          print(f"phone={state[0]} deviceMotion.valid={state[1]} sensorsOK={state[2]} inputsOK={state[3]} posenetOK={state[4]}",
                flush=True)
          last_state = state

        expected = (phase in (0, 2) and all(state)) or (phase == 1 and not any(state[:3]))
        if expected:
          if since is None:
            since = now
          if now - since >= (2.0 if phase == 1 else 3.0):
            phase += 1
            since = None
            if phase == 1:
              print(f"BASELINE PASS. {disconnect}", flush=True)
            elif phase == 2:
              print("DROPOUT PASS. Waiting for fresh samples.", flush=True)
            else:
              print("PASS. Native locationd invalidated motion on connection loss and recovered after reconnecting.", flush=True)
              return True
        else:
          since = None

      next_tick += 0.010
      time.sleep(max(0.0, next_tick - time.monotonic()))
    print(f"Timed out in bench phase {phase}. Logs at {logs}", flush=True)
    return False


if __name__ == "__main__":
  from openpilot.system.sensord.phone_imu_transport import LOOPBACK, USB_PORT

  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--transport", choices=("udp", "usb"), default="udp")
  parser.add_argument("--bind", type=IPv4Address)
  parser.add_argument("--port", type=int)
  parser.add_argument("--pairing-key-file", type=Path, required=True)
  parser.add_argument("--timeout", type=float, default=180.0)
  args = parser.parse_args()
  if sys.platform != "linux":
    parser.error("boot into native Ubuntu to run this test")
  if args.transport == "udp" and args.bind is None:
    parser.error("--bind is required for UDP")
  bind = str(args.bind) if args.bind else LOOPBACK
  if args.transport == "usb" and bind != LOOPBACK:
    parser.error("USB requires IPv4 loopback")
  port = args.port if args.port is not None else USB_PORT if args.transport == "usb" else 8765
  if not 1 <= port <= 65535 or not 0 < args.timeout <= 600.0:
    parser.error("invalid port or timeout")
  sys.exit(0 if run_test(bind, port, args.pairing_key_file.resolve(), args.timeout, args.transport) else 1)
