"""Render a KoalaPilot rlog using StarPilot's bird's-eye view."""

import argparse
import math
from pathlib import Path
import subprocess
import sys

import zstandard

from .birds_eye_renderer import BirdsEyeRenderer
from .raylib_compat import ReplayText, native, rl

REPO = Path(__file__).resolve().parents[2]
WIDTH, HEIGHT, FPS = 1280, 720, 20
TOPICS = {"modelV2", "radarState", "carParams", "carState", "carControl", "selfdriveState", "longitudinalPlan"}


def read_log(path):
  sys.path.insert(0, str(REPO / "opendbc_repo"))
  from openpilot.cereal import log

  with path.open("rb") as src, zstandard.ZstdDecompressor().stream_reader(src) as stream:
    raw = stream.read()
  events = []
  for event in log.Event.read_multiple_bytes(raw):
    try:
      topic = event.which()
    except RuntimeError:
      continue
    if topic in TOPICS and event.valid:
      events.append((event.logMonoTime, topic, event))
  return sorted(events, key=lambda item: item[0])


def show_labels(text, car, lateral, seconds):
  ink = rl.Color(243, 245, 248, 255)
  muted = rl.Color(160, 173, 190, 255)
  text.draw("KOALAPILOT", 23, 32, 30, ink)
  text.draw("BIRD'S-EYE REPLAY", 15, 32, 62, muted)
  if car is not None:
    text.draw(str(round(max(0.0, car.vEgo) * 2.236936)), 48, 32, 95, ink)
    text.draw("MPH", 16, 34, 151, muted)
  if lateral is not None:
    status = "LATERAL ACTIVE" if lateral else "LATERAL INACTIVE"
    color = rl.Color(97, 227, 137, 255) if lateral else muted
    text.draw(status, 17, 32, HEIGHT - 62, color)
  label = f"SEGMENT {seconds:05.2f}s"
  width, _ = text.measure(label, 15)
  text.draw(label, 15, WIDTH - width - 31, HEIGHT - 62, muted)


def render(events, start, duration, output):
  model_times = [timestamp for timestamp, kind, _ in events if kind == "modelV2"]
  if len(model_times) < 2:
    raise ValueError("The log has no recorded model frames.")
  origin = model_times[0]
  begin = origin + round(start * 1e9)
  end = begin + round(duration * 1e9)
  if end > model_times[-1] + 50_000_000:
    raise ValueError(f"Clip exceeds the log's {(model_times[-1] - origin) / 1e9:.2f} seconds of model data.")
  if output.exists():
    raise FileExistsError(output)

  rl.set_trace_log_level(rl.TraceLogLevel.LOG_WARNING)
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  # The software backend renders directly into a top-down RGBA screen buffer.
  rl.init_window(WIDTH, HEIGHT, "KoalaPilot offline replay")
  font_path = REPO / "openpilot" / "selfdrive" / "assets" / "fonts" / "Inter-SemiBold.ttf"
  font = rl.load_font_ex(str(font_path), 64, None, 0)
  text = ReplayText(font)
  renderer = BirdsEyeRenderer(text=text)
  renderer.panel = False
  renderer.metric = False
  current = 0
  renderer.clock = lambda: current / 1e9
  view = rl.Rectangle(0, 0, WIDTH, HEIGHT)
  ffmpeg = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", "-f", "rawvideo", "-pixel_format", "rgba",
            "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0", "-an",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output)]
  written = model_count = 0
  cursor = 0
  latest = {}
  # Start a second early to settle the upstream renderer's road and lead smoothing.
  first = max(origin, begin - 1_000_000_000)
  step = 1_000_000_000 // FPS
  first = begin - ((begin - first) // step) * step
  try:
    with subprocess.Popen(ffmpeg, stdin=subprocess.PIPE) as encoder:
      try:
        for current in range(first, end, step):
          updated_radar = False
          updated_model = False
          while cursor < len(events) and events[cursor][0] <= current:
            timestamp, kind, event = events[cursor]
            latest[kind] = getattr(event, kind)
            if kind == "modelV2":
              renderer.ingest(model=latest[kind], radar_state=latest.get("radarState"))
              model_count += int(timestamp >= begin)
              updated_model = True
            elif kind == "radarState":
              updated_radar = True
            cursor += 1
          state = latest.get("selfdriveState")
          control = latest.get("carControl")
          car = latest.get("carState")
          lateral = bool(control.latActive) if control is not None else None
          params = latest.get("carParams")
          plan = latest.get("longitudinalPlan")
          allow_throttle = bool(plan.allowThrottle) if plan is not None else None
          if params is not None and not params.openpilotLongitudinalControl:
            allow_throttle = True
          radar = latest.get("radarState") if updated_radar and not updated_model else None
          renderer.ingest(radar_state=radar, car_state=car, engaged=bool(state.enabled) if state is not None else lateral,
                          experimental=bool(state.deprecated.experimentalMode) if state is not None else False,
                          allow_throttle=allow_throttle, lat_active=lateral)
          if current < begin:
            continue
          rl.begin_drawing()
          try:
            rl.clear_background(rl.BLACK)
            renderer.draw(view)
            show_labels(text, car, lateral, (current - origin) / 1e9)
            image = rl.load_image_from_screen()
            try:
              if (image.width, image.height, image.format) != (WIDTH, HEIGHT, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8):
                raise RuntimeError("Unexpected replay framebuffer dimensions or format")
              encoder.stdin.write(native.ffi.buffer(image.data, WIDTH * HEIGHT * 4))
            finally:
              rl.unload_image(image)
          finally:
            rl.end_drawing()
          written += 1
      finally:
        encoder.stdin.close()
      if encoder.wait():
        raise RuntimeError("FFmpeg could not encode the replay.")
  finally:
    rl.unload_font(font)
    rl.close_window()
  print(f"Rendered {written} frames from {model_count} recorded model messages to {output}")


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("log", type=Path, help="KoalaPilot rlog.zst")
  parser.add_argument("output", type=Path, help="destination MP4")
  parser.add_argument("--start", type=float, default=0, help="seconds from the segment's first model frame")
  parser.add_argument("--duration", type=float, default=15, help="clip length in seconds")
  args = parser.parse_args()
  if not math.isfinite(args.start) or not math.isfinite(args.duration) or args.start < 0 or args.duration <= 0:
    parser.error("start and duration must be finite, with nonnegative start and positive duration")
  render(read_log(args.log), args.start, args.duration, args.output)


if __name__ == "__main__":
  main()
