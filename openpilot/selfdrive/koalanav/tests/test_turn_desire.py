from types import SimpleNamespace

from openpilot.selfdrive.koalanav.planner import Maneuver
from openpilot.selfdrive.koalanav.turn_desire import MAX_TURN_SPEED_MS, TURN_REPULSE_FRAMES, NavigationTurnPulse, derive_turn_desire, navigation_turn


def test_turn_desire_classifies_direction_without_actuation():
  left = derive_turn_desire(Maneuver.LEFT, 0.0, 270.0)
  right = derive_turn_desire(Maneuver.RIGHT, 350.0, 80.0)
  straight = derive_turn_desire(Maneuver.STRAIGHT, 350.0, 10.0)

  assert left.signed_angle_deg == -90.0 and left.direction_consistent
  assert right.signed_angle_deg == 90.0 and right.direction_consistent
  assert straight.signed_angle_deg == 20.0 and straight.direction_consistent


def test_turn_input_requires_consistent_plan_and_driver_intent():
  plan = {"enabled": True, "gpsValid": True, "routeValid": True, "instructionValid": True,
          "routeMatched": True, "state": "ready", "maneuver": "left"}
  car = {"vEgo": 2.0, "steeringPressed": False, "leftBlinker": True, "rightBlinker": False,
         "leftBlindspot": False, "rightBlindspot": False}
  assert navigation_turn(SimpleNamespace(**plan), SimpleNamespace(**car)) == "left"
  for key in ("enabled", "gpsValid", "routeValid", "instructionValid", "routeMatched"):
    assert navigation_turn(SimpleNamespace(**(plan | {key: False})), SimpleNamespace(**car)) is None
  for override in ({"state": "monitoring"}, {"maneuver": "right"}, {"maneuver": "straight"}):
    assert navigation_turn(SimpleNamespace(**(plan | override)), SimpleNamespace(**car)) is None
  for override in ({"steeringPressed": True}, {"leftBlindspot": True}, {"rightBlinker": True}, {"leftBlinker": False},
                   {"vEgo": MAX_TURN_SPEED_MS}, {"vEgo": -1.}):
    assert navigation_turn(SimpleNamespace(**plan), SimpleNamespace(**(car | override))) is None


def test_navigation_pulse_resets_when_the_signal_goes_away():
  pulse = NavigationTurnPulse()
  for _ in range(TURN_REPULSE_FRAMES - 1):
    assert pulse.update("right") == "right"
  assert pulse.update("right") is None
  assert pulse.update("right") == "right"
  assert pulse.update(None) is None
  assert pulse.update("left") == "left"
