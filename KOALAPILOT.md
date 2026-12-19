# KoalaPilot on openpilot 1.0

This branch integrates [openpilot v1.0](https://github.com/commaai/openpilot/releases/tag/v1.0)
(`8773a6b3f7a92479638e2e97829a10d067f61e27`) with the KoalaPilot source and profiles
preserved in `d13e88eda0b0b7774d5191cfcb8c980a6d6ff709`. The host reports version
`1.0`. Use the Git commit to distinguish this fork from other builds. The RP2350
firmware lives in a separate repository and has its own revision.

## What this branch retains

- **Koala Rev0.3.** The RP2350 interface uses three MCP2518FD controllers and
  MCP2562FD transceivers. The desktop host reads the 20-byte `KOAL` record and
  firmware string over USB before starting the native driver. It passes the
  serial and `KOALAPILOT_DEVICE=koala` to `pandad`. Missing, ambiguous,
  bootloader and unsupported external identities cannot enter the internal
  STM32 recovery path. The standard embedded SPI path remains available.
- **USB protocol.** The native driver rechecks the identity and requests
  the health and CAN packet versions over `0xdd`. It accepts `0x290dae03` and
  `0x75abf276`, respectively. It converts the 63-byte Rev0.3 health record
  to the 48-byte 1.0 representation, including packed flags, interrupt load
  and temperature. The per-bus CAN health record is 64 bytes. These checks
  establish layout compatibility. They do not identify which safety policy
  a particular firmware image contains.
- **Driving and monitoring.** The measured C920x calibration, image rotation,
  capture timestamps, cabin crop and 1280 × 720 desktop NV12 layout are
  preserved. The driving ONNX path feeds the new image, feature and desire
  history queues back by name. Tinygrad remains available. See the
  [webcam notes](openpilot/system/camerad/webcam/README.md).
- **Phone and navigation.** [Koala Motion](tools/koala_motion/README.md) supports
  USB and UDP motion data and phone location. [KoalaNav](openpilot/selfdrive/koalanav/README.md)
  and the upstream navigation processes have separate settings. Koala keeps
  Panda type 11 and cereal event IDs 107 through 111. Loggerd records location,
  routes, instructions and plans, which can contain private trip information.
- **Desktop.** The home screen, Koala and phone status, confidence indicator,
  navigation overlay, minimap, passenger pairing and mirror touch input run on
  the 1.0 UI. Offline voice and gear prompts remain bundled. The
  [bird’s-eye replay](tools/koalapilot_birds_eye/README.md) can render headlessly.
  The [simulator](openpilot/tools/sim/README.md) keeps the fork's desktop
  configuration and optional MetaDrive dependency.

## Build and check on Ubuntu

Use a native Linux filesystem so Git symlinks and executable bits survive.
Keep the existing checkout and any service pointing at it separate. Extract
the Linux archive into an empty directory. The archive includes the pinned
dependencies and hydrated model and UI files. Its Git history is shallow.
For a fresh clone of the merged branch, first initialize the dependencies
and download the large files from the repository root.

```sh
git submodule update --init --recursive
./lfs.py install
./lfs.py pull --exclude ''
```

Use Ubuntu 24.04 x86-64 with Git, Python 3, uv, a C/C++ toolchain including
Clang, libcurl development headers, LLVM, libusb, FFmpeg, PortAudio and the
desktop GL/X11 libraries. The project pins Python 3.12.13. The build needs
a shared LLVM library that Tinygrad can load. If the loader cannot find
one, check `ldconfig -p | grep LLVM` and the installed LLVM runtime packages.
A native camera setup may also need `v4l-utils`. Direct iPhone USB requires
`usbmuxd` and `libusbmuxd-tools`.

Run these steps from the merged repository root, with the vehicle interface
disconnected. The tests below use synthetic data or fixtures.

```bash
git status --short
git submodule status
uv sync --frozen --all-extras
source .venv/bin/activate
export PYTHONPATH="$PWD:$PWD/msgq_repo:$PWD/opendbc_repo:$PWD/tinygrad_repo:$PWD/rednose_repo:$PWD/teleoprtc_repo${PYTHONPATH:+:$PYTHONPATH}"
scons -j3
openpilot/selfdrive/pandad/tests/test_koala_device
openpilot/selfdrive/pandad/tests/test_pandad_canprotocol
RAYLIB_BACKEND=headless SCALE=1 python -m pytest -q \
  openpilot/selfdrive/pandad/tests/test_koala.py \
  openpilot/system/camerad/webcam/test_koala_webcam.py \
  openpilot/selfdrive/modeld/test_koala_model.py \
  openpilot/system/sensord/tests/test_phone*.py \
  openpilot/selfdrive/koalanav/tests openpilot/selfdrive/navigation/tests \
  openpilot/selfdrive/ui/tests/test_koalanav*.py \
  openpilot/selfdrive/ui/tests/test_soundd.py tools/koalapilot_birds_eye/test_replay.py
```

The desktop profile is in `openpilot/tools/koalapilot-desktop-ui.conf`.
The tracked camera and phone profiles live in `.koalapilot-local/`. The
phone profile references `~/.config/koala-motion/motion.key`. Keep that key,
the Mapbox token, any ElevenLabs credentials and the optional local
`chimes/engage.wav` and `chimes/disengage.wav` pair private. They are
excluded from the portable source archive. Without the pair, the normal
engage and disengage sounds are used.

## What remains to verify

This is a development branch. The CR-V 5G fixture selects Honda Bosch
safety mode 20, with parameter 1 for alternate brake and 3 when the
longitudinal bit is also set. The Honda interface warns that enabling
Alpha Longitudinal disables stock automatic emergency braking. Verify the
actual vehicle fingerprint and persistent setting separately. The older
Experimental Mode switch was retired in 1.0.

The fork retains a driver face probability threshold of 0.1 versus 0.7
upstream. The PC build skips the 10-second missing-sensor alert. Simulation
also has separate timing and service exemptions. Despite the legacy
`shadow` mode name, enabled KoalaNav can feed turn desire into the driving
model under the conditions described in the navigation notes.

Earlier physical results apply to their original revisions. Offline tests
do not establish sustained USB/CAN timing, relay or heartbeat failure
behavior, camera alignment, GPU performance, driver monitoring quality,
vehicle acceptance or safe operation of this build. Those need independent
validation on the intended hardware.

## Historical result on November 28, 2026 — Initial CR‑V lane-centering milestone

During an in-vehicle test, the user reported that KoalaPilot engaged and kept
the Honda CR‑V centered in its lane. The local drive logs also recorded active
lateral control. This is a preliminary milestone for the Koala and KoalaPilot
setup.

Further controlled testing is needed to establish repeatability, including CAN
and model timing, motion-estimator consistency, driver monitoring, driver
override, and disengagement. Broader operating conditions and failure modes
still need validation.

## Repository structure

Internal module names remain `openpilot` so upstream changes can be merged with
small, reviewable conflicts. Koala-specific code and documentation use the
KoalaPilot name.

The remotes are intended to remain:

- `origin`: `https://github.com/coolinventor1/KoalaPilot.git`
- `upstream`: `https://github.com/commaai/openpilot.git`
