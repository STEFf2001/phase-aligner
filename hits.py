"""
hits.py - ritardo e polarita' fra due microfoni misurati COLPO PER COLPO.

Su materiale vero (rientri, stanza, piatti) una sola correlazione su tutte le
finestre insieme da' spesso un picco poco netto, anche quando il ritardo e'
chiarissimo. Qui ogni colpo e' misurato da solo; poi si guarda quanti colpi
sono d'accordo:

    est = hit_lags(close, overhead, colpi_del_close_mic, sr, (-5, 60))
    est.lag_samples     # ritardo dell'overhead rispetto al close mic (>0 = in ritardo)
    est.agree           # frazione dei colpi entro +-0.25 ms dalla mediana
    est.reliable        # abbastanza colpi concordi, polarita' netta

Il valore finale e' raffinato sotto il campione sommando le curve dei colpi
concordi (stessa polarita') e interpolando il picco.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.signal as sps

import aligner as al

PRE_MS = 2.0          # finestra sul colpo: da 2 ms prima ...
POST_MS = 25.0        # ... a 25 ms dopo l'attacco (suono diretto, prime riflessioni escluse)
MIN_COHERENCE = 0.3   # colpi con correlazione piu' bassa non contano (rumore, colpi coperti)
AGREE_MS = 0.25       # colpi "d'accordo": entro +-0.25 ms dalla mediana
MIN_AGREE = 0.5       # affidabile: almeno meta' dei colpi utili d'accordo ...
MIN_HITS = 6          # ... e almeno 6 colpi
MIN_POLARITY = 0.75   # polarita' netta: almeno 3 colpi su 4 con lo stesso segno
MAX_HITS = 400
EST_BAND_HZ = (150.0, 6000.0)   # banda per la stima: attacchi, niente rimbombo di stanza


@dataclass
class HitEstimate:
    lag_samples: float        # ritardo di b rispetto ad a (>0 = b in ritardo)
    inverted: bool            # b con polarita' opposta ad a
    hits: int                 # colpi misurati
    usable: int               # colpi con correlazione sufficiente
    agreeing: int             # colpi utili entro +-AGREE_MS dalla mediana
    polarity_share: float     # frazione dei colpi concordi con la polarita' scelta
    coherence: float          # correlazione mediana dei colpi concordi (0..1)
    spread_ms: float          # scarto interquartile dei ritardi dei colpi utili
    sample_rate: int

    @property
    def agree(self) -> float:
        return self.agreeing / self.usable if self.usable else 0.0

    @property
    def reliable(self) -> bool:
        return (self.agreeing >= MIN_HITS and self.agree >= MIN_AGREE
                and self.polarity_share >= MIN_POLARITY)

    @property
    def lag_ms(self) -> float:
        return al.samples_to_ms(self.lag_samples, self.sample_rate)

    def to_dict(self) -> dict:
        return {"lag_ms": round(self.lag_ms, 4), "inverted": self.inverted, "hits": self.hits,
                "usable": self.usable, "agreeing": self.agreeing, "agree": round(self.agree, 3),
                "polarity_share": round(self.polarity_share, 3), "coherence": round(self.coherence, 3),
                "spread_ms": round(self.spread_ms, 4), "reliable": self.reliable}

    def describe(self) -> str:
        return (f"{self.agreeing}/{self.usable} colpi d'accordo entro +-{AGREE_MS:g} ms"
                f" ({self.agree:.0%}), polarita' {'180' if self.inverted else '0'}° su "
                f"{self.polarity_share:.0%}")


def bandpass(x: np.ndarray, sr: int, band: tuple[float, float] | None = EST_BAND_HZ) -> np.ndarray:
    return x if band is None else _bandpass(x, sr, band)


def _bandpass(x: np.ndarray, sr: int, band: tuple[float, float]) -> np.ndarray:
    lo, hi = band
    hi = min(hi, 0.45 * sr)
    sos = sps.butter(4, [lo, hi], btype="band", fs=sr, output="sos")
    return sps.sosfiltfilt(sos, np.asarray(x, dtype=np.float64))   # float32: percorso lento


def hit_lags(a: np.ndarray, b: np.ndarray, hits, sr: int, lag_ms: tuple[float, float],
             band: tuple[float, float] | None = EST_BAND_HZ, prefiltered: bool = False) -> HitEstimate:
    """Ritardo di `b` rispetto ad `a`, misurato sui colpi `hits` (istanti in campioni di `a`)."""
    filt = None if (prefiltered or band is None) else sps.butter(
        4, [band[0], min(band[1], 0.45 * sr)], btype="band", fs=sr, output="sos")
    pre, post = int(PRE_MS * 1e-3 * sr), int(POST_MS * 1e-3 * sr)
    lmin, lmax = int(np.floor(lag_ms[0] * 1e-3 * sr)), int(np.ceil(lag_ms[1] * 1e-3 * sr))
    n = min(a.size, b.size)
    hits = np.sort(np.asarray(hits, dtype=np.int64))
    if hits.size > MAX_HITS:
        hits = hits[np.linspace(0, hits.size - 1, MAX_HITS).astype(int)]
    w = pre + post
    keep = (hits - pre + lmin >= 0) & (hits - pre + w + lmax <= n)
    hits = hits[keep]
    if hits.size == 0:
        return HitEstimate(0.0, False, 0, 0, 0, 0.0, 0.0, float("nan"), sr)
    L = w + (lmax - lmin)                       # segmento di b per ogni colpo
    s0 = hits - pre
    if filt is None:
        A = a[(s0[:, None] + np.arange(w)[None, :])]
        B = b[(s0[:, None] + lmin + np.arange(L)[None, :])]
    else:
        # filtro solo sui pezzi attorno ai colpi (con margine): veloce anche su file lunghi
        # e senza i lunghi silenzi delle tracce editate
        P = int(0.03 * sr)
        lo_a = np.maximum(s0 - P, 0)
        lo_b = np.maximum(s0 + lmin - P, 0)
        ia = np.clip(lo_a[:, None] + np.arange(w + 2 * P)[None, :], 0, n - 1)
        ib = np.clip(lo_b[:, None] + np.arange(L + 2 * P)[None, :], 0, n - 1)
        Af = sps.sosfiltfilt(filt, np.asarray(a, float)[ia], axis=1)
        Bf = sps.sosfiltfilt(filt, np.asarray(b, float)[ib], axis=1)
        da, db = (s0 - lo_a), (s0 + lmin - lo_b)
        A = Af[np.arange(len(s0))[:, None], da[:, None] + np.arange(w)[None, :]]
        B = Bf[np.arange(len(s0))[:, None], db[:, None] + np.arange(L)[None, :]]
    nfft = 1 << int(np.ceil(np.log2(L + w)))
    # correlazione di ogni colpo in un colpo solo (FFT a blocchi)
    C = np.fft.irfft(np.fft.rfft(B, nfft) * np.conj(np.fft.rfft(A, nfft)), nfft)[:, :L - w + 1]
    ea = np.einsum("ij,ij->i", A, A)
    cs = np.concatenate([np.zeros((B.shape[0], 1)), np.cumsum(B * B, axis=1)], axis=1)
    eb = cs[:, w:] - cs[:, :-w]
    CN = C / np.sqrt(np.maximum(ea[:, None] * eb, 1e-30))
    CN[ea <= 0] = 0.0
    kbest = np.argmax(np.abs(CN), axis=1)
    peak = CN[np.arange(CN.shape[0]), kbest]
    lags = list(lmin + kbest)
    signs = list(np.sign(peak))
    cohs = list(np.abs(peak))
    curves = CN
    total = len(lags)
    lags_a, signs_a, cohs_a = np.array(lags, float), np.array(signs), np.array(cohs)
    use = cohs_a >= MIN_COHERENCE
    if use.sum() == 0:
        return HitEstimate(0.0, False, total, 0, 0, 0.0, 0.0, float("nan"), sr)
    med = float(np.median(lags_a[use]))
    tol = AGREE_MS * 1e-3 * sr
    ok = use & (np.abs(lags_a - med) <= tol)
    near = use & (np.abs(lags_a - med) <= 4 * tol)
    pos = float(np.mean(signs_a[near] > 0)) if near.any() else 0.5
    inverted = pos < 0.5
    share = 1.0 - pos if inverted else pos
    q1, q3 = np.percentile(lags_a[use], [25, 75])
    # raffinamento: somma delle curve dei colpi concordi, con la polarita' scelta
    sgn = -1.0 if inverted else 1.0
    idx = np.nonzero(ok)[0]
    lag = med
    if idx.size:
        stack = curves[idx].sum(axis=0) * sgn
        k0 = int(round(med - lmin))
        r = max(1, int(round(tol)))
        lo_k, hi_k = max(1, k0 - r), min(stack.size - 2, k0 + r)
        if hi_k >= lo_k:
            k = lo_k + int(np.argmax(stack[lo_k:hi_k + 1]))
            y0, y1, y2 = stack[k - 1], stack[k], stack[k + 1]
            den = y0 - 2 * y1 + y2
            frac = 0.5 * (y0 - y2) / den if den < 0 else 0.0
            lag = lmin + k + float(np.clip(frac, -0.5, 0.5))
    return HitEstimate(float(lag), bool(inverted), total, int(use.sum()), int(ok.sum()), float(share),
                       float(np.median(cohs_a[ok])) if ok.any() else 0.0,
                       float((q3 - q1) / sr * 1e3), sr)


def corr_shifted(ref: np.ndarray, tgt: np.ndarray, lag: float) -> float:
    """phase_correlation(ref, tgt anticipato di `lag` campioni), senza
    ricalcolare lo shift FFT di tutta la traccia: prodotto scalare ai quattro lag
    interi vicini, interpolato (Lagrange cubica) (serve solo per il report)."""
    a = al.to_mono(ref)
    b = al.to_mono(tgt)
    n = a.shape[0]

    def at(k: int) -> float:
        if abs(k) >= n:
            return 0.0
        if k >= 0:
            x, y = a[:n - k], b[k:]
        else:
            x, y = a[-k:], b[:n + k]
        den = np.sqrt(np.dot(x, x) * np.dot(y, y))
        return float(np.dot(x, y) / den) if den > 0.0 and np.isfinite(den) else 0.0

    k0 = int(np.floor(lag))
    f = float(lag - k0)
    if f < 1e-9:
        c = at(k0)
    else:   # Lagrange a 4 punti (k0-1 .. k0+2)
        cm, c0, c1, c2 = (at(k0 + d) for d in (-1, 0, 1, 2))
        c = (-f * (f - 1) * (f - 2) / 6 * cm + (f + 1) * (f - 1) * (f - 2) / 2 * c0
             - (f + 1) * f * (f - 2) / 2 * c1 + (f + 1) * f * (f - 1) / 6 * c2)
    return float(np.clip(c, -1.0, 1.0))


def as_alignment_result(est: HitEstimate, ref: np.ndarray, tgt: np.ndarray,
                        lag_window: tuple[int, int]) -> al.AlignmentResult:
    """Per il report: la stima colpo per colpo nella forma di analyze_pair
    (ref = traccia rispetto a cui si misura, tgt = traccia da spostare)."""
    sr = est.sample_rate
    sgn = -1.0 if est.inverted else 1.0
    before = al.phase_correlation(ref, tgt)
    after = sgn * corr_shifted(ref, tgt, est.lag_samples)
    cand = al.PeakCandidate(1, est.lag_samples, al.samples_to_ms(est.lag_samples, sr),
                            al.samples_to_cm(est.lag_samples, sr), 1.0, est.inverted,
                            after, 0.0)
    r = al.AlignmentResult(
        sample_rate=sr, lag_samples=est.lag_samples, lag_samples_int=int(round(est.lag_samples)),
        lag_samples_parabolic=est.lag_samples, lag_ms=al.samples_to_ms(est.lag_samples, sr),
        lag_cm=al.samples_to_cm(est.lag_samples, sr), polarity_inverted=est.inverted,
        polarity_deg=180 if est.inverted else 0, xcorr_coeff_at_lag=sgn * est.coherence,
        phat_peak=sgn * est.coherence, peak_to_sidelobe=float("nan"), at_window_edge=False,
        corr_before=before, corr_after=after, lag_window_samples=lag_window, refine="colpi",
        alternatives=[cand])
    r.hits = est
    return r
