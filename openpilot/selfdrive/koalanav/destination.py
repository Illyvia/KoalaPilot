from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.selfdrive.koalanav.planner import Coordinate, valid_coordinate


DESTINATION_KEY = "KoalaNavDestination"


def trip_params() -> Params:
  return Params(str(Path(Paths.shm_path()) / "koalanav"))


def write_destination(trip: Params, point: Coordinate, label: str) -> None:
  trip.put(DESTINATION_KEY, {"latitude": point.latitude, "longitude": point.longitude, "label": label}, block=True)


def read_destination(trip: Params, settings: Params) -> tuple[Coordinate, str] | None:
  for params in (trip, settings):
    value = params.get(DESTINATION_KEY)
    if not isinstance(value, dict):
      continue
    try:
      point = Coordinate(float(value["latitude"]), float(value["longitude"]))
    except (KeyError, TypeError, ValueError):
      continue
    if valid_coordinate(point):
      return point, str(value.get("label") or "")
  return None
