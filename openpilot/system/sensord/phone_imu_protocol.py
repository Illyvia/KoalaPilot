"""Authenticated packets and timing for the Koala Motion iPhone IMU."""

from dataclasses import dataclass, field
from collections.abc import Callable
import hashlib
import hmac
import json
import math
from pathlib import Path
import socket
from typing import TYPE_CHECKING
import time
from uuid import UUID, uuid4


if TYPE_CHECKING:
  from openpilot.system.sensord.phone_imu_transport import UsbMotionSocket


SENSORS = ("accelerometer", "gyroscope")
LOCATION_SERVICE = "koalaPhoneLocation"
MAX_LOCATION_AGE = 2.5
MAX_AGE = 0.075
MAX_RTT = 0.030
PROBE_INTERVAL = 0.25
CLOCK_LIFETIME = 1.0
CLOCK_MARGIN = 0.002
GRAVITY = 9.81
MIN_PACKET_SIZE = 33
MAX_PACKET_SIZE = 1400


class MotionLinkClosed(Exception):
  """The current USB stream closed and its clock samples are no longer usable."""


def read_pairing_key(path: Path) -> bytes:
  text = path.read_text(encoding="ascii").strip()
  if len(text) == 64:
    try:
      key = bytes.fromhex(text)
      if len(key) == 32:
        return key
    except ValueError:
      pass
  raise ValueError("pairing key must be 64 hexadecimal digits")


def seal_packet(packet: dict, key: bytes) -> bytes:
  body = json.dumps(packet, separators=(",", ":"), allow_nan=False).encode()
  return hmac.digest(key, body, hashlib.sha256) + body


def open_packet(data: bytes, key: bytes) -> dict:
  if not MIN_PACKET_SIZE <= len(data) <= MAX_PACKET_SIZE:
    raise ValueError("invalid packet size")
  tag, body = data[:32], data[32:]
  if not hmac.compare_digest(tag, hmac.digest(key, body, hashlib.sha256)):
    raise ValueError("wrong pairing key")
  packet = json.loads(body)
  if not isinstance(packet, dict) or type(packet.get("version")) is not int or packet["version"] != 2:
    raise ValueError("unexpected version")
  packet["session"] = str(UUID(packet["session"]))
  return packet


def number(packet: dict, field: str) -> float:
  value = packet[field]
  if type(value) not in (int, float) or not math.isfinite(value):
    raise ValueError(f"invalid {field}")
  return float(value)


def parse_sample(packet: dict) -> dict:
  sequence = packet["sequence"]
  timestamp = number(packet, "timestamp")
  if packet["sensor"] not in SENSORS or type(sequence) is not int or not 0 <= sequence < 2**64 or timestamp < 0:
    raise ValueError("invalid sensor, sequence or timestamp")
  x, y, z = (number(packet, axis) for axis in ("x", "y", "z"))
  # Compare raw samples to the same physical bounds used by locationd.
  limit = 100.0 / GRAVITY if packet["sensor"] == "accelerometer" else 10.0
  if math.hypot(x, y, z) >= limit:
    raise ValueError("sensor magnitude outside supported range")
  return {
    "version": 2,
    "session": packet["session"],
    "sensor": packet["sensor"],
    "sequence": sequence,
    "timestamp": timestamp,
    "x": x,
    "y": y,
    "z": z,
  }


@dataclass(frozen=True)
class ClockEstimate:
  received: float
  offset: float
  rtt: float

  @property
  def uncertainty(self) -> float:
    return self.rtt / 2 + CLOCK_MARGIN


@dataclass(frozen=True)
class ReceivedLocation:
  latitude: float
  longitude: float
  horizontal_accuracy: float
  speed: float | None
  bearing_deg: float | None
  speed_accuracy: float | None
  bearing_accuracy: float | None
  unix_timestamp_ms: int
  phone_timestamp: float
  aligned_ns: int
  expires: float


