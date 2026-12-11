"""
batch.py - Motore della sessione multi-traccia (Milestone 2).

    tracks   = audio_io.load_folder(cartella)
    session  = analyze_session(tracks, SessionConfig(reference="Snare_Top.wav"))
    exported = export_session(session, "aligned_output")

Concetti
--------
* Reference: non viene mai modificato (copiato bit-exact in output).
* Gruppo: insieme di "membri" (canali mono) che ricevono lo STESSO shift e la
  STESSA polarita'. Un file stereo e' sempre un gruppo (i suoi canali non
  possono spostarsi separatamente). Con --stereo-link (o --link) anche due
  file mono L/R diventano un gruppo.
* Strategia di link: 'earliest' (lag del membro che arriva per primo, tra
  quelli affidabili), 'mean' (media dei lag), 'sum' (stima sulla somma dei
  membri). In tutti i casi la differenza di tempo tra i canali resta intatta.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

import aligner as al
import audio_io
from audio_io import AudioTrack, SessionError
import spectral
from profiles import Profile, get_profile
from windowing import WindowSelection, gate_windows_for_target, select_windows

LINK_STRATEGIES = ("earliest", "mean", "sum")
PEAK_SELECT = ("phat", "corr")

_PAIR_PATTERNS = [
    re.compile(r"^(?P<base>.+?)[ _\-.](?P<side>l|r|left|right|links|rechts|sx|dx|sinistra|destra)$",
               re.IGNORECASE),
    re.compile(r"^(?P<base>.+?)(?P<side>left|right|sinistra|destra)$", re.IGNORECASE),
]


# --------------------------------------------------------------------------- #
# Configurazione
# --------------------------------------------------------------------------- #
@dataclass
class SessionConfig:
    reference: str
    mode: str = "drums"
    lag_min_ms: float | None = None          # None = valore del profilo
    lag_max_ms: float | None = None
    stereo_link: bool = False                # auto-rileva coppie mono L/R
    links: list[tuple[str, ...]] = field(default_factory=list)   # gruppi espliciti
    link_strategy: str = "earliest"
    exclude: list[str] = field(default_factory=list)
    polarity: str = "auto"                   # 'auto' | 'off'
    invert: list[str] = field(default_factory=list)          # forza 180°
    keep_polarity: list[str] = field(default_factory=list)   # forza 0°
    refine: str = "sinc"
    whole_file: bool = False
    gate_db: float | None = None
    max_windows: int | None = None
    phat_beta: float | None = None
    force_low_confidence: bool = False       # applica anche stime inaffidabili che peggiorano la fase
    snap_samples: float = 0.01               # lag entro questa distanza da un intero -> shift intero bit-exact
    # Milestone 3
    n_alternatives: int = 5                  # picchi riportati per traccia (principale incluso)
    peak_select: str = "phat"                # 'phat' = picco GCC-PHAT piu' alto, 'corr' = miglior correlazione
    pick: dict[str, int] = field(default_factory=dict)          # file -> rank del picco scelto (1..n)
    manual_lag: dict[str, float] = field(default_factory=dict)  # file -> lag in campioni
    spectral_phase: bool = False
    spectral_range: tuple[float, float] | None = None           # Hz, default dal profilo
    spectral_max_sections: int = 2
    spectral_max_smear_ms: float | None = 1.5   # ritardo di gruppo massimo sopra 200 Hz (anti-smearing)

    def resolved_profile(self) -> Profile:
        return get_profile(self.mode).with_overrides(
            lag_min_ms=self.lag_min_ms, lag_max_ms=self.lag_max_ms,
            gate_db=self.gate_db, max_windows=self.max_windows,
            phat_beta=self.phat_beta)


# --------------------------------------------------------------------------- #
# Risultati
# --------------------------------------------------------------------------- #
@dataclass
class MemberResult:
    track: str
    channel: int | None          # None = file mono
    result: al.AlignmentResult
    n_windows: int
    chosen_rank: int = 1

    @property
    def chosen(self) -> al.PeakCandidate | None:
        alts = self.result.alternatives
        return alts[self.chosen_rank - 1] if alts and self.chosen_rank <= len(alts) else None

    @property
    def eff_lag(self) -> float:
        c = self.chosen
        return self.result.lag_samples if c is None else c.lag_samples

    @property
    def eff_inverted(self) -> bool:
        c = self.chosen
        return self.result.polarity_inverted if c is None else c.polarity_inverted

    @property
    def label(self) -> str:
        if self.channel is None:
            return self.track
        return f"{self.track}[{'LR'[self.channel] if self.channel < 2 else self.channel}]"


@dataclass
class TrackDecision:
    name: str
    role: str                    # 'reference' | 'target' | 'excluded'
    group: str | None = None
    members: list[MemberResult] = field(default_factory=list)
    applied_lag: float = 0.0     # lag compensato (lo shift applicato e' -applied_lag)
    inverted: bool = False
    polarity_source: str = ""    # 'auto' | 'forzata' | 'off' | 'reference' | 'invariata'
    snapped: bool = False        # lag arrotondato a intero (export bit-exact)
    selection: str = "auto"      # 'auto' | 'pick #k' | 'corr #k' | 'manuale'
    spectral_result: spectral.SpectralPhaseResult | None = None
    corr_before: float | None = None
    corr_after: float | None = None
    warnings: list[str] = field(default_factory=list)
    aligned: np.ndarray | None = field(default=None, repr=False)
    # Kit mode: con cosa e' stata confrontata la traccia (al posto del Reference globale)
    compare_to: str | None = None
    compare_before: np.ndarray | None = field(default=None, repr=False)
    compare_after: np.ndarray | None = field(default=None, repr=False)

    def to_dict(self, sr: int) -> dict:
        d = {
            "name": self.name,
            "role": self.role,
            "group": self.group,
            "applied_shift_samples": round(-self.applied_lag, 4),
            "compensated_lag_samples": round(self.applied_lag, 4),
            "compensated_lag_ms": round(al.samples_to_ms(self.applied_lag, sr), 4),
            "compensated_lag_cm": round(al.samples_to_cm(self.applied_lag, sr), 2),
            "polarity_inverted": self.inverted,
            "polarity_deg": 180 if self.inverted else 0,
            "polarity_source": self.polarity_source,
            "snapped_to_integer": self.snapped,
            "peak_selection": self.selection,
            "spectral_phase": None if self.spectral_result is None else self.spectral_result.to_dict(),
            "corr_before": None if self.corr_before is None else round(self.corr_before, 4),
            "corr_after": None if self.corr_after is None else round(self.corr_after, 4),
            "warnings": list(self.warnings),
        }
        if self.compare_to:
            d["compared_to"] = self.compare_to
        if self.members:
            d["detected"] = [dict(m.result.to_dict(), member=m.label, windows=m.n_windows,
                                  chosen_rank=m.chosen_rank)
                             for m in self.members]
        return d


@dataclass
class Session:
    config: SessionConfig
    profile: Profile
    sample_rate: int
    frames: int
    reference: AudioTrack
    tracks: list[AudioTrack]
    decisions: list[TrackDecision]
    selection: WindowSelection
    groups: dict[str, list[str]]
    warnings: list[str] = field(default_factory=list)
    kit: object | None = None            # kit.KitResult in Kit mode
    timeline: audio_io.Timeline | None = None   # posizione/lunghezza delle tracce originali

    def decision(self, name: str) -> TrackDecision:
        for d in self.decisions:
            if d.name == name:
                return d
        raise KeyError(name)

    def track(self, name: str) -> AudioTrack:
        for t in self.tracks:
            if t.name == name:
                return t
        raise KeyError(name)


# --------------------------------------------------------------------------- #
# Utility nomi / gruppi
# --------------------------------------------------------------------------- #
def resolve_name(query: str, tracks: list[AudioTrack]) -> AudioTrack:
    """Trova una traccia per nome file o stem, senza distinzione maiuscole."""
    q = query.strip().lower()
    q_stem = q[:-4] if q.endswith(".wav") else q
    for t in tracks:
        if t.name.lower() == q or t.stem.lower() == q_stem:
            return t
    avail = ", ".join(t.name for t in tracks)
    raise SessionError(f"Traccia '{query}' non trovata. Disponibili: {avail}")


def find_stereo_pairs(tracks: list[AudioTrack]) -> list[tuple[str, str]]:
    """Coppie mono L/R riconosciute dal nome (es. OH_L/OH_R, Room L/Room R, OHLeft/OHRight)."""
    sides: dict[str, dict[str, str]] = {}
    for t in tracks:
        if t.channels != 1:
            continue
        for pat in _PAIR_PATTERNS:
            m = pat.match(t.stem)
            if m:
                side = m.group("side").lower()
                key = "L" if side in ("l", "left", "links", "sx", "sinistra") else "R"
                base = re.sub(r"^\d+[\s_\-.]*", "", m.group("base")).strip(" _-.").lower()
                sides.setdefault(base or m.group("base").lower(), {})[key] = t.name
                break
    return [(v["L"], v["R"]) for _, v in sorted(sides.items()) if "L" in v and "R" in v]


def _build_groups(targets: list[AudioTrack], ref: AudioTrack, cfg: SessionConfig,
                  all_tracks: list[AudioTrack]) -> tuple[dict[str, list[str]], list[str]]:
    """Restituisce {nome_gruppo: [file...]} solo per i gruppi di piu' file mono."""
    warnings = []
    groups: dict[str, list[str]] = {}
    taken: set[str] = set()
    explicit = []
    for link in cfg.links:
        names = [resolve_name(n, all_tracks).name for n in link]
        if len(set(names)) < 2:
            raise SessionError(f"Il link {link} deve contenere almeno due file distinti")
        explicit.append(names)
    auto = [list(p) for p in find_stereo_pairs(all_tracks)] if cfg.stereo_link else []
    target_names = {t.name for t in targets} | {ref.name}
    for names in explicit + auto:
        names = [n for n in names if n in target_names]
        if len(names) < 2 or any(n in taken for n in names):
            continue
        frames = {next(t for t in all_tracks if t.name == n).channels for n in names}
        if frames != {1}:
            warnings.append(f"Link {names} ignorato: il link fra file e' solo per file mono")
            continue
        gname = "+".join(Path(n).stem for n in names)
        groups[gname] = names
        taken.update(names)
    return groups, warnings


