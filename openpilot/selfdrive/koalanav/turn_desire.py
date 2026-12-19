from __future__ import annotations

from dataclasses import dataclass

from openpilot.selfdrive.koalanav.planner import Maneuver, signed_bearing_delta


MAX_TURN_SPEED_MS = 19.0 * 0.44704
TURN_REPULSE_FRAMES = 98


@dataclass(frozen=True)
class TurnDesire:
  """Navigation intent only; this contains no curvature, torque, or actuator request."""

  maneuver: Maneuver
  signed_angle_deg: float
  direction_consistent: bool


def derive_turn_desire(maneuver: Maneuver, current_bearing_deg: float,
                       outgoing_bearing_deg: float) -> TurnDesire:
  angle = signed_bearing_delta(outgoing_bearing_deg, current_bearing_deg)
  if maneuver == Maneuver.LEFT:
    consistent = angle < -10.0
  elif maneuver == Maneuver.RIGHT:
    consistent = angle > 10.0
  elif maneuver == Maneuver.STRAIGHT:
    consistent = abs(angle) <= 35.0
  elif maneuver == Maneuver.U_TURN:
    consistent = abs(angle) >= 120.0
  else:
    consistent = False
  return TurnDesire(maneuver, angle, consistent)


def navigation_turn(plan, car_state) -> str | None:
  if not (plan.enabled and plan.gpsValid and plan.routeValid and plan.instructionValid and plan.routeMatched):
    return None
  if str(plan.state) not in ("approach", "ready") or not 0 <= car_state.vEgo < MAX_TURN_SPEED_MS:
    return None
  if car_state.steeringPressed or car_state.leftBlinker == car_state.rightBlinker:
    return None

  direction = "left" if car_state.leftBlinker else "right"
  blindspot = car_state.leftBlindspot if direction == "left" else car_state.rightBlindspot
  return direction if not blindspot and str(plan.maneuver) == direction else None


class NavigationTurnPulse:
  """Re-arm modeld's rising-edge input periodically, as in sunnypilot's DesireHelper."""

  def __init__(self):
    self.direction = None
    self.frames = 0

  def update(self, direction: str | None) -> str | None:
    if direction != self.direction:
      self.frames = 0
      self.direction = direction
    if direction is None:
      return None
    self.frames += 1
    return direction if self.frames % TURN_REPULSE_FRAMES else None
