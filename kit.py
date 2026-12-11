"""
kit.py - "Kit mode": allineamento automatico della batteria intera (Milestone 5).

    session = analyze_kit(tracks, KitConfig(anchor="snare"))
    batch.export_session(session, "out")        # stesso export / report delle altre modalita'

Passi
-----
1. Gruppi: dal nome dei file (Kick In/Out/Sub, Snare Top/Bottom, Tom 1/2/Floor,
   OH/Room, HH/Ride...), dall'audio quando il nome non basta, o scelti dall'utente.
2. Dentro ogni gruppo di close mic: Reference del gruppo (Kick In, Snare Top,
   Tom Top...), finestre sugli attacchi dello STRUMENTO del gruppo, polarita'
   e all-pass facoltativo (il motore di batch.analyze_session).
3. Ambienti (OH, Room) allineati all'ancoraggio (rullante, kick o media dei
   due), con le coppie L/R linkate; oppure lasciati fermi ("keep").
4. Collegamento: ogni gruppo di close mic si sposta IN BLOCCO per sommare al
   meglio con gli overhead sul proprio strumento (kick sui colpi di kick
   negli OH, rullante sui colpi di rullante...). Gli spostamenti interni del
   gruppo restano quelli del passo 2.
5. Protezioni: tom e piatti con stima poco affidabile non si spostano; ogni
   passo che fa perdere piu' di `low_guard_db` alla somma del kit in una
   delle ottave 63/125/250 Hz viene annullato e segnalato.
6. Report: gruppi, passi, guadagno per ottava della somma del kit e verifica
   del criterio di successo (nessuna perdita sotto 500 Hz oltre 0.25 dB, nessuna traccia
   peggiorata).

Le operazioni di ogni traccia (ritardo totale, polarita', all-pass) vengono
composte e applicate UNA sola volta all'audio originale.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import scipy.signal as sps

import aligner as al
import audio_io
import batch
import classify
import hits
import diagnostics as dg
import spectral
from audio_io import AudioTrack, SessionError
from profiles import DRUMS
from windowing import WindowSelection, build_windows, detect_onsets, envelope_db, select_windows

CATEGORIES = ("kick", "snare", "tom", "ambience", "cymbal", "other")
CATEGORY_LABEL = {"kick": "Kick", "snare": "Rullante", "tom": "Tom", "ambience": "Ambienti",
                  "cymbal": "Piatti", "other": "Altro"}
ANCHORS = ("snare", "kick", "kick+snare")
AMBIENCE_MODES = ("move", "keep")
# scelte offerte all'utente per correggere il gruppo
GROUP_CHOICES = ["Kick", "Kick In", "Kick Out", "Kick Sub", "Rullante", "Rullante sopra", "Rullante sotto",
                 "Tom 1", "Tom 2", "Tom 3", "Tom 4", "Floor", "Floor 2",
                 "Ambienti", "Piatti", "Altro", "Escludi"]
# scelte che fissano anche il ruolo del microfono nel gruppo
CHOICE_ROLE = {"Kick In": ("Kick", "in"), "Kick Out": ("Kick", "out"), "Kick Sub": ("Kick", "sub"),
               "Rullante sopra": ("Rullante", "top"), "Rullante sotto": ("Rullante", "bottom")}
GUARD_OCTAVES = ("63", "125", "250")            # protezione sulle basse (60-250 Hz)
SUCCESS_OCTAVES = ("31.5", "63", "125", "250")  # criterio di successo: ottave sotto 500 Hz
CYMBAL_MIN_AGREE = 0.75    # piatti: idem per collegarli agli overhead
ROOM_MIN_AGREE = 0.75      # room: quota minima di colpi d'accordo per spostarla
INTERNAL_MIN_GAIN = 0.03   # passo 2: guadagno minimo di correlazione per spostare una traccia
SUCCESS_TOL_DB = 0.25   # perdita tollerata per "nessuna perdita": sotto la soglia di udibilita'
                        # e dentro la variabilita' della misura per ottava

INTERNAL_LAG_MS = (-10.0, 15.0)    # close mic dello stesso strumento
AMBIENCE_LAG_MS = (-5.0, 60.0)     # ambienti rispetto al close mic dell'ancoraggio
LINK_LAG_MS = (-45.0, 15.0)        # close mic rispetto agli overhead
# banda usata per collegare un gruppo agli overhead: negli OH i piatti dominano
# le alte, e con lo sbiancamento PHAT "vincerebbero" sui colpi di kick e tom
LINK_BAND_HZ: dict[str, tuple] = {}   # vuoto = banda intera (le prove con filtri peggiorano il PSR)
LINK_PHAT_BETA = 0.8
HIT_BANDS_HZ = ((100.0, 3000.0), (40.0, 400.0), (150.0, 6000.0))   # bande provate colpo per colpo
LINK_MIN_GAIN = 0.005             # un collegamento si applica solo se migliora la somma con gli OH               # OH pieni di piatti: un po' meno sbiancamento delle alte


# --------------------------------------------------------------------------- #
# Configurazione e risultati
# --------------------------------------------------------------------------- #
@dataclass
class KitConfig:
    anchor: str = "snare"                     # 'snare' | 'kick' | 'kick+snare'
    ambience: str = "move"                    # 'move' = ambienti all'ancoraggio, 'keep' = fermi
    groups: dict[str, str] = field(default_factory=dict)   # file -> gruppo scelto dall'utente
    exclude: list[str] = field(default_factory=list)
    polarity: str = "auto"
    invert: list[str] = field(default_factory=list)
    keep_polarity: list[str] = field(default_factory=list)
    spectral_phase: bool = False
    spectral_max_sections: int = 2
    spectral_max_smear_ms: float | None = 1.5
    link_groups: bool = True                  # passo 4
    low_guard_db: float = 0.5                 # perdita massima tollerata per ottava (passo 5)
    gate_db: float | None = None
    snap_samples: float = 0.01


@dataclass
class KitTrackInfo:
    name: str
    category: str          # una di CATEGORIES (o 'excluded')
    group: str             # etichetta del gruppo: 'Kick', 'Rullante', 'Tom 1', 'OH', 'HH'...
    role: str = ""         # in/out/sub/top/bottom/main...
    source: str = "nome"   # 'audio' | 'audio+nome' | 'nome' | 'utente'
    confidence: float = 1.0
    detail: str = ""
    name_hint: str = ""    # cosa suggerisce il nome del file ('' = niente)
    audio_hint: str = ""   # cosa suggerisce l'audio ('' = niente)
    needs_confirm: bool = False   # proposta incerta o nome e audio in disaccordo
    reason: str = ""              # perche' va confermata, in breve

    def to_dict(self) -> dict:
        return {"name": self.name, "category": self.category, "group": self.group,
                "role": self.role, "source": self.source,
                "confidence": round(self.confidence, 2), "detail": self.detail,
                "name_hint": self.name_hint, "audio_hint": self.audio_hint,
                "needs_confirm": self.needs_confirm, "reason": self.reason}


@dataclass
class KitStep:
    title: str
    applied: bool
    reason: str = ""
    octave_delta_db: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"title": self.title, "applied": self.applied, "reason": self.reason,
                "octave_delta_db": {k: round(v, 2) for k, v in self.octave_delta_db.items()}}


@dataclass
class KitGroup:
    label: str
    category: str
    tracks: list[str]
    reference: str | None = None          # Reference interno del gruppo
    link_lag: float = 0.0                 # spostamento in blocco (lag compensato, campioni)
    link_inverted: bool = False
    link_result: al.AlignmentResult | None = None
    link_corr_before: float | None = None
    link_corr_after: float | None = None
    link_reason: str = ""
    units: list[list[str]] = field(default_factory=list)   # solo ambienti: coppie / singoli

    def to_dict(self, sr: int) -> dict:
        return {"label": self.label, "category": self.category, "tracks": self.tracks,
                "reference": self.reference, "units": self.units,
                "link_lag_samples": round(self.link_lag, 4),
                "link_lag_ms": round(al.samples_to_ms(self.link_lag, sr), 4),
                "link_inverted": self.link_inverted,
                "link_corr_before": None if self.link_corr_before is None else round(self.link_corr_before, 4),
                "link_corr_after": None if self.link_corr_after is None else round(self.link_corr_after, 4),
                "link_reason": self.link_reason}


@dataclass
class KitResult:
    config: KitConfig
    infos: dict[str, KitTrackInfo]
    groups: list[KitGroup]
    steps: list[KitStep]
    anchor_tracks: list[str]
    link_reference: list[str]              # tracce usate come riferimento del passo 4
    octave_gain_db: dict[str, float]       # somma del kit, dopo - prima
    success_low: bool
    worse_tracks: list[str]

    def to_dict(self, sr: int) -> dict:
        c = self.config
        return {"anchor": c.anchor, "ambience": c.ambience, "link_groups": c.link_groups,
                "low_guard_db": c.low_guard_db,
                "tracks": {k: v.to_dict() for k, v in self.infos.items()},
                "groups": [g.to_dict(sr) for g in self.groups],
                "steps": [s.to_dict() for s in self.steps],
                "anchor_tracks": self.anchor_tracks, "link_reference": self.link_reference,
                "octave_gain_db": {k: round(v, 2) for k, v in self.octave_gain_db.items()},
                "success": {"low_octaves_ok": self.success_low, "worse_tracks": self.worse_tracks}}


# --------------------------------------------------------------------------- #
# 1) Riconoscimento dei gruppi
# --------------------------------------------------------------------------- #
_AMB = {"oh", "ohl", "ohr", "overhead", "overheads", "ovh", "room", "rooms", "rm", "amb",
        "ambience", "ambient", "crush", "far", "hall", "trash", "mono room", "stereo room"}
_KICK = {"kick", "kik", "kck", "bd", "bassdrum", "cassa", "grancassa", "subkick", "kd"}
_SNARE = {"snare", "sn", "snr", "sd", "rullante", "rull"}
_TOM = {"tom", "toms", "floor", "ft", "rack", "rt", "timpano", "floortom", "tt", "hitom", "lotom"}
_FLOOR = {"floor", "ft", "timpano", "floortom", "lotom"}
_CYM = {"hh", "hat", "hats", "hihat", "charleston", "ride", "crash", "china", "splash",
        "cym", "cymbal", "cymbals", "stack", "bell", "hhat"}
_BOTTOM = {"bottom", "bot", "btm", "under", "down", "bt", "dn", "low"}
_TOP = {"top", "up", "tp"}
_SAMPLE = {"sample", "samples", "smp", "samp", "trig", "trigger", "trigg", "replace"}


_ROLE_WORDS = {"in", "out", "inside", "outside", "front", "reso", "sub", "top", "up", "bottom", "bot",
               "btm", "down", "dn", "under", "main", "mono", "stereo", "l", "r", "left", "right",
               "close", "far", "hi", "lo", "high", "low", "drums", "drum", "kit"} | _SAMPLE


def _vocab() -> set[str]:
    return _AMB | _KICK | _SNARE | _TOM | _CYM | _ROLE_WORDS


def _split_glued(tok: str, vocab: set[str]) -> list[str]:
    """'snareup' -> ['snare', 'up'], 'kickin' -> ['kick', 'in'] (parole incollate)."""
    if tok in vocab or tok.isdigit() or len(tok) < 4:
        return [tok]
    for i in range(len(tok) - 1, 1, -1):
        head, tail = tok[:i], tok[i:]
        if head in vocab and len(head) >= 3:
            rest = _split_glued(tail, vocab)
            if all(r in vocab or r.isdigit() for r in rest):
                return [head] + rest
    return [tok]


def _tokens(stem: str) -> list[str]:
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)          # CamelCase: SnareUp -> Snare Up
    s = s.lower()
    s = re.sub(r"[_\-.()\[\]]+", " ", s)
    s = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", s)
    vocab = _vocab()
    toks = [w for t in s.split() for w in _split_glued(t, vocab)]
    # "hi hat", "bass drum", "sub kick", "over head" -> una parola
    joined = []
    i = 0
    while i < len(toks):
        pair = " ".join(toks[i:i + 2])
        if pair in ("hi hat", "bass drum", "sub kick", "over head", "floor tom", "mono room",
                    "stereo room", "high tom", "low tom", "hi tom", "lo tom"):
            joined.append({"hi hat": "hihat", "bass drum": "bassdrum", "sub kick": "subkick",
                           "over head": "overhead", "floor tom": "floortom",
                           "high tom": "hitom", "hi tom": "hitom",
                           "low tom": "lotom", "lo tom": "lotom"}.get(pair, pair))
            i += 2
        else:
            joined.append(toks[i])
            i += 1
    return joined


def classify_by_name(stem: str) -> KitTrackInfo | None:
    toks = _tokens(stem)
    st = set(toks)
    num = next((t for t in toks if t.isdigit() and len(t) <= 2), None)
    # i numeri iniziali di traccia ("01 Kick In") non sono numeri di tom
    if toks and toks[0].isdigit() and num == toks[0] and toks[0] not in toks[1:]:
        rest = [t for t in toks[1:] if t.isdigit() and len(t) <= 2]
        num = rest[0] if rest else None
    if st & _AMB or any(t.startswith("overhead") for t in toks):
        return KitTrackInfo(stem, "ambience", "Ambienti", "oh" if st & {"oh", "ohl", "ohr", "overhead",
                                                                        "overheads", "ovh"}
                            or any(t.startswith("overhead") for t in toks) else "room")
    if st & _KICK or ("sub" in st and not st & _SNARE):
        if st & _SAMPLE:
            role = "sample"
        elif st & {"sub", "subkick"}:
            role = "sub"
        elif st & {"in", "inside", "beater", "int"}:
            role = "in"
        elif st & {"out", "outside", "front", "reso", "ext"}:
            role = "out"
        else:
            role = "main"
        return KitTrackInfo(stem, "kick", "Kick", role)
    if st & _SNARE:
        role = ("sample" if st & _SAMPLE else "bottom" if st & _BOTTOM
                else ("top" if st & _TOP else "main"))
        return KitTrackInfo(stem, "snare", "Rullante", role)
    if st & _TOM:
        floor = bool(st & _FLOOR)
        label = ("Floor" if floor else "Tom") + (f" {int(num)}" if num else "")
        if floor and num == "1":
            label = "Floor"
        role = "bottom" if st & _BOTTOM else ("top" if st & _TOP else "main")
        return KitTrackInfo(stem, "tom", label, role)
    if st & _CYM or "hi" in st and "hat" in st:
        label = "HH" if st & {"hh", "hat", "hats", "hihat", "charleston", "hhat"} else next(
            (w.capitalize() for w in ("ride", "china", "crash", "splash", "stack") if w in st), "Piatti")
        return KitTrackInfo(stem, "cymbal", label, "main")
    return None


def _category_of_label(label: str) -> str:
    low = CHOICE_ROLE.get(label, (label, ""))[0].lower()
    if low == "kick":
        return "kick"
    if low == "rullante":
        return "snare"
    if low.startswith("tom") or low.startswith("floor"):
        return "tom"
    if low == "ambienti":
        return "ambience"
    if low == "piatti":
        return "cymbal"
    if low == "escludi":
        return "excluded"
    return "other"


def _hint(category: str, group: str) -> str:
    return group if category in ("tom", "cymbal") else CATEGORY_LABEL.get(category, group)


def _impossible(name_cat: str, audio: classify.AudioGuess) -> bool:
    """Il nome e l'audio sono in conflitto in modo fisicamente netto (uno spettro da piatto
    su una traccia chiamata cassa/rullante/tom, o il contrario): solo allora l'audio puo'
    smentire un nome chiaro."""
    drums = ("kick", "snare", "tom")
    if audio.confidence < classify.CONFIRM_BELOW:
        return False
    return ((name_cat in drums and audio.category == "cymbal")
            or (name_cat == "cymbal" and audio.category == "kick"))


def combine(stem: str, name: KitTrackInfo | None, audio: classify.AudioGuess | None) -> KitTrackInfo:
    """Proposta finale. Un nome chiaro (Kick, SnareUp, Tom 2, OH, Room, HiHat...) decide:
    il fonico sa cosa ha registrato, mentre dall'audio un close mic con molto rientro puo'
    sembrare un ambiente. L'audio decide sui nomi anonimi (Audio 01, Track 09), conferma il
    nome, sceglie i ruoli (sopra/sotto, dentro/fuori) e smentisce il nome solo se il
    conflitto e' netto (vedi _impossible)."""
    nh = _hint(name.category, name.group) if name else ""
    ah = _hint(audio.category, audio.label) if audio and audio.category != "other" else ""
    if audio is None or audio.category == "other":
        if name is None:
            return KitTrackInfo(stem, "other", stem, "main", "audio", audio.confidence if audio else 0.3,
                                audio.detail if audio else "", "", "", True,
                                "l'audio non basta a riconoscerla")
        why = (audio.detail + "; " if audio else "") + "riconosciuta solo dal nome"
        return KitTrackInfo(stem, name.category, name.group, name.role, "nome", 0.8, why, nh, "", False, "")
    if name is None:
        unsure = audio.confidence < classify.CONFIRM_BELOW
        return KitTrackInfo(stem, audio.category, audio.label, audio.role or "main", "audio",
                            audio.confidence, audio.detail, "", ah, unsure,
                            (audio.reason or "proposta incerta") if unsure else "")
    if name.category == audio.category:
        # d'accordo: etichetta e ruolo dal nome (Floor, China, Top...), fiducia piu' alta
        label = name.group if audio.category in ("tom", "cymbal") else audio.label
        role = name.role if name.role and name.role != "main" else (audio.role or "main")
        conf = min(1.0, audio.confidence + 0.3)
        unsure = conf < classify.CONFIRM_BELOW
        return KitTrackInfo(stem, audio.category, label, role, "audio+nome", conf, audio.detail,
                            nh, ah, unsure, "proposta incerta" if unsure else "")
    why = f"il nome fa pensare a {nh}, l'audio a {ah}; {audio.detail}"
    reason = f"il nome dice {nh}, l'audio {ah}"
    if _impossible(name.category, audio):
        return KitTrackInfo(stem, audio.category, audio.label, audio.role or "main", "audio",
                            0.5, why, nh, ah, True, reason)
    return KitTrackInfo(stem, name.category, name.group, name.role, "nome", 0.85,
                        f"dal nome (l'audio farebbe pensare a {ah}); {audio.detail}", nh, ah, False, "")


