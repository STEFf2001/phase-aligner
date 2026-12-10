"""
Test della Milestone 2: batch processor, profili, windowing, stereo link, export.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aligner as al  # noqa: E402
import align_cli  # noqa: E402
import audio_io  # noqa: E402
import batch  # noqa: E402
import make_test_session as mts  # noqa: E402
import synth  # noqa: E402
import windowing  # noqa: E402
from audio_io import SessionError  # noqa: E402
from profiles import DRUMS, GUITAR_BASS  # noqa: E402


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    return mts.make_all(tmp_path_factory.mktemp("sessions"))


def truth(folder: Path) -> dict:
    return json.loads((folder / "ground_truth.json").read_text())


def read_int(path):
    info = sf.info(str(path))
    dt = "int16" if info.subtype in ("PCM_16", "PCM_S8", "PCM_U8") else "int32"
    return sf.read(str(path), dtype=dt, always_2d=True)[0]


@pytest.fixture(scope="module")
def drums_run(sessions, tmp_path_factory):
    tracks = audio_io.load_folder(sessions["drums"])
    cfg = batch.SessionConfig(reference="Snare_Top", mode="drums", stereo_link=True,
                              exclude=["Click.wav"])
    s = batch.analyze_session(tracks, cfg)
    out = tmp_path_factory.mktemp("out_drums")
    exp = batch.export_session(s, out)
    return s, exp


# --------------------------------------------------------------------------- #
# I/O e coerenza
# --------------------------------------------------------------------------- #
def test_load_folder_formats(sessions):
    tracks = {t.name: t for t in audio_io.load_folder(sessions["drums"])}
    assert set(tracks) == {"Snare_Top.wav", "Snare_Bottom.wav", "OH_L.wav", "OH_R.wav",
                           "Room.wav", "Click.wav"}
    assert tracks["Room.wav"].channels == 2 and tracks["Room.wav"].subtype == "PCM_16"
    assert tracks["Snare_Top.wav"].subtype == "PCM_24"
    assert all(t.sample_rate == 48000 and t.frames == mts.N for t in tracks.values())


def test_sample_rate_mismatch(tmp_path):
    sf.write(str(tmp_path / "a.wav"), np.zeros(1000), 48000, subtype="PCM_24")
    sf.write(str(tmp_path / "b.wav"), np.zeros(1000), 44100, subtype="PCM_24")
    with pytest.raises(SessionError, match="Sample rate"):
        audio_io.load_folder(tmp_path)


def test_length_mismatch_is_padded(tmp_path):
    sf.write(str(tmp_path / "a.wav"), np.full(1000, 0.1), 48000, subtype="PCM_24")
    sf.write(str(tmp_path / "b.wav"), np.full(1200, 0.1), 48000, subtype="PCM_24")
    tracks = audio_io.load_folder(tmp_path)       # lunghezze diverse ammesse
    conf, tl = audio_io.conform_tracks(tracks)
    assert {t.frames for t in conf} == {1200} and tl.frames == 1200
    a = next(t for t in conf if t.name == "a.wav")
    assert np.all(a.data[1000:] == 0) and a.orig_frames == 1000


def test_sample_rate_mismatch(tmp_path):
    sf.write(str(tmp_path / "a.wav"), np.zeros(1000), 48000, subtype="PCM_24")
    sf.write(str(tmp_path / "b.wav"), np.zeros(1000), 44100, subtype="PCM_24")
    with pytest.raises(SessionError, match="Sample rate"):
        audio_io.load_folder(tmp_path)


def test_empty_folder(tmp_path):
    with pytest.raises(SessionError):
        audio_io.load_folder(tmp_path)


@pytest.mark.parametrize("subtype", ["PCM_16", "PCM_24", "PCM_32", "FLOAT"])
def test_roundtrip_bit_exact(tmp_path, subtype):
    x = 0.5 * synth.noise(4000, 1.0, seed=3).clip(-1.9, 1.9) / 2
    src = tmp_path / "src.wav"
    sf.write(str(src), x, 48000, subtype=subtype)
    t = audio_io.read_track(src)
    dst = tmp_path / "dst.wav"
    audio_io.write_like(dst, t.data, t)
    if subtype == "FLOAT":
        assert np.array_equal(sf.read(str(src))[0], sf.read(str(dst))[0])
    else:
        assert np.array_equal(read_int(src), read_int(dst))
    assert sf.info(str(dst)).subtype == subtype


def test_clip_detection_and_float_on_clip(tmp_path):
    t = audio_io.AudioTrack("hot.wav", tmp_path / "hot.wav", 48000, 100, 1, "WAV", "PCM_24",
                            "FILE", np.full((100, 1), 1.2))
    info = audio_io.write_like(tmp_path / "a.wav", t.data, t)
    assert info.clipped_samples == 100 and info.subtype == "PCM_24"
    info = audio_io.write_like(tmp_path / "b.wav", t.data, t, float_on_clip=True)
    assert info.clipped_samples == 0 and info.subtype == "FLOAT"
    assert sf.read(str(tmp_path / "b.wav"))[0].max() == pytest.approx(1.2)


# --------------------------------------------------------------------------- #
# Windowing / anti-bleed
# --------------------------------------------------------------------------- #
def test_onsets_ignore_bleed(sessions):
    ref = audio_io.read_track(sessions["drums"] / "Snare_Top.wav")
    onsets = sorted(windowing.detect_onsets(ref.mono, 48000, DRUMS))
    snare_times = [b.t0 for b in synth.make_drum_bursts(48000, mts.DUR, kind="snare", seed=31)]
    assert len(onsets) == len(snare_times)        # i colpi di cassa in bleed sono scartati
    for o, t0 in zip(onsets, snare_times):
        assert abs(o / 48000 - t0) < 0.01


def test_silence_falls_back_to_whole_file():
    x = np.zeros(48000)
    x[1000] = 1.0
    sel = windowing.select_windows(x, 48000, DRUMS, -25, 60)
    assert sel.whole_file and sel.windows == [(0, 48000)]


def test_stereo_pair_detection():
    def fake(name, ch=1):
        return audio_io.AudioTrack(name, Path(name), 48000, 10, ch, "WAV", "PCM_24", "FILE",
                                   np.zeros((10, ch)))
    tracks = [fake(n) for n in ("OH_L.wav", "OH_R.wav", "Room L.wav", "Room R.wav",
                                "SpotLeft.wav", "SpotRight.wav", "Snare_Top.wav", "Tom_R.wav")]
    tracks.append(fake("Amb_L.wav", 2))
    pairs = batch.find_stereo_pairs(tracks)
    assert ("OH_L.wav", "OH_R.wav") in pairs
    assert ("Room L.wav", "Room R.wav") in pairs
    assert ("SpotLeft.wav", "SpotRight.wav") in pairs
    assert len(pairs) == 3


# --------------------------------------------------------------------------- #
# Sessione batteria
# --------------------------------------------------------------------------- #
def test_drums_detection(drums_run, sessions):
    s, _ = drums_run
    gt = truth(sessions["drums"])
    bot = s.decision("Snare_Bottom.wav")
    assert bot.members[0].result.lag_samples == pytest.approx(gt["Snare_Bottom.wav"]["lag"], abs=0.05)
    assert bot.inverted and bot.corr_after > bot.corr_before
    for name in ("OH_L.wav", "OH_R.wav"):
        d = s.decision(name)
        assert d.members[0].result.lag_samples == pytest.approx(gt[name]["lag"], abs=0.05)
        assert not d.inverted
    room = s.decision("Room.wav")
    for m, true_lag in zip(room.members, gt["Room.wav"]["lag"]):
        assert m.result.lag_samples == pytest.approx(true_lag, abs=0.2)


def test_stereo_link_same_shift(drums_run, sessions):
    s, exp = drums_run
    l, r = s.decision("OH_L.wav"), s.decision("OH_R.wav")
    assert l.group == r.group == "OH_L+OH_R"
    assert l.applied_lag == r.applied_lag == pytest.approx(144.0)   # earliest = OH_L
    assert l.snapped and r.snapped
    # export bit-exact: e' lo stesso shift intero applicato agli interi originali
    for name in ("OH_L.wav", "OH_R.wav"):
        src = read_int(sessions["drums"] / name)
        out = read_int(exp.output_dir / name)
        expected = np.zeros_like(src)
        expected[:-144] = src[144:]
        assert np.array_equal(out, expected)


def test_stereo_file_shifts_channels_together(drums_run, sessions):
    s, exp = drums_run
    room = s.decision("Room.wav")
    lags = [m.result.lag_samples for m in room.members]
    assert room.applied_lag == pytest.approx(min(lags))
    src = audio_io.read_track(sessions["drums"] / "Room.wav")
    out = audio_io.read_track(exp.output_dir / "Room.wav")
    assert out.channels == 2 and out.subtype == "PCM_16"
    ref_out = al.shift_signal(src.data, -room.applied_lag)
    assert np.max(np.abs(out.data - ref_out)) <= 1.0 / 32768 + 1e-12


def test_export_preserves_format(drums_run, sessions):
    _, exp = drums_run
    out = exp.output_dir
    assert not (out / "Click.wav").exists()                     # escluso
    for name in ("Snare_Top.wav", "Snare_Bottom.wav", "OH_L.wav", "OH_R.wav", "Room.wav"):
        a, b = sf.info(str(sessions["drums"] / name)), sf.info(str(out / name))
        assert (a.frames, a.samplerate, a.channels, a.subtype, a.format) == \
               (b.frames, b.samplerate, b.channels, b.subtype, b.format)
    assert (out / "Snare_Top.wav").read_bytes() == (sessions["drums"] / "Snare_Top.wav").read_bytes()


def test_ab_sums(drums_run, sessions):
    s, exp = drums_run
    before = sf.read(str(exp.sum_before), always_2d=True)[0]
    after = sf.read(str(exp.sum_after), always_2d=True)[0]
    assert sf.info(str(exp.sum_before)).subtype == "FLOAT"
    assert before.shape == after.shape == (mts.N, 2)            # Room stereo -> somma stereo
    used = [n for n in ("Snare_Top.wav", "Snare_Bottom.wav", "OH_L.wav", "OH_R.wav", "Room.wav")]
    manual = np.zeros((mts.N, 2))
    for n in used:
        manual += s.track(n).data
    assert np.allclose(before, manual, atol=1e-6)
    # dopo l'allineamento la somma e' piu' "piena": energia maggiore
    assert np.sum(after ** 2) > np.sum(before ** 2)


def test_report_files(drums_run):
    _, exp = drums_run
    rep = json.loads(exp.report_json.read_text())
    assert rep["reference"] == "Snare_Top.wav" and rep["sample_rate"] == 48000
    assert rep["lag_window_samples"] == [-1200, 2880]
    names = {t["name"]: t for t in rep["tracks"]}
    assert names["Click.wav"]["role"] == "excluded"
    oh = names["OH_L.wav"]
    for key in ("applied_shift_samples", "compensated_lag_ms", "compensated_lag_cm",
                "polarity_deg", "corr_before", "corr_after", "detected", "output"):
        assert key in oh
    assert oh["compensated_lag_ms"] == pytest.approx(3.0, abs=1e-3)
    assert "ALIGNMENT REPORT" in exp.report_txt.read_text()


def test_link_strategies(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    gt = truth(sessions["drums"])
    res = {}
    for strat in batch.LINK_STRATEGIES:
        cfg = batch.SessionConfig(reference="Snare_Top", links=[("OH_L", "OH_R")],
                                  link_strategy=strat, exclude=["Click", "Room", "Snare_Bottom"])
        s = batch.analyze_session(tracks, cfg)
        assert s.decision("OH_L.wav").applied_lag == s.decision("OH_R.wav").applied_lag
        res[strat] = s.decision("OH_L.wav").applied_lag
    assert res["earliest"] == pytest.approx(gt["OH_L.wav"]["lag"], abs=0.05)
    assert res["mean"] == pytest.approx((gt["OH_L.wav"]["lag"] + gt["OH_R.wav"]["lag"]) / 2, abs=0.05)
    assert gt["OH_L.wav"]["lag"] - 1 <= res["sum"] <= gt["OH_R.wav"]["lag"] + 1


def test_without_stereo_link_pairs_are_independent(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", exclude=["Click"]))
    assert s.decision("OH_L.wav").group is None
    assert s.decision("OH_R.wav").applied_lag == pytest.approx(truth(sessions["drums"])["OH_R.wav"]["lag"],
                                                              abs=0.05)


def test_polarity_overrides(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    s = batch.analyze_session(tracks, batch.SessionConfig(
        reference="Snare_Top", exclude=["Click"], keep_polarity=["Snare_Bottom"], invert=["OH_L"]))
    assert not s.decision("Snare_Bottom.wav").inverted
    assert s.decision("OH_L.wav").inverted and s.decision("OH_L.wav").polarity_source == "forzata"
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", exclude=["Click"],
                                                          polarity="off"))
    assert not any(d.inverted for d in s.decisions)
    with pytest.raises(SessionError):
        batch.analyze_session(tracks, batch.SessionConfig(reference="Snare_Top", invert=["OH_L"],
                                                          keep_polarity=["OH_L"]))


def test_reference_in_link_group_keeps_partner(sessions):
    tracks = audio_io.load_folder(sessions["drums"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="OH_L", stereo_link=True,
                                                          exclude=["Click"]))
    r = s.decision("OH_R.wav")
    assert r.applied_lag == 0.0 and not r.inverted
    assert any("partner del Reference" in w for w in r.warnings)


# --------------------------------------------------------------------------- #
# Sessioni cassa e chitarra
# --------------------------------------------------------------------------- #
def test_kick_session_and_low_confidence_guard(sessions, tmp_path):
    tracks = audio_io.load_folder(sessions["kick"])
    gt = truth(sessions["kick"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Kick_In"))
    out = s.decision("Kick_Out.wav")
    assert out.applied_lag == pytest.approx(gt["Kick_Out.wav"]["lag"], abs=0.1)
    assert out.inverted
    sub = s.decision("Kick_Sub.wav")
    assert sub.applied_lag == 0.0 and sub.polarity_source == "invariata"
    assert any("STIMA SCARTATA" in w for w in sub.warnings)
    exp = batch.export_session(s, tmp_path / "o")
    assert np.array_equal(read_int(sessions["kick"] / "Kick_Sub.wav"), read_int(exp.output_dir / "Kick_Sub.wav"))
    forced = batch.analyze_session(tracks, batch.SessionConfig(reference="Kick_In",
                                                               force_low_confidence=True))
    assert forced.decision("Kick_Sub.wav").applied_lag != 0.0


def test_guitar_session(sessions, tmp_path):
    tracks = audio_io.load_folder(sessions["guitar"])
    gt = truth(sessions["guitar"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Guitar_DI.wav", mode="guitar-bass"))
    assert s.profile is GUITAR_BASS
    for name in ("Cab_SM57.wav", "Cab_R121.wav"):
        d = s.decision(name)
        assert d.applied_lag == pytest.approx(gt[name]["lag"], abs=0.05)
        assert d.inverted == gt[name]["inverted"]
        assert d.corr_after > 0.95
    room = s.decision("Cab_Room.wav")
    assert room.applied_lag == pytest.approx(gt["Cab_Room.wav"]["lag"], abs=0.2)
    exp = batch.export_session(s, tmp_path / "o")
    assert sf.info(str(exp.output_dir / "Guitar_DI.wav")).subtype == "FLOAT"
    assert sf.read(str(exp.sum_after), always_2d=True)[0].shape == (mts.N, 1)


def test_lag_window_override(sessions):
    tracks = audio_io.load_folder(sessions["guitar"])
    s = batch.analyze_session(tracks, batch.SessionConfig(reference="Guitar_DI", mode="guitar-bass",
                                                          lag_min_ms=-1, lag_max_ms=2))
    d = s.decision("Cab_SM57.wav")              # 2.73 ms e' fuori finestra
    assert d.members[0].result.at_window_edge or any("bordo" in w for w in d.warnings)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_end_to_end(sessions, tmp_path, capsys):
    out = tmp_path / "cli_out"
    rc = align_cli.main([str(sessions["guitar"]), "-r", "Guitar_DI", "-m", "guitar-bass",
                         "-o", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "Cab_SM57.wav" in text and "REF" in text
    for f in ("Guitar_DI.wav", "Cab_SM57.wav", "Cab_R121.wav", "Cab_Room.wav",
              "sum_before.wav", "sum_after.wav", "alignment_report.json", "alignment_report.txt"):
        assert (out / f).exists()


def test_cli_dry_run_and_errors(sessions, tmp_path, capsys):
    assert align_cli.main([str(sessions["drums"]), "-r", "Snare_Top", "--stereo-link",
                           "-x", "Click", "--dry-run"]) == 0
    assert not (sessions["drums"] / "aligned_output").exists()
    assert align_cli.main([str(sessions["drums"]), "-r", "Nope"]) == 2
    assert align_cli.main([str(sessions["drums"])]) == 2            # reference mancante
    assert align_cli.main([str(sessions["drums"]), "-r", "Snare_Top",
                           "-o", str(sessions["drums"])]) == 2       # output == input
    assert align_cli.main([str(tmp_path / "missing"), "--list"]) == 2