# --------------------------------------------------------------------------- #
# Analisi
# --------------------------------------------------------------------------- #
def _analyze_member(ref_mono, sig, sr, profile, cfg, selection, label):
    wins = selection.windows
    if not selection.whole_file:
        wins = gate_windows_for_target(sig, selection.windows, sr, profile)
    res = al.analyze_pair(ref_mono, sig, sr, lag_min_ms=profile.lag_min_ms,
                          lag_max_ms=profile.lag_max_ms, segments=wins,
                          refine=cfg.refine, phat_beta=profile.phat_beta,
                          refine_beta=profile.refine_beta,
                          n_alternatives=cfg.n_alternatives,
                          alt_min_separation_ms=profile.alt_min_separation_ms,
                          alt_min_strength=profile.alt_min_strength)
    return res, len(wins)


def _resolve_map(mapping: dict, tracks: list[AudioTrack]) -> dict:
    return {resolve_name(k, tracks).name: v for k, v in mapping.items()}


def _forced_polarity(names: list[str], cfg: SessionConfig,
                     tracks: list[AudioTrack]) -> bool | None:
    inv = {resolve_name(n, tracks).name for n in cfg.invert}
    keep = {resolve_name(n, tracks).name for n in cfg.keep_polarity}
    if inv & keep:
        raise SessionError(f"Traccia sia in --invert che in --keep-polarity: {sorted(inv & keep)}")
    if any(n in inv for n in names):
        return True
    if any(n in keep for n in names):
        return False
    return None


