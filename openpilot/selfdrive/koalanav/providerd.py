from __future__ import annotations

import os
import time

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.koalanav.destination import read_destination, trip_params
from openpilot.selfdrive.koalanav.gps import GPS_SERVICES, read_gps
from openpilot.selfdrive.koalanav.mapbox import MapboxClient, MapboxError
from openpilot.selfdrive.koalanav.navigation_input import instruction_message, route_message
from openpilot.selfdrive.koalanav.planner import Coordinate, Maneuver, NavInstruction, haversine_distance
from openpilot.selfdrive.koalanav.session import NavigationSession
from openpilot.selfdrive.koalanav.voice import ElevenLabsSpeechCache, VoiceAnnouncementScheduler, direction_prompts, turn_signal_prompt


ROUTE_REPUBLISH_S = 5.0
ROUTE_RETRY_S = 30.0
OFF_ROUTE_DISTANCE_M = 80.0
OFF_ROUTE_TIME_S = 8.0


def _secret(params: Params, environment_name: str, param_name: str) -> str:
  return os.environ.get(environment_name) or params.get(param_name) or ""


def _prepare_upcoming_speech(speech: ElevenLabsSpeechCache, session: NavigationSession) -> None:
  for step in session.route.steps[session.step_index:session.step_index + 2]:
    for prompt in direction_prompts(step.maneuver, step.road_name, step.provider_instruction):
      speech.prepare(prompt)
    if signal := turn_signal_prompt(step.maneuver, step.road_name):
      speech.prepare(signal)


def _publish_voice(params: Params, scheduler: VoiceAnnouncementScheduler,
                   speech: ElevenLabsSpeechCache, cue) -> bool:
  cache_key = speech.ready_cache_key(cue.text)
  if cache_key is None:
    return False
  params.put("KoalaNavVoicePrompt", {
    "id": time.monotonic_ns(),
    "cacheKey": cache_key,
    "text": cue.text,
    "phase": cue.phase,
    "priority": cue.priority,
  })
  scheduler.mark_announced(cue)
  return True


def main() -> None:
  params = Params()
  trip = trip_params()
  mapbox_token = _secret(params, "MAPBOX_ACCESS_TOKEN", "MapboxAccessToken")
  elevenlabs_key = _secret(params, "ELEVENLABS_API_KEY", "ElevenLabsApiKey")
  mapbox = MapboxClient(mapbox_token) if mapbox_token else None
  speech = ElevenLabsSpeechCache(elevenlabs_key)
  scheduler = VoiceAnnouncementScheduler()
  sm = messaging.SubMaster([*GPS_SERVICES, "carState"])
  pm = messaging.PubMaster(["koalaNavRoute", "koalaNavInstruction"])
  rk = Ratekeeper(10, print_delay_threshold=None)

  session: NavigationSession | None = None
  active_destination: Coordinate | None = None
  next_route_attempt = 0.0
  last_route_publish = 0.0
  last_instruction_publish = 0.0
  off_route_since: float | None = None
  revision = 0

  if mapbox is None:
    cloudlog.warning("KoalaNav Mapbox provider is waiting for MAPBOX_ACCESS_TOKEN or MapboxAccessToken")
  if not speech.enabled:
    cloudlog.warning("KoalaNav voice is waiting for ELEVENLABS_API_KEY or ElevenLabsApiKey")

  while True:
    sm.update(100)
    now = time.monotonic()
    gps = read_gps(sm, now)
    selected = read_destination(trip, params)
    destination = selected[0] if selected is not None else None

    if destination != active_destination:
      active_destination = destination
      session = None
      scheduler = VoiceAnnouncementScheduler()
      next_route_attempt = 0.0
      off_route_since = None
      params.remove("KoalaNavVoicePrompt")
      pm.send("koalaNavInstruction", messaging.new_message("koalaNavInstruction", valid=False))

    if gps is not None and destination is not None and session is None and mapbox is not None and now >= next_route_attempt:
      position = Coordinate(gps.latitude, gps.longitude)
      bearing = gps.bearing_deg if gps.bearing_valid and gps.speed > 1.0 else None
      try:
        route = mapbox.route(position, destination, bearing)
        latest = read_destination(trip, params)
        if latest is None or latest[0] != destination:
          continue
        session = NavigationSession(route)
        revision += 1
        last_route_publish = 0.0
        cloudlog.info(f"KoalaNav loaded route {route.route_id[:12]} with {len(route.steps)} maneuvers")
      except MapboxError as error:
        cloudlog.warning(f"KoalaNav route request failed: {error}")
        next_route_attempt = now + ROUTE_RETRY_S

    if session is not None and gps is not None:
      position = Coordinate(gps.latitude, gps.longitude)
      speed = gps.speed
      step = session.update(position)
      if session.route_offset(position) > OFF_ROUTE_DISTANCE_M:
        off_route_since = off_route_since or now
        if now - off_route_since >= OFF_ROUTE_TIME_S:
          session = None
          scheduler = VoiceAnnouncementScheduler()
          next_route_attempt = now
          off_route_since = None
      else:
        off_route_since = None

      if session is not None:
        if now - last_route_publish >= ROUTE_REPUBLISH_S:
          pm.send("koalaNavRoute", route_message(session.route.route_id, revision, session.route.coordinates))
          last_route_publish = now

        if step is not None:
          distance = haversine_distance(position, step.target)
          if now - last_instruction_publish >= 1.0:
            instruction = NavInstruction(True, session.route.route_id, step.maneuver, distance, step.target,
                                         step.target_bearing_deg, time.monotonic_ns(), step.road_name)
            pm.send("koalaNavInstruction", instruction_message(instruction))
            last_instruction_publish = now
          _prepare_upcoming_speech(speech, session)
          matching_signal = None
          if sm.all_checks(["carState"]):
            car_state = sm["carState"]
            if step.maneuver == Maneuver.LEFT:
              matching_signal = car_state.leftBlinker
            elif step.maneuver == Maneuver.RIGHT:
              matching_signal = car_state.rightBlinker
          cue = scheduler.candidate(step.step_id, step.maneuver, step.road_name, distance, speed,
                                    step.provider_instruction, matching_signal=matching_signal)
          if cue is not None:
            _publish_voice(params, scheduler, speech, cue)

    rk.keep_time()


if __name__ == "__main__":
  main()
