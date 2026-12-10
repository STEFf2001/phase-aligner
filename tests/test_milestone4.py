"""
Test della Milestone 4: server della GUI, report da condividere, CLI --share-report,
installer Mac (logica verificata su qualunque Unix con percorsi sostituiti).
Eseguire dalla cartella del progetto:  python -m pytest -v
"""

import io
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import align_cli  # noqa: E402
import audio_io  # noqa: E402
import batch  # noqa: E402
import gui_server  # noqa: E402
import make_test_session as mts  # noqa: E402
import phase_aligner_app  # noqa: E402
import share_report  # noqa: E402


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    return mts.make_all(tmp_path_factory.mktemp("sessions"))


@pytest.fixture()
def server(tmp_path):
    srv, state, token = gui_server.create_server(0, workdir=tmp_path / "work")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, token, state
    srv.shutdown()
    srv.server_close()
    state.cleanup()


def call(base, token, path, data=None, method=None, raw=False, ctype="application/json"):
    headers = {"X-Token": token} if token else {}
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode()
    if data is not None:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(base + path, data=data, headers=headers,
                                 method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
        return body if raw else json.loads(body)


def upload_folder(base, token, folder):
    for f in sorted(Path(folder).glob("*.wav")):
        call(base, token, f"/api/upload?name={urllib.request.quote(f.name)}",
             f.read_bytes(), ctype="application/octet-stream")


# --------------------------------------------------------------------- server

def test_token_required(server):
    base, token, _ = server
    for path in ("/api/state", "/"):
        with pytest.raises(urllib.error.HTTPError) as e:
            call(base, None, path, raw=True)
        assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, "sbagliato", "/api/state")
    assert e.value.code == 403
    html = call(base, None, f"/?t={token}", raw=True).decode()
    assert "Phase Aligner" in html and token in html


def test_static_no_traversal(server):
    base, token, _ = server
    assert b"function" in call(base, None, "/static/app.js", raw=True)
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, None, "/static/../gui_server.py", raw=True)
    assert e.value.code == 404


def test_upload_analyze_audio_export(server, sessions, tmp_path):
    base, token, _ = server
    upload_folder(base, token, sessions["drums"])
    st = call(base, token, "/api/state")
    names = [t["name"] for t in st["tracks"]]
    assert "Snare_Top.wav" in names and st["consistency_error"] is None
    assert any("OH_L.wav" in p for p in st["pairs"])

    res = call(base, token, "/api/analyze", {
        "reference": "Snare_Top.wav", "mode": "drums", "stereo_link": True,
        "tracks": {"Click.wav": {"exclude": True}}})
    truth = json.loads((Path(sessions["drums"]) / "ground_truth.json").read_text())
    decisions = {d["name"]: d for d in res["report"]["tracks"]}
    assert "Click.wav" not in decisions or decisions["Click.wav"]["role"] == "excluded"
    sb = decisions["Snare_Bottom.wav"]
    assert abs(sb["compensated_lag_samples"] - truth["Snare_Bottom.wav"]["lag"]) < 0.1
    assert sb["polarity_inverted"] is truth["Snare_Bottom.wav"]["inverted"]
    # stereo link: stesso shift per OH_L e OH_R
    assert decisions["OH_L.wav"]["compensated_lag_samples"] == decisions["OH_R.wav"]["compensated_lag_samples"]

    # A/B: stesso numero di campioni e stesso guadagno (nessuna normalizzazione separata)
    a = call(base, token, "/api/audio?kind=sum&state=before", raw=True)
    b = call(base, token, "/api/audio?kind=sum&state=after", raw=True)
    xa, sra = sf.read(io.BytesIO(a))
    xb, _ = sf.read(io.BytesIO(b))
    assert len(xa) == len(xb) and sra == 48000
    assert max(np.abs(xa).max(), np.abs(xb).max()) <= 10 ** (-1 / 20) + 1e-3
    p = call(base, token, "/api/audio?kind=pair&state=after&track=Room.wav", raw=True)
    assert sf.info(io.BytesIO(p)).frames == len(xa)

    dest = tmp_path / "export"
    out = call(base, token, "/api/export", {"dest": str(dest), "notes": "nota di prova"})
    outdir = Path(out["path"])
    assert outdir.parent == dest and outdir.name.startswith("Snare_Top_")
    assert (outdir / "Snare_Top.wav").read_bytes() == (Path(sessions["drums"]) / "Snare_Top.wav").read_bytes()
    assert not (outdir / "Click.wav").exists()
    for f in ("report_condivisione.zip", "alignment_report.json", "sum_after.wav"):
        assert (outdir / f).exists()
    src = sf.info(str(Path(sessions["drums"]) / "Room.wav"))
    dst = sf.info(str(outdir / "Room.wav"))
    assert (src.frames, src.samplerate, src.subtype) == (dst.frames, dst.samplerate, dst.subtype)

    z = zipfile.ZipFile(io.BytesIO(call(base, token, "/api/download/export.zip", raw=True)))
    assert "Room.wav" in z.namelist()


