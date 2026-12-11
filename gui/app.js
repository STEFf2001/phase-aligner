/* Phase Aligner - interfaccia (JavaScript puro, nessuna libreria esterna). */
"use strict";

const TOKEN = window.PA_TOKEN;
const $ = (s) => document.querySelector(s);
const S = {
  tracks: [], pairs: [], profiles: {}, reference: null,
  per: {},            // per-traccia: {polarity, exclude, pick, manual_lag}
  result: null, busy: false,
  kitInfo: {}, groupChoices: [], refManual: false,
};
const WF = () => $("#workflow").value;

// gruppi scelti o confermati dall'utente, ricordati per nome del file (stessa batteria, canzone dopo)
const MEM_KEY = "pa_kit_groups";
const Mem = {
  load() { try { return JSON.parse(localStorage.getItem(MEM_KEY) || "{}"); } catch (e) { return {}; } },
  set(name, group) {
    const m = this.load();
    if (group && group !== "auto") m[name] = group; else delete m[name];
    try { localStorage.setItem(MEM_KEY, JSON.stringify(m)); } catch (e) {}
  },
};

// ------------------------------------------------------------------ API
async function api(path, opts = {}) {
  const headers = Object.assign({ "X-Token": TOKEN }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const ct = res.headers.get("Content-Type") || "";
  if (!res.ok) {
    let msg = res.statusText;
    if (ct.includes("json")) { try { msg = (await res.json()).error || msg; } catch (e) {} }
    throw new Error(msg);
  }
  if (opts.raw) return res;
  return ct.includes("json") ? res.json() : res.text();
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify(body || {}) });

