"""
Test della Milestone 3: picchi alternativi, periodicita', scelta manuale del
picco, ottimizzazione di fase all-pass.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import json
import os
import sys

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aligner as al  # noqa: E402
import align_cli  # noqa: E402
import audio_io  # noqa: E402
import batch  # noqa: E402
import make_test_session as mts  # noqa: E402
import spectral as sp  # noqa: E402
import synth  # noqa: E402
from audio_io import SessionError  # noqa: E402

SR = 48000
DUR = 4.0
N = int(SR * DUR)


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    return mts.make_all(tmp_path_factory.mktemp("sessions3"))


@pytest.fixture(scope="module")
def kick():
    b = synth.make_drum_bursts(SR, DUR, kind="kick", seed=4)
    return synth.render(b, SR, N) + synth.noise(N, 1e-4, 1)


# --------------------------------------------------------------------------- #
# Picchi alternativi
# --------------------------------------------------------------------------- #
def test_alternative_peaks_find_room_reflections():
    b = synth.make_drum_bursts(SR, DUR, kind="snare", seed=3)
    ref = synth.render(b, SR, N)
    arrivals = [(864.0, 0.5), (1100.0, 0.35), (1500.0, 0.25)]
    room = sum(a * synth.render(b, SR, N, d) for d, a in arrivals) + synth.noise(N, 1e-3, 2)
    r = al.analyze_pair(ref, room, SR)
    alts = r.alternatives
    assert alts[0].rank == 1 and alts[0].strength == 1.0
    assert alts[0].lag_samples == pytest.approx(864.0, abs=0.1)
    found = [c.lag_samples for c in alts]
    for d, _ in arrivals[1:]:
        assert min(abs(f - d) for f in found) < 0.5, f"riflessione {d} non trovata in {found}"
    assert all(a.strength >= b.strength for a, b in zip(alts, alts[1:]))
    assert alts[0].corr_if_applied == pytest.approx(r.corr_after)
    assert r.periodicity_ms is None                     # riflessioni, non un riff
    d = r.to_dict()
    assert len(d["alternatives"]) == len(alts) and d["alternatives"][0]["rank"] == 1


def test_alternatives_disabled():
    b = synth.make_drum_bursts(SR, 2.0, kind="snare", seed=3)
    n = 2 * SR
    r = al.analyze_pair(synth.render(b, SR, n), synth.render(b, SR, n, 10.0), SR, n_alternatives=0)
    assert r.alternatives == [] and r.lag_samples == pytest.approx(10.0, abs=0.02)


def test_periodicity_on_stationary_riff():
    t = np.arange(N) / SR
    f0 = 82.41
    x = sum(np.sin(2 * np.pi * f0 * h * t + h) / h for h in range(1, 25))
    x *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t)
    y = al.shift_signal(x, 131.0)
    r = al.analyze_pair(x + synth.noise(N, 1e-3, 1), y + synth.noise(N, 1e-3, 2), SR,
                        lag_min_ms=-15, lag_max_ms=30)
    assert r.periodicity_ms == pytest.approx(1000 / f0, rel=0.03)
    # anche con un picco PHAT rumoroso (righe armoniche) il lag finale resta preciso
    assert r.lag_samples == pytest.approx(131.0, abs=0.1)


def test_detect_periodicity_rules():
    T = 600.0
    assert al.detect_periodicity(100.0, [100 + T, 100 + 2 * T], min_period=96) == pytest.approx(T)
    assert al.detect_periodicity(100.0, [100 + T, 100 - T, 100 + 2 * T], min_period=96) == pytest.approx(T)
    # solo +-T: firma tipica delle riflessioni -> nessuna periodicita'
    assert al.detect_periodicity(100.0, [100 + T, 100 - T], min_period=96) is None
    # periodi troppo corti (multipli alti per caso) ignorati
    assert al.detect_periodicity(0.0, [30.0, 60.0, 90.0], min_period=96) is None


def test_correlation_at_lag_matches_shift():
    b = synth.make_drum_bursts(SR, 2.0, kind="snare", seed=5)
    n = 2 * SR
    ref = synth.render(b, SR, n)
    tgt = 0.7 * synth.render(b, SR, n, 40.3) + synth.noise(n, 1e-3, 3)
    for lag in (40.3, 12.0, -7.5):
        direct = al.phase_correlation(ref, al.shift_signal(tgt, -lag))
        assert al.correlation_at_lag(ref, tgt, lag) == pytest.approx(direct, abs=2e-3)


# --------------------------------------------------------------------------- #
# Scelta del picco nel batch
# --------------------------------------------------------------------------- #
def test_pick_alternative_peak(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    base = batch.SessionConfig(reference="Snare_Top", exclude=["Click", "OH_L", "OH_R", "Snare_Bottom"])
    s1 = batch.analyze_session(tracks, base)
    room = s1.decision("Room.wav")
    alt2 = [m.result.alternatives[1].lag_samples for m in room.members]
    base.pick = {"Room": 2}
    s2 = batch.analyze_session(tracks, base)
    d = s2.decision("Room.wav")
    assert d.selection == "pick #2"
    assert all(m.chosen_rank == 2 for m in d.members)
    assert d.applied_lag == pytest.approx(min(alt2), abs=1e-6)
    assert "#2*" in batch.format_table(s2)
    assert "> #2" not in batch.format_report_text(s2)       # il marcatore e' sulla riga giusta
    assert ">#2" in batch.format_report_text(s2)


def test_pick_errors(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    with pytest.raises(SessionError, match="disponibili solo"):
        batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", exclude=["Click"],
                                                          pick={"Room": 9}))
    with pytest.raises(SessionError):
        batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", pick={"Room": 0}))
    with pytest.raises(SessionError, match="--pick che in --lag"):
        batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", pick={"Room": 1},
                                                          manual_lag={"Room": 10.0}))


def test_manual_lag(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    lag = al.ms_to_samples(3.0, 48000)
    s = batch.analyze_session(tracks, batch.SessionConfig(
        reference="Snare_Top", exclude=["Click"], manual_lag={"OH_R": lag, "Snare_Bottom": 4.0}))
    oh = s.decision("OH_R.wav")
    assert oh.applied_lag == pytest.approx(lag) and oh.selection == "manuale"
    sb = s.decision("Snare_Bottom.wav")
    assert sb.applied_lag == pytest.approx(4.0) and sb.inverted      # polarita' auto anche col lag manuale


def test_peak_select_corr_never_worse(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    a = batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", exclude=["Click"]))
    b = batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", exclude=["Click"],
                                                          peak_select="corr"))
    for d in b.decisions:
        if d.role == "target":
            for m in d.members:
                best = max(c.corr_if_applied for c in m.result.alternatives)
                assert m.chosen.corr_if_applied == pytest.approx(best)
            assert d.corr_after >= a.decision(d.name).corr_after - 0.02


# --------------------------------------------------------------------------- #
# All-pass
# --------------------------------------------------------------------------- #
def test_allpass_is_allpass_and_causal():
    secs = [sp.AllpassSection(2, 150.0, 0.8), sp.AllpassSection(1, 300.0)]
    imp = np.zeros(48000)
    imp[1000] = 1.0
    y = sp.apply_allpass(imp, secs, SR)
    assert y.shape == imp.shape
    assert np.all(y[:1000] == 0.0)                       # nessun pre-ringing
    spec = np.abs(np.fft.rfft(y))
    assert np.allclose(spec, 1.0, atol=1e-3)            # modulo 1 a tutte le frequenze
    st = np.stack([imp, -imp], axis=1)
    ys = sp.apply_allpass(st, secs, SR)
    assert np.allclose(ys[:, 0], -ys[:, 1])


def test_allpass_recovers_second_order_rotation(kick):
    ref = sp.apply_allpass(kick, [sp.AllpassSection(2, 120.0, 0.7)], SR)
    r = sp.optimize_allpass(ref, [kick], SR, f_range=(30, 800))
    assert r.applied
    assert r.corr_before < 0.3 and r.corr_after > 0.99
    assert r.band_corr_after > r.band_corr_before
    s0 = r.sections[0]
    assert s0.order == 2 and s0.f0_hz == pytest.approx(120, rel=0.05) and s0.q == pytest.approx(0.7, rel=0.1)
    assert abs(r.group_delay_ms_1k) < 0.2                # transienti (alte) praticamente intatti


def test_allpass_recovers_first_order_rotation(kick):
    ref = sp.apply_allpass(kick, [sp.AllpassSection(1, 200.0)], SR)
    r = sp.optimize_allpass(ref, [kick], SR, f_range=(30, 800))
    assert r.applied and r.corr_after > 0.98


def test_allpass_not_applied_when_already_coherent(kick):
    r = sp.optimize_allpass(kick, [kick.copy()], SR)
    assert not r.applied and r.sections == []


def test_allpass_phase_lead_from_min_phase_highpass():
    """Mic sul cono con passa-alto naturale (anticipo di fase in basso): l'all-pass aiuta."""
    g = synth.make_guitar_bursts(SR, DUR, seed=5)
    di = synth.render(g, SR, N)
    cab = sosfilt(butter(2, 90 / (SR / 2), "high", output="sos"), di)
    r = sp.optimize_allpass(di, [cab], SR, f_range=(40, 1500))
    assert r.applied and r.corr_after > r.corr_before + 0.1
    assert all(s.q is None or s.q <= 3.0 for s in r.sections)
    assert all(40 <= s.f0_hz <= 1500 for s in r.sections)


