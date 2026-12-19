"""Exercise motion framing and freshness over actual TCP sockets."""

from contextlib import closing
import socket
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from openpilot.system.sensord.phone_imu_protocol import MotionLinkClosed, MotionReceiver, open_packet, seal_packet
from openpilot.system.sensord.phone_imu_transport import LOOPBACK, UsbMotionSocket


def frame(data: bytes) -> bytes:
  return len(data).to_bytes(2, "big") + data


class TestUsbMotion(unittest.TestCase):
  def setUp(self):
    self.listener = socket.socket()
    self.addCleanup(self.listener.close)
    self.listener.bind((LOOPBACK, 0))
    self.listener.listen()
    self.listener.settimeout(0.5)
    self.client = UsbMotionSocket(self.listener.getsockname()[1], 0.01)
    self.addCleanup(self.client.close)

  def accept(self):
    with self.assertRaises(TimeoutError):
      self.client.recvfrom(1401)
    peer, _ = self.listener.accept()
    peer.settimeout(0.5)
    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return peer

  def take(self):
    for _ in range(10):
      try:
        return self.client.recvfrom(1401)[0]
      except TimeoutError:
        continue
    self.fail("TCP frame did not arrive")

  def test_partial_coalesced_and_bad_frames(self):
    with closing(self.accept()) as peer:
      one, two = b"x" * 33, b"y" * 60
      peer.sendall(frame(one)[:1])
      with self.assertRaises(TimeoutError):
        self.client.recvfrom(1401)
      peer.sendall(frame(one)[1:] + frame(two) + b"\x00\x01")
      self.assertEqual(self.take(), one)
      self.assertEqual(self.take(), two)
      with self.assertRaises(MotionLinkClosed):
        self.take()
      self.assertIsNone(self.client.sock)
      self.assertEqual(self.client.buffer, b"")

  def test_open_but_stalled_proxy_connection_is_replaced(self):
    with patch("openpilot.system.sensord.phone_imu_transport.time.monotonic") as clock:
      clock.return_value = 1000.0
      with closing(self.accept()) as stalled_peer:
        payload = b"x" * 60
        stalled_peer.sendall(frame(payload))
        self.assertEqual(self.take(), payload)
        clock.return_value = 1000.10
        with self.assertRaises(TimeoutError):
          self.client.recvfrom(1401)
        stalled_peer.sendall(frame(payload)[:1])
        clock.return_value = 1000.26
        with self.assertRaises(MotionLinkClosed):
          self.client.recvfrom(1401)
        self.assertIsNone(self.client.sock)
        self.assertEqual(self.client.buffer, b"")
        with closing(self.accept()) as fresh_peer:
          fresh_peer.sendall(frame(payload))
          self.assertEqual(self.take(), payload)

  def test_proxy_connection_without_first_packet_times_out(self):
    with patch("openpilot.system.sensord.phone_imu_transport.time.monotonic") as clock:
      clock.return_value = 1000.0
      with closing(self.accept()):
        clock.return_value = 1000.50
        with self.assertRaises(TimeoutError):
          self.client.recvfrom(1401)
        clock.return_value = 1001.01
        with self.assertRaises(MotionLinkClosed):
          self.client.recvfrom(1401)
        self.assertIsNone(self.client.sock)

  def test_freshness_disconnect_and_reconnect(self):
    key = bytes(range(32))
    clock = Mock()
    receiver = MotionReceiver(self.client, key, clock)
    with closing(self.accept()) as peer:
      session = str(uuid4())

      def send_sample(sensor, sequence, timestamp):
        packet = {"version": 2, "type": "sample", "session": session,
                  "sensor": sensor, "sequence": sequence, "timestamp": timestamp,
                  "x": 0, "y": 0, "z": 0}
        peer.sendall(frame(seal_packet(packet, key)))

      clock.return_value = 1_000_000_000_000
      send_sample("accelerometer", 0, 100.000)
      self.assertIsNone(receiver.receive())
      with peer.makefile("rb") as wire:
        size = int.from_bytes(wire.read(2), "big")
        probe = open_packet(wire.read(size), key)
      reply = {"version": 2, "type": "clockReply", "session": session, "challenge": probe["challenge"],
               "phoneReceived": 100.003, "phoneSent": 100.004}
      peer.sendall(frame(seal_packet(reply, key)))
      clock.return_value = 1_000_008_000_000
      self.assertIsNone(receiver.receive())
      assert receiver.stream is not None
      self.assertIsNotNone(receiver.stream.estimate(1000.008))

      clock.return_value = 1_000_021_000_000
      send_sample("accelerometer", 1, 100.019)
      self.assertIsNotNone(receiver.receive())
      send_sample("gyroscope", 0, 100.020)
      self.assertIsNotNone(receiver.receive())
      self.assertTrue(receiver.healthy(1000.022))

      clock.return_value = 1_000_200_000_000
      send_sample("gyroscope", 1, 100.040)
      self.assertIsNone(receiver.receive())
      self.assertEqual(receiver.rejected, 1)
      self.assertFalse(receiver.healthy(1000.200))

      clock.return_value = 1_000_202_000_000
      send_sample("gyroscope", 2, 100.199)
      self.assertIsNotNone(receiver.receive())
      send_sample("accelerometer", 2, 100.200)
      self.assertIsNotNone(receiver.receive())
      self.assertTrue(receiver.healthy(1000.202))
    self.assertIsNone(receiver.receive())
    self.assertFalse(receiver.healthy(1000.202))
    self.assertIsNone(receiver.stream)

    self.client.next_connect = 0
    with closing(self.accept()) as peer:
      session = str(uuid4())
      send_sample("accelerometer", 0, 100.200)
      self.assertIsNone(receiver.receive())
      assert receiver.stream is not None
      self.assertEqual(receiver.stream.session, session)
      self.assertFalse(receiver.healthy(1000.200))
