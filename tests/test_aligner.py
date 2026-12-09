"""
Test sintetici della Milestone 1.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aligner as al  # noqa: E402
import synth  # noqa: E402

SR = 48000
DUR = 4.0
N = int(SR * DUR)


# --------------------------------------------------------------------------- #
# Fixture
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def snare_bursts():
    return synth.make_drum_bursts(SR, DUR, kind="snare", seed=3)


@pytest.fixture(scope="module")
def kick_bursts():
    return synth.make_drum_bursts(SR, DUR, kind="kick", seed=4)


@pytest.fixture(scope="module")
def guitar_bursts():
    return synth.make_guitar_bursts(SR, DUR, seed=5)


# --------------------------------------------------------------------------- #
# Conversioni e utility
# --------------------------------------------------------------------------- #
def test_conversions():
    assert al.ms_to_samples(1.0, 48000) == pytest.approx(48.0)
    assert al.samples_to_ms(441, 44100) == pytest.approx(10.0)
    # 1 ms a 343 m/s = 34.3 cm
    assert al.samples_to_cm(48, 48000) == pytest.approx(34.3)


def test_phase_correlation_extremes():
    x = synth.noise(10000, 1.0, seed=1)
    y = synth.noise(10000, 1.0, seed=2)
    assert al.phase_correlation(x, x) == pytest.approx(1.0)
    assert al.phase_correlation(x, -x) == pytest.approx(-1.0)
    assert abs(al.phase_correlation(x, y)) < 0.05
    assert al.phase_correlation(x, 0.001 * x) == pytest.approx(1.0)  # indipendente dal livello
    assert al.phase_correlation(np.zeros(100), np.zeros(100)) == 0.0


# --------------------------------------------------------------------------- #
# Shift
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("d", [0, 1, 37, -5, -1200])
def test_integer_shift_is_bit_exact(d):
    x = synth.noise(5000, 1.0, seed=7)
    y = al.shift_signal(x, d)
    assert y.shape == x.shape
    ref = np.zeros_like(x)
    if d >= 0:
        ref[d:] = x[:len(x) - d]
    else:
        ref[:len(x) + d] = x[-d:]
    assert np.array_equal(y, ref)


def test_shift_preserves_length_mono_and_stereo():
    x = synth.noise(12345, 1.0, seed=8)
    st = np.stack([x, -x], axis=1)
    for d in (12.37, -3.5, 0.25):
        assert al.shift_signal(x, d).shape == x.shape
        ys = al.shift_signal(st, d)
        assert ys.shape == st.shape
        # stesso identico shift su entrambi i canali (stereo link)
        assert np.allclose(ys[:, 0], -ys[:, 1])


def test_fractional_shift_matches_analytic_delay(snare_bursts):
    clean = synth.render(snare_bursts, SR, N, 0.0)
    for d in (0.5, 12.37, -7.81):
        analytic = synth.render(snare_bursts, SR, N, d)
        shifted = al.shift_signal(clean, d)
        err = np.max(np.abs(shifted - analytic)) / np.max(np.abs(analytic))
        assert err < 1e-3, f"errore relativo {err:.2e} per d={d}"


def test_fractional_shift_is_allpass(snare_bursts):
    """Lo shift frazionario non deve cambiare l'energia (modulo spettrale = 1)."""
    x = synth.render(snare_bursts, SR, N, 0.0)
    y = al.shift_signal(x, 3.3)
    assert np.dot(y, y) / np.dot(x, x) == pytest.approx(1.0, abs=1e-4)


def test_shift_roundtrip(guitar_bursts):
    x = synth.render(guitar_bursts, SR, N, 0.0)
    back = al.shift_signal(al.shift_signal(x, 9.73), -9.73)
    assert np.max(np.abs(back - x)) < 1e-6 * np.max(np.abs(x)) + 1e-9


