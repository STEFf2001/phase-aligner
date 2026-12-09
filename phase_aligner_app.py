"""
phase_aligner_app.py - Avvio della GUI.

    python phase_aligner_app.py            # apre il browser sull'app
    python phase_aligner_app.py --no-browser --port 8765

L'app si chiude con il pulsante "Chiudi" oppure da sola qualche minuto dopo
che la pagina e' stata chiusa.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

import gui_server
from version import APP_NAME, __version__


def default_log_file() -> Path:
    """Log dell'app autonoma: Mac ~/Library/Logs/PhaseAligner.log,
    Windows %LOCALAPPDATA%\\PhaseAligner\\log.txt, altrove ~/.phasealigner/log.txt."""
    import os
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "PhaseAligner.log"
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "PhaseAligner" / "log.txt"
    return Path.home() / ".phasealigner" / "log.txt"


def _safe_console() -> None:
    """Evita UnicodeEncodeError su console/pipe non UTF-8 (Windows)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def running_instance_url(instance_file: Path) -> str | None:
    """URL di un'istanza gia' attiva (se risponde), altrimenti None."""
    try:
        info = json.loads(instance_file.read_text(encoding="utf-8"))
        req = urllib.request.Request(f"{info['base']}/api/heartbeat", data=b"{}", method="POST",
                                     headers={"X-Token": info["token"]})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            if r.status == 200:
                return f"{info['base']}/?t={info['token']}"
    except Exception:
        return None
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"{APP_NAME} {__version__} - interfaccia grafica")
    ap.add_argument("--port", type=int, default=0, help="porta locale (default: libera a caso)")
    ap.add_argument("--no-browser", action="store_true", help="non aprire il browser")
    ap.add_argument("--idle-minutes", type=float, default=10.0,
                    help="chiusura automatica dopo N minuti senza la pagina aperta (default 10)")
    ap.add_argument("--instance-file", type=Path,
                    help="file di stato per avere una sola istanza (usato dalle app Mac/Windows)")
    ap.add_argument("--log-file", type=Path,
                    help="scrive messaggi ed errori in questo file (usato dall'app Windows senza console)")
    args = ap.parse_args(argv)
    if args.log_file is None and getattr(sys, "frozen", False):
        args.log_file = default_log_file()
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        log = open(args.log_file, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    else:
        _safe_console()

    if args.instance_file is None and getattr(sys, "frozen", False):
        # app autonoma (PyInstaller): una sola istanza anche senza installer
        import tempfile
        args.instance_file = Path(tempfile.gettempdir()) / "PhaseAligner_instance.json"
    if args.instance_file:
        existing = running_instance_url(args.instance_file)
        if existing:
            print(f"{APP_NAME} e' gia' aperto: {existing}")
            if not args.no_browser:
                webbrowser.open(existing)
            return 0

    server, state, token = gui_server.create_server(args.port)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    url = f"{base}/?t={token}"
    if args.instance_file:
        args.instance_file.parent.mkdir(parents=True, exist_ok=True)
        args.instance_file.write_text(json.dumps({"base": base, "token": token}), encoding="utf-8")
    print(f"{APP_NAME} {__version__} in esecuzione: {url}")
    print("Per chiudere: pulsante 'Chiudi' nella pagina (o Ctrl+C qui).", flush=True)
    if args.idle_minutes > 0:
        threading.Thread(target=gui_server.idle_watchdog,
                         args=(server, state, args.idle_minutes * 60), daemon=True).start()
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.cleanup()
        if args.instance_file:
            try:
                args.instance_file.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
