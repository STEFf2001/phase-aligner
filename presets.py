"""
presets.py - Configurazioni pronte (Milestone 5).

Preset "Layering DI + ampli" per chitarra/basso con DI e uno o piu' ampli
(veri, profili NAM o IR):
  * Reference = DI, riconosciuta dal nome (DI, Direct, D.I., Dry...);
  * all-pass attivo fino a 4 sezioni con limite di smearing;
  * criterio "miglior correlazione" per la scelta del picco.
Con `amps_only=True` ("ottimizza la somma dei soli ampli", per quando la DI
non va nel mix) il Reference diventa l'ampli piu' forte: gli altri ampli si
allineano a lui e la DI viene comunque allineata, come Target.
"""

from __future__ import annotations

import re

import numpy as np

from audio_io import AudioTrack, SessionError
from batch import SessionConfig

DI_PATTERN = re.compile(r"(^|[^a-z])(di|d\.i\.?|direct|dry)([^a-z]|$)",
                        re.IGNORECASE)

LAYERING_DEFAULTS = dict(mode="guitar-bass", spectral_phase=True, spectral_max_sections=4,
                         spectral_max_smear_ms=1.5, peak_select="corr")


def find_di(tracks: list[AudioTrack]) -> AudioTrack | None:
    """La traccia DI riconosciuta dal nome (la prima), oppure None."""
    for t in tracks:
        if DI_PATTERN.search(t.stem.replace("_", " ")):
            return t
    return None


def _rms(t: AudioTrack) -> float:
    return float(np.sqrt(np.mean(t.mono ** 2)))


def layering_config(tracks: list[AudioTrack], *, amps_only: bool = False,
                    reference: str | None = None, **overrides) -> tuple[SessionConfig, str]:
    """
    Restituisce (config, spiegazione). `reference` (facoltativo) forza la DI
    o l'ampli di riferimento quando il nome non basta.
    """
    if len(tracks) < 2:
        raise SessionError("Il preset richiede almeno due tracce (DI + ampli)")
    di = None
    if reference and not amps_only:
        di = next((t for t in tracks if t.name == reference or t.stem == reference), None)
    di = di or find_di(tracks)
    if amps_only:
        amps = [t for t in tracks if di is None or t.name != di.name]
        if reference:
            ref = next((t for t in amps if t.name == reference or t.stem == reference), None)
            if ref is None:
                raise SessionError(f"Ampli di riferimento '{reference}' non trovato")
        else:
            ref = max(amps, key=_rms)
        why = (f"somma dei soli ampli: Reference = {ref.name} (ampli "
               f"{'scelto' if reference else 'piu forte'}); "
               + (f"la DI {di.name} viene allineata come Target" if di else "nessuna DI riconosciuta"))
    else:
        if di is None:
            raise SessionError("DI non riconosciuta dal nome (es. 'Gtr_DI.wav'): sceglila come "
                               "Reference oppure rinomina il file")
        ref = di
        why = f"Reference = DI ({di.name}); gli ampli si allineano alla DI"
    cfg = SessionConfig(reference=ref.name, **{**LAYERING_DEFAULTS, **overrides})
    return cfg, why
