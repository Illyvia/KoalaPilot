"""Exercise the desktop camera contract without opening a video device."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2 as cv
import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.common.hardware import PC
from openpilot.common.transformations.camera import get_device_camera_config, get_webcam_calibration
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
from openpilot.system.camerad.webcam.camera import Camera


@unittest.skipUnless(PC, "desktop webcam")
class TestKoalaWebcam(unittest.TestCase):
  def setUp(self):
    profile = Path(BASEDIR) / ".koalapilot-local" / "c920x-720p.json"
    self.enterContext(patch.dict(os.environ, {"USE_WEBCAM": "1", "ROAD_CAM_CALIBRATION": str(profile), "ROAD_CAM_ROTATE_180": "1"}))
    os.environ.pop("WIDE_CAM", None)

  def test_rotated_intrinsics_and_packed_frame(self):
    normal = get_webcam_calibration()
    cameras = get_device_camera_config("pc", "unknown")
    self.assertEqual(normal.size, (1280, 720))
    np.testing.assert_allclose(cameras.narrow_road.intrinsics, normal.rotated_180().intrinsics)
    np.testing.assert_allclose(cameras.wide_road.intrinsics, cameras.narrow_road.intrinsics)
    with patch.object(cv, "VideoCapture") as capture:
      cap = capture.return_value
      cap.get.side_effect = {cv.CAP_PROP_FRAME_WIDTH: 1280, cv.CAP_PROP_FRAME_HEIGHT: 720}.__getitem__
      bgr = np.zeros((720, 1280, 3), dtype=np.uint8)
      bgr[:360] = 255
      cap.read.side_effect = [(True, bgr), (False, None)]
      camera = Camera("narrowRoadCameraState", 0, "0")
      self.assertIsNotNone(camera.rectification_maps)
      (frame, timestamp), = camera.read_frames()
      cap.release.assert_called_once()
    self.assertGreater(timestamp, 0)
    self.assertEqual(get_nv12_info(1280, 720), (1280, 720, 360, 1382400))
    self.assertEqual(len(frame), 1382400)
    luma = np.frombuffer(frame, dtype=np.uint8, count=1280 * 720).reshape(720, 1280)
    self.assertLess(luma[180, 640], 30)
    self.assertGreater(luma[540, 640], 220)

  def test_wrong_resolution_releases_device(self):
    with patch.object(cv, "VideoCapture") as capture:
      cap = capture.return_value
      cap.get.side_effect = {cv.CAP_PROP_FRAME_WIDTH: 640, cv.CAP_PROP_FRAME_HEIGHT: 480}.__getitem__
      with self.assertRaisesRegex(ValueError, "expected 1280x720"):
        Camera("narrowRoadCameraState", 0, "0")
      cap.release.assert_called_once()
