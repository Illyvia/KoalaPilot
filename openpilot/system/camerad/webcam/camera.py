import os
import re
import subprocess
import time
from pathlib import Path

import av
import cv2 as cv
import numpy as np

from openpilot.common.transformations.camera import get_webcam_calibration
from openpilot.system.camerad.webcam.config import is_c920x_video_device


def set_constant_exposure_framerate(device: str) -> None:
  # Find V4L2_CID_EXPOSURE_AUTO_PRIORITY by ID because v4l2-ctl names vary.
  command = ["v4l2-ctl", "--device", device]
  try:
    controls = subprocess.check_output([*command, "--list-ctrls"], text=True, timeout=3)
    control = re.search(r"(?im)^\s*(\w+)\s+0x009a0903\b", controls)
    if control is None:
      print(f"{device} does not expose the V4L2 dynamic exposure frame-rate control.")
      return
    name = control.group(1)
    subprocess.run([*command, f"--set-ctrl={name}=0"], check=True, timeout=3)
    value = subprocess.check_output([*command, f"--get-ctrl={name}"], text=True, timeout=3).strip()
    print(f"{device} V4L2 exposure frame-rate control: {value}")
  except (OSError, subprocess.SubprocessError) as error:
    print(f"{device} could not configure a constant exposure frame rate: {error}")


class Camera:
  def __init__(self, cam_type_state, stream_type, camera_id):
    try:
      camera_id = int(camera_id)
    except ValueError: # allow strings, ex: /dev/video0
      pass
    self.cam_type_state = cam_type_state
    self.stream_type = stream_type
    self.cur_frame_id = 0
    self.rotate_180 = cam_type_state == "narrowRoadCameraState" and os.getenv("ROAD_CAM_ROTATE_180") == "1"
    calibration = None
    if cam_type_state in ("narrowRoadCameraState", "wideRoadCameraState"):
      calibration = get_webcam_calibration(wide=cam_type_state == "wideRoadCameraState")

    print(f"Opening {cam_type_state} at {camera_id}")

    device = os.path.realpath(str(camera_id))
    v4l2_road = cam_type_state == "narrowRoadCameraState" and device.startswith("/dev/video")
    c920x_road = v4l2_road and is_c920x_video_device(Path("/sys/class/video4linux") / Path(device).name)

    self.cap = cv.VideoCapture(camera_id)
    if v4l2_road:
      self.cap.set(cv.CAP_PROP_FOURCC, cv.VideoWriter_fourcc(*"MJPG"))

    width, height = calibration.size if calibration is not None else (1280, 720)
    self.cap.set(cv.CAP_PROP_FRAME_WIDTH, width)
    self.cap.set(cv.CAP_PROP_FRAME_HEIGHT, height)
    fps = 30.0 if cam_type_state == "cabinCameraState" else 25.0
    if c920x_road:
      fps = 20.0
    self.cap.set(cv.CAP_PROP_FPS, fps)
    if c920x_road:
      print(f"{device} requested {fps:g} fps, negotiated {self.cap.get(cv.CAP_PROP_FPS):g} fps.")
      set_constant_exposure_framerate(device)

    self.W = int(self.cap.get(cv.CAP_PROP_FRAME_WIDTH))
    self.H = int(self.cap.get(cv.CAP_PROP_FRAME_HEIGHT))
    self.rectification_maps = None
    if calibration is not None:
      if (self.W, self.H) != calibration.size:
        self.cap.release()
        raise ValueError(f"{cam_type_state} opened at {self.W}x{self.H}, expected {width}x{height} from its calibration")
      if any(calibration.distortion):
        intrinsics = calibration.intrinsics
        self.rectification_maps = cv.initUndistortRectifyMap(
          intrinsics, np.array(calibration.distortion), None, intrinsics, calibration.size, cv.CV_16SC2,
        )

  @classmethod
  def bgr2nv12(self, bgr):
    frame = av.VideoFrame.from_ndarray(bgr, format='bgr24')
    return frame.reformat(format='nv12').to_ndarray()

  def read_frames(self):
    while True:
      ret, frame = self.cap.read()
      if not ret:
        break
      # Timestamp the frame before rectification and color conversion.
      timestamp_ns = time.monotonic_ns()
      if self.rectification_maps is not None:
        frame = cv.remap(frame, *self.rectification_maps, cv.INTER_LINEAR)
      if self.rotate_180:
        frame = cv.rotate(frame, cv.ROTATE_180)
      yuv = Camera.bgr2nv12(frame)
      yield yuv.data.tobytes(), timestamp_ns
    self.cap.release()
