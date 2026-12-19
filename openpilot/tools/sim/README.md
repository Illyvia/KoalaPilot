openpilot in simulator
=====================

openpilot implements a [bridge](run_bridge.py) that allows it to run in the [MetaDrive simulator](https://github.com/metadriverse/metadrive).

## KoalaPilot desktop simulation

Use a separate desktop environment with no vehicle interface attached.
The simulator sets test parameters, including an Alpha Longitudinal flag.
Keep these settings separate from a normal installation by exporting the
same unused `OPENPILOT_PREFIX` in both simulation terminals.

The optional bridge uses [comma's minimal MetaDrive fork](https://github.com/commaai/metadrive/tree/minimal).
The 1.0 merge was checked with revision `2716f55a9c7b928ce957a497a15c2c19840c08bc`,
Panda3D 1.10.14, panda3d-gltf 0.13 and MetaDrive assets 0.4.2.3. These are
optional dependencies outside the regular KoalaPilot lockfile.

From a built checkout, activate the virtual environment and set up an
isolated simulator dependency directory. Repeat the exports in both terminals.

```bash
source .venv/bin/activate
export OPENPILOT_PREFIX=koalasim
export SIM_DEPS="$PWD/.venv/koala-sim"
uv pip install --target "$SIM_DEPS" --no-deps panda3d==1.10.14 panda3d-gltf==0.13 panda3d-simplepbr==0.13.1 typing_extensions
git clone --single-branch --branch minimal https://github.com/commaai/metadrive.git "$SIM_DEPS/engine"
git -C "$SIM_DEPS/engine" checkout --detach 2716f55a9c7b928ce957a497a15c2c19840c08bc
export PYTHONPATH="$SIM_DEPS:$SIM_DEPS/engine:$PWD${PYTHONPATH:+:$PYTHONPATH}"
python -m metadrive.pull_asset
```

Use `python -m openpilot.tools.sim.run_bridge` from the repository root for
the second terminal. On a CPU-only host, `SIM_TRACK_SIZE=60` and
`SIM_CAMERA_DOWNSCALE=4` reduce startup and rendering costs. The fork's
`SIM_LANE_ASSIST` defaults to 1, which lets MetaDrive's IDM policy supply
steering. A successful simulation with that setting measures process and
message integration. It cannot establish autonomous lane keeping.

## Launching openpilot
First, start openpilot.
``` bash
# Run locally
./openpilot/tools/sim/launch_openpilot.sh
```

## Bridge usage
```
$ ./run_bridge.py -h
usage: run_bridge.py [-h] [--joystick] [--high_quality] [--dual_camera]
Bridge between the simulator and openpilot.

options:
  -h, --help            show this help message and exit
  --joystick
  --high_quality
  --dual_camera
```

#### Bridge Controls:
- To engage openpilot press 2, then press 1 to increase the speed and 2 to decrease.
- To disengage, press "S" (simulates a user brake)

#### All inputs:

```
| key  |   functionality       |
|------|-----------------------|
|  1   | Cruise Resume / Accel |
|  2   | Cruise Set    / Decel |
|  3   | Cruise Cancel         |
|  r   | Reset Simulation      |
|  i   | Toggle Ignition       |
|  q   | Exit all              |
| wasd | Control manually      |
```

## MetaDrive

### Launching Metadrive
Start bridge processes located in openpilot/tools/sim:
``` bash
./run_bridge.py
```