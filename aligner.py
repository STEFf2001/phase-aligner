"""
aligner.py - Motore DSP per l'allineamento di tempo e fase multi-traccia.

Milestone 1:
  * GCC-PHAT (con pesatura PHAT-beta opzionale) via FFT (scipy.fft)
  * Ricerca del picco limitata a una lag window in ms
  * Raffinamento sub-sample: interpolazione parabolica e/o massimizzazione
    della correlazione continua (interpolazione a banda limitata esatta)
  * Polarita' dal segno della cross-correlazione standard al lag rilevato
  * Phase Correlation Score (-1..+1) prima/dopo l'allineamento
  * Shift temporale intero (bit-exact) e frazionario (all-pass lineare in
    frequenza, modulo esattamente 1) che preserva la lunghezza N

Convenzione di segno (valida in tutto il progetto):
  lag > 0  -> il Target arriva DOPO il Reference (es. Overhead/Room rispetto
              allo Snare Top, Cabinet mic rispetto alla DI).
  Per allineare si applica al Target uno shift di -lag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np
from scipy import fft as sfft
from scipy.optimize import minimize_scalar
from scipy.signal import find_peaks
from scipy.signal.windows import tukey

SPEED_OF_SOUND_M_S = 343.0

__all__ = [
    "SPEED_OF_SOUND_M_S",
    "AlignmentResult",
    "PeakCandidate",
    "detect_periodicity",
    "correlation_at_lag",
    "ms_to_samples",
    "samples_to_ms",
    "samples_to_cm",
    "to_mono",
    "phase_correlation",
    "shift_signal",
    "invert_polarity",
    "gcc_phat",
    "analyze_pair",
    "apply_alignment",
]


# --------------------------------------------------------------------------- #
# Conversioni
# --------------------------------------------------------------------------- #
def ms_to_samples(ms: float, sample_rate: int) -> float:
    """Millisecondi -> campioni (float)."""
    return float(ms) * 1e-3 * float(sample_rate)


def samples_to_ms(samples: float, sample_rate: int) -> float:
    """Campioni -> millisecondi."""
    return float(samples) * 1000.0 / float(sample_rate)


def samples_to_cm(samples: float, sample_rate: int,
                  speed_of_sound: float = SPEED_OF_SOUND_M_S) -> float:
    """Campioni -> distanza acustica equivalente in centimetri."""
    return float(samples) / float(sample_rate) * speed_of_sound * 100.0


# --------------------------------------------------------------------------- #
# Utility di segnale
# --------------------------------------------------------------------------- #
def to_mono(x: np.ndarray) -> np.ndarray:
    """Restituisce un vettore mono float64. Array (N, C) -> media dei canali."""
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        return x
    if x.ndim == 2:
        return x.mean(axis=1)
    raise ValueError(f"Atteso array 1D (N,) o 2D (N, C), ricevuto shape {x.shape}")


def phase_correlation(a: np.ndarray, b: np.ndarray) -> float:
    """
    Phase Correlation Score a lag zero, in [-1, +1]:
        sum(a*b) / sqrt(sum(a^2) * sum(b^2))
    +1 = in fase, 0 = scorrelati, -1 = in controfase.
    Indipendente dal livello (non serve normalizzare i file).
    """
    a = to_mono(a)
    b = to_mono(b)
    if a.shape != b.shape:
        raise ValueError(f"Lunghezze diverse: {a.shape} vs {b.shape}")
    den = np.sqrt(np.dot(a, a) * np.dot(b, b))
    if den <= 0.0 or not np.isfinite(den):
        return 0.0
    return float(np.clip(np.dot(a, b) / den, -1.0, 1.0))


def invert_polarity(x: np.ndarray) -> np.ndarray:
    """Inversione di polarita' (moltiplicazione per -1.0)."""
    return -np.asarray(x, dtype=np.float64)