@dataclass
class PhoneStream:
  address: tuple[str, int]
  session: str
  created: float
  pending: tuple[str, float] | None = None
  last_probe: float = -math.inf
  estimates: list[ClockEstimate] = field(default_factory=list)
  sequences: dict[str, int] = field(default_factory=dict)
  phone_times: dict[str, float] = field(default_factory=dict)
  aligned_times: dict[str, float] = field(default_factory=dict)
  expiry: dict[str, float] = field(default_factory=dict)
  location: ReceivedLocation | None = None

  def may_replace(self, now: float) -> bool:
    return now >= max(self.expiry.values(), default=self.created + MAX_AGE)

  def probe(self, sock, key: bytes, now: float, clock_ns: Callable[[], int]) -> None:
    if now - self.last_probe < PROBE_INTERVAL:
      return
    challenge = str(uuid4())
    datagram = seal_packet({"version": 2, "type": "clockProbe", "session": self.session,
                            "challenge": challenge, "acceptsLocation": True}, key)
    sent = clock_ns() / 1e9
    self.last_probe = sent
    try:
      sock.sendto(datagram, self.address)
    except OSError:
      self.pending = None
    else:
      self.pending = (challenge, sent)

  def clock_reply(self, packet: dict, received: float) -> None:
    if self.pending is None:
      raise ValueError("unsolicited clock reply")
    challenge, sent = self.pending
    if str(UUID(packet["challenge"])) != challenge:
      raise ValueError("wrong clock challenge")
    self.pending = None
    phone_received = number(packet, "phoneReceived")
    phone_sent = number(packet, "phoneSent")
    if phone_received < 0 or not 0 <= phone_sent - phone_received <= MAX_RTT or not 0 <= received - sent <= MAX_RTT:
      raise ValueError("clock probe exceeded timing budget")
    # Host minus phone, using the midpoint of the outbound and return offsets.
    lower = sent - phone_received
    upper = received - phone_sent
    if lower > upper:
      raise ValueError("invalid clock round trip")
    self.estimates = [estimate for estimate in self.estimates if received - estimate.received < CLOCK_LIFETIME]
    self.estimates.append(ClockEstimate(received, (lower + upper) / 2, upper - lower))

  def estimate(self, now: float) -> ClockEstimate | None:
    return min((estimate for estimate in self.estimates if now - estimate.received < CLOCK_LIFETIME),
               key=lambda estimate: estimate.rtt, default=None)

  def accept_sample(self, sample: dict, now: float) -> ClockEstimate | None:
    estimate = self.estimate(now)
    if estimate is None:
      return None
    sensor, sequence, timestamp = sample["sensor"], sample["sequence"], sample["timestamp"]
    aligned = timestamp + estimate.offset
    age = now - aligned
    if not -estimate.uncertainty <= age < MAX_AGE - estimate.uncertainty:
      raise ValueError("sample outside freshness window")
    if (sequence <= self.sequences.get(sensor, -1) or timestamp <= self.phone_times.get(sensor, -math.inf)
        or aligned <= self.aligned_times.get(sensor, -math.inf)):
      raise ValueError("duplicate or out-of-order sample")
    self.sequences[sensor] = sequence
    self.phone_times[sensor] = timestamp
    self.aligned_times[sensor] = aligned
    self.expiry[sensor] = aligned + MAX_AGE - estimate.uncertainty
    return estimate

  def accept_location(self, packet: dict, now: float) -> None:
    estimate = self.estimate(now)
    if estimate is None:
      return
    timestamp = number(packet, "timestamp")
    unix_timestamp_ms = packet["unixTimestampMillis"]
    latitude, longitude = (number(packet, field) for field in ("latitude", "longitude"))
    accuracy = number(packet, "horizontalAccuracy")
    if (timestamp < 0 or type(unix_timestamp_ms) is not int or not 0 < unix_timestamp_ms < 2**63
        or not -90 <= latitude <= 90 or not -180 <= longitude <= 180 or not 0 < accuracy <= 1_000_000):
      raise ValueError("invalid location fix")
    aligned = timestamp + estimate.offset
    age = now - aligned
    if aligned < 0 or not -estimate.uncertainty <= age < MAX_LOCATION_AGE - estimate.uncertainty:
      raise ValueError("location fix outside freshness window")
    if self.location is not None and timestamp <= self.location.phone_timestamp:
      raise ValueError("duplicate or out-of-order location fix")

    def optional_measurement(field: str, upper: float) -> float | None:
      if packet.get(field) is None:
        return None
      value = number(packet, field)
      if not 0 <= value < upper:
        raise ValueError(f"invalid {field}")
      return value

    self.location = ReceivedLocation(
      latitude, longitude, accuracy, optional_measurement("speed", 1_000), optional_measurement("bearingDeg", 360),
      optional_measurement("speedAccuracy", 1_000), optional_measurement("bearingAccuracy", 361), unix_timestamp_ms,
      timestamp, round(aligned * 1e9), aligned + MAX_LOCATION_AGE - estimate.uncertainty,
    )

  def healthy(self, now: float) -> bool:
    return self.estimate(now) is not None and all(self.expiry.get(sensor, -math.inf) > now for sensor in SENSORS)


@dataclass(frozen=True)
class ReceivedSample:
  sample: dict
  aligned_ns: int
  arrival_ns: int
  expires: float
  clock: ClockEstimate


class MotionReceiver:
  def __init__(self, sock: "socket.socket | UsbMotionSocket", key: bytes, clock_ns: Callable[[], int] | None = None):
    self.sock = sock
    self.key = key
    self.clock_ns = clock_ns if clock_ns is not None else time.monotonic_ns
    self.stream: PhoneStream | None = None
    self.rejected = 0

  def receive(self) -> ReceivedSample | None:
    try:
      data, address = self.sock.recvfrom(MAX_PACKET_SIZE + 1)
      return self.handle_packet(data, address, self.clock_ns())
    except TimeoutError:
      return None
    except MotionLinkClosed:
      self.stream = None
      return None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
      self.rejected += 1
      return None

  def handle_packet(self, data: bytes, address: tuple[str, int], now_ns: int) -> ReceivedSample | None:
    now = now_ns / 1e9
    packet = open_packet(data, self.key)
    stream = self.stream
    same_stream = stream is not None and stream.session == packet["session"] and stream.address == address
    if packet["type"] == "clockReply" and same_stream:
      stream.clock_reply(packet, now)
      return None
    if packet["type"] == "location":
      if same_stream:
        fix = packet["fix"]
        if not isinstance(fix, dict):
          raise ValueError("invalid location fix")
        stream.accept_location(fix, now)
      return None
    if packet["type"] != "sample":
      raise ValueError("unexpected packet")

    sample = parse_sample(packet)
    if not same_stream:
      if stream is not None and not stream.may_replace(now):
        raise ValueError("different stream is active")
      stream = self.stream = PhoneStream(address, sample["session"], now)
    stream.probe(self.sock, self.key, now, self.clock_ns)
    clock = stream.accept_sample(sample, now)
    if clock is None:
      return None
    sensor = sample["sensor"]
    return ReceivedSample(sample, round(stream.aligned_times[sensor] * 1e9), now_ns, stream.expiry[sensor], clock)

  def current_location(self, now: float) -> ReceivedLocation | None:
    location = self.stream.location if self.stream is not None else None
    return location if location is not None and location.expires > now else None

  def healthy(self, now: float) -> bool:
    return self.stream is not None and self.stream.healthy(now)