def analyze_session(tracks: list[AudioTrack], cfg: SessionConfig) -> Session:
    if cfg.link_strategy not in LINK_STRATEGIES:
        raise SessionError(f"--link-strategy deve essere uno di {LINK_STRATEGIES}")
    if cfg.polarity not in ("auto", "off"):
        raise SessionError("--polarity deve essere 'auto' o 'off'")
    if cfg.peak_select not in PEAK_SELECT:
        raise SessionError(f"--peak-select deve essere uno di {PEAK_SELECT}")
    picks = _resolve_map(cfg.pick, tracks)
    manual = _resolve_map(cfg.manual_lag, tracks)
    both = set(picks) & set(manual)
    if both:
        raise SessionError(f"Traccia sia in --pick che in --lag: {sorted(both)}")
    if any(int(r) < 1 for r in picks.values()):
        raise SessionError("--pick: il numero del picco parte da 1")
    tracks, timeline = audio_io.conform_tracks(tracks)
    profile = cfg.resolved_profile()
    if profile.lag_max_ms <= profile.lag_min_ms:
        raise SessionError("--lag-max-ms deve essere maggiore di --lag-min-ms")

    ref = resolve_name(cfg.reference, tracks)
    excluded = {resolve_name(n, tracks).name for n in cfg.exclude}
    if ref.name in excluded:
        raise SessionError("Il Reference non puo' essere escluso")
    targets = [t for t in tracks if t.name != ref.name and t.name not in excluded]
    if not targets:
        raise SessionError("Nessuna traccia Target da allineare")

    sr, n = ref.sample_rate, ref.frames
    ref_mono = ref.mono
    if not np.any(ref_mono):
        raise SessionError(f"Il Reference {ref.name} e' silenzioso")

    session_warn: list[str] = list(timeline.notes)
    selection = select_windows(ref_mono, sr, profile, profile.lag_min_ms,
                               profile.lag_max_ms, whole_file=cfg.whole_file)
    if selection.whole_file and not cfg.whole_file:
        session_warn.append(f"Windowing: {selection.reason}")

    groups, gw = _build_groups(targets, ref, cfg, tracks)
    session_warn += gw
    group_of = {name: g for g, names in groups.items() for name in names}

    decisions: dict[str, TrackDecision] = {
        ref.name: TrackDecision(ref.name, "reference", group_of.get(ref.name),
                                polarity_source="reference", corr_before=1.0, corr_after=1.0,
                                aligned=ref.data)
    }
    for t in tracks:
        if t.name in excluded:
            decisions[t.name] = TrackDecision(t.name, "excluded")

    # unita' di decisione: gruppi di file linkati, oppure singoli file (mono o multicanale)
    units: list[tuple[str | None, list[AudioTrack]]] = []
    seen = set()
    for t in targets:
        if t.name in seen:
            continue
        g = group_of.get(t.name)
        if g:
            members = [next(x for x in tracks if x.name == nm) for nm in groups[g]]
            members = [m for m in members if m.name != ref.name]
            seen.update(m.name for m in members)
            units.append((g, members))
        else:
            seen.add(t.name)
            units.append((None, [t]))

    lowpsr = profile.low_confidence_psr
    for gname, unit_tracks in units:
        names = [t.name for t in unit_tracks]
        warns: list[str] = []
        ref_in_group = gname is not None and ref.name in groups[gname]

        # 1) stima per ogni membro (ogni canale di ogni file)
        members: list[MemberResult] = []
        for t in unit_tracks:
            chans = [None] if t.channels == 1 else list(range(t.channels))
            for c in chans:
                sig = t.data[:, 0] if c is None else t.data[:, c]
                if not np.any(sig):
                    warns.append(f"{t.name}{'' if c is None else f'[{c}]'}: canale silenzioso, ignorato")
                    continue
                res, nw = _analyze_member(ref_mono, sig, sr, profile, cfg, selection, t.name)
                members.append(MemberResult(t.name, c, res, nw))

        # 1b) scelta del picco: --pick, --peak-select corr, oppure il principale
        sel_label = "auto"
        user_choice = False
        for m in members:
            alts = m.result.alternatives
            if m.track in picks:
                r = int(picks[m.track])
                if r > len(alts):
                    raise SessionError(f"--pick {m.track}={r}: disponibili solo {len(alts)} picchi "
                                       f"({', '.join(f'#{c.rank} {c.lag_ms:.3f} ms' for c in alts)})")
                m.chosen_rank = r
                sel_label, user_choice = f"pick #{r}", True
            elif cfg.peak_select == "corr" and alts:
                best = max(alts, key=lambda c: c.corr_if_applied)
                m.chosen_rank = best.rank
                if best.rank != 1:
                    sel_label = f"corr #{best.rank}"
            pre = "" if m.channel is None else f"{m.label}: "
            if m.result.periodicity_ms:
                warns.append(f"{pre}picchi periodici ogni {m.result.periodicity_ms:.2f} ms "
                             f"(~{1000.0 / m.result.periodicity_ms:.1f} Hz: segnale tonale, riff o "
                             "armoniche stazionarie): verifica il picco scelto o restringi la lag window")
            ph = next((c for c in alts if c.note == "PHAT puro"), None)
            if cfg.peak_select == "phat" and ph is not None and m.track not in picks \
                    and ph.corr_if_applied >= alts[0].corr_if_applied - 0.02:
                warns.append(f"{pre}due stime del ritardo non concordano: {alts[0].lag_samples:.2f} smp "
                             f"(stima fine, usata) e {ph.lag_samples:.2f} smp (picco PHAT puro, #{ph.rank}, "
                             f"corr {ph.corr_if_applied:+.3f}); succede con microfoni dal suono molto diverso: "
                             f"confronta a orecchio scegliendo il picco #{ph.rank}")
            if cfg.peak_select == "phat" and m.track not in picks and len(alts) > 1:
                main = alts[0]
                w_lo, w_hi = m.result.lag_window_samples
                edge = max(2.0, al.ms_to_samples(0.5, sr))
                better = [c for c in alts[1:] if c.strength >= 0.3
                          and w_lo + edge < c.lag_samples < w_hi - edge
                          and c.corr_if_applied > main.corr_if_applied + 0.05]
                if better:
                    b = max(better, key=lambda c: c.corr_if_applied)
                    warns.append(f"{pre}il picco #{b.rank} ({b.lag_ms:.3f} ms) darebbe "
                                 f"correlazione {b.corr_if_applied:+.3f} contro {main.corr_if_applied:+.3f}: "
                                 f"--pick {m.track}={b.rank} per sceglierlo")

        # 2) decisione del lag comune
        is_group = len(members) > 1 or ref_in_group
        if ref_in_group:
            lag, auto_inv = 0.0, False
            warns.append("partner del Reference in un gruppo stereo: non spostato per "
                         "preservare l'immagine stereo")
        elif not members:
            lag, auto_inv = 0.0, False
            warns.append("traccia silenziosa: copiata senza modifiche")
        elif any(nm in manual for nm in names):
            lag = float(next(manual[nm] for nm in names if nm in manual))
            mono_sum = np.sum([t.mono for t in unit_tracks], axis=0)
            auto_inv = al.correlation_at_lag(ref_mono, mono_sum, lag) < 0
            sel_label, user_choice = "manuale", True
        elif len(members) == 1:
            m0 = members[0]
            lag, auto_inv = m0.eff_lag, m0.eff_inverted
        else:
            reliable = [m for m in members if m.result.peak_to_sidelobe >= lowpsr
                        and not m.result.at_window_edge] or members
            if user_choice:
                reliable = [m for m in members if m.track in picks]
            if cfg.link_strategy == "earliest" or (user_choice and cfg.link_strategy == "sum"):
                lag = min(m.eff_lag for m in reliable)
            elif cfg.link_strategy == "mean":
                lag = float(np.mean([m.eff_lag for m in reliable]))
            else:
                summed = np.zeros(n)
                for t in unit_tracks:
                    summed += t.data.sum(axis=1)
                r_sum, _ = _analyze_member(ref_mono, summed, sr, profile, cfg, selection, "sum")
                lag = r_sum.lag_samples
            weights = sum(m.result.xcorr_coeff_at_lag for m in members)
            auto_inv = bool(weights < 0)
            if user_choice:
                auto_inv = bool(sum(-1 if m.eff_inverted else 1 for m in reliable) < 0)
            spread = max(m.eff_lag for m in members) - min(m.eff_lag for m in members)
            if spread > 0:
                warns.append(f"link ({cfg.link_strategy}): differenza interna tra i membri "
                             f"{al.samples_to_ms(spread, sr):.3f} ms preservata")

        snapped = False
        if lag != 0.0 and cfg.snap_samples > 0 and abs(lag - round(lag)) <= cfg.snap_samples:
            lag, snapped = float(round(lag)), True

        # 3) polarita'
        forced = _forced_polarity(names, cfg, tracks)
        if ref_in_group and forced is None:
            inverted, psrc = False, "reference"
        elif forced is not None:
            inverted, psrc = forced, "forzata"
        elif cfg.polarity == "off":
            inverted, psrc = False, "off"
        else:
            inverted, psrc = auto_inv, "auto"
        if is_group and len(members) > 1:
            signs = {m.result.polarity_inverted for m in members}
            if len(signs) > 1:
                warns.append("i membri del gruppo hanno polarita' rilevate diverse: "
                             "applicata quella prevalente a tutti")

        # 4) avvisi di affidabilita'
        for m in members:
            if m.result.at_window_edge:
                warns.append(f"{'' if m.channel is None else m.label + ': '}picco sul bordo della lag window "
                             f"({profile.lag_min_ms:g}..{profile.lag_max_ms:g} ms): allargala")
            if m.result.peak_to_sidelobe < lowpsr:
                warns.append(f"stima poco affidabile per {m.label} (PSR {m.result.peak_to_sidelobe:.3f} "
                             f"< {lowpsr:g})")

        # 5) applicazione e correlazione prima/dopo (per file)
        def _apply(lag_, inv_):
            outs = []
            for t in unit_tracks:
                y = al.shift_signal(t.data, -lag_) if lag_ != 0.0 else t.data.copy()
                outs.append(-y if inv_ else y)
            return outs

        aligned = _apply(lag, inverted)
        before = [al.phase_correlation(ref_mono, t.mono) for t in unit_tracks]

        # 6) ottimizzazione di fase all-pass (opzionale, stesso filtro per tutto il gruppo).
        #    Va PRIMA della verifica di affidabilita': con forti rotazioni di fase in basso
        #    il solo spostamento temporale puo' peggiorare la correlazione, mentre
        #    tempo + all-pass la migliora.
        sp_res = None
        if cfg.spectral_phase and not ref_in_group and members:
            f_rng = cfg.spectral_range or (profile.spectral_f_lo, profile.spectral_f_hi)
            chans = [y[:, c] for y in aligned for c in range(y.shape[1])]
            sp_res = spectral.optimize_allpass(ref_mono, chans, sr, f_range=f_rng,
                                               max_sections=cfg.spectral_max_sections,
                                               max_smear_ms=cfg.spectral_max_smear_ms)
            if sp_res.applied:
                aligned = [spectral.apply_allpass(y, sp_res.sections, sr) for y in aligned]
                if sp_res.hf_polarity_flip:
                    f1 = min(x.f0_hz for x in sp_res.sections if x.order == 1)
                    warns.append(f"all-pass: la sezione del 1° ordine porta a -180° la fase sopra "
                                 f"~{10 * f1:.0f} Hz, cioe' inverte la polarita' dei transienti "
                                 "rispetto alle basse: verifica il risultato a orecchio")
                lo, hi = f_rng
                edge = [x for x in sp_res.sections if x.f0_hz <= lo * 1.01 or x.f0_hz >= hi * 0.99]
                if edge:
                    warns.append(f"all-pass: {edge[0].label()} e' al limite del range {lo:.0f}-{hi:.0f} Hz "
                                 "(l'ottimo potrebbe essere fuori): prova ad allargare il range in Avanzate "
                                 "e confronta a orecchio")
        after = [al.phase_correlation(ref_mono, al.to_mono(y)) for y in aligned]

        unreliable = bool(members) and all(m.result.peak_to_sidelobe < lowpsr or m.result.at_window_edge
                                           for m in members)
        worse = float(np.mean(after)) < float(np.mean(before)) - 0.02
        if unreliable and worse and not ref_in_group and not cfg.force_low_confidence \
                and not user_choice:
            what = "tempo + all-pass" if sp_res is not None and sp_res.applied else "stima"
            warns.append(f"STIMA SCARTATA: poco affidabile e peggiorativa ({what}: lag {lag:.2f} smp, "
                         f"corr {np.mean(before):+.3f} -> {np.mean(after):+.3f}); traccia lasciata "
                         "invariata. Usa --force-low-confidence per applicarla comunque")
            lag = 0.0
            inverted = forced if forced is not None else False
            psrc = "forzata" if forced is not None else "invariata"
            snapped = False
            sel_label = "auto"
            sp_res = None
            aligned = _apply(lag, inverted)
            after = [al.phase_correlation(ref_mono, al.to_mono(y)) for y in aligned]
        elif worse and not ref_in_group:
            warns.append("la correlazione con il Reference peggiora dopo l'allineamento: "
                         "verifica a orecchio (possibile scelta di gruppo o spazialita')")

        for t, y, cb, ca in zip(unit_tracks, aligned, before, after):
            decisions[t.name] = TrackDecision(
                t.name, "target", gname, [m for m in members if m.track == t.name],
                applied_lag=float(lag), inverted=bool(inverted), polarity_source=psrc,
                corr_before=cb, corr_after=ca, warnings=list(warns), aligned=y,
                snapped=snapped, selection=sel_label, spectral_result=sp_res)

    ordered = [decisions[ref.name]] + [decisions[t.name] for t in tracks if t.name != ref.name]
    session = Session(cfg, profile, sr, n, ref, tracks, ordered, selection, groups, session_warn)
    session.timeline = timeline
    return session


