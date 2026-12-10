"""
spectral.py - Stadio 5: ottimizzazione della fase basse/medie con all-pass IIR.

Dopo l'allineamento temporale resta spesso una differenza di fase che dipende
dalla frequenza (risonanze del fusto, passa-alto del cono, distanza critica
del microfono...): il tempo e' giusto sui transienti ma le basse si
cancellano in parte. Un filtro all-pass ha modulo esattamente 1 (nessun
cambio di livello/EQ) e ruota solo la fase; essendo IIR e CAUSALE non
produce pre-ringing sui transienti.

Metodo
------
1. Spettro incrociato medio G(f) = E[X*(f) Y(f)] (Welch) tra Reference e
   Target GIA' allineato nel tempo.
2. La correlazione di fase dopo un all-pass H e':
        corr(H) = Re{ sum_f G(f) H(f) } / sqrt(Ex * Ey)
   (|H| = 1, quindi le energie non cambiano): si puo' valutare in modo
   esatto e velocissimo per migliaia di filtri candidati senza filtrare
   l'audio.
3. Ricerca a griglia su sezioni del 1° ordine (f0) e del 2° ordine (f0, Q)
   nel range di frequenze del profilo, poi raffinamento Nelder-Mead.
   Fino a `max_sections` sezioni in cascata, aggiunte solo se migliorano
   la correlazione di almeno `min_gain`.
4. Verifica finale nel dominio del tempo sull'intero file: se la
   correlazione non migliora davvero, la correzione viene scartata.

Un all-pass puo' solo RITARDARE la fase; un anticipo di fase in banda si
ottiene comunque con una sezione del 2° ordine centrata sotto la banda
(ritardo di quasi 360° = anticipo). Il Reference non viene mai filtrato.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.signal import csd, sosfilt, sosfiltfilt, sosfreqz, butter

import aligner as al


@dataclass(frozen=True)
class AllpassSection:
    order: int                 # 1 o 2
    f0_hz: float
    q: float | None = None     # solo 2° ordine

    def sos(self, sample_rate: int) -> np.ndarray:
        if self.order == 1:
            t = np.tan(np.pi * self.f0_hz / sample_rate)
            c = (t - 1.0) / (t + 1.0)
            return np.array([[c, 1.0, 0.0, 1.0, c, 0.0]])
        w0 = 2 * np.pi * self.f0_hz / sample_rate
        alpha = np.sin(w0) / (2 * self.q)
        cw = np.cos(w0)
        a0 = 1 + alpha
        b = np.array([1 - alpha, -2 * cw, 1 + alpha]) / a0
        a = np.array([1 + alpha, -2 * cw, 1 - alpha]) / a0
        return np.concatenate([b, a])[None, :]

    def label(self) -> str:
        if self.order == 1:
            return f"AP1 {self.f0_hz:.0f} Hz"
        return f"AP2 {self.f0_hz:.0f} Hz Q{self.q:.2f}"

    def to_dict(self) -> dict:
        return {"order": self.order, "f0_hz": round(self.f0_hz, 2),
                "q": None if self.q is None else round(self.q, 3)}


def sections_sos(sections: list[AllpassSection], sample_rate: int) -> np.ndarray:
    if not sections:
        return np.array([[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]])
    return np.concatenate([s.sos(sample_rate) for s in sections], axis=0)


def apply_allpass(x: np.ndarray, sections: list[AllpassSection], sample_rate: int) -> np.ndarray:
    """Filtra (causale) lungo l'asse 0; la lunghezza resta N."""
    x = np.asarray(x, dtype=np.float64)
    if not sections:
        return x.copy()
    return sosfilt(sections_sos(sections, sample_rate), x, axis=0)


SMEAR_FROM_HZ = 200.0   # sopra questa frequenza l'orecchio sente lo "spalmarsi" dei transienti


def max_group_delay_ms(sections: list[AllpassSection], sample_rate: int,
                       f_from: float = SMEAR_FROM_HZ) -> float:
    """Ritardo di gruppo massimo della cascata da f_from Hz in su (misura dello smearing)."""
    if not sections:
        return 0.0
    f = np.geomspace(f_from, 0.45 * sample_rate, 256)
    _, h = sosfreqz(sections_sos(sections, sample_rate), worN=f, fs=sample_rate)
    ph = np.unwrap(np.angle(h))
    gd = -np.gradient(ph, 2 * np.pi * f) * 1000.0
    return float(np.max(gd))


