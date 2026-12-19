import hashlib
import hmac
import io
import ipaddress
import logging
import os
import queue
import secrets
import select
import socket
import struct
import threading
import time
from collections import deque
from pathlib import Path

HELLO = b"KD01"
HEADER = struct.Struct("!BI")
FRAME_INFO = struct.Struct("!IB")
TOUCH_INFO = struct.Struct("!II")
POINT = struct.Struct("!HH")
ACK = struct.Struct("!IB")
VIDEO, TOUCH, RESULT = 1, 2, 3
FRAME_LIMIT = 2 * 1024 * 1024
TOUCH_LIMIT = 56
FRAME_INTERVAL = 1 / 20
MAX_TOUCH_AGE = 3.0

_log = logging.getLogger(__name__)


def lan_address(address):
  ip = ipaddress.IPv4Address(address)
  return any(ip in ipaddress.IPv4Network(network) for network in
             ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))


def read_exact(conn, size):
  data = bytearray()
  while len(data) < size:
    chunk = conn.recv(size - len(data))
    if not chunk:
      raise EOFError
    data.extend(chunk)
  return bytes(data)


def mac(key, *parts):
  digest = hmac.new(key, digestmod=hashlib.sha256)
  for part in parts:
    digest.update(part)
  return digest.digest()


# Fixed 2048-bit SRP group from RFC 5054, using SHA-256 for this handshake.
SRP_N = int("AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050A37329CBB4A099ED8193E0757767A13DD52312AB4B03310DCD7F48A9DA04FD50E8083969EDB767B0CF6095179A163AB3661A05FBD5FAAAE82918A9962F0B93B855F97993EC975EEAA80D740ADBF4FF747359D041D5C33EA71D281E446B14773BCA97B43A23FB801676BD207A436C6481F1D2B9078717461A5B9D32E688F87748544523B524B0D57D5EA77A2775D2ECFA032CFBDBF52FB3786160279004E57AE6AF874E7303CE53299CCC041C7BC308D82A5698F3A8D0C38271AE35F8E9DBFBB694B5C803D89F7AE435DE236D525F54759B65E372FCD68EF20FA7111F9E4AFF73", 16)


def srp_pad(value):
  return value.to_bytes(256, "big")


def srp_hash(data):
  return int.from_bytes(hashlib.sha256(data).digest(), "big")


def pair_with_code(conn, code):
  public_a = read_exact(conn, 256)
  a = int.from_bytes(public_a, "big")
  if not 0 < a < SRP_N:
    raise ValueError("Invalid client pairing value")
  salt = secrets.token_bytes(16)
  verifier = pow(2, srp_hash(salt + code), SRP_N)
  b = secrets.randbits(256) | (1 << 255)
  multiplier = srp_hash(srp_pad(SRP_N) + srp_pad(2))
  public_b = srp_pad((multiplier * verifier + pow(2, b, SRP_N)) % SRP_N)
  scramble = srp_hash(public_a + public_b)
  shared = pow(a * pow(verifier, scramble, SRP_N), b, SRP_N)
  pairing = hashlib.sha256(srp_pad(shared)).digest()
  transcript = salt + public_a + public_b
  conn.sendall(salt + public_b)
  if not hmac.compare_digest(read_exact(conn, 32), mac(pairing, b"client", transcript)):
    raise ValueError("Incorrect pairing code")
  conn.sendall(mac(pairing, b"server", transcript))
  return mac(pairing, b"session", transcript)


class PairedConnection:
  def __init__(self, socket_, key):
    self.socket = socket_
    hello = read_exact(socket_, 4)
    if len(key) == 6 and hello == b"KD02":
      self.key = pair_with_code(socket_, key)
    elif len(key) == 32 and hello == HELLO:
      greeting = hello + read_exact(socket_, 16)
      challenge = greeting + secrets.token_bytes(16)
      socket_.sendall(challenge[-16:] + mac(key, b"server", challenge))
      if not hmac.compare_digest(read_exact(socket_, 32), mac(key, b"client", challenge)):
        raise ValueError("Incorrect pairing key")
      self.key = mac(key, b"session", challenge)
    else:
      raise ValueError("Wrong pairing mode")
    self.send_seq = 0
    self.receive_seq = 0

  def send(self, kind, payload):
    self.send_seq += 1
    header = HEADER.pack(kind, len(payload))
    tag = mac(self.key, b"S", struct.pack("!Q", self.send_seq), header, payload)
    self.socket.sendall(header + payload + tag)

  def receive_touch(self):
    header = read_exact(self.socket, HEADER.size)
    kind, size = HEADER.unpack(header)
    if kind != TOUCH or not TOUCH_INFO.size + POINT.size * 2 <= size <= TOUCH_LIMIT or (size - TOUCH_INFO.size) % POINT.size:
      raise ValueError("Invalid touch packet")
    payload = read_exact(self.socket, size)
    self.receive_seq += 1
    tag = mac(self.key, b"C", struct.pack("!Q", self.receive_seq), header, payload)
    if not hmac.compare_digest(tag, read_exact(self.socket, len(tag))):
      raise ValueError("Invalid packet authentication")
    request_id, frame_id = TOUCH_INFO.unpack_from(payload)
    points = list(POINT.iter_unpack(payload[TOUCH_INFO.size:]))
    return request_id, frame_id, points


