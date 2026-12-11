"""
Test della stima colpo per colpo (hits.py) e delle coppie L/R con nomi italiani
o con il numero di traccia davanti.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aligner as al  # noqa: E402
import audio_io  # noqa: E402
import batch  # noqa: E402
import hits  # noqa: E402

SR = 48000


def _hit(rng, n=1200):
    """Colpo sintetico: rumore + corpo a 180 Hz, decadimento esponenziale."""
    t = np.arange(n) / SR
    env = np.exp(-t / 0.012)
    return env * (0.6 * rng.standard_normal(n) + np.sin(2 * np.pi * 180 * t))


def _pair(lag_ms, sign=1.0, n_hits=24, noise=0.02, jitter_ms=0.0, seed=1):
    """a = close mic, b = stesso colpo `lag_ms` dopo (con segno), piu' rumore."""
    rng = np.random.default_rng(seed)
    n = SR * 12
    a = noise * rng.standard_normal(n)
    b = noise * rng.standard_normal(n)
    onsets = []
    for i in range(n_hits):
        p = int(SR * (0.3 + i * 0.45))
        h = _hit(rng)
        a[p:p + h.size] += h
        d = lag_ms + (rng.uniform(-jitter_ms, jitter_ms) if jitter_ms else 0.0)
        q = al.shift_signal(np.pad(h, (0, 400)), d * 1e-3 * SR)
        b[p:p + q.size] += 0.5 * sign * q
        onsets.append(p)
    return a, b, onsets


def test_lag_and_polarity_hit_by_hit():
    a, b, hs = _pair(2.37)
    e = hits.hit_lags(a, b, hs, SR, (-5.0, 10.0))
    assert e.reliable and not e.inverted
    assert e.lag_ms == pytest.approx(2.37, abs=0.01)
    assert e.agree > 0.9 and e.polarity_share == 1.0


def test_inverted_pair():
    a, b, hs = _pair(0.85, sign=-1.0)
    e = hits.hit_lags(a, b, hs, SR, (-5.0, 10.0))
    assert e.reliable and e.inverted
    assert e.lag_ms == pytest.approx(0.85, abs=0.01)


def test_inconsistent_hits_not_reliable():
    # ritardo diverso a ogni colpo (come un ambiente lontano): nessun accordo
    a, b, hs = _pair(20.0, jitter_ms=8.0)
    e = hits.hit_lags(a, b, hs, SR, (-5.0, 40.0))
    assert not e.reliable
    assert "colpi d'accordo" in e.describe()


def test_too_few_hits_not_reliable():
    a, b, hs = _pair(1.0, n_hits=4)
    e = hits.hit_lags(a, b, hs, SR, (-5.0, 10.0))
    assert e.hits == 4 and not e.reliable


def test_alignment_result_matches_estimate():
    a, b, hs = _pair(1.5)
    e = hits.hit_lags(a, b, hs, SR, (-5.0, 10.0))
    r = hits.as_alignment_result(e, a, b, (-240, 480))
    assert r.lag_samples == e.lag_samples and r.refine == "colpi"
    assert r.corr_after > r.corr_before
    assert r.hits is e


@pytest.mark.parametrize("lag", [0.0, 12.0, 37.4, -3.2])
def test_corr_shifted_matches_full_shift(lag):
    rng = np.random.default_rng(3)
    x = np.convolve(rng.standard_normal(SR), np.exp(-np.arange(200) / 20.0))[:SR]
    y = al.shift_signal(x, 20.3) + 0.3 * rng.standard_normal(SR) * 0.01
    exact = al.phase_correlation(x, al.shift_signal(y, -lag))
    assert hits.corr_shifted(x, y, lag) == pytest.approx(exact, abs=0.005)


def _fake(name, ch=1):
    return audio_io.AudioTrack(name, Path(name), SR, 10, ch, "WAV", "PCM_24", "FILE", np.zeros((10, ch)))


def test_italian_pair_names_with_track_numbers():
    tracks = [_fake(n) for n in ("11-OH_DX.wav", "12-OH_SX.wav", "03 Room Sinistra.wav",
                                 "04 Room Destra.wav", "06-SNARE UP.wav", "08-TOM.wav")]
    pairs = batch.find_stereo_pairs(tracks)
    assert ("12-OH_SX.wav", "11-OH_DX.wav") in pairs
    assert ("03 Room Sinistra.wav", "04 Room Destra.wav") in pairs
    assert len(pairs) == 2


def test_kit_flips_only_the_reversed_overhead(tmp_path):
    """Un overhead cablato al contrario (come nella sessione reale): si gira solo quello,
    la coppia si sposta in blocco e l'avviso chiede di verificare a orecchio."""
    import soundfile as sf
    import kit
    import make_test_session as mts
    mts.make_kit(tmp_path)
    p = tmp_path / "OH R.wav"
    x, sr = sf.read(p)
    sf.write(p, -x, sr, subtype="PCM_24")
    s = kit.analyze_kit([audio_io.read_track(f) for f in sorted(tmp_path.glob("*.wav"))], kit.KitConfig())
    left, right = s.decision("OH L.wav"), s.decision("OH R.wav")
    assert right.inverted and not left.inverted
    assert left.applied_lag == right.applied_lag
    assert any("OH R.wav" in w and "polarita'" in w for w in s.warnings)
    assert s.kit.success_low