def describe_source(info: KitTrackInfo) -> str:
    """Da dove viene il gruppo, in parole: per report, CLI e GUI."""
    if info.source == "utente":
        return "scelto dall'utente"
    base = {"audio": "dall'audio", "audio+nome": "dall'audio, il nome concorda",
            "nome": "solo dal nome"}.get(info.source, info.source)
    return f"{base}, {info.confidence:.0%}" + (", DA CONFERMARE" if info.needs_confirm else "")


def classify_tracks(tracks: list[AudioTrack], overrides: dict[str, str] | None = None
                    ) -> dict[str, KitTrackInfo]:
    """Gruppo di ogni traccia: scelta dell'utente, altrimenti proposta dall'audio
    (sull'intera sessione) confrontata con il nome del file."""
    overrides = {batch.resolve_name(k, tracks).name: v for k, v in (overrides or {}).items()}
    infos: dict[str, KitTrackInfo] = {}
    todo = [t for t in tracks if t.name not in overrides]
    guesses = classify.classify_session(tracks) if todo else {}
    for t in tracks:
        by_name = classify_by_name(t.stem)
        if t.name in overrides:
            label = overrides[t.name]
            cat = _category_of_label(label)
            g = guesses.get(t.name)
            fixed = CHOICE_ROLE.get(label)
            if fixed:
                label = fixed[0]
            if fixed:
                role = fixed[1]
            elif by_name and by_name.category == cat:
                role = by_name.role
            elif g is not None and g.category == cat:
                role = g.role or "main"
            else:
                role = "main"
            if cat == "cymbal" and label == "Piatti" and by_name and by_name.category == "cymbal":
                label = by_name.group            # HH, Ride, China... dal nome
            elif cat == "cymbal" or cat == "other":
                label = t.stem if label in ("Piatti", "Altro") else label
            infos[t.name] = KitTrackInfo(t.name, cat, label, role, "utente", 1.0)
            continue
        info = combine(t.stem, by_name, guesses.get(t.name))
        info.name = t.name
        infos[t.name] = info
    return infos


