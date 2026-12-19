from pathlib import Path
import tkinter as tk
from tkinter import ttk
import winsound

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "openpilot/selfdrive/assets/sounds"
CHIMES = ROOT / ".koalapilot-local/chimes"
PROMPTS = {
    "Calibrating camera": ASSETS / "voice/calibrating_camera.wav",
    "Calibration complete": ASSETS / "voice/calibration_complete.wav",
    "Tesla engage chime": CHIMES / "engage.wav",
    "Tesla disengage chime": CHIMES / "disengage.wav",
}


def play(name):
    winsound.PlaySound(str(name), winsound.SND_FILENAME | winsound.SND_ASYNC)


def main():
    window = tk.Tk()
    window.title("KoalaPilot Offline Voice Preview")
    panel = ttk.Frame(window, padding=24)
    panel.pack(fill="both", expand=True)
    for label, name in PROMPTS.items():
        ttk.Button(panel, text=label, command=lambda name=name: play(name)).pack(fill="x", pady=4)
    window.mainloop()


if __name__ == "__main__":
    main()
