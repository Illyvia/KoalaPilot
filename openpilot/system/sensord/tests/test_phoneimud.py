"""Exercise the phone IMU's wire format and dropout behavior without vehicle hardware."""

import math
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from openpilot.cereal import log
from openpilot.system.sensord.phone_imu_protocol import MotionReceiver, open_packet, seal_packet
from openpilot.system.sensord.phoneimud import PhoneImuConfig, PhoneImuPublisher, STATUS_SERVICE, parse_rotation, sensor_vector


class TestPhoneImu(unittest.TestCase):
  def test_udp_and_usb_profiles(self):
    with tempfile.TemporaryDirectory() as temp:
      directory = Path(temp)
      key = bytes(range(32))
      (directory / "phone.key").write_text(key.hex(), encoding="ascii")
      common = {"pairing_key_file": "phone.key", "phone_to_device": [[0, 1, 0], [1, 0, 0], [0, 0, -1]]}
      udp = PhoneImuConfig.from_profile({**common, "bind": "192.168.1.50"}, directory)
      self.assertEqual((udp.transport, udp.bind, udp.port, udp.key), ("udp", "192.168.1.50", 8765, key))
      usb = PhoneImuConfig.from_profile({**common, "transport": "usb"}, directory)
      self.assertEqual((usb.transport, usb.bind, usb.port, usb.key), ("usb", "127.0.0.1", 8766, key))
      with self.assertRaises(ValueError):
        PhoneImuConfig.from_profile({**common, "transport": "usb", "bind": "0.0.0.0"}, directory)

  def test_orientation_and_units(self):
    # Face up, phone top facing forward.
    rotation = parse_rotation([[0, 1, 0], [1, 0, 0], [0, 0, -1]])
    self.assertEqual(sensor_vector({"sensor": "accelerometer", "x": 0, "y": 0, "z": -1}, rotation), (9.81, 0, 0))
    self.assertEqual(sensor_vector({"sensor": "gyroscope", "x": 0, "y": 0, "z": -0.25}, rotation), (-0.25, 0, 0))
    for data in (None, [[1, 0, 0], [0, 1, 0], [0, 0, -1]], [[1, 0, 0], [1, 0, 0], [0, 0, 1]]):
      with self.assertRaises(ValueError):
        parse_rotation(data)

  def test_sensor_loss_and_recovery(self):
    now = 1000.0
    address = ("127.0.0.1", 61230)
    session = str(uuid4())
    key = bytes(range(32))
    rotation = parse_rotation([[0, 1, 0], [1, 0, 0], [0, 0, -1]])
    sent = []
    connection_status = []

    def new_message(service, *, valid):
      message = log.Event.new_message(logMonoTime=round(now * 1e9), valid=valid)
      message.init(service)
      return message

    def sample(sensor, sequence, timestamp):
      return {"version": 2, "type": "sample", "session": session, "sensor": sensor,
              "sequence": sequence, "timestamp": timestamp, "x": 0, "y": 0,
              "z": -1 if sensor == "accelerometer" else -0.25}

    def packet(when, body, key_to_use=key, *, publish_imu=True):
      nonlocal now
      now = 1000 + when
      sock.recvfrom.return_value = (seal_packet(body, key_to_use), address)
      publisher.step(publish_imu=publish_imu)

    def record(service, message):
      if service == STATUS_SERVICE:
        connection_status.append(message.koalaPhoneImuState.connected)
      else:
        sent.append((service, message.to_bytes()))

    with (patch.object(time, "monotonic", side_effect=lambda: now),
          patch.object(time, "monotonic_ns", side_effect=lambda: round(now * 1e9))):
      sock = Mock()
      receiver = MotionReceiver(sock, key)
      pub = Mock()
      pub.send.side_effect = record
      publisher = PhoneImuPublisher(receiver, rotation, pub, new_message)

      packet(0, sample("accelerometer", 0, 100.0))
      probe = open_packet(sock.sendto.call_args.args[0], key)
      packet(0.008, {"version": 2, "type": "clockReply", "session": session, "challenge": probe["challenge"],
                     "phoneReceived": 100.003, "phoneSent": 100.004})
      packet(0.016, sample("accelerometer", 1, 100.014))
      self.assertEqual(sent, [])
      packet(0.019, sample("gyroscope", 0, 100.017), publish_imu=False)
      self.assertEqual(connection_status, [False, True])
      self.assertEqual(sent, [])
      packet(0.020, sample("gyroscope", 1, 100.018))
      packet(0.026, sample("accelerometer", 2, 100.024))
      self.assertEqual([service for service, _ in sent], ["gyroscope", "accelerometer"])
      with log.Event.from_bytes(sent[-1][1]) as event:
        self.assertTrue(event.valid)
        self.assertEqual(str(event.accelerometer.source), "iOS")
        self.assertEqual(event.accelerometer.which(), "acceleration")
        self.assertTrue(math.isclose(event.accelerometer.acceleration.v[0], 9.81, rel_tol=1e-6))
        self.assertAlmostEqual(event.accelerometer.timestamp / 1e9, 1000.0245)
      with log.Event.from_bytes(sent[0][1]) as event:
        self.assertEqual(event.gyroscope.which(), "gyroUncalibrated")
        self.assertEqual(list(event.gyroscope.gyroUncalibrated.v), [-0.25, 0, 0])

      packet(0.030, sample("gyroscope", 0, 100.028))  # replayed sequence
      packet(0.071, sample("gyroscope", 1, 100.070), bytes(reversed(key)))
      packet(0.100, sample("accelerometer", 3, 100.098))
      self.assertEqual(receiver.rejected, 2)
      self.assertEqual(connection_status, [False, True, False])
      late_events = sent[2:]
      self.assertEqual([service for service, _ in late_events], ["accelerometer", "gyroscope"])
      for service, raw in late_events:
        with log.Event.from_bytes(raw) as event:
          self.assertFalse(event.valid)
          sensor_data = getattr(event, service)
          self.assertEqual(sensor_data.timestamp, 0)
          self.assertEqual(len(getattr(sensor_data, sensor_data.which()).v), 0)

      packet(0.106, sample("accelerometer", 4, 100.104))
      self.assertEqual(len(sent), 4)
      packet(0.115, sample("gyroscope", 2, 100.113))
      self.assertEqual(connection_status, [False, True, False, True])
      with log.Event.from_bytes(sent[-1][1]) as event:
        self.assertTrue(event.valid)
        self.assertEqual(event.which(), "gyroscope")