_REF_PRIORITY = {
    "kick": ["in", "main", "out", "sub"],
    "snare": ["top", "main", "bottom"],
    "tom": ["top", "main", "bottom"],
}


def _pick_reference(category: str, infos: list[KitTrackInfo]) -> str:
    order = _REF_PRIORITY.get(category, [])
    return min(infos, key=lambda i: (order.index(i.role) if i.role in order else len(order),
                                     i.name)).name


# --------------------------------------------------------------------------- #
# Operazioni per traccia e somma del kit
# --------------------------------------------------------------------------- #
@dataclass
class _Op:
    lag: float = 0.0
    inverted: bool = False
    sections: list = field(default_factory=list)


class _KitState:
    """Operazioni correnti di ogni traccia, rendering con cache, somma del kit."""

    def __init__(self, tracks: list[AudioTrack], used: list[str]):
        self.tracks = {t.name: t for t in tracks}
        self.used = used
        self.ops: dict[str, _Op] = {n: _Op() for n in used}
        # ultime 2 versioni per traccia: _protect toglie e rimette un passo,
        # alternando sempre fra due stati (evita di ricalcolare lo shift FFT)
        self._cache: dict[str, list[tuple[tuple, np.ndarray]]] = {}
        self._mono: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
        self.sr = tracks[0].sample_rate

    @staticmethod
    def _key(op: _Op) -> tuple:
        return (round(op.lag, 6), op.inverted, tuple((s.order, round(s.f0_hz, 4), round(s.q, 4))
                                                     for s in op.sections))

    def render(self, name: str) -> np.ndarray:
        op = self.ops[name]
        k = self._key(op)
        entries = self._cache.setdefault(name, [])
        for i, (kk, yy) in enumerate(entries):
            if kk == k:
                if i:
                    entries.insert(0, entries.pop(i))
                return yy
        x = self.tracks[name].data
        y = al.shift_signal(x, -op.lag) if op.lag != 0.0 else x.copy()
        if op.inverted:
            y = -y
        if op.sections:
            y = spectral.apply_allpass(y, op.sections, self.sr)
        entries.insert(0, (k, y))
        del entries[2:]
        return y

    def mono(self, name: str) -> np.ndarray:
        y = self.render(name)
        if y.ndim == 1 or y.shape[1] == 1:
            return y.reshape(-1)
        entries = self._mono.setdefault(name, [])
        for yy, mm in entries:
            if yy is y:
                return mm
        m = al.to_mono(y)
        entries.insert(0, (y, m))
        del entries[2:]          # come la cache delle tracce: le due versioni piu' recenti
        return m

    def kit_sum(self) -> np.ndarray:
        acc = None
        for n in self.used:
            m = self.mono(n)
            acc = m.copy() if acc is None else acc.__iadd__(m)
        return acc

    def snapshot(self) -> dict[str, _Op]:
        return {n: _Op(o.lag, o.inverted, list(o.sections)) for n, o in self.ops.items()}

    def restore(self, snap: dict[str, _Op]) -> None:
        self.ops = {n: _Op(o.lag, o.inverted, list(o.sections)) for n, o in snap.items()}


def _octaves(x: np.ndarray, sr: int) -> dict[str, float]:
    return dg.octave_energy_db(x, sr)


@dataclass
class _Delta:
    lag: float = 0.0
    inverted: bool = False
    sections: list = field(default_factory=list)


@dataclass
class _Step:
    title: str
    deltas: dict[str, _Delta]
    reason: str
    undoable: bool = True
    applied: bool = True
    marginal: dict[str, float] = field(default_factory=dict)


def _apply_step(state: _KitState, st: _Step, sign: int) -> None:
    for nm, d in st.deltas.items():
        op = state.ops[nm]
        op.lag += sign * d.lag
        op.inverted ^= d.inverted
        if sign > 0:
            op.sections = list(op.sections) + list(d.sections)
        else:
            op.sections = [x for x in op.sections if all(x is not y for y in d.sections)]


def _low(oct_: dict[str, float], keys) -> dict[str, float]:
    return {k: oct_[k] for k in keys if k in oct_}


