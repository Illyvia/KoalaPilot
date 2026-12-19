"""UDP and local USB TCP transports for authenticated Koala Motion packets."""

from contextlib import contextmanager
import logging
import socket
import subprocess
import time

from openpilot.system.sensord.phone_imu_protocol import MAX_PACKET_SIZE, MIN_PACKET_SIZE, MotionLinkClosed


USB_PORT = 8766
LOOPBACK = "127.0.0.1"
RECONNECT_INTERVAL = 0.25
USB_FIRST_PACKET_TIMEOUT = 1.0
USB_FRAME_IDLE_TIMEOUT = 0.25

logger = logging.getLogger(__name__)


class UsbMotionSocket:
  """Expose bounded, length-prefixed TCP frames to the motion receiver."""

  def __init__(self, port: int, timeout: float, proxy: subprocess.Popen | None = None):
    self.address = (LOOPBACK, port)
    self.timeout = timeout
    self.proxy = proxy
    self.sock: socket.socket | None = None
    self.buffer = bytearray()
    self.next_connect = 0.0
    self.frame_deadline = 0.0

  def close(self) -> None:
    if self.sock is not None:
      self.sock.close()
      self.sock = None
    self.buffer.clear()

  def recvfrom(self, max_size: int) -> tuple[bytes, tuple[str, int]]:
    if self.sock is None:
      now = time.monotonic()
      if now < self.next_connect:
        time.sleep(min(self.timeout, self.next_connect - now))
        raise TimeoutError
      self.next_connect = now + RECONNECT_INTERVAL
      if self.proxy is not None and self.proxy.poll() is not None:
        raise RuntimeError(f"iproxy exited while serving USB motion on {LOOPBACK}:{self.address[1]}")
      try:
        self.sock = socket.create_connection(self.address, self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.frame_deadline = time.monotonic() + USB_FIRST_PACKET_TIMEOUT
      except OSError as error:
        self.close()
        time.sleep(self.timeout)
        raise TimeoutError from error

    # Inspect buffered frames first. Read at most one chunk per poll so a
    # slow or incomplete frame cannot hold up the health check.
    try:
      packet = self._take_packet(max_size)
      if packet is None:
        chunk = self.sock.recv(4096)
        if not chunk:
          raise MotionLinkClosed
        self.buffer.extend(chunk)
        packet = self._take_packet(max_size)
      if packet is None:
        raise TimeoutError
    except TimeoutError as error:
      if time.monotonic() < self.frame_deadline:
        raise
      # The proxy's local TCP socket can stay open after forwarding stalls.
      self.close()
      logger.warning("Koala Motion USB proxy delivered no complete frames before the timeout. Reconnecting.")
      raise MotionLinkClosed from error
    except (OSError, MotionLinkClosed) as error:
      self.close()
      raise MotionLinkClosed from error
    self.frame_deadline = time.monotonic() + USB_FRAME_IDLE_TIMEOUT
    return packet, self.address

  def _take_packet(self, max_size: int) -> bytes | None:
    if len(self.buffer) < 2:
      return None
    size = int.from_bytes(self.buffer[:2], "big")
    if not MIN_PACKET_SIZE <= size <= min(max_size, MAX_PACKET_SIZE):
      raise MotionLinkClosed
    end = 2 + size
    if len(self.buffer) < end:
      return None
    packet = bytes(self.buffer[2:end])
    del self.buffer[:end]
    return packet

  def sendto(self, data: bytes, address: tuple[str, int]) -> None:
    assert self.sock is not None and address == self.address
    try:
      self.sock.sendall(len(data).to_bytes(2, "big") + data)
    except OSError as error:
      # A partial TCP write corrupts the framing. Start a fresh session.
      self.close()
      raise MotionLinkClosed from error


@contextmanager
def motion_socket(transport: str, bind: str, port: int, timeout: float = 0.010):
  if transport == "udp":
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
      sock.bind((bind, port))
      sock.settimeout(timeout)
      yield sock
    return

  if transport != "usb" or bind != LOOPBACK:
    raise ValueError("USB motion transport requires an IPv4 loopback address")

  try:
    proxy = subprocess.Popen(["iproxy", "--local", "--source", LOOPBACK, f"{port}:{USB_PORT}"],
                             stdout=subprocess.DEVNULL)
  except FileNotFoundError as error:
    raise RuntimeError("USB motion transport requires iproxy (Ubuntu package libusbmuxd-tools)") from error

  sock = UsbMotionSocket(port, timeout, proxy)
  try:
    try:
      proxy.wait(timeout=0.1)
    except subprocess.TimeoutExpired:
      pass
    else:
      raise RuntimeError(f"iproxy could not open USB motion on {LOOPBACK}:{port}")
    yield sock
  finally:
    sock.close()
    if proxy.poll() is None:
      proxy.terminate()
      try:
        proxy.wait(timeout=1)
      except subprocess.TimeoutExpired:
        proxy.kill()
        proxy.wait()
