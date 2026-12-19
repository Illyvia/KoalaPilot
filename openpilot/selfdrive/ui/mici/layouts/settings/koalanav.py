from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import os

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.qrcode import make_texture
from openpilot.selfdrive.koalanav.destination import DESTINATION_KEY, read_destination, trip_params, write_destination
from openpilot.selfdrive.koalanav.mapbox import AddressMatch, MapboxClient, MapboxError
from openpilot.selfdrive.koalanav.passenger import PassengerNavigation, passenger_address
from openpilot.selfdrive.ui.mici.widgets.button import BigButton, BigParamControl
from openpilot.selfdrive.ui.mici.widgets.dialog import BigInputDialog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import Label, UnifiedLabel
from openpilot.system.ui.widgets.nav_widget import NavWidget
from openpilot.system.ui.widgets.scroller import NavScroller


def _can_edit_route() -> bool:
  return not ui_state.started or ui_state.sm["carState"].standstill


class DestinationInput(BigInputDialog):
  def __init__(self, on_search: Callable[[str], None], text: str = ""):
    super().__init__("Type a place name or address", default_text=text, minimum_length=3, confirm_callback=on_search,
                     auto_return_to_letters=" ")
    self._repeat_at = 0.0

  def _update_state(self):
    super()._update_state()
    if self.is_dismissing:
      return
    if not self.enabled:
      return

    text = self._keyboard.text()
    while key := rl.get_char_pressed():
      char = chr(key)
      if char.isprintable():
        text += char
    if rl.is_key_pressed(rl.KeyboardKey.KEY_BACKSPACE):
      self._repeat_at = rl.get_time() + 0.5
      text = text[:-1]
    elif rl.is_key_down(rl.KeyboardKey.KEY_BACKSPACE) and rl.get_time() >= self._repeat_at:
      self._repeat_at = rl.get_time() + 1 / self.BACKSPACE_RATE
      text = text[:-1]
    self._keyboard.set_text(text[:256])

    if len(text.strip()) >= 3 and rl.is_key_pressed(rl.KeyboardKey.KEY_ENTER):
      self._confirm_callback()


class DestinationRow(Button):
  def __init__(self, match: AddressMatch, on_select: Callable[[], None]):
    super().__init__("", on_select)
    alignment = TextAlignment.LEFT
    self.selected = False
    self._address = Label(match.address, 24, FontWeight.SEMI_BOLD, alignment, elide_right=True)
    self._locality = Label(match.locality, 17, FontWeight.ROMAN, alignment,
                           text_color=rl.Color(181, 181, 186, 255), elide_right=True)
    self._has_locality = bool(match.locality)

  def _render(self, _):
    rect = self.rect
    if self.selected or self.is_pressed:
      rl.draw_rectangle_rounded(rect, 0.35, 10, rl.Color(44, 44, 46, 255))

    x, center_y = rect.x + 20, rect.y + rect.height / 2
    radio = rl.Vector2(x, center_y)
    rl.draw_circle_v(radio, 9, rl.WHITE if self.selected else rl.Color(154, 154, 160, 255))
    rl.draw_circle_v(radio, 7, rl.Color(44, 44, 46, 255) if self.selected or self.is_pressed else rl.BLACK)
    if self.selected:
      rl.draw_circle_v(radio, 5, rl.WHITE)

    text_x, text_width = rect.x + 44, rect.width - 58
    address_y = center_y - (24 if self._has_locality else 14)
    self._address.render(rl.Rectangle(text_x, address_y, text_width, 28))
    if self._has_locality:
      self._locality.render(rl.Rectangle(text_x, center_y + 5, text_width, 20))


