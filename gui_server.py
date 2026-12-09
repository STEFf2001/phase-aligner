"""
gui_server.py - Server locale della GUI (Milestone 4).

Solo libreria standard (http.server): nessun framework da installare e
pacchettizzazione semplice su macOS. Ascolta SOLO su 127.0.0.1 e ogni
chiamata API richiede un token casuale generato all'avvio (le altre pagine
web aperte nel browser non possono comandare l'app).

API (JSON salvo dove indicato):
  POST /api/upload?name=F      corpo = byte del WAV (drag & drop)
  POST /api/remove {name}      POST /api/clear
  GET  /api/state              file caricati, coppie L/R, profili, ultimo risultato
  POST /api/analyze {config}   analisi -> tabella, report, viste grafiche
  GET  /api/audio?kind=sum|pair&state=before|after[&track=F]   WAV di ascolto
  POST /api/export {dest}      scrive WAV allineati + report + report da condividere
  GET  /api/download/export.zip   GET /api/download/report.zip
  POST /api/open {path}        apre una cartella nel Finder
  GET  /api/guide              testo della guida (markdown)
  POST /api/heartbeat          POST /api/quit
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np
import soundfile as sf

import aligner as al
import align_cli
import audio_io
import batch
import diagnostics as dg
import share_report
from profiles import PROFILES
from version import APP_NAME, __version__


def resource_dir() -> Path:
    """Cartella delle risorse (funziona anche dentro un'app PyInstaller)."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else Path(__file__).resolve().parent


STATIC_DIR = resource_dir() / "gui"
GUIDE_PATH = resource_dir() / "GUIDA.md"
MAX_UPLOAD = 2 * 1024 ** 3


def default_export_root() -> Path:
    music = Path.home() / "Music"
    return (music if music.is_dir() else Path.home()) / "Phase Aligner"


class AppState:
    def __init__(self, workdir: Path | None = None):
        self.workdir = Path(workdir or tempfile.mkdtemp(prefix="phase_aligner_"))
        self.upload_dir = self.workdir / "input"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.tracks: dict[str, audio_io.AudioTrack] = {}
        self.session: batch.Session | None = None
        self.last_config: dict | None = None
        self.audio_cache: dict[tuple, bytes] = {}
        self.last_export: Path | None = None
        self.lock = threading.RLock()
        self.last_seen = time.time()
        self.seen_once = False

    # ---------------- file
    def add_file(self, name: str, data: bytes) -> audio_io.AudioTrack:
        name = Path(name).name
        if Path(name).suffix.lower() not in audio_io.AUDIO_EXTENSIONS:
            raise audio_io.SessionError(f"{name}: sono accettati solo file .wav")
        dest = self.upload_dir / name
        dest.write_bytes(data)
        try:
            t = audio_io.read_track(dest)
        except Exception as exc:  # file danneggiato o non WAV
            dest.unlink(missing_ok=True)
            raise audio_io.SessionError(f"{name}: impossibile leggere il file ({exc})") from exc
        with self.lock:
            self.tracks[name] = t
            self.invalidate()
        return t

    def remove(self, name: str) -> None:
        with self.lock:
            self.tracks.pop(name, None)
            (self.upload_dir / name).unlink(missing_ok=True)
            self.invalidate()

    def clear(self) -> None:
        with self.lock:
            for n in list(self.tracks):
                self.remove(n)

    def invalidate(self) -> None:
        self.session = None
        self.audio_cache.clear()

    def sorted_tracks(self) -> list[audio_io.AudioTrack]:
        return sorted(self.tracks.values(), key=lambda t: t.name.lower())

    def consistency_message(self) -> str | None:
        tr = self.sorted_tracks()
        if len(tr) < 2:
            return None
        try:
            audio_io.check_consistency(tr)
        except audio_io.SessionError as exc:
            return str(exc)
        return None

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Conversione configurazione GUI -> SessionConfig
# --------------------------------------------------------------------------- #
def config_from_json(c: dict, sample_rate: int) -> batch.SessionConfig:
    def num(key):
        v = c.get(key)
        return None if v in (None, "") else float(v)

    tracks = c.get("tracks", {})
    manual = {}
    for name, tc in tracks.items():
        lag = (tc.get("manual_lag") or "").strip()
        if lag:
            manual[name] = align_cli.parse_lag_value(lag, sample_rate)
    sp_range = None
    if c.get("spectral_lo") not in (None, "") and c.get("spectral_hi") not in (None, ""):
        sp_range = (float(c["spectral_lo"]), float(c["spectral_hi"]))
    return batch.SessionConfig(
        reference=c["reference"],
        mode=c.get("mode", "drums"),
        lag_min_ms=num("lag_min_ms"), lag_max_ms=num("lag_max_ms"),
        stereo_link=bool(c.get("stereo_link")),
        link_strategy=c.get("link_strategy", "earliest"),
        exclude=[n for n, tc in tracks.items() if tc.get("exclude")],
        polarity=c.get("polarity", "auto"),
        invert=[n for n, tc in tracks.items() if tc.get("polarity") == "180"],
        keep_polarity=[n for n, tc in tracks.items() if tc.get("polarity") == "0"],
        gate_db=num("threshold_db"),
        whole_file=bool(c.get("whole_file")),
        force_low_confidence=bool(c.get("force_low_confidence")),
        peak_select=c.get("peak_select", "phat"),
        pick={n: int(tc["pick"]) for n, tc in tracks.items()
              if tc.get("pick") not in (None, "", 0, "0", 1, "1") and n not in manual},
        manual_lag=manual,
        spectral_phase=bool(c.get("spectral_phase")),
        spectral_range=sp_range,
    )


def session_view(session: batch.Session) -> dict:
    sr = session.sample_rate
    rep = batch.session_report_dict(session)
    center = dg.strongest_hit(session.reference.mono, session.selection.windows)
    views = {}
    for d in session.decisions:
        if d.role != "target":
            continue
        t = session.track(d.name)
        views[d.name] = {
            "zoom": dg.zoom_view(session.reference.mono, t.mono, al.to_mono(d.aligned), sr,
                                 center, d.applied_lag),
            "curves": [{"label": m.label, "chosen_rank": m.chosen_rank, **dg.curve_view(m.result),
                        "alternatives": [a.to_dict() for a in m.result.alternatives],
                        "periodicity_ms": m.result.periodicity_ms}
                       for m in d.members],
        }
    return {"report": rep, "text": batch.format_report_text(session), "views": views}


# --------------------------------------------------------------------------- #
# Audio di ascolto (A/B)
# --------------------------------------------------------------------------- #
def _wav16(x: np.ndarray, sr: int) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.clip(x, -1.0, 1.0), sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def preview_pair(state: AppState, kind: str, track: str | None) -> tuple[np.ndarray, np.ndarray]:
    s = state.session
    if kind == "sum":
        return batch.ab_sums(s)
    d = s.decision(track)
    if d.role != "target":
        raise audio_io.SessionError(f"{track} non e' una traccia Target")
    ref = s.reference.data
    before = batch._mix([ref, s.track(track).data])
    after = batch._mix([ref, d.aligned])
    return before, after


def preview_audio(state: AppState, kind: str, which: str, track: str | None) -> bytes:
    key = (kind, which, track)
    with state.lock:
        if key in state.audio_cache:
            return state.audio_cache[key]
        if state.session is None:
            raise audio_io.SessionError("Esegui prima l'analisi")
        before, after = preview_pair(state, kind, track)
        # stesso guadagno per A e B: il confronto resta onesto, niente clipping in ascolto
        peak = max(float(np.max(np.abs(before))), float(np.max(np.abs(after))), 1e-9)
        g = min(1.0, 0.891 / peak)
        sr = state.session.sample_rate
        state.audio_cache[(kind, "before", track)] = _wav16(before * g, sr)
        state.audio_cache[(kind, "after", track)] = _wav16(after * g, sr)
        return state.audio_cache[key]


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def make_handler(state: AppState, token: str, server_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"PhaseAligner/{__version__}"

        def log_message(self, fmt, *args):  # silenzioso
            pass

        # ---------- risposte
        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _error(self, msg: str, code: int = 400):
            self._json({"error": msg}, code)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise audio_io.SessionError("File troppo grande")
            return self.rfile.read(n) if n else b""

        def _authorized(self, query: dict) -> bool:
            t = self.headers.get("X-Token") or (query.get("t") or [""])[0]
            return secrets.compare_digest(t, token)

        # ---------- routing
        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _route(self, method: str):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            path = url.path
            try:
                if method == "GET" and path in ("/", "/index.html"):
                    if not self._authorized(q):
                        return self._send(403, "Apri l'app dal suo collegamento.".encode(),
                                          "text/plain; charset=utf-8")
                    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
                    html = html.replace("__TOKEN__", token).replace("__VERSION__", __version__)
                    return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                if method == "GET" and path.startswith("/static/"):
                    f = (STATIC_DIR / unquote(path[len("/static/"):])).resolve()
                    if STATIC_DIR.resolve() not in f.parents or not f.is_file():
                        return self._error("non trovato", 404)
                    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                    return self._send(200, f.read_bytes(), ctype)
                if not path.startswith("/api/"):
                    return self._error("non trovato", 404)
                if not self._authorized(q):
                    return self._error("token non valido", 403)
                state.last_seen = time.time()
                state.seen_once = True
                handler = getattr(self, f"api_{method.lower()}_{path[5:].replace('/', '_').replace('.', '_')}",
                                  None)
                if handler is None:
                    return self._error("endpoint sconosciuto", 404)
                return handler(q)
            except audio_io.SessionError as exc:
                return self._error(str(exc))
            except (KeyError, ValueError) as exc:
                return self._error(f"Richiesta non valida: {exc}")
            except Exception as exc:  # errore inatteso: messaggio leggibile + traccia in console
                traceback.print_exc()
                return self._error(f"Errore interno: {exc}", 500)

        # ---------- API
        def api_get_state(self, q):
            with state.lock:
                tr = state.sorted_tracks()
                pairs = batch.find_stereo_pairs(tr)
                self._json({
                    "app": APP_NAME, "version": __version__,
                    "tracks": [{"name": t.name, "format": t.describe_format(),
                                "duration_s": round(t.frames / t.sample_rate, 3),
                                "frames": t.frames, "channels": t.channels,
                                "sample_rate": t.sample_rate, "subtype": t.subtype} for t in tr],
                    "pairs": pairs,
                    "consistency_error": state.consistency_message(),
                    "profiles": {k: p.to_dict() for k, p in PROFILES.items()},
                    "default_export": str(default_export_root()),
                    "has_session": state.session is not None,
                })

        def api_post_upload(self, q):
            name = (q.get("name") or [""])[0]
            if not name:
                return self._error("nome file mancante")
            t = state.add_file(unquote(name), self._body())
            self._json({"ok": True, "name": t.name, "format": t.describe_format()})

        def api_post_remove(self, q):
            state.remove(json.loads(self._body() or b"{}")["name"])
            self._json({"ok": True})

        def api_post_clear(self, q):
            state.clear()
            self._json({"ok": True})

        def api_post_analyze(self, q):
            c = json.loads(self._body() or b"{}")
            with state.lock:
                tr = state.sorted_tracks()
                if len(tr) < 2:
                    raise audio_io.SessionError("Carica almeno due file (Reference + Target)")
                msg = state.consistency_message()
                if msg:
                    raise audio_io.SessionError(msg)
                cfg = config_from_json(c, tr[0].sample_rate)
                t0 = time.time()
                session = batch.analyze_session(tr, cfg)
                state.session = session
                state.last_config = c
                state.audio_cache.clear()
                view = session_view(session)
                view["elapsed_s"] = round(time.time() - t0, 2)
                self._json(view)

        def api_get_audio(self, q):
            kind = (q.get("kind") or ["sum"])[0]
            which = (q.get("state") or ["after"])[0]
            track = (q.get("track") or [None])[0]
            if kind not in ("sum", "pair") or which not in ("before", "after"):
                return self._error("parametri audio non validi")
            self._send(200, preview_audio(state, kind, which, track), "audio/wav")

        def _require_session(self) -> batch.Session:
            if state.session is None:
                raise audio_io.SessionError("Esegui prima l'analisi")
            return state.session

        def api_post_export(self, q):
            c = json.loads(self._body() or b"{}")
            with state.lock:
                s = self._require_session()
                root = Path(os.path.expanduser(c.get("dest") or str(default_export_root())))
                stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                out = root / f"{Path(s.reference.name).stem}_{stamp}"
                exp = batch.export_session(s, out, float_on_clip=bool(c.get("float_on_clip")))
                share_report.build_share_report(s, out, user_notes=c.get("notes", ""))
                state.last_export = out
                self._json({"ok": True, "path": str(out),
                            "files": sorted(p.name for p in out.iterdir()),
                            "warnings": [f"{d.name}: {w}" for d in s.decisions for w in d.warnings
                                         if "0 dBFS" in w or "FLOAT" in w]})

        def api_get_download_export_zip(self, q):
            if not state.last_export or not state.last_export.is_dir():
                return self._error("Nessun export disponibile: esporta prima")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                for f in sorted(state.last_export.iterdir()):
                    z.write(f, f.name)
            name = f"{state.last_export.name}.zip"
            self._send(200, buf.getvalue(), "application/zip",
                       {"Content-Disposition": f'attachment; filename="{name}"'})

        def api_get_download_report_zip(self, q):
            notes = (q.get("notes") or [""])[0]
            with state.lock:
                s = self._require_session()
                tmp = Path(tempfile.mkdtemp(dir=state.workdir))
                paths = share_report.build_share_report(s, tmp, user_notes=notes)
                data = paths["zip"].read_bytes()
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
            self._send(200, data, "application/zip",
                       {"Content-Disposition": f'attachment; filename="report_condivisione_{stamp}.zip"'})

        def api_post_open(self, q):
            p = json.loads(self._body() or b"{}").get("path") or ""
            if not p or not Path(p).exists():
                return self._error("Cartella inesistente")
            opener = "open" if sys.platform == "darwin" else ("explorer" if os.name == "nt" else "xdg-open")
            try:
                subprocess.Popen([opener, p])
            except OSError as exc:
                return self._error(f"Impossibile aprire la cartella: {exc}")
            self._json({"ok": True})

        def api_get_guide(self, q):
            text = GUIDE_PATH.read_text(encoding="utf-8") if GUIDE_PATH.exists() else "Guida non trovata."
            self._send(200, text.encode("utf-8"), "text/markdown; charset=utf-8")

        def api_post_heartbeat(self, q):
            self._json({"ok": True})

        def api_post_quit(self, q):
            self._json({"ok": True})
            threading.Thread(target=server_ref["server"].shutdown, daemon=True).start()

    return Handler


def create_server(port: int = 0, workdir: Path | None = None,
                  token: str | None = None) -> tuple[ThreadingHTTPServer, AppState, str]:
    state = AppState(workdir)
    token = token or secrets.token_urlsafe(24)
    ref: dict = {}
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state, token, ref))
    server.daemon_threads = True
    ref["server"] = server
    return server, state, token


def idle_watchdog(server: ThreadingHTTPServer, state: AppState, timeout_s: float) -> None:
    """Chiude l'app se la pagina e' stata chiusa (nessun heartbeat per timeout_s)."""
    while True:
        time.sleep(5)
        if state.seen_once and time.time() - state.last_seen > timeout_s:
            server.shutdown()
            return
