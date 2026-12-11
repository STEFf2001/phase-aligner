## Scarica

| Sistema | File |
|---|---|
| **Mac con chip Apple** (M1, M2, M3, M4…) | `PhaseAligner-…-mac-arm64.dmg` |
| **Mac con processore Intel** | `PhaseAligner-…-mac-x86_64.dmg` |
| **Windows 10/11** | `PhaseAligner-…-windows-setup.exe` |
| Windows senza installazione | `PhaseAligner-…-windows-portable.zip` |

Non serve installare Python: è tutto incluso.
Se il file `mac-arm64` non c'è, usa quello `mac-x86_64`: funziona anche sui Mac con chip Apple
(al primo avvio macOS può chiedere di installare Rosetta: conferma).
Per sapere che Mac hai: menu  → Informazioni su questo Mac → "Chip" (Apple) oppure "Processore" (Intel).

## Mac
1. Apri il `.dmg` e trascina **Phase Aligner** sulla cartella **Applicazioni**.
2. Apri Phase Aligner da Applicazioni. La prima volta macOS lo blocca, perché l'app non è firmata
   con un account sviluppatore Apple:
   - vai in **Impostazioni di Sistema → Privacy e sicurezza**, scorri in basso e premi **"Apri comunque"**;
   - riapri l'app e conferma **Apri**.

   Serve solo la prima volta.

## Windows
1. Avvia `PhaseAligner-…-windows-setup.exe`. Se compare "Windows ha protetto il PC", premi
   **Ulteriori informazioni → Esegui comunque**: l'installer non è firmato.
2. Segui l'installazione. Non servono diritti di amministratore. Alla fine trovi
   **Phase Aligner** nel menu Start e, se l'hai scelto, sul Desktop.
3. Per disinstallarlo: Impostazioni → App → Phase Aligner → Disinstalla.

## Novità della 0.8.1
Provata su sei sessioni di batteria multitraccia della libreria Cambridge (da 6 a 14 tracce:
kick in/out/sub/sample, rullante sopra/sotto/sample, fino a 5 tom, hi-hat, ride, china,
overhead stereo, room stereo e mono) oltre alla sessione della 0.8.0. Tutte e sette ora
superano il criterio di successo; con la 0.8.0 due perdevano fino a 4 dB nelle basse.
- **Il nome del file vale più dell'audio** quando è chiaro (Kick, SnareUp, Tom 2, HiHat,
  Overheads…). Prima un tom o un hi-hat con molto rientro veniva preso per un overhead.
- **Riconoscimento dall'audio più onesto** con i nomi anonimi: quando le prove non bastano la
  traccia viene segnalata da confermare, invece di essere proposta come sicura.
- **Sample** (`KickSample`, `SnareSample`, `Trigger`): nel gruppo del loro strumento, mai
  Reference.
- **Ogni traccia di un gruppo è un passo a sé**: se il sample del kick fa perdere le basse
  viene annullato solo lui.
- Allineamento dentro i gruppi: niente più spostamenti di parecchi ms che non migliorano
  davvero la correlazione (un rullante che risuona ha più picchi quasi uguali).
- **Colpi propri più precisi**: il rientro di un tamburo vicino (tom 1 nel tom 2, rullante nei
  tom) viene riconosciuto anche quando le tracce sono molto compresse.
- Room e piatti si spostano solo con un accordo netto (75% dei colpi).
- Analisi delle sessioni lunghe circa due volte più veloce.

## Novità della 0.8.0
Provata su una sessione di batteria vera (kick, rullante sopra/sotto, due tom, coppia di
overhead, room, con editing statico).
- Kit mode: **ritardi misurati colpo per colpo**. Ogni colpo del rullante (o del kick, del
  tom…) viene confrontato da solo con gli overhead; si tiene il ritardo su cui la maggior parte
  dei colpi è d'accordo, entro ±0,25 ms. Con questa misura gli spostamenti sono quelli giusti
  anche su materiale reale, dove la correlazione sull'intera traccia veniva scartata come "poco
  affidabile". Il report dice quanti colpi sono d'accordo.
