from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from openpilot.cereal import log
from openpilot.selfdrive.koalanav.gps import GPS_SERVICES, read_gps
from openpilot.selfdrive.koalanav.planner import Coordinate, GpsFix, KoalaNavPlanner, Maneuver, NavInstruction, NavRoute
from openpilot.system.sensord.phone_imu_protocol import LOCATION_SERVICE, MotionReceiver, open_packet, seal_packet
from openpilot.system.sensord.phoneimud import PhoneImuPublisher, parse_rotation


def new_message(service, *, valid):
  event = log.Event.new_message(valid=valid)
  event.init(service)
  return event


class PhoneLocationTest(TestCase):
  def test_authenticated_fix_reaches_navigation_and_expires(self):
    address = ("127.0.0.1", 8766)
    key = bytes(range(32))
    session = str(uuid4())
    clock = Mock(return_value=1_000_000_000_000)
    sock = Mock()
    receiver = MotionReceiver(sock, key, clock)
    pub = Mock()
    publisher = PhoneImuPublisher(receiver, parse_rotation([[0, 1, 0], [1, 0, 0], [0, 0, -1]]), pub, new_message)

    def step(body, now, source=address, secret=key):
      clock.return_value = round(now * 1e9)
      sock.recvfrom.return_value = (seal_packet({"version": 2, "session": session, **body}, secret), source)
      with patch("time.monotonic", return_value=now):
        publisher.step(publish_imu=False)

    step({"type": "sample", "sensor": "accelerometer", "sequence": 0, "timestamp": 100.0,
          "x": 0, "y": 0, "z": -1}, 1000.0)
    probe = open_packet(sock.sendto.call_args.args[0], key)
    self.assertTrue(probe["acceptsLocation"])
    step({"type": "clockReply", "challenge": probe["challenge"], "phoneReceived": 100.003,
          "phoneSent": 100.004}, 1000.008)
    fix = {"latitude": 41.9, "longitude": -88.3, "horizontalAccuracy": 5.5,
           "unixTimestampMillis": 1_760_000_000_000, "timestamp": 100.012}
    location_packet = {"type": "location", "fix": fix}
    step(location_packet, 1000.019, source=(address[0], 99))
    step(location_packet, 1000.019, secret=bytes(reversed(key)))
    self.assertIsNone(receiver.current_location(1000.019))
    step(location_packet, 1000.020)
    self.assertEqual(receiver.rejected, 1)

    location_events = [call.args[1] for call in pub.send.call_args_list if call.args[0] == LOCATION_SERVICE]
    self.assertEqual(len(location_events), 1)
    event = location_events[0]
    self.assertTrue(event.valid)
    self.assertEqual(event.koalaPhoneLocation.unixTimestampMillis, fix["unixTimestampMillis"])
    self.assertEqual(event.koalaPhoneLocation.speed, -1)
    self.assertEqual(event.koalaPhoneLocation.bearingDeg, -1)

    class Subscriber(SimpleNamespace):
      def __getitem__(self, service):
        return self.messages[service]

    sm = Subscriber(seen=dict.fromkeys(GPS_SERVICES, True),
                    valid={"gpsLocationExternal": False, LOCATION_SERVICE: True},
                    recv_time=dict.fromkeys(GPS_SERVICES, 1000.020),
                    messages={LOCATION_SERVICE: event.koalaPhoneLocation})
    nav_fix = read_gps(sm, 1000.021)
    self.assertIsNotNone(nav_fix)
    self.assertAlmostEqual(nav_fix.latitude, fix["latitude"])
    self.assertFalse(nav_fix.bearing_valid)
    self.assertEqual(nav_fix.speed, 0.0)

    # A freshly delivered message cannot make an expired capture usable.
    sm.recv_time[LOCATION_SERVICE] = 1002.54
    self.assertIsNone(read_gps(sm, 1002.54))
    sock.recvfrom.side_effect = TimeoutError
    with patch("time.monotonic", return_value=1002.54):
      publisher.step(publish_imu=False)
    service, event = pub.send.call_args.args
    self.assertEqual(service, LOCATION_SERVICE)
    self.assertFalse(event.valid)

  def test_guidance_can_use_a_position_before_course_is_available(self):
    position = Coordinate(41.9, -88.3)
    target = Coordinate(41.9002, -88.3)
    route = NavRoute("route-id", 1, (position, target))
    instruction = NavInstruction(True, "route-id", Maneuver.RIGHT, 22., target, 90.)
    fix = GpsFix(position.latitude, position.longitude, 0., 0., 4., True, bearing_valid=False)
    plan = KoalaNavPlanner().update(True, "shadow", fix, route, instruction)
    self.assertTrue(plan.gps_valid)
    self.assertTrue(plan.route_matched)
    self.assertEqual(plan.maneuver, Maneuver.RIGHT)
    self.assertEqual(plan.shadow_path, ())
    self.assertFalse(plan.control_allowed)
    self.assertEqual(KoalaNavPlanner().update(True, "shadow", replace(fix, horizontal_accuracy=10_000.),
                                             route, instruction).state.value, "waitingForGps")