def _protect(state: _KitState, steps: list[_Step], orig: dict[str, float], guard_db: float,
             warnings: list[str]) -> None:
    """
    Protezione sulle basse, valutata sul risultato FINALE (non passo per passo:
    a meta' strada il kit e' ancora disallineato e il giudizio sarebbe falsato).
    1. Un passo il cui contributo, a parita' di tutto il resto, fa perdere piu'
       di guard_db in un'ottava 63/125/250 Hz e in media peggiora le basse
       viene annullato (il peggiore per primo, poi si rivaluta).
    2. Se la somma finale resta sotto l'originale in un'ottava sotto 500 Hz,
       si annulla il passo la cui rimozione la migliora di piu', finche' serve.
    """
    sr = state.sr

    def marginals() -> list[tuple[_Step, dict[str, float]]]:
        base = _octaves(state.kit_sum(), sr)
        out = []
        for st in steps:
            if not st.applied:
                continue
            _apply_step(state, st, -1)
            without = _octaves(state.kit_sum(), sr)
            _apply_step(state, st, +1)
            st.marginal = {k: base[k] - without[k] for k in base}
            out.append((st, st.marginal))
        return out

    while True:
        bad = []
        for st, m in marginals():
            low = _low(m, GUARD_OCTAVES)
            if st.undoable and low and min(low.values()) < -guard_db and np.mean(list(low.values())) < 0:
                bad.append((min(low.values()), st))
        if not bad:
            break
        worst, st = min(bad, key=lambda x: x[0])
        k = min(GUARD_OCTAVES, key=lambda o: st.marginal.get(o, 0.0))
        _apply_step(state, st, -1)
        st.applied = False
        st.reason = (f"annullato: faceva perdere {-st.marginal[k]:.1f} dB a {k} Hz alla somma del kit "
                     "(protezione sulle basse)")
        warnings.append(f"{st.title}: {st.reason}")

    for _ in range(len(steps)):
        cur = _low(_octaves(state.kit_sum(), sr), SUCCESS_OCTAVES)
        gain = {k: cur[k] - orig[k] for k in cur}
        if min(gain.values()) >= -SUCCESS_TOL_DB:
            break
        best = None
        for st in steps:
            if not (st.applied and st.undoable):
                continue
            _apply_step(state, st, -1)
            c2 = _low(_octaves(state.kit_sum(), sr), SUCCESS_OCTAVES)
            _apply_step(state, st, +1)
            score = min(c2[k] - orig[k] for k in c2)
            if best is None or score > best[0]:
                best = (score, st)
        if best is None or best[0] <= min(gain.values()) + 0.05:
            break
        st = best[1]
        k = min(gain, key=gain.get)
        _apply_step(state, st, -1)
        st.applied = False
        st.reason = (f"annullato: senza questo passo la somma del kit torna >= 0 dB a {k} Hz "
                     "(criterio sulle basse)")
        warnings.append(f"{st.title}: {st.reason}")
    marginals()


def _band(x: np.ndarray, sr: int, band: tuple[float | None, float | None] | None) -> np.ndarray:
    """Filtro a fase zero (andata e ritorno): non sposta i tempi, serve solo alla stima."""
    if band is None:
        return x
    lo, hi = band
    if lo and hi:
        sos = sps.butter(4, [lo, hi], btype="bandpass", fs=sr, output="sos")
    elif hi:
        sos = sps.butter(4, hi, btype="lowpass", fs=sr, output="sos")
    else:
        sos = sps.butter(4, lo, btype="highpass", fs=sr, output="sos")
    return sps.sosfiltfilt(sos, x, axis=0)


RING_MS = 250.0              # attacchi piu' deboli entro questo tempo da uno piu' forte = coda dello stesso colpo
SPLIT_DB = 8.0              # colpi propri / rientro: distanza minima fra i due gruppi di differenze di livello
OWN_HIT_MARGIN_DB = 3.0      # un attacco e' "proprio" se non e' piu' debole (in relativo) di quello di un altro close mic


