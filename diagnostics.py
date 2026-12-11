"""
diagnostics.py - Misure aggiuntive per valutare un allineamento.

Usate dalla GUI (forme d'onda, curve) e dal report da condividere:
  * correlazione di fase per banda (basse / medie / alte) prima e dopo
  * energia per ottava della somma prima/dopo (il comb filtering "svuota"
    certe ottave: dopo l'allineamento la somma dovrebbe guadagnare energia)
  * finestra di zoom sull'attacco piu' forte, per sovrapporre le forme d'onda
  * curva GCC-PHAT ridotta per il disegno
"""

from __future__ import annotations

import numpy as np
from scipy import fft as sfft
from scipy.signal import butter, sosfiltfilt

import aligner as al

BANDS = {"basse": (20.0, 200.0), "medie": (200.0, 2000.0), "alte": (2000.0, 16000.0)}
OCTAVES = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]


def band_filter(x: np.ndarray, sample_rate: int, lo: float, hi: float) -> np.ndarray:
    nyq = sample_rate / 2
    hi = min(hi, 0.45 * sample_rate)
    if lo >= hi:
        return np.zeros_like(x)
    sos = butter(4, [lo / nyq, hi / nyq], btype="band", output="sos")
    return sosfiltfilt(sos, x)


def band_correlations(ref: np.ndarray, tgt: np.ndarray, sample_rate: int) -> dict[str, float]:
    """Phase Correlation Score per banda (filtri a fase zero: nessun ritardo aggiunto)."""
    ref, tgt = al.to_mono(ref), al.to_mono(tgt)
    return {name: al.phase_correlation(band_filter(ref, sample_rate, lo, hi),
                                       band_filter(tgt, sample_rate, lo, hi))
            for name, (lo, hi) in BANDS.items()}


def octave_energy_db(x: np.ndarray, sample_rate: int) -> dict[str, float]:
    """Energia (dB, relativa) per banda d'ottava di un segnale mono o multicanale."""
    x = al.to_mono(x)
    # lunghezza FFT "veloce" (zero-padding): l'energia per banda resta la stessa a meno di
    # un fattore comune, che si annulla nei guadagni dopo - prima
    nfft = sfft.next_fast_len(x.shape[0], real=True)
    spec = np.abs(sfft.rfft(x, n=nfft)) ** 2 * (x.shape[0] / nfft)
    freqs = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    out = {}
    for fc in OCTAVES:
        lo, hi = fc / np.sqrt(2), fc * np.sqrt(2)
        if lo >= sample_rate / 2:
            continue
        m = (freqs >= lo) & (freqs < hi)
        e = float(spec[m].sum())
        out[f"{fc:g}"] = 10 * np.log10(e + 1e-30)
    return out


def octave_gain_db(before: np.ndarray, after: np.ndarray, sample_rate: int) -> dict[str, float]:
    """Differenza dopo - prima per ottava: positivo = la somma e' piu' piena."""
    b = octave_energy_db(before, sample_rate)
    a = octave_energy_db(after, sample_rate)
    return {k: a[k] - b[k] for k in b}


def strongest_hit(ref: np.ndarray, windows: list[tuple[int, int]]) -> int:
    """Indice del campione di picco del Reference dentro le finestre di analisi."""
    ref = al.to_mono(ref)
    best_i, best_v = 0, -1.0
    for s, e in windows:
        seg = np.abs(ref[s:e])
        if seg.size and seg.max() > best_v:
            best_v = float(seg.max())
            best_i = s + int(seg.argmax())
    return best_i


def zoom_view(ref: np.ndarray, before: np.ndarray, after: np.ndarray, sample_rate: int,
              center: int, lag_samples: float, max_points: int = 2400) -> dict:
    """Segmenti allineati per la sovrapposizione delle forme d'onda."""
    ref, before, after = al.to_mono(ref), al.to_mono(before), al.to_mono(after)
    n = ref.shape[0]
    pre = int(0.004 * sample_rate)
    span_after = max(0.02, min(0.08, abs(lag_samples) / sample_rate + 0.015))
    s = max(0, center - pre - (int(-lag_samples) if lag_samples < 0 else 0))
    e = min(n, center + int(span_after * sample_rate))
    step = max(1, int(np.ceil((e - s) / max_points)))
    sl = slice(s, e, step)
    # ogni traccia normalizzata sul proprio picco: si confronta la FORMA, non il livello
    def r4(v):
        pk = float(np.max(np.abs(v[s:e]))) or 1e-12
        return np.round(v[sl] / pk, 4).tolist()
    return {"t0_ms": round(s * 1000.0 / sample_rate, 3),
            "dt_ms": step * 1000.0 / sample_rate,
            "ref": r4(ref), "before": r4(before), "after": r4(after)}


def curve_view(result: al.AlignmentResult, max_points: int = 1600) -> dict:
    """Curva GCC-PHAT normalizzata e ridotta (mantiene il valore di modulo massimo per blocco)."""
    lags, curve = result.lags, result.curve
    if curve.size == 0:
        return {"ms": [], "v": []}
    peak = float(np.max(np.abs(curve))) or 1.0
    step = max(1, int(np.ceil(curve.size / max_points)))
    nb = int(np.ceil(curve.size / step))
    pad = nb * step - curve.size
    c = np.concatenate([curve, np.zeros(pad)]).reshape(nb, step)
    lg = np.concatenate([lags, np.full(pad, lags[-1])]).reshape(nb, step)
    idx = np.abs(c).argmax(axis=1)
    rows = np.arange(nb)
    sr = result.sample_rate
    return {"ms": np.round(lg[rows, idx] * 1000.0 / sr, 4).tolist(),
            "v": np.round(c[rows, idx] / peak, 4).tolist()}


def curve_near_peak(result: al.AlignmentResult, half_ms: float = 1.0, step_ms: float = 0.1) -> list:
    """Valori della curva GCC-PHAT continua attorno al picco scelto (per il report testuale)."""
    lags, curve = result.lags, result.curve
    if curve.size == 0:
        return []
    peak = float(np.max(np.abs(curve))) or 1.0
    sr = result.sample_rate
    out = []
    for off in np.arange(-half_ms, half_ms + 1e-9, step_ms):
        lag = result.lag_samples + off * 1e-3 * sr
        v = float(np.interp(lag, lags, curve)) / peak
        out.append([round(float(off), 2), round(v, 3)])
    return out
