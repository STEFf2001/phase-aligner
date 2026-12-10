"""
Test della Milestone 5: Kit mode (batteria intera), preset "Layering DI + ampli",
limite di smearing dell'all-pass.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import aligner as al  # noqa: E402
import audio_io  # noqa: E402
import batch  # noqa: E402
import kit  # noqa: E402
import make_test_session as mts  # noqa: E402
import presets  # noqa: E402
import spectral  # noqa: E402
from audio_io import SessionError  # noqa: E402

SR = 48000


def ms(samples: float) -> float:
    return samples / SR * 1000.0


@pytest.fixture(scope="module")
def kit_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("kit")
    mts.make_kit(folder)
    return folder


@pytest.fixture(scope="module")
def kit_tracks(kit_dir):
    return [audio_io.read_track(f) for f in sorted(kit_dir.glob("*.wav"))]


@pytest.fixture(scope="module")
def kit_session(kit_tracks):
    return kit.analyze_kit(kit_tracks, kit.KitConfig())


def shift_ms(session, name):
    return ms(-session.decision(name).applied_lag)


# --------------------------------------------------------------------------- #
# 1. Gruppi
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("stem,cat,group", [
    ("Kick In", "kick", "Kick"), ("KICK_OUT", "kick", "Kick"), ("Kik Sub", "kick", "Kick"),
    ("Snare Top", "snare", "Rullante"), ("SN Btm", "snare", "Rullante"),
    ("Tom1", "tom", "Tom 1"), ("Tom 2", "tom", "Tom 2"), ("Floor Tom", "tom", "Floor"),
    ("OH L", "ambience", "Ambienti"), ("Overhead R", "ambience", "Ambienti"),
    ("Room Mono", "ambience", "Ambienti"), ("HH", "cymbal", "HH"), ("Ride", "cymbal", "Ride"),
])
def test_classify_by_name(stem, cat, group):
    info = kit.classify_by_name(stem)
    assert info is not None, stem
    assert info.category == cat
    assert info.group == group


def test_classify_by_name_unknown():
    assert kit.classify_by_name("Track 09") is None


def test_classification_session(kit_session):
    infos = kit_session.kit.infos
    assert infos["Kick In.wav"].category == "kick"
    assert infos["Kick Out.wav"].role == "out"
    assert infos["Snare Bottom.wav"].category == "snare"
    assert infos["Floor Tom.wav"].category == "tom"
    assert infos["HH.wav"].category == "cymbal"
    # nome generico: riconosciuto dall'audio come ambiente (energia su piu' strumenti)
    t9 = infos["Track 09.wav"]
    assert t9.category == "ambience" and t9.source == "audio"


def test_group_references(kit_session):
    refs = {g.label: g.reference for g in kit_session.kit.groups}
    assert refs["Kick"] == "Kick In.wav"
    assert refs["Rullante"] == "Snare Top.wav"
    assert refs["Tom 1"] == "Tom 1.wav"


# --------------------------------------------------------------------------- #
# 2-4. Allineamenti
# --------------------------------------------------------------------------- #
def test_internal_alignment(kit_session):
    k = kit_session
    kick_block = shift_ms(k, "Kick In.wav")
    # Kick Out: 0.9 ms piu' tardi del Kick In e invertito
    assert shift_ms(k, "Kick Out.wav") - kick_block == pytest.approx(-0.90, abs=0.03)
    assert k.decision("Kick Out.wav").inverted
    assert not k.decision("Kick In.wav").inverted
    # Snare Bottom: 0.30 ms e invertito (picco con la correlazione migliore)
    assert shift_ms(k, "Snare Bottom.wav") == pytest.approx(-0.30, abs=0.03)
    assert k.decision("Snare Bottom.wav").inverted


def test_ambience_follow_anchor(kit_session):
    k = kit_session
    # OH linkati (stesso shift), il piu' anticipato sul rullante: 2.9 - 0.15 ms
    assert shift_ms(k, "OH L.wav") == pytest.approx(-2.75, abs=0.03)
    assert shift_ms(k, "OH R.wav") == pytest.approx(shift_ms(k, "OH L.wav"), abs=1e-6)
    assert shift_ms(k, "Track 09.wav") == pytest.approx(-12.35, abs=0.1)
    assert shift_ms(k, "Snare Top.wav") == 0.0


def test_groups_linked_to_overheads(kit_session):
    k = kit_session
    # kick: arriva negli OH 0.55 (L) / 0.75 (R) ms dopo il rullante allineato
    assert 0.5 <= shift_ms(k, "Kick In.wav") <= 0.8
    # tom: fra -0.3 (L) e +0.1 (R)
    assert -0.35 <= shift_ms(k, "Tom 1.wav") <= 0.15
    assert -0.5 <= shift_ms(k, "HH.wav") <= 0.8
    # spostamento in blocco: gli scarti interni del gruppo restano quelli del passo 2
    assert shift_ms(k, "Kick Out.wav") - shift_ms(k, "Kick In.wav") == pytest.approx(-0.90, abs=0.03)


def test_floor_unreliable_not_moved(kit_session):
    # il floor colpisce sempre insieme all'hi-hat: stima ambigua -> fermo
    assert kit_session.decision("Floor Tom.wav").applied_lag == 0.0
    g = next(g for g in kit_session.kit.groups if g.label == "Floor")
    assert "affidabile" in g.link_reason


# --------------------------------------------------------------------------- #
# 5-6. Protezioni, criterio di successo, report
# --------------------------------------------------------------------------- #
def test_success_criterion(kit_session):
    kr = kit_session.kit
    assert kr.success_low
    for o in kit.SUCCESS_OCTAVES:
        assert kr.octave_gain_db[o] >= 0.0
    assert kr.worse_tracks == []
    for d in kit_session.decisions:
        if d.compare_to:
            assert d.corr_after >= d.corr_before - 0.02, d.name


def test_report_text_and_dict(kit_session):
    txt = batch.format_report_text(kit_session)
    for s in ("KIT MODE", "GRUPPI", "PASSI", "SOMMA DEL KIT", "CRITERIO DI SUCCESSO",
              "Reference: Kick In.wav"):
        assert s in txt
    rep = batch.session_report_dict(kit_session)
    json.dumps(rep)
    assert rep["kit"]["success"]["low_octaves_ok"] is True
    assert {g["label"] for g in rep["kit"]["groups"]} >= {"Kick", "Rullante", "Ambienti"}


@pytest.mark.parametrize("kw", [dict(anchor="kick"), dict(anchor="kick+snare"),
                                dict(ambience="keep"), dict(link_groups=False)])
def test_variants_never_worse(kit_tracks, kw):
    s = kit.analyze_kit(kit_tracks, kit.KitConfig(**kw))
    assert s.kit.success_low, kw
    assert s.kit.worse_tracks == []


def test_keep_ambience(kit_tracks):
    s = kit.analyze_kit(kit_tracks, kit.KitConfig(ambience="keep"))
    for n in ("OH L.wav", "OH R.wav", "Track 09.wav"):
        assert s.decision(n).applied_lag == 0.0
    # i close mic vanno verso gli overhead: rullante +2.75..3.15, kick +3.3..3.5
    assert 2.7 <= shift_ms(s, "Snare Top.wav") <= 3.2
    assert 3.25 <= shift_ms(s, "Kick In.wav") <= 3.55
    # scarti interni invariati
    assert shift_ms(s, "Snare Bottom.wav") - shift_ms(s, "Snare Top.wav") == pytest.approx(-0.30, abs=0.03)


def test_user_groups_and_exclude(kit_tracks):
    s = kit.analyze_kit(kit_tracks, kit.KitConfig(groups={"Track 09.wav": "Escludi",
                                                          "Floor Tom.wav": "Altro"}))
    assert s.kit.infos["Track 09.wav"].category == "excluded"
    assert s.decision("Track 09.wav").applied_lag == 0.0
    assert s.kit.infos["Floor Tom.wav"].source == "utente"


def test_guard_reverts_harmful_step(kit_tracks):
    """Una polarita' forzata sbagliata (Kick Out non invertito) fa perdere basse:
    la protezione deve comunque garantire il criterio sulle basse."""
    s = kit.analyze_kit(kit_tracks, kit.KitConfig(keep_polarity=["Kick Out.wav"]))
    assert s.kit.success_low
    assert not s.decision("Kick Out.wav").inverted


def test_no_ambience_warns(kit_tracks):
    close = [t for t in kit_tracks if t.name in ("Kick In.wav", "Kick Out.wav",
                                                 "Snare Top.wav", "Snare Bottom.wav")]
    s = kit.analyze_kit(close, kit.KitConfig())
    assert any("overhead" in w for w in s.warnings)
    assert s.decision("Kick Out.wav").inverted


# --------------------------------------------------------------------------- #
# 7. Chitarre: preset layering e limite di smearing
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def guitar_tracks(tmp_path_factory):
    folder = tmp_path_factory.mktemp("guitar")
    mts.make_guitar(folder)
    return [audio_io.read_track(f) for f in sorted(folder.glob("*.wav"))]


@pytest.mark.parametrize("stem,yes", [("Guitar_DI", True), ("Gtr D.I.", True), ("Bass Direct", True),
                                      ("DRY gtr", True), ("Line6 amp", False), ("Diezel", False),
                                      ("Studio", False)])
def test_di_pattern(stem, yes):
    assert bool(presets.DI_PATTERN.search(stem.replace("_", " "))) == yes


def test_layering_preset(guitar_tracks):
    cfg, why = presets.layering_config(guitar_tracks)
    assert cfg.reference == "Guitar_DI.wav"
    assert cfg.spectral_phase and cfg.spectral_max_sections == 4
    assert cfg.peak_select == "corr" and cfg.spectral_max_smear_ms == 1.5
    assert "DI" in why


def test_layering_amps_only(guitar_tracks):
    cfg, why = presets.layering_config(guitar_tracks, amps_only=True)
    assert cfg.reference != "Guitar_DI.wav"
    assert "Guitar_DI.wav" in why
    s = batch.analyze_session(guitar_tracks, cfg)
    assert s.decision("Guitar_DI.wav").role == "target"


def test_layering_without_di():
    t = [audio_io.AudioTrack(f"amp{i}.wav", Path(f"amp{i}.wav"), SR, 1000, 1, "WAV", "PCM_24",
                             "FILE", np.zeros((1000, 1))) for i in range(2)]
    with pytest.raises(SessionError):
        presets.layering_config(t)


def test_smear_limit():
    sec = [spectral.AllpassSection(2, 800.0, 3.0)]
    assert spectral.max_group_delay_ms(sec, SR) > 1.5
    sec = [spectral.AllpassSection(2, 40.0, 0.34)]
    assert spectral.max_group_delay_ms(sec, SR) < 1.0


def test_optimize_allpass_respects_smear():
    rng = np.random.default_rng(3)
    x = rng.standard_normal(SR * 2)
    y = spectral.apply_allpass(x, [spectral.AllpassSection(2, 500.0, 3.0)], SR)
    res = spectral.optimize_allpass(x, [y], SR, max_sections=4, max_smear_ms=1.0)
    assert res.max_group_delay_ms <= 1.0 + 1e-6


# --------------------------------------------------------------------------- #
# GUI (server) e riga di comando
# --------------------------------------------------------------------------- #
def test_gui_kit_flow(kit_tracks):
    import gui_server
    c = {"workflow": "kit", "anchor": "snare", "link_groups": True,
         "tracks": {"Track 09.wav": {"group": "Ambienti"}, "HH.wav": {"group": "auto"}}}
    session, why = gui_server.analyze_from_json(c, kit_tracks)
    assert session.kit is not None and session.kit.infos["Track 09.wav"].source == "utente"
    view = gui_server.session_view(session)
    json.dumps(view)
    assert "kit" in view["report"] and view["kit_groups"]
    assert view["views"]["Kick Out.wav"]["compare_to"] == "Kick In.wav"

    class St:
        pass
    st = St()
    st.session = session
    b, a = gui_server.preview_pair(st, "group", "Kick")
    assert b.shape == a.shape and b.shape[0] == session.frames
    b, a = gui_server.preview_pair(st, "pair", "Snare Bottom.wav")
    assert b.shape == a.shape


def test_gui_layering_flow(guitar_tracks):
    import gui_server
    s, why = gui_server.analyze_from_json({"workflow": "layering", "mode": "guitar-bass",
                                           "amps_only": True, "tracks": {}}, guitar_tracks)
    assert s.reference.name != "Guitar_DI.wav" and "ampli" in why
    assert s.config.spectral_max_sections == 4


def test_cli_kit(kit_dir, capsys):
    import align_cli
    assert align_cli.main([str(kit_dir), "--kit", "--show-groups"]) == 0
    assert "Ambienti" in capsys.readouterr().out
    assert align_cli.main([str(kit_dir), "--kit", "--dry-run", "--group", "Track 09=Escludi"]) == 0
    out = capsys.readouterr().out
    assert "CRITERIO DI SUCCESSO" in out
    assert align_cli.main([str(kit_dir), "--kit", "--group", "HH=Pippo", "--dry-run"]) == 2