def test_batch_spectral_phase(tmp_path):
    folder = tmp_path / "phase"
    folder.mkdir()
    b = synth.make_drum_bursts(SR, DUR, kind="kick", seed=8)
    k = synth.render(b, SR, N)
    import soundfile as sf
    sf.write(str(folder / "Kick_In.wav"), 0.5 * k, SR, subtype="PCM_24")
    # Kick Out: 1.2 ms piu' tardi e con rotazione di fase in basso (risonanza del fusto)
    out = sp.apply_allpass(0.5 * synth.render(b, SR, N), [sp.AllpassSection(2, 90.0, 0.9)], SR)
    out = al.shift_signal(-out, al.ms_to_samples(1.2, SR))
    sf.write(str(folder / "Kick_Out.wav"), out, SR, subtype="PCM_24")
    tracks = audio_io.load_folder(folder)
    cfg = batch.SessionConfig(reference="Kick_In")
    plain = batch.analyze_session(tracks, cfg).decision("Kick_Out.wav")
    cfg.spectral_phase = True
    s = batch.analyze_session(tracks, cfg)
    d = s.decision("Kick_Out.wav")
    # nota: la rotazione a 90 Hz vale ~180 gradi proprio nella banda della cassa, quindi
    # "0 gradi + all-pass" e "180 gradi + all-pass" sono entrambe soluzioni legittime
    assert d.spectral_result is not None and d.spectral_result.applied
    assert d.corr_after > plain.corr_after + 0.02
    exp = batch.export_session(s, tmp_path / "o")
    rep = json.loads(exp.report_json.read_text())
    ko = next(t for t in rep["tracks"] if t["name"] == "Kick_Out.wav")
    assert ko["spectral_phase"]["applied"] and ko["spectral_phase"]["sections"]
    assert "FASE SPETTRALE" in exp.report_txt.read_text()
    assert sf.info(str(exp.output_dir / "Kick_Out.wav")).frames == N
    if d.spectral_result.hf_polarity_flip:
        assert any("inverte la polarita' dei transienti" in w for w in d.warnings)


