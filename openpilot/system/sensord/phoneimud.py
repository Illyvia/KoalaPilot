#!/usr/bin/env python3
"""Publish Koala Motion IMU readings and KoalaNav location fixes on a PC."""

from dataclasses import dataclass
from ipaddress import IPv4Address
import json
import math
import os
from pathlib import Path
import sys
import time

from openpilot.common.basedir import BASEDIR
from openpilot.system.sensord.phone_imu_protocol import (GRAVITY, LOCATION_SERVICE, SENSORS, MotionReceiver,
                                                        ReceivedLocation, ReceivedSample, read_pairing_key)
from openpilot.system.sensord.phone_imu_transport import LOOPBACK, USB_PORT, motion_socket


CONFIG_ENV = "KOALA_PHONE_IMU_CONFIG"
STATUS_SERVICE = "koalaPhoneImuState"
STATUS_INTERVAL = 0.2
SENSOR_FIELDS = {"accelerometer": "acceleration", "gyroscope": "gyroUncalibrated"}
Vector = tuple[float, float, float]
Rotation = tuple[Vector, Vector, Vector]


def phone_imu_supported() -> bool:
  if sys.platform != "linux":
    return False
  from openpilot.common.hardware import PC
  return PC


def phone_imu_enabled() -> bool:
  return bool(os.getenv(CONFIG_ENV)) and phone_imu_supported()


def configure_local_phone_imu() -> Path | None:
  if os.getenv(CONFIG_ENV) or not phone_imu_supported():
    return None

  path = Path(BASEDIR) / ".koalapilot-local" / "phone-imu.json"
  try:
    try:
      profile = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
      return None
    if not isinstance(profile, dict):
      raise ValueError("phone IMU profile must contain a JSON object")
    if profile.get("enabled") is not True:
      return None
    PhoneImuConfig.from_profile(profile, path.parent)
  except (OSError, ValueError, OverflowError, RuntimeError) as error:
    from openpilot.common.swaglog import cloudlog
    cloudlog.warning("Phone IMU profile ignored: %s", error)
    return None

  os.environ[CONFIG_ENV] = str(path)
  return path


def parse_rotation(data: object) -> Rotation:
  if (not isinstance(data, list) or len(data) != 3
      or any(not isinstance(row, list) or len(row) != 3 for row in data)
      or any(type(value) not in (int, float) or not math.isfinite(value) for row in data for value in row)):
    raise ValueError("phone_to_device must be a 3-by-3 rotation matrix")
  for i, row in enumerate(data):
    for j, other in enumerate(data):
      dot = sum(a * b for a, b in zip(row, other, strict=True))
      if not math.isclose(dot, float(i == j), abs_tol=1e-3):
        raise ValueError("phone_to_device must have orthonormal rows")
  a, b, c = data
  determinant = (a[0] * (b[1] * c[2] - b[2] * c[1])
                 - a[1] * (b[0] * c[2] - b[2] * c[0])
                 + a[2] * (b[0] * c[1] - b[1] * c[0]))
  if not math.isclose(determinant, 1.0, abs_tol=1e-3):
    raise ValueError("phone_to_device must preserve handedness")
  def vector(row) -> Vector:
    return float(row[0]), float(row[1]), float(row[2])

  return vector(a), vector(b), vector(c)


@dataclass(frozen=True)
class PhoneImuConfig:
  bind: str
  port: int
  key: bytes
  phone_to_device: Rotation
  transport: str = "udp"

  @classmethod
  def load(cls, path: Path) -> "PhoneImuConfig":
    return cls.from_profile(json.loads(path.read_text(encoding="utf-8")), path.parent)

  @classmethod
  def from_profile(cls, config: object, directory: Path) -> "PhoneImuConfig":
    if not isinstance(config, dict):
      raise ValueError("phone IMU profile must contain a JSON object")
    transport = config.get("transport", "udp")
    if transport not in ("udp", "usb"):
      raise ValueError("phone IMU transport must be udp or usb")
    bind_address = config.get("bind", LOOPBACK if transport == "usb" else None)
    if not isinstance(bind_address, str):
      raise ValueError("a bind IPv4 address is required")
    port = config.get("port", USB_PORT if transport == "usb" else 8765)
    if type(port) is not int or not 1 <= port <= 65535:
      raise ValueError("port must be 1–65535")
    bind = str(IPv4Address(bind_address))
    if transport == "usb" and bind != LOOPBACK:
      raise ValueError("USB motion transport requires an IPv4 loopback address")
    if not isinstance(config.get("pairing_key_file"), str) or not config["pairing_key_file"]:
      raise ValueError("a pairing_key_file is required")
    rotation = parse_rotation(config.get("phone_to_device"))
    key = read_pairing_key(directory / Path(config["pairing_key_file"]).expanduser())
    return cls(bind, port, key, rotation, transport)


