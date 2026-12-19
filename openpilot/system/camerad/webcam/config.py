import os
import platform
import sys
from pathlib import Path

from openpilot.common.basedir import BASEDIR


def is_c920x_video_device(video: Path) -> bool:
  try:
    if (video / "index").read_text().strip() != "0":
      return False
    usb_device = next((parent for parent in video.resolve().parents if (parent / "idVendor").is_file()), None)
    if usb_device is None:
      return False
    vendor = (usb_device / "idVendor").read_text().strip()
    product = (usb_device / "idProduct").read_text().strip()
  except OSError:
    return False
  return (vendor, product) == ("046d", "08e5")


def find_c920x_video_device(video_class: Path) -> str | None:
  matches = [f"/dev/{video.name}" for video in video_class.glob("video*") if is_c920x_video_device(video)]

  if len(matches) > 1:
    raise ValueError("Multiple C920x cameras detected. Set NARROW_ROAD_CAM and ROAD_CAM_CALIBRATION explicitly.")
  return matches[0] if matches else None


def configure_local_c920x() -> str | None:
  if sys.platform != "linux" or platform.machine() != "x86_64" or "USE_WEBCAM" not in os.environ:
    return None
  if os.getenv("ROAD_CAM_CALIBRATION"):
    return None

  profile = Path(BASEDIR) / ".koalapilot-local" / "c920x-720p.json"
  if not profile.is_file():
    return None

  device = find_c920x_video_device(Path("/sys/class/video4linux"))
  if device is None:
    return None

  os.environ.update({
    "NARROW_ROAD_CAM": device,
    "ROAD_CAM_CALIBRATION": str(profile),
    "ROAD_CAM_ROTATE_180": "1",
    "MODEL_ONNX_RUNTIME": "1",
    "MODEL_OPENVINO_DEVICE": "GPU",
  })
  return device