def test_hf_polarity_flip_flag():
    assert sp.SpectralPhaseResult(sections=[sp.AllpassSection(1, 70.0)]).hf_polarity_flip
    assert not sp.SpectralPhaseResult(sections=[sp.AllpassSection(2, 70.0, 0.7)]).hf_polarity_flip
    assert not sp.SpectralPhaseResult(sections=[sp.AllpassSection(1, 70.0),
                                                sp.AllpassSection(1, 300.0)]).hf_polarity_flip


def test_batch_spectral_same_filter_for_linked_group(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", stereo_link=True,
                                                          exclude=["Click"], spectral_phase=True))
    l, r = s.decision("OH_L.wav"), s.decision("OH_R.wav")
    assert l.spectral_result is r.spectral_result        # una sola decisione per il gruppo


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_parse_lag_value():
    assert align_cli.parse_lag_value("3.1ms", 48000) == pytest.approx(148.8)
    assert align_cli.parse_lag_value("149smp", 48000) == pytest.approx(149.0)
    assert align_cli.parse_lag_value("-2.5 ms", 48000) == pytest.approx(-120.0)
    assert align_cli.parse_lag_value("34.3cm", 48000) == pytest.approx(48.0)
    with pytest.raises(SessionError):
        align_cli.parse_lag_value("3.1", 48000)


def test_cli_milestone3_options(sessions, tmp_path, capsys):
    out = tmp_path / "o3"
    rc = align_cli.main([str(sessions["drums"]), "-r", "Snare_Top", "-x", "Click", "--stereo-link",
                         "--pick", "Room=2", "--lag", "Snare_Bottom=4.37smp", "--spectral-phase",
                         "-o", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "PICCHI ALTERNATIVI" in text and "FASE SPETTRALE" in text
    rep = json.loads((out / "alignment_report.json").read_text())
    names = {t["name"]: t for t in rep["tracks"]}
    assert names["Room.wav"]["peak_selection"] == "pick #2"
    assert names["Snare_Bottom.wav"]["peak_selection"] == "manuale"
    assert align_cli.main([str(sessions["drums"]), "-r", "Snare_Top", "--pick", "Room"]) == 2
    assert align_cli.main([str(sessions["drums"]), "-r", "Snare_Top", "--lag", "Room=3"]) == 2


def test_phat_disagreement_becomes_alternative(monkeypatch):
    """Se stima fine e picco PHAT puro non concordano, il PHAT puro diventa il #2 selezionabile."""
    import aligner as al_mod
    import batch as b_mod
    sr = 48000
    n = sr * 3
    bursts = synth.make_guitar_bursts(sr, 3.0, seed=4)
    ref = synth.render(bursts, sr, n, 0.0)
    tgt = synth.render(bursts, sr, n, 12.3) + synth.noise(n, 1e-4, seed=2)
    monkeypatch.setattr(al_mod, "PHAT_DISAGREE_SAMPLES", -1.0)   # forza il caso
    r = al_mod.analyze_pair(ref, tgt, sr, lag_min_ms=-5, lag_max_ms=10, n_alternatives=3)
    assert len(r.alternatives) <= 4          # il PHAT puro si aggiunge, non sostituisce
    assert [c.rank for c in r.alternatives] == list(range(1, len(r.alternatives) + 1))
    ph = r.alternatives[1]
    assert ph.note == "PHAT puro" and abs(ph.lag_samples - r.lag_samples_phat) < 1e-9
    assert r.to_dict()["alternatives"][1]["note"] == "PHAT puro"