# --------------------------------------------------------------------------- #
# Somme A/B
# --------------------------------------------------------------------------- #
def _mix(arrays: list[np.ndarray]) -> np.ndarray:
    max_ch = max(a.shape[1] for a in arrays)
    out_ch = 2 if max_ch == 2 else 1
    n = arrays[0].shape[0]
    out = np.zeros((n, out_ch))
    for a in arrays:
        if a.shape[1] == out_ch:
            out += a
        elif a.shape[1] == 1:
            out += a  # mono al centro: stesso segnale su entrambi i canali
        else:
            out += a.mean(axis=1, keepdims=True)
    return out


def ab_sums(session: Session) -> tuple[np.ndarray, np.ndarray]:
    used = [d for d in session.decisions if d.role in ("reference", "target")]
    before = _mix([session.track(d.name).data for d in used])
    after = _mix([d.aligned for d in used])
    return before, after


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
@dataclass
class ExportResult:
    output_dir: Path
    files: dict[str, audio_io.WriteInfo]
    report_json: Path
    report_txt: Path
    sum_before: Path
    sum_after: Path


def export_session(session: Session, output_dir: str | Path, *,
                   float_on_clip: bool = False, write_sums: bool = True) -> ExportResult:
    out = Path(output_dir)
    in_dir = session.reference.path.parent.resolve()
    if out.resolve() == in_dir:
        raise SessionError("La cartella di output deve essere diversa da quella di input "
                           "(i file originali non vengono mai sovrascritti)")
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, audio_io.WriteInfo] = {}
    for d in session.decisions:
        if d.role == "excluded":
            continue
        t = session.track(d.name)
        dest = out / t.name
        untouched = t.offset == 0 and t.frames == (t.orig_frames or t.frames)
        if d.role == "reference" and untouched:
            shutil.copy2(t.path, dest)   # bit-exact, metadati inclusi
            files[t.name] = audio_io.WriteInfo(dest, t.subtype, 0, _peak_db(t.data))
            continue
        # Reference allungato/spostato sulla timeline: stessi campioni (bit-exact) + silenzio
        info = audio_io.write_like(dest, t.data if d.role == "reference" else d.aligned, t,
                                   float_on_clip=float_on_clip)
        tl = session.timeline
        if tl is not None and tl.start_time_reference is not None:
            audio_io.write_bext(dest, audio_io.make_bext(t.bext, tl.start_time_reference))
        if info.clipped_samples:
            d.warnings.append(f"ATTENZIONE: {info.clipped_samples} campioni oltre 0 dBFS "
                              f"(picco {info.peak_dbfs:+.2f} dBFS) tagliati nel formato "
                              f"{t.subtype}: usa --float-on-clip o abbassa il livello in DAW")
        elif info.subtype != t.subtype:
            d.warnings.append(f"scritto in {info.subtype} invece di {t.subtype} per evitare "
                              f"il clipping (picco {info.peak_dbfs:+.2f} dBFS)")
        files[t.name] = info

    sb = out / "sum_before.wav"
    sa = out / "sum_after.wav"
    if write_sums:
        before, after = ab_sums(session)
        audio_io.write_float_wav(sb, before, session.sample_rate)
        audio_io.write_float_wav(sa, after, session.sample_rate)

    rj = out / "alignment_report.json"
    rt = out / "alignment_report.txt"
    rep = session_report_dict(session, files)
    rj.write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    rt.write_text(format_report_text(session), encoding="utf-8")
    return ExportResult(out, files, rj, rt, sb, sa)


