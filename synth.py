"""
synth.py - Generatori di segnali sintetici per i test dell'aligner.

I segnali sono valutati ANALITICAMENTE in tempo continuo, quindi un ritardo
frazionario e' esatto per costruzione e indipendente da `shift_signal`:
cosi' i test misurano davvero la precisione dello stimatore.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, sosfiltfilt


@dataclass
class _Burst:
    t0: float            # istante di attacco (s)
    amp: float
    freqs: np.ndarray    # Hz
    phases: np.ndarray   # rad
    weights: np.ndarray
    attack: float        # s
    decay: float         # s
    length: float        # s (durata della nota prima del release)
    release: float       # s


def _envelope(t: np.ndarray, b: _Burst) -> np.ndarray:
    """Inviluppo liscio (C1 in t=0): (1-e^{-t/a})^2 * e^{-t/d} * release coseno."""
    env = np.zeros_like(t)
    pos = t > 0
    tp = t[pos]
    e = (1.0 - np.exp(-tp / b.attack)) ** 2 * np.exp(-tp / b.decay)
    rel_start = b.length
    rel = np.ones_like(tp)
    in_rel = tp > rel_start
    x = np.clip((tp[in_rel] - rel_start) / b.release, 0.0, 1.0)
    rel[in_rel] = 0.5 * (1.0 + np.cos(np.pi * x))
    env[pos] = e * rel
    return env


def _render(bursts: list[_Burst], sample_rate: int, n: int,
            delay_samples: float) -> np.ndarray:
    out = np.zeros(n, dtype=np.float64)
    for b in bursts:
        start_t = b.t0 + delay_samples / sample_rate
        end_t = start_t + b.length + b.release
        i0 = max(0, int(np.floor(start_t * sample_rate)) - 1)
        i1 = min(n, int(np.ceil(end_t * sample_rate)) + 1)
        if i1 <= i0:
            continue
        t = np.arange(i0, i1) / sample_rate - start_t
        env = _envelope(t, b)
        osc = np.sin(2 * np.pi * b.freqs[None, :] * t[:, None] + b.phases[None, :]) @ b.weights
        out[i0:i1] += b.amp * env * osc
    return out


def make_drum_bursts(sample_rate: int, duration_s: float, *, kind: str = "snare",
                     bpm: float = 100.0, seed: int = 0) -> list[_Burst]:
    """Colpi impulsivi: 'snare' (corpo ~200 Hz + 'cordiera' pseudo-rumore) o 'kick'."""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    nyq_safe = 0.42 * sample_rate
    bursts = []
    if kind == "snare":
        times = np.arange(beat, duration_s - 0.5, 2 * beat)
    elif kind == "kick":
        times = np.arange(0.05, duration_s - 0.5, 2 * beat)
    elif kind == "tom":
        times = np.arange(3.25 * beat, duration_s - 0.5, 4 * beat)
    elif kind == "floor":
        times = np.arange(3.5 * beat, duration_s - 0.5, 4 * beat)
    elif kind == "hat":
        times = np.arange(0.5 * beat, duration_s - 0.5, beat)
    else:
        raise ValueError("kind deve essere 'snare', 'kick', 'tom', 'floor' o 'hat'")
    for t0 in times:
        t0 = t0 + rng.uniform(-0.01, 0.01)       # leggero "umano"
        if kind == "snare":
            body = np.array([185.0, 330.0, 470.0])
            wires = rng.uniform(1500, min(9000, nyq_safe), 48)
            freqs = np.concatenate([body, wires])
            w = np.concatenate([np.array([1.0, 0.5, 0.3]), np.full(48, 0.12)])
            decay, attack = 0.09, 0.0004
        elif kind in ("tom", "floor"):
            f0 = 142.0 if kind == "tom" else 88.0
            body = np.array([f0, f0 * 1.5, f0 * 2.3])
            stick = rng.uniform(1200, min(6000, nyq_safe), 30)
            freqs = np.concatenate([body, stick])
            w = np.concatenate([np.array([1.0, 0.45, 0.2]), np.full(30, 0.1)])
            decay, attack = 0.22, 0.0006
        elif kind == "hat":
            freqs = rng.uniform(6000, min(14000, nyq_safe), 60)
            w = np.full(60, 0.15)
            decay, attack = 0.035, 0.0003
        else:
            body = np.array([55.0, 62.0, 110.0])
            click = rng.uniform(2000, min(5000, nyq_safe), 16)
            freqs = np.concatenate([body, click])
            w = np.concatenate([np.array([1.0, 0.6, 0.3]), np.full(16, 0.05)])
            decay, attack = 0.18, 0.0008
        bursts.append(_Burst(t0, rng.uniform(0.6, 1.0), freqs,
                             rng.uniform(0, 2 * np.pi, freqs.size), w,
                             attack, decay, length=6 * decay, release=0.02))
    return bursts


def make_guitar_bursts(sample_rate: int, duration_s: float, *, bpm: float = 140.0,
                       seed: int = 1) -> list[_Burst]:
    """
    Riff ripetitivo di chitarra/basso: crome in palm mute su E2 alternate a
    note sostenute ricche di armoniche (con leggera inarmonicita').
    E' volutamente periodico per mettere alla prova lo stimatore.
    """
    rng = np.random.default_rng(seed)
    eighth = 60.0 / bpm / 2
    riff = [(82.41, True), (82.41, True), (82.41, True), (98.0, False),
            (82.41, True), (82.41, True), (110.0, False), (123.47, False)]
    bursts = []
    t, i = 0.05, 0
    nyq_safe = 0.42 * sample_rate
    while t < duration_s - 0.6:
        f0, mute = riff[i % len(riff)]
        n_h = 12 if mute else 30
        h = np.arange(1, n_h + 1)
        freqs = f0 * h * np.sqrt(1 + 1e-4 * h ** 2)
        keep = freqs < nyq_safe
        freqs = freqs[keep]
        w = (1.0 / h[keep]) * (np.exp(-h[keep] / 6.0) if mute else 1.0)
        length = 0.9 * eighth if not mute else 0.6 * eighth
        decay = 0.06 if mute else 0.8
        bursts.append(_Burst(t + rng.uniform(-0.004, 0.004), rng.uniform(0.7, 1.0),
                             freqs, rng.uniform(0, 2 * np.pi, freqs.size), w,
                             attack=0.0015 if mute else 0.003, decay=decay,
                             length=length, release=0.015))
        t += eighth
        i += 1
    return bursts


def render(bursts: list[_Burst], sample_rate: int, n: int,
           delay_samples: float = 0.0) -> np.ndarray:
    """Renderizza i burst con un ritardo (anche frazionario) esatto."""
    return _render(bursts, sample_rate, n, delay_samples)


def zero_phase_band(x: np.ndarray, sample_rate: int, lo_hz: float | None,
                    hi_hz: float | None, order: int = 4) -> np.ndarray:
    """Filtro a fase zero (non introduce ritardo): simula microfono/cabinet."""
    nyq = sample_rate / 2
    if lo_hz and hi_hz:
        sos = butter(order, [lo_hz / nyq, hi_hz / nyq], btype="band", output="sos")
    elif lo_hz:
        sos = butter(order, lo_hz / nyq, btype="high", output="sos")
    elif hi_hz:
        sos = butter(order, hi_hz / nyq, btype="low", output="sos")
    else:
        return x.copy()
    return sosfiltfilt(sos, x)


def noise(n: int, level: float, seed: int) -> np.ndarray:
    return level * np.random.default_rng(seed).standard_normal(n)