def group_delay_ms(sections: list[AllpassSection], sample_rate: int, freq_hz: float) -> float:
    """Ritardo di gruppo dell'all-pass a una frequenza (ms)."""
    if not sections:
        return 0.0
    f = np.array([freq_hz * 0.999, freq_hz * 1.001])
    _, h = sosfreqz(sections_sos(sections, sample_rate), worN=f, fs=sample_rate)
    ph = np.unwrap(np.angle(h))
    return float(-(ph[1] - ph[0]) / (2 * np.pi * (f[1] - f[0])) * 1000.0)


@dataclass
class SpectralPhaseResult:
    sections: list[AllpassSection] = field(default_factory=list)
    applied: bool = False
    corr_before: float = 0.0           # broadband, dopo il solo allineamento temporale
    corr_after: float = 0.0            # broadband, dopo l'all-pass
    band_corr_before: float = 0.0      # correlazione nella banda basse/medie
    band_corr_after: float = 0.0
    band_hz: tuple[float, float] = (0.0, 0.0)
    group_delay_ms_1k: float = 0.0
    max_group_delay_ms: float = 0.0    # massimo sopra SMEAR_FROM_HZ (smearing)
    reason: str = ""

    @property
    def hf_polarity_flip(self) -> bool:
        """Un numero dispari di sezioni del 1° ordine porta le alte a -180°:
        sopra ~10 x f0 equivale a un'inversione di polarita' dei transienti."""
        return sum(1 for s in self.sections if s.order == 1) % 2 == 1

    def label(self) -> str:
        return " + ".join(s.label() for s in self.sections) if self.sections else "-"

    def to_dict(self) -> dict:
        return {
            "applied": self.applied,
            "sections": [s.to_dict() for s in self.sections],
            "label": self.label(),
            "corr_before": round(self.corr_before, 4),
            "corr_after": round(self.corr_after, 4),
            "band_hz": [round(self.band_hz[0], 1), round(self.band_hz[1], 1)],
            "band_corr_before": round(self.band_corr_before, 4),
            "band_corr_after": round(self.band_corr_after, 4),
            "group_delay_ms_at_1khz": round(self.group_delay_ms_1k, 4),
            "max_group_delay_ms_above_200hz": round(self.max_group_delay_ms, 4),
            "hf_polarity_flip": self.hf_polarity_flip,
            "reason": self.reason,
        }


class _Objective:
    """corr(H) = Re sum(G H) / norm, valutata esattamente sullo spettro di Welch."""

    def __init__(self, refs: list[np.ndarray], tgts: list[np.ndarray], sample_rate: int,
                 nperseg: int):
        self.sr = sample_rate
        kw = dict(fs=sample_rate, nperseg=nperseg, window="hann", scaling="spectrum",
                  detrend=False)
        g_tot = 0.0
        sum_pxx = 0.0
        sum_pyy = 0.0
        for r, t in zip(refs, tgts):
            f, g = csd(r, t, **kw)                 # convenzione scipy: conj(X) * Y
            _, px = csd(r, r, **kw)
            _, py = csd(t, t, **kw)
            g_tot = g_tot + g
            sum_pxx += float(np.real(px).sum())
            sum_pyy += float(np.real(py).sum())
        self.f = f
        self.g = g_tot
        self.norm = float(np.sqrt(sum_pxx * sum_pyy)) or 1.0
        self.w = 2 * np.pi * self.f / sample_rate

    def response(self, sections: list[AllpassSection]) -> np.ndarray:
        if not sections:
            return np.ones_like(self.w, dtype=np.complex128)
        _, h = sosfreqz(sections_sos(sections, self.sr), worN=self.w)
        return h

    def value(self, sections: list[AllpassSection], base: np.ndarray | None = None) -> float:
        h = self.response(sections) if base is None else base * self.response(sections)
        return float(np.real(np.sum(self.g * h)) / self.norm)


def _band_corr(ref: np.ndarray, tgt: np.ndarray, sample_rate: int,
               band: tuple[float, float]) -> float:
    nyq = sample_rate / 2
    lo, hi = band
    sos = butter(4, [max(lo, 5.0) / nyq, min(hi, 0.45 * sample_rate) / nyq],
                 btype="band", output="sos")
    return al.phase_correlation(sosfiltfilt(sos, ref), sosfiltfilt(sos, tgt))


