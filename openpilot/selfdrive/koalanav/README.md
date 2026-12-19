# KoalaNav

KoalaNav is a separate, default-off navigation planner. It combines live GPS data with a Mapbox route and turn instructions, then publishes a `koalaNavPlan` at 10 Hz. This phase is shadow-only: it observes and reports upcoming maneuvers but is not connected to `controlsd`, `plannerd`, `carControl`, or Koala CAN transmission.

`koalanav_providerd` requests a full GeoJSON route from the Mapbox Directions API when a destination is set. It converts Mapbox maneuver locations, outgoing bearings, road names, and geometry into KoalaNav's dedicated cereal messages. It requests another route only when the destination changes or the GPS position remains more than 80 m off-route for eight seconds.

## Inputs

- `gpsLocationExternal`
- `koalaNavRoute`: a route ID, revision, and ordered latitude/longitude geometry
- `koalaNavInstruction`: the next maneuver, its target point, outgoing road bearing, and navigation-provider distance

The route and instruction carry the same content-derived route ID. GPS accuracy must be 25 m or better, and both the current position and maneuver target must be within 40 m of the supplied route.

## Output

`koalaNavPlan` reports the fused state (`monitoring`, `approach`, `ready`, or a waiting/aborted state), GPS-derived distance to the turn, signed turn angle, route match, and confidence. `controlAllowed` is unconditionally false.

The plan also carries a shadow-only preview of up to 150 m of route geometry in openpilot car coordinates (`forward`, `left`). The on-road UI draws this as a cyan route line, marks the upcoming maneuver when it falls inside the preview, and shows the maneuver distance and road name. These fields are visualization data only and are not subscribed to by `controlsd`, `plannerd`, `carControl`, or the Koala CAN path.

`turn_desire.py` translates the navigation maneuver and incoming/outgoing road bearings into a checked high-level turn intent. It deliberately has no curvature, steering-torque, or actuator fields, keeping KoalaNav independent from normal openpilot driving.

## Navigation speech

The provider prepares two ElevenLabs prompts for each of the next two maneuvers:

- An advance prompt, such as `Turn left ahead onto Main Street.`
- A near-turn prompt, such as `Now turn left onto Main Street.`

KoalaNav generates both prompts with Eleven v4, voice `Eb88RF3BZ65kBflONnAA`, and the `[speedy]` pacing tag. Speech generation runs in background threads and is cached by voice, model, pacing tag, and exact text under the KoalaPilot download cache. `soundd` loads only validated mono, 48 kHz, signed 16-bit WAV files from that cache. Navigation prompts have lower interruption priority than gear, lane-change, takeover, and immediate-warning speech. A network interruption therefore cannot suppress a safety alert, and a previously generated direction from the current speech configuration remains usable offline.

ElevenLabs returns MP3 audio; `ffmpeg` must be installed so the provider can create the WAV format required by `soundd`.

On Ubuntu, install it once with `sudo apt-get install ffmpeg`.

## Configuration

Credentials are never committed or written to logs. The provider reads `MAPBOX_ACCESS_TOKEN` and `ELEVENLABS_API_KEY` from the environment first. It can alternatively read the non-logged `MapboxAccessToken` and `ElevenLabsApiKey` parameters.

To import existing environment credentials into the persistent, non-logged parameters:

```bash
.venv/bin/python - <<'PY'
import os
from openpilot.common.params import Params

p = Params()
for environment_name, param_name in (
  ("MAPBOX_ACCESS_TOKEN", "MapboxAccessToken"),
  ("ELEVENLABS_API_KEY", "ElevenLabsApiKey"),
):
  value = os.environ.get(environment_name)
  if value:
    p.put(param_name, value, block=True)
PY
```

In the fullscreen desktop UI, open **Settings → KoalaNav**, enable KoalaNav, and select **Set destination** while stopped. Enter a street address, select the correct city and state in the results, and choose **Start guidance**. Live guidance waits for GPS and the on-road provider. **End route** clears the trip.

While stopped, open **Settings → KoalaNav → Passenger phone**. Connect the phone and KoalaPilot to the same private Wi-Fi network or hotspot and scan the QR code. The passenger can search for and select a new destination from the phone while the vehicle is moving. To revoke the link, reopen the pairing screen while stopped and choose **Stop sharing**. The link expires after four hours, when the UI exits, or when KoalaNav is turned off. The passenger page uses the local network and does not need a Mapbox token on the phone.

Address search uses the configured Mapbox token. The selected destination from the UI is stored in shared memory for the current KoalaPilot session and cleared at manager startup.

The development CLI also accepts decimal latitude and longitude:

```bash
.venv/bin/python - <<'PY'
from openpilot.common.params import Params

Params().put("KoalaNavDestination", {
  "latitude": 41.8781,
  "longitude": -87.6298,
}, block=True)
PY
```

## Enabling shadow mode

KoalaNav is disabled by default. On a development installation:

```bash
.venv/bin/python -c 'from openpilot.common.params import Params; p = Params(); p.put("KoalaNavMode", "shadow", block=True); p.put_bool("KoalaNavEnabled", True, block=True)'
```

The navigation provider must publish `koalaNavRoute` after `koalanavd` starts, then publish `koalaNavInstruction` at 1 Hz. `navigation_input.py` contains builders defining that provider contract.

With Mapbox configured, `koalanav_providerd` performs those publications automatically. Without a token or destination it stays idle and `koalanavd` remains in a waiting state.

No actuator consumer should be added until replay and simulator acceptance criteria are defined and passed. The eventual actuation interface should consume a separately reviewed trajectory message, not this observational plan directly.