def shift_signal(x: np.ndarray, delay_samples: float,
                 integer_tolerance: float = 1e-9) -> np.ndarray:
    """
    Ritarda il segnale di `delay_samples` (positivo = piu' tardi, negativo =
    anticipo) mantenendo esattamente la lunghezza N lungo l'asse 0.

    * Shift intero: copia bit-exact dei campioni + zero-padding.
    * Shift frazionario: ritardo a banda limitata ideale nel dominio della
      frequenza (moltiplicazione per e^{-j w d}, modulo = 1 -> nessuna
      alterazione timbrica), calcolato su un buffer zero-padded per evitare
      l'avvolgimento circolare dell'FFT; poi si ritaglia alla lunghezza N.

    Accetta array (N,) oppure (N, C): lo stesso shift viene applicato a tutti
    i canali (base dello Stereo Link).
    """
    x = np.asarray(x, dtype=np.float64)
    if x.ndim not in (1, 2):
        raise ValueError(f"Atteso array 1D o 2D, ricevuto shape {x.shape}")
    d = float(delay_samples)
    if not np.isfinite(d):
        raise ValueError("delay_samples deve essere finito")
    n = x.shape[0]
    out = np.zeros_like(x)
    d_round = round(d)

    if abs(d - d_round) <= integer_tolerance:
        k = int(d_round)
        if abs(k) >= n:
            return out
        if k > 0:
            out[k:] = x[:n - k]
        elif k < 0:
            out[:n + k] = x[-k:]
        else:
            out[:] = x
        return out

    if abs(d) >= n:
        return out

    # margine: lo shift stesso + spazio per le code della sinc
    margin = int(np.ceil(abs(d))) + 2048
    m = sfft.next_fast_len(n + 2 * margin, real=True)
    pad_shape = (m,) + x.shape[1:]
    buf = np.zeros(pad_shape, dtype=np.float64)
    buf[margin:margin + n] = x

    spec = sfft.rfft(buf, axis=0)
    k_bins = np.arange(spec.shape[0], dtype=np.float64)
    phase = np.exp(-2j * np.pi * k_bins * d / m)
    if m % 2 == 0:
        # il bin di Nyquist deve restare reale per un'uscita reale
        phase[-1] = np.cos(np.pi * d)
    if x.ndim == 2:
        phase = phase[:, None]
    shifted = sfft.irfft(spec * phase, n=m, axis=0)
    out[:] = shifted[margin:margin + n]
    return out


# --------------------------------------------------------------------------- #
# GCC-PHAT
# --------------------------------------------------------------------------- #
@dataclass
class _CrossSpectra:
    g_phat: np.ndarray      # spettro incrociato pesato PHAT(-beta), mediato
    g_refine: np.ndarray    # pesatura PHAT-beta "morbida" per il raffinamento sub-sample
    g_raw: np.ndarray       # spettro incrociato standard (non pesato), sommato
    nfft: int
    energy_ref: float
    energy_tgt: float       # non usato (vedi _target_energy)


def _validate_segments(segments: Iterable[tuple[int, int]] | None,
                       n: int) -> list[tuple[int, int]]:
    if segments is None:
        return [(0, n)]
    segs: list[tuple[int, int]] = []
    for s, e in segments:
        s, e = int(max(0, s)), int(min(n, e))
        if e - s >= 16:
            segs.append((s, e))
    if not segs:
        raise ValueError("Nessun segmento di analisi valido (lunghezza >= 16 campioni)")
    return segs


