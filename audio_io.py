"""
audio_io.py - Lettura/scrittura WAV con integrita' garantita.

* I file PCM vengono letti come interi e convertiti in float64 con una scala
  esatta (int / 2^(bit_contenitore-1)), quindi uno shift intero + scrittura
  restituisce gli stessi identici campioni (bit-exact).
* In scrittura PCM la quantizzazione e' fatta qui (arrotondamento alla
  risoluzione nativa del file), non da libsndfile: nessuna normalizzazione,
  nessun limiter. Gli eventuali campioni oltre il fondo scala vengono
  CONTATI e segnalati (opzionalmente si scrive in float 32 per non clippare).
* Sample rate, formato (WAV/WAVEX/RF64...), subtype ed endianness restano
  quelli originali.
* Le tracce possono avere lunghezze diverse (la DAW esporta fino all'ultimo
  audio di ogni traccia) e, raramente, inizi diversi: `conform_tracks` le
  mette sulla stessa timeline (posizione dal timestamp BWF 'bext', se c'e')
  e allunga con silenzio fino alla fine della piu' lunga. Il timestamp viene
  riscritto nei file esportati (inizio comune della sessione).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import soundfile as sf

PCM_BITS = {"PCM_S8": 8, "PCM_U8": 8, "PCM_16": 16, "PCM_24": 24, "PCM_32": 32}
AUDIO_EXTENSIONS = {".wav", ".wave"}


class SessionError(Exception):
    """Errore di coerenza della sessione (sample rate, lunghezze, nomi...)."""


@dataclass
class AudioTrack:
    name: str            # nome file (es. "Snare_Top.wav")
    path: Path
    sample_rate: int
    frames: int
    channels: int
    format: str
    subtype: str
    endian: str
    data: np.ndarray     # float64, shape (frames, channels)
    time_reference: int | None = None     # timestamp BWF (campioni dalla mezzanotte), se presente
    bext: bytes | None = None             # chunk 'bext' originale (per riscriverlo in export)
    content: tuple[int, int] | None = None  # primo/ultimo campione con audio (None = silenzio)
    offset: int = 0                       # posizione sulla timeline comune (dopo conform_tracks)
    orig_frames: int = 0                  # lunghezza del file originale
    conformed: bool = False

    @property
    def stem(self) -> str:
        return self.path.stem

    @property
    def mono(self) -> np.ndarray:
        return self.data[:, 0] if self.channels == 1 else self.data.mean(axis=1)

    def describe_format(self) -> str:
        return f"{self.format}/{self.subtype}, {self.channels}ch, {self.sample_rate} Hz"


def _container(bits: int) -> tuple[type, int]:
    return (np.int16, 16) if bits <= 16 else (np.int32, 32)


CONTENT_FLOOR_DB = -60.0      # "audio" = sopra -60 dB rispetto al picco della traccia
BEXT_TIMEREF_OFFSET = 256 + 32 + 32 + 10 + 8


def _content_range(data: np.ndarray) -> tuple[int, int] | None:
    a = np.max(np.abs(data), axis=1) if data.size else np.zeros(0)
    peak = float(a.max()) if a.size else 0.0
    if peak <= 0:
        return None
    idx = np.flatnonzero(a >= peak * 10 ** (CONTENT_FLOOR_DB / 20))
    return int(idx[0]), int(idx[-1]) + 1


def read_bext(path: str | Path) -> bytes | None:
    """Chunk 'bext' (Broadcast WAV) se presente, altrimenti None."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64", b"BW64") or head[8:12] != b"WAVE":
                return None
            while True:
                h = f.read(8)
                if len(h) < 8:
                    return None
                cid, size = h[:4], struct.unpack("<I", h[4:])[0]
                if cid == b"bext":
                    return f.read(size)
                if cid == b"data" and size in (0, 0xFFFFFFFF):
                    return None     # RF64: dimensione nel ds64, niente bext prima dei dati
                f.seek(size + (size & 1), 1)
    except OSError:
        return None


def bext_time_reference(bext: bytes | None) -> int | None:
    if not bext or len(bext) < BEXT_TIMEREF_OFFSET + 8:
        return None
    lo, hi = struct.unpack_from("<II", bext, BEXT_TIMEREF_OFFSET)
    return (hi << 32) | lo