- **Overhead con polarità opposta fra loro**: se uno dei due microfoni è montato o cablato al
  contrario viene girato solo quello, con un avviso da verificare a orecchio. Nella sessione di
  prova era questa la causa principale delle basse "vuote" (+2,5 dB a 250 Hz, +2,8 dB a 500 Hz
  una volta corretto).
- La **coppia di overhead si sposta in blocco** anche con i nomi `OH_SX`/`OH_DX` (o `Sinistra`
  /`Destra`) e con il numero di traccia davanti (`11-OH_DX`, `12-OH_SX`).
- Riconoscimento delle tracce più solido: overhead e room riconosciuti perché "sentono" gli
  altri strumenti senza essere sentiti da loro; kick e tom basso, rullante e tom distinti anche
  dal numero di colpi.
- Un gruppo che non migliora la somma con gli overhead, o la cui misura non è chiara (room
  lontana, tom suonato poco), **resta fermo** e il report dice perché.
- Criterio di successo: "nessuna perdita" sotto 500 Hz con una tolleranza di 0,25 dB, sotto la
  soglia di udibilità (prima bastava -0,1 dB a 63 Hz per dare NO).
- Analisi più veloce.

## Novità della 0.7.0
- Kit mode: **riconosce le tracce dall'audio**, non più dal nome. Ascolta l'intera sessione:
  quali tracce sentono tutto (ambienti), quali hanno gli stessi colpi (due microfoni dello stesso
  tamburo, con il microfono sotto riconosciuto dalla polarità), e lo spettro di ogni strumento.
  Il nome del file è solo un indizio che alza la fiducia: ora capisce anche `SnareUp`,
  `SnareDown`, `ChinaCymbal`, `DrumsRoom`, `KickIn`, `snaretop`…
- **L'app propone, tu confermi**: le tracce incerte sono evidenziate con il motivo, e
  Analizza si sblocca quando le hai confermate (un clic, o "Conferma tutti").
- **▶ Ascolto in solo** di ogni file, direttamente dalla tabella delle tracce.
- I gruppi scelti vengono **ricordati per nome del file**: la canzone successiva dello stesso
  disco li trova già impostati.

## Novità della 0.6.1
- Le tracce possono avere **lunghezze diverse**: le più corte vengono allungate con silenzio fino
  alla fine della più lunga, e tutti i file esportati hanno quella lunghezza.
- **Inizi diversi** rimessi in fila con il timestamp BWF scritto da Logic, Reaper e le altre DAW;
  i file esportati hanno il timestamp dell'inizio comune.
- Nella tabella delle tracce: posizione di ogni file sulla timeline e dove c'è audio.

## Novità della 0.6.0
- **Batteria intera (Kit mode)**: carichi tutte le tracce della batteria e premi Analizza.
  Gruppi riconosciuti (correggibili), allineamento dentro ogni gruppo, ambienti sull'ancoraggio
  (rullante, kick o media) oppure fermi, gruppi collegati agli overhead, protezione sulle basse,
  criterio di successo nel report, A/B di ogni gruppo.
- **Layering DI + ampli**: preset per chitarra/basso, anche "solo ampli".
- All-pass fino a 4 sezioni con limite di smearing.
- Picco alternativo "PHAT puro" quando due stime del ritardo non concordano.

## Uso
L'app si apre nel browser: trascina i WAV, scegli il Reference, premi **Analizza**, ascolta A/B ed
esporta. La guida completa è nel pulsante **Guida** dell'app oppure in
[GUIDA.md](https://github.com/STEFf2001/phase-aligner/blob/main/GUIDA.md).

Ogni build è stata avviata e provata automaticamente su Mac e Windows veri prima della pubblicazione.
