# Guida di Phase Aligner

Phase Aligner mette in tempo e in fase le tracce registrate con più microfoni sulla stessa
sorgente: per esempio i microfoni di una batteria, oppure DI + amplificatore di chitarra o basso.
Lavora fuori dalla DAW: esporti i WAV, li allinei qui e li reimporti.

Cosa non fa mai:
- non cambia il volume;
- non normalizza;
- non applica EQ né limiter;
- non tocca i file originali.

---

## 1. I concetti, in parole semplici

### Perché serve allineare
Il suono arriva a ogni microfono in un momento diverso, perché il suono viaggia a circa
**34 cm ogni millisecondo**.
- Un overhead a 1 m dal rullante riceve il colpo circa **3 ms dopo** il microfono sul rullante.
- Il microfono dell'ampli arriva dopo la DI: l'ampli stesso introduce latenza e c'è la
  distanza tra cono e capsula.

Quando sommi tracce sfasate, alcune frequenze si cancellano: è il **comb filter**, cioè suono
vuoto, nasale, poco punch e basse che spariscono. Allineare significa spostare le tracce in
ritardo in modo che i transienti coincidano.

### Reference
È la traccia "fissa", quella che non viene spostata; tutte le altre si allineano a lei.

Come sceglierla:
- **Batteria:** di solito il microfono più vicino alla sorgente più importante (Snare Top
  oppure Kick In), oppure gli overhead se vuoi che l'immagine stereo resti com'è.
- **Chitarra/basso:** la **DI**, perché arriva per prima ed è la più pulita.

Il file Reference viene copiato identico, bit per bit.

### Lag, shift, ms, campioni, cm
- **Lag**: di quanto la traccia (Target) è in ritardo rispetto al Reference.
  - **Positivo** = il Target arriva dopo, ed è il caso normale.
  - **Negativo** = il Target arriva prima, per esempio un close mic usato come Target
    mentre il Reference sono gli overhead.
- **Shift**: lo spostamento applicato, cioè l'opposto del lag. Se il Target è 3 ms in
  ritardo, viene anticipato di 3 ms.
- Il valore è mostrato in tre unità:
  - **campioni** (a 48 kHz, 1 ms = 48 campioni);
  - **ms**;
  - **cm**, la distanza equivalente: utile per capire se il numero ha senso fisicamente.
    Se un overhead risulta a 30 metri, c'è qualcosa che non va.
- Lo spostamento può essere **frazionario** (sotto il campione). Quando il valore è quasi
  intero (entro 0,01 campioni) viene arrotondato e lo spostamento diventa una semplice copia
  dei campioni, senza alcun ricalcolo (**snap**).
- Lo spostamento non cambia la lunghezza: quello che "esce" da un lato viene sostituito con
  silenzio. Tutti i file esportati hanno la lunghezza della traccia più lunga (vedi sezione 2).

### Polarità
Un microfono può avere la **polarità invertita** rispetto al Reference: la forma d'onda è
"capovolta". Succede tipicamente con:
- Snare Bottom contro Snare Top (guardano il rullante da lati opposti);
- Kick In contro Kick Out;
- un cablaggio invertito.

Il programma la rileva e la corregge da solo. Nella tabella "Polarità" puoi forzarla:
- **auto**;
- **inverti**;
- **mantieni**.

### Correlazione di fase (prima → dopo)
È un numero da **−1 a +1** che dice quanto la traccia "somma bene" con il Reference:

| Valore | Significato |
|---|---|
| +1 | identiche: somma perfetta |
| 0 | indipendenti |
| negativo | si cancellano |

Due microfoni diversi non arrivano mai a +1 (timbro diverso, ambiente, rientri), quindi
conta **quanto aumenta** dopo l'allineamento.

Indicazioni di massima:

| Coppia di tracce | Valore "dopo" tipico |
|---|---|
| Overhead | 0,3–0,6 |
| Close mic | 0,6–0,9 |
| DI + ampli | 0,5–0,9 |

### Affidabilità (PSR)
**PSR** (peak-to-sidelobe ratio) indica quanto il picco della correlazione emerge rispetto
al resto:
- **alto** (≥ 2–3) = stima sicura;
- **vicino a 1** = il programma "non è sicuro".