# --------------------------------------------------------------------------- #
# Stima del ritardo - batteria
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("delay", [37.0, 12.37, -5.6, 0.85, 148.8])
def test_drum_delay_estimation(snare_bursts, delay):
    ref = synth.render(snare_bursts, SR, N, 0.0) + synth.noise(N, 1e-4, 10)
    tgt = synth.render(snare_bursts, SR, N, delay) + synth.noise(N, 1e-4, 11)
    r = al.analyze_pair(ref, tgt, SR, lag_min_ms=-25, lag_max_ms=60)
    assert r.lag_samples == pytest.approx(delay, abs=0.02)
    assert not r.polarity_inverted
    assert r.corr_after > 0.99
    assert r.corr_after >= r.corr_before - 1e-9
    assert not r.at_window_edge


def test_snare_bottom_inverted_polarity(snare_bursts, kick_bursts):
    """Snare Bottom: polarita' invertita, timbro diverso (piu' cordiera), bleed di cassa."""
    delay = 4.37
    ref = synth.render(snare_bursts, SR, N, 0.0) + 0.15 * synth.render(kick_bursts, SR, N, 20.0)
    bottom = -synth.zero_phase_band(synth.render(snare_bursts, SR, N, delay), SR, 300, None, order=2)
    bottom += 0.25 * synth.render(kick_bursts, SR, N, 31.0) + synth.noise(N, 1e-3, 12)
    r = al.analyze_pair(ref, bottom, SR)
    assert r.lag_samples == pytest.approx(delay, abs=0.1)
    assert r.polarity_inverted and r.polarity_deg == 180
    assert r.corr_before < 0.2
    assert r.corr_after > r.corr_before
    assert r.corr_after > 0.5


def test_overhead_with_bleed_and_noise(snare_bursts, kick_bursts):
    """Overhead: 3.1 ms dopo lo snare, passa-alto, cassa forte in bleed, rumore."""
    delay = al.ms_to_samples(3.1, SR)
    ref = synth.render(snare_bursts, SR, N, 0.0) + 0.1 * synth.render(kick_bursts, SR, N, 25.0)
    oh = synth.zero_phase_band(synth.render(snare_bursts, SR, N, delay), SR, 150, 16000)
    oh += 0.5 * synth.render(kick_bursts, SR, N, delay + 60.0) + synth.noise(N, 5e-3, 13)
    r = al.analyze_pair(ref, oh, SR, lag_min_ms=-25, lag_max_ms=60)
    assert r.lag_ms == pytest.approx(3.1, abs=0.01)
    assert r.lag_cm == pytest.approx(3.1 * 34.3, abs=0.5)
    assert not r.polarity_inverted


# --------------------------------------------------------------------------- #
# Stima del ritardo - chitarra / basso
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("delay_ms", [2.73, 0.4, 7.9])
def test_guitar_di_plus_cab(guitar_bursts, delay_ms):
    """DI + mic sul cabinet: banda limitata dal cono, riff periodico, rumore d'ampli."""
    delay = al.ms_to_samples(delay_ms, SR)
    di = synth.render(guitar_bursts, SR, N, 0.0) + synth.noise(N, 1e-4, 20)
    cab = synth.zero_phase_band(synth.render(guitar_bursts, SR, N, delay), SR, 90, 5000)
    cab += synth.noise(N, 2e-3, 21)
    r = al.analyze_pair(di, cab, SR, lag_min_ms=-15, lag_max_ms=30)
    assert r.lag_ms == pytest.approx(delay_ms, abs=0.001)  # 0.05 campioni
    assert not r.polarity_inverted
    assert r.corr_after > r.corr_before
    assert r.corr_after > 0.9


def test_guitar_two_mics_inverted_subsample(guitar_bursts):
    """Due mic sullo stesso cono: ritardo sub-sample e polarita' invertita."""
    delay = 0.37
    m1 = synth.zero_phase_band(synth.render(guitar_bursts, SR, N, 0.0), SR, 70, 7000)
    m2 = -0.6 * synth.zero_phase_band(synth.render(guitar_bursts, SR, N, delay), SR, 120, 4500)
    m1 += synth.noise(N, 1e-3, 22)
    m2 += synth.noise(N, 1e-3, 23)
    r = al.analyze_pair(m1, m2, SR, lag_min_ms=-15, lag_max_ms=30)
    assert r.lag_samples == pytest.approx(delay, abs=0.05)
    assert r.polarity_inverted
    assert r.corr_after > 0.8   # ideale ~0.846: i due mic hanno bande diverse


