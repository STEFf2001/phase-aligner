"""
share_report.py - "Report da condividere": un pacchetto piccolo con tutto il
necessario per valutare un allineamento a distanza (anche insieme a Claude).

Contenuto dello zip `report_condivisione.zip`:
  * report_condivisione.md : impostazioni, ambiente, tabella, picchi alternativi,
                             all-pass, correlazione per banda, guadagno per ottava
                             della somma, curva GCC-PHAT attorno al picco, avvisi
  * report_grafico.png     : forme d'onda sovrapposte (prima/dopo) sull'attacco piu'
                             forte, curve GCC-PHAT con i picchi, guadagno per ottava
  * alignment_report.json  : tutti i numeri in formato macchina

Nessun audio viene incluso: il pacchetto resta di poche centinaia di KB.
"""

from __future__ import annotations

import io
import json
import platform
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np

import aligner as al
import batch
import diagnostics as dg
from version import APP_NAME, __version__


def _env() -> dict:
    import scipy
    import soundfile
    return {"app": f"{APP_NAME} {__version__}", "python": platform.python_version(),
            "sistema": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "numpy": np.__version__, "scipy": scipy.__version__,
            "soundfile": soundfile.__version__}


def _targets(session: batch.Session) -> list[batch.TrackDecision]:
    # in Kit mode anche la traccia "ferma" ha un suo confronto (overhead / gruppo)
    return [d for d in session.decisions
            if d.role == "target" or (d.role == "reference" and d.compare_to is not None)]


def _refs(session: batch.Session, d: batch.TrackDecision) -> tuple[np.ndarray, np.ndarray, str]:
    """Segnale di confronto prima e dopo: il Reference, oppure (Kit mode) il riferimento della traccia."""
    if d.compare_before is not None:
        return d.compare_before, d.compare_after, d.compare_to
    r = session.reference.mono
    return r, r, "Reference"


def collect_diagnostics(session: batch.Session) -> dict:
    sr = session.sample_rate
    before, after = batch.ab_sums(session)
    diag = {"octave_gain_db": {k: round(v, 2) for k, v in dg.octave_gain_db(before, after, sr).items()},
            "tracks": {}}
    for d in _targets(session):
        t = session.track(d.name)
        rb, ra, rname = _refs(session, d)
        diag["tracks"][d.name] = {
            "compared_to": rname,
            "band_corr_before": {k: round(v, 3) for k, v in dg.band_correlations(rb, t.mono, sr).items()},
            "band_corr_after": {k: round(v, 3) for k, v in
                                dg.band_correlations(ra, al.to_mono(d.aligned), sr).items()},
            "curve_near_peak": [dg.curve_near_peak(m.result) for m in d.members],
        }
    return diag


