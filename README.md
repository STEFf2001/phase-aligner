# Phase Aligner — allineamento tempo/fase multi-traccia (offline)

## Scarica e installa (utenti)
**[Scarica l'app pronta dalla pagina Releases](https://github.com/STEFf2001/phase-aligner/releases/latest)**:
`.dmg` per Mac (Apple Silicon / Intel), installer `.exe` o zip portatile per Windows. Python non serve.

In alternativa, con Python 3.10+: **Code → Download ZIP**, poi `mac/Installa Phase Aligner.command`
oppure `windows\Installa Phase Aligner.bat`.

Istruzioni complete e spiegazione dei concetti in **[GUIDA.md](GUIDA.md)**.

## Pubblicare una nuova versione (sviluppo)
Aggiorna `version.py`, poi crea e pubblica il tag `vX.Y.Z`: GitHub Actions
(`.github/workflows/release.yml`) costruisce le app su Mac e Windows, le avvia e le prova
(`packaging/smoke_test.py`) e pubblica la Release.

## Installazione (sviluppo)
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Uso rapido
```bash
python align_cli.py CARTELLA --list
python align_cli.py CARTELLA -r Snare_Top --mode drums --stereo-link -x Click
python align_cli.py CARTELLA -r Guitar_DI --mode guitar-bass
```
Output in `CARTELLA/aligned_output/` (o `-o DIR`): WAV allineati con stesso sample rate e
formato, tutti lunghi quanto la traccia piu' lunga (lunghezze diverse ammesse; inizi diversi rimessi
in fila con il timestamp BWF, riscritto in uscita), `sum_before.wav` / `sum_after.wav` (float 32, non normalizzati),
`alignment_report.json` e `alignment_report.txt`. I file originali non vengono mai toccati.

## Opzioni principali
| Opzione | Effetto |
|---|---|
| `--mode drums \| guitar-bass` | profilo (lag window, rilevamento attacchi, gate anti-bleed) |
| `--lag-min-ms / --lag-max-ms` | lag window personalizzata |
| `--stereo-link` | coppie mono L/R riconosciute dal nome ricevono lo stesso shift |
| `--link A.wav,B.wav` | gruppo esplicito (ripetibile) |
| `--link-strategy earliest\|mean\|sum` | shift comune del gruppo (default `earliest`) |
| `-x FILE` | esclude un file |
| `--invert FILE` / `--keep-polarity FILE` / `--polarity off` | controllo polarità |
| `--threshold-db`, `--max-windows`, `--whole-file` | controllo del windowing |
| `--snap 0.01` | lag quasi interi → shift intero bit-exact (0 = off) |
| `--force-low-confidence` | applica anche stime inaffidabili e peggiorative |
| `--float-on-clip` | scrive in float 32 i file che supererebbero 0 dBFS |
| `--share-report` (`--notes "..."`) | crea anche `report_condivisione.zip` da inviare per una valutazione |
| `--dry-run` | solo analisi |
| `--alternatives N` | picchi riportati per traccia (default 5, principale incluso) |
| `--pick FILE=N` | usa il picco N del report (es. `--pick Room=2`) |
| `--lag FILE=VALORE` | ritardo manuale da compensare: `3.1ms`, `149smp`, `106cm` |
| `--peak-select phat\|corr` | picco GCC-PHAT più alto (default) o miglior correlazione |
| `--spectral-phase` | dopo l'allineamento, all-pass IIR sulle basse/medie |
| `--spectral-range LO HI` | range delle sezioni all-pass (drums 30–800 Hz, guitar-bass 40–1500 Hz) |
| `--spectral-max-sections N` | sezioni all-pass in cascata (default 2) |

Convenzione: **lag > 0 = Target in ritardo sul Reference**; lo shift applicato è −lag.

## Picchi alternativi e fase (Milestone 3)
Il report elenca per ogni traccia fino a 5 picchi della correlazione (rank, lag, offset dal
principale, forza relativa, polarità, correlazione che si otterrebbe). Se i picchi sono
multipli di uno stesso periodo (riff, note tenute) viene segnalato il periodo.
Con `--spectral-phase` il Target già allineato passa per al massimo 2 all-pass (1° o 2°
ordine, Q ≤ 3, f0 nel range del profilo) scelti per massimizzare la coerenza con il
Reference: modulo esattamente 1 (nessun EQ), filtro causale (nessun pre-ringing); se non
migliora davvero la correlazione nel dominio del tempo non viene applicato.

## Interfaccia grafica, Mac e Windows (Milestone 4)
```bash
python phase_aligner_app.py          # apre la GUI nel browser (solo locale, 127.0.0.1)
```
- drag & drop dei WAV, ascolto A/B sincronizzato allo stesso volume, scelta picchi cliccando la curva
- esportazione in `~/Music/Phase Aligner/<Reference>_<data-ora>/` + `report_condivisione.zip`
- Mac: `mac/Installa Phase Aligner.command` (tasto destro → Apri), crea `~/Applications/Phase Aligner.app`;
  `mac/Disinstalla Phase Aligner.command`; app autonoma opzionale con `bash mac/build_standalone.sh`
- Windows: `windows\Installa Phase Aligner.bat` (installa in `%LOCALAPPDATA%\PhaseAligner`, collegamenti su
  Desktop e menu Start); `windows\Disinstalla Phase Aligner.bat`; app autonoma con `windows\build_standalone.bat`
- guida completa per l'utente: `GUIDA.md` (anche dal pulsante "Guida" nell'app)

## Batteria intera e layering (Milestone 5)
```bash
python align_cli.py CARTELLA --kit [--anchor snare|kick|kick+snare] [--keep-ambience] \
       [--group "Track 09=Ambienti"] [--no-link] [--show-groups]
python align_cli.py CARTELLA --preset layering [--amps-only] [--spectral-max-sections 4] [--max-smear-ms 1.5]
```
- `classify.py`: cosa c'e' in ogni traccia, dall'audio dell'intera sessione (ambienti = sentono tutto,
  stessi colpi = stesso strumento, polarita' per il microfono sotto, spettro/decadimento/intonazione);
  il nome e' solo un indizio, le proposte incerte vanno confermate (GUI) o date con `--group` (CLI).
- `kit.py`: gruppi da audio (+ nome) o utente → allineamento interno a ogni gruppo (finestre sugli attacchi
  dello strumento, picco a miglior correlazione) → ambienti all'ancoraggio (o fermi) → collegamento in
  blocco dei gruppi a ciascun overhead (colpi propri: rientro e code scartati) → protezione sulle basse
  valutata sul risultato finale (contributo di ogni passo, 63/125/250 Hz) → criterio di successo.
- `presets.py`: Layering DI + ampli (Reference = DI, all-pass fino a 4 sezioni, miglior correlazione).
- `spectral.py`: limite di smearing (ritardo di gruppo massimo sopra 200 Hz, default 1.5 ms).
- `make_test_session.py` crea anche una sessione `kit/` (10 mic) con ritardi noti.

## Test
```bash
python make_test_session.py ./test_sessions
python align_cli.py ./test_sessions/drums -r Snare_Top --stereo-link -x Click
python align_cli.py ./test_sessions/phase -r Guitar_DI -m guitar-bass --spectral-phase
python demo_milestone3.py
python -m pytest -v
```
