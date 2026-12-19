# KoalaPilot bird's-eye replay

Replay recorded KoalaPilot model, radar, and vehicle state with StarPilot's bird's-eye renderer. The replay reads an `rlog.zst` directly and writes an MP4.

```text
python -m tools.koalapilot_birds_eye /path/to/rlog.zst /path/to/preview.mp4 --start 36 --duration 20
```

Run from the KoalaPilot checkout. The replay requires Python 3.11 or later, NumPy, pycapnp, zstandard, the Python `raylib` package, FFmpeg on PATH, and a working OpenGL context for raylib. The two timing arguments are seconds relative to the first model message in the segment.

The renderer and its geometry are from [raayyymond/StarPilot at a66c7528](https://github.com/raayyymond/StarPilot/tree/a66c75281664066b3b69dc21ab793195c82a3fd0), with the upstream license alongside them. KoalaPilot supplies the recorded data, UI text, and portable raylib bindings. The viewer uses the standard path style and runs independently of the live UI.