function toast(msg, error = false, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = error ? "error" : "";
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtSigned = (v, d = 3) => (v >= 0 ? "+" : "") + Number(v).toFixed(d);

// ------------------------------------------------------------------ stato file
async function refreshState() {
  const st = await api("/api/state");
  S.tracks = st.tracks; S.pairs = st.pairs; S.profiles = st.profiles; S.timeline = st.timeline;
  if (!$("#export-dest").value) $("#export-dest").value = st.default_export;
  const names = S.tracks.map((t) => t.name);
  if (!names.includes(S.reference)) S.reference = guessReference(names);
  const mem = Mem.load();
  for (const n of names) if (!S.per[n]) {
    S.per[n] = { polarity: "auto", exclude: false, pick: 1, manual_lag: "", group: mem[n] || "auto", remembered: !!mem[n] };
  }
  for (const n of Object.keys(S.per)) if (!names.includes(n)) delete S.per[n];
  const c = $("#consistency");
  c.textContent = st.consistency_error || "";
  c.classList.toggle("hidden", !st.consistency_error);
  if (WF() === "kit") await refreshGroups(); else renderTracks();
}

// Kit mode: gruppi proposti dal server (dall'audio, il nome e' solo un indizio; la scelta utente vince)
async function refreshGroups() {
  const groups = {};
  for (const [n, p] of Object.entries(S.per)) if (p.group && p.group !== "auto") groups[n] = p.group;
  try {
    const r = await post("/api/groups", { groups });
    S.kitInfo = r.groups; S.groupChoices = r.choices;
  } catch (e) { toast(e.message, true); }
  renderTracks();
}

function applyWorkflow() {
  const wf = WF();
  document.body.classList.toggle("kit", wf === "kit");
  document.querySelectorAll(".wf").forEach((el) => el.classList.toggle("hidden", !el.classList.contains("wf-" + wf)));
  if (wf === "kit") { $("#mode").value = "drums"; applyProfileDefaults(); refreshGroups(); }
  else if (wf === "layering") {
    $("#mode").value = "guitar-bass"; applyProfileDefaults();
    $("#peak_select").value = "corr"; $("#spectral_phase").checked = true;
    const di = S.tracks.map((t) => t.name).find((n) => /(^|[^a-z])(di|d\.i\.?|direct|dry)([^a-z]|$)/i.test(n.replace(/_/g, " ")));
    if (di && !S.refManual) S.reference = di;
    renderTracks();
  } else renderTracks();
}

// proposta del server -> voce del menu Gruppo (per confermarla con un clic)
function choiceFor(ki) {
  if (!ki) return "auto";
  const c = S.groupChoices;
  switch (ki.category) {
    case "kick": return { in: "Kick In", out: "Kick Out", sub: "Kick Sub" }[ki.role] || "Kick";
    case "snare": return { top: "Rullante sopra", bottom: "Rullante sotto" }[ki.role] || "Rullante";
    case "ambience": return "Ambienti";
    case "cymbal": return "Piatti";
    case "excluded": return "Escludi";
    case "tom": return c.includes(ki.group) ? ki.group : (/floor/i.test(ki.group) ? "Floor" : "Tom 1");
    default: return "Altro";
  }
}
const needsConfirm = (n) => WF() === "kit" && S.per[n] && S.per[n].group === "auto"
  && S.kitInfo[n] && S.kitInfo[n].needs_confirm;
const unconfirmed = () => S.tracks.map((t) => t.name).filter(needsConfirm);

function setGroup(name, group) {
  const p = S.per[name];
  p.group = group; p.remembered = false;
  Mem.set(name, group);
}

function groupNote(name) {
  const p = S.per[name], ki = S.kitInfo[name];
  if (p.group !== "auto") return p.remembered ? "ricordato dall'ultima volta" : "scelto da te";
  if (!ki) return "";
  const pct = Math.round(ki.confidence * 100) + "%";
  if (ki.needs_confirm && ki.reason) return `${ki.reason} · ${pct}`;
  let t = { "audio+nome": `dall'audio, il nome concorda · ${pct}`, audio: `dall'audio · ${pct}`,
            nome: `solo dal nome · ${pct}` }[ki.source] || ki.source;
  return t;
}

// etichetta leggibile della proposta (un piatto senza nome riconoscibile = "Piatti")
function proposalLabel(name) {
  const ki = S.kitInfo[name];
  if (!ki) return "";
  const stem = name.replace(/\.[^.]+$/, "");
  if (ki.category === "cymbal" && ki.group === stem) return "Piatti";
  if (ki.category === "other" && ki.group === stem) return "Altro";
  if (ki.category === "kick" || ki.category === "snare") return choiceFor(ki);
  return ki.group;
}

function updateAnalyzeButton() {
  const todo = unconfirmed();
  $("#btn-analyze").disabled = S.tracks.length < 2 || S.busy || todo.length > 0;
  const info = $("#confirm-info");
  info.classList.toggle("hidden", !todo.length);
  $("#btn-confirm-all").classList.toggle("hidden", !todo.length);
  if (todo.length) {
    info.textContent = `${todo.length === 1 ? "Una traccia da confermare" : todo.length + " tracce da confermare"}`
      + ` (evidenziate): ascoltale con ▶ e scegli il gruppo, oppure conferma la proposta. `
      + `Analizza si sblocca quando sono tutte confermate.`;
    if (!S.busy) $("#analyze-status").textContent = "";
  }
}

// ascolto in solo di un file caricato (prima dell'analisi)
const Solo = {
  el: null, name: null,
  toggle(name) {
    if (!this.el) {
      this.el = new Audio();
      this.el.onended = () => { this.name = null; this.paint(); };
    }
    if (this.name === name) { this.stop(); return; }
    Player.stop();
    this.el.src = `/api/track?name=${encodeURIComponent(name)}&t=${encodeURIComponent(TOKEN)}`;
    this.name = name;
    this.el.play().catch((e) => { this.name = null; this.paint(); toast("Audio: " + e.message, true); });
    this.paint();
  },
  stop() {
    if (this.el) this.el.pause();
    this.name = null; this.paint();
  },
  paint() {
    document.querySelectorAll("button.solo").forEach((b) => {
      const on = b.dataset.name === this.name;
      b.textContent = on ? "■" : "▶";
      b.classList.toggle("active", on);
    });
  },
};

function guessReference(names) {
  const prefs = [/snare.?top/i, /kick.?in/i, /\bdi\b|_di|di_|direct/i, /snare/i, /kick/i];
  for (const re of prefs) { const n = names.find((x) => re.test(x)); if (n) return n; }
  return names[0] || null;
}

function posCell(t) {
  const tot = (S.timeline && S.timeline.duration_s) || t.end_s || t.duration_s || 1;
  const pc = (x) => (100 * x / tot).toFixed(2) + "%";
  const a = t.audio_s;
  const bar = `<div class="tl"><div class="tl-file" style="left:${pc(t.start_s)};width:${pc(t.end_s - t.start_s)}"></div>` +
    (a ? `<div class="tl-audio" style="left:${pc(a[0])};width:${pc(Math.max(a[1] - a[0], tot / 400))}"></div>` : "") + `</div>`;
  const txt = a ? `audio ${a[0].toFixed(1)}–${a[1].toFixed(1)} s` : "silenzio";
  return bar + `<div class="muted">${t.start_s.toFixed(1)}–${t.end_s.toFixed(1)} s · ${txt}${t.bwf ? " · BWF" : ""}</div>`;
}

function renderTracks() {
  const tb = $("#tracks-table tbody");
  tb.innerHTML = "";
  const has = S.tracks.length > 0;
  $("#tracks-table").classList.toggle("hidden", !has);
  $("#btn-clear").classList.toggle("hidden", !has);
  const resTracks = S.result ? Object.fromEntries(S.result.report.tracks.map((t) => [t.name, t])) : {};
  for (const t of S.tracks) {
    const p = S.per[t.name];
    const kitMode = WF() === "kit";
    const isRef = !kitMode && t.name === S.reference;
    const ki = S.kitInfo[t.name];
    const tr = document.createElement("tr");
    const det = resTracks[t.name] && resTracks[t.name].detected ? resTracks[t.name].detected[0] : null;
    let pickOpts = `<option value="1">#1 (principale)</option>`;
    if (det && det.alternatives && det.alternatives.length) {
      pickOpts = det.alternatives.map((a) =>
        `<option value="${a.rank}" title="corr ${fmtSigned(a.corr_if_applied, 2)}">#${a.rank} · ${a.lag_ms.toFixed(3)} ms${a.note ? " · " + esc(a.note) : ""}</option>`).join("");
    }
    tr.innerHTML = `
      <td class="nokit"><input type="radio" name="ref" ${isRef ? "checked" : ""} ${kitMode ? "disabled title='Kit mode: Reference automatici per gruppo'" : ""}></td>
      <td class="fname"><button class="ghost small solo" title="Ascolta solo questa traccia"></button> <b>${esc(t.name)}</b></td>
      <td class="muted small">${esc(t.format)}</td>
      <td class="small">${posCell(t)}</td>
      <td class="kitcol"><select class="grp">
            <option value="auto">${ki ? "proposta: " + esc(proposalLabel(t.name)) : "auto"}</option>
            ${S.groupChoices.map((g) => `<option value="${esc(g)}">${esc(g)}</option>`).join("")}
          </select>
          <div class="muted small gnote" title="${ki ? esc(ki.detail) : ""}">${esc(groupNote(t.name))}</div>
          ${needsConfirm(t.name) ? `<button class="small confirm">Conferma «${esc(proposalLabel(t.name))}»</button>` : ""}</td>
      <td><select class="pol" ${isRef ? "disabled" : ""}>
            <option value="auto">auto</option><option value="0">0° (mai invertire)</option><option value="180">180° (inverti)</option>
          </select></td>
      <td class="nokit"><select class="pick" ${isRef || !det ? "disabled" : ""}>${pickOpts}</select></td>
      <td class="nokit"><input type="text" class="lag" placeholder="es. 3.1ms" ${isRef ? "disabled" : ""} value="${esc(p.manual_lag)}"></td>
      <td><input type="checkbox" class="exc" ${isRef ? "disabled" : ""} ${p.exclude ? "checked" : ""}></td>
      <td><button class="ghost small rm" title="Rimuovi">✕</button></td>`;
    tr.querySelector(".pol").value = p.polarity;
    tr.querySelector(".pick").value = String(p.pick || 1);
    tr.querySelector(".grp").value = p.group || "auto";
    tr.classList.toggle("unsure", needsConfirm(t.name));
    tr.querySelector(".grp").onchange = (e) => { setGroup(t.name, e.target.value); refreshGroups(); };
    const cf = tr.querySelector(".confirm");
    if (cf) cf.onclick = () => { setGroup(t.name, choiceFor(ki)); refreshGroups(); };
    const so = tr.querySelector(".solo");
    so.dataset.name = t.name;
    so.onclick = () => Solo.toggle(t.name);
    tr.querySelector("input[name=ref]").onchange = () => { S.reference = t.name; S.refManual = true; renderTracks(); };
    tr.querySelector(".pol").onchange = (e) => { p.polarity = e.target.value; };
    tr.querySelector(".pick").onchange = (e) => { p.pick = Number(e.target.value); p.manual_lag = ""; analyze(); };
    tr.querySelector(".lag").onchange = (e) => { p.manual_lag = e.target.value.trim(); };
    tr.querySelector(".exc").onchange = (e) => { p.exclude = e.target.checked; };
    tr.querySelector(".rm").onclick = async () => {
      if (Solo.name === t.name) Solo.stop();
      await post("/api/remove", { name: t.name }); await refreshState();
    };
    tb.appendChild(tr);
  }
  $("#timeline-info").textContent = S.timeline && S.timeline.notes.length
    ? "Timeline: " + S.timeline.notes.join(" · ") : "";
  $("#pairs-info").textContent = WF() === "kit" ? "" : S.pairs.length
    ? "Coppie L/R riconosciute (attive con Stereo link): " + S.pairs.map((p) => p.join(" + ")).join(", ")
    : "";
  Solo.paint();
  updateAnalyzeButton();
}

// ------------------------------------------------------------------ upload (drag & drop)
async function uploadFiles(files) {
  const list = Array.from(files).filter((f) => /\.wave?$/i.test(f.name));
  const skipped = files.length - list.length;
  if (!list.length) { toast("Nessun file .wav tra quelli trascinati", true); return; }
  const st = $("#upload-status");
  let i = 0;
  for (const f of list) {
    i++;
    st.innerHTML = `<span class="spinner"></span>Caricamento ${i}/${list.length}: ${esc(f.name)}`;
    try {
      await api(`/api/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
    } catch (e) { toast(e.message, true, 6000); }
  }
  st.textContent = `${list.length} file caricati` + (skipped ? ` (${skipped} ignorati: non WAV)` : "");
  S.result = null;
  hideResults();
  await refreshState();
}

function setupDrop() {
  const dz = $("#dropzone");
  let depth = 0;
  window.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; document.body.classList.add("dragging"); });
  window.addEventListener("dragleave", (e) => { e.preventDefault(); if (--depth <= 0) { depth = 0; document.body.classList.remove("dragging"); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault(); depth = 0; document.body.classList.remove("dragging");
    if (e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });
  dz.addEventListener("click", (e) => { if (e.target === dz || e.target.classList.contains("dz-big")) $("#file-input").click(); });
  $("#file-input").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
}

// ------------------------------------------------------------------ impostazioni / analisi
function applyProfileDefaults() {
  const p = S.profiles[$("#mode").value];
  if (!p) return;
  $("#lag_min_ms").value = p.lag_min_ms;
  $("#lag_max_ms").value = p.lag_max_ms;
  $("#threshold_db").placeholder = `${p.gate_db} (profilo)`;
  $("#spectral_lo").placeholder = `${p.spectral_f_lo} (profilo)`;
  $("#spectral_hi").placeholder = `${p.spectral_f_hi} (profilo)`;
}

function buildConfig() {
  const v = (id) => $("#" + id).value;
  const ch = (id) => $("#" + id).checked;
  const tracks = {};
  const wf = WF();
  for (const [n, p] of Object.entries(S.per)) {
    if (wf !== "kit" && n === S.reference) continue;
    tracks[n] = { polarity: p.polarity, exclude: p.exclude, pick: p.pick, manual_lag: p.manual_lag, group: p.group };
  }
  // layering: Reference automatico (DI o ampli piu' forte) salvo scelta esplicita
  const ref = wf === "kit" ? "" : (wf === "layering" && !S.refManual ? "" : S.reference);
  return {
    workflow: wf, anchor: v("anchor"), keep_ambience: ch("keep_ambience"), link_groups: ch("link_groups"),
    amps_only: ch("amps_only"), spectral_max_sections: v("spectral_max_sections"), max_smear_ms: v("max_smear_ms"),
    reference: ref, mode: v("mode"), lag_min_ms: v("lag_min_ms"), lag_max_ms: v("lag_max_ms"),
    stereo_link: ch("stereo_link"), link_strategy: v("link_strategy"), spectral_phase: ch("spectral_phase"),
    peak_select: v("peak_select"), polarity: v("polarity"), threshold_db: v("threshold_db"),
    spectral_lo: v("spectral_lo"), spectral_hi: v("spectral_hi"),
    whole_file: ch("whole_file"), force_low_confidence: ch("force_low_confidence"), tracks,
  };
}

async function analyze() {
  if (S.busy || (!S.reference && WF() !== "kit")) return;
  if (unconfirmed().length) { updateAnalyzeButton(); return; }
  Solo.stop();
  S.busy = true;
  $("#btn-analyze").disabled = true;
  $("#analyze-status").innerHTML = `<span class="spinner"></span>Analisi in corso…`;
  Player.stop();
  try {
    const r = await post("/api/analyze", buildConfig());
    S.result = r;
    $("#analyze-status").textContent = `Analisi completata in ${r.elapsed_s} s`;
    renderResults();
    renderTracks();
    await Player.setSources();
  } catch (e) {
    $("#analyze-status").textContent = "";
    toast(e.message, true, 8000);
  } finally {
    S.busy = false;
    updateAnalyzeButton();
  }
}

function hideResults() {
  ["#results-card", "#export-card", "#player"].forEach((s) => $(s).classList.add("hidden"));
  Player.stop(); Player.clear();
}

// ------------------------------------------------------------------ risultati
function corrCell(before, after) {
  const d = after - before;
  const cls = d > 0.02 ? "pos" : (d < -0.02 ? "neg" : "");
  return `<td class="num">${fmtSigned(before)}</td><td class="num ${cls}">${fmtSigned(after)}</td>`;
}

function renderKit(k) {
  const lowSet = new Set(["31.5", "63", "125", "250"]);
  const oct = Object.entries(k.octave_gain_db).map(([o, g]) =>
    `<span class="${lowSet.has(o) ? "low" : ""} ${g >= 0.05 ? "pos" : (g < -0.05 ? "neg" : "")}">${o} Hz ${fmtSigned(g, 1)} dB</span>`).join("");
  const ok = k.success.low_octaves_ok && !k.success.worse_tracks.length;
  const anc = { snare: "rullante", kick: "kick", "kick+snare": "media kick + rullante" }[k.anchor];
  let h = `<div class="kit-box"><h4>Kit mode · ${ok ? '<span class="ok-badge">criterio raggiunto</span>' : '<span class="ko-badge">criterio non raggiunto</span>'}</h4>
    <div class="small">Ancoraggio: <b>${anc}</b> · ambienti ${k.ambience === "keep" ? "fermi (si allineano i close mic)" : "allineati all'ancoraggio"}
    · collegamento gruppi: ${k.link_groups ? "sì" : "no"}</div>
    <div class="small" style="margin-top:6px">Somma dell'intero kit, guadagno per ottava (dopo − prima; in evidenza le basse):</div>
    <div class="octaves">${oct}</div>
    <div class="small">Ottave sotto 500 Hz senza perdite (tolleranza 0,25 dB): <b>${k.success.low_octaves_ok ? "sì" : "no"}</b> ·
      tracce con correlazione peggiorata: <b>${k.success.worse_tracks.length ? esc(k.success.worse_tracks.join(", ")) : "nessuna"}</b></div></div>`;
  h += `<div class="kit-box"><h4>Gruppi</h4><table class="summary-table"><thead><tr><th>Gruppo</th><th>Reference</th><th>Tracce</th><th>Collegamento</th><th></th></tr></thead><tbody>`;
  for (const g of k.groups) {
    const link = g.category === "ambience" ? "" :
      (g.link_reason === "collegato" ? `${fmtSigned(-g.link_lag_ms)} ms${g.link_inverted ? " · 180°" : ""} (corr ${fmtSigned(g.link_corr_before, 2)} → ${fmtSigned(g.link_corr_after, 2)})` : esc(g.link_reason || ""));
    h += `<tr><td><b>${esc(g.label)}</b></td><td>${esc(g.reference || "—")}</td><td class="small">${g.tracks.map(esc).join(", ")}</td>
      <td class="small">${link}</td><td><button class="ghost small gl" data-g="${esc(g.label)}">Ascolta il gruppo</button></td></tr>`;
  }
  h += `</tbody></table></div><div class="kit-box"><h4>Passi (protezione sulle basse)</h4>`;
  k.steps.forEach((st, i) => {
    const d = st.octave_delta_db || {};
    const dl = ["63", "125", "250"].filter((o) => o in d).map((o) => `${o} Hz ${fmtSigned(d[o], 1)}`).join(" · ");
    h += `<div class="small ${st.applied ? "" : "step-off"}">${i + 1}. <b>${esc(st.title)}</b>: ${esc(st.reason)}${dl ? ` <span class="muted">[${dl} dB]</span>` : ""}</div>`;
  });
  h += `</div>`;
  $("#kit-summary").innerHTML = h;
  document.querySelectorAll("#kit-summary .gl").forEach((b) => b.onclick = () => { $("#pl-source").value = "group:" + b.dataset.g; Player.load(); });
}

function renderResults() {
  const rep = S.result.report;
  const kitMode = !!rep.kit;
  $("#preset-note").textContent = S.result.preset_note ? "Preset: " + S.result.preset_note : "";
  if (kitMode) renderKit(rep.kit); else $("#kit-summary").innerHTML = "";
  $("#results-card").classList.remove("hidden");
  $("#export-card").classList.remove("hidden");
  $("#player").classList.remove("hidden");
  let h = `<table class="summary-table"><thead><tr><th>Traccia</th><th>Ruolo</th><th class="num">Ritardo (ms)</th>
    <th class="num">Shift (campioni)</th><th class="num">Distanza (cm)</th><th>Polarità</th><th>Picco</th>
    <th class="num">Corr. prima</th><th class="num">Corr. dopo</th></tr></thead><tbody>`;
  for (const t of rep.tracks) {
    if (t.role === "excluded") { h += `<tr class="muted"><td>${esc(t.name)}</td><td>escluso</td><td colspan="7"></td></tr>`; continue; }
    if (t.role === "reference" && !kitMode) {
      h += `<tr><td><b>${esc(t.name)}</b></td><td><span class="badge">REFERENCE</span></td><td class="num">0</td><td class="num">0</td><td class="num">0</td><td>0°</td><td></td><td class="num">+1.000</td><td class="num">+1.000</td></tr>`;
      continue;
    }
    const badges = [];
    if (t.group) badges.push(`<span class="badge">${kitMode ? esc(t.group) : "link " + esc(t.group)}</span>`);
    if (kitMode && t.role === "reference") badges.push(`<span class="badge">fermo</span>`);
    if (t.polarity_source === "invariata") badges.push(`<span class="badge inv">invariata</span>`);
    if (t.spectral_phase && t.spectral_phase.applied) badges.push(`<span class="badge ap" title="${esc(t.spectral_phase.label)}">all-pass</span>`);
    const sel = t.peak_selection === "auto" ? "#1" : (t.peak_selection === "manuale" ? `<span class="badge man">manuale</span>` : esc(t.peak_selection));
    h += `<tr><td><b>${esc(t.name)}</b> ${badges.join("")}</td><td>${kitMode ? (t.compared_to ? "vs " + esc(t.compared_to) : "") : "target"}</td>
      <td class="num">${t.compensated_lag_ms.toFixed(3)}</td><td class="num">${fmtSigned(t.applied_shift_samples, 2)}</td>
      <td class="num">${t.compensated_lag_cm.toFixed(1)}</td>
      <td>${t.polarity_deg === 180 ? '<span class="badge inv">180°</span>' : "0°"}${t.polarity_source === "forzata" ? " *" : ""}</td>
      <td>${sel}</td>${corrCell(t.corr_before, t.corr_after)}</tr>`;
  }
  h += `</tbody></table>
    <div class="muted small">Ritardo = quanto il Target arrivava in ritardo sul Reference · Shift = spostamento applicato
    (negativo = anticipato) · Corr. = Phase Correlation Score con ${kitMode ? "il riferimento della traccia (Reference del gruppo, overhead o ancoraggio)" : "il Reference"} (+1 in fase, 0 scorrelato, −1 in controfase).</div>`;
  $("#summary").innerHTML = h;
  $("#session-warnings").innerHTML = (rep.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
  $("#report-text").textContent = S.result.text;

  const box = $("#track-views");
  box.innerHTML = "";
  for (const t of rep.tracks) {
    const v = S.result.views[t.name];
    if (!v) continue;
    const div = document.createElement("div");
    div.className = "tv";
    const sp = t.spectral_phase;
    const spTxt = sp ? (sp.applied ? ` · all-pass: ${esc(sp.label)} (corr ${fmtSigned(sp.corr_before)} → ${fmtSigned(sp.corr_after)})`
                                  : ` · all-pass non applicato`) : "";
    div.innerHTML = `
      <div class="tv-head">
        <div><span class="tv-name">${esc(t.name)}</span>
          <span class="muted small"> shift ${fmtSigned(t.applied_shift_samples, 2)} campioni · ${t.compensated_lag_ms.toFixed(3)} ms · ${t.polarity_deg}°${spTxt}</span></div>
        <button class="ghost small listen">Ascolta con ${v.compare_to ? esc(v.compare_to) : "il Reference"}</button>
      </div>
      ${(t.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}
      <div class="tv-grid">
        <div><canvas class="zoom"></canvas>
          <div class="legend"><span><span class="sw" style="background:#1d2330"></span>${v.compare_to ? esc(v.compare_to) : "Reference"}</span>
            <label><input type="checkbox" class="sh-b" checked><span class="sw" style="background:#d1495b"></span>prima</label>
            <label><input type="checkbox" class="sh-a" checked><span class="sw" style="background:#2b7bba"></span>dopo</label>
            <span>attacco più forte, ogni traccia normalizzata</span></div></div>
        <div><canvas class="curve"></canvas>
          <div class="legend">Correlazione GCC-PHAT sul ritardo (ms).${kitMode ? "" : " Clicca un picco per usarlo."}</div>
          <div class="peaks"></div></div>
      </div>`;
    box.appendChild(div);
    const zc = div.querySelector("canvas.zoom");
    const draw = () => drawZoom(zc, v.zoom, div.querySelector(".sh-b").checked, div.querySelector(".sh-a").checked);
    div.querySelector(".sh-b").onchange = draw;
    div.querySelector(".sh-a").onchange = draw;
    draw();
    const cc = div.querySelector("canvas.curve");
    drawCurves(cc, v.curves);
    if (!kitMode) cc.onclick = (e) => pickFromCanvas(e, cc, t.name, v.curves);
    const pk = div.querySelector(".peaks");
    const c0 = v.curves[0];
    if (c0) {
      for (const a of c0.alternatives) {
        const b = document.createElement("button");
        b.className = a.rank === c0.chosen_rank ? "chosen" : "";
        b.title = `forza ${a.strength.toFixed(2)} · polarità ${a.polarity_deg}° · offset ${fmtSigned(a.offset_from_main_ms)} ms`;
        b.textContent = `#${a.rank}  ${a.lag_ms.toFixed(3)} ms  corr ${fmtSigned(a.corr_if_applied, 2)}` + (a.note ? `  (${a.note})` : "");
        if (kitMode) b.disabled = true; else b.onclick = () => choosePeak(t.name, a.rank);
        pk.appendChild(b);
      }
      if (c0.periodicity_ms) {
        const s = document.createElement("span");
        s.className = "badge"; s.textContent = `periodo ${c0.periodicity_ms.toFixed(2)} ms`;
        pk.appendChild(s);
      }
    }
    div.querySelector(".listen").onclick = () => { $("#pl-source").value = "pair:" + t.name; Player.load(); };
  }
}

function choosePeak(name, rank) {
  S.per[name].pick = rank;
  S.per[name].manual_lag = "";
  analyze();
}

// ------------------------------------------------------------------ disegno
function prepCanvas(c) {
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth, h = c.clientHeight;
  c.width = w * dpr; c.height = h * dpr;
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  return { g, w, h };
}

function axes(g, w, h, x0, x1, unit) {
  g.strokeStyle = "#e3e6eb"; g.lineWidth = 1;
  g.beginPath(); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke();
  g.fillStyle = "#8a93a3"; g.font = "10px -apple-system, sans-serif";
  const n = 5;
  for (let i = 0; i <= n; i++) {
    const x = (i / n) * (w - 1);
    const val = x0 + (i / n) * (x1 - x0);
    g.fillText(val.toFixed(1) + (i === n ? " " + unit : ""), Math.min(x + 2, w - 46), h - 4);
  }
}

function drawLine(g, ys, w, h, color, width, alpha = 1) {
  g.globalAlpha = alpha; g.strokeStyle = color; g.lineWidth = width;
  g.beginPath();
  const n = ys.length;
  for (let i = 0; i < n; i++) {
    const x = (i / (n - 1)) * (w - 1);
    const y = h / 2 - ys[i] * (h / 2 - 12);
    i ? g.lineTo(x, y) : g.moveTo(x, y);
  }
  g.stroke(); g.globalAlpha = 1;
}

function drawZoom(c, z, showB, showA) {
  const { g, w, h } = prepCanvas(c);
  const t1 = z.t0_ms + z.dt_ms * (z.ref.length - 1);
  axes(g, w, h, z.t0_ms, t1, "ms");
  if (showB) drawLine(g, z.before, w, h, "#d1495b", 1, 0.7);
  drawLine(g, z.ref, w, h, "#1d2330", 1.1);
  if (showA) drawLine(g, z.after, w, h, "#2b7bba", 1.3, 0.9);
}

const CURVE_COLORS = ["#2b7bba", "#e07b39", "#2f9e6e", "#8e5cc2"];
function curveX(ms, c, w) { const a = c.ms[0], b = c.ms[c.ms.length - 1]; return ((ms - a) / (b - a)) * (w - 1); }

function drawCurves(cv, curves) {
  const { g, w, h } = prepCanvas(cv);
  if (!curves.length || !curves[0].ms.length) return;
  const c0 = curves[0];
  axes(g, w, h, c0.ms[0], c0.ms[c0.ms.length - 1], "ms");
  curves.forEach((c, k) => drawLine(g, c.v, w, h, CURVE_COLORS[k % 4], 1, 0.85));
  curves.forEach((c, k) => {
    for (const a of c.alternatives) {
      const x = curveX(a.lag_ms, c, w);
      let j = 0, best = 1e9;
      c.ms.forEach((m, i) => { const d = Math.abs(m - a.lag_ms); if (d < best) { best = d; j = i; } });
      const y = h / 2 - c.v[j] * (h / 2 - 12);
      const chosen = a.rank === c.chosen_rank;
      g.fillStyle = chosen ? "#1f5f92" : "#9aa3b2";
      g.beginPath(); g.arc(x, y, chosen ? 5 : 3.5, 0, Math.PI * 2); g.fill();
      g.fillStyle = "#1d2330"; g.font = "10px -apple-system, sans-serif";
      g.fillText("#" + a.rank, x + 5, y - 4);
    }
  });
  if (curves.length > 1) {
    g.font = "10px -apple-system, sans-serif";
    curves.forEach((c, k) => { g.fillStyle = CURVE_COLORS[k % 4]; g.fillText(c.label, w - 120, 14 + 12 * k); });
  }
}

function pickFromCanvas(e, cv, name, curves) {
  const r = cv.getBoundingClientRect();
  const x = e.clientX - r.left, w = cv.clientWidth;
  let best = null;
  for (const c of curves) for (const a of c.alternatives) {
    const d = Math.abs(curveX(a.lag_ms, c, w) - x);
    if (d < 10 && (!best || d < best.d)) best = { d, rank: a.rank };
  }
  if (best) choosePeak(name, best.rank);
}

// ------------------------------------------------------------------ player A/B
const Player = {
  ctx: null, bufA: null, bufB: null, srcA: null, srcB: null, gA: null, gB: null,
  playing: false, startAt: 0, offset: 0, useB: true, raf: null, key: null,

  clear() { this.bufA = this.bufB = null; this.key = null; },

  async setSources() {
    const sel = $("#pl-source");
    const prev = sel.value;
    const views = S.result.views;
    sel.innerHTML = `<option value="sum">Somma di tutte le tracce${S.result.report.kit ? " (kit completo)" : ""}</option>` +
      (S.result.kit_groups || []).map((g) => `<option value="group:${esc(g.label)}">Solo gruppo ${esc(g.label)}</option>`).join("") +
      S.result.report.tracks.filter((t) => views[t.name])
        .map((t) => `<option value="pair:${esc(t.name)}">${views[t.name].compare_to ? esc(t.name) + " + " + esc(views[t.name].compare_to) : "Reference + " + esc(t.name)}</option>`).join("");
    if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    this.clear();
    await this.load();
  },

  async load() {
    const v = $("#pl-source").value || "sum";
    const wasPlaying = this.playing;
    this.stop();
    if (!this.ctx) this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const q = v === "sum" ? "kind=sum" : (v.startsWith("group:") ? `kind=group&group=${encodeURIComponent(v.slice(6))}`
                                                                  : `kind=pair&track=${encodeURIComponent(v.slice(5))}`);
    $("#pl-status").innerHTML = `<span class="spinner"></span>Preparazione audio…`;
    try {
      const [a, b] = await Promise.all(["before", "after"].map(async (st) => {
        const res = await api(`/api/audio?${q}&state=${st}`, { raw: true });
        return this.ctx.decodeAudioData(await res.arrayBuffer());
      }));
      this.bufA = a; this.bufB = b; this.key = v; this.offset = 0;
      $("#pl-status").textContent = "A = prima · B = dopo · stesso guadagno su entrambi (tasti A / B, spazio)";
      this.updateUI();
      if (wasPlaying) this.play();
    } catch (e) { $("#pl-status").textContent = ""; toast("Audio: " + e.message, true); }
  },

  duration() { return this.bufA ? this.bufA.duration : 0; },
  position() {
    if (!this.playing) return this.offset;
    const d = this.duration();
    const p = this.ctx.currentTime - this.startAt;
    return $("#pl-loop").checked ? p % d : Math.min(p, d);
  },

  play() {
    if (!this.bufA) return;
    Solo.stop();
    if (this.ctx.state === "suspended") this.ctx.resume();
    const mk = (buf, gain) => {
      const s = this.ctx.createBufferSource();
      s.buffer = buf; s.loop = $("#pl-loop").checked;
      const g = this.ctx.createGain(); g.gain.value = gain;
      s.connect(g).connect(this.ctx.destination);
      return [s, g];
    };
    [this.srcA, this.gA] = mk(this.bufA, this.useB ? 0 : 1);
    [this.srcB, this.gB] = mk(this.bufB, this.useB ? 1 : 0);
    const when = this.ctx.currentTime + 0.03;
    const off = this.offset % this.duration();
    this.srcA.start(when, off); this.srcB.start(when, off);
    this.startAt = when - off;
    this.playing = true;
    this.srcB.onended = () => { if (this.playing && !$("#pl-loop").checked) { this.stop(); this.offset = 0; this.updateUI(); } };
    const tick = () => { this.updateUI(); if (this.playing) this.raf = requestAnimationFrame(tick); };
    tick();
  },

  stop() {
    if (!this.playing) return;
    this.offset = this.position();
    for (const s of [this.srcA, this.srcB]) { try { s.onended = null; s.stop(); } catch (e) {} }
    this.playing = false;
    cancelAnimationFrame(this.raf);
    this.updateUI();
  },

  toggle() { this.playing ? this.stop() : this.play(); },

  setB(useB) {
    this.useB = useB;
    if (this.playing) {
      const t = this.ctx.currentTime;
      this.gA.gain.setTargetAtTime(useB ? 0 : 1, t, 0.004);
      this.gB.gain.setTargetAtTime(useB ? 1 : 0, t, 0.004);
    }
    this.updateUI();
  },

  seek(frac) {
    const was = this.playing;
    this.stop();
    this.offset = frac * this.duration();
    if (was) this.play(); else this.updateUI();
  },

  updateUI() {
    $("#pl-play").textContent = this.playing ? "■" : "▶";
    $("#pl-a").classList.toggle("active", !this.useB);
    $("#pl-b").classList.toggle("active", this.useB);
    const d = this.duration(), p = this.position();
    if (d) $("#pl-seek").value = Math.round((p / d) * 1000);
    const m = Math.floor(p / 60), s = (p % 60).toFixed(1).padStart(4, "0");
    $("#pl-time").textContent = `${m}:${s}`;
  },
};

function setupPlayer() {
  $("#pl-play").onclick = () => Player.toggle();
  $("#pl-a").onclick = () => Player.setB(false);
  $("#pl-b").onclick = () => Player.setB(true);
  $("#pl-source").onchange = () => Player.load();
  $("#pl-seek").oninput = (e) => Player.seek(Number(e.target.value) / 1000);
  $("#pl-loop").onchange = () => { if (Player.playing) { Player.stop(); Player.play(); } };
  window.addEventListener("keydown", (e) => {
    const tag = (e.target.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag) || $("#player").classList.contains("hidden")) return;
    if (e.code === "Space") { e.preventDefault(); Player.toggle(); }
    else if (e.key === "a" || e.key === "A") Player.setB(false);
    else if (e.key === "b" || e.key === "B") Player.setB(true);
  });
}

// ------------------------------------------------------------------ export e report
async function doExport() {
  const btn = $("#btn-export");
  btn.disabled = true;
  $("#export-result").innerHTML = `<span class="spinner"></span>Esportazione…`;
  try {
    const r = await post("/api/export", { dest: $("#export-dest").value, float_on_clip: $("#float_on_clip").checked,
                                          notes: $("#notes").value });
    $("#export-result").innerHTML = `
      <div class="warn" style="background:#e8f4ee;border-color:#bfe3cf;color:#1d5c40">
        Esportati ${r.files.length} file in <b>${esc(r.path)}</b></div>
      ${(r.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}
      <div class="row-right" style="justify-content:flex-start">
        <button class="ghost small" id="btn-open">Apri cartella</button>
        <button class="ghost small" id="btn-zip">Scarica tutto (zip)</button></div>
      <div class="muted small">${r.files.map(esc).join(" · ")}</div>`;
    $("#btn-open").onclick = () => post("/api/open", { path: r.path }).catch((e) => toast(e.message, true));
    $("#btn-zip").onclick = () => download("/api/download/export.zip");
  } catch (e) { $("#export-result").textContent = ""; toast(e.message, true, 8000); }
  finally { btn.disabled = false; }
}

async function download(path) {
  try {
    const res = await api(path, { raw: true });
    const cd = res.headers.get("Content-Disposition") || "";
    const name = (cd.match(/filename="([^"]+)"/) || [])[1] || "download.zip";
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  } catch (e) { toast(e.message, true); }
}

// ------------------------------------------------------------------ guida (mini markdown)
const LIST_RE = /^(\s*)([-*]|\d+\.)\s+/;

// Liste annidate: l'indentazione decide il livello; le righe a capo (rientrate o no,
// purche' non vuote) continuano la voce corrente.
function parseList(lines, i, inline) {
  const m0 = lines[i].match(LIST_RE);
  const indent = m0[1].length, ordered = /\d/.test(m0[2]);
  let html = ordered ? "<ol>" : "<ul>";
  while (i < lines.length) {
    const m = lines[i].match(LIST_RE);
    if (!m || m[1].length < indent) break;
    if (m[1].length > indent) { const r = parseList(lines, i, inline); html = html.replace(/<\/li>$/, r.html + "</li>"); i = r.next; continue; }
    if (/\d/.test(m[2]) !== ordered) break;
    let text = lines[i].slice(m[0].length); i++;
    while (i < lines.length && lines[i].trim() && !LIST_RE.test(lines[i]) && !/^(#|```|\||---)/.test(lines[i].trim()))
      text += " " + lines[i++].trim();
    html += `<li>${inline(text)}</li>`;
    // una riga vuota seguita da un'altra voce allo stesso livello non chiude la lista
    if (i + 1 < lines.length && !lines[i]?.trim()) {
      const n = lines[i + 1].match(LIST_RE);
      if (n && n[1].length >= indent && (n[1].length > indent || /\d/.test(n[2]) === ordered)) i++;
    }
  }
  return { html: html + (ordered ? "</ol>" : "</ul>"), next: i };
}

function md(src) {
  const lines = src.replace(/\r/g, "").split("\n");
  let out = "", i = 0;
  const inline = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*]+)\*/g, "$1<i>$2</i>");
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) {
      let code = ""; i++;
      while (i < lines.length && !/^```/.test(lines[i])) code += lines[i++] + "\n";
      out += `<pre><code>${esc(code)}</code></pre>`; i++; continue;
    }
    const hm = l.match(/^(#{1,4})\s+(.*)/);
    if (hm) { out += `<h${hm[1].length}>${inline(hm[2])}</h${hm[1].length}>`; i++; continue; }
    if (/^\|/.test(l)) {
      const rows = [];
      while (i < lines.length && /^\|/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      out += "<table><thead><tr>" + cells(rows[0]).map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
      for (const r of rows.slice(2)) out += "<tr>" + cells(r).map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
      out += "</tbody></table>"; continue;
    }
    if (LIST_RE.test(l)) { const r = parseList(lines, i, inline); out += r.html; i = r.next; continue; }
    if (/^---+$/.test(l.trim())) { out += "<hr>"; i++; continue; }
    if (!l.trim()) { i++; continue; }
    let para = l; i++;
    while (i < lines.length && lines[i].trim() && !/^(#|```|\|)/.test(lines[i]) && !LIST_RE.test(lines[i])) para += " " + lines[i++];
    out += `<p>${inline(para)}</p>`;
  }
  return out;
}