def read_track(path: str | Path) -> AudioTrack:
    path = Path(path)
    info = sf.info(str(path))
    if info.subtype in PCM_BITS:
        dt, cbits = _container(PCM_BITS[info.subtype])
        raw, sr = sf.read(str(path), dtype=dt.__name__, always_2d=True)
        data = raw.astype(np.float64) / float(2 ** (cbits - 1))
    else:
        data, sr = sf.read(str(path), dtype="float64", always_2d=True)
    bext = read_bext(path)
    return AudioTrack(path.name, path, int(sr), data.shape[0], data.shape[1],
                      info.format, info.subtype, info.endian, data,
                      time_reference=bext_time_reference(bext), bext=bext,
                      content=_content_range(data), orig_frames=data.shape[0])


def list_audio_files(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    if not folder.is_dir():
        raise SessionError(f"Cartella di input inesistente: {folder}")
    return sorted((p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
                   and not p.name.startswith(".")), key=lambda p: p.name.lower())


def load_folder(folder: str | Path) -> list[AudioTrack]:
    """Carica tutti i WAV e verifica coerenza di sample rate e lunghezza."""
    files = list_audio_files(folder)
    if not files:
        raise SessionError(f"Nessun file .wav trovato in {folder}")
    tracks = []
    for p in files:
        try:
            tracks.append(read_track(p))
        except RuntimeError as exc:  # soundfile.LibsndfileError deriva da RuntimeError
            raise SessionError(f"Impossibile leggere {p.name}: {exc}") from exc
    check_consistency(tracks)
    return tracks


def check_consistency(tracks: list[AudioTrack]) -> None:
    rates = {t.sample_rate for t in tracks}
    if len(rates) > 1:
        detail = ", ".join(f"{t.name}={t.sample_rate}" for t in tracks)
        raise SessionError("Sample rate non coerenti tra i file (nessuna conversione "
                           f"viene fatta automaticamente): {detail}")
    chans = {t.channels for t in tracks}
    if not chans <= {1, 2}:
        detail = ", ".join(f"{t.name}={t.channels}" for t in tracks if t.channels > 2)
        raise SessionError(f"Sono supportati solo file mono o stereo: {detail}")


@dataclass
class Timeline:
    """Posizione delle tracce su una timeline comune."""
    offsets: dict[str, int]              # campioni dall'inizio della sessione
    frames: int                          # lunghezza comune (fine della traccia piu' lunga)
    start_time_reference: int | None     # timestamp BWF dell'inizio comune (se usato o comune)
    used_bwf: bool
    notes: list[str] = field(default_factory=list)


def plan_timeline(tracks: list[AudioTrack]) -> Timeline:
    """
    Dove sta ogni traccia. Regole:
    * tutte con timestamp BWF -> ognuna alla sua posizione (inizio comune = il piu' piccolo);
    * timestamp solo su alcune, o nessuno -> stesso inizio per tutte (export dallo zero);
    * la fine comune e' quella della traccia che finisce piu' tardi.
    """
    notes = []
    if any(t.conformed for t in tracks):
        offs = {t.name: t.offset for t in tracks}
        start = min((t.time_reference for t in tracks if t.time_reference is not None), default=None)
        return Timeline(offs, max(t.frames for t in tracks), start,
                        any(o for o in offs.values()), [])
    have = [t for t in tracks if t.time_reference is not None]
    used = False
    start = None
    if have and len(have) == len(tracks):
        start = min(t.time_reference for t in tracks)
        offs = {t.name: t.time_reference - start for t in tracks}
        used = any(offs.values())
        if used:
            sr = tracks[0].sample_rate
            moved = ", ".join(f"{n} +{o / sr:.3f} s" for n, o in offs.items() if o)
            notes.append("inizi diversi: tracce messe in fila con il timestamp BWF della DAW "
                         f"({moved})")
    else:
        offs = {t.name: 0 for t in tracks}
        if have:
            distinct = {t.time_reference for t in have}
            start = have[0].time_reference if len(distinct) == 1 else None
            notes.append(f"timestamp BWF presente solo in {len(have)} file su {len(tracks)}: "
                         "presumo che tutte le tracce partano dallo stesso punto")
    n = max(offs[t.name] + t.frames for t in tracks)
    short = [t for t in tracks if offs[t.name] + t.frames < n]
    if short:
        sr = tracks[0].sample_rate
        notes.append(f"lunghezze diverse: {len(short)} tracce allungate con silenzio fino a "
                     f"{n / sr:.2f} s (fine della traccia piu' lunga)")
        if not used and not have:
            notes.append("nessun timestamp BWF: presumo che tutte le tracce partano dallo stesso "
                         "punto della timeline (esporta dalla DAW tutte dallo stesso inizio)")
    return Timeline(offs, n, start, used, notes)


def conform_tracks(tracks: list[AudioTrack]) -> tuple[list[AudioTrack], Timeline]:
    """Tracce sulla stessa timeline e della stessa lunghezza (silenzio dove non c'e' audio)."""
    check_consistency(tracks)
    tl = plan_timeline(tracks)
    if all(t.conformed for t in tracks):
        return tracks, tl
    out = []
    for t in tracks:
        off = tl.offsets[t.name]
        if off == 0 and t.frames == tl.frames:
            data = t.data
        else:
            data = np.zeros((tl.frames, t.channels))
            data[off:off + t.frames] = t.data
        c = None if t.content is None else (t.content[0] + off, t.content[1] + off)
        out.append(replace(t, data=data, frames=tl.frames, offset=off, content=c,
                           orig_frames=t.orig_frames or t.frames, conformed=True))
    return out, tl


def make_bext(template: bytes | None, time_reference: int) -> bytes:
    """Chunk 'bext' con il timestamp dato (descrizione/originator presi dall'originale)."""
    base = bytearray(template if template and len(template) >= 602 else b"\0" * 602)
    struct.pack_into("<II", base, BEXT_TIMEREF_OFFSET, time_reference & 0xFFFFFFFF,
                     time_reference >> 32)
    if not template:
        struct.pack_into("<H", base, BEXT_TIMEREF_OFFSET + 8, 1)      # versione BWF
        base[256:256 + 13] = b"Phase Aligner"                          # Originator
    return bytes(base)


def write_bext(path: str | Path, bext: bytes) -> bool:
    """Inserisce/sostituisce il chunk 'bext' in un WAV RIFF (non RF64). True se scritto."""
    path = Path(path)
    raw = path.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return False
    chunks, pos = [], 12
    while pos + 8 <= len(raw):
        cid = raw[pos:pos + 4]
        size = struct.unpack_from("<I", raw, pos + 4)[0]
        end = pos + 8 + size + (size & 1)
        chunks.append((cid, raw[pos:min(end, len(raw))]))
        pos = end
    body = b"bext" + struct.pack("<I", len(bext)) + bext + (b"\0" if len(bext) & 1 else b"")
    out, done = [], False
    for cid, blob in chunks:
        if cid == b"bext":
            continue
        if cid == b"data" and not done:
            out.append(body)
            done = True
        out.append(blob)
    if not done:
        return False
    payload = b"WAVE" + b"".join(out)
    if len(payload) > 0xFFFFFFFF:
        return False
    path.write_bytes(b"RIFF" + struct.pack("<I", len(payload)) + payload)
    return True


@dataclass
class WriteInfo:
    path: Path
    subtype: str
    clipped_samples: int
    peak_dbfs: float


def _encode_pcm(y: np.ndarray, subtype: str) -> tuple[np.ndarray, int]:
    bits = PCM_BITS[subtype]
    dt, cbits = _container(bits)
    full = float(2 ** (bits - 1))
    q = np.round(y * full)
    lo, hi = -full, full - 1.0
    clipped = int(np.count_nonzero((q < lo) | (q > hi)))
    q = np.clip(q, lo, hi).astype(np.int64)
    if cbits > bits:
        q = q << (cbits - bits)
    return q.astype(dt), clipped


def write_like(path: str | Path, y: np.ndarray, like: AudioTrack,
               float_on_clip: bool = False) -> WriteInfo:
    """Scrive `y` (float64, (N, C)) con lo stesso formato/subtype di `like`."""
    path = Path(path)
    y = np.asarray(y, dtype=np.float64)
    if y.ndim == 1:
        y = y[:, None]
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    peak_db = 20 * np.log10(peak) if peak > 0 else -np.inf
    subtype = like.subtype
    clipped = 0
    if subtype in PCM_BITS:
        data, clipped = _encode_pcm(y, subtype)
        if clipped and float_on_clip:
            subtype = "FLOAT"
            data = y.astype(np.float32)
            clipped = 0
    elif subtype == "FLOAT":
        data = y.astype(np.float32)
    elif subtype == "DOUBLE":
        data = y
    else:
        data = y
        clipped = int(np.count_nonzero(np.abs(y) > 1.0))
    sf.write(str(path), data, like.sample_rate, subtype=subtype, format=like.format,
             endian=like.endian)
    return WriteInfo(path, subtype, clipped, peak_db)


def write_float_wav(path: str | Path, y: np.ndarray, sample_rate: int) -> WriteInfo:
    """Mix di controllo (somme A/B): float 32 bit, nessuna normalizzazione."""
    path = Path(path)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    sf.write(str(path), np.asarray(y, dtype=np.float32), sample_rate,
             subtype="FLOAT", format="WAV")
    return WriteInfo(path, "FLOAT", 0, 20 * np.log10(peak) if peak > 0 else -np.inf)
