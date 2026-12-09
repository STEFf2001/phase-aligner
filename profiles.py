"""
profiles.py - Profili di analisi `drums` e `guitar-bass`.

Ogni profilo definisce:
  * la lag window di default (ms)
  * i parametri di rilevamento attacchi e di gating anti-bleed (Stadio 2)
  * la geometria delle finestre di analisi attorno a ogni attacco
  * la pesatura GCC-PHAT
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    # Lag window (ms): lag>0 = Target in ritardo sul Reference
    lag_min_ms: float
    lag_max_ms: float
    # Inviluppo del Reference
    hop_ms: float            # passo dell'inviluppo energetico
    frame_ms: float          # finestra di smoothing dell'inviluppo
    rise_ms: float           # intervallo su cui si misura la salita di livello
    min_rise_db: float       # salita minima per considerare un attacco
    gate_db: float           # livello minimo dell'attacco rispetto al massimo del Reference (anti-bleed)
    min_spacing_ms: float    # distanza minima tra due attacchi
    # Finestra sul Reference: [onset - pre_ms, onset + body_ms]
    # (il Target viene letto esteso della lag window)
    pre_ms: float
    body_ms: float
    max_windows: int         # numero massimo di finestre (le piu' forti)
    min_windows: int         # sotto questa soglia si usa l'intero file
    target_gate_db: float    # scarta finestre in cui il Target e' quasi muto (rispetto al suo massimo)
    # Stima
    phat_beta: float
    refine_beta: float
    low_confidence_psr: float  # PSR sotto cui la stima e' segnalata come poco affidabile
    # Picchi alternativi (Stadio 3.3)
    alt_min_separation_ms: float   # distanza minima tra due picchi distinti
    alt_min_strength: float        # forza minima rispetto al picco principale
    # Ottimizzazione di fase all-pass (Stadio 5)
    spectral_f_lo: float
    spectral_f_hi: float

    def to_dict(self) -> dict:
        return asdict(self)

    def with_overrides(self, **kw) -> "Profile":
        clean = {k: v for k, v in kw.items() if v is not None}
        return replace(self, **clean) if clean else self


DRUMS = Profile(
    name="drums",
    description=("Transienti impulsivi brevi, bleed tra i microfoni del kit. "
                 "Finestre corte attorno agli attacchi forti del Reference; "
                 "gli attacchi deboli (tipicamente bleed) vengono scartati."),
    lag_min_ms=-25.0,
    lag_max_ms=60.0,
    hop_ms=1.0,
    frame_ms=3.0,
    rise_ms=8.0,
    min_rise_db=9.0,
    gate_db=-20.0,
    min_spacing_ms=50.0,
    pre_ms=3.0,
    body_ms=45.0,
    max_windows=64,
    min_windows=3,
    target_gate_db=-45.0,
    phat_beta=1.0,
    refine_beta=0.3,
    low_confidence_psr=1.5,
    alt_min_separation_ms=0.5,
    alt_min_strength=0.15,
    spectral_f_lo=30.0,
    spectral_f_hi=800.0,
)

GUITAR_BASS = Profile(
    name="guitar-bass",
    description=("Segnali continui (sustain, palm mute, armoniche dense). "
                 "Finestre centrate sugli attacchi/variazioni di inviluppo per "
                 "rompere la periodicita' del riff; lag window piu' stretta per "
                 "non agganciare multipli del periodo fondamentale."),
    lag_min_ms=-15.0,
    lag_max_ms=30.0,
    hop_ms=1.0,
    frame_ms=5.0,
    rise_ms=15.0,
    min_rise_db=4.0,
    gate_db=-24.0,
    min_spacing_ms=80.0,
    pre_ms=5.0,
    body_ms=90.0,
    max_windows=48,
    min_windows=3,
    target_gate_db=-45.0,
    phat_beta=1.0,
    refine_beta=0.3,
    low_confidence_psr=1.3,
    alt_min_separation_ms=0.5,
    alt_min_strength=0.15,
    spectral_f_lo=40.0,
    spectral_f_hi=1500.0,
)

PROFILES = {p.name: p for p in (DRUMS, GUITAR_BASS)}


def get_profile(name: str) -> Profile:
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(f"Profilo sconosciuto '{name}'. Disponibili: {', '.join(PROFILES)}") from None