def _peak_db(x: np.ndarray) -> float:
    p = float(np.max(np.abs(x))) if x.size else 0.0
    return 20 * np.log10(p) if p > 0 else float("-inf")


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
def session_report_dict(session: Session, files: dict | None = None) -> dict:
    cfg = session.config
    sr = session.sample_rate
    rep = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "convention": "lag>0 = Target in ritardo sul Reference; shift applicato = -lag",
        "speed_of_sound_m_s": al.SPEED_OF_SOUND_M_S,
        "reference": session.reference.name,
        "sample_rate": sr,
        "frames": session.frames,
        "duration_s": round(session.frames / sr, 6),
        "mode": cfg.mode,
        "profile": session.profile.to_dict(),
        "lag_window_samples": [int(np.ceil(al.ms_to_samples(session.profile.lag_min_ms, sr))),
                               int(np.floor(al.ms_to_samples(session.profile.lag_max_ms, sr)))],
        "settings": {
            "stereo_link": cfg.stereo_link, "links": [list(x) for x in cfg.links],
            "link_strategy": cfg.link_strategy, "polarity": cfg.polarity,
            "invert": cfg.invert, "keep_polarity": cfg.keep_polarity,
            "exclude": cfg.exclude, "refine": cfg.refine, "whole_file": cfg.whole_file,
            "force_low_confidence": cfg.force_low_confidence,
            "peak_select": cfg.peak_select, "pick": cfg.pick, "manual_lag_samples": cfg.manual_lag,
            "n_alternatives": cfg.n_alternatives, "spectral_phase": cfg.spectral_phase,
            "spectral_range_hz": list(cfg.spectral_range) if cfg.spectral_range else None,
            "spectral_max_sections": cfg.spectral_max_sections,
            "spectral_max_smear_ms": cfg.spectral_max_smear_ms,
            "snap_samples": cfg.snap_samples,
        },
        "groups": session.groups,
        "analysis_windows": {
            "count": len(session.selection.windows),
            "whole_file": session.selection.whole_file,
            "info": session.selection.reason,
            "windows_s": [[round(s / sr, 4), round(e / sr, 4)] for s, e in session.selection.windows],
        },
        "tracks": [d.to_dict(sr) for d in session.decisions],
        "warnings": session.warnings,
    }
    if session.kit is not None:
        rep["kit"] = session.kit.to_dict(sr)
    rep["timeline"] = timeline_dict(session)
    if files:
        for t in rep["tracks"]:
            w = files.get(t["name"])
            if w:
                t["output"] = {"file": w.path.name, "subtype": w.subtype,
                               "clipped_samples": w.clipped_samples,
                               "peak_dbfs": None if not np.isfinite(w.peak_dbfs) else round(w.peak_dbfs, 2)}
    return rep