def test_report_zip_endpoint(server, sessions):
    base, token, _ = server
    upload_folder(base, token, sessions["guitar"])
    call(base, token, "/api/analyze", {"reference": "Guitar_DI.wav", "mode": "guitar-bass"})
    data = call(base, token, "/api/download/report.zip?notes=suona%20bene", raw=True)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {"report_condivisione.md", "report_grafico.png", "alignment_report.json"}
    assert not any(n.endswith(".wav") for n in z.namelist())
    md = z.read("report_condivisione.md").decode()
    assert "suona bene" in md and "Guitar_DI.wav" in md
    assert z.read("report_grafico.png")[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) < 2_000_000


def test_upload_errors_and_consistency(server, sessions, tmp_path):
    base, token, _ = server
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, token, "/api/upload?name=rotto.wav", b"non audio", ctype="application/octet-stream")
    assert e.value.code == 400
    upload_folder(base, token, sessions["guitar"])
    short = tmp_path / "Corto.wav"
    sf.write(str(short), np.zeros(1000), 48000, subtype="PCM_24")
    call(base, token, "/api/upload?name=Corto.wav", short.read_bytes(), ctype="application/octet-stream")
    st = call(base, token, "/api/state")
    assert st["consistency_error"] is None              # lunghezza diversa: ammessa
    assert any("lunghezze diverse" in n for n in st["timeline"]["notes"])
    corto = next(t for t in st["tracks"] if t["name"] == "Corto.wav")
    assert corto["start_s"] == 0 and corto["audio_s"] is None   # file silenzioso
    call(base, token, "/api/remove", {"name": "Corto.wav"})
    other = tmp_path / "Altro_sr.wav"
    sf.write(str(other), np.zeros(1000), 44100, subtype="PCM_24")
    call(base, token, "/api/upload?name=Altro_sr.wav", other.read_bytes(), ctype="application/octet-stream")
    assert call(base, token, "/api/state")["consistency_error"]
    call(base, token, "/api/remove", {"name": "Altro_sr.wav"})
    assert call(base, token, "/api/state")["consistency_error"] is None
    call(base, token, "/api/clear", {})
    assert call(base, token, "/api/state")["tracks"] == []


def test_guide_served(server):
    base, token, _ = server
    text = call(base, token, "/api/guide", raw=True).decode()
    assert "Reference" in text and "report_condivisione.zip" in text


def test_single_instance(server, tmp_path):
    base, token, _ = server
    f = tmp_path / "instance.json"
    assert phase_aligner_app.running_instance_url(f) is None
    f.write_text(json.dumps({"base": base, "token": token}))
    assert phase_aligner_app.running_instance_url(f) == f"{base}/?t={token}"
    f.write_text(json.dumps({"base": base, "token": "x"}))
    assert phase_aligner_app.running_instance_url(f) is None


def test_config_from_json_manual_lag_and_pick():
    cfg = gui_server.config_from_json({
        "reference": "A.wav", "tracks": {
            "B.wav": {"manual_lag": "1ms", "pick": 3},
            "C.wav": {"pick": 2, "polarity": "180"},
            "D.wav": {"exclude": True, "polarity": "0"}}}, 48000)
    assert cfg.manual_lag == {"B.wav": pytest.approx(48.0)}
    assert cfg.pick == {"C.wav": 2}
    assert cfg.invert == ["C.wav"] and cfg.keep_polarity == ["D.wav"] and cfg.exclude == ["D.wav"]


# --------------------------------------------------------------- report / CLI