async function openGuide() {
  try {
    $("#modal-content").innerHTML = md(await api("/api/guide"));
    $("#modal").classList.remove("hidden");
  } catch (e) { toast(e.message, true); }
}

// ------------------------------------------------------------------ avvio
async function init() {
  setupDrop();
  setupPlayer();
  $("#btn-analyze").onclick = analyze;
  $("#btn-confirm-all").onclick = () => {
    for (const n of unconfirmed()) setGroup(n, choiceFor(S.kitInfo[n]));
    refreshGroups();
  };
  $("#btn-export").onclick = doExport;
  $("#btn-report").onclick = () => download("/api/download/report.zip?notes=" + encodeURIComponent($("#notes").value));
  $("#btn-clear").onclick = async () => { await post("/api/clear"); S.result = null; hideResults(); await refreshState(); };
  $("#btn-guide").onclick = openGuide;
  $("#modal-close").onclick = () => $("#modal").classList.add("hidden");
  $("#modal").onclick = (e) => { if (e.target.id === "modal") $("#modal").classList.add("hidden"); };
  $("#btn-quit").onclick = async () => {
    Player.stop();
    try { await post("/api/quit"); } catch (e) {}
    document.body.innerHTML = `<div style="padding:60px;text-align:center;font:16px -apple-system,sans-serif">
      Phase Aligner è stato chiuso. Puoi chiudere questa finestra.</div>`;
  };
  $("#mode").onchange = applyProfileDefaults;
  $("#workflow").onchange = () => { S.result = null; hideResults(); applyWorkflow(); };
  await refreshState();
  applyProfileDefaults();
  setInterval(() => post("/api/heartbeat").catch(() => {}), 30000);
  window.addEventListener("resize", () => { if (S.result) renderResults(); });
}

init().catch((e) => toast("Errore di avvio: " + e.message, true, 10000));