def format_table(session: Session) -> str:
    sr = session.sample_rate
    cols = ["Traccia", "Ruolo", "Rilevato[smp]", "Picco", "Shift[smp]", "ms", "cm", "Pol",
            "PSR", "Fin.", "AP", "Corr pre", "Corr post"]
    rows = []
    for d in session.decisions:
        if d.role == "excluded":
            rows.append([d.name, "escluso"] + [""] * (len(cols) - 2))
            continue
        if d.role == "reference":
            rows.append([d.name, "REF", "-", "-", "0", "0.000", "0.00", "0°", "-", "-", "-",
                         "+1.000", "+1.000"])
            continue
        det = "/".join(f"{m.result.lag_samples:.3f}" for m in d.members) or "-"
        psr = "/".join(f"{m.result.peak_to_sidelobe:.1f}" if np.isfinite(m.result.peak_to_sidelobe)
                       else f"c{m.result.hits.agree:.0%}" if getattr(m.result, "hits", None) else "-"
                       for m in d.members) or "-"
        nwin = "/".join(str(m.n_windows) for m in d.members) or "-"
        if session.kit is not None:
            role = d.group or "-"
        else:
            role = "target" if not d.group else f"link:{d.group}"
        if d.polarity_source == "invariata":
            role += " (invariata)"
        shift = -d.applied_lag + 0.0
        shift_s = f"{shift:+.0f}" if d.snapped or shift == 0 else f"{shift:+.3f}"
        peak = {"auto": "#1", "manuale": "man"}.get(d.selection, d.selection.split()[-1])
        if session.kit is not None and d.members:
            # Kit mode: stima effettivamente usata a ogni passo (il #1 o quello a correlazione migliore)
            det = "/".join(f"{(m.chosen.lag_samples if m.chosen else m.result.lag_samples):.3f}"
                           for m in d.members)
            peak = "/".join(f"#{m.chosen_rank}" for m in d.members)
        if d.selection.startswith("pick"):
            peak += "*"
        sp = d.spectral_result
        ap = "-" if sp is None else (str(len(sp.sections)) if sp.applied else "no")
        rows.append([d.name, role, det, peak, shift_s,
                     f"{al.samples_to_ms(d.applied_lag, sr):.3f}",
                     f"{al.samples_to_cm(d.applied_lag, sr):.2f}",
                     ("180°" if d.inverted else "0°") + ("*" if d.polarity_source == "forzata" else ""),
                     psr, nwin, ap, f"{d.corr_before:+.3f}", f"{d.corr_after:+.3f}"])
    widths = [max(len(c), *(len(r[i]) for r in rows)) for i, c in enumerate(cols)]
    left = {0, 1}
    def fmt(r):
        return "  ".join(v.ljust(w) if i in left else v.rjust(w) for i, (v, w) in enumerate(zip(r, widths)))
    line = "-" * len(fmt(cols))
    return "\n".join([fmt(cols), line] + [fmt(r) for r in rows])


