#!/usr/bin/env python3
"""Receive live Koala Motion measurements and record them for diagnostics."""

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
  sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from openpilot.system.sensord.phone_imu_protocol import MotionReceiver, SENSORS, read_pairing_key
from openpilot.system.sensord.phone_imu_transport import LOOPBACK, USB_PORT, motion_socket


@dataclass
class SensorStats:
  received: int = 0
  highest_sequence: int = -1
  older: int = 0
  skipped: int = 0
  previous_timestamp: float | None = None
  sample_intervals: int = 0
  sample_seconds: float = 0
  max_sample_gap: float = 0
  max_arrival_gap: float = 0
  max_age: float = 0
  last_arrival: float | None = None

  def add(self, sequence: int, timestamp: float, now: float, aligned_time: float) -> None:
    self.received += 1
    self.max_age = max(self.max_age, now - aligned_time)
    if self.last_arrival is not None:
      self.max_arrival_gap = max(self.max_arrival_gap, now - self.last_arrival)
    self.last_arrival = now

    if sequence <= self.highest_sequence:
      self.older += 1
      return
    if self.highest_sequence >= 0:
      self.skipped += sequence - self.highest_sequence - 1
    self.highest_sequence = sequence

    if self.previous_timestamp is not None:
      gap = timestamp - self.previous_timestamp
      if gap <= 0:
        return
      self.sample_intervals += 1
      self.sample_seconds += gap
      self.max_sample_gap = max(self.max_sample_gap, gap)
    self.previous_timestamp = timestamp

  def summary(self, elapsed: float, now: float) -> str:
    arrival_rate = self.received / elapsed
    sample_rate = self.sample_intervals / self.sample_seconds if self.sample_seconds else 0
    age = f"{now - self.last_arrival:.2f}s ago" if self.last_arrival is not None else "waiting"
    return (f"{arrival_rate:.1f} Hz received, {sample_rate:.1f} Hz timestamped, " +
            f"max gaps capture/arrival {self.max_sample_gap * 1000:.0f}/{self.max_arrival_gap * 1000:.0f} ms, " +
            f"max sample age {self.max_age * 1000:.1f} ms, sequence gaps {self.skipped}, " +
            f"late/duplicate {self.older}, last {age}")

  def clear_window(self) -> None:
    self.received = self.older = self.skipped = 0
    self.sample_intervals = 0
    self.sample_seconds = self.max_sample_gap = self.max_arrival_gap = self.max_age = 0


def receive(bind: str, port: int, output: Path, report_interval: float, key: bytes, transport: str = "udp") -> None:
  stats = {sensor: SensorStats() for sensor in SENSORS}
  stream = None
  healthy = False
  # Older Python versions on Windows use a coarse timer for monotonic_ns.
  clock_ns = time.perf_counter_ns if sys.platform == "win32" else time.monotonic_ns
  with motion_socket(transport, bind, port, timeout=min(0.010, report_interval)) as sock:
    receiver = MotionReceiver(sock, key, clock_ns)
    with output.open("x", encoding="utf-8") as log:
      endpoint = f"Waiting for USB via {bind}:{port}" if transport == "usb" else f"Listening on UDP {bind}:{port}"
      print(f"{endpoint}. Writing {output}", flush=True)
      report_start = clock_ns() / 1e9
      while True:
        received = receiver.receive()
        if stream is not receiver.stream:
          stream = receiver.stream
          stats = {sensor: SensorStats() for sensor in SENSORS}
          if stream is not None:
            print(f"Session {stream.session} from {stream.address[0]}", flush=True)
        if received is not None and stream is not None:
          sample = received.sample
          stats[sample["sensor"]].add(sample["sequence"], sample["timestamp"],
                                      received.arrival_ns / 1e9, received.aligned_ns / 1e9)
          sample["source_ip"] = stream.address[0]
          sample["received_monotonic_ns"] = received.arrival_ns
          sample["aligned_monotonic_ns"] = received.aligned_ns
          sample["clock_rtt_ms"] = received.clock.rtt * 1000
          sample["clock_uncertainty_ms"] = received.clock.uncertainty * 1000
          log.write(json.dumps(sample, separators=(",", ":")) + "\n")

        now = clock_ns() / 1e9
        current_health = receiver.healthy(now)
        if current_health != healthy:
          healthy = current_health
          print("IMU link: fresh and synchronized" if healthy else "IMU link: stale or unsynchronized", flush=True)

        elapsed = now - report_start
        if elapsed >= report_interval:
          if stream is not None:
            clock = stream.estimate(now)
            timing = f"clock RTT {clock.rtt * 1000:.1f} ms" if clock else "waiting for clock synchronization"
            print(timing, flush=True)
            for sensor, metrics in stats.items():
              print(f"{sensor}  {metrics.summary(elapsed, now)}", flush=True)
              metrics.clear_window()
          if receiver.rejected:
            print(f"Ignored {receiver.rejected} invalid packets", flush=True)
            receiver.rejected = 0
          log.flush()
          report_start = now


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--transport", choices=("udp", "usb"), default="udp")
  parser.add_argument("--bind", default=LOOPBACK, help="IPv4 address of the receiver interface")
  parser.add_argument("--port", type=int, help="Host port (UDP 8765 or USB 8766 by default)")
  parser.add_argument("--output", required=True, type=Path)
  parser.add_argument("--pairing-key-file", required=True, type=Path, help="File containing one 64-digit hex key")
  parser.add_argument("--report-interval", type=float, default=2.0, help="Statistics window in seconds")
  args = parser.parse_args()
  port = args.port if args.port is not None else USB_PORT if args.transport == "usb" else 8765
  if not 1 <= port <= 65535 or not math.isfinite(args.report_interval) or args.report_interval <= 0:
    parser.error("port must be 1–65535 and the report interval must be positive and finite")
  try:
    key = read_pairing_key(args.pairing_key_file)
    receive(args.bind, port, args.output, args.report_interval, key, args.transport)
  except KeyboardInterrupt:
    print("\nStopped.")
  except (OSError, RuntimeError, ValueError) as error:
    parser.exit(1, f"{error}\n")


if __name__ == "__main__":
  main()
