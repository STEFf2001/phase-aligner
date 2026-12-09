"""
windowing.py - Stadio 2: selezione delle finestre informative (anti-bleed).

1. Inviluppo energetico del Reference (blocchi da hop_ms, smoothing frame_ms).
2. Attacchi = picchi della salita di livello (dB) su rise_ms, sopra min_rise_db,
   distanziati di almeno min_spacing_ms.
3. Gate anti-bleed: si tengono solo gli attacchi il cui livello e' entro
   gate_db dal massimo del Reference (il bleed in un close-mic e' molto piu'
   basso del suo strumento).
4. Le finestre sul Reference coprono l'evento: [onset-pre, onset+body]. Il
   Target viene letto dall'aligner ESTESO della lag window, cosi' l'arrivo
   ritardato/anticipato cade sempre dentro il segmento analizzato.
5. Per ogni Target si scartano le finestre in cui il Target e' quasi muto.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks

from profiles import Profile


@dataclass
class WindowSelection:
    windows: list[tuple[int, int]]          # (start, end) in campioni
    onsets: list[int] = field(default_factory=list)
    whole_file: bool = False                 # True = fallback sull'intero file
    reason: str = ""


def envelope_db(x: np.ndarray, sample_rate: int, hop_ms: float,
                frame_ms: float) -> tuple[np.ndarray, int]:
    """Livello (dB) per blocco di hop_ms campioni, con smoothing di frame_ms."""
    hop = max(1, int(round(hop_ms * 1e-3 * sample_rate)))
    n_blocks = int(np.ceil(x.shape[0] / hop))
    padded = np.zeros(n_blocks * hop)
    padded[:x.shape[0]] = x
    energy = (padded.reshape(n_blocks, hop) ** 2).mean(axis=1)
    smooth = max(1, int(round(frame_ms / hop_ms)))
    if smooth > 1:
        energy = uniform_filter1d(energy, size=smooth, mode="nearest")
    # lo smoothing puo' dare residui negativi minimi per arrotondamento numerico
    return 10.0 * np.log10(np.maximum(energy, 0.0) + 1e-20), hop


def detect_onsets(ref: np.ndarray, sample_rate: int, profile: Profile) -> list[int]:
    """Attacchi forti del Reference, ordinati per forza decrescente (in campioni)."""
    lev, hop = envelope_db(ref, sample_rate, profile.hop_ms, profile.frame_ms)
    if lev.size < 4:
        return []
    r = max(1, int(round(profile.rise_ms / profile.hop_ms)))
    rise = np.full_like(lev, -np.inf)
    rise[r:] = lev[r:] - lev[:-r]
    # livello del picco subito dopo l'attacco (entro rise_ms)
    padded = np.concatenate([lev, np.full(r, lev[-1])])
    peak_after = np.lib.stride_tricks.sliding_window_view(padded, r + 1).max(axis=1)
    lev_max = float(lev.max())
    distance = max(1, int(round(profile.min_spacing_ms / profile.hop_ms)))
    rise_f = np.where(np.isfinite(rise), rise, -1e9)
    idx, _ = find_peaks(rise_f, height=profile.min_rise_db, distance=distance)
    # salita gia' iniziata r blocchi prima del picco della derivata
    starts = np.maximum(idx - r, 0)
    levels = peak_after[starts]
    keep = levels >= lev_max + profile.gate_db
    idx, starts, levels = idx[keep], starts[keep], levels[keep]
    strength = levels + rise_f[idx]
    order = np.argsort(-strength)
    return [int(starts[i] * hop) for i in order]


def build_windows(onsets: list[int], n: int, sample_rate: int, profile: Profile,
                  lag_min_ms: float, lag_max_ms: float) -> list[tuple[int, int]]:
    pre = profile.pre_ms * 1e-3 * sample_rate
    post = profile.body_ms * 1e-3 * sample_rate
    wins = []
    for o in onsets[:profile.max_windows]:
        s = int(max(0, o - pre))
        e = int(min(n, o + post))
        if e - s >= 64:
            wins.append((s, e))
    return sorted(wins)


def select_windows(ref: np.ndarray, sample_rate: int, profile: Profile,
                   lag_min_ms: float, lag_max_ms: float,
                   whole_file: bool = False) -> WindowSelection:
    n = ref.shape[0]
    if whole_file:
        return WindowSelection([(0, n)], [], True, "analisi sull'intero file richiesta")
    onsets = detect_onsets(ref, sample_rate, profile)
    wins = build_windows(onsets, n, sample_rate, profile, lag_min_ms, lag_max_ms)
    if len(wins) < profile.min_windows:
        return WindowSelection([(0, n)], onsets, True,
                               f"solo {len(wins)} attacchi sopra soglia: uso l'intero file")
    return WindowSelection(wins, sorted(onsets[:profile.max_windows]), False,
                           f"{len(wins)} finestre su {len(onsets)} attacchi validi")


def gate_windows_for_target(tgt: np.ndarray, windows: list[tuple[int, int]],
                            sample_rate: int, profile: Profile) -> list[tuple[int, int]]:
    """Scarta le finestre in cui il Target e' quasi muto (rispetto al suo massimo),
    guardando il Target sull'intervallo esteso della lag window."""
    if len(windows) <= 1:
        return windows
    lev, _ = envelope_db(tgt, sample_rate, profile.hop_ms, profile.frame_ms)
    ref_level = float(lev.max())
    lo = int(min(0.0, profile.lag_min_ms) * 1e-3 * sample_rate)
    hi = int(max(0.0, profile.lag_max_ms) * 1e-3 * sample_rate)
    n = tgt.shape[0]
    kept = []
    for s, e in windows:
        seg = tgt[max(0, s + lo):min(n, e + hi)]
        rms_db = 10.0 * np.log10(np.mean(seg ** 2) + 1e-20)
        if rms_db >= ref_level + profile.target_gate_db:
            kept.append((s, e))
    return kept if len(kept) >= profile.min_windows else windows