def timeline_dict(session: Session) -> dict:
    """Dove stava ogni file originale sulla timeline comune e dove c'e' audio."""
    sr = session.sample_rate
    tl = session.timeline
    out = {"frames": session.frames, "duration_s": round(session.frames / sr, 4),
           "used_bwf": bool(tl and tl.used_bwf),
           "start_time_reference": tl.start_time_reference if tl else None,
           "notes": list(tl.notes) if tl else [], "tracks": {}}
    for t in session.tracks:
        out["tracks"][t.name] = {
            "start_s": round(t.offset / sr, 4),
            "end_s": round((t.offset + (t.orig_frames or t.frames)) / sr, 4),
            "audio_s": None if t.content is None else [round(t.content[0] / sr, 3),
                                                        round(t.content[1] / sr, 3)],
            "bwf_time_reference": t.time_reference}
    return out


def format_timeline(session: Session) -> str:
    sr = session.sample_rate
    rows = [f"TIMELINE (durata comune {session.frames / sr:.2f} s"
            + (", posizioni dal timestamp BWF" if session.timeline and session.timeline.used_bwf else "")
            + ")"]
    w = max(len(t.name) for t in session.tracks)
    for t in session.tracks:
        end = (t.offset + (t.orig_frames or t.frames)) / sr
        aud = "silenzio" if t.content is None else f"{t.content[0] / sr:7.2f} - {t.content[1] / sr:7.2f} s"
        rows.append(f"  {t.name:{w}s}  file {t.offset / sr:7.2f} - {end:7.2f} s   audio {aud}")
    return "\n".join(rows)