class DisplayMirror:
  def __init__(self, gui_app, host, port, key):
    import pyray as rl
    from PIL import Image
    from openpilot.system.ui.lib.application import MouseEvent, MousePos

    self.app = gui_app
    self.rl = rl
    self.Image = Image
    self.MouseEvent = MouseEvent
    self.MousePos = MousePos
    self.key = key
    self.pairing_failures = 0
    self.pairing_deadline = time.monotonic() + 300
    self.listener = socket.socket()
    try:
      self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
      self.listener.bind((host, port))
      self.listener.listen(1)
      self.listener.settimeout(0.25)
    except OSError:
      self.listener.close()
      raise

    self.stop = threading.Event()
    self.connected = threading.Event()
    self.raw_frame = queue.Queue(maxsize=1)
    self.touch = queue.Queue(maxsize=1)
    self.latest = None
    self.session = None
    self.frame_id = 0
    self.next_frame = 0.0
    self.recent_frames = deque(maxlen=65)
    self.gesture = None
    self.live_touch = None
    self.network = threading.Thread(target=self.serve, name="koala-display-network", daemon=True)
    self.encoder = threading.Thread(target=self.encode, name="koala-display-encoder", daemon=True)

  @classmethod
  def from_environment(cls, gui_app):
    host = os.getenv("KOALA_DISPLAY_HOST")
    if not host:
      return None
    if not lan_address(host):
      raise ValueError("KOALA_DISPLAY_HOST must identify a private IPv4 or loopback interface")
    encoded = Path(os.environ["KOALA_DISPLAY_KEY_FILE"]).read_text(encoding="ascii").strip()
    key = encoded.encode("ascii") if len(encoded) == 6 and encoded.isascii() and encoded.isdigit() else bytes.fromhex(encoded)
    if len(key) not in (6, 32):
      raise ValueError("Enter a six-digit pairing code or 32-byte hexadecimal key")
    return cls(gui_app, host, int(os.getenv("KOALA_DISPLAY_PORT", "8766")), key)

  def start(self):
    self.app.add_nav_stack_tick(self.apply_touch)
    self.encoder.start()
    self.network.start()
    _log.warning("Koala Display listening on %s:%s", *self.listener.getsockname())

  def close(self):
    self.app.remove_nav_stack_tick(self.apply_touch)
    self.stop.set()
    self.listener.close()

  def capture(self):
    now = time.monotonic()
    if not self.connected.is_set() or now < self.next_frame or self.raw_frame.full():
      return
    texture = self.app.frame_capture_texture
    if texture is None:
      return
    self.next_frame = max(self.next_frame + FRAME_INTERVAL, now + FRAME_INTERVAL / 2)
    self.rl.rl_draw_render_batch_active()
    image = self.rl.load_image_from_texture(texture)
    try:
      if image.data == self.rl.ffi.NULL:
        return
      pixels = bytes(self.rl.ffi.buffer(image.data, image.width * image.height * 4))
      self.frame_id = (self.frame_id + 1) & 0xffffffff
      widget = self.app.get_active_widget()
      self.recent_frames.append((self.frame_id, now, widget))
      self.raw_frame.put_nowait((self.frame_id, widget is not None, image.width, image.height, pixels))
    finally:
      self.rl.unload_image(image)

  def encode(self):
    while not self.stop.is_set():
      try:
        frame_id, interactive, width, height, pixels = self.raw_frame.get(timeout=0.25)
      except queue.Empty:
        continue
      image = self.Image.frombytes("RGBA", (width, height), pixels, "raw", "RGBA", 0, -1).convert("RGB")
      image.thumbnail((1280, 720), self.Image.Resampling.BILINEAR)
      with io.BytesIO() as output:
        image.save(output, format="JPEG", quality=78)
        payload = FRAME_INFO.pack(frame_id, interactive) + output.getvalue()
      if len(payload) <= FRAME_LIMIT:
        self.latest = (frame_id, payload)

  def serve(self):
    while not self.stop.is_set():
      try:
        conn, _ = self.listener.accept()
      except TimeoutError:
        continue
      except OSError:
        return

      with conn:
        conn.settimeout(2)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
        try:
          if len(self.key) == 6:
            if self.pairing_failures >= 5 or time.monotonic() > self.pairing_deadline:
              continue
            self.pairing_failures += 1
          channel = PairedConnection(conn, self.key)
          self.pairing_failures = 0
          self.session = session = object()
          self.connected.set()
          self.serve_client(channel, session)
        except (OSError, EOFError, ValueError):
          pass
        finally:
          self.connected.clear()
          self.session = None

  def serve_client(self, channel, session):
    sent = self.frame_id
    while not self.stop.is_set():
      latest = self.latest
      if latest is not None and latest[0] > sent:
        sent, frame = latest
        channel.send(VIDEO, frame)
      readable, _, _ = select.select([channel.socket], [], [], 0.02)
      if not readable:
        continue
      request, frame, points = channel.receive_touch()
      response = queue.Queue(maxsize=1)
      try:
        if frame > sent:
          raise queue.Full
        self.touch.put_nowait((session, frame, points, request >> 28, time.monotonic() + 0.18, response))
        approved = response.get(timeout=0.2)
      except (queue.Full, queue.Empty):
        approved = False
      channel.send(RESULT, ACK.pack(request, approved))

  def apply_touch(self):
    now = time.monotonic()
    widget = self.app.get_active_widget()
    local_input = self.rl.is_mouse_button_down(0) or any(
      event.slot == 0 and (event.left_pressed or event.left_released) for event in self.app.mouse_events)
    if self.live_touch is not None:
      owner, target, updated = self.live_touch
      if target is not widget:
        self.live_touch = None
      elif owner is not self.session or not self.connected.is_set() or local_input or now - updated > 3:
        self.live_touch = None
        self.app.append_mouse_events([self.MouseEvent(self.MousePos(-1, -1), 0, False, True, False, now)])
        return
    if self.gesture is not None:
      owner, target, events = self.gesture
      if target is not widget:
        self.gesture = None
      elif owner is not self.session or not self.connected.is_set() or local_input:
        self.gesture = None
        self.app.append_mouse_events([self.MouseEvent(self.MousePos(-1, -1), 0, False, True, False, now)])
        return
      else:
        pos, first, last = events.popleft()
        self.app.append_mouse_events([self.MouseEvent(pos, 0, first, last, not last, now)])
        if last:
          self.gesture = None
        return

    try:
      session, frame, points, phase, deadline, response = self.touch.get_nowait()
    except queue.Empty:
      return

    current_frame = widget is not None and any(frame == identifier and now - timestamp <= MAX_TOUCH_AGE and target is widget
                                               for identifier, timestamp, target in self.recent_frames)
    approved = now <= deadline and self.connected.is_set() and session is self.session and current_frame and not local_input
    if phase:
      active = self.live_touch is not None
      ready = now <= deadline and self.connected.is_set() and session is self.session and not local_input
      accepted = ready and ((phase == 1 and approved and not active) or (phase in (2, 3, 4) and active))
      if accepted:
        x, y = points[0]
        pos = self.MousePos(-1, -1) if phase == 4 else self.MousePos(x * (self.app.width - 1) / 65535, y * (self.app.height - 1) / 65535)
        self.app.append_mouse_events([self.MouseEvent(pos, 0, phase == 1, phase in (3, 4), phase in (1, 2), now)])
        self.live_touch = (session, widget, now) if phase in (1, 2) else None
      response.put_nowait(accepted)
      return
    if approved and self.live_touch is None:
      # Include a held sample for quick swipes that the viewer sampled only at down and up.
      if len(points) == 2 and points[0] != points[1]:
        points.insert(1, points[-1])
      events = deque()
      last = len(points) - 1
      for index, (x, y) in enumerate(points):
        pos = self.MousePos(x * (self.app.width - 1) / 65535, y * (self.app.height - 1) / 65535)
        events.append((pos, index == 0, index == last))
      self.gesture = (session, widget, events)
    response.put_nowait(approved)
