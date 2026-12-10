"""
Test del riconoscimento delle tracce di batteria dall'audio (0.7): il nome del
file e' solo un indizio, le proposte incerte vanno confermate.
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import json
import shutil
import sys
import threading
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import audio_io  # noqa: E402
import classify  # noqa: E402
import kit  # noqa: E402
import make_test_session as mts  # noqa: E402

# file del kit sintetico -> (categoria, gruppo atteso dall'audio)
TRUTH = {
    "Kick In.wav": "kick", "Kick Out.wav": "kick", "Snare Top.wav": "snare",
    "Snare Bottom.wav": "snare", "Tom 1.wav": "tom", "Floor Tom.wav": "tom",
    "HH.wav": "cymbal", "OH L.wav": "ambience", "OH R.wav": "ambience", "Track 09.wav": "ambience",
}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    folder = tmp_path_factory.mktemp("kitbase")
    mts.make_kit(folder)
    return folder


def read(folder):
    return [audio_io.read_track(f) for f in sorted(Path(folder).glob("*.wav"))]


@pytest.fixture(scope="module")
def anon(base, tmp_path_factory):
    """Stesso kit con nomi che non dicono nulla: Audio 01..10."""
    folder = tmp_path_factory.mktemp("anon")
    mapping = {}
    for i, f in enumerate(sorted(base.glob("*.wav")), 1):
        new = f"Audio {i:02d}.wav"
        shutil.copy(f, folder / new)
        mapping[new] = f.name
    return folder, mapping


@pytest.fixture(scope="module")
def real_layout(base, tmp_path_factory):
    """Come una sessione reale: nomi CamelCase numerati, overhead in un unico file stereo."""
    folder = tmp_path_factory.mktemp("real")
    ren = {"Kick In.wav": "01_Kick.wav", "Snare Top.wav": "02_SnareUp.wav",
           "Snare Bottom.wav": "03_SnareDown.wav", "HH.wav": "04_HiHat.wav",
           "Track 09.wav": "07_DrumsRoom.wav", "Tom 1.wav": "08_Tom1.wav", "Floor Tom.wav": "09_Tom2.wav"}
    for a, b in ren.items():
        shutil.copy(base / a, folder / b)
    left, sr = sf.read(base / "OH L.wav")
    right, _ = sf.read(base / "OH R.wav")
    sf.write(folder / "06_Overheads.wav", np.stack([left, right], 1), sr, subtype="PCM_24")
    return folder


def test_audio_only_anonymous_names(anon):
    folder, mapping = anon
    infos = kit.classify_tracks(read(folder))
    for name, info in infos.items():
        assert info.category == TRUTH[mapping[name]], (name, mapping[name], info)
        assert info.source == "audio" and info.name_hint == ""
    by_truth = {mapping[n]: i for n, i in infos.items()}
    # tom numerati dall'intonazione: il piu' acuto e' Tom 1
    assert by_truth["Tom 1.wav"].group == "Tom 1" and by_truth["Floor Tom.wav"].group == "Tom 2"
    # ambienti: OH vicini, room che arriva piu' tardi
    assert by_truth["OH L.wav"].role == "oh" and by_truth["OH R.wav"].role == "oh"
    assert by_truth["Track 09.wav"].role == "room"
    # le tracce sicure non chiedono conferma
    for t in ("Tom 1.wav", "Floor Tom.wav", "HH.wav", "OH L.wav", "Track 09.wav"):
        assert not by_truth[t].needs_confirm, t
    # nel sintetico i due microfoni del kick (e del rullante) hanno lo stesso spettro:
    # non si capisce quale sia dentro/sopra -> da confermare, con il motivo
    for t in ("Kick In.wav", "Kick Out.wav", "Snare Top.wav", "Snare Bottom.wav"):
        assert by_truth[t].needs_confirm and "chiaro" in by_truth[t].reason, t


def test_same_instrument_and_polarity(anon):
    folder, mapping = anon
    guesses = classify.classify_session(read(folder))
    by_truth = {mapping[n]: g for n, g in guesses.items()}
    assert by_truth["Kick In.wav"].label == by_truth["Kick Out.wav"].label == "Kick"
    assert {by_truth["Kick In.wav"].role, by_truth["Kick Out.wav"].role} == {"in", "out"}
    roles = {by_truth["Snare Top.wav"].role, by_truth["Snare Bottom.wav"].role}
    assert roles == {"top", "bottom"}
    bottom = next(g for t, g in by_truth.items() if t.startswith("Snare") and g.role == "bottom")
    assert "polarita' opposta" in bottom.detail


def test_real_layout_needs_no_confirmation(real_layout):
    infos = kit.classify_tracks(read(real_layout))
    expect = {"01_Kick.wav": ("kick", "Kick"), "02_SnareUp.wav": ("snare", "Rullante"),
              "03_SnareDown.wav": ("snare", "Rullante"), "04_HiHat.wav": ("cymbal", "HH"),
              "06_Overheads.wav": ("ambience", "Ambienti"), "07_DrumsRoom.wav": ("ambience", "Ambienti"),
              "08_Tom1.wav": ("tom", "Tom 1"), "09_Tom2.wav": ("tom", "Tom 2")}
    for name, (cat, group) in expect.items():
        i = infos[name]
        assert (i.category, i.group) == (cat, group), (name, i)
        assert i.source == "audio+nome" and not i.needs_confirm and i.confidence >= 0.85
    assert infos["02_SnareUp.wav"].role == "top" and infos["03_SnareDown.wav"].role == "bottom"
    assert infos["06_Overheads.wav"].role == "oh" and infos["07_DrumsRoom.wav"].role == "room"


def test_real_layout_analysis(real_layout):
    s = kit.analyze_kit(read(real_layout), kit.KitConfig())
    d = s.decision("03_SnareDown.wav")
    assert d.inverted and abs(d.applied_lag / 48.0 - 0.30) < 0.02     # 0.30 ms, invertito
    assert abs(-s.decision("06_Overheads.wav").applied_lag / 48.0 + 2.75) < 0.05
    assert not any("non confermati" in w for w in s.warnings)
    assert s.kit.success_low


def test_name_and_audio_disagree(base, tmp_path):
    # il charleston chiamato "Kick 2": l'audio vince, la traccia va confermata
    for f in base.glob("*.wav"):
        shutil.copy(f, tmp_path / ("Kick 2.wav" if f.name == "HH.wav" else f.name))
    infos = kit.classify_tracks(read(tmp_path))
    i = infos["Kick 2.wav"]
    assert i.category == "cymbal" and i.needs_confirm
    assert i.name_hint == "Kick" and "nome dice Kick" in i.reason
    s = kit.analyze_kit(read(tmp_path), kit.KitConfig(groups={"Track 09": "Ambienti"}))
    assert any("non confermati" in w and "Kick 2.wav" in w for w in s.warnings)


def test_silent_track_is_flagged(base, tmp_path):
    for f in base.glob("*.wav"):
        shutil.copy(f, tmp_path / f.name)
    sf.write(tmp_path / "Audio 99.wav", np.zeros(48000 * 12), 48000, subtype="PCM_24")
    info = kit.classify_tracks(read(tmp_path))["Audio 99.wav"]
    assert info.category == "other" and info.needs_confirm


def test_confirmed_groups_keep_roles(anon):
    folder, mapping = anon
    tracks = read(folder)
    guesses = classify.classify_session(tracks)
    over = {n: "Kick" if TRUTH[mapping[n]] == "kick" else "Rullante"
            for n in mapping if TRUTH[mapping[n]] in ("kick", "snare")}
    infos = kit.classify_tracks(tracks, over)
    for n in over:
        assert infos[n].source == "utente" and not infos[n].needs_confirm
        assert infos[n].role == guesses[n].role          # il ruolo proposto dall'audio resta


def test_user_cymbal_keeps_name_label(base):
    infos = kit.classify_tracks(read(base), {"HH": "Piatti"})
    assert infos["HH.wav"].group == "HH" and infos["HH.wav"].source == "utente"


def test_features_are_cached(base):
    t = read(base)[0]
    assert classify.track_features(t) is classify.track_features(t)


def test_describe_source():
    i = kit.KitTrackInfo("x", "snare", "Rullante", "top", "audio", 0.6, needs_confirm=True)
    assert "DA CONFERMARE" in kit.describe_source(i)
    assert kit.describe_source(kit.KitTrackInfo("x", "kick", "Kick", source="utente")) == "scelto dall'utente"


# --------------------------------------------------------------------------- #
# GUI (server) e riga di comando
# --------------------------------------------------------------------------- #
def test_gui_groups_and_solo(anon, tmp_path):
    import gui_server
    folder, mapping = anon
    srv, state, token = gui_server.create_server(0, workdir=tmp_path / "work")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, data=None, ctype="application/json", raw=False):
        headers = {"X-Token": token}
        if data is not None:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(base_url + path, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        with urllib.request.urlopen(req, timeout=120) as r:
            body = r.read()
            return (body, r.headers.get("Content-Type")) if raw else json.loads(body)
    try:
        for f in sorted(folder.glob("*.wav")):
            call(f"/api/upload?name={urllib.request.quote(f.name)}", f.read_bytes(),
                 "application/octet-stream")
        g = call("/api/groups", json.dumps({"groups": {}}).encode())["groups"]
        unsure = sorted(n for n, i in g.items() if i["needs_confirm"])
        assert unsure and all(g[n]["reason"] for n in unsure)
        assert all("name_hint" in i and "audio_hint" in i for i in g.values())
        body, ctype = call("/api/track?name=Audio%2001.wav", raw=True)
        assert ctype == "audio/wav"
        import io
        x, sr = sf.read(io.BytesIO(body))
        assert sr == 48000 and x.shape[0] == 48000 * 12
        # gruppi confermati: niente piu' da confermare
        over = {n: "Kick" if TRUTH[mapping[n]] == "kick" else "Rullante" for n in unsure}
        g = call("/api/groups", json.dumps({"groups": over}).encode())["groups"]
        assert not any(i["needs_confirm"] for i in g.values())
    finally:
        srv.shutdown()
        srv.server_close()
        state.cleanup()


def test_cli_show_groups_flags_unsure(anon, capsys):
    import align_cli
    folder, _ = anon
    assert align_cli.main([str(folder), "--kit", "--show-groups"]) == 0
    out = capsys.readouterr().out
    assert "DA CONFERMARE" in out and "--group" in out


def test_choices_with_role(anon):
    folder, mapping = anon
    inv = {v: k for k, v in mapping.items()}
    over = {inv["Snare Top.wav"]: "Rullante sopra", inv["Snare Bottom.wav"]: "Rullante sotto",
            inv["Kick In.wav"]: "Kick In", inv["Kick Out.wav"]: "Kick Out"}
    tracks = read(folder)
    infos = kit.classify_tracks(tracks, over)
    assert infos[inv["Snare Bottom.wav"]].group == "Rullante" and infos[inv["Snare Bottom.wav"]].role == "bottom"
    assert infos[inv["Kick In.wav"]].role == "in" and infos[inv["Kick Out.wav"]].group == "Kick"
    s = kit.analyze_kit(tracks, kit.KitConfig(groups=over))
    refs = {g.label: g.reference for g in s.kit.groups}
    assert refs["Rullante"] == inv["Snare Top.wav"] and refs["Kick"] == inv["Kick In.wav"]
    d = s.decision(inv["Snare Bottom.wav"])
    assert d.inverted and abs(d.applied_lag / 48.0 - 0.30) < 0.02
