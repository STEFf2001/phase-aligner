"""
classify.py - cosa c'e' dentro ogni traccia di batteria, ascoltando l'audio.

Il nome del file e' solo un indizio: la proposta nasce dall'audio dell'intera
sessione e l'utente la conferma (GUI) o la corregge (--group nella CLI).

Come ragiona
------------
1. Per ogni traccia trova gli attacchi e tiene i "colpi forti" (entro
   STRONG_DB dal livello tipico dei colpi piu' forti): in un close mic sono i
   colpi del SUO strumento, il bleed resta sotto.
2. Ambienti: un file stereo, oppure una traccia i cui colpi forti coincidono
   (con 0..45 ms di ritardo) con quelli di almeno tre altre tracce diverse:
   un microfono che "sente tutto" con lo stesso peso.
3. Stesso strumento: due tracce con gli stessi colpi forti negli stessi
   istanti (+-5 ms) sono due microfoni dello stesso tamburo (Kick In/Out,
   Snare Top/Bottom). La polarita' opposta e le alte in piu' indicano il
   microfono sotto il rullante.
4. Strumento: spettro sui colpi forti (basse = kick; alte senza basse =
   piatti; corpo + rumore della cordiera, decadimento breve e tanti colpi =
   rullante; corpo intonato che risuona a lungo e pochi colpi = tom). I tom
   sono numerati dall'intonazione (dal piu' acuto al piu' grave).
5. Nome del file: se concorda alza la fiducia e da' l'etichetta (Floor,
   China, OH...); se non concorda la traccia e' segnalata da confermare.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

import aligner as al
import audio_io
from audio_io import AudioTrack
from profiles import DRUMS
from windowing import detect_onsets, envelope_db

STRONG_DB = 10.0           # colpi forti: entro 10 dB dal livello tipico dei colpi piu' forti
SAME_TOL_MS = 5.0          # stesso strumento: colpi forti negli stessi istanti
AMB_WINDOW_MS = (-3.0, 45.0)
MAX_HITS = 24              # colpi su cui si misura lo spettro
CONFIRM_BELOW = 0.75       # sotto questa fiducia la traccia va confermata
AMB_HEAR_DB = -10.0        # un ambiente sente gli altri strumenti a meno di 10 dB dal proprio livello
CLOSE_BLEED_DB = -12.0     # ... mentre i loro close mic sentono l'ambiente molto piu' sotto
ROOM_LATE_MS = 5.0         # room: i colpi degli altri arrivano almeno 5 ms dopo
AMB_LATE_MS = 2.0          # un ambiente arriva almeno 2 ms dopo i close mic (prova fisica)
SECOND_MIC_CONF = 0.7      # secondo microfono di uno stesso tamburo, riconosciuto solo dall'audio
HITS_RATIO = 1.5           # il kick (o il rullante) suona almeno 1.5 volte piu' spesso dei tom

BANDS = {"low": (20, 100), "lowmid": (100, 300), "mid": (300, 2000),
         "high": (2000, 8000), "air": (8000, 20000)}


@dataclass
class Features:
    name: str
    stereo: bool
    strong: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    hits_per_min: float = 0.0
    bands: dict = field(default_factory=dict)
    noise: float = 0.0        # piattezza spettrale 1-8 kHz (0 = toni, 1 = rumore)
    decay_ms: float = 0.0     # tempo per scendere di 20 dB dal picco del colpo
    pitch_hz: float = 0.0     # frequenza dominante 40-400 Hz dopo l'attacco
    tonal: float = 0.0        # quanto il picco 40-400 Hz emerge (0..1)
    onsets: int = 0
    env: np.ndarray = field(default_factory=lambda: np.zeros(0))   # livello (dB) a passi di 1 ms
    strong_db: float = -120.0  # livello tipico (mediana) dei colpi forti

    @property
    def lows(self) -> float:
        return self.bands.get("low", 0.0) + self.bands.get("lowmid", 0.0)

    @property
    def highs(self) -> float:
        return self.bands.get("high", 0.0) + self.bands.get("air", 0.0)

    def describe(self) -> str:
        if not self.bands:
            return f"{self.onsets} attacchi"
        b = ", ".join(f"{k} {v:.0%}" for k, v in self.bands.items())
        return (f"{self.hits_per_min:.0f} colpi forti/min; {b}; decadimento {self.decay_ms:.0f} ms"
                + (f"; nota ~{self.pitch_hz:.0f} Hz" if self.pitch_hz else ""))


@dataclass
class AudioGuess:
    category: str              # kick | snare | tom | ambience | cymbal | other
    label: str                 # Kick, Rullante, Tom 1, Ambienti, piatti: nome traccia
    role: str = "main"
    confidence: float = 0.5
    detail: str = ""
    reason: str = ""           # perche' va confermata (breve), '' se non serve


def _hit_spectrum(x: np.ndarray, sr: int, o: int, a_ms: float, b_ms: float):
    seg = x[o + int(a_ms * 1e-3 * sr):o + int(b_ms * 1e-3 * sr)]
    if seg.size < 256:
        return None, None
    nfft = 1 << int(np.ceil(np.log2(max(seg.size, sr // 4))))
    spec = np.abs(np.fft.rfft(seg * np.hanning(seg.size), nfft)) ** 2
    return spec, np.fft.rfftfreq(nfft, 1.0 / sr)


_CACHE: dict[int, tuple[np.ndarray, str, Features]] = {}
_CACHE_MAX = 64


def track_features(t: AudioTrack) -> Features:
    """Caratteristiche della traccia (in cache finche' l'audio e' lo stesso oggetto)."""
    hit = _CACHE.get(id(t.data))
    if hit is not None and hit[0] is t.data and hit[1] == t.name:
        return hit[2]
    f = _track_features(t)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[id(t.data)] = (t.data, t.name, f)
    return f


def _track_features(t: AudioTrack) -> Features:
    sr, x = t.sample_rate, t.mono
    f = Features(t.name, t.channels == 2)
    ons = detect_onsets(x, sr, DRUMS)
    f.onsets = len(ons)
    if len(ons) < 2:
        return f
    lev, hop = envelope_db(x, sr, 1.0, 2.0)
    levels = np.array([lev[o // hop:o // hop + 15].max() for o in ons])
    top = float(np.percentile(levels, 90))
    keep = levels >= top - STRONG_DB
    strong = np.array(ons)[keep]
    slev = levels[keep]
    f.strong = np.sort(strong)
    f.env = lev.astype(np.float32)
    f.strong_db = float(np.median(slev))
    dur_min = t.frames / sr / 60.0
    f.hits_per_min = len(strong) / max(dur_min, 1e-6)
    loud = strong[np.argsort(-slev)][:MAX_HITS]

    acc = {k: 0.0 for k in BANDS}
    noise, decays, pitches, tonal = [], [], [], []
    for o in loud:
        spec, fr = _hit_spectrum(x, sr, int(o), 0.0, 80.0)
        if spec is None:
            continue
        for k, (lo, hi) in BANDS.items():
            acc[k] += float(spec[(fr >= lo) & (fr < hi)].sum())
        hb = spec[(fr >= 1000) & (fr < 8000)] + 1e-30
        noise.append(float(np.exp(np.mean(np.log(hb))) / np.mean(hb)))
        # risonanza: nota del tamburo dopo l'attacco
        spec2, fr2 = _hit_spectrum(x, sr, int(o), 15.0, 250.0)
        if spec2 is not None:
            m = (fr2 >= 40) & (fr2 < 400)
            band = spec2[m]
            if band.size and band.max() > 0:
                pitches.append(float(fr2[m][np.argmax(band)]))
                tonal.append(float(band.max() / (band.sum() + 1e-30)))
        b0 = o // hop
        seg = lev[b0:b0 + 800]
        if seg.size > 5:
            pk = int(np.argmax(seg[:20]))
            below = np.nonzero(seg[pk:] < seg[pk] - 20.0)[0]
            decays.append(float(below[0] if below.size else seg.size - pk) * hop / sr * 1e3)
    tot = sum(acc.values()) or 1.0
    f.bands = {k: v / tot for k, v in acc.items()}
    f.noise = float(np.median(noise)) if noise else 0.0
    f.decay_ms = float(np.median(decays)) if decays else 0.0
    f.pitch_hz = float(np.median(pitches)) if pitches else 0.0
    f.tonal = float(np.median(tonal)) if tonal else 0.0
    return f


def _cover(a: np.ndarray, b: np.ndarray, sr: int, lo_ms: float, hi_ms: float) -> float:
    """Frazione dei colpi forti di `b` che hanno un colpo forte di `a` in [lo, hi] ms."""
    if a.size == 0 or b.size == 0:
        return 0.0
    lo, hi = al.ms_to_samples(lo_ms, sr), al.ms_to_samples(hi_ms, sr)
    i = np.searchsorted(a, b + lo)
    ok = (i < a.size) & (a[np.minimum(i, a.size - 1)] <= b + hi)
    return float(ok.mean())


def _polarity(x: np.ndarray, y: np.ndarray, sr: int, hits: np.ndarray) -> float:
    """Segno della correlazione tra due tracce sui colpi forti (+-3 ms di scarto)."""
    w, m = int(0.03 * sr), int(round(3e-3 * sr))
    num = 0.0
    for o in hits[:MAX_HITS]:
        o = int(o)
        if o - m < 0 or o + w + m > min(x.size, y.size):
            continue
        c = np.correlate(y[o - m:o + w + m], x[o:o + w], mode="valid")
        num += float(c[np.argmax(np.abs(c))])
    return float(np.sign(num))


def _is_cymbal(f: Features) -> bool:
    return f.highs > 0.55 and f.lows < 0.15


def _is_low(f: Features) -> bool:
    """Tamburo grave (kick o timpano): energia sotto 100 Hz o nota sotto 90 Hz."""
    return f.bands.get("low", 0.0) >= 0.35 or (0 < f.pitch_hz < 90 and f.lows > 0.5)


def _instrument(f: Features, rank_hits: float) -> AudioGuess:
    """Strumento di un close mic dallo spettro sui colpi forti.

    rank_hits: 0..1, posizione della traccia per numero di colpi forti tra i
    candidati "tamburo" della sessione (1 = quello con piu' colpi)."""
    b = f.bands
    desc = f.describe()
    if _is_cymbal(f):
        conf = 0.6 + min(0.3, (f.highs - 0.55) + (0.15 - f.lows))
        return AudioGuess("cymbal", f.name, "main", conf, desc)
    if b["low"] > 0.35 or (f.pitch_hz and f.pitch_hz < 75 and b["low"] + b["lowmid"] > 0.55):
        # cassa o timpano (floor): la cassa e' piu' grave, suona piu' spesso e risuona meno
        p = f.pitch_hz or 60.0
        kick = (2.0 * np.clip((90.0 - p) / 30.0, 0.0, 1.0) + rank_hits
                + np.clip((b["low"] - 0.35) / 0.3, 0.0, 1.0) + np.clip((250.0 - f.decay_ms) / 150.0, 0.0, 1.0))
        floor = (2.0 * np.clip((p - 65.0) / 30.0, 0.0, 1.0) + (1.0 - rank_hits)
                 + np.clip((f.decay_ms - 150.0) / 200.0, 0.0, 1.0) + min(1.0, f.tonal / 0.25))
        margin = abs(kick - floor) / max(kick + floor, 1e-9)
        conf = float(np.clip(0.5 + 1.2 * margin, 0.4, 0.92))
        if kick >= floor:
            return AudioGuess("kick", "Kick", "main", conf, desc)
        return AudioGuess("tom", "Tom", "main", conf, desc)
    # rullante o tom: rumore della cordiera, decadimento, intonazione, numero di colpi
    snare = (1.5 * min(1.0, f.highs / 0.35) + 1.0 * f.noise / 0.6 + 1.0 * rank_hits
             + 1.0 * np.clip((350.0 - f.decay_ms) / 250.0, 0.0, 1.0))
    tom = (1.0 * np.clip((f.decay_ms - 150.0) / 300.0, 0.0, 1.0) + 1.5 * min(1.0, f.tonal / 0.25)
           + 1.0 * (1.0 - rank_hits) + 1.0 * np.clip((0.25 - f.highs) / 0.2, 0.0, 1.0))
    margin = abs(snare - tom) / max(snare + tom, 1e-9)
    conf = float(np.clip(0.45 + 1.2 * margin, 0.4, 0.9))
    if snare >= tom:
        return AudioGuess("snare", "Rullante", "main", conf, desc)
    return AudioGuess("tom", "Tom", "main", conf, desc)


class _Union:
    def __init__(self, names):
        self.p = {n: n for n in names}

    def find(self, n):
        while self.p[n] != n:
            self.p[n] = self.p[self.p[n]]
            n = self.p[n]
        return n

    def join(self, a, b):
        self.p[self.find(a)] = self.find(b)


def classify_session(tracks: list[AudioTrack]) -> dict[str, AudioGuess]:
    """Proposta dall'audio per ogni traccia, guardando la sessione intera."""
    if not tracks:
        return {}
    sr = tracks[0].sample_rate
    feats = {t.name: track_features(t) for t in tracks}
    tmap = {t.name: t for t in tracks}
    names = [t.name for t in tracks]
    out: dict[str, AudioGuess] = {}
    for n in names:
        if feats[n].strong.size < 2:
            out[n] = AudioGuess("other", tmap[n].stem, "main", 0.3,
                                f"{feats[n].onsets} attacchi: quasi vuota o senza colpi")
    live = [n for n in names if n not in out]

    # tutto sulla timeline comune (inizi diversi con timestamp BWF)
    off = audio_io.plan_timeline(tracks).offsets if len(tracks) > 1 else {names[0]: 0}
    strong = {n: feats[n].strong + off[n] for n in live}

    same = {(a, b): min(_cover(strong[a], strong[b], sr, -SAME_TOL_MS, SAME_TOL_MS),
                        _cover(strong[b], strong[a], sr, -SAME_TOL_MS, SAME_TOL_MS))
            for a in live for b in live if a != b}
    cov = {(a, b): _cover(strong[a], strong[b], sr, *AMB_WINDOW_MS)
           for a in live for b in live if a != b}

    def bleed(a: str, b: str) -> float:
        """Livello di b sui colpi forti di a, rispetto ai colpi forti di b (dB)."""
        fb = feats[b]
        hop = sr // 1000
        idx = (strong[a][:400] - off[b]) // hop
        vals = [fb.env[i:i + 30].max() for i in idx if 0 <= i < fb.env.size - 1]
        return float(np.median(vals)) - fb.strong_db if vals else -120.0
    bl = {(a, b): bleed(a, b) for a in live for b in live if a != b}

    # strumenti: tracce con gli stessi colpi forti negli stessi istanti (Kick In e Out,
    # rullante sopra e sotto...). Sentire forte due microfoni dello stesso tamburo vuol
    # dire sentire UNO strumento
    def twins(a: str, b: str) -> bool:
        return same[(a, b)] >= 0.6

    def instruments(heard: list[str]) -> int:
        """Quanti strumenti diversi (senza unire a catena: in una sessione gia' allineata
        quasi tutto ha "gli stessi colpi" di qualcos'altro)."""
        picked: list[str] = []
        for a in heard:
            if not any(twins(a, p) for p in picked):
                picked.append(a)
        return len(picked)

    def arrival_ms(a: str, others: list[str]) -> float:
        """Di quanto arrivano i colpi forti degli altri in `a` (mediana, ms)."""
        ds = []
        for b in others:
            i = np.searchsorted(strong[a], strong[b] + al.ms_to_samples(-3.0, sr))
            i = np.minimum(i, strong[a].size - 1)
            d = (strong[a][i] - strong[b]) / sr * 1e3
            ds.extend(d[(d > -3) & (d < 45)].tolist())
        return float(np.median(ds)) if ds else 0.0

    # 1. ambienti: sentono gli altri strumenti quasi forti come il proprio (un close mic li
    #    sente 15-25 dB sotto), mentre quegli strumenti non sentono loro
    #    Prova fisica in piu': un ambiente sente i colpi DOPO i close mic (>= 2 ms). Senza
    #    questa prova (tracce gia' allineate da chi le ha registrate, o un tom con molto
    #    rientro) la proposta va confermata
    def hears_of(b: str, skip: set) -> list[str]:
        h = [a for a in live if a != b and a not in skip
             and bl[(a, b)] >= AMB_HEAR_DB and bl[(b, a)] <= CLOSE_BLEED_DB]
        return sorted(h, key=lambda a: -bl[(a, b)])

    # primo passaggio: chi sembra un ambiente non conta come "strumento" sentito dagli altri
    maybe = {b for b in live if feats[b].stereo or instruments(hears_of(b, set())) >= 2}
    amb = set()
    for b in live:
        f = feats[b]
        hears = hears_of(b, maybe - {b})
        n_inst = instruments(hears)
        who = ", ".join(tmap[a].stem for a in hears)
        twin = [a for a in live if a != b and twins(a, b) and not feats[a].stereo]
        late = arrival_ms(b, hears) if hears else 0.0
        if f.stereo and (n_inst >= 2 or not twin):
            amb.add(b)
            sure = late >= AMB_LATE_MS
            out[b] = AudioGuess("ambience", "Ambienti", "oh", 0.9 if sure else 0.7,
                                f"file stereo; sente {who or 'gli altri'}; {f.describe()}",
                                "" if sure else "file stereo, ma non arriva dopo i close mic: "
                                "potrebbe essere un close mic stereo")
        elif n_inst >= 2 and not _is_cymbal(f):
            # (il microfono dell'hi-hat sente forte il rullante, ma e' un close mic)
            amb.add(b)
            # un ambiente ha uno spettro largo: quasi solo basse e' un close mic (sub kick)
            sure = late >= AMB_LATE_MS and f.bands.get("low", 0.0) < 0.5
            conf = min(0.92, 0.6 + 0.1 * n_inst) if sure else 0.65
            out[b] = AudioGuess("ambience", "Ambienti", "", conf,
                                f"sente forte anche {who}; {f.describe()}",
                                "" if sure else "sente forte gli altri strumenti, ma non arriva dopo "
                                "i close mic: potrebbe essere un close mic con molto rientro")
    # room lontana: sente i colpi di almeno due strumenti molto dopo i loro close mic
    for b in live:
        if b in amb or _is_cymbal(feats[b]):
            continue
        heard = [a for a in live if a != b and a not in maybe and cov[(b, a)] >= 0.5]
        if instruments(heard) >= 2 and arrival_ms(b, heard) >= ROOM_LATE_MS:
            amb.add(b)
            out[b] = AudioGuess("ambience", "Ambienti", "room", 0.8,
                                f"sente {', '.join(tmap[a].stem for a in heard)} molto dopo i loro "
                                f"microfoni; {feats[b].describe()}")
    close = [n for n in live if n not in amb]

    # 2. microfoni dello stesso strumento
    uf = _Union(close)
    for a in close:
        for b in close:
            if a < b and same[(a, b)] >= 0.6:
                uf.join(a, b)
    clusters: dict[str, list[str]] = {}
    for n in close:
        clusters.setdefault(uf.find(n), []).append(n)

    # 3. strumento di ogni gruppo di microfoni
    groups = list(clusters.values())
    rate = {id(m): max(feats[n].hits_per_min for n in m) for m in groups}
    lead = {id(m): max(m, key=lambda n: feats[n].strong_db) for m in groups}
    guesses = {id(m): _instrument(feats[lead[id(m)]], 0.5) for m in groups}
    cat = {id(m): guesses[id(m)].category for m in groups}
    conf = {id(m): guesses[id(m)].confidence for m in groups}
    # chi suona piu' spesso: il kick tra i tamburi gravi, il rullante tra gli altri
    for low in (True, False):
        pool = [m for m in groups if cat[id(m)] != "cymbal"
                and (cat[id(m)] in ("kick",) or _is_low(feats[lead[id(m)]])) == low]
        if not pool:
            continue
        pool.sort(key=lambda m: -rate[id(m)])
        top, rest = pool[0], pool[1:]
        main = "kick" if low else "snare"
        if rest:
            ratio = rate[id(top)] / max(rate[id(rest[0])], 1e-9)
            if ratio >= HITS_RATIO:
                c = float(np.clip(0.8 + 0.1 * (ratio - HITS_RATIO), 0.8, 0.92))
                cat[id(top)], conf[id(top)] = main, c
                for m in rest:
                    cat[id(m)], conf[id(m)] = "tom", c
            else:
                for m in pool:   # suonano quasi uguale: decide lo spettro, con fiducia bassa
                    conf[id(m)] = min(conf[id(m)], 0.6)
        elif cat[id(top)] not in (main, "tom"):
            conf[id(top)] = min(conf[id(top)], 0.6)
    toms = []
    for members in groups:
        k = id(members)
        g = guesses[k]
        c = cat[k]
        label = {"kick": "Kick", "snare": "Rullante", "tom": "Tom"}.get(c, g.label)
        for m in members:
            out[m] = AudioGuess(c, tmap[m].stem if c == "cymbal" else label, "main",
                                min(0.95, conf[k] + (0.05 if len(members) > 1 else 0.0)),
                                feats[m].describe() + ("" if len(members) == 1 else
                                f"; stessi colpi di {', '.join(tmap[o].stem for o in members if o != m)}"))
        if len(members) > 1:
            _roles(c, members, feats, tmap, sr, out)
            # un secondo microfono con gli stessi colpi puo' anche essere il rientro forte
            # in un altro close mic (l'hi-hat sente il rullante quasi come il suo
            # microfono sotto): dall'audio non basta, va confermato
            lead_m = lead[k]
            for m in members:
                if m != lead_m and out[m].confidence > SECOND_MIC_CONF:
                    out[m].confidence = SECOND_MIC_CONF
                    if not out[m].reason:
                        out[m].reason = (f"stessi colpi di {tmap[lead_m].stem}: secondo microfono "
                                         "dello stesso tamburo o rientro in un altro microfono?")
        if c == "tom":
            toms.append(members)
    # tom numerati dal piu' acuto al piu' grave
    toms.sort(key=lambda ms: -float(np.median([feats[m].pitch_hz for m in ms])))
    for i, ms in enumerate(toms, 1):
        for m in ms:
            out[m].label = f"Tom {i}"

    # 4. ruolo degli ambienti: OH (vicini, piu' alte) o room (arrivano piu' tardi)
    if amb:
        delays = {}
        for a in amb:
            ds = []
            for b in close:
                if cov[(a, b)] >= 0.5:
                    i = np.searchsorted(strong[a], strong[b] + al.ms_to_samples(-3.0, sr))
                    i = np.minimum(i, strong[a].size - 1)
                    d = (strong[a][i] - strong[b]) / sr * 1e3
                    ds.extend(d[(d > -3) & (d < 45)].tolist())
            delays[a] = float(np.median(ds)) if ds else 0.0
        for a in amb:
            if not out[a].role:
                out[a].role = "oh" if delays[a] < 7.0 else "room"
            out[a].detail += f"; arriva ~{delays[a]:.1f} ms dopo i close mic"
        if not any(out[a].role == "oh" for a in amb):
            first = min(amb, key=lambda a: delays[a])
            out[first].role = "oh"
    return out


def _roles(category: str, members: list[str], feats: dict[str, Features],
           tmap: dict[str, AudioTrack], sr: int, out: dict[str, AudioGuess]) -> None:
    if category == "kick":
        # piu' basse = fuori dalla cassa (Out/Sub), piu' "click" = dentro (In)
        by_low = sorted(members, key=lambda n: feats[n].bands["low"] - feats[n].highs)
        out[by_low[0]].role = "in"
        for n in by_low[1:]:
            out[n].role = "sub" if feats[n].highs < 0.02 and feats[n].bands["low"] > 0.8 else "out"
            d = (feats[n].bands["low"] - feats[n].highs) - (feats[by_low[0]].bands["low"] - feats[by_low[0]].highs)
            if d < 0.05:
                for m in (by_low[0], n):
                    out[m].confidence = min(out[m].confidence, 0.6)
                    out[m].reason = "non e' chiaro quale microfono sia dentro e quale fuori"
                    out[m].detail += "; " + out[m].reason
    elif category in ("snare", "tom"):
        # sopra: piu' corpo; sotto: piu' cordiera/alte, spesso con polarita' opposta
        def body(n):
            return feats[n].bands["lowmid"] + feats[n].bands["mid"] - feats[n].highs
        ordered = sorted(members, key=body, reverse=True)
        top = ordered[0]
        out[top].role = "top"
        for n in ordered[1:]:
            pol = _polarity(tmap[top].mono, tmap[n].mono, sr, feats[top].strong)
            clear = body(top) - body(n) > 0.08
            out[n].role = "bottom" if (pol < 0 or clear) else "main"
            if pol < 0:
                out[n].detail += "; polarita' opposta all'altro microfono"
            if not clear:
                # stesso spettro: non si capisce quale sia sopra -> da confermare
                for m in (top, n):
                    out[m].confidence = min(out[m].confidence, 0.6)
                    out[m].reason = "non e' chiaro quale microfono sia sopra e quale sotto"
                    out[m].detail += "; " + out[m].reason