class DestinationResults(NavWidget):
  def __init__(self, address: str, token: str, on_start: Callable[[AddressMatch], bool], on_retry: Callable[[str], None]):
    super().__init__()
    self._on_start = on_start
    self._selected: AddressMatch | None = None
    self._search: Future[tuple[AddressMatch, ...]] | None = None
    self._title = UnifiedLabel("Choose a destination", 34, font_weight=FontWeight.BOLD, text_color=rl.WHITE)
    self._status = UnifiedLabel(f"Searching for {address}", 22, text_color=rl.Color(203, 208, 218, 255), wrap_text=False)
    self._matches: list[tuple[DestinationRow, AddressMatch]] = []
    self._retry = Button("Edit search", lambda: self.dismiss(lambda: on_retry(address)), font_size=21,
                         button_style=ButtonStyle.TRANSPARENT_WHITE_TEXT)
    self._start = Button("Start guidance", self._start_guidance, font_size=23, button_style=ButtonStyle.PRIMARY)
    self._retry.set_enabled(lambda: self.enabled and not self.is_dismissing)
    self._start.set_enabled(lambda: self.enabled and not self.is_dismissing and self._selected is not None)

    if token:
      client = MapboxClient(token, timeout=10)
      executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="koalanav-address")
      self._search = executor.submit(client.search_destinations, address)
      executor.shutdown(wait=False)
    else:
      self._status.set_text("Configure a Mapbox token to search for a destination.")

  def _update_state(self):
    super()._update_state()
    if self._search is None or not self._search.done():
      return

    search, self._search = self._search, None
    try:
      matches = search.result()
    except MapboxError:
      self._status.set_text("Destination search is unavailable. Check the internet connection and Mapbox token.")
      return
    except ValueError as error:
      self._status.set_text(str(error))
      return

    self._status.set_text("" if matches else "No matching destination. Try adding the city or ZIP code.")
    for match in matches:
      button = DestinationRow(match, lambda match=match: self._select(match))
      button.set_enabled(lambda: self.enabled and not self.is_dismissing)
      self._matches.append((button, match))

  def _select(self, selected: AddressMatch):
    self._selected = selected
    for button, match in self._matches:
      button.selected = match == selected

  def _start_guidance(self):
    if self._selected is not None and self._on_start(self._selected):
      self.dismiss()
    else:
      self._status.set_text("Enable KoalaNav to start guidance.")

  def _render(self, rect):
    width = min(740, rect.width - 72)
    x = rect.x + (rect.width - width) / 2
    self._title.render(rl.Rectangle(x, rect.y + 46, width, 48))
    self._status.render(rl.Rectangle(x, rect.y + 94, width, 27))
    row_y = rect.y + 124
    row_height = min(68, (rect.height - 208) / 3)
    for index, (button, _) in enumerate(self._matches):
      y = row_y + index * row_height
      if index:
        rl.draw_line_ex(rl.Vector2(x + 44, y), rl.Vector2(x + width - 14, y), 1, rl.Color(53, 53, 55, 255))
      button.render(rl.Rectangle(x, y + 1, width, row_height - 2))
    action_y = min(row_y + len(self._matches) * row_height + 25, rect.y + rect.height - 71)
    self._retry.render(rl.Rectangle(x, action_y, 164, 52))
    self._start.render(rl.Rectangle(x + width - 220, action_y, 220, 52))


class PassengerPairing(NavWidget):
  def __init__(self, navigation: PassengerNavigation):
    super().__init__()
    self._navigation = navigation
    self._qr = make_texture(navigation.url)
    self._title = UnifiedLabel("Pair a passenger phone", 34, font_weight=FontWeight.BOLD)
    self._help = UnifiedLabel("On the same Wi-Fi or hotspot, scan this code with the passenger’s phone.", 22)
    self._stop = Button("Stop sharing", self._stop_sharing, font_size=22)

  def _stop_sharing(self):
    if _can_edit_route():
      self._navigation.close()
      self.dismiss()

  def _update_state(self):
    super()._update_state()
    if not self.is_dismissing and (not _can_edit_route() or not self._navigation.active):
      self.dismiss()

  def _render(self, rect):
    size = min(250, rect.height - 90, rect.width * .35)
    x, y = rect.x + 34, rect.y + (rect.height - size) / 2
    rl.draw_texture_ex(self._qr, rl.Vector2(x, y), 0, size / self._qr.height, rl.WHITE)
    text_x = x + size + 28
    width = rect.x + rect.width - text_x - 26
    self._title.render(rl.Rectangle(text_x, y + 4, width, 45))
    self._help.render(rl.Rectangle(text_x, y + 55, width, 85))
    self._stop.render(rl.Rectangle(text_x, y + size - 56, min(width, 208), 52))

  def __del__(self):
    if getattr(self, "_qr", None):
      rl.unload_texture(self._qr)