Se la stima è poco affidabile **e** peggiora la correlazione, la traccia viene lasciata com'è
e vedi l'avviso "STIMA SCARTATA". Puoi forzarla con l'opzione avanzata "Applica anche stime
poco affidabili", oppure scegliere a mano un picco o un lag.

Le cause tipiche di una stima poco affidabile:
- un **Kick Sub** o un **sub-woofer mic**, che contengono solo frequenze bassissime: ogni
  ciclo somiglia all'altro e il picco è ambiguo;
- una traccia quasi vuota.

### Finestre di analisi (anti-bleed)
Ogni microfono di batteria capta anche gli altri pezzi del kit (il **bleed**): il microfono
del tom sente il rullante, l'hi-hat sente tutto. Se il programma analizzasse l'intero file,
si confonderebbe.

Per evitarlo:
1. trova gli **attacchi forti della Reference** (i colpi di rullante, se la Reference è il
   rullante);
2. analizza solo dei brevi pezzi attorno a quei colpi;
3. per ogni traccia, scarta i pezzi in cui quella traccia è quasi silenziosa.

Se gli attacchi trovati sono meno di 3, usa tutto il file (viene segnalato nel report).

### Profili: batteria vs chitarra/basso

| | **drums** | **guitar-bass** |
|---|---|---|
| Ritardi cercati | da −25 a +60 ms (mic lontani, room) | da −15 a +30 ms |
| Finestre | brevi (3 ms prima, 45 ms dopo l'attacco) | più lunghe (5 / 90 ms): note tenute |
| Gate anti-bleed | −20 dB | −24 dB |
| All-pass | 30–800 Hz | 40–1500 Hz |

### Stereo link
Le coppie stereo (OH L/R, Room L/R) devono ricevere **lo stesso spostamento**, altrimenti
l'immagine stereo si sposta di lato.
- Con "Stereo link" le coppie vengono riconosciute dal nome: `OH_L` / `OH_R`, `Room L` /
  `Room R`, ecc. L'elenco compare sotto la tabella tracce.
- I file già stereo vengono sempre trattati come una coppia.

Strategie per decidere lo spostamento comune:
- **earliest** (consigliata): usa il microfono che arriva per primo, cioè il più vicino.
- **mean**: la media dei due.
- **sum**: analizza la somma L+R come se fosse un'unica traccia.

Se il Reference fa parte di una coppia (es. Reference = OH L), il partner resta fermo.

### Picchi alternativi
La correlazione può avere più di un picco: per esempio il colpo diretto e la sua riflessione
sul pavimento, oppure, nei riff ripetitivi, la nota uguale una battuta dopo.

Il programma mostra fino a 5 picchi. Per ognuno indica:
- il **ritardo**;
- la **forza** relativa (1 = picco principale);
- la **polarità**;
- la **correlazione** che otterresti scegliendolo.

Se un picco alternativo darebbe una correlazione migliore viene suggerito negli avvisi. Se i
picchi sono **multipli di uno stesso periodo** (riff o note tenute) compare
"picchi periodici ogni X ms": in quel caso il picco giusto è quasi sempre quello con il
ritardo fisicamente plausibile (pochi ms per un ampli). Ascolta e scegli.

Per scegliere un picco:
- nella colonna **Picco** della tabella;
- oppure cliccando sul grafico della curva nei risultati.

L'analisi si ripete da sola.

### Lag manuale
Se sai già il ritardo (es. "l'ampli è a 20 cm") puoi scriverlo nella colonna "Lag manuale".
Specifica sempre l'unità: `3.1ms`, `149smp`, `20cm`.

### Fase spettrale (all-pass) — facoltativa
Anche con i transienti perfettamente allineati, la fase alle basse e medie frequenze può
restare "ruotata": per esempio un cabinet chiuso o un microfono dinamico ruotano la fase
delle basse in modo diverso dalla DI.

L'opzione **"Ottimizza fase basse/medie"**:
- aggiunge al massimo 2 filtri **all-pass**, che cambiano solo la fase e mai il volume di
  nessuna frequenza;
- sceglie i filtri che massimizzano la somma con il Reference;
- li applica solo se migliorano davvero la correlazione.

È utile soprattutto per DI + ampli e Kick In/Out. Usala ascoltando: è un intervento più
"creativo" dello shift.

Nota: se nel report compare "la sezione del 1° ordine porta a −180° la fase sopra..."
significa che alle alte frequenze la traccia risulta di fatto con polarità invertita. Di
solito è giusto (è ciò che migliora la somma), ma controlla a orecchio.

### Batteria intera (Kit mode)
Con una sola Reference per tutta la batteria il risultato non è buono: il kick verrebbe allineato
sul rientro del rullante, i tom sul rullante e così via. Il **Kit mode** lavora come un fonico:

1. **Riconosce cosa c'è in ogni traccia.** Se il nome del file lo dice chiaramente (Kick In,
   SnareUp, Tom 2, OH, Room, HiHat, China, KickSample…) **vale il nome**: chi ha registrato sa
   cosa ha registrato, mentre dall'audio un tom con molto rientro può sembrare un overhead.
   L'audio decide da solo solo con nomi anonimi (`Audio 01`, `Track 09`). In ogni caso sceglie
   i ruoli (sopra/sotto, dentro/fuori), e smentisce il nome solo se il conflitto è netto
   (uno spettro da piatto in una traccia chiamata Kick). Dall'audio guarda tutta la sessione
   insieme:
   - una traccia che "sente" forte almeno due strumenti e li sente **dopo** i loro close mic
     → *Ambienti* (overhead se arriva pochi ms dopo, room se arriva più tardi);
   - due tracce con gli stessi colpi negli stessi istanti → due microfoni dello stesso
     strumento (Kick In/Out, Snare Top/Bottom); quello con polarità opposta e più cordiera è
     il microfono sotto;
   - basse profonde e tanti colpi → *Kick*; corpo più rumore della cordiera, coda breve →
     *Rullante*; nota che risuona a lungo e pochi colpi → *Tom* (numerati dal più acuto al
     più grave); solo alte → piatti.

   Quando l'audio da solo non basta, la proposta viene segnalata da confermare invece di
   passare per sicura. Succede per esempio con un file stereo che non arriva dopo i close
   mic, o con un secondo microfono che potrebbe essere il rientro in un altro. Le tracce
   `…Sample`/`…Trigger` stanno nel gruppo del loro strumento ma non ne sono mai il Reference.

   **L'app propone, tu confermi.** Nella colonna **Gruppo** vedi la proposta, da dove viene e
   quanto è sicura. Le tracce incerte sono **evidenziate in giallo** con il motivo (per esempio
   "il nome dice Kick, l'audio Piatti", oppure "non è chiaro quale microfono sia sopra e quale
   sotto"). Finché non le confermi **Analizza resta bloccato**:
   - premi **▶** accanto al nome del file per ascoltare la traccia da sola;
   - poi **Conferma** la proposta, oppure scegli il gruppo giusto dal menu (anche "Escludi" o
     "Altro"). Per kick e rullante il menu ha anche le voci con il microfono (*Kick In*,
     *Kick Out*, *Kick Sub*, *Rullante sopra*, *Rullante sotto*): servono quando i nomi non lo
     dicono e l'app non riesce a capirlo dall'audio. Il microfono "In" o "sopra" fa da Reference
     del gruppo. Con **Conferma tutti i gruppi proposti** le accetti tutte in un clic.

   Le scelte vengono **ricordate per nome del file**: alla canzone successiva dello stesso disco
   (stessa batteria, stessi nomi) trovi i gruppi già impostati, con la nota "ricordato
   dall'ultima volta". Per cambiarne uno basta sceglierlo dal menu; con "proposta: …" torni
   alla proposta automatica.
2. **Allinea dentro ogni gruppo** sul suo Reference (Kick In, Snare Top, ogni tom per conto suo),
   con le finestre sui colpi di *quello* strumento. Polarità e all-pass come sempre.
3. **Allinea gli ambienti** (overhead in coppia, room) all'**ancoraggio**: rullante (default),
   kick, oppure la media dei due. Il ritardo si misura **colpo per colpo**: ogni colpo
   dell'ancoraggio viene confrontato da solo con l'overhead, e vale il ritardo su cui la maggior
   parte dei colpi è d'accordo (entro ±0,25 ms). Se meno di metà dei colpi è d'accordo, o sono
   meno di 6, la traccia resta ferma: succede spesso con la room, che arriva tardi e mescola
   riflessioni diverse a ogni colpo.

   La coppia di overhead (`OH L`/`OH R`, `OH_SX`/`OH_DX`, `Sinistra`/`Destra`, anche con il
   numero di traccia davanti) si sposta **in blocco**, così l'immagine stereo non cambia. La
   polarità invece si decide **microfono per microfono**: se un overhead è montato o cablato al
   contrario rispetto all'altro viene girato solo quello, con un avviso. Ascolta la coppia in
   mono prima e dopo per verificarlo.
4. **Collega i gruppi agli overhead**: ogni gruppo si sposta in blocco per sommare al meglio
   con gli overhead sul proprio strumento. Gli scarti interni del gruppo restano quelli del passo 2.
   Si usano solo i colpi propri: gli attacchi che in un altro close mic sono più forti
   (rientro) e i "rimbalzi" nella coda dello stesso colpo vengono scartati. Anche qui la misura
   è colpo per colpo, in tre bande (le basse per i tom, la banda media per il battente del
   kick): vince quella con più colpi d'accordo. Un gruppo che non somma meglio con gli
   overhead dopo lo spostamento resta fermo.
5. **Protezioni**:
   - le tracce con stima poco affidabile (pochi colpi d'accordo) restano ferme, e il report
     dice quanti colpi erano d'accordo. Room e piatti si spostano solo se è d'accordo
     almeno il 75% dei colpi;
   - dentro un gruppo (Kick In/Out, rullante sopra/sotto) una traccia si sposta solo se la
     correlazione migliora davvero (almeno +0,03). Con un tamburo che risuona ci sono più
     picchi quasi uguali, e uno lontano può vincere per un soffio;
   - ogni traccia di un gruppo è un passo a sé: se il sample del kick fa perdere le basse
     viene annullato solo lui, e Kick Out e Sub restano allineati;
   - ogni passo viene giudicato sul risultato finale. Se fa perdere più di 0,5 dB alla somma
     del kit a 63/125/250 Hz viene annullato e segnalato.

Con **"Non spostare gli ambienti"** overhead e room restano dove sono e sono i close mic ad
andare verso di loro: l'immagine stereo resta quella registrata.

Nota: con il collegamento attivo le due scelte (ambienti spostati o fermi, e quale ancoraggio)
danno lo stesso kit, salvo uno spostamento complessivo di pochi ms. Cambia solo quale traccia
resta ferma.

Il report mostra per ogni gruppo il Reference, gli spostamenti, la polarità e la correlazione
prima → dopo. Mostra anche il guadagno per ottava della somma del kit, con le basse in evidenza,
e il **criterio di successo**: nessuna perdita nelle ottave sotto 500 Hz (tolleranza 0,25 dB,
sotto la soglia di udibilità) e nessuna traccia peggiorata. Nel player puoi ascoltare in A/B la somma completa, ogni gruppo da solo e ogni
traccia con il suo riferimento.

### Layering DI + ampli (chitarra/basso)
Preset per DI con uno o più ampli, veri, profili NAM o IR:
- Reference = DI, riconosciuta dal nome (DI, Direct, D.I., Dry);
- all-pass attivo fino a 4 sezioni;
- picco scelto per miglior correlazione.

Con **"Ottimizza la somma dei soli ampli"** il Reference diventa l'ampli più forte: gli altri si
allineano a lui, e anche la DI viene allineata. Usalo quando la DI non va nel mix.

L'all-pass ha un **limite di smearing**: il ritardo di gruppo sopra 200 Hz non può superare
1,5 ms (regolabile in Avanzate), così l'attacco non si "spalma".

Profili NAM + IR: ritardo e polarità stanno dentro le IR e sono sempre uguali. Con la stessa
combinazione di IR lo spostamento trovato vale per tutte le canzoni. Conviene allineare una volta
le IR stesse e riusarle già allineate.

### Clipping
Spostare o invertire non cambia il livello, ma lo spostamento frazionario può far superare di
pochissimo 0 dBFS a un picco già al limite.
- Il programma lo **segnala** nel report.
- Con "Se un file supererebbe 0 dBFS scrivilo in float 32", quei file vengono salvati in
  float, senza clip e senza normalizzare.

---

## 2. Esportare dalla DAW (importante)

1. Seleziona le tracce da allineare (es. tutti i microfoni della batteria di una canzone).
2. Esporta/consolida **ogni traccia in un WAV separato**:
   - **stesso punto di inizio** per tutte (es. dalla battuta 1 o dall'inizio del brano);
   - la **lunghezza non conta**: se i tom smettono di suonare prima, il loro file può finire
     prima. L'app allunga le tracce più corte con silenzio fino alla fine della più lunga, e i
     file esportati hanno tutti quella lunghezza;
   - **sample rate** nativo della sessione (es. 48 kHz), 24 bit;
   - **senza** plugin, fader, pan o automazioni: tracce "pulite", pre-fader;
   - **mono** per i microfoni mono; per gli stereo va bene un file stereo oppure L e R
     separati.
3. Dai nomi chiari: `Kick_In`, `Snare_Top`, `OH_L`, `OH_R`, `Room_L`, `Room_R`...
   Lo stereo link riconosce L/R dal nome.
4. Non serve esportare il click o le tracce non correlate. Se ci sono, escludile.

Dopo l'allineamento reimporta i WAV nella DAW **alla stessa posizione di inizio** e sostituisci
le tracce originali (oppure tienile mute per confronto).

### Se le tracce non partono tutte dallo stesso punto
Capita con tracce registrate da altri, o se la DAW esporta "dall'inizio della prima regione".
Logic, Reaper, Pro Tools, Cubase e Studio One scrivono nel WAV il **timestamp BWF**, cioè la
posizione originale sulla timeline:
- se **tutti** i file hanno il timestamp, l'app li rimette in fila da sola e lo dice nel report
  ("inizi diversi: tracce messe in fila con il timestamp BWF");
- i file esportati ricevono tutti lo **stesso timestamp**, quello dell'inizio comune. In Logic puoi
  importarli e usare il comando *Move to Recorded Position* (Edit → Move); in Reaper l'azione
  *Item: Move to source preferred position (used by BWF)*;
- se il timestamp manca anche in un solo file, l'app presume che partano tutti dallo stesso punto
  e lo segnala.

Nella tabella delle tracce la barra **Posizione / audio** mostra, per ogni file, dove sta sulla
timeline (grigio) e dove c'è davvero suono (blu). La scritta "BWF" indica che il file ha il
timestamp. Se un file inizia o finisce in un punto inatteso, lo vedi subito.

- **Logic**: *File → Esporta → Tutte le tracce come file audio*. Esporta dall'inizio del
  progetto (o dal locator sinistro, uguale per tutte); il timestamp viene scritto.
- **Reaper**: nel Render, tra le opzioni WAV, tieni attiva *Write BWF ('bext') chunk* e usa
  lo stesso range per tutti gli stem.

---

## 3. Usare l'app (interfaccia grafica)

Apri **Phase Aligner** (Mac: da Applicazioni o con Spotlight; Windows: dal collegamento sul
Desktop o dal menu Start). Si apre una pagina nel browser: l'app gira tutta sul tuo computer e
nulla viene inviato in rete.

### 1 · Tracce
- **Trascina i WAV** nel riquadro, oppure clicca "sceglili". Puoi aggiungerne altri in
  qualunque momento; non serve una cartella.
- Tutti i file devono avere lo stesso sample rate (altrimenti compare un errore che dice
  quale file è diverso). La lunghezza può essere diversa (vedi sezione 2).
- Nella tabella:
  - **▶** accanto al nome: ascolta il file da solo (prima o dopo l'analisi).
  - **Ref**: scegli il Reference.
  - **Polarità**: auto / inverti / mantieni.
  - **Picco**: dopo l'analisi, scegli un picco alternativo.
  - **Lag manuale**: forza un ritardo.
  - **Escludi**: la traccia resta caricata ma non viene esportata né analizzata.

### 2 · Impostazioni
Per prima cosa scegli **cosa stai allineando**:
- **Tracce libere**: scegli tu il Reference;
- **Batteria intera (Kit mode)**: gruppi e Reference automatici; scegli l'ancoraggio e se
  spostare gli ambienti;
- **Layering DI + ampli**: preset per chitarra/basso.

Le impostazioni principali:
- il **profilo** (Batteria o Chitarra/Basso);
- la **lag window** (di solito non toccarla);
- lo **Stereo link** con la sua strategia;
- l'**all-pass**.

In **Avanzate**:
- criterio del picco (il più alto oppure la miglior correlazione);
- polarità automatica sì/no;
- soglia del gate anti-bleed;
- range dell'all-pass;
- numero di sezioni all-pass (1–4) e limite di smearing;
- analisi dell'intero file;
- forzare le stime poco affidabili.

Premi **Analizza**: ci vogliono pochi secondi; con l'all-pass un po' di più.

### 3 · Risultati
Per ogni traccia trovi:
- lo shift (campioni, ms, cm);
- la polarità;
- la correlazione prima → dopo;
- il PSR;
- gli avvisi;
- il grafico della curva con i picchi, cliccabili.

In fondo c'è il **report testuale completo**.

### Ascolto A/B (barra in basso)
- Scegli cosa ascoltare: **Somma di tutte le tracce**, oppure **Reference + una traccia**
  (anche con il pulsante 🎧 sulla riga della traccia).
- **A** = prima, **B** = dopo. Passano in modo sincronizzato e senza interruzioni, **allo
  stesso volume** (stesso guadagno per A e B), così il confronto è onesto.
- Tasti: `A`, `B`, `Spazio` (play/pausa). Opzione loop.
- Cosa ascoltare nel "dopo":
  - più **punch** e più **basse** nella somma;
  - transienti più definiti;
  - meno suono "vuoto" o "phaser".

  Se il "dopo" suona peggio, prova un picco alternativo.

### 4 · Esporta
- Scegli la **cartella di destinazione** (default: `Musica/Phase Aligner`). Ogni esportazione
  crea una sottocartella `NomeReference_data-ora`.
- Dentro trovi:
  - i **WAV allineati**, con stesso nome, formato e bit depth degli originali, tutti lunghi
    quanto la traccia più lunga (con il timestamp BWF dell'inizio comune);
  - `sum_before.wav` / `sum_after.wav`, le somme di controllo (float 32, non normalizzate);
  - `alignment_report.txt` / `.json`;
  - il report da condividere (vedi sotto).
- Puoi scrivere delle **note** ("gli overhead dopo sembrano più stretti", "il kick sub non mi
  convince"...): finiscono nel report.

### Chiudere l'app
Usa il pulsante **Chiudi app** in alto. Se chiudi solo la scheda del browser, l'app si chiude
da sola dopo 10 minuti. Se riapri Phase Aligner mentre è già aperta, ritrovi la stessa
sessione.

---

## 4. Il report da condividere (per valutarlo insieme)

Con **"Scarica report da condividere"**, oppure automaticamente a ogni esportazione, ottieni
`report_condivisione.zip`. È un file di poche centinaia di KB e **non contiene audio**. Dentro
ci sono tre file.

**`report_condivisione.md`** — testo leggibile con:
- ambiente e impostazioni;
- elenco dei file;
- tabella dei risultati;
- picchi alternativi;
- correlazione per banda (basse 20–200 Hz, medie 200–2k, alte 2k–16k), prima → dopo;
- per la somma di tutte le tracce, il guadagno per ottava dopo − prima: valori positivi
  in basso = meno cancellazioni;
- la forma della curva vicino al picco;
- le finestre di analisi usate;
- le tue note.

**`report_grafico.png`** — grafici:
- guadagno per ottava della somma;
- correlazioni prima/dopo;
- per ogni traccia, lo zoom sul colpo più forte (Reference, prima, dopo);
- la curva GCC-PHAT con i picchi.

**`alignment_report.json`** — tutti i numeri.

**Mandami lo zip** (allegandolo qui in chat) e lo valutiamo insieme. Se puoi, scrivi nelle
note anche che cosa hai sentito.

---

## 5. Installazione (consigliata): app pronta

Vai su **https://github.com/STEFf2001/phase-aligner/releases**, apri l'ultima versione e
scarica il file per il tuo computer. Python non serve: è tutto incluso.

| Sistema | File |
|---|---|
| Mac con chip Apple (M1, M2, M3, M4…) | `PhaseAligner-…-mac-arm64.dmg` |
| Mac con processore Intel | `PhaseAligner-…-mac-x86_64.dmg` |
| Windows 10/11 | `PhaseAligner-…-windows-setup.exe` |
| Windows senza installazione | `PhaseAligner-…-windows-portable.zip` |

Che Mac hai? Menu  → **Informazioni su questo Mac**: se c'è la voce "Chip" è Apple, se c'è
"Processore" è Intel.

### Mac
1. Apri il `.dmg` e trascina **Phase Aligner** sulla cartella **Applicazioni**.
2. Apri Phase Aligner da Applicazioni. La prima volta macOS lo blocca, perché l'app non è
   firmata con un account sviluppatore Apple (costa 99 $/anno):
   - vai in **Impostazioni di Sistema → Privacy e sicurezza**, scorri in basso e premi
     **"Apri comunque"**;
   - riapri l'app e conferma **Apri**.

   Serve solo la prima volta.
3. Per aggiornare: scarica il nuovo `.dmg` e trascina di nuovo l'app in Applicazioni
   (sostituisci). Per disinstallare: trascina l'app nel Cestino.

### Windows
1. Avvia `PhaseAligner-…-windows-setup.exe`. Se compare "Windows ha protetto il PC":
   **Ulteriori informazioni → Esegui comunque** (l'installer non è firmato).
2. Segui l'installazione. Non servono diritti di amministratore. Alla fine trovi
   **Phase Aligner** nel menu Start e, se l'hai scelto, sul Desktop.
3. Per aggiornare: esegui il setup della nuova versione. Per disinstallare:
   **Impostazioni → App → Phase Aligner → Disinstalla**.

La versione **portable** è uno zip: estrailo dove vuoi e avvia `Phase Aligner.exe`.

---

## 6. Installazione alternativa con Python: Mac

Serve solo se non vuoi o non puoi usare l'app pronta, per esempio per provare una versione non
ancora pubblicata. Scarica il progetto da GitHub con **Code → Download ZIP**.

### Installer (richiede Python)
1. Se non hai Python 3.10 o più recente:
   - scarica da **python.org → Downloads → macOS** l'installer "macOS 64-bit universal2";
   - installalo (doppio clic, avanti avanti);
   - l'installer di Phase Aligner apre la pagina giusta se Python manca.
2. Estrai lo zip di Phase Aligner (per esempio in Download).
3. Apri la cartella `mac` e fai **tasto destro → Apri** su **`Installa Phase Aligner.command`**,
   poi conferma "Apri".
   - Il tasto destro serve solo la prima volta: il file non è firmato da Apple e il doppio
     clic verrebbe bloccato da Gatekeeper.
   - Se macOS dice comunque che non può aprirlo: **Impostazioni di Sistema → Privacy e
     sicurezza**, in basso **"Apri comunque"**.
4. Si apre il Terminale e l'installazione procede da sola (serve internet per scaricare le
   librerie; la prima volta richiede 1–3 minuti). Alla fine si apre la cartella Applicazioni
   con **Phase Aligner**.
5. Puoi trascinare l'app nel Dock.

Cosa viene installato, tutto nel tuo utente e senza password di amministratore:
- `~/Applications/Phase Aligner.app`
- `~/Library/Application Support/PhaseAligner/`: programma, ambiente Python isolato e log
  (`log.txt`)

**Aggiornare:** estrai la nuova versione e riesegui l'installer.
**Disinstallare:** `Disinstalla Phase Aligner.command` (stesso procedimento con tasto
destro → Apri). I WAV esportati non vengono toccati.

### Metodo alternativo: app autonoma (senza Python sul Mac di destinazione)
Su un Mac con Python, dalla cartella del progetto, nel Terminale:
```bash
bash mac/build_standalone.sh
```
Crea `dist/Phase Aligner.app` e un `.dmg`. L'app è più pesante (~200 MB), non è firmata
(primo avvio con tasto destro → Apri) e funziona sull'architettura del Mac su cui la crei:
Apple Silicon oppure Intel.

---

## 7. Installazione alternativa con Python: Windows

Funziona su Windows 10 e 11, con le stesse funzioni della versione Mac.

1. Se non hai Python 3.10 o più recente: da **python.org → Downloads → Windows** scarica
   "Windows installer (64-bit)". Durante l'installazione **spunta "Add python.exe to PATH"**.
2. Estrai lo zip (tasto destro → "Estrai tutto...").
3. Apri la cartella `windows` e fai doppio clic su **`Installa Phase Aligner.bat`**.
   - Se compare "Windows ha protetto il PC": **Ulteriori informazioni → Esegui comunque**.
     Succede perché lo script non è firmato.
4. Si apre una finestra blu/nera e l'installazione procede da sola (serve internet; la prima
   volta 1–3 minuti). Alla fine trovi **Phase Aligner** sul Desktop e nel menu Start.

Cosa viene installato, tutto nel tuo utente e senza diritti di amministratore:
- `%LOCALAPPDATA%\PhaseAligner\`: programma, ambiente Python isolato e log (`log.txt`)
- i collegamenti "Phase Aligner" sul Desktop e nel menu Start

**Aggiornare:** estrai la nuova versione e riesegui l'installer.
**Disinstallare:** `Disinstalla Phase Aligner.bat`. I WAV esportati non vengono toccati.

**App autonoma (senza Python sul PC di destinazione):** su un PC con Python fai doppio clic su
`windows\build_standalone.bat`. Crea la cartella `dist\Phase Aligner\` con
`Phase Aligner.exe`: copia tutta la cartella sul PC dove ti serve.

---

## 8. Riga di comando (facoltativa)

L'installer con Python (sezioni 6 e 7) crea anche il comando. Su Mac:
```bash
~/Library/Application\ Support/PhaseAligner/bin/phase-align --help
```
Su Windows (Prompt dei comandi):
```
"%LOCALAPPDATA%\PhaseAligner\bin\phase-align.cmd" --help
```
Esempi:
```bash
phase-align CARTELLA --list
phase-align CARTELLA -r Snare_Top -m drums --stereo-link -x Click
phase-align CARTELLA -r Guitar_DI -m guitar-bass --spectral-phase
phase-align CARTELLA -r Snare_Top --pick Room_L=2 --lag Kick_Out=1.2ms
phase-align CARTELLA -r Snare_Top --share-report
phase-align CARTELLA --kit                                  # batteria intera
phase-align CARTELLA --kit --show-groups                    # gruppi proposti (e quali confermare)
phase-align CARTELLA --kit --anchor kick+snare --group "Track 09=Ambienti"
phase-align CARTELLA --kit --keep-ambience
phase-align CARTELLA --preset layering                      # DI + ampli
phase-align CARTELLA --preset layering --amps-only
```
L'output va in `CARTELLA/aligned_output/`. Tutte le opzioni sono nel `README.md`.

---

## 9. Problemi comuni

| Problema | Cosa fare |
|---|---|
| "sample rate diverso" | riesporta tutte le tracce con lo stesso sample rate |
| ritardi enormi (decine di ms o più) su alcune tracce | probabilmente quei file non partono dallo stesso punto e non hanno il timestamp BWF: riesportali dallo stesso inizio |
| Uno shift enorme (decine di ms) su un close mic | probabilmente ha agganciato il bleed: scegli un picco alternativo, alza il gate anti-bleed o cambia Reference |
| "STIMA SCARTATA" su Kick Sub / tracce molto basse | è normale: lascia com'è, oppure inserisci un lag manuale |
| "picchi periodici" su chitarra/basso | scegli il picco con il ritardo plausibile (pochi ms) e verifica con A/B |
| Gli overhead si "spostano" di lato | attiva Stereo link (o controlla che i nomi abbiano L/R) |
| Avviso clipping | attiva "scrivilo in float 32", oppure abbassa la traccia nella DAW prima di esportare |
| L'app non si apre | guarda il log e mandamelo. App pronta: Mac `~/Library/Logs/PhaseAligner.log`, Windows `%LOCALAPPDATA%\PhaseAligner\log.txt`. Installer con Python: Mac `~/Library/Application Support/PhaseAligner/log.txt`, Windows `%LOCALAPPDATA%\PhaseAligner\log.txt` |
| Mac: "è danneggiata e non può essere aperta" | nel Terminale: `xattr -dr com.apple.quarantine "/Applications/Phase Aligner.app"`, poi riapri |
| Windows: "Python non trovato" anche dopo averlo installato | reinstalla Python spuntando "Add python.exe to PATH", poi riesegui l'installer |
| La pagina non risponde | chiudi la scheda e riapri l'app dall'icona |
