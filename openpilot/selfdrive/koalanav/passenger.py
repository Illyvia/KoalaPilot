from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import secrets
import socket
from threading import Event, Lock, Thread
import time

from openpilot.common.params import Params
from openpilot.selfdrive.koalanav.destination import write_destination
from openpilot.selfdrive.koalanav.mapbox import AddressMatch, MapboxClient, MapboxError


PASSENGER_SESSION_SECONDS = 4 * 60 * 60
MAX_REQUEST_BYTES = 4096


def passenger_address() -> str:
  # The UDP connect selects an interface using the local route table.
  with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.connect(("1.1.1.1", 443))
    address = IPv4Address(sock.getsockname()[0])
  if not address.is_private or address.is_loopback or address.is_link_local:
    raise OSError("Join a private Wi-Fi network or phone hotspot to pair.")
  return str(address)


class PassengerNavigation:
  def __init__(self, address: str, settings: Params, trip: Params):
    self.settings = settings
    self.trip = trip
    self.key = secrets.token_urlsafe(24)
    self.expires = time.monotonic() + PASSENGER_SESSION_SECONDS
    self.closed = Event()
    self.destination_lock = Lock()
    self.matches: tuple[AddressMatch, ...] = ()
    self.search_id = ""
    self.page = Path(__file__).with_name("passenger.html").read_bytes()
    self.server = HTTPServer((address, 0), self._handle)
    self.server.timeout = 0.2
    self.url = f"http://{address}:{self.server.server_port}/#{self.key}"
    Thread(target=self._serve, name="koalanav-passenger", daemon=True).start()

  @property
  def active(self) -> bool:
    return not self.closed.is_set() and time.monotonic() < self.expires

  def close(self) -> None:
    with self.destination_lock:
      self.closed.set()

  def _serve(self) -> None:
    with self.server:
      while self.active:
        self.server.handle_request()
    self.closed.set()

  def _handle(self, request, client_address, server):
    request.settimeout(2.0)
    return PassengerHandler(request, client_address, server, self)

  def search(self, address: str) -> dict:
    token = os.environ.get("MAPBOX_ACCESS_TOKEN") or self.settings.get("MapboxAccessToken") or ""
    if not token:
      raise ValueError("KoalaPilot needs a Mapbox token before it can search.")
    self.matches = MapboxClient(token, timeout=5).search_addresses(address)
    self.search_id = secrets.token_urlsafe(12)
    return {"search": self.search_id, "matches": [{"address": m.address, "locality": m.locality} for m in self.matches]}

  def select(self, search_id: str, index: int) -> dict:
    if not self.search_id or search_id != self.search_id or not 0 <= index < len(self.matches):
      raise ValueError("Search again to refresh the address choices.")
    match = self.matches[index]
    with self.destination_lock:
      if not self.active or not self.settings.get_bool("KoalaNavEnabled"):
        raise ValueError("Passenger sharing or KoalaNav has been turned off.")
      write_destination(self.trip, match.coordinate, match.address)
    self.matches = ()
    self.search_id = ""
    return {"destination": match.address}


class PassengerHandler(BaseHTTPRequestHandler):
  def __init__(self, request, client_address, server, navigation: PassengerNavigation):
    self.navigation = navigation
    super().__init__(request, client_address, server)

  def log_message(self, message_format, *args):
    # Request paths and destination entry are private.
    pass

  def _send(self, status: int, body: bytes, content_type: str) -> None:
    self.send_response(status)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    self.send_header("Referrer-Policy", "no-referrer")
    self.send_header("X-Content-Type-Options", "nosniff")
    self.send_header("X-Frame-Options", "DENY")
    self.end_headers()
    self.wfile.write(body)

  def _json(self, status: int, value: dict) -> None:
    self._send(status, json.dumps(value).encode(), "application/json")

  def do_GET(self):
    if self.path == "/" and self.navigation.active:
      self._send(200, self.navigation.page, "text/html; charset=utf-8")
    else:
      self._json(404, {"error": "Passenger page unavailable."})

  def do_POST(self):
    nav = self.navigation
    authorization = self.headers.get("Authorization", "").encode("utf-8")
    if not nav.active or not secrets.compare_digest(authorization, f"Bearer {nav.key}".encode()):
      self._json(401, {"error": "Scan a new passenger QR code in KoalaPilot."})
      return
    if not nav.settings.get_bool("KoalaNavEnabled"):
      self._json(409, {"error": "Enable KoalaNav to set a destination."})
      return
    if self.path not in ("/search", "/destination"):
      self._json(404, {"error": "Passenger action unavailable."})
      return
    try:
      size = int(self.headers.get("Content-Length", "0"))
      if not 0 < size <= MAX_REQUEST_BYTES or self.headers.get_content_type() != "application/json":
        raise ValueError("Invalid passenger request.")
      data = json.loads(self.rfile.read(size))
      if self.path == "/search":
        if not isinstance(data, dict) or not isinstance(data.get("address"), str):
          raise ValueError("Enter a street address.")
        result = nav.search(data["address"])
      else:
        if not isinstance(data, dict) or not isinstance(data.get("search"), str) or type(data.get("index")) is not int:
          raise ValueError("Select an address from the search results.")
        result = nav.select(data["search"], data["index"])
    except ValueError as error:
      self._json(400, {"error": str(error)})
      return
    except MapboxError:
      self._json(502, {"error": "Address search is unavailable. Check KoalaPilot’s internet connection and Mapbox token."})
      return
    self._json(200, result)
