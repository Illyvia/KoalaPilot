from __future__ import annotations

import math

from openpilot.selfdrive.koalanav.planner import GpsFix, gps_fix_valid
from openpilot.system.sensord.phone_imu_protocol import LOCATION_SERVICE, MAX_LOCATION_AGE

GPS_SERVICES = ("gpsLocationExternal", LOCATION_SERVICE)


def read_gps(sm, now: float) -> GpsFix | None:
  """Use the first fresh, accurate position shared by both KoalaNav processes."""
  for service in GPS_SERVICES:
    if not (sm.seen[service] and sm.valid[service] and now - sm.recv_time[service] <= MAX_LOCATION_AGE):
      continue
    msg = sm[service]
    phone = service == LOCATION_SERVICE
    timestamp = msg.fixMonoTime if phone else sm.logMonoTime[service]
    if phone and (timestamp == 0 or not -0.030 <= now - timestamp / 1e9 <= MAX_LOCATION_AGE):
      continue
    if not math.isfinite(msg.speed):
      continue
    speed = max(0., msg.speed)
    bearing_valid = 0 <= msg.bearingDeg <= 360 and (not phone or speed > 1.0)
    fix = GpsFix(msg.latitude, msg.longitude, speed, msg.bearingDeg % 360 if bearing_valid else 0.,
                 msg.horizontalAccuracy, phone or bool(msg.hasFix or msg.flags), timestamp, bearing_valid)
    if gps_fix_valid(fix):
      return fix
  return None
