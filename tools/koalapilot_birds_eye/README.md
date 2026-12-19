# KoalaPilot bird's-eye replay

Replay recorded KoalaPilot model, radar, and vehicle state with StarPilot's bird's-eye renderer. The replay reads an `rlog.zst` directly and writes an MP4.

```text
python -m tools.koalapilot_birds_eye /path/to/rlog.zst /path/to/preview.mp4 --start 36 --duration 20
```

Run from the KoalaPilot checkout in the Python 3.12 environment installed with
`uv sync --frozen --all-extras`. The bundled raylib software backend supports
headless replay on Linux. Set `RAYLIB_BACKEND=headless` to select it explicitly.
The renderer projects the road and vehicles with the same CPU camera matrix
and feeds top-down RGBA frames to FFmpeg through `pipe:0`. It outputs 1280 × 720
H.264 video at 20 fps and refuses to overwrite a file. The timing arguments
are seconds relative to the segment's first model message. The lateral label
comes from `carControl.latActive`. Older logs can still carry the retired
Experimental Mode bit under `selfdriveState.deprecated`.

The renderer and its geometry are from [raayyymond/StarPilot at a66c7528](https://github.com/raayyymond/StarPilot/tree/a66c75281664066b3b69dc21ab793195c82a3fd0), with the upstream license alongside them. KoalaPilot supplies the recorded data, UI text, and portable raylib bindings. The viewer uses the standard path style and runs independently of the live UI.
