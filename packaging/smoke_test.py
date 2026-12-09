"""
smoke_test.py - verifica un'app Phase Aligner gia' avviata (compilata o installata).

    python packaging/smoke_test.py --instance PERCORSO/instance.json [--timeout 180]

Aspetta che l'app scriva il file di istanza, poi: carica una sessione di prova,
analizza, scarica l'audio A/B e il report da condividere, chiude l'app e controlla che
il file di istanza sparisca. Esce con codice 0 se tutto va bene.
Usato dalla CI di GitHub su macOS e Windows.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def call(base, token, path, data=None, ctype="application/json", timeout=300):
    headers = {"X-Token": token}
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode()
    if data is not None:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(base + path, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def wait_instance(path: Path, timeout: float) -> tuple[str, str]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
            call(info["base"], info["token"], "/api/heartbeat", {}, timeout=5)
            return info["base"], info["token"]
        except Exception:
            time.sleep(1)
    raise SystemExit(f"FALLITO: l'app non ha risposto entro {timeout:.0f} s ({path})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True, type=Path)
    ap.add_argument("--timeout", type=float, default=180)
    args = ap.parse_args()

    import make_test_session as mts  # richiede numpy/soundfile nel Python che esegue il test

    base, token = wait_instance(args.instance, args.timeout)
    st = json.loads(call(base, token, "/api/state"))
    print(f"OK  app {st['app']} {st['version']} su {base}")
    assert b"Reference" in call(base, token, "/api/guide")
    print("OK  guida")

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(mts.make_all(Path(tmp))["guitar"])
        truth = json.loads((folder / "ground_truth.json").read_text())
        for f in sorted(folder.glob("*.wav")):
            call(base, token, "/api/upload?name=" + urllib.parse.quote(f.name), f.read_bytes(),
                 ctype="application/octet-stream")
        print("OK  upload")
        t0 = time.time()
        res = json.loads(call(base, token, "/api/analyze",
                              {"reference": "Guitar_DI.wav", "mode": "guitar-bass"}))
        dec = {d["name"]: d for d in res["report"]["tracks"]}
        for name, gt in truth.items():
            if isinstance(gt, dict) and isinstance(gt.get("lag"), (int, float)) and name in dec:
                err = abs(dec[name]["compensated_lag_samples"] - gt["lag"])
                assert err < 0.5, f"{name}: errore {err:.3f} campioni"
        print(f"OK  analisi ({time.time() - t0:.1f} s), lag entro 0.5 campioni dal valore vero")

        a = call(base, token, "/api/audio?kind=sum&state=after")
        assert a[:4] == b"RIFF"
        print("OK  audio A/B")
        z = zipfile.ZipFile(io.BytesIO(call(base, token, "/api/download/report.zip?notes=ci")))
        assert {"report_condivisione.md", "report_grafico.png"} <= set(z.namelist())
        print("OK  report da condividere (grafici matplotlib)")
        out = json.loads(call(base, token, "/api/export", {"dest": str(Path(tmp) / "export")}))
        assert "report_condivisione.zip" in out["files"]
        print(f"OK  export ({len(out['files'])} file)")

    call(base, token, "/api/quit", {})
    t0 = time.time()
    while args.instance.exists() and time.time() - t0 < 30:
        time.sleep(0.5)
    assert not args.instance.exists(), "il file di istanza non e' stato rimosso alla chiusura"
    print("OK  chiusura")
    print("SMOKE TEST SUPERATO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
