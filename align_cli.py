"""
align_cli.py - Batch processor multi-WAV (Milestone 2).

Esempi:
  python align_cli.py ./sessione_batteria --reference Snare_Top --mode drums --stereo-link
  python align_cli.py ./chitarre --reference Guitar_DI.wav --mode guitar-bass
  python align_cli.py ./sessione --list
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import audio_io
import batch
import kit
import presets
from profiles import PROFILES


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="align_cli.py",
        description="Allineamento di tempo e fase di tracce multi-microfono / DI+amp.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Convenzione: lag>0 = Target in ritardo sul Reference. "
               "I file originali non vengono mai modificati.")
    p.add_argument("input_dir", help="cartella con i WAV esportati dalla DAW (stesso inizio, stessa lunghezza)")
    p.add_argument("-r", "--reference", help="traccia di riferimento (nome file, con o senza .wav)")
    p.add_argument("-m", "--mode", choices=sorted(PROFILES), default="drums",
                   help="profilo di analisi (default: drums)")
    p.add_argument("--lag-min-ms", type=float, help="limite inferiore lag window in ms (default dal profilo)")
    p.add_argument("--lag-max-ms", type=float, help="limite superiore lag window in ms (default dal profilo)")
    p.add_argument("--stereo-link", action="store_true",
                   help="riconosce coppie mono L/R dal nome (OH_L/OH_R, Room L/Room R...) e applica lo stesso shift")
    p.add_argument("--link", action="append", default=[], metavar="A.wav,B.wav",
                   help="gruppo esplicito di file mono con lo stesso shift (ripetibile)")
    p.add_argument("--link-strategy", choices=batch.LINK_STRATEGIES, default="earliest",
                   help="come scegliere lo shift comune di un gruppo (default: earliest)")
    p.add_argument("-x", "--exclude", action="append", default=[], metavar="FILE",
                   help="esclude un file da analisi ed export (ripetibile)")
    p.add_argument("--polarity", choices=("auto", "off"), default="auto",
                   help="auto = inverte se rilevato; off = non inverte mai (salvo --invert)")
    p.add_argument("--invert", action="append", default=[], metavar="FILE",
                   help="forza l'inversione di polarita' di un file (ripetibile)")
    p.add_argument("--keep-polarity", action="append", default=[], metavar="FILE",
                   help="impedisce l'inversione di polarita' di un file (ripetibile)")
    p.add_argument("-o", "--output", help="cartella di output (default: <input_dir>/aligned_output)")
    p.add_argument("--refine", choices=("sinc", "parabolic"), default="sinc",
                   help="raffinamento sub-sample (default: sinc)")
    p.add_argument("--whole-file", action="store_true",
                   help="disattiva il windowing: analizza l'intero file")
    p.add_argument("--threshold-db", type=float,
                   help="gate anti-bleed: livello minimo degli attacchi rispetto al massimo del Reference "
                        "(drums -20, guitar-bass -24)")
    p.add_argument("--max-windows", type=int, help="numero massimo di finestre di analisi")
    p.add_argument("--force-low-confidence", action="store_true",
                   help="applica anche le stime poco affidabili che peggiorano la correlazione "
                        "(di default quelle tracce restano invariate)")
    p.add_argument("--snap", type=float, default=0.01, metavar="SMP",
                   help="arrotonda a shift intero (bit-exact) i lag entro SMP campioni da un intero "
                        "(default 0.01; 0 = disattivato)")
    g3 = p.add_argument_group("picchi alternativi e fase (Milestone 3)")
    g3.add_argument("--alternatives", type=int, default=5, metavar="N",
                    help="picchi riportati per traccia, principale incluso (default 5; 0 = nessuno)")
    g3.add_argument("--peak-select", choices=batch.PEAK_SELECT, default="phat",
                    help="phat = picco GCC-PHAT piu' alto (default); corr = picco con la miglior "
                         "correlazione di fase")
    g3.add_argument("--pick", action="append", default=[], metavar="FILE=N",
                    help="usa il picco numero N (dal report) per FILE (ripetibile)")
    g3.add_argument("--lag", action="append", default=[], metavar="FILE=VALORE",
                    help="ritardo manuale da compensare, con unita': 3.1ms, 149smp, 106cm (ripetibile)")
    g3.add_argument("--spectral-phase", action="store_true",
                    help="dopo l'allineamento, ottimizza la fase basse/medie con all-pass IIR")
    g3.add_argument("--spectral-range", type=float, nargs=2, metavar=("LO", "HI"),
                    help="range in Hz delle sezioni all-pass (drums 30 800, guitar-bass 40 1500)")
    g3.add_argument("--spectral-max-sections", type=int, default=None, metavar="N",
                    help="numero massimo di sezioni all-pass in cascata, 1-4 (default 2; preset layering 4)")
    g3.add_argument("--max-smear-ms", type=float, default=None, metavar="MS",
                    help="limite di smearing dell'all-pass: ritardo di gruppo massimo sopra 200 Hz "
                         "(default 1.5 ms; 0 = nessun limite)")
    g5 = p.add_argument_group("batteria intera e preset (Milestone 5)")
    g5.add_argument("--kit", action="store_true",
                    help="Kit mode: riconosce i gruppi (kick, rullante, tom, ambienti, piatti), "
                         "allinea dentro i gruppi, gli ambienti e i gruppi fra loro; --reference non serve")
    g5.add_argument("--anchor", choices=kit.ANCHORS, default="snare",
                    help="Kit mode: su cosa allineare gli ambienti (default snare)")
    g5.add_argument("--keep-ambience", action="store_true",
                    help="Kit mode: non spostare overhead e room, si allineano a loro i close mic")
    g5.add_argument("--group", action="append", default=[], metavar="FILE=GRUPPO",
                    help=f"Kit mode: corregge il gruppo di un file ({', '.join(kit.GROUP_CHOICES)})")
    g5.add_argument("--no-link", action="store_true",
                    help="Kit mode: non collegare i gruppi di close mic agli overhead")
    g5.add_argument("--show-groups", action="store_true",
                    help="Kit mode: mostra solo i gruppi riconosciuti ed esce")
    g5.add_argument("--preset", choices=("layering",),
                    help="'layering' = Layering DI + ampli: Reference DI, all-pass fino a 4 sezioni "
                         "con limite di smearing, criterio miglior correlazione")
    g5.add_argument("--amps-only", action="store_true",
                    help="con --preset layering: ottimizza la somma dei soli ampli (Reference = ampli "
                         "piu' forte, la DI diventa Target)")
    p.add_argument("--float-on-clip", action="store_true",
                   help="se uno shift frazionario supera 0 dBFS scrive quel file in float 32 invece di clippare")
    p.add_argument("--no-sums", action="store_true", help="non scrivere sum_before.wav / sum_after.wav")
    p.add_argument("--share-report", action="store_true",
                   help="crea anche report_condivisione.zip (md + grafici + json, senza audio)")
    p.add_argument("--notes", default="", help="note da inserire nel report da condividere")
    p.add_argument("--dry-run", action="store_true", help="solo analisi e tabella, nessun file scritto")
    p.add_argument("--list", action="store_true", help="elenca i file della cartella ed esce")
    return p


def _parse_links(raw: list[str]) -> list[tuple[str, ...]]:
    out = []
    for item in raw:
        names = tuple(x.strip() for x in item.split(",") if x.strip())
        if len(names) < 2:
            raise audio_io.SessionError(f"--link richiede almeno due file separati da virgola: '{item}'")
        out.append(names)
    return out


def _split_assign(item: str, opt: str) -> tuple[str, str]:
    if "=" not in item:
        raise audio_io.SessionError(f"{opt} richiede FILE=VALORE, ricevuto '{item}'")
    name, val = item.rsplit("=", 1)
    return name.strip(), val.strip()


def _parse_picks(raw: list[str]) -> dict[str, int]:
    out = {}
    for item in raw:
        name, val = _split_assign(item, "--pick")
        try:
            out[name] = int(val.lstrip("#"))
        except ValueError:
            raise audio_io.SessionError(f"--pick: '{val}' non e' un numero di picco") from None
    return out


_LAG_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*(ms|smp|samples|cm)$", re.IGNORECASE)


def parse_lag_value(val: str, sample_rate: int) -> float:
    """'3.1ms' / '149smp' / '106cm' -> campioni."""
    m = _LAG_RE.match(val.strip())
    if not m:
        raise audio_io.SessionError(f"--lag: valore '{val}' non valido; usa un'unita': "
                                    "ms, smp oppure cm (es. 3.1ms)")
    x, unit = float(m.group(1)), m.group(2).lower()
    if unit == "ms":
        return x * 1e-3 * sample_rate
    if unit == "cm":
        return x / 100.0 / 343.0 * sample_rate
    return x


def list_files(folder: str) -> None:
    tracks = audio_io.load_folder(folder)
    print(f"{len(tracks)} file in {folder}:")
    tl = audio_io.plan_timeline(tracks)
    for t in tracks:
        sr = t.sample_rate
        off = tl.offsets[t.name]
        aud = ("silenzio" if t.content is None else
               f"audio {(t.content[0] + off) / sr:.2f}-{(t.content[1] + off) / sr:.2f} s")
        print(f"  {t.name:32s} {t.describe_format()}, {off / sr:.2f}-{(off + t.frames) / sr:.2f} s, {aud}"
              + ("  [BWF]" if t.time_reference is not None else ""))
    for n in tl.notes:
        print(f"Nota: {n}")
    pairs = batch.find_stereo_pairs(tracks)
    if pairs:
        print("Coppie L/R riconosciute (attive con --stereo-link): "
              + ", ".join(f"{a}+{b}" for a, b in pairs))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # console Windows non UTF-8: niente crash su simboli
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        if args.list:
            list_files(args.input_dir)
            return 0
        if not (args.reference or args.kit or args.preset):
            list_files(args.input_dir)
            print("\nErrore: specifica il Reference con --reference NOME (oppure usa --kit o --preset)",
                  file=sys.stderr)
            return 2
        t0 = time.perf_counter()
        tracks = audio_io.load_folder(args.input_dir)
        smear = None if args.max_smear_ms == 0 else (1.5 if args.max_smear_ms is None else args.max_smear_ms)
        if args.spectral_max_sections is not None and not 1 <= args.spectral_max_sections <= 4:
            raise audio_io.SessionError("--spectral-max-sections deve essere fra 1 e 4")
        if args.kit:
            groups = dict(_split_assign(x, "--group") for x in args.group)
            bad = [v for v in groups.values() if v not in kit.GROUP_CHOICES]
            if bad:
                raise audio_io.SessionError(f"gruppo sconosciuto {bad[0]!r}: usa uno di "
                                            f"{', '.join(kit.GROUP_CHOICES)}")
            if args.show_groups:
                infos = kit.classify_tracks(tracks, groups)
                for nm, info in infos.items():
                    print(f"{nm:32s} {info.group:10s} {info.category:9s} {info.role:7s} "
                          f"({kit.describe_source(info)})")
                    if info.needs_confirm and info.detail:
                        print(f"{'':32s}   {info.detail}")
                if any(i.needs_confirm for i in infos.values()):
                    print("\nConferma o correggi le tracce segnalate con --group \"FILE=GRUPPO\" "
                          f"(gruppi: {', '.join(kit.GROUP_CHOICES)})")
                return 0
            kcfg = kit.KitConfig(
                anchor=args.anchor, ambience="keep" if args.keep_ambience else "move",
                groups=groups, exclude=args.exclude, polarity=args.polarity, invert=args.invert,
                keep_polarity=args.keep_polarity, spectral_phase=args.spectral_phase,
                spectral_max_sections=args.spectral_max_sections or 2,
                spectral_max_smear_ms=smear, link_groups=not args.no_link,
                gate_db=args.threshold_db, snap_samples=args.snap)
            session = kit.analyze_kit(tracks, kcfg)
        else:
            common = dict(
                mode=args.mode,
                lag_min_ms=args.lag_min_ms, lag_max_ms=args.lag_max_ms,
                stereo_link=args.stereo_link, links=_parse_links(args.link),
                link_strategy=args.link_strategy, exclude=args.exclude,
                polarity=args.polarity, invert=args.invert, keep_polarity=args.keep_polarity,
                refine=args.refine, whole_file=args.whole_file,
                gate_db=args.threshold_db, max_windows=args.max_windows,
                force_low_confidence=args.force_low_confidence, snap_samples=args.snap,
                n_alternatives=args.alternatives, peak_select=args.peak_select,
                pick=_parse_picks(args.pick),
                manual_lag={n: parse_lag_value(v, tracks[0].sample_rate)
                            for n, v in (_split_assign(x, "--lag") for x in args.lag)},
                spectral_phase=args.spectral_phase,
                spectral_range=tuple(args.spectral_range) if args.spectral_range else None,
                spectral_max_sections=args.spectral_max_sections or 2,
                spectral_max_smear_ms=smear)
            if args.preset == "layering":
                over = {k: v for k, v in common.items() if k not in presets.LAYERING_DEFAULTS
                        and k != "mode"}
                if args.spectral_max_sections:
                    over["spectral_max_sections"] = args.spectral_max_sections
                if args.max_smear_ms is not None:
                    over["spectral_max_smear_ms"] = smear
                cfg, why = presets.layering_config(tracks, amps_only=args.amps_only,
                                                   reference=args.reference, **over)
                print(f"Preset Layering DI + ampli: {why}\n")
            else:
                cfg = batch.SessionConfig(reference=args.reference, **common)
            session = batch.analyze_session(tracks, cfg)
        exported = None
        if not args.dry_run:
            out = Path(args.output) if args.output else Path(args.input_dir) / "aligned_output"
            exported = batch.export_session(session, out, float_on_clip=args.float_on_clip,
                                            write_sums=not args.no_sums)
        share = None
        if args.share_report:
            import share_report
            dest = (exported.output_dir if exported else
                    Path(args.output) if args.output else Path(args.input_dir) / "aligned_output")
            share = share_report.build_share_report(session, dest, args.notes)
        print(batch.format_report_text(session))
        if exported:
            print(f"Output: {exported.output_dir}")
            print(f"  {len(exported.files)} WAV allineati (stessa lunghezza, sample rate e formato)")
            if not args.no_sums:
                print(f"  A/B: {exported.sum_before.name}  vs  {exported.sum_after.name} (float 32, non normalizzati)")
            print(f"  Report: {exported.report_json.name}, {exported.report_txt.name}")
        else:
            print("Dry run: nessun file scritto.")
        if share:
            print(f"Report da condividere: {share['zip']}")
        print(f"Tempo: {time.perf_counter() - t0:.1f} s")
        return 0
    except audio_io.SessionError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
