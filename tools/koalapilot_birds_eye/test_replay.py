"""Encode a minimal v1.0 log and verify the actual path in the decoded video."""
import os
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import zstandard

from openpilot.cereal import messaging


def test_software_replay(tmp_path: Path):
  source, output = tmp_path / 'road.zst', tmp_path / 'road.mp4'
  events = []
  for frame in range(3):
    for service in ('selfdriveState', 'carState', 'carControl', 'longitudinalPlan', 'radarState', 'modelV2'):
      msg = messaging.new_message(service, valid=True)
      msg.logMonoTime = 1_000_000_000 + frame * 50_000_000
      if service == 'selfdriveState':
        msg.selfdriveState.enabled = True
        msg.selfdriveState.deprecated.experimentalMode = frame > 0
      elif service == 'carState':
        msg.carState.vEgo = 16.6
      elif service == 'carControl':
        msg.carControl.latActive = True
      elif service == 'longitudinalPlan':
        msg.longitudinalPlan.allowThrottle = True
      elif service == 'radarState':
        msg.radarState.leadOne.present = True
        msg.radarState.leadOne.dRel = 17.
      elif service == 'modelV2':
        xs = np.linspace(0., 100., 33).tolist()
        msg.modelV2.position = {'x': xs, 'y': [0.] * 33}
        msg.modelV2.acceleration.x = [0.3] * 33
        msg.modelV2.laneLines = [{'x': xs, 'y': [y] * 33} for y in (-5.2, -1.75, 1.75, 5.2)]
        msg.modelV2.laneLineProbs = [0.9] * 4
        msg.modelV2.laneLineStds = [0.05] * 4
      events.append(msg.to_bytes())
  source.write_bytes(zstandard.ZstdCompressor().compress(b''.join(events)))
  subprocess.run([sys.executable, '-m', 'tools.koalapilot_birds_eye', str(source), str(output), '--duration', '0.15'],
                 cwd=Path(__file__).resolve().parents[2], env=dict(os.environ, RAYLIB_BACKEND='headless'), check=True, timeout=30)
  video = cv2.VideoCapture(str(output))
  try:
    assert video.get(cv2.CAP_PROP_FPS) == 20
    for _ in range(3):
      ok, pixels = video.read()
      assert ok and pixels.shape == (720, 1280, 3)
      # A black render texture or a missing perspective divide leaves the center strip empty.
      blue, green, red = pixels[300:370, 635:645].mean(axis=(0, 1))
      assert green > 120 and green > max(red, blue)
      assert pixels[450:480, 620:660].mean() > 140  # white roof below the path
    assert not video.read()[0]
  finally:
    video.release()