def sensor_vector(sample: dict, rotation: Rotation) -> Vector:
  xyz = [sample[axis] for axis in ("x", "y", "z")]
  # At rest Core Motion acceleration points with gravity. The pose filter
  # uses specific force, which points against gravity at rest.
  scale = -GRAVITY if sample["sensor"] == "accelerometer" else 1.0
  forward, right, down = (scale * sum(a * b for a, b in zip(row, xyz, strict=True)) for row in rotation)
  # Invert locationd's sensor-wire-to-device mapping [-v[2], -v[1], -v[0]].
  return -down, -right, -forward


def sensor_message(new_message, sensor: str, rotation: Rotation, received: ReceivedSample | None):
  message = new_message(sensor, valid=received is not None)
  event = getattr(message, sensor)
  event.source = "iOS"
  vector = event.init(SENSOR_FIELDS[sensor])
  if received is not None:
    event.timestamp = received.aligned_ns
    vector.v = sensor_vector(received.sample, rotation)
  return message


def location_message(new_message, received: ReceivedLocation | None):
  message = new_message(LOCATION_SERVICE, valid=received is not None)
  if received is None:
    return message
  location = message.koalaPhoneLocation
  location.latitude = received.latitude
  location.longitude = received.longitude
  location.horizontalAccuracy = received.horizontal_accuracy
  location.unixTimestampMillis = received.unix_timestamp_ms
  location.fixMonoTime = received.aligned_ns
  for field, value in (("speed", received.speed), ("bearingDeg", received.bearing_deg),
                       ("speedAccuracy", received.speed_accuracy), ("bearingAccuracy", received.bearing_accuracy)):
    if value is not None:
      setattr(location, field, value)
  return message


class PhoneImuPublisher:
  def __init__(self, receiver: MotionReceiver, rotation: Rotation, pub, new_message):
    self.receiver = receiver
    self.rotation = rotation
    self.pub = pub
    self.new_message = new_message
    self.ready = False
    self.publishing = False
    self.last_status_time: float | None = None
    self.last_location: ReceivedLocation | None = None

  def step(self, *, publish_imu: bool) -> None:
    received = self.receiver.receive()
    now = time.monotonic()
    ready = self.receiver.healthy(now)
    if ready != self.ready or self.last_status_time is None or now - self.last_status_time >= STATUS_INTERVAL:
      message = self.new_message(STATUS_SERVICE, valid=True)
      message.koalaPhoneImuState.connected = ready
      self.pub.send(STATUS_SERVICE, message)
      self.last_status_time = now
    self.ready = ready

    location = self.receiver.current_location(now)
    if location is not self.last_location:
      self.pub.send(LOCATION_SERVICE, location_message(self.new_message, location))
      self.last_location = location

    publishing = publish_imu and ready
    if self.publishing and not publishing:
      # Inform locationd on the next update, without waiting for its socket timeout.
      for sensor in SENSORS:
        self.pub.send(sensor, sensor_message(self.new_message, sensor, self.rotation, None))
    self.publishing = publishing
    if publishing and received is not None and received.expires > now:
      sensor = received.sample["sensor"]
      self.pub.send(sensor, sensor_message(self.new_message, sensor, self.rotation, received))


def main() -> None:
  if not phone_imu_enabled():
    raise RuntimeError(f"{CONFIG_ENV} must point to the phone IMU configuration on a Linux PC")

  from openpilot.cereal import messaging

  config = PhoneImuConfig.load(Path(os.environ[CONFIG_ENV]))
  with motion_socket(config.transport, config.bind, config.port) as sock:
    publisher = PhoneImuPublisher(MotionReceiver(sock, config.key), config.phone_to_device,
                                  messaging.PubMaster([*SENSORS, STATUS_SERVICE, LOCATION_SERVICE]), messaging.new_message)
    sm = messaging.SubMaster(["deviceState"])
    while True:
      sm.update(0)
      # Keep the connection status available on the home screen. Sensor events
      # are only published for the started state, as with the stock sensord.
      publisher.step(publish_imu=sm["deviceState"].started)


if __name__ == "__main__":
  main()