def build_markdown(session: batch.Session, diag: dict, user_notes: str = "") -> str:
    sr = session.sample_rate
    cfg = session.config
    p = session.profile
    env = _env()
    L = [f"# Report di allineamento — {APP_NAME} {__version__}",
         f"Generato: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
         "", "## Ambiente",
         ", ".join(f"{k}: {v}" for k, v in env.items()),
         "", "## Sessione",
         f"- Reference: **{session.reference.name}** ({session.reference.describe_format()})",
         f"- Durata: {session.frames} campioni ({session.frames / sr:.2f} s), {len(session.tracks)} file",
         f"- Profilo: {p.name}, lag window {p.lag_min_ms:g}..{p.lag_max_ms:g} ms, gate {p.gate_db:g} dB",
         f"- Finestre di analisi: {session.selection.reason}",
         f"- Stereo link: {cfg.stereo_link} (strategia {cfg.link_strategy}), gruppi: "
         f"{session.groups or 'nessuno'}",
         f"- Polarita': {cfg.polarity}; forzate 180: {cfg.invert or '-'}; forzate 0: {cfg.keep_polarity or '-'}",
         f"- Scelta picco: {cfg.peak_select}; pick: {cfg.pick or '-'}; lag manuali (smp): "
         f"{ {k: round(v, 3) for k, v in cfg.manual_lag.items()} or '-'}",
         f"- All-pass: {'si' if cfg.spectral_phase else 'no'}; esclusi: {cfg.exclude or '-'}",
         "", "### File",
         ]
    for t in session.tracks:
        L.append(f"- {t.name}: {t.describe_format()}")
    if user_notes.strip():
        L += ["", "## Note dell'utente", user_notes.strip()]
    L += ["", "## Risultati", "```", batch.format_report_text(session).strip(), "```"]

    L += ["", "## Correlazione per banda (prima -> dopo)",
          "| Traccia | confronto con | basse 20-200 Hz | medie 200-2k | alte 2k-16k |", "|---|---|---|---|---|"]
    for name, t in diag["tracks"].items():
        b, a = t["band_corr_before"], t["band_corr_after"]
        L.append(f"| {name} | {t['compared_to']} | "
                 + " | ".join(f"{b[k]:+.2f} -> {a[k]:+.2f}" for k in dg.BANDS) + " |")

    if session.kit is not None:
        k = session.kit
        L += ["", "## Kit mode",
              f"- Ancoraggio: {k.config.anchor}; ambienti: {k.config.ambience}; collegamento gruppi: "
              f"{k.config.link_groups}; protezione basse: {k.config.low_guard_db:g} dB",
              f"- Criterio di successo (ottave sotto 500 Hz >= 0 dB e nessuna traccia peggiorata): "
              f"{'SI' if k.success_low and not k.worse_tracks else 'NO'}"
              + (f" (peggiorate: {', '.join(k.worse_tracks)})" if k.worse_tracks else ""),
              "", "| Gruppo | Reference | Tracce | Collegamento |", "|---|---|---|---|"]
        for g in k.groups:
            link = ("" if g.category == "ambience" else
                    f"{al.samples_to_ms(-g.link_lag, sr):+.3f} ms {180 if g.link_inverted else 0}° "
                    f"({g.link_reason})")
            L.append(f"| {g.label} | {g.reference or '-'} | {', '.join(g.tracks)} | {link} |")
        L += ["", "Gruppi riconosciuti:", ""]
        for nm, info in k.infos.items():
            L.append(f"- {nm}: {info.group} ({info.category}, {info.source}"
                     + (f" {info.confidence:.0%}" if info.source == "audio" else "") + ")")
    L += ["", "## Somma di tutte le tracce: guadagno per ottava (dopo - prima, dB)",
          "Positivo = la somma e' piu' piena dopo l'allineamento (meno cancellazioni).", "",
          "| " + " | ".join(f"{k} Hz" for k in diag["octave_gain_db"]) + " |",
          "|" + "---|" * len(diag["octave_gain_db"]),
          "| " + " | ".join(f"{v:+.1f}" for v in diag["octave_gain_db"].values()) + " |"]

    L += ["", "## Curva GCC-PHAT attorno al picco scelto",
          "Offset in ms dal picco, valore normalizzato (1 = picco piu' alto, segno = polarita').", ""]
    for d in _targets(session):
        curves = diag["tracks"][d.name]["curve_near_peak"]
        for m, c in zip(d.members, curves):
            if c:
                L.append(f"- {m.label}: " + " ".join(f"{o:+.1f}:{v:+.2f}" for o, v in c))
    L += ["", "## Finestre di analisi (s)",
          ", ".join(f"{s / sr:.3f}-{e / sr:.3f}" for s, e in session.selection.windows[:64])]
    return "\n".join(L) + "\n"