def test_share_report_contents(sessions, tmp_path):
    tracks = audio_io.load_folder(sessions["phase"])
    s = batch.analyze_session(tracks, batch.SessionConfig(
        reference="Guitar_DI", mode="guitar-bass", spectral_phase=True))
    paths = share_report.build_share_report(s, tmp_path, "note")
    md = paths["md"].read_text(encoding="utf-8")
    for section in ("## Ambiente", "## Risultati", "## Correlazione per banda", "## Note dell'utente"):
        assert section in md
    rep = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert rep["reference"] == "Guitar_DI.wav"


def test_cli_share_report(sessions, tmp_path):
    out = tmp_path / "out"
    rc = align_cli.main([str(sessions["guitar"]), "-r", "Guitar_DI", "-m", "guitar-bass",
                         "-o", str(out), "--share-report", "--notes", "ciao"])
    assert rc == 0
    assert (out / "report_condivisione.zip").exists()
    assert "ciao" in (out / "report_condivisione.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------ installer

@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="serve bash")
def test_mac_installer_logic(tmp_path):
    """Esegue l'installer con percorsi sostituiti (spazi compresi, come su macOS)."""
    if os.environ.get("PA_SKIP_INSTALLER_TEST"):
        pytest.skip("disattivato")
    prefix = tmp_path / "Application Support" / "PhaseAligner"
    apps = tmp_path / "Applications"
    env = dict(os.environ, PA_PREFIX=str(prefix), PA_APPS_DIR=str(apps), PA_NO_OPEN="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1")
    # riusa i pacchetti gia' installati, cosi' il test non dipende dalla rete
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(prefix / "venv")], check=True)
    r = subprocess.run(["bash", str(ROOT / "mac" / "Installa Phase Aligner.command")],
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    bundle = apps / "Phase Aligner.app" / "Contents"
    plist = (bundle / "Info.plist").read_text()
    import version
    assert "<key>LSUIElement</key><true/>" in plist and version.__version__ in plist
    launcher = bundle / "MacOS" / "PhaseAligner"
    assert os.access(launcher, os.X_OK)
    assert (prefix / "app" / "gui" / "index.html").exists()
    assert (prefix / "app" / "GUIDA.md").exists()
    cli = subprocess.run([str(prefix / "bin" / "phase-align"), "--help"], capture_output=True, text=True)
    assert cli.returncode == 0 and "--share-report" in cli.stdout

    u = subprocess.run(["bash", str(ROOT / "mac" / "Disinstalla Phase Aligner.command")],
                       env=dict(env, PA_YES="1"), capture_output=True, text=True)
    assert u.returncode == 0
    assert not prefix.exists() and not (apps / "Phase Aligner.app").exists()


# -------------------------------------------------------------------- Windows

def test_windows_scripts_static():
    """Controlli statici (qui non c'e' Windows): ASCII per PowerShell 5.1, CRLF per i .bat,
    file e percorsi che gli script si aspettano."""
    w = ROOT / "windows"
    for ps in ("install.ps1", "uninstall.ps1"):
        (w / ps).read_bytes().decode("ascii")
    for bat in ("Installa Phase Aligner.bat", "Disinstalla Phase Aligner.bat", "build_standalone.bat"):
        data = (w / bat).read_bytes()
        assert data.count(b"\n") == data.count(b"\r\n") > 0
    assert (w / "icon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
    inst = (w / "install.ps1").read_text()
    for needed in ("phase_aligner_app.py", "gui", "GUIDA.md", "requirements.txt", "icon.ico"):
        assert needed in inst
        assert (ROOT / needed).exists() or (w / needed).exists()
    assert "--log-file" in inst and "--instance-file" in inst and "pythonw.exe" in inst


def test_log_file_option(tmp_path, monkeypatch):
    log = tmp_path / "sub" / "log.txt"
    instance = tmp_path / "inst.json"
    out, err = sys.stdout, sys.stderr

    def fake_serve(self):
        print("servito")
        raise KeyboardInterrupt
    monkeypatch.setattr(gui_server.ThreadingHTTPServer, "serve_forever", fake_serve)
    try:
        rc = phase_aligner_app.main(["--no-browser", "--log-file", str(log),
                                     "--instance-file", str(instance), "--idle-minutes", "0"])
    finally:
        sys.stdout.flush()
        sys.stdout, sys.stderr = out, err
    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "in esecuzione" in text and "servito" in text
    assert not instance.exists()