def _edge_fade(length: int, fade: int) -> np.ndarray:
    w = np.ones(length)
    fade = min(fade, length // 4)
    if fade > 0:
        ramp = 0.5 - 0.5 * np.cos(np.pi * (np.arange(fade) + 0.5) / fade)
        w[:fade] = ramp
        w[-fade:] = ramp[::-1]
    return w


def _cross_spectra(ref: np.ndarray, tgt: np.ndarray,
                   segments: Sequence[tuple[int, int]], lag_min: int, lag_max: int,
                   phat_beta: float, taper: float,
                   refine_beta: float = 0.3) -> _CrossSpectra:
    """
    Per ogni segmento [s, e) del Reference:
      * il Reference e' finestrato (Tukey) solo su [s, e);
      * il Target viene preso ESTESO della lag window, [s+lag_min, e+lag_max),
        senza la stessa finestra (solo una breve dissolvenza ai bordi).
    Cosi' una nota sostenuta che attraversa il bordo della finestra non viene
    "tagliata" in punti diversi nei due segnali: niente bias sul ritardo.
    """
    n = ref.shape[0]
    spans = []
    for s, e in segments:
        b0 = max(0, s + min(lag_min, 0))
        b1 = min(n, e + max(lag_max, 0))
        spans.append((s, e, b0, b1))
    span_len = max(b1 - b0 for _, _, b0, b1 in spans)
    max_abs_lag = max(abs(lag_min), abs(lag_max))
    # zero-padding >= durata + lag massimo -> correlazione lineare, non circolare
    nfft = sfft.next_fast_len(span_len + max_abs_lag + 1, real=True)
    n_bins = nfft // 2 + 1
    g_phat = np.zeros(n_bins, dtype=np.complex128)
    g_ref = np.zeros(n_bins, dtype=np.complex128)
    g_raw = np.zeros(n_bins, dtype=np.complex128)
    e_ref = 0.0
    used = 0
    fade = max(8, int(0.002 * max(1, span_len)))
    for s, e, b0, b1 in spans:
        win = tukey(e - s, alpha=taper) if taper > 0 else np.ones(e - s)
        xr = np.zeros(b1 - b0)
        xr[s - b0:e - b0] = ref[s:e] * win
        xt = tgt[b0:b1] * _edge_fade(b1 - b0, fade)
        er = float(np.dot(xr, xr))
        if er <= 0.0 or not np.any(xt):
            continue
        X = sfft.rfft(xr, n=nfft)
        Y = sfft.rfft(xt, n=nfft)
        g = np.conj(X) * Y          # picco a +D se tgt[n] = ref[n - D]
        mag = np.abs(g)
        eps = 1e-12 * float(mag.max())
        g_w = g / (mag + eps) ** phat_beta
        # norma unitaria per segmento: ogni finestra "vota" con lo stesso peso
        norm = np.sqrt(np.sum(np.abs(g_w) ** 2))
        if norm > 0:
            g_phat += g_w / norm
        g_s = g / (mag + eps) ** refine_beta
        norm_s = np.sqrt(np.sum(np.abs(g_s) ** 2))
        if norm_s > 0:
            g_ref += g_s / norm_s
        g_raw += g
        e_ref += er
        used += 1
    if used == 0:
        raise ValueError("Reference o Target silenziosi in tutti i segmenti di analisi")
    # DC e Nyquist non contengono informazione di ritardo utilizzabile
    for g_arr in (g_phat, g_ref, g_raw):
        g_arr[0] = 0.0
        if nfft % 2 == 0:
            g_arr[-1] = 0.0
    return _CrossSpectra(g_phat, g_ref, g_raw, nfft, e_ref, 0.0)


def _target_energy(tgt: np.ndarray, segments: Sequence[tuple[int, int]],
                   lag: float, taper: float) -> float:
    """Energia del Target nelle finestre del Reference spostate del lag stimato."""
    n = tgt.shape[0]
    k = int(round(lag))
    tot = 0.0
    for s, e in segments:
        win = tukey(e - s, alpha=taper) if taper > 0 else np.ones(e - s)
        a, b = s + k, e + k
        lo, hi = max(0, a), min(n, b)
        if hi <= lo:
            continue
        seg = tgt[lo:hi] * win[lo - a:hi - a]
        tot += float(np.dot(seg, seg))
    return tot


def _corr_at(g: np.ndarray, nfft: int, tau: float) -> float:
    """
    Valuta la correlazione (IFFT di g) a un lag continuo tau, con
    interpolazione a banda limitata esatta (DC e Nyquist gia' azzerati).
    """
    k = np.arange(1, g.shape[0] - (1 if nfft % 2 == 0 else 0), dtype=np.float64)
    phase = np.exp(2j * np.pi * k * tau / nfft)
    return float(2.0 * np.real(np.dot(g[1:1 + k.size], phase)) / nfft)


def gcc_phat(ref: np.ndarray, tgt: np.ndarray, lag_min: int, lag_max: int, *,
             segments: Iterable[tuple[int, int]] | None = None,
             phat_beta: float = 1.0, taper: float = 0.1,
             refine_beta: float = 0.3
             ) -> tuple[np.ndarray, np.ndarray, _CrossSpectra]:
    """
    GCC-PHAT tra `ref` e `tgt` (mono, stessa lunghezza) su lag interi
    [lag_min, lag_max] in campioni.

        R(tau) = IFFT( X*(f) Y(f) / |X*(f) Y(f)|^beta )

    beta = 1 -> PHAT classica; beta < 1 (es. 0.7-0.9) -> PHAT-beta, piu'
    robusta quando molte bande hanno solo rumore.

    Restituisce (lags, curva, spettri) dove `curva[i]` e' la correlazione
    al lag `lags[i]`. Se `segments` e' dato, gli spettri incrociati dei
    segmenti vengono mediati (base del windowing anti-bleed, Milestone 2).
    """
    ref = to_mono(ref)
    tgt = to_mono(tgt)
    if ref.shape != tgt.shape:
        raise ValueError(f"Reference e Target devono avere la stessa lunghezza: "
                         f"{ref.shape[0]} vs {tgt.shape[0]}")
    if lag_max <= lag_min:
        raise ValueError("lag_max deve essere > lag_min")
    if not 0.0 < phat_beta <= 1.0:
        raise ValueError("phat_beta deve essere in (0, 1]")
    if not 0.0 <= refine_beta <= 1.0:
        raise ValueError("refine_beta deve essere in [0, 1]")
    segs = _validate_segments(segments, ref.shape[0])
    cs = _cross_spectra(ref, tgt, segs, lag_min, lag_max, phat_beta, taper, refine_beta)
    r = sfft.irfft(cs.g_phat, n=cs.nfft)
    lags = np.arange(lag_min, lag_max + 1)
    curve = r[np.mod(lags, cs.nfft)]
    return lags, curve, cs


# --------------------------------------------------------------------------- #
# Risultato e analisi
# --------------------------------------------------------------------------- #
@dataclass
class PeakCandidate:
    """Un picco (principale o alternativo) della curva GCC-PHAT."""
    rank: int                       # 1 = picco principale (massimo |GCC-PHAT|)
    lag_samples: float
    lag_ms: float
    lag_cm: float
    strength: float                 # |picco| / |picco principale| (0..1)
    polarity_inverted: bool         # polarita' che massimizza la correlazione a quel lag
    corr_if_applied: float          # Phase Correlation Score (intero file) se si sceglie questo picco
    offset_from_main_ms: float      # distanza dal picco principale
    note: str = ""                  # es. "PHAT puro": stima alternativa dello stesso picco

    def to_dict(self) -> dict:
        d = {
            "rank": self.rank,
            "lag_samples": round(self.lag_samples, 4),
            "lag_ms": round(self.lag_ms, 4),
            "lag_cm": round(self.lag_cm, 2),
            "strength": round(self.strength, 3),
            "polarity_deg": 180 if self.polarity_inverted else 0,
            "corr_if_applied": round(self.corr_if_applied, 4),
            "offset_from_main_ms": round(self.offset_from_main_ms, 4),
        }
        if self.note:
            d["note"] = self.note
        return d


@dataclass
class AlignmentResult:
    sample_rate: int
    lag_samples: float              # lag sub-sample finale (target rispetto al ref)
    lag_samples_int: int            # picco intero della curva GCC-PHAT
    lag_samples_parabolic: float    # stima con sola interpolazione parabolica
    lag_ms: float
    lag_cm: float
    polarity_inverted: bool
    polarity_deg: int               # 0 oppure 180
    xcorr_coeff_at_lag: float       # cross-corr. standard normalizzata al lag (-1..1)
    phat_peak: float                # valore del picco GCC-PHAT (con segno)
    peak_to_sidelobe: float         # |picco| / |massimo secondario| (>1, piu' alto = piu' affidabile)
    at_window_edge: bool            # True se il picco tocca il bordo della lag window
    corr_before: float              # Phase Correlation Score prima
    corr_after: float               # Phase Correlation Score dopo shift + polarita'
    lag_window_samples: tuple[int, int]
    refine: str
    alternatives: list[PeakCandidate] = field(default_factory=list)  # include il principale (rank 1)
    periodicity_ms: float | None = None     # periodo rilevato tra i picchi (riff/armoniche), se presente
    lags: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    curve: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    lag_samples_phat: float | None = None   # picco della sola curva PHAT (stadio A del raffinamento)

    @property
    def correction_samples(self) -> float:
        """Shift da applicare al Target per allinearlo (= -lag)."""
        return -self.lag_samples

    def to_dict(self) -> dict:
        return {
            "sample_rate": self.sample_rate,
            "lag_samples": round(self.lag_samples, 4),
            "lag_samples_int": self.lag_samples_int,
            "lag_samples_parabolic": round(self.lag_samples_parabolic, 4),
            "lag_samples_phat": None if self.lag_samples_phat is None else round(self.lag_samples_phat, 4),
            "lag_ms": round(self.lag_ms, 4),
            "lag_cm": round(self.lag_cm, 2),
            "correction_samples": round(self.correction_samples, 4),
            "polarity_inverted": self.polarity_inverted,
            "polarity_deg": self.polarity_deg,
            "xcorr_coeff_at_lag": round(self.xcorr_coeff_at_lag, 4),
            "phat_peak": round(self.phat_peak, 4),
            "peak_to_sidelobe": (round(self.peak_to_sidelobe, 3)
                                 if np.isfinite(self.peak_to_sidelobe) else None),
            "at_window_edge": self.at_window_edge,
            "corr_before": round(self.corr_before, 4),
            "corr_after": round(self.corr_after, 4),
            "lag_window_samples": list(self.lag_window_samples),
            "refine": self.refine,
            "periodicity_ms": None if self.periodicity_ms is None else round(self.periodicity_ms, 3),
            "alternatives": [c.to_dict() for c in self.alternatives],
            **({"hits": self.hits.to_dict()} if getattr(self, "hits", None) is not None else {}),
        }


def _parabolic_offset(y_m1: float, y0: float, y_p1: float) -> float:
    den = y_m1 - 2.0 * y0 + y_p1
    if den == 0.0:
        return 0.0
    return float(np.clip(0.5 * (y_m1 - y_p1) / den, -0.5, 0.5))


def _peak_to_sidelobe(lags: np.ndarray, curve: np.ndarray, peak_idx: int,
                      exclusion: int) -> float:
    mag = np.abs(curve)
    mask = np.abs(lags - lags[peak_idx]) > exclusion
    if not np.any(mask):
        return float("inf")
    side = float(mag[mask].max())
    return float(mag[peak_idx] / side) if side > 0 else float("inf")


PHAT_DISAGREE_SAMPLES = 1.0   # oltre questa distanza stima fine e picco PHAT "non concordano"


def _refine_peak(cs: _CrossSpectra, lags: np.ndarray, curve: np.ndarray, i_pk: int,
                 lag_lo: int, lag_hi: int, refine: str) -> tuple[float, float, float]:
    """Raffina un picco intero: restituisce (lag_finale, lag_parabolico, lag_stadio_A)."""
    mag = np.abs(curve)
    k_int = int(lags[i_pk])
    if 0 < i_pk < len(lags) - 1:
        para = k_int + _parabolic_offset(mag[i_pk - 1], mag[i_pk], mag[i_pk + 1])
    else:
        para = float(k_int)
    if refine != "sinc":
        return float(para), float(para), float(para)

    def _brent(g, lo, hi, sign):
        res = minimize_scalar(lambda t: -sign * _corr_at(g, cs.nfft, t), bounds=(lo, hi),
                              method="bounded", options={"xatol": 1e-5})
        return float(res.x)

    # stadio A: curva GCC-PHAT continua (picco stretto, sempre ben definito)
    sign_p = 1.0 if curve[i_pk] >= 0 else -1.0
    t_phat = _brent(cs.g_phat, max(float(lag_lo), k_int - 1.0),
                    min(float(lag_hi), k_int + 1.0), sign_p)
    # stadio B: pesatura morbida (bias minimo) su +-4 campioni dal picco intero
    #           (con target a banda stretta o segnali a righe armoniche il picco
    #           PHAT e' largo/rumoroso e puo' stare a 2-3 campioni dal vero massimo);
    #           accettata solo se e' un massimo INTERNO e vicino allo stadio A,
    #           altrimenti (picchi deboli/curva monotona) resta lo stadio A
    lo = max(float(lag_lo), k_int - 4.0)
    hi = min(float(lag_hi), k_int + 4.0)
    sign_r = 1.0 if _corr_at(cs.g_refine, cs.nfft, t_phat) >= 0 else -1.0
    grid = np.linspace(lo, hi, int(round((hi - lo) * 8)) + 1)
    vals = np.array([sign_r * _corr_at(cs.g_refine, cs.nfft, t) for t in grid])
    j = int(np.argmax(vals))
    if 0 < j < len(grid) - 1:
        t_soft = _brent(cs.g_refine, grid[j - 1], grid[j + 1], sign_r)
        if abs(t_soft - t_phat) <= 3.5:
            return t_soft, float(para), t_phat
    return t_phat, float(para), t_phat


class _FullCorrelation:
    """Correlazione di fase sull'intero file a lag arbitrari (una sola FFT)."""

    def __init__(self, ref: np.ndarray, tgt: np.ndarray, max_abs_lag: int):
        n = ref.shape[0]
        self.nfft = sfft.next_fast_len(n + max_abs_lag + 1, real=True)
        g = np.conj(sfft.rfft(ref, n=self.nfft)) * sfft.rfft(tgt, n=self.nfft)
        g[0] = 0.0
        if self.nfft % 2 == 0:
            g[-1] = 0.0
        self.g = g
        self.norm = float(np.sqrt(np.dot(ref, ref) * np.dot(tgt, tgt)))

    def __call__(self, lag: float) -> float:
        if self.norm <= 0:
            return 0.0
        return float(np.clip(_corr_at(self.g, self.nfft, lag) / self.norm, -1.0, 1.0))


def correlation_at_lag(ref: np.ndarray, tgt: np.ndarray, lag: float) -> float:
    """Phase Correlation Score (intero file) se il Target viene anticipato di `lag` campioni."""
    ref_m, tgt_m = to_mono(ref), to_mono(tgt)
    return _FullCorrelation(ref_m, tgt_m, int(np.ceil(abs(lag))) + 1)(lag)


def detect_periodicity(main_lag: float, other_lags: Sequence[float], min_period: float,
                       max_multiple: int = 4, tolerance: float = 0.03) -> float | None:
    """
    Se i picchi alternativi cadono a multipli (+-1..+-max_multiple) di uno stesso
    periodo T >= min_period rispetto al principale, restituisce T in campioni:
    tipico di riff/palm mute o armoniche stazionarie (chitarra/basso).
    Servono multipli diversi in modulo (es. +1 e +2) oppure almeno 3 picchi:
    due soli picchi a +-T sono anche la firma delle riflessioni di una stanza.
    """
    offs = [x - main_lag for x in other_lags]
    # dal periodo piu' lungo al piu' corto: T/2 spiegherebbe gli stessi picchi
    cands = sorted((abs(o) / k for o in offs for k in range(1, max_multiple + 1)
                    if abs(o) / k >= min_period), reverse=True)
    for t in cands:
        multiples = []
        for o in offs:
            q = int(round(o / t))
            if 1 <= abs(q) <= max_multiple and abs(o - q * t) <= max(2.0, tolerance * t):
                multiples.append(q)
        if len(multiples) >= 3 or len({abs(m) for m in multiples}) >= 2:
            # periodo raffinato: media pesata degli scarti normalizzati
            est = [o / round(o / t) for o in offs
                   if 1 <= abs(round(o / t)) <= max_multiple and abs(o - round(o / t) * t) <= max(2.0, tolerance * t)]
            return float(np.mean(est))
    return None


def analyze_pair(ref: np.ndarray, tgt: np.ndarray, sample_rate: int, *,
                 lag_min_ms: float = -25.0, lag_max_ms: float = 60.0,
                 segments: Iterable[tuple[int, int]] | None = None,
                 refine: str = "sinc", phat_beta: float = 1.0,
                 taper: float = 0.1, refine_beta: float = 0.3,
                 force_polarity: bool | None = None,
                 n_alternatives: int = 5, alt_min_separation_ms: float = 0.5,
                 alt_min_strength: float = 0.15) -> AlignmentResult:
    """
    Stima offset, polarita' e correlazione di fase di `tgt` rispetto a `ref`.

    Parametri
    ---------
    lag_min_ms, lag_max_ms : lag window (es. drums -25..+60, guitar-bass -15..+30)
    segments  : lista opzionale di (start, end) in campioni sul Reference
    refine    : "sinc" (default, massimizza la correlazione continua) oppure
                "parabolic" (solo interpolazione parabolica a 3 punti)
    phat_beta : esponente della pesatura PHAT per la DETEZIONE del picco
                (1.0 = PHAT classica: picco stretto, robusto a riverbero/bleed)
    refine_beta : esponente PHAT-beta usato per il RAFFINAMENTO sub-sample.
                La PHAT piena da' peso unitario anche alle bande con solo
                rumore e introduce un bias di qualche centesimo di campione;
                con beta ~0.3 le bande vuote pesano poco -> bias ~1e-3 campioni.
    force_polarity : None = automatica; True/False forza inversione si'/no
    n_alternatives : quanti picchi riportare in `alternatives` (principale incluso)
    alt_min_separation_ms : distanza minima tra due picchi distinti
    alt_min_strength : forza minima di un picco alternativo rispetto al principale
    """
    if refine not in ("sinc", "parabolic"):
        raise ValueError("refine deve essere 'sinc' o 'parabolic'")
    ref_m = to_mono(ref)
    tgt_m = to_mono(tgt)
    seg_list = _validate_segments(segments, ref_m.shape[0])

    lag_lo = int(np.ceil(ms_to_samples(lag_min_ms, sample_rate)))
    lag_hi = int(np.floor(ms_to_samples(lag_max_ms, sample_rate)))
    if lag_hi - lag_lo < 2:
        raise ValueError("Lag window troppo stretta per questo sample rate")

    lags, curve, cs = gcc_phat(ref_m, tgt_m, lag_lo, lag_hi, segments=seg_list,
                               phat_beta=phat_beta, taper=taper,
                               refine_beta=refine_beta)

    mag = np.abs(curve)
    i_pk = int(np.argmax(mag))
    k_int = int(lags[i_pk])
    at_edge = i_pk <= 1 or i_pk >= len(lags) - 2

    # 1-2) parabolica + raffinamento sub-sample
    lag, para, lag_phat = _refine_peak(cs, lags, curve, i_pk, lag_lo, lag_hi, refine)

    # 3) polarita' = segno della cross-correlazione standard al lag rilevato
    r_std = _corr_at(cs.g_raw, cs.nfft, lag)
    denom = np.sqrt(cs.energy_ref * _target_energy(tgt_m, seg_list, lag, taper))
    xcoef = float(np.clip(r_std / denom, -1.0, 1.0)) if denom > 0 else 0.0
    inverted = bool(r_std < 0) if force_polarity is None else bool(force_polarity)

    phat_peak = _corr_at(cs.g_phat, cs.nfft, lag)
    exclusion = max(3, int(round(ms_to_samples(0.25, sample_rate))))
    psr = _peak_to_sidelobe(lags, curve, i_pk, exclusion)

    corr_before = phase_correlation(ref_m, tgt_m)
    aligned = shift_signal(tgt_m, -lag)
    if inverted:
        aligned = -aligned
    corr_after = phase_correlation(ref_m, aligned)

    # 4) picchi alternativi (Stadio 3.3)
    alternatives: list[PeakCandidate] = []
    periodicity = None
    if n_alternatives > 0:
        full = _FullCorrelation(ref_m, tgt_m, max(abs(lag_lo), abs(lag_hi)))
        sep = max(2, int(round(ms_to_samples(alt_min_separation_ms, sample_rate))))
        idx, _ = find_peaks(np.concatenate([[0.0], mag, [0.0]]), distance=sep,
                            height=alt_min_strength * mag[i_pk])
        idx = idx - 1
        idx = [int(i) for i in idx[np.argsort(-mag[idx])] if abs(int(lags[i]) - k_int) > sep]
        chosen = [i_pk] + idx[:max(0, n_alternatives - 1)]
        for rank, i in enumerate(chosen, start=1):
            if i == i_pk:
                c_lag = lag
            else:
                c_lag, _, _ = _refine_peak(cs, lags, curve, i, lag_lo, lag_hi, refine)
            c_inv = bool(_corr_at(cs.g_raw, cs.nfft, c_lag) < 0)
            if i == i_pk:
                c_inv = inverted
                c_corr = corr_after
            else:
                c_corr = full(c_lag) * (-1.0 if c_inv else 1.0)
            alternatives.append(PeakCandidate(
                rank=rank, lag_samples=c_lag, lag_ms=samples_to_ms(c_lag, sample_rate),
                lag_cm=samples_to_cm(c_lag, sample_rate),
                strength=float(mag[i] / mag[i_pk]) if mag[i_pk] > 0 else 0.0,
                polarity_inverted=c_inv, corr_if_applied=float(c_corr),
                offset_from_main_ms=samples_to_ms(c_lag - lag, sample_rate)))
        # la stima fine (pesatura morbida) si e' allontanata dal picco PHAT puro:
        # i due criteri non concordano (tipico di microfoni con risposte diverse),
        # quindi il picco PHAT puro diventa un'alternativa selezionabile (#2)
        if abs(lag - lag_phat) > PHAT_DISAGREE_SAMPLES:
            p_inv = bool(_corr_at(cs.g_raw, cs.nfft, lag_phat) < 0)
            alternatives.insert(1, PeakCandidate(
                rank=2, lag_samples=lag_phat, lag_ms=samples_to_ms(lag_phat, sample_rate),
                lag_cm=samples_to_cm(lag_phat, sample_rate),
                strength=float(abs(_corr_at(cs.g_phat, cs.nfft, lag_phat)) / mag[i_pk]) if mag[i_pk] > 0 else 0.0,
                polarity_inverted=p_inv,
                corr_if_applied=float(full(lag_phat) * (-1.0 if p_inv else 1.0)),
                offset_from_main_ms=samples_to_ms(lag_phat - lag, sample_rate),
                note="PHAT puro"))
            for r, c in enumerate(alternatives, start=1):
                c.rank = r
        t = detect_periodicity(lag, [c.lag_samples for c in alternatives[1:] if not c.note],
                               min_period=ms_to_samples(2.0, sample_rate))
        periodicity = None if t is None else samples_to_ms(t, sample_rate)

    return AlignmentResult(
        sample_rate=int(sample_rate),
        lag_samples=lag,
        lag_samples_int=k_int,
        lag_samples_parabolic=float(para),
        lag_samples_phat=float(lag_phat),
        lag_ms=samples_to_ms(lag, sample_rate),
        lag_cm=samples_to_cm(lag, sample_rate),
        polarity_inverted=inverted,
        polarity_deg=180 if inverted else 0,
        xcorr_coeff_at_lag=xcoef,
        phat_peak=float(phat_peak),
        peak_to_sidelobe=psr,
        at_window_edge=bool(at_edge),
        corr_before=corr_before,
        corr_after=corr_after,
        lag_window_samples=(lag_lo, lag_hi),
        refine=refine,
        alternatives=alternatives,
        periodicity_ms=periodicity,
        lags=lags,
        curve=curve,
    )


def apply_alignment(tgt: np.ndarray, result: AlignmentResult) -> np.ndarray:
    """Applica al Target (mono o multicanale) lo shift -lag e l'eventuale inversione."""
    y = shift_signal(tgt, result.correction_samples)
    return -y if result.polarity_inverted else y