def build_figure_png(session: batch.Session, diag: dict) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sr = session.sample_rate
    targets = _targets(session)[:12]
    rows = len(targets) + 1
    fig, axes = plt.subplots(rows, 2, figsize=(13, 2.3 * rows), squeeze=False)
    center = dg.strongest_hit(session.reference.mono, session.selection.windows)

    og = diag["octave_gain_db"]
    ax = axes[0][0]
    bars = ax.bar(list(og.keys()), list(og.values()),
                  color=["#2b7bba" if v >= 0 else "#d1495b" for v in og.values()])
    for b, k in zip(bars, og.keys()):          # basse (sotto 500 Hz) in evidenza
        if float(k) < 500:
            b.set_edgecolor("k"); b.set_linewidth(1.2)
    ax.axvspan(-0.5, sum(float(k) < 500 for k in og) - 0.5, color="#eef3fa", zorder=0)
    ax.axhline(0, color="k", lw=0.6)
    ax.set_title("Somma: guadagno per ottava dopo - prima (dB)", fontsize=9)
    ax.tick_params(labelsize=7)
    ax = axes[0][1]
    names = [d.name for d in targets]
    before = [d.corr_before for d in targets]
    after = [d.corr_after for d in targets]
    y = np.arange(len(names))
    ax.barh(y - 0.2, before, 0.4, color="#bbbbbb", label="prima")
    ax.barh(y + 0.2, after, 0.4, color="#2b7bba", label="dopo")
    ax.set_yticks(y, names, fontsize=7)
    ax.set_xlim(-1, 1)
    ax.axvline(0, color="k", lw=0.6)
    ax.invert_yaxis()
    ax.legend(fontsize=7, loc="lower right")
    ax.set_title("Phase Correlation Score con il " + ("riferimento della traccia" if session.kit else "Reference"),
                 fontsize=9)
    ax.tick_params(labelsize=7)

    for row, d in enumerate(targets, start=1):
        t = session.track(d.name)
        rb, ra, rname = _refs(session, d)
        v = dg.zoom_view(ra, t.mono, al.to_mono(d.aligned), sr, center, d.applied_lag)
        tt = v["t0_ms"] + np.arange(len(v["ref"])) * v["dt_ms"]
        ax = axes[row][0]
        ax.plot(tt, v["ref"], color="k", lw=0.9, label=rname[:40])
        ax.plot(tt, v["before"], color="#d1495b", lw=0.7, alpha=0.7, label="prima")
        ax.plot(tt, v["after"], color="#2b7bba", lw=0.9, label="dopo")
        ax.set_title(f"{d.name}: shift {-d.applied_lag:+.2f} smp "
                     f"({al.samples_to_ms(d.applied_lag, sr):.3f} ms), "
                     f"{180 if d.inverted else 0}°", fontsize=8)
        ax.legend(fontsize=6, loc="upper right")
        ax.tick_params(labelsize=7)
        ax.set_xlabel("ms", fontsize=7)
        ax = axes[row][1]
        for m in d.members:
            c = dg.curve_view(m.result)
            ax.plot(c["ms"], c["v"], lw=0.7, label=m.label)
            for a in m.result.alternatives:
                y0 = float(np.interp(a.lag_samples, m.result.lags, m.result.curve) /
                           (np.max(np.abs(m.result.curve)) or 1))
                ax.plot(a.lag_ms, y0, "o", ms=5 if a.rank == m.chosen_rank else 3,
                        color="#2b7bba" if a.rank == m.chosen_rank else "#888888")
                ax.annotate(f"#{a.rank}", (a.lag_ms, y0), fontsize=6, xytext=(2, 2),
                            textcoords="offset points")
        ax.set_title("GCC-PHAT (pallino blu = picco usato)", fontsize=8)
        ax.tick_params(labelsize=7)
        ax.set_xlabel("lag ms", fontsize=7)
        if len(d.members) > 1:
            ax.legend(fontsize=6)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=80)
    plt.close(fig)
    return buf.getvalue()


def build_share_report(session: batch.Session, out_dir: str | Path,
                       user_notes: str = "") -> dict[str, Path]:
    """Scrive md + png + json + zip in out_dir; restituisce i percorsi."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    diag = collect_diagnostics(session)
    md = build_markdown(session, diag, user_notes)
    png = build_figure_png(session, diag)
    rep = batch.session_report_dict(session)
    rep["diagnostics"] = diag
    rep["environment"] = _env()
    paths = {"md": out / "report_condivisione.md", "png": out / "report_grafico.png",
             "json": out / "alignment_report_full.json", "zip": out / "report_condivisione.zip"}
    paths["md"].write_text(md, encoding="utf-8")
    paths["png"].write_bytes(png)
    paths["json"].write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    with zipfile.ZipFile(paths["zip"], "w", zipfile.ZIP_DEFLATED) as z:
        z.write(paths["md"], paths["md"].name)
        z.write(paths["png"], paths["png"].name)
        z.write(paths["json"], "alignment_report.json")
    return paths
