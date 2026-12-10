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


# Batteria intera per il Kit mode: ritardi (ms), guadagni e polarita' di ogni
# sorgente in ogni microfono. Il nome "Track 09" e' volutamente anonimo (e' la
# room): il Kit mode deve riconoscerlo dall'audio.
KIT_DUR = 12.0
KIT_MICS = {
    #               sorgente: (ritardo ms, guadagno, segno)
    "Kick In.wav":      {"kick": (0.30, 1.0, 1), "snare": (2.0, 0.06, 1), "hat": (2.5, 0.03, 1),
                         "tom": (2.2, 0.03, 1), "floor": (2.0, 0.04, 1)},
    "Kick Out.wav":     {"kick": (1.20, 0.8, -1), "snare": (2.8, 0.08, 1), "hat": (3.0, 0.03, 1),
                         "tom": (2.9, 0.03, 1), "floor": (2.6, 0.05, 1)},
    "Snare Top.wav":    {"snare": (0.15, 1.0, 1), "kick": (1.5, 0.12, 1), "hat": (0.8, 0.15, 1),
                         "tom": (1.2, 0.08, 1), "floor": (1.6, 0.06, 1)},
    "Snare Bottom.wav": {"snare": (0.45, 0.7, -1), "kick": (1.2, 0.15, 1), "hat": (1.0, 0.05, 1),
                         "tom": (1.4, 0.05, 1), "floor": (1.3, 0.05, 1)},
    "Tom 1.wav":        {"tom": (0.15, 1.0, 1), "snare": (1.1, 0.2, 1), "kick": (1.7, 0.1, 1),
                         "hat": (1.2, 0.1, 1), "floor": (1.9, 0.08, 1)},
    "Floor Tom.wav":    {"floor": (0.15, 1.0, 1), "snare": (1.6, 0.15, 1), "kick": (1.4, 0.1, 1),
                         "hat": (2.2, 0.05, 1), "tom": (1.8, 0.08, 1)},
    "HH.wav":           {"hat": (0.10, 1.0, 1), "snare": (0.9, 0.3, 1), "kick": (2.0, 0.05, 1),
                         "tom": (1.3, 0.08, 1), "floor": (2.4, 0.04, 1)},
    "OH L.wav":         {"kick": (3.6, 0.25, 1), "snare": (2.9, 0.5, 1), "hat": (2.4, 0.6, 1),
                         "tom": (2.6, 0.4, 1), "floor": (3.4, 0.3, 1)},
    "OH R.wav":         {"kick": (3.8, 0.25, 1), "snare": (3.3, 0.45, 1), "hat": (3.6, 0.3, 1),
                         "tom": (3.0, 0.35, 1), "floor": (2.7, 0.45, 1)},
    "Track 09.wav":     {"kick": (13.0, 0.3, 1), "snare": (12.5, 0.3, 1), "hat": (12.8, 0.2, 1),
                         "tom": (12.6, 0.25, 1), "floor": (12.9, 0.25, 1)},
}


def make_kit(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    n = int(SR * KIT_DUR)
    src = {k: synth.make_drum_bursts(SR, KIT_DUR, kind=k, seed=50 + i)
           for i, k in enumerate(("kick", "snare", "tom", "floor", "hat"))}
    for i, (name, spec) in enumerate(KIT_MICS.items()):
        x = np.zeros(n)
        for s_name, (d_ms, g, sign) in spec.items():
            x += sign * g * synth.render(src[s_name], SR, n, d_ms * 1e-3 * SR)
            if name == "Track 09.wav":   # prima riflessione della stanza
                x += 0.5 * g * synth.render(src[s_name], SR, n, (d_ms + 6.0) * 1e-3 * SR)
        x += synth.noise(n, 1e-4, seed=200 + i)
        x *= 0.25 / max(np.max(np.abs(x)), 1e-9)
        _write(folder, name, x, "PCM_24")
    return {name: {s: {"ms": d, "gain": g, "inverted": sign < 0} for s, (d, g, sign) in spec.items()}
            for name, spec in KIT_MICS.items()}


def make_all(root: str | Path) -> dict[str, Path]:
    root = Path(root)
    out = {}
    for name, fn in (("drums", make_drums), ("kick", make_kick), ("guitar", make_guitar),
                     ("phase", make_phase), ("kit", make_kit)):
        folder = root / name
        truth = fn(folder)
        (folder / "ground_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        out[name] = folder
    return out


if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else "test_sessions"
    for name, folder in make_all(dest).items():
        print(f"{name:7s} -> {folder}")