def format_report_text(session: Session) -> str:
    p = session.profile
    sr = session.sample_rate
    head = [
        "ALIGNMENT REPORT",
        f"Reference : {session.reference.name}  ({session.reference.describe_format()})",
        f"Durata    : {session.frames} campioni ({session.frames / sr:.3f} s)",
        f"Profilo   : {p.name}  | lag window {p.lag_min_ms:g}..{p.lag_max_ms:g} ms "
        f"| finestre: {session.selection.reason}",
        "Convenzione: 'Rilevato' = ritardo del Target sul Reference; 'Shift' = spostamento applicato "
        "(negativo = anticipato; intero = shift bit-exact). ms/cm = ritardo compensato. "
        "* = polarita' forzata / picco scelto a mano. Picco: #1 = principale, man = lag manuale. "
        "AP = sezioni all-pass applicate.",
        "",
        format_table(session),
    ]
    if session.kit is not None:
        import kit as kit_mod
        head[4] = ("Convenzione: Kit mode. 'Shift' = spostamento totale applicato (interno al gruppo + "
                   "blocco + ambienti). 'Corr' = correlazione con il riferimento della traccia "
                   "(Reference del gruppo, overhead o ancoraggio: vedi KIT MODE). "
                   "AP = sezioni all-pass applicate.")
        head += ["", kit_mod.format_kit_text(session).rstrip()]
    alt_lines = []
    for d in session.decisions:
        for m in d.members:
            alts = m.result.alternatives
            if len(alts) < 2:
                continue
            alt_lines.append(f"{m.label}" + (f"   [periodo {m.result.periodicity_ms:.2f} ms]"
                                            if m.result.periodicity_ms else ""))
            for c in alts:
                mark = ">" if c.rank == m.chosen_rank else " "
                alt_lines.append(f"  {mark}#{c.rank}  {c.lag_samples:10.3f} smp  {c.lag_ms:8.3f} ms  "
                                 f"{c.offset_from_main_ms:+8.3f} ms  forza {c.strength:4.2f}  "
                                 f"{'180' if c.polarity_inverted else '  0'}°  corr {c.corr_if_applied:+.3f}"
                                 + (f"  ({c.note})" if c.note else ""))
    if alt_lines:
        head += ["", "PICCHI ALTERNATIVI (> = scelto; --pick FILE=N per cambiarlo; "
                 "offset rispetto al #1)"] + alt_lines
    sp_lines = []
    for d in session.decisions:
        sp = d.spectral_result
        if sp is None:
            continue
        state = "APPLICATO" if sp.applied else "non applicato"
        sp_lines.append(f"{d.name:24s} {state:14s} {sp.label():32s} corr {sp.corr_before:+.3f} -> "
                        f"{sp.corr_after:+.3f} (media canali) | banda {sp.band_hz[0]:.0f}-{sp.band_hz[1]:.0f} Hz "
                        f"{sp.band_corr_before:+.3f} -> {sp.band_corr_after:+.3f}"
                        + ("" if sp.applied else f" ({sp.reason})"))
    if sp_lines:
        head += ["", "FASE SPETTRALE (all-pass IIR causale, modulo 1: nessun cambio di EQ, "
                 "nessun pre-ringing)"] + sp_lines
    if session.timeline is not None and session.timeline.notes:
        head += ["", format_timeline(session)]
    notes = []
    for w in session.warnings:
        notes.append(f"- {w}")
    for d in session.decisions:
        for w in d.warnings:
            notes.append(f"- {d.name}: {w}")
    if notes:
        head += ["", "NOTE / AVVISI"] + notes
    return "\n".join(head) + "\n"
