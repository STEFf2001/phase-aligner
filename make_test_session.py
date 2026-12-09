"""
make_test_session.py - Crea cartelle di WAV sintetici con ritardi e polarita'
NOTI, per provare la CLI come se fossero export di una DAW.

    python make_test_session.py ./test_sessions

Crea:
  test_sessions/drums/   Snare_Top (REF), Snare_Bottom, OH_L, OH_R, Room (stereo), Click
  test_sessions/kick/    Kick_In (REF), Kick_Out, Kick_Sub (caso volutamente ambiguo:
                         solo < 250 Hz, la stima viene segnalata e scartata)
  test_sessions/guitar/  Guitar_DI (REF), Cab_SM57, Cab_R121, Cab_Room
  test_sessions/phase/   Guitar_DI (REF), Cab_MinPhase: cabinet con risposta a FASE MINIMA
                         (passa-alto del cono + passa-basso), il caso per --spectral-phase
e in ognuna ground_truth.json con i ritardi veri (campioni, lag>0 = in ritardo).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

import aligner as al
import synth

SR = 48000
DUR = 6.0
N = int(SR * DUR)


def _write(folder: Path, name: str, x: np.ndarray, subtype: str) -> None:
    sf.write(str(folder / name), x, SR, subtype=subtype, format="WAV")


def make_drums(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    sn = synth.make_drum_bursts(SR, DUR, kind="snare", seed=31)
    kk = synth.make_drum_bursts(SR, DUR, kind="kick", seed=32)
    S = lambda d: synth.render(sn, SR, N, d)
    K = lambda d: synth.render(kk, SR, N, d)
    ms = lambda v: al.ms_to_samples(v, SR)
    truth = {
        "Snare_Bottom.wav": {"lag": 4.37, "inverted": True},
        "OH_L.wav": {"lag": ms(3.0), "inverted": False},
        "OH_R.wav": {"lag": ms(3.4), "inverted": False},
        "Room.wav": {"lag": [ms(18.0), ms(18.5)], "inverted": False},
    }
    top = 0.5 * S(0) + 0.04 * K(40) + synth.noise(N, 2e-4, 1)
    _write(folder, "Snare_Top.wav", top, "PCM_24")
    bot = -0.4 * synth.zero_phase_band(S(4.37), SR, 300, None, 2) + 0.05 * K(44) + synth.noise(N, 2e-4, 2)
    _write(folder, "Snare_Bottom.wav", bot, "PCM_24")
    ohl = 0.3 * synth.zero_phase_band(S(ms(3.0)), SR, 150, 16000) + 0.2 * K(ms(3.9)) + synth.noise(N, 1e-3, 3)
    ohr = 0.27 * synth.zero_phase_band(S(ms(3.4)), SR, 150, 16000) + 0.2 * K(ms(3.5)) + synth.noise(N, 1e-3, 4)
    _write(folder, "OH_L.wav", ohl, "PCM_24")
    _write(folder, "OH_R.wav", ohr, "PCM_24")
    rl = 0.2 * synth.zero_phase_band(S(ms(18.0)), SR, 100, 8000) + 0.1 * S(ms(24.0)) + synth.noise(N, 1e-3, 5)
    rr = 0.16 * synth.zero_phase_band(S(ms(18.5)), SR, 100, 8000) + 0.1 * S(ms(26.0)) + synth.noise(N, 1e-3, 6)
    _write(folder, "Room.wav", np.stack([rl, rr], axis=1), "PCM_16")
    t = np.arange(N) / SR
    click = 0.3 * np.sin(2 * np.pi * 1000 * t) * ((t % 0.6) < 0.01)
    _write(folder, "Click.wav", click, "PCM_16")
    return truth


def make_kick(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    kk = synth.make_drum_bursts(SR, DUR, kind="kick", seed=41)
    K = lambda d: synth.render(kk, SR, N, d)
    ms = lambda v: al.ms_to_samples(v, SR)
    truth = {
        "Kick_Out.wav": {"lag": ms(1.37), "inverted": True},
        "Kick_Sub.wav": {"lag": ms(2.2), "inverted": False},
    }
    _write(folder, "Kick_In.wav", 0.6 * K(0) + synth.noise(N, 2e-4, 7), "PCM_24")
    _write(folder, "Kick_Out.wav",
           -0.5 * synth.zero_phase_band(K(ms(1.37)), SR, None, 4000) + synth.noise(N, 3e-4, 8), "PCM_24")
    _write(folder, "Kick_Sub.wav",
           0.5 * synth.zero_phase_band(K(ms(2.2)), SR, None, 250) + synth.noise(N, 3e-4, 9), "PCM_24")
    return truth


def make_guitar(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    g = synth.make_guitar_bursts(SR, DUR, seed=51)
    G = lambda d: synth.render(g, SR, N, d)
    ms = lambda v: al.ms_to_samples(v, SR)
    truth = {
        "Cab_SM57.wav": {"lag": ms(2.73), "inverted": False},
        "Cab_R121.wav": {"lag": ms(2.73) + 0.37, "inverted": True},
        "Cab_Room.wav": {"lag": ms(6.1), "inverted": False},
    }
    _write(folder, "Guitar_DI.wav", 0.4 * G(0) + synth.noise(N, 1e-4, 10), "FLOAT")
    _write(folder, "Cab_SM57.wav",
           0.3 * synth.zero_phase_band(G(ms(2.73)), SR, 90, 5000) + synth.noise(N, 1e-3, 11), "PCM_24")
    _write(folder, "Cab_R121.wav",
           -0.4 * synth.zero_phase_band(G(ms(2.73) + 0.37), SR, 60, 4000) + synth.noise(N, 1e-3, 12), "PCM_24")
    _write(folder, "Cab_Room.wav",
           0.25 * synth.zero_phase_band(G(ms(6.1)), SR, 100, 6000)
           + 0.12 * synth.zero_phase_band(G(ms(9.8)), SR, 100, 3000) + synth.noise(N, 1e-3, 13), "PCM_24")
    return truth


def make_phase(folder: Path) -> dict:
    from scipy.signal import butter, sosfilt
    folder.mkdir(parents=True, exist_ok=True)
    g = synth.make_guitar_bursts(SR, DUR, seed=61)
    ms = lambda v: al.ms_to_samples(v, SR)
    di = 0.4 * synth.render(g, SR, N)
    cab = sosfilt(butter(2, 90 / (SR / 2), "high", output="sos"), synth.render(g, SR, N, ms(2.73)))
    cab = 0.3 * sosfilt(butter(2, 5000 / (SR / 2), "low", output="sos"), cab)
    _write(folder, "Guitar_DI.wav", di + synth.noise(N, 1e-4, 14), "PCM_24")
    _write(folder, "Cab_MinPhase.wav", cab + synth.noise(N, 1e-3, 15), "PCM_24")
    # il ritardo "vero" include anche il ritardo di gruppo dei filtri a fase minima:
    # 2.73 ms e' il ritardo acustico, la stima broadband sara' leggermente diversa
    return {"Cab_MinPhase.wav": {"lag": ms(2.73), "inverted": False, "note": "fase minima"}}


def make_all(root: str | Path) -> dict[str, Path]:
    root = Path(root)
    out = {}
    for name, fn in (("drums", make_drums), ("kick", make_kick), ("guitar", make_guitar),
                     ("phase", make_phase)):
        folder = root / name
        truth = fn(folder)
        (folder / "ground_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        out[name] = folder
    return out


if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else "test_sessions"
    for name, folder in make_all(dest).items():
        print(f"{name:7s} -> {folder}")
