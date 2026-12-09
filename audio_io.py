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
"""

from __future__ import annotations

from dataclasses import dataclass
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


def read_track(path: str | Path) -> AudioTrack:
    path = Path(path)
    info = sf.info(str(path))
    if info.subtype in PCM_BITS:
        dt, cbits = _container(PCM_BITS[info.subtype])
        raw, sr = sf.read(str(path), dtype=dt.__name__, always_2d=True)
        data = raw.astype(np.float64) / float(2 ** (cbits - 1))
    else:
        data, sr = sf.read(str(path), dtype="float64", always_2d=True)
    return AudioTrack(path.name, path, int(sr), data.shape[0], data.shape[1],
                      info.format, info.subtype, info.endian, data)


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
    lengths = {t.frames for t in tracks}
    if len(lengths) > 1:
        detail = ", ".join(f"{t.name}={t.frames}" for t in tracks)
        raise SessionError("Le tracce hanno lunghezze diverse: esportale dalla DAW con lo "
                           f"stesso inizio e la stessa fine. Lunghezze (campioni): {detail}")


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