# --------------------------------------------------------------------------- #
# Robustezza, sample rate, segmenti, refine
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sr", [44100, 96000])
def test_other_sample_rates(sr):
    n = int(sr * 2.0)
    b = synth.make_drum_bursts(sr, 2.0, kind="snare", seed=9)
    delay = al.ms_to_samples(1.234, sr)
    r = al.analyze_pair(synth.render(b, sr, n), synth.render(b, sr, n, delay), sr)
    assert r.lag_ms == pytest.approx(1.234, abs=0.001)
    assert r.sample_rate == sr


def test_parabolic_refine_close(snare_bursts):
    ref = synth.render(snare_bursts, SR, N)
    tgt = synth.render(snare_bursts, SR, N, 12.37)
    r = al.analyze_pair(ref, tgt, SR, refine="parabolic")
    assert r.lag_samples == pytest.approx(12.37, abs=0.25)
    assert r.lag_samples_int in (12, 13)


def test_segments_analysis(snare_bursts):
    ref = synth.render(snare_bursts, SR, N)
    tgt = synth.render(snare_bursts, SR, N, 20.5)
    segs = [(int((b.t0 - 0.005) * SR), int((b.t0 + 0.08) * SR)) for b in snare_bursts]
    r = al.analyze_pair(ref, tgt, SR, segments=segs)
    assert r.lag_samples == pytest.approx(20.5, abs=0.05)


def test_delay_outside_window_flags_edge(snare_bursts):
    ref = synth.render(snare_bursts, SR, N)
    tgt = synth.render(snare_bursts, SR, N, al.ms_to_samples(8.0, SR))
    r = al.analyze_pair(ref, tgt, SR, lag_min_ms=-2, lag_max_ms=2)
    assert r.at_window_edge


def test_stereo_target_and_apply_alignment(snare_bursts):
    ref = synth.render(snare_bursts, SR, N)
    left = synth.render(snare_bursts, SR, N, 50.25)
    right = 0.8 * synth.render(snare_bursts, SR, N, 50.25)
    st = np.stack([left, right], axis=1)
    r = al.analyze_pair(ref, st, SR)
    assert r.lag_samples == pytest.approx(50.25, abs=0.02)
    out = al.apply_alignment(st, r)
    assert out.shape == st.shape
    assert al.phase_correlation(ref, out[:, 0]) > 0.999
    assert al.phase_correlation(ref, out[:, 1]) > 0.999


def test_force_polarity(snare_bursts):
    ref = synth.render(snare_bursts, SR, N)
    tgt = synth.render(snare_bursts, SR, N, 3.0)
    r = al.analyze_pair(ref, tgt, SR, force_polarity=True)
    assert r.polarity_inverted and r.corr_after < -0.99


def test_errors():
    with pytest.raises(ValueError):
        al.analyze_pair(np.zeros(1000), np.zeros(1001), SR)
    with pytest.raises(ValueError):
        al.analyze_pair(np.zeros(48000), np.zeros(48000), SR)  # silenzio
    with pytest.raises(ValueError):
        al.analyze_pair(np.ones(48000), np.ones(48000), SR, refine="cubic")


def test_report_dict_is_json_serializable(snare_bursts):
    import json
    ref = synth.render(snare_bursts, SR, N)
    r = al.analyze_pair(ref, synth.render(snare_bursts, SR, N, 7.5), SR)
    d = json.loads(json.dumps(r.to_dict()))
    assert d["polarity_deg"] == 0 and d["correction_samples"] == pytest.approx(-7.5, abs=0.02)
