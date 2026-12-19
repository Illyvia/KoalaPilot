from http.client import HTTPConnection
import json
from unittest.mock import Mock
from urllib.parse import urlsplit

from openpilot.selfdrive.koalanav.destination import DESTINATION_KEY, read_destination
from openpilot.selfdrive.koalanav.mapbox import AddressMatch, MapboxError
from openpilot.selfdrive.koalanav.passenger import PassengerNavigation
from openpilot.selfdrive.koalanav.planner import Coordinate


def test_passenger_can_search_and_replace_an_active_destination(mocker, monkeypatch):
  monkeypatch.delenv("MAPBOX_ACCESS_TOKEN", raising=False)
  settings = Mock()
  settings.get_bool.return_value = True
  settings.get.side_effect = {"MapboxAccessToken": "mapbox-test-key"}.get
  values = {DESTINATION_KEY: {"latitude": 41.9, "longitude": -88.3, "label": "Previous address"}}
  trip = Mock()
  trip.get.side_effect = values.get
  trip.put.side_effect = lambda key, value, **kwargs: values.__setitem__(key, value)
  address = AddressMatch("100 Main Street", "Geneva, IL", Coordinate(41.89, -88.31))
  client = mocker.patch("openpilot.selfdrive.koalanav.passenger.MapboxClient")
  client.return_value.search_addresses.return_value = (address,)

  navigation = PassengerNavigation("127.0.0.1", settings, trip)
  link = urlsplit(navigation.url)
  assert len(link.fragment) >= 32
  try:
    assert link.hostname == "127.0.0.1"
    with_response = HTTPConnection(link.hostname, link.port, timeout=3)
    try:
      with_response.request("GET", "/")
      page = with_response.getresponse()
      assert page.status == 200
      assert page.headers["Cache-Control"] == "no-store"
      body = page.read()
      assert b"Street address" in body and link.fragment.encode() not in body

      def post(path, data, key=link.fragment):
        with_response.request("POST", path, json.dumps(data), {
          "Content-Type": "application/json", "Authorization": f"Bearer {key}",
        })
        response = with_response.getresponse()
        return response.status, json.loads(response.read())

      assert post("/search", {"address": "100 Main Street"}, key="wrong")[0] == 401
      client.assert_not_called()
      previous = read_destination(trip, settings)
      assert previous is not None and previous[1] == "Previous address"

      status, results = post("/search", {"address": "100 Main Street"})
      assert status == 200 and results["matches"] == [{"address": address.address, "locality": address.locality}]
      client.assert_called_once_with("mapbox-test-key", timeout=5)
      assert post("/destination", {"search": results["search"], "index": True})[0] == 400
      assert post("/destination", {"search": "unrecognized", "index": 0})[0] == 400
      trip.put.assert_not_called()

      assert post("/destination", {"search": results["search"], "index": 0}) == (200, {"destination": address.address})
      assert read_destination(trip, settings) == (address.coordinate, address.address)
      assert post("/destination", {"search": results["search"], "index": 0})[0] == 400
      trip.put.assert_called_once()

      client.return_value.search_addresses.side_effect = MapboxError("Mapbox backend failure details")
      status, result = post("/search", {"address": "100 Main Street"})
      assert status == 502 and "backend failure details" not in result["error"]

      settings.get_bool.return_value = False
      assert post("/search", {"address": "100 Main Street"})[0] == 409
    finally:
      with_response.close()
  finally:
    navigation.close()