def _onset_levels(x: np.ndarray, sr: int, onsets: list[int]) -> tuple[np.ndarray, float]:
    lev, hop = envelope_db(x, sr, DRUMS.hop_ms, DRUMS.frame_ms)
    span = max(1, int(round(10.0 / DRUMS.hop_ms)))
    vals = np.array([lev[o // hop:o // hop + span].max() if o // hop < lev.size else -200.0
                     for o in onsets])
    return vals, float(lev.max())


def own_hits(name: str, others: list[str], tmap: dict[str, AudioTrack], sr: int, profile) -> list[int]:
    """Colpi PROPRI di una traccia, dal piu' forte (vedi own_hit_windows)."""
    x = tmap[name].mono
    ons = detect_onsets(x, sr, profile)
    return _own_filter(ons, x, name, others, tmap, sr, profile) if ons else []


def best_estimate(a: np.ndarray, b: np.ndarray, hs: list[int], sr: int,
                  lag_ms: tuple[float, float]) -> hits.HitEstimate:
    """Stima colpo per colpo su alcune bande: vince quella con piu' colpi d'accordo
    (le basse per tom e timpani, la banda media per il battente del kick...)."""
    ests = [hits.hit_lags(a, b, hs, sr, lag_ms, band=bd) for bd in HIT_BANDS_HZ]
    rel = [e for e in ests if e.reliable]
    return max(rel or ests, key=lambda e: (e.agreeing, e.agree))


def _flip(e: hits.HitEstimate) -> hits.HitEstimate:
    """La stessa stima vista dall'altra traccia (lag col segno opposto)."""
    from dataclasses import replace
    return replace(e, lag_samples=-e.lag_samples)


def _lag_window(lag_ms: tuple[float, float], sr: int) -> tuple[int, int]:
    return (int(np.floor(lag_ms[0] * 1e-3 * sr)), int(np.ceil(lag_ms[1] * 1e-3 * sr)))


def own_hit_windows(name: str, others: list[str], tmap: dict[str, AudioTrack], sr: int,
                    profile, lag_ms: tuple[float, float]) -> WindowSelection:
    """
    Finestre sui colpi PROPRI di una traccia: un attacco viene scartato se in un
    altro close mic, nello stesso istante (da -6 a +2 ms), c'e' un attacco
    relativamente piu' forte (rispetto al massimo di quella traccia): e' rientro.
    """
    x = tmap[name].mono
    ons = detect_onsets(x, sr, profile)
    if not ons:
        return select_windows(x, sr, profile, *lag_ms)
    own = _own_filter(ons, x, name, others, tmap, sr, profile)
    wins = build_windows(own, x.shape[0], sr, profile, *lag_ms)
    if len(wins) < profile.min_windows:
        sel = select_windows(x, sr, profile, *lag_ms)
        sel.reason += f" (solo {len(wins)} colpi propri: uso tutti gli attacchi)"
        return sel
    return WindowSelection(wins, sorted(own[:profile.max_windows]), False,
                           f"{len(wins)} finestre su {len(own)} colpi propri "
                           f"({len(ons) - len(own)} attacchi di rientro o di coda scartati)")


def _own_filter(ons: list[int], x: np.ndarray, name: str, others: list[str],
                tmap: dict[str, AudioTrack], sr: int, profile) -> list[int]:
    lv, mx = _onset_levels(x, sr, ons)
    rel = lv - mx
    keep = np.ones(len(ons), bool)
    # rimbalzi nella coda dello stesso colpo (tom che risuonano): non sono attacchi nuovi
    ring = int(RING_MS * 1e-3 * sr)
    order = np.argsort(ons)
    for a, i in enumerate(order):
        for j in order[:a]:
            if 0 < ons[i] - ons[j] <= ring and lv[j] > lv[i] + OWN_HIT_MARGIN_DB:
                keep[i] = False
                break
    w_lo, w_hi = int(-0.006 * sr), int(0.002 * sr)
    env_x = _env(x, sr)
    ons_a = np.asarray(ons)
    for o_name in others:
        y = tmap[o_name].mono
        o_ons = np.array(_onsets_cached(o_name, y, sr, profile))
        if o_ons.size == 0:
            continue
        # differenza di livello fra le due tracce nello stesso istante: e' indipendente
        # dal guadagno e dalla compressione di ciascuna, e sugli eventi delle due tracce
        # forma due gruppi (colpi di questa traccia / colpi dell'altra). Se i gruppi sono
        # ben separati, un attacco nel gruppo dell'altra traccia e' rientro
        env_y = _env(y, sr)
        # dove una delle due tracce e' in silenzio (editing, file piu' corto) il confronto
        # non ha senso: quegli istanti restano fuori
        fl_x, fl_y = _floor(env_x), _floor(env_y)
        lx, ly = _level_at(env_x, ons_a), _level_at(env_y, ons_a)
        ok_x = (lx > fl_x) & (ly > fl_y)
        d_x = lx - ly
        lxo, lyo = _level_at(env_x, o_ons), _level_at(env_y, o_ons)
        ok_o = (lxo > fl_x) & (lyo > fl_y)
        d_o = (lxo - lyo)[ok_o]
        split = _two_groups(np.concatenate([d_x[ok_x], d_o]))
        # i gruppi hanno senso solo se gli attacchi dell'altra traccia stanno quasi tutti
        # nel gruppo "suo" (livello relativo basso in questa traccia)
        if split is not None and d_o.size and float((d_o < split).mean()) >= 0.7:
            keep &= ~ok_x | (d_x >= split)
            continue
        o_lv, o_mx = _onset_levels(y, sr, list(o_ons))
        o_rel = o_lv - o_mx
        for i, o in enumerate(ons):
            near = (o_ons >= o + w_lo) & (o_ons <= o + w_hi)
            if near.any() and o_rel[near].max() > rel[i] + OWN_HIT_MARGIN_DB:
                keep[i] = False
    return [o for o, k in zip(ons, keep) if k]


_ENV_CACHE: dict[int, tuple[np.ndarray, np.ndarray, int]] = {}
_ONS_CACHE: dict[tuple, tuple[np.ndarray, list[int]]] = {}


def _env(x: np.ndarray, sr: int) -> tuple[np.ndarray, int]:
    hit = _ENV_CACHE.get(id(x))
    if hit is not None and hit[0] is x:
        return hit[1], hit[2]
    lev, hop = envelope_db(x, sr, 1.0, 2.0)
    if len(_ENV_CACHE) > 64:
        _ENV_CACHE.clear()
    _ENV_CACHE[id(x)] = (x, lev, hop)
    return lev, hop


def _onsets_cached(name: str, y: np.ndarray, sr: int, profile) -> list[int]:
    k = (name, id(y), id(profile))
    hit = _ONS_CACHE.get(k)
    if hit is not None and hit[0] is y:
        return hit[1]
    ons = detect_onsets(y, sr, profile)
    if len(_ONS_CACHE) > 64:
        _ONS_CACHE.clear()
    _ONS_CACHE[k] = (y, ons)
    return ons


def _floor(env: tuple[np.ndarray, int]) -> float:
    """Sotto questo livello la traccia e' in silenzio (70 dB sotto i suoi picchi)."""
    lev = env[0]
    return float(np.percentile(lev, 99.5)) - 70.0 if lev.size else -np.inf


def _level_at(env: tuple[np.ndarray, int], at: np.ndarray) -> np.ndarray:
    """Livello (dB) intorno a ogni istante: massimo da -6 a +10 ms (copre lo scarto fra
    i microfoni)."""
    lev, hop = env
    if at.size == 0:
        return np.zeros(0)
    i = np.clip(at // hop, 0, lev.size - 1)
    idx = np.clip(i[:, None] + np.arange(-6, 11)[None, :], 0, lev.size - 1)
    return lev[idx].max(axis=1)


def _two_groups(d: np.ndarray) -> float | None:
    """Soglia fra due gruppi di valori (k-means a 1 dimensione), solo se i centri distano
    almeno SPLIT_DB e il gruppo piccolo non e' una manciata di valori sparsi."""
    d = d[np.isfinite(d)]
    if d.size < 8:
        return None
    lo, hi = np.percentile(d, 10), np.percentile(d, 90)
    for _ in range(30):
        t = 0.5 * (lo + hi)
        a, b = d[d < t], d[d >= t]
        if a.size == 0 or b.size == 0:
            return None
        nlo, nhi = float(a.mean()), float(b.mean())
        if abs(nlo - lo) < 1e-3 and abs(nhi - hi) < 1e-3:
            break
        lo, hi = nlo, nhi
    t = 0.5 * (lo + hi)
    a, b = d[d < t], d[d >= t]
    if hi - lo < SPLIT_DB or min(a.size, b.size) < 3:
        return None
    # due gruppi veri, non un gruppo solo tagliato a meta': distanza fra i centri ampia
    # rispetto alla dispersione dentro i gruppi
    if (hi - lo) / np.sqrt(a.var() + b.var() + 1e-9) < 2.5:
        return None
    return float(t)


# --------------------------------------------------------------------------- #
# Analisi
# --------------------------------------------------------------------------- #
def _sub_session(tracks: list[AudioTrack], ref: str, kcfg: KitConfig, lag_ms: tuple[float, float],
                 *, spectral_phase: bool, links=None, peak_select: str = "phat") -> batch.Session:
    names = {t.name for t in tracks}
    cfg = batch.SessionConfig(
        reference=ref, mode="drums", lag_min_ms=lag_ms[0], lag_max_ms=lag_ms[1],
        stereo_link=False, links=links or [], link_strategy="earliest",
        polarity=kcfg.polarity,
        invert=[n for n in kcfg.invert if n in names],
        keep_polarity=[n for n in kcfg.keep_polarity if n in names],
        gate_db=kcfg.gate_db, spectral_phase=spectral_phase, peak_select=peak_select,
        spectral_max_sections=kcfg.spectral_max_sections,
        spectral_max_smear_ms=kcfg.spectral_max_smear_ms, snap_samples=0.0)
    return batch.analyze_session(tracks, cfg)


def _ambience_units(names: list[str], tracks: list[AudioTrack]) -> list[list[str]]:
    sub = [t for t in tracks if t.name in names]
    pairs = [list(p) for p in batch.find_stereo_pairs(sub)]
    paired = {n for p in pairs for n in p}
    return pairs + [[n] for n in names if n not in paired]


def _is_oh(info: KitTrackInfo) -> bool:
    return info.category == "ambience" and info.role == "oh"


def analyze_kit(tracks: list[AudioTrack], kcfg: KitConfig) -> batch.Session:
    if kcfg.anchor not in ANCHORS:
        raise SessionError(f"ancoraggio deve essere uno di {ANCHORS}")
    if kcfg.ambience not in AMBIENCE_MODES:
        raise SessionError(f"ambienti: {AMBIENCE_MODES}")
    tracks, timeline = audio_io.conform_tracks(tracks)
    sr, n = tracks[0].sample_rate, tracks[0].frames
    excluded = {batch.resolve_name(x, tracks).name for x in kcfg.exclude}
    infos = classify_tracks(tracks, kcfg.groups)
    for name, info in infos.items():
        if info.category == "excluded":
            excluded.add(name)
    tmap = {t.name: t for t in tracks}
    used = [t.name for t in tracks if t.name not in excluded and np.any(t.data)]
    for t in tracks:
        if t.name not in excluded and not np.any(t.data):
            excluded.add(t.name)
    if len(used) < 2:
        raise SessionError("Servono almeno due tracce non escluse e non silenziose")

    warnings: list[str] = list(timeline.notes)
    unsure = [n for n, i in infos.items() if i.needs_confirm]
    if unsure:
        warnings.append("Gruppi non confermati (proposti dall'analisi, controllali): "
                        + "; ".join(f"{n} -> {infos[n].group}" for n in unsure))
    per_track_warn: dict[str, list[str]] = {nm: [] for nm in used}
    members_of: dict[str, list[batch.MemberResult]] = {nm: [] for nm in used}
    spectral_of: dict[str, spectral.SpectralPhaseResult | None] = {nm: None for nm in used}

    # ---- gruppi
    groups: dict[str, KitGroup] = {}
    for nm in used:
        info = infos[nm]
        if info.category in ("cymbal", "other"):
            label = info.group if info.group not in groups else f"{info.group} ({nm})"
        else:
            label = info.group
        info.group = label
        g = groups.setdefault(label, KitGroup(label, info.category, []))
        g.tracks.append(nm)
    for g in groups.values():
        if g.category in ("kick", "snare", "tom"):
            g.reference = _pick_reference(g.category, [infos[x] for x in g.tracks])
        elif g.category == "ambience":
            g.units = _ambience_units(g.tracks, tracks)
        else:
            g.reference = g.tracks[0]

    state = _KitState(tracks, used)
    steps: list[_Step] = []
    lowpsr = DRUMS.low_confidence_psr
    orig_oct = _octaves(state.kit_sum(), sr)
    orig_sum = state.kit_sum()

    def run(st: _Step) -> _Step:
        _apply_step(state, st, +1)
        steps.append(st)
        return st

    skipped: list[KitStep] = []
    group_refs = [h.reference for h in groups.values()
                  if h.category not in ("ambience", "other") and h.reference]
    prof = DRUMS if kcfg.gate_db is None else DRUMS.with_overrides(gate_db=kcfg.gate_db)
    hits_cache: dict[str, list[int]] = {}

    def own(name: str) -> list[int]:
        if name not in hits_cache:
            hits_cache[name] = own_hits(name, [r for r in group_refs if r != name], tmap, sr, prof)
        return hits_cache[name]

    def channels(name: str) -> list[np.ndarray]:
        y = state.render(name)
        return [y[:, c] for c in range(y.shape[1])] if y.ndim == 2 else [y]

    # ---- passo 2: dentro i gruppi di close mic (picco con la correlazione migliore:
    #      fra close mic dello stesso strumento e' il criterio piu' solido)
    for g in groups.values():
        if g.category not in ("kick", "snare", "tom") or len(g.tracks) < 2:
            continue
        sess = _sub_session([tmap[x] for x in g.tracks], g.reference, kcfg, INTERNAL_LAG_MS,
                            spectral_phase=kcfg.spectral_phase, peak_select="corr")
        deltas = {}
        for d in sess.decisions:
            if d.role != "target":
                continue
            members_of[d.name] = list(d.members)
            unreliable = d.members and all(m.result.peak_to_sidelobe < lowpsr
                                           or m.result.at_window_edge for m in d.members)
            if g.category == "tom" and unreliable:
                per_track_warn[d.name].append("tom: stima poco affidabile, traccia non spostata")
                continue
            solid = d.members and max((m.chosen.corr_if_applied if m.chosen else m.result.corr_after) for m in d.members) >= 0.9
            # verifica colpo per colpo (sui colpi propri del Reference): se conferma la stima,
            # gli avvisi della correlazione sull'intera traccia (PSR basso, picchi periodici)
            # non servono; se la smentisce, lo si dice
            hs = own(g.reference)
            check = (best_estimate(tmap[g.reference].mono, tmap[d.name].mono, hs, sr, INTERNAL_LAG_MS)
                     if len(hs) >= hits.MIN_HITS else None)
            confirmed = False
            if check is not None and check.reliable:
                diff_ms = abs(check.lag_samples + d.applied_lag) / sr * 1e3
                confirmed = diff_ms <= 0.05 and check.inverted == d.inverted
                if not confirmed:
                    per_track_warn[d.name].append(
                        f"la misura colpo per colpo dice {check.lag_ms:+.3f} ms"
                        f"{', 180°' if check.inverted else ''} ({check.describe()}), diversa dalla "
                        "stima applicata: verifica a orecchio")
            per_track_warn[d.name].extend(
                w for w in d.warnings
                if not ((solid or confirmed) and "stima poco affidabile" in w)
                and not (confirmed and "picchi periodici" in w))
            secs = list(d.spectral_result.sections) if d.spectral_result is not None \
                and d.spectral_result.applied else []
            lag_d, inv_d = d.applied_lag, d.inverted
            # uno spostamento deve servire: con un tamburo che risuona la correlazione e'
            # periodica e un picco lontano puo' superare di un soffio quello vicino a zero.
            # Se il guadagno sulla sola polarita' e' minimo (e i colpi non lo confermano)
            # si tiene la traccia dov'e' (al piu' girata)
            mem = next((m for m in d.members if m.chosen is not None), d.members[0] if d.members else None)
            if mem is not None and lag_d != 0.0 and not confirmed:
                before = mem.result.corr_before
                after = mem.chosen.corr_if_applied if mem.chosen else mem.result.corr_after
                if after - abs(before) < INTERNAL_MIN_GAIN:
                    inv_d = bool(inv_d and before < 0)
                    per_track_warn[d.name].append(
                        f"spostamento di {al.samples_to_ms(-lag_d, sr):+.3f} ms non applicato: migliora la "
                        f"correlazione solo da {abs(before):.3f} a {after:.3f}"
                        + (" (solo polarita' girata)" if inv_d else ""))
                    lag_d, secs = 0.0, []
            if secs:
                spectral_of[d.name] = d.spectral_result
            if lag_d != 0.0 or inv_d or secs:
                deltas[d.name] = _Delta(lag_d, inv_d, secs)
        # un passo per traccia: la protezione sulle basse puo' annullarne una sola
        # (per esempio un sample di cassa) senza perdere le altre
        for x, v in deltas.items():
            run(_Step(f"{g.label}: allineamento interno {x}", {x: v},
                      f"Reference {g.reference}; {x} {al.samples_to_ms(-v.lag, sr):+.3f} ms"
                      + (" 180°" if v.inverted else "")))
        if not deltas:
            skipped.append(KitStep(f"{g.label}: allineamento interno", False,
                                   f"Reference {g.reference}; niente da correggere"))

    # ---- ancoraggio
    kick_g = next((g for g in groups.values() if g.category == "kick"), None)
    snare_g = next((g for g in groups.values() if g.category == "snare"), None)
    anchors: list[KitGroup] = []
    if kcfg.anchor in ("snare", "kick+snare") and snare_g:
        anchors.append(snare_g)
    if kcfg.anchor in ("kick", "kick+snare") and kick_g:
        anchors.append(kick_g)
    if not anchors:
        alt = snare_g or kick_g or next((g for g in groups.values()
                                         if g.category == "tom"), None)
        if alt is not None:
            anchors = [alt]
            warnings.append(f"ancoraggio '{kcfg.anchor}' non disponibile: uso {alt.label}")
    anchor_tracks = [g.reference for g in anchors]

    # ---- passo 3: ambienti (stima colpo per colpo sui colpi propri dell'ancoraggio)
    amb = next((g for g in groups.values() if g.category == "ambience"), None)
    link_ref_names: list[str] = []
    if amb is not None:
        link_ref_names = [x for x in amb.tracks if _is_oh(infos[x])] or list(amb.tracks)
    moved_by: dict[str, list[KitGroup]] = {}      # unita' d'ambiente -> ancoraggi usati
    if amb is not None and anchors and kcfg.ambience == "move":
        fallback = [g for g in (snare_g, kick_g) if g is not None and g not in anchors]

        def try_anchors(unit, anchor_list):
            out = []
            for ag in anchor_list:
                a_sig = tmap[ag.reference].mono
                ests = {x: [best_estimate(a_sig, ch, own(ag.reference), sr, AMBIENCE_LAG_MS)
                            for ch in channels(x)] for x in unit}
                out.append((ag, ests))
            return out

        def summary(results):
            good = []
            for ag, ests in results:
                # una room (lontana, riflessioni diverse a ogni colpo) si sposta solo con un
                # accordo netto: spostata male si sente piu' che lasciata ferma
                rel = [e for x, es in ests.items() for e in es
                       if e.reliable and (infos[x].role != "room" or e.agree >= ROOM_MIN_AGREE)]
                if rel:
                    good.append((ag, ests, rel))
            return good

        def unit_polarity(unit, good):
            # polarita' di ogni traccia (anche dentro una coppia L/R: un overhead montato o
            # cablato al contrario va girato da solo) dall'ancoraggio piu' leggibile
            inv = {}
            for x in unit:
                es = [e for _, ests, _ in good for e in ests[x] if e.reliable]
                inv[x] = (max(es, key=lambda e: e.agreeing).inverted if es else False)
            return inv

        def unit_lag(unit, good, inv):
            # piu' microfoni (coppia L/R) si spostano insieme: fra le stime dei singoli
            # canali e la loro media, quella con cui la somma dell'unita' (polarita' gia'
            # corretta) somma meglio con l'ancoraggio (la media non e' sempre la scelta
            # migliore: con canali lontani fra loro sbaglia entrambi e crea un comb sugli
            # acuti); poi media sugli ancoraggi
            if len(unit) == 1 and len(channels(unit[0])) == 1:
                return float(np.mean([float(np.mean([e.lag_samples for e in rel]))
                                      for _, _, rel in good]))
            u_sig = np.sum([(-1.0 if inv[x] else 1.0) * state.mono(x) for x in unit], axis=0)
            lags = []
            for ag, _, rel in good:
                a_sig = tmap[ag.reference].mono
                cands = sorted({round(e.lag_samples, 4) for e in rel}
                               | {round(float(np.mean([e.lag_samples for e in rel])), 4)})
                score = {c: hits.corr_shifted(a_sig, u_sig, c) for c in cands}
                top = max(score.values())
                # a pari merito (entro 0.005) il canale che arriva prima: il microfono piu' vicino
                lags.append(min(c for c in cands if score[c] >= top - 0.005))
            return float(np.mean(lags))

        for unit in amb.units:
            title = f"Ambienti {' + '.join(unit)}"
            results = try_anchors(unit, anchors)
            good = summary(results)
            if not good and fallback:
                results = try_anchors(unit, fallback)
                good = summary(results)
                if good:
                    warnings.append(f"{title}: l'ancoraggio scelto ({kcfg.anchor}) e' poco leggibile in "
                                    f"queste tracce, uso {good[0][0].label.lower()}")
            for x in unit:
                members_of[x] = []
                for ag, ests in results:
                    for e in ests[x]:
                        members_of[x].append(batch.MemberResult(
                            x, None, hits.as_alignment_result(
                                e, tmap[ag.reference].mono, tmap[x].mono, _lag_window(AMBIENCE_LAG_MS, sr)),
                            e.usable))
            if not good:
                why = "; ".join(f"{x} rispetto a {ag.label.lower()}: " + ", ".join(e.describe() for e in ests[x])
                                for ag, ests in results for x in unit)
                skipped.append(KitStep(title, False, f"stima poco affidabile: lasciati fermi ({why})"))
                continue
            inv = unit_polarity(unit, good)
            lag = unit_lag(unit, good, inv)
            anc = " + ".join(g_[0].label.lower() for g_ in good)
            moved_by[unit[0]] = [g_[0] for g_ in good]
            flipped = [x for x in unit if inv[x]]
            if len(unit) > 1 and 0 < len(flipped) < len(unit):
                warnings.append(f"{' e '.join(flipped)}: polarita' opposta "
                                f"{'agli altri microfoni' if len(unit) > 2 else 'all altro microfono'} della coppia "
                                f"({' + '.join(unit)}), che sommati si cancellano: girata. Verifica a orecchio")
            agree = min(e.agree for _, ests, _ in good for es in ests.values() for e in es if e.reliable)
            # gli OH sono il riferimento del passo 4: non si annullano da soli
            # (si sposterebbero i gruppi gia' collegati a loro)
            run(_Step(title, {x: _Delta(lag, inv[x]) for x in unit},
                      f"allineati a {anc}: {al.samples_to_ms(-lag, sr):+.3f} ms"
                      + "".join(f", {x} 180°" for x in flipped)
                      + f" (colpi d'accordo >= {agree:.0%})",
                      undoable=not any(x in link_ref_names for x in unit)))
    elif amb is not None and kcfg.ambience == "keep":
        skipped.append(KitStep("Ambienti", False, "lasciati fermi (scelta 'non spostare gli ambienti')"))

    # ---- passo 4: collegamento dei gruppi agli overhead
    if kcfg.link_groups and link_ref_names:
        # il gruppo su cui sono stati allineati gli OH e' gia' a posto rispetto a loro
        oh_unit = next((u for u in amb.units if u[0] in link_ref_names), None) if amb else None
        fixed = moved_by.get(oh_unit[0], []) if oh_unit else []
        fixed = fixed if len(fixed) == 1 else []
        # ogni overhead (o canale) per conto suo, con polarita' e spostamento gia' corretti
        ref_chs = [ch for x in link_ref_names for ch in channels(x)]
        ref_sig = np.sum([state.mono(x) for x in link_ref_names], axis=0)
        # stessa convenzione di analyze_pair (ref = overhead, target = close mic): la stima
        # colpo per colpo misura l'overhead rispetto al close mic, cioe' il lag col segno opposto
        link_rng = (-LINK_LAG_MS[1], -LINK_LAG_MS[0])
        for g in groups.values():
            if g.category == "ambience":
                continue
            title = f"{g.label}: collegamento agli overhead"
            if g in fixed:
                g.link_reason = "ancoraggio: fermo per definizione"
                continue
            tgt_name = g.reference
            tgt_sig = tmap[tgt_name].mono
            hs = own(tgt_name)
            if len(hs) < hits.MIN_HITS:
                g.link_reason = f"solo {len(hs)} colpi propri: non collegato"
                skipped.append(KitStep(title, False, g.link_reason))
                continue
            ests = [best_estimate(tgt_sig, ch, hs, sr, link_rng) for ch in ref_chs]
            # piatti: il suono e' diffuso e la misura segue soprattutto il rullante che
            # rientra nel loro microfono: si spostano solo con un accordo netto
            need = CYMBAL_MIN_AGREE if g.category == "cymbal" else 0.0
            rel = [e for e in ests if e.reliable and e.agree >= need]
            show = max(rel or ests, key=lambda e: e.agreeing)
            res_show = hits.as_alignment_result(_flip(show), ref_sig, tgt_sig, _lag_window(LINK_LAG_MS, sr))
            g.link_result = res_show
            members_of[tgt_name] = members_of.get(tgt_name, []) + [
                batch.MemberResult(tgt_name, None, res_show, show.usable)]
            if not rel:
                g.link_reason = ("stima poco affidabile: " + "; ".join(e.describe() for e in ests)
                                 + ": gruppo non spostato")
                skipped.append(KitStep(title, False, g.link_reason))
                continue
            inv = max(rel, key=lambda e: e.agreeing).inverted
            same = [e for e in rel if e.inverted == inv]
            # fra le stime dei singoli overhead e la loro media, quella che somma meglio
            # con gli overhead
            sgn = -1.0 if inv else 1.0
            cands = sorted({round(-e.lag_samples, 4) for e in same}
                           | {round(-float(np.mean([e.lag_samples for e in same])), 4)})
            before = al.phase_correlation(ref_sig, tgt_sig)
            scored = [(al.phase_correlation(ref_sig, sgn * al.shift_signal(tgt_sig, -c)), c) for c in cands]
            best_corr, lag = max(scored)
            how = ("media" if len(same) > 1 and abs(lag + np.mean([e.lag_samples for e in same])) < 1e-3
                   else "migliore")
            used_e = min(same, key=lambda e: abs(-e.lag_samples - lag))
            res_used = hits.as_alignment_result(_flip(used_e), ref_sig, tgt_sig, _lag_window(LINK_LAG_MS, sr))
            g.link_result = res_used
            members_of[tgt_name][-1] = batch.MemberResult(tgt_name, None, res_used, used_e.usable)
            g.link_corr_before = before
            if best_corr <= before + LINK_MIN_GAIN:
                g.link_reason = (f"non migliora la somma con gli overhead ({before:+.3f} -> "
                                 f"{best_corr:+.3f}): gruppo non spostato")
                skipped.append(KitStep(title, False, g.link_reason))
                continue
            g.link_lag, g.link_inverted = lag, inv
            run(_Step(title, {x: _Delta(lag, inv) for x in g.tracks},
                      f"in blocco {al.samples_to_ms(-lag, sr):+.3f} ms, {180 if inv else 0}° "
                      f"({how} su {len(same)} overhead; {used_e.describe()})"))
            g.link_reason = "collegato"
    elif kcfg.link_groups:
        warnings.append("nessun overhead/room: i gruppi non possono essere collegati fra loro "
                        "(allineati solo al proprio interno)")

    # ---- passo 5: protezione sulle basse sul risultato finale
    _protect(state, steps, _low(orig_oct, SUCCESS_OCTAVES), kcfg.low_guard_db, warnings)
    for g in groups.values():
        st = next((x for x in steps if x.title == f"{g.label}: collegamento agli overhead"), None)
        if st is not None and not st.applied:
            g.link_lag, g.link_inverted = 0.0, False
            g.link_reason = st.reason
        if st is not None and st.applied and link_ref_names:
            ref_now = np.sum([state.mono(x) for x in link_ref_names], axis=0)
            g.link_corr_after = al.phase_correlation(ref_now, state.mono(g.reference))
    kit_steps = [KitStep(x.title, x.applied, x.reason, x.marginal) for x in steps] + skipped

    # ---- polarita' forzate dall'utente sui Reference di gruppo / ambienti
    forced_inv = {batch.resolve_name(x, tracks).name for x in kcfg.invert}
    forced_keep = {batch.resolve_name(x, tracks).name for x in kcfg.keep_polarity}
    for nm in used:
        if nm in forced_inv:
            state.ops[nm].inverted = True
        elif nm in forced_keep:
            state.ops[nm].inverted = False
        elif kcfg.polarity == "off":
            state.ops[nm].inverted = False

    # ---- snap a intero
    snapped = {}
    for nm in used:
        op = state.ops[nm]
        if op.lag != 0.0 and kcfg.snap_samples > 0 and abs(op.lag - round(op.lag)) <= kcfg.snap_samples:
            op.lag = float(round(op.lag))
            snapped[nm] = True

    # ---- confronti prima/dopo per traccia
    def compare_name(nm: str) -> list[str]:
        info = infos[nm]
        g = groups[info.group]
        if info.category == "ambience":
            return [anchor_tracks[0]] if anchor_tracks else []
        if g.reference and nm != g.reference:
            return [g.reference]
        return link_ref_names

    final_sum = state.kit_sum()
    gain = dg.octave_gain_db(orig_sum, final_sum, sr)
    success_low = all(gain.get(k, 0.0) >= -SUCCESS_TOL_DB for k in SUCCESS_OCTAVES if k in gain)

    decisions: dict[str, batch.TrackDecision] = {}
    worse = []
    session_ref = None
    for nm in used:
        op = state.ops[nm]
        if session_ref is None and op.lag == 0.0 and not op.inverted and not op.sections \
                and nm in anchor_tracks:
            session_ref = nm
    if session_ref is None:
        session_ref = next((nm for nm in used if state.ops[nm].lag == 0.0
                            and not state.ops[nm].inverted and not state.ops[nm].sections), None)
    for nm in used:
        op = state.ops[nm]
        cmp = [c for c in compare_name(nm) if c != nm]
        if cmp:
            c_before = np.sum([tmap[c].mono for c in cmp], axis=0)
            c_after = np.sum([state.mono(c) for c in cmp], axis=0)
            cb = al.phase_correlation(c_before, tmap[nm].mono)
            ca = al.phase_correlation(c_after, state.mono(nm))
        else:
            c_before = c_after = None
            cb = ca = 1.0
        moved = op.lag != 0.0 or op.inverted or bool(op.sections)
        if moved and ca < cb - 0.02:
            worse.append(nm)
            per_track_warn[nm].append(f"la correlazione con {' + '.join(cmp)} peggiora "
                                      f"({cb:+.3f} -> {ca:+.3f}): verifica a orecchio")
        role = "reference" if nm == session_ref else "target"
        psrc = "forzata" if nm in forced_inv | forced_keep else ("auto" if moved else "invariata")
        d = batch.TrackDecision(
            nm, role, infos[nm].group, members_of.get(nm, []), applied_lag=float(op.lag),
            inverted=bool(op.inverted), polarity_source="reference" if role == "reference" else psrc,
            snapped=snapped.get(nm, False),
            selection="auto" if all(m.chosen_rank == 1 for m in members_of.get(nm, []))
            else "corr " + "/".join(f"#{m.chosen_rank}" for m in members_of.get(nm, [])), spectral_result=spectral_of.get(nm),
            corr_before=cb, corr_after=ca, warnings=per_track_warn[nm],
            aligned=tmap[nm].data if role == "reference" else state.render(nm))
        d.compare_to = " + ".join(cmp) if cmp else None
        d.compare_before = c_before
        d.compare_after = c_after
        decisions[nm] = d
    for nm in excluded:
        decisions[nm] = batch.TrackDecision(nm, "excluded", infos.get(nm, KitTrackInfo(nm, "excluded", "-")).group)

    ref_track = tmap[session_ref] if session_ref else tmap[anchor_tracks[0] if anchor_tracks else used[0]]
    order = [ref_track.name] + [t.name for t in tracks if t.name != ref_track.name]
    if decisions[ref_track.name].role != "reference":
        warnings.append("nessuna traccia e' rimasta invariata (ancoraggio misto): non c'e' una "
                        "traccia copiata bit-exact")
    anchor_sel = select_windows(tmap[anchor_tracks[0]].mono if anchor_tracks else ref_track.mono,
                                sr, DRUMS, DRUMS.lag_min_ms, DRUMS.lag_max_ms)
    kit = KitResult(kcfg, infos, list(groups.values()), kit_steps, anchor_tracks, link_ref_names,
                    gain, success_low, worse)
    cfg = batch.SessionConfig(reference=ref_track.name, mode="drums", stereo_link=True,
                              polarity=kcfg.polarity, invert=kcfg.invert,
                              keep_polarity=kcfg.keep_polarity, exclude=sorted(excluded),
                              spectral_phase=kcfg.spectral_phase,
                              spectral_max_sections=kcfg.spectral_max_sections,
                              spectral_max_smear_ms=kcfg.spectral_max_smear_ms,
                              snap_samples=kcfg.snap_samples)
    session = batch.Session(cfg, DRUMS, sr, n, ref_track, tracks,
                            [decisions[x] for x in order], anchor_sel,
                            {g.label: g.tracks for g in groups.values()}, warnings)
    session.kit = kit
    session.timeline = timeline
    return session


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
def format_kit_text(session: batch.Session) -> str:
    kit: KitResult = session.kit
    sr = session.sample_rate
    c = kit.config
    anc = {"snare": "rullante", "kick": "kick", "kick+snare": "media kick + rullante"}[c.anchor]
    amb = "allineati all'ancoraggio" if c.ambience == "move" else "fermi (i close mic si allineano a loro)"
    L = ["KIT MODE",
         f"Ancoraggio: {anc} ({', '.join(kit.anchor_tracks) or '-'}) | ambienti: {amb} | "
         f"collegamento gruppi: {'si' if c.link_groups else 'no'} "
         f"(riferimento: {' + '.join(kit.link_reference) or '-'})",
         "", "GRUPPI"]
    for g in kit.groups:
        L.append(f"  {g.label}  [{CATEGORY_LABEL.get(g.category, g.category)}]"
                 + (f"  Reference: {g.reference}" if g.reference and g.category != "ambience" else ""))
        if g.category == "ambience" and g.units:
            L.append("    unita': " + "; ".join(" + ".join(u) for u in g.units))
        for nm in g.tracks:
            d = session.decision(nm)
            info = kit.infos[nm]
            src = f" ({describe_source(info)})"
            L.append(f"    {nm:28s} shift {-d.applied_lag:+9.3f} smp ({al.samples_to_ms(-d.applied_lag, sr):+7.3f} ms)"
                     f"  {'180' if d.inverted else '  0'}°  corr {d.corr_before:+.3f} -> {d.corr_after:+.3f}"
                     + (f"  vs {d.compare_to}" if getattr(d, "compare_to", None) else "") + src)
        if g.category not in ("ambience",):
            if g.link_result is not None and g.link_reason == "collegato":
                L.append(f"    blocco: {al.samples_to_ms(-g.link_lag, sr):+.3f} ms, "
                         f"{180 if g.link_inverted else 0}°, corr con gli overhead "
                         f"{g.link_corr_before:+.3f} -> {g.link_corr_after:+.3f}")
            elif g.link_reason:
                L.append(f"    blocco: {g.link_reason}")
    L += ["", f"PASSI (protezione: nessuna perdita oltre {c.low_guard_db:g} dB a "
              f"{'/'.join(GUARD_OCTAVES)} Hz nella somma del kit)"]
    for i, s in enumerate(kit.steps, 1):
        dl = "/".join(f"{s.octave_delta_db[k]:+.1f}" for k in GUARD_OCTAVES if k in s.octave_delta_db)
        L.append(f"  {i:2d}. {'OK ' if s.applied else '-- '} {s.title}: {s.reason}"
                 + (f"  [{dl} dB]" if dl else ""))
    og = kit.octave_gain_db
    L += ["", "SOMMA DEL KIT: guadagno per ottava (dopo - prima, dB)",
          "  " + "  ".join(f"{k}Hz {v:+.1f}" for k, v in og.items())]
    L += ["", "CRITERIO DI SUCCESSO",
          f"  ottave sotto 500 Hz senza perdite (tolleranza {SUCCESS_TOL_DB:.2f} dB, non udibile): "
          f"{'SI' if kit.success_low else 'NO'} ("
          + ", ".join(f"{k} Hz {og[k]:+.1f}" for k in SUCCESS_OCTAVES if k in og) + ")",
          f"  tracce con correlazione peggiorata: {len(kit.worse_tracks)}"
          + (f" ({', '.join(kit.worse_tracks)})" if kit.worse_tracks else "")]
    return "\n".join(L) + "\n"
