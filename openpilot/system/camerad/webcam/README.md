# Run openpilot with webcam on PC

## Setup openpilot
- Follow [this readme](/tools/README.md) to install and build the requirements

## Connect the hardware
- Connect the camera first
- Connect your computer to panda

## Measure road-camera lens geometry

Capture at least 10 images of a flat checkerboard with the road webcam at the
resolution, zoom, and focus you will use. Fill different parts of the image
with the board and vary its angle and distance. Use the raw camera orientation
and avoid cropping or resizing the images. The default board has 9 by 6
inner corners.

```sh
python openpilot/system/camerad/webcam/calibrate_intrinsics.py --output c920x-720p.json checkerboard/*.png
```

Review the reported reprojection error and the variety of views before using
the profile. Set `ROAD_CAM_CALIBRATION` to the resulting JSON. If you use a
separate `WIDE_CAM`, also set `WIDE_CAM_CALIBRATION` to its own measured
profile. The webcam process requests the resolution in the profile and checks
the negotiated size. `ROAD_CAM_ROTATE_180=1` rotates the rectified frames and
their optical center together.

On x86-64 Linux, webcam mode defaults to OpenVINO GPU inference for the
desktop driving model. The frame warp still uses its CPU build. Set
`MODEL_OPENVINO_DEVICE=CPU` for an explicit OpenVINO CPU run, or
`MODEL_ONNX_RUNTIME=0` to use the Tinygrad policy instead.

For the local C920x setup, the manager uses
`.koalapilot-local/c920x-720p.json` when it detects a single Logitech
`046d:08e5` webcam at startup and no explicit `ROAD_CAM_CALIBRATION` is
set. It selects that camera's video capture node and enables 180-degree
rotation and OpenVINO GPU. Supply an explicit camera and profile to choose
different settings.

## Start the webcam preview

```
USE_WEBCAM=1 ROAD_CAM_CALIBRATION="$PWD/c920x-720p.json" openpilot/system/manager/manager.py
```
- Start the car, then the UI should show the road webcam's view
- Adjust and secure the webcam
- After switching cameras or profiles, clear the previous orientation calibration before collecting new data.

## Specify Cameras

Use the `ROAD_CAM` (default 0) and optional `DRIVER_CAM`, `WIDE_CAM` environment variables to specify which camera is which (ie. `ROAD_CAM=1` uses `/dev/video1`, on Ubuntu, for the road camera):
```
USE_WEBCAM=1 ROAD_CAM=1 ROAD_CAM_CALIBRATION="$PWD/c920x-720p.json" openpilot/system/manager/manager.py
```
