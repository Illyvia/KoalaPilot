"""Measure a road webcam's intrinsics from saved checkerboard frames."""

import argparse
import json
from pathlib import Path

import cv2 as cv
import numpy as np


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--corners", nargs=2, type=int, default=(9, 6), metavar=("COLS", "ROWS"),
                      help="number of inner corners across and down")
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("images", nargs="+", type=Path)
  args = parser.parse_args()

  columns, rows = args.corners
  if min(columns, rows) < 3:
    parser.error("the board needs at least 3 inner corners in each direction")
  board = np.zeros((columns * rows, 3), dtype=np.float32)
  board[:, :2] = np.mgrid[:columns, :rows].T.reshape(-1, 2)

  size = None
  image_points = []
  for path in args.images:
    frame = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
    if frame is None:
      parser.error(f"could not read {path}")
    frame_size = (frame.shape[1], frame.shape[0])
    if size is not None and frame_size != size:
      parser.error(f"{path} is {frame_size}, expected {size}")
    size = frame_size
    found, corners = cv.findChessboardCornersSB(frame, (columns, rows))
    if found:
      image_points.append(corners)
    else:
      print(f"Skipped {path}: checkerboard corners not found")

  if size is None or len(image_points) < 10:
    parser.error(f"found the checkerboard in {len(image_points)} images; capture at least 10 distinct views")

  error, matrix, distortion, _, _ = cv.calibrateCamera(
    [board] * len(image_points), image_points, size, None, None,
  )
  profile = {
    "width": size[0],
    "height": size[1],
    "fx": matrix[0, 0],
    "fy": matrix[1, 1],
    "cx": matrix[0, 2],
    "cy": matrix[1, 2],
    "distortion": distortion.ravel().tolist(),
    "reprojection_rms_px": error,
  }
  args.output.write_text(json.dumps(profile, indent=2, allow_nan=False) + "\n", encoding="utf-8")
  print(f"Wrote {args.output} from {len(image_points)} views at {size[0]}x{size[1]} (RMS: {error:.3f} px)")


if __name__ == "__main__":
  main()