def optimize_allpass(ref: np.ndarray, targets: list[np.ndarray], sample_rate: int, *,
                     f_range: tuple[float, float] = (30.0, 800.0),
                     max_sections: int = 2, min_gain: float = 0.01,
                     allow_first_order: bool = True, q_max: float = 3.0,
                     max_smear_ms: float | None = None) -> SpectralPhaseResult:
    """
    Cerca la cascata di all-pass che, applicata a TUTTI i `targets` (canali
    dello stesso gruppo: stesso filtro per preservare l'immagine stereo),
    massimizza la correlazione con `ref`. I target devono essere gia'
    allineati nel tempo e con la polarita' corretta.

    Vincoli anti-smearing: f0 di ogni sezione dentro `f_range` (le alte e i
    transienti restano intatti) e Q <= `q_max` (niente ringing di fase).
    Con `max_smear_ms` la cascata non puo' superare quel ritardo di gruppo
    sopra SMEAR_FROM_HZ: limite esplicito allo "spalmarsi" dei transienti,
    indispensabile quando si usano 3-4 sezioni.
    """
    ref = al.to_mono(ref)
    tgts = [al.to_mono(t) for t in targets]
    if not np.any(ref) or not any(np.any(t) for t in tgts):
        return SpectralPhaseResult(reason="segnale silenzioso")
    sr = sample_rate
    f_lo, f_hi = float(f_range[0]), float(min(f_range[1], 0.4 * sr))
    nperseg = int(2 ** np.ceil(np.log2(max(4096, sr * 4.0 / max(f_lo, 10.0)))))
    nperseg = min(nperseg, 1 << 16, ref.shape[0])
    obj = _Objective([ref] * len(tgts), tgts, sr, nperseg)

    sections: list[AllpassSection] = []
    base = obj.response([])
    current = obj.value([], base)
    f_grid = np.geomspace(f_lo, f_hi, 32)
    q_grid = np.array([q for q in (0.35, 0.5, 0.71, 1.0, 1.5, 2.2, 3.0) if q <= q_max])

    def smear_ok(extra: list[AllpassSection]) -> bool:
        return max_smear_ms is None or \
            max_group_delay_ms(sections + extra, sr) <= max_smear_ms

    for _ in range(max_sections):
        cands = [AllpassSection(2, f, q) for f in f_grid for q in q_grid]
        if allow_first_order:
            cands += [AllpassSection(1, f) for f in f_grid]
        cands = [c for c in cands if smear_ok([c])]
        if not cands:
            break
        vals = [obj.value([c], base) for c in cands]
        best = cands[int(np.argmax(vals))]
        best_val = float(np.max(vals))

        # raffinamento locale (log f0, log Q)
        if best.order == 2:
            def fun(p):
                f0, q = np.exp(p[0]), np.exp(p[1])
                if not (f_lo <= f0 <= f_hi and 0.2 <= q <= q_max) or \
                        not smear_ok([AllpassSection(2, f0, q)]):
                    return 1e3
                return -obj.value([AllpassSection(2, f0, q)], base)
            res = minimize(fun, x0=[np.log(best.f0_hz), np.log(best.q)], method="Nelder-Mead",
                           options={"xatol": 1e-3, "fatol": 1e-6, "maxiter": 200})
            cand = AllpassSection(2, float(np.exp(res.x[0])), float(np.exp(res.x[1])))
        else:
            def fun(p):
                f0 = np.exp(p[0])
                if not (f_lo <= f0 <= f_hi) or not smear_ok([AllpassSection(1, f0)]):
                    return 1e3
                return -obj.value([AllpassSection(1, f0)], base)
            res = minimize(fun, x0=[np.log(best.f0_hz)], method="Nelder-Mead",
                           options={"xatol": 1e-3, "fatol": 1e-6, "maxiter": 100})
            cand = AllpassSection(1, float(np.exp(res.x[0])))
        cand_val = obj.value([cand], base)
        if cand_val < best_val or not smear_ok([cand]):
            cand, cand_val = best, best_val
        if cand_val - current < min_gain:
            break
        sections.append(cand)
        base = base * obj.response([cand])
        current = cand_val

    band = (f_lo, f_hi)
    result = SpectralPhaseResult(sections=sections, band_hz=band)
    result.corr_before = float(np.mean([al.phase_correlation(ref, t) for t in tgts]))
    result.band_corr_before = float(np.mean([_band_corr(ref, t, sr, band) for t in tgts]))
    if not sections:
        result.corr_after = result.corr_before
        result.band_corr_after = result.band_corr_before
        result.reason = "nessuna rotazione di fase migliora la coerenza"
        return result

    # verifica reale nel dominio del tempo sull'intero file
    filt = [apply_allpass(t, sections, sr) for t in tgts]
    result.corr_after = float(np.mean([al.phase_correlation(ref, t) for t in filt]))
    result.band_corr_after = float(np.mean([_band_corr(ref, t, sr, band) for t in filt]))
    result.group_delay_ms_1k = group_delay_ms(sections, sr, 1000.0)
    result.max_group_delay_ms = max_group_delay_ms(sections, sr)
    if result.corr_after - result.corr_before >= min_gain and \
            result.band_corr_after >= result.band_corr_before:
        result.applied = True
        result.reason = "applicato"
    else:
        result.reason = "scartato: nessun miglioramento reale nel dominio del tempo"
    return result