class KoalaNavSettings(NavScroller):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._trip = trip_params()
    self._toggle = BigParamControl("enable\nKoalaNav", "KoalaNavEnabled", toggle_callback=self._on_toggle)
    self._set_destination = BigButton("set destination", "Enter a place or address")
    self._set_destination.set_click_callback(self._open_destination)
    self._set_destination.set_enabled(lambda: self._toggle._checked)
    self._passenger_navigation: PassengerNavigation | None = None
    self._passenger = BigButton("passenger phone", "Pair while stopped")
    self._passenger.set_click_callback(self._pair_passenger)
    self._passenger.set_enabled(lambda: self._toggle._checked and _can_edit_route())
    self._end = BigButton("end route")
    self._end.set_click_callback(self._end_route)
    self._end.set_enabled(_can_edit_route)
    self._scroller.add_widgets([self._toggle, self._set_destination, self._passenger, self._end])
    self._refresh_destination()

  def show_event(self):
    super().show_event()
    self._toggle.refresh()
    self._refresh_destination()

  def _update_state(self):
    super()._update_state()
    if not self._end.is_visible:
      return
    sm = ui_state.sm
    if not self._toggle._checked:
      status = "KoalaNav is off"
    elif not ui_state.started:
      status = "Ready when you start"
    elif sm.all_checks(["koalaNavPlan"]):
      plan = sm["koalaNavPlan"]
      status = {
        "waitingForGps": "Waiting for GPS",
        "waitingForRoute": "Finding route",
        "waitingForInstruction": "Waiting for next turn",
        "complete": "Arrived",
        "aborted": "Matching to route",
      }.get(str(plan.state), "Guidance active")
    else:
      status = "Waiting for GPS"
    if status != self._end.value:
      self._end.set_value(status)

  def _on_toggle(self, enabled: bool):
    if not enabled:
      self._params.remove("KoalaNavVoicePrompt")
      if self._passenger_navigation is not None:
        self._passenger_navigation.close()
    self._refresh_destination()

  def _pair_passenger(self):
    if not self._params.get_bool("KoalaNavEnabled") or not _can_edit_route():
      return
    try:
      if self._passenger_navigation is None or not self._passenger_navigation.active:
        self._passenger_navigation = PassengerNavigation(passenger_address(), self._params, self._trip)
    except OSError:
      self._passenger.set_value("Connect to private Wi-Fi or a hotspot, then try again")
      return
    self._passenger.set_value("Pair while stopped")
    gui_app.push_widget(PassengerPairing(self._passenger_navigation))

  def _refresh_destination(self):
    destination = read_destination(self._trip, self._params)
    self._end.set_visible(destination is not None)
    if destination is None:
      self._set_destination.set_value("Enter a place or address")
      return
    point, label = destination
    self._set_destination.set_value(label or f"{point.latitude:.4f}, {point.longitude:.4f}")

  def _open_destination(self, address: str = ""):
    if self._toggle._checked:
      gui_app.push_widget(DestinationInput(self._search_address, address))

  def _search_address(self, address: str):
    if self._toggle._checked:
      token = os.environ.get("MAPBOX_ACCESS_TOKEN") or self._params.get("MapboxAccessToken") or ""
      gui_app.push_widget(DestinationResults(address.strip(), token, self._start_route, self._open_destination))

  def _start_route(self, match: AddressMatch) -> bool:
    if not self._params.get_bool("KoalaNavEnabled"):
      return False
    write_destination(self._trip, match.coordinate, match.address)
    self._refresh_destination()
    return True

  def _end_route(self):
    if _can_edit_route():
      self._params.remove(DESTINATION_KEY)
      self._trip.remove(DESTINATION_KEY)
      self._params.remove("KoalaNavVoicePrompt")
      self._refresh_destination()
