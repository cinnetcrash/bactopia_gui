"use strict";
/* Bactopia UI front end: plain JavaScript, state kept in localStorage. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const base = (p) => String(p || "").split("/").pop();

const RT_LABEL = {
  "paired-end": "Illumina paired-end", "single-end": "Illumina single-end", "ont": "Nanopore",
  "hybrid": "Hybrid (short reads first)", "short_polish": "Hybrid (long reads first)", "assembly": "Existing assembly",
};
const RT_SHORT = {
  "paired-end": "Illumina<br>paired", "single-end": "Illumina<br>single", "ont": "Nanopore",
  "hybrid": "Hybrid", "short_polish": "Hybrid", "assembly": "Assembly",
};
const STATE_LABEL = { running: "Running", done: "Finished", failed: "Failed", stopped: "Stopped", interrupted: "Interrupted" };
const STATE_PILL = { running: "busy", done: "ok", failed: "bad", stopped: "warn", interrupted: "warn" };

const store = {
  load() { try { return JSON.parse(localStorage.getItem("bactopia-ui-v2") || "{}"); } catch { return {}; } },
  save() { localStorage.setItem("bactopia-ui-v2", JSON.stringify(S)); },
};
const S = Object.assign({ samples: [], accessions: "", title: "", autoTitle: true, settings: {}, tools: {} }, store.load());
let SYS = null, DBS = [], TOOLS = [], RUNS = [], VIEW = "new", CURRENT = null;

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Server error (${r.status})`);
  return data;
}
function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "show" + (bad ? " bad" : "");
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.className = ""), bad ? 6000 : 2600);
}
function fmtSize(n) {
  if (n == null) return "";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}
const fmtDate = (ts) => ts ? new Date(ts * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "";
function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h ? `${h} h ${m} min` : m ? `${m} min` : `${sec} s`;
}

/* ------------------------------------------------------------ navigation */
function show(view, jobId = null) {
  VIEW = view; CURRENT = view === "run" ? jobId : null;
  $$(".view").forEach((v) => (v.hidden = v.id !== `view-${view}`));
  $("#btn-settings").setAttribute("aria-current", view === "settings");
  renderRunList();
  window.scrollTo(0, 0);
  clearTimeout(LIVE.timer);
  if (view === "new") { refreshNew(); $("#c-title").focus(); }
  if (view === "settings") { loadDatabases(); renderMachine(); }
  if (view === "run") openRun(jobId);
  history.replaceState(null, "", view === "run" ? `#run=${jobId}` : view === "settings" ? "#settings" : "#");
}
$("#btn-new").addEventListener("click", () => show("new"));
$("#btn-settings").addEventListener("click", () => show("settings"));
$("#run-list").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) show("run", b.dataset.id); });

async function loadRuns() {
  try { RUNS = await api("/api/jobs?kind=run"); } catch { return; }
  renderRunList();
  clearTimeout(loadRuns.t);
  if (RUNS.some((r) => r.status === "running")) loadRuns.t = setTimeout(loadRuns, 5000);
}
function renderRunList() {
  $("#run-list-empty").hidden = RUNS.length > 0;
  $("#run-list").innerHTML = RUNS.map((r) => `<li><button data-id="${esc(r.id)}" aria-current="${r.id === CURRENT}" title="${esc(r.title)}">
    <span class="dot ${esc(r.status)}"></span><span class="nm">${esc(r.title)}</span><small>${STATE_LABEL[r.status]} · ${fmtDate(r.created)}</small></button></li>`).join("");
}
const accList = () => (S.accessions || "").split(/\s+/).map((x) => x.trim()).filter(Boolean);

/* ------------------------------------------------------------ file browser */
const BR = { mode: "files", selected: new Set(), data: null, resolve: null };
function browse(mode, title, okLabel, start) {
  BR.mode = mode; BR.selected = new Set();
  $("#br-title").textContent = title; $("#br-ok").textContent = okLabel;
  $(".br-filehead").hidden = mode !== "files";
  $("#dlg-browse").showModal();
  brLoad(start || "");
  return new Promise((res) => (BR.resolve = res));
}
async function brLoad(path) {
  try {
    BR.data = await api(`/api/browse?path=${encodeURIComponent(path)}`);
  } catch (e) { toast(e.message, true); return; }
  const d = BR.data;
  $("#br-input").value = d.path;
  $("#br-up").disabled = !d.parent;
  $("#br-dirs").innerHTML = d.dirs.map((x) => `<li><button type="button" data-path="${esc(x.path)}" title="${esc(x.name)}">${esc(x.name)}</button></li>`).join("")
    || `<li class="hint" style="padding:10px">No subfolders</li>`;
  const files = BR.mode === "dir" ? [] : d.files;
  $("#br-files").innerHTML = files.length ? files.map((f) => {
    const plain = f.kind === "plain" && BR.mode === "files";
    return `<li class="${plain ? "plain" : ""}"><label><input type="${BR.mode === "files" ? "checkbox" : "radio"}" name="brf" value="${esc(f.path)}" ${plain ? "disabled" : ""} ${BR.selected.has(f.path) ? "checked" : ""}><span title="${esc(f.name)}">${esc(f.name)}</span><em>${plain ? "not gzip" : fmtSize(f.size)}</em></label></li>`;
  }).join("") : `<li class="none">${BR.mode === "dir" ? "Use the button below to choose this folder." : "No FASTQ/FASTA files in this folder. Open a folder on the left."}</li>`;
  $("#br-all").checked = false;
  brCount();
}
function brCount() {
  const c = $("#br-count");
  if (BR.mode === "files") c.textContent = BR.selected.size ? `${BR.selected.size} file(s) selected` : "No file selected";
  else if (BR.mode === "dir") c.textContent = BR.data ? `Folder to use: ${BR.data.path}` : "";
  else c.textContent = BR.selected.size ? [...BR.selected][0] : (BR.data ? `Folder: ${BR.data.path}` : "");
}
$("#br-dirs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) brLoad(b.dataset.path); });
$("#br-up").addEventListener("click", () => BR.data?.parent && brLoad(BR.data.parent));
$("#br-home").addEventListener("click", () => brLoad(SYS.home));
$("#br-go").addEventListener("click", () => brLoad($("#br-input").value));
$("#br-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); brLoad(e.target.value); } });
$("#br-files").addEventListener("change", (e) => {
  if (BR.mode !== "files") BR.selected.clear();
  if (e.target.checked) BR.selected.add(e.target.value); else BR.selected.delete(e.target.value);
  brCount();
});
$("#br-all").addEventListener("change", (e) => {
  $$("#br-files input:not(:disabled)").forEach((i) => { i.checked = e.target.checked; if (i.checked) BR.selected.add(i.value); else BR.selected.delete(i.value); });
  brCount();
});
$("#br-ok").addEventListener("click", () => {
  let out;
  if (BR.mode === "files") out = [...BR.selected];
  else if (BR.mode === "dir") out = BR.data.path;
  else out = BR.selected.size ? [...BR.selected][0] : BR.data.path;
  if (BR.mode === "files" && !out.length) { toast("Tick at least one file first", true); return; }
  $("#dlg-browse").close(); BR.resolve?.(out); BR.resolve = null;
});
$("#dlg-browse").addEventListener("close", () => { BR.resolve?.(null); BR.resolve = null; });

/* ------------------------------------------------------------ new analysis: samples */
function sampleFiles(s) { return ["r1", "r2", "se", "ont", "assembly"].map((k) => s[k]).filter(Boolean); }
function renderSamples() {
  $("#sample-list").innerHTML = S.samples.map((s, i) => `
    <div class="slide" data-rt="${esc(s.runtype)}" data-i="${i}">
      <div class="stain">${RT_SHORT[s.runtype] || esc(s.runtype)}</div>
      <input class="name" type="text" value="${esc(s.sample)}" aria-label="Sample name" spellcheck="false">
      <select aria-label="Read type">${allowedTypes(s).map((rt) => `<option value="${rt}" ${rt === s.runtype ? "selected" : ""}>${RT_LABEL[rt]}</option>`).join("")}</select>
      <div class="files">${sampleFiles(s).map((f) => `<div title="${esc(f)}">${esc(base(f))}</div>`).join("")}${(s.notes || []).map((n) => `<div class="note">${esc(n)}</div>`).join("")}</div>
      <button class="rm" title="Remove sample from the list" aria-label="Remove sample from the list">×</button>
    </div>`).join("");
  $("#sample-empty").hidden = S.samples.length > 0;
  $("#btn-clear-samples").hidden = S.samples.length === 0;
  suggestTitle(); store.save(); refreshNew();
}
function suggestTitle() {
  if (!S.autoTitle) return;
  const names = S.samples.map((s) => s.sample).concat(accList());
  S.title = names.length ? names[0] + (names.length > 1 ? ` and ${names.length - 1} more` : "") : "";
  $("#c-title").value = S.title;
}
function allowedTypes(s) {
  const pe = s.r1 && s.r2, single = s.se || s.ont || s._single;
  if (s.assembly && !pe && !single) return ["assembly"];
  if (pe && single) return ["hybrid", "short_polish", "paired-end"];
  if (pe) return ["paired-end"];
  return ["single-end", "ont"];
}
function setType(s, rt) {
  const single = s.se || s.ont || s._single || "";
  s.se = ""; s.ont = ""; s._single = "";
  if (rt === "single-end") s.se = single;
  else if (rt === "paired-end") s._single = single;
  else if (rt !== "assembly") s.ont = single;
  s.runtype = rt;
}
$("#sample-list").addEventListener("change", (e) => {
  const row = e.target.closest(".slide"); if (!row) return;
  const s = S.samples[+row.dataset.i];
  if (e.target.matches("select")) setType(s, e.target.value);
  if (e.target.matches("input.name")) s.sample = e.target.value.trim().replace(/[^A-Za-z0-9._-]+/g, "_");
  renderSamples();
});
$("#sample-list").addEventListener("click", (e) => {
  if (!e.target.matches(".rm")) return;
  S.samples.splice(+e.target.closest(".slide").dataset.i, 1); renderSamples();
});
$("#btn-add-files").addEventListener("click", async () => {
  const files = await browse("files", "Choose files", "Add selected");
  if (!files) return;
  const existing = S.samples.flatMap((s) => sampleFiles(s).concat(s._single || []));
  try {
    const res = await api("/api/samples/group", { files: [...new Set([...existing, ...files])] });
    const key = (s) => sampleFiles(s).concat(s._single || []).sort().join("|");
    const old = Object.fromEntries(S.samples.map((s) => [key(s), s]));
    S.samples = res.samples.map((s) => old[key(s)] || s);
    const sk = $("#skipped");
    sk.hidden = !res.skipped.length;
    sk.innerHTML = res.skipped.length ? `<b>${res.skipped.length} file(s) were not added</b><ul>${res.skipped.map((x) => `<li><code>${esc(base(x.path))}</code>: ${esc(x.reason)}</li>`).join("")}</ul>` : "";
    renderSamples();
  } catch (e) { toast(e.message, true); }
});
$("#btn-clear-samples").addEventListener("click", () => { S.samples = []; $("#skipped").hidden = true; renderSamples(); });
$("#btn-toggle-acc").addEventListener("click", () => { $("#acc-box").hidden = !$("#acc-box").hidden; if (!$("#acc-box").hidden) $("#acc-text").focus(); });
$("#acc-text").addEventListener("input", (e) => { S.accessions = e.target.value; suggestTitle(); store.save(); refreshNew(); });
$("#c-title").addEventListener("input", (e) => { S.title = e.target.value; S.autoTitle = !e.target.value.trim(); store.save(); refreshNew(); });

/* ------------------------------------------------------------ new analysis: options, preview, start */
const OPT_FIELDS = { "s-species": "species", "s-gsize": "genome_size", "s-extra": "extra" };
function initOptions() {
  const d = S.settings; d.annotation ??= "prokka";
  for (const [id, key] of Object.entries(OPT_FIELDS)) {
    const el = $("#" + id); el.value = d[key] ?? "";
    el.addEventListener("input", () => { d[key] = el.value; store.save(); });
  }
  $("#s-merlin").checked = !!d.ask_merlin;
  $("#s-merlin").addEventListener("change", (e) => { d.ask_merlin = e.target.checked; store.save(); });
  $$("#s-annotation input").forEach((r) => { r.checked = r.value === d.annotation; r.addEventListener("change", () => { d.annotation = r.value; store.save(); }); });
  $("#acc-text").value = S.accessions || ""; if (S.accessions) $("#acc-box").hidden = false;
  $("#c-title").value = S.title || "";
}
$("#btn-options").addEventListener("click", async () => { await loadTools(); $("#dlg-options").showModal(); });
$("#dlg-options").addEventListener("close", refreshNew);
function syncAnnotation() {
  for (const id of ["bakta-light", "bakta-full"]) {
    const db = DBS.find((x) => x.id === id); if (!db) continue;
    const ok = db.state === "installed";
    const radio = $(`#s-annotation input[value="${id}"]`);
    radio.disabled = !ok;
    $(`#s-annotation small[data-db="${id}"]`).textContent = ok ? "Database installed." : `Install it first under Settings > Databases (${db.size_hint}).`;
    if (!ok && radio.checked) { $(`#s-annotation input[value="prokka"]`).checked = true; S.settings.annotation = "prokka"; store.save(); }
  }
}
async function loadTools() {
  try { TOOLS = await api("/api/tools"); if (!DBS.length) await loadDatabases(); } catch (e) { toast(e.message, true); return; }
  // drop selections that are no longer possible (database removed)
  const ok = new Set(TOOLS.flatMap((c) => c.tools.filter((t) => t.db_ready).map((t) => t.name)));
  for (const n of Object.keys(S.tools)) if (!ok.has(n)) delete S.tools[n];
  syncAnnotation(); renderTools();
}
function renderTools() {
  const q = $("#tool-filter").value.trim().toLowerCase();
  $("#tool-list").innerHTML = TOOLS.map((c) => {
    const items = c.tools.filter((t) => !q || t.name.includes(q) || t.description.toLowerCase().includes(q) || c.category.toLowerCase().includes(q));
    if (!items.length) return "";
    return `<h4>${esc(c.category)}</h4><div class="grid">${items.map((t) => {
      const on = t.name in S.tools, off = !t.db_ready;
      const req = [off ? `Needs database: ${t.requires_db.join(" or ")}` : "", t.needs ? `Needs extra parameter: ${t.needs}` : "", t.multi_sample ? "Needs at least 3 samples" : ""].filter(Boolean);
      return `<div class="tool ${off ? "off" : ""}"><label class="check"><input type="checkbox" data-tool="${esc(t.name)}" ${on ? "checked" : ""} ${off ? "disabled" : ""}>
        <span><b>${esc(t.name)}</b><small>${esc(t.description)}</small>${req.map((r) => `<small class="req">${esc(r)}</small>`).join("")}</span></label>
        ${on ? `<input type="text" data-extra="${esc(t.name)}" value="${esc(S.tools[t.name] || "")}" placeholder="${esc(t.needs || "extra parameters (optional)")}" spellcheck="false" aria-label="${esc(t.name)} extra parameters">` : ""}</div>`;
    }).join("")}</div>`;
  }).join("") || `<p class="hint">No tool matches the search.</p>`;
}
$("#tool-filter").addEventListener("input", renderTools);
$("#tool-list").addEventListener("change", (e) => {
  if (e.target.dataset.tool) { if (e.target.checked) S.tools[e.target.dataset.tool] = ""; else delete S.tools[e.target.dataset.tool]; renderTools(); }
  if (e.target.dataset.extra) S.tools[e.target.dataset.extra] = e.target.value;
  store.save();
});

const ANNOT = { prokka: "Prokka", "bakta-light": "Bakta light", "bakta-full": "Bakta full" };
function optionSummary(st, tools) {
  const parts = [ANNOT[st.annotation] || "Prokka"];
  if (st.species) parts.push(st.species);
  if (st.ask_merlin) parts.push("species-specific typing");
  if (tools.length) parts.push(tools.length <= 3 ? tools.join(", ") : `${tools.length} extra analyses`);
  return parts.join(", ");
}
function payload() {
  return { samples: S.samples.map(({ notes, _single, ...s }) => s), accessions: accList(),
    settings: { ...S.settings, title: S.title },
    tools: Object.entries(S.tools).map(([name, extra]) => ({ name, extra })) };
}
let previewSeq = 0;
async function refreshNew() {
  if (VIEW !== "new") return;
  const tools = Object.keys(S.tools);
  $("#opt-summary").textContent = optionSummary(S.settings, tools);
  $("#btn-options").classList.toggle("on", tools.length > 0 || S.settings.annotation !== "prokka" || !!S.settings.species);
  const n = S.samples.length + accList().length;
  const errBox = $("#run-errors"), prev = $("#cmd-preview"), btn = $("#btn-start");
  $("#new-foot").textContent = SYS ? `Results are written to a folder named after the analysis, under ${SYS.results_root}/` : "";
  if (!n) { errBox.hidden = true; prev.hidden = true; btn.disabled = true; return; }
  let errors = [], steps = [];
  const seq = ++previewSeq;
  if (!S.title.trim()) errors.push("Give the analysis a name");
  else {
    try { const p = await api("/api/runs/preview", payload()); errors = p.errors; steps = p.steps; }
    catch (e) { errors = e.message.split("\n"); }
  }
  if (seq !== previewSeq) return;
  if (SYS && !SYS.versions.bactopia) errors.push("Bactopia installation not found");
  if (SYS && SYS.settings.profile === "docker" && !SYS.docker_ok) errors.push("Docker is not running or access is denied");
  if (RUNS.some((r) => r.status === "running")) errors.push("Another analysis is running; you can start a new one when it finishes");
  errBox.hidden = !errors.length;
  errBox.innerHTML = errors.length ? `<b>Before starting</b><ul>${errors.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  prev.hidden = !steps.length;
  $("#run-steps").innerHTML = steps.map((s) => `<li><b>${esc(s.name)}</b><code>${esc(s.cmd)}</code></li>`).join("");
  btn.disabled = errors.length > 0;
}
$("#btn-start").addEventListener("click", async () => {
  $("#btn-start").disabled = true;
  try {
    const job = await api("/api/runs", payload());
    S.samples = []; S.accessions = ""; S.title = ""; S.autoTitle = true; S.tools = {}; store.save();
    $("#acc-text").value = ""; $("#c-title").value = ""; $("#acc-box").hidden = true; renderSamples();
    await loadRuns(); show("run", job.id);
  } catch (e) { toast(e.message.split("\n")[0], true); refreshNew(); }
});

/* ------------------------------------------------------------ one analysis (thread) */
const LIVE = { timer: null, offset: 0, id: null, shownReport: null };
function openRun(id) {
  LIVE.id = id; LIVE.offset = 0; LIVE.shownReport = null;
  $("#live-log").textContent = ""; $("#msg-result").hidden = true; $("#msg-result").innerHTML = "";
  $("#run-title").textContent = ""; $("#msg-request").innerHTML = ""; $("#live-steps").innerHTML = "";
  pollLive();
}
function requestHTML(job) {
  const m = job.meta, st = m.settings || {};
  const rows = (m.samples || []).map((s) => `<li><span class="tag" data-rt="${esc(s.runtype)}">${esc((RT_LABEL[s.runtype] || s.runtype).split(" (")[0])}</span><span>${esc(s.sample)}</span></li>`)
    .concat((m.accessions || []).map((a) => `<li><span class="tag">Accession</span><span>${esc(a)}</span></li>`));
  return `<b>Analyse ${rows.length} sample(s)</b><ul class="req-samples">${rows.join("")}</ul>
    <p class="req-opts">${esc(optionSummary(st, m.tools || []))} · ${esc(st.cpus)} cores, ${esc(st.mem_gb)} GB · ${esc(st.profile)}</p>`;
}
async function pollLive() {
  clearTimeout(LIVE.timer);
  const id = LIVE.id; if (!id || VIEW !== "run") return;
  let job;
  try {
    const [j, chunk] = await Promise.all([api(`/api/jobs/${id}`), api(`/api/jobs/${id}/log?offset=${LIVE.offset}`)]);
    if (id !== LIVE.id) return;
    job = j; appendLog($("#live-log"), chunk.text); LIVE.offset = chunk.offset;
  } catch (e) { toast("Analysis not found", true); show("new"); return; }
  const running = job.status === "running";
  $("#run-title").textContent = job.title; document.title = `${job.title} · Bactopia`;
  if (!$("#msg-request").innerHTML) $("#msg-request").innerHTML = requestHTML(job);
  const pill = $("#live-state"); pill.textContent = STATE_LABEL[job.status]; pill.className = `pill ${STATE_PILL[job.status]}`;
  $("#live-info").textContent = `Started ${fmtDate(job.created)} · elapsed ${fmtDur((job.finished || Date.now() / 1000) - job.created)}`;
  $("#btn-stop").hidden = !running;
  $("#logbox").open = running || job.status === "failed" || $("#logbox").open;
  $("#live-steps").innerHTML = job.steps.map((s, i) => {
    const n = i + 1; let st = "wait", extra = "";
    if (job.failed_steps.includes(n)) st = "failed";
    else if (n < job.current_step || job.status === "done") st = "done";
    else if (n === job.current_step) st = running ? "running" : "failed";
    if (st === "running" && job.progress?.submitted) extra = `${job.progress.submitted} tasks · ${esc(job.progress.latest)}`;
    if (st === "failed" && s.optional) extra = "failed, skipped";
    return `<li data-s="${st}"><span class="dot"></span><span>${esc(s.name)}</span><span class="extra">${esc(extra)}</span></li>`;
  }).join("");
  if (!running) renderResult(job);
  const known = RUNS.find((r) => r.id === id);
  if (!known || known.status !== job.status || known.title !== job.title) loadRuns();
  if (running) LIVE.timer = setTimeout(pollLive, 2500);
}
function renderResult(job) {
  const r = job.reports || {}, id = esc(job.id), box = $("#msg-result");
  const stamp = `${job.status}:${r.html}:${r.pdf}:${r.qc ? JSON.stringify(r.qc.counts) : ""}:${r.bactry ? r.bactry.created + r.bactry.url : ""}`;
  if (LIVE.shownReport === stamp) return;
  LIVE.shownReport = stamp; box.hidden = false;
  const head = { done: "Analysis finished", failed: "Analysis stopped with an error", stopped: "Analysis stopped", interrupted: "Analysis was interrupted" }[job.status];
  const note = job.status === "done"
    ? (job.failed_steps.length ? "Some extra steps failed; see the log for details." : "")
    : "See the log for details. Output of the completed steps is still on disk.";
  const btns = [];
  if (r.html) btns.push(`<a class="btn primary" href="/api/runs/${id}/report.html" target="_blank" rel="noopener">Open report in a new tab</a>`, `<a class="btn" href="/api/runs/${id}/report.html?download=1">Download HTML</a>`);
  if (r.pdf) btns.push(`<a class="btn" href="/api/runs/${id}/report.pdf?download=1">Download PDF</a>`);
  btns.push(`<button class="btn" data-bactry="${id}" title="Collect FASTA + GFF3 per genome and a sample table for Bactry">Explore genomes <span class="beta">beta</span></button>`,
    `<button class="btn" data-report="${id}">${r.html ? "Rebuild report" : "Build report"}</button>`,
    `<button class="btn" data-folder="${esc(job.meta.project_dir)}"><svg class="ic"><use href="#i-folder"/></svg> Open folder</button>`);
  const word = { PASS: "pass", WARN: "warn", FAIL: "fail", NOT_EVALUATED: "not evaluated" };
  const lights = r.qc && r.qc.samples.length ? `<div class="qcbox"><p class="hint">Assembly check against QualiBact thresholds</p><ul class="qclist">${r.qc.samples.map((q) =>
    `<li><span class="tl ${esc(q.light)}" role="img" aria-label="${esc(word[q.status] || q.status)}"><i></i><i></i><i></i></span><b>${esc(q.sample)}</b><span class="qcw ${esc(q.light)}">${esc(word[q.status] || q.status)}</span>${q.scheme ? `<small>${esc(q.species)}, ${esc(q.scheme)}</small>` : ""}</li>`).join("")}</ul></div>` : "";
  box.innerHTML = `<h3>${head}</h3>${note ? `<p class="hint">${esc(note)}</p>` : ""}${lights}
    <p class="pathline"><code>${esc(job.meta.project_dir)}</code></p><div class="resbar">${btns.join("")}</div>
    ${bactryHTML(r.bactry)}
    ${r.html ? `<iframe class="repframe" title="Report preview" src="/api/runs/${id}/report.html?t=${r.html}"></iframe>` : ""}`;
}
function bactryHTML(b) {
  if (!b) return "";
  const skipped = b.skipped.length ? `<p class="hint">Left out (${b.skipped.length}): ${b.skipped.map((s) => `${esc(s.sample)} (${esc(s.reason)})`).join("; ")}</p>` : "";
  const open = /^https?:\/\//.test(b.url)
    ? `<a class="btn primary" href="${esc(b.url)}" target="_blank" rel="noopener noreferrer">Open Bactry</a>`
    : `<span class="hint">No Bactry address is set (Settings > This computer).</span>`;
  return `<div class="bactrybox"><h4>Genomes for Bactry <span class="beta">beta</span></h4>
    <p>${esc(b.genomes)} genome(s): one FASTA and one GFF3 file each, and <code>samples.tsv</code> with MLST, assembly and AMRFinderPlus values.</p>
    <p class="pathline"><code>${esc(b.dir)}</code></p>${skipped}
    <div class="resbar"><button class="btn" data-folder="${esc(b.dir)}"><svg class="ic"><use href="#i-folder"/></svg> Open folder</button>${open}</div>
    <p class="hint">The files are prepared on this computer and nothing is uploaded. The folder layout may change when Bactry reads Bactopia output directly.</p></div>`;
}
$("#btn-stop").addEventListener("click", async () => {
  if (!confirm("Stop the running analysis? Output of the completed steps stays on disk.")) return;
  await api(`/api/jobs/${LIVE.id}/stop`, {}); toast("Analysis stopped"); pollLive();
});
$("#btn-rename").addEventListener("click", async () => {
  const t = prompt("New name for the analysis (the results folder keeps its name):", $("#run-title").textContent);
  if (!t || !t.trim()) return;
  try { await api(`/api/jobs/${LIVE.id}/rename`, { title: t }); await loadRuns(); pollLive(); } catch (e) { toast(e.message, true); }
});
document.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-report],[data-folder],[data-bactry]"); if (!t) return;
  if (t.dataset.bactry) {
    t.disabled = true; t.textContent = "Collecting genomes…";
    try { const b = await api(`/api/runs/${t.dataset.bactry}/bactry`, {}); toast(`${b.genomes} genome(s) ready for Bactry`); }
    catch (err) { toast(err.message, true); }
    LIVE.shownReport = null; pollLive();
  }
  if (t.dataset.report) {
    t.disabled = true; t.textContent = "Building report…";
    try { const r = await api(`/api/runs/${t.dataset.report}/report`, {}); toast(r.pdf ? "Report ready (HTML + PDF)" : "HTML report ready; the PDF could not be created", !r.pdf); }
    catch (err) { toast(err.message, true); }
    LIVE.shownReport = null; pollLive();
  }
  if (t.dataset.folder) api("/api/open-folder", { path: t.dataset.folder }).catch((err) => toast(err.message, true));
});

/* ------------------------------------------------------------ settings page */
$(".tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  $$(".tabs button").forEach((x) => x.setAttribute("aria-selected", x === b));
  $$(".tabpane").forEach((p) => (p.hidden = p.id !== `tab-${b.dataset.tab}`));
});
function renderMachine() {
  const m = SYS.settings;
  $("#m-results").textContent = SYS.results_root;
  $("#m-cpus").value = m.cpus; $("#m-cpus").max = SYS.cpus; $("#m-cpus-hint").textContent = `This computer has ${SYS.cpus} cores.`;
  $("#m-mem").value = m.mem_gb; $("#m-mem").max = SYS.mem_gb; $("#m-mem-hint").textContent = `This computer has ${SYS.mem_gb} GB of memory.`;
  $("#m-profile").value = m.profile; $("#m-bactry").value = m.bactry_url || "";
  const v = SYS.versions;
  $("#about").innerHTML = [["Bactopia UI", SYS.ui_version], ["Bactopia", v.bactopia || "not found"], ["Nextflow", v.nextflow || "not found"], ["Docker", SYS.docker_ok ? v.docker : "not running"],
    ["Bactopia environment", SYS.bactopia_env], ["Bactopia source", SYS.bactopia_share], ["Results folder", SYS.results_root], ["Database folder", SYS.db_root]]
    .map(([k, val]) => `<dt>${esc(k)}</dt><dd>${esc(val || "")}</dd>`).join("");
  loadQualibact();
}
function showQualibact(m) {
  $("#qb-info").textContent = m && m.downloaded
    ? `Thresholds for ${m.species_count} species, generated ${String(m.generated_at || "").slice(0, 10)}, downloaded ${m.downloaded}.`
    : "No threshold file found. Update to download it.";
}
async function loadQualibact() { try { showQualibact(await api("/api/qualibact")); } catch (e) { /* shown on update */ } }
async function updateQualibact(btn) {
  btn.disabled = true;
  try { showQualibact(await api("/api/qualibact/update", {})); toast("QualiBact thresholds updated"); } catch (e) { toast(e.message, true); }
  btn.disabled = false;
}
async function saveMachine(body) {
  try { SYS = await api("/api/settings", body); renderMachine(); renderSys(); toast("Saved"); } catch (e) { toast(e.message, true); renderMachine(); }
}
$("#m-cpus").addEventListener("change", (e) => saveMachine({ cpus: e.target.value }));
$("#m-mem").addEventListener("change", (e) => saveMachine({ mem_gb: e.target.value }));
$("#m-profile").addEventListener("change", (e) => saveMachine({ profile: e.target.value }));
$("#m-bactry").addEventListener("change", (e) => saveMachine({ bactry_url: e.target.value }));
$("#btn-results-root").addEventListener("click", async () => {
  const p = await browse("dir", "Choose the results folder", "Use this folder", SYS.results_root);
  if (p) saveMachine({ results_root: p });
});
function renderSys() {
  $("#ui-version").textContent = SYS.ui_version || "";
  const v = SYS.versions;
  $("#sys").innerHTML = `Bactopia ${esc(v.bactopia || "not found")} · Nextflow ${esc(v.nextflow || "?")}<br>
    <span class="${SYS.docker_ok ? "" : "bad"}">Docker ${SYS.docker_ok ? "ready" : "not running"}</span> · ${SYS.settings.cpus} cores, ${SYS.settings.mem_gb} GB`;
}

/* ------------------------------------------------------------ setup */
let SETUP = null, setupTimer = null;
async function loadSetup() {
  clearTimeout(setupTimer);
  try { SETUP = await api("/api/setup"); } catch (e) { return; }
  const box = $("#setup-box");
  box.hidden = SETUP.items.every((i) => i.ok) && !SETUP.job;
  $("#setup-items").innerHTML = SETUP.items.map((i) => `<li class="${i.ok ? "ok" : "miss"}">
    <b>${esc(i.name)}</b><span class="pill ${i.ok ? "ok" : "warn"}">${i.ok ? (i.manual ? "Ready" : "Installed") : (i.manual ? "Not ready" : "Missing")}</span>
    <small>${esc(i.ok ? i.detail : i.action)}</small></li>`).join("");
  $("#setup-install").hidden = SETUP.ready || !!SETUP.job;
  $("#setup-log").hidden = !(SETUP.job || SETUP.last_job);
  $("#setup-state").textContent = SETUP.job ? "Installing. Creating the Bactopia environment can take 10 to 30 minutes."
    : SETUP.last_status === "failed" && !SETUP.ready ? "The last install failed; the log shows why." : "";
  if (SETUP.job) setupTimer = setTimeout(loadSetup, 4000);
  else if (SETUP.ready && SYS && !SYS.versions.bactopia) { SYS = await api("/api/system"); renderSys(); loadTools(); }
}
$("#setup-install").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try { const job = await api("/api/setup/install", {}); await loadSetup(); openLog(job.id, "Setup"); }
  catch (err) { toast(err.message, true); }
  e.target.disabled = false;
});
$("#setup-log").addEventListener("click", () => openLog(SETUP.job || SETUP.last_job, "Setup"));

/* ------------------------------------------------------------ start */
(async function init() {
  try { SYS = await api("/api/system"); } catch (e) { toast("Cannot reach the server: " + e.message, true); return; }
  renderSys(); initOptions();
  await Promise.all([loadDatabases(), loadRuns(), loadSetup()]);
  renderSamples();
  const m = location.hash.match(/^#run=([\w-]+)$/);
  if (m && RUNS.some((r) => r.id === m[1])) show("run", m[1]);
  else if (location.hash === "#settings") show("settings");
  else show("new");
})();
/* ------------------------------------------------------------ databases */
const DB_STATE = {
  installed: ["Installed", "ok"], missing: ["Not installed", ""], installing: ["Installing", "busy"],
  partial: ["Incomplete", "warn"], "broken-link": ["Broken link", "bad"],
};
async function loadDatabases() {
  try {
    const d = await api("/api/databases");
    DBS = d.databases;
    $("#db-root").textContent = d.db_root;
    const used = d.disk.total - d.disk.free;
    $("#disk-bar").style.width = `${Math.round((used / d.disk.total) * 100)}%`;
    $("#disk-text").textContent = `${fmtSize(d.disk.free)} free of ${fmtSize(d.disk.total)}`;
    renderDatabases(); syncAnnotation();
    clearTimeout(loadDatabases.t);
    if (DBS.some((x) => x.state === "installing") && VIEW === "settings") loadDatabases.t = setTimeout(loadDatabases, 4000);
  } catch (e) { toast(e.message, true); }
}
function renderDatabases() {
  $("#db-list").innerHTML = DBS.map((d) => {
    const [label, cls] = DB_STATE[d.state] || [d.state, ""];
    const acts = [];
    if (d.state === "installing") acts.push(`<button class="btn small" data-act="log">Show log</button>`);
    if (d.kind === "managed" && d.state === "missing") acts.push(`<button class="btn small primary" data-act="install">Install</button>`);
    if (d.kind === "managed" && d.state === "partial") acts.push(`<button class="btn small primary" data-act="retry">Retry install</button>`);
    if (d.kind !== "cache" && !d.linked && d.state !== "installing") acts.push(`<button class="btn small" data-act="link">Use existing copy</button>`);
    if (d.linked) acts.push(`<button class="btn small" data-act="unlink">Remove link</button>`);
    if (d.deletable && d.state !== "installing") acts.push(`<button class="btn small danger" data-act="delete">Delete</button>`);
    return `<article class="db" data-id="${esc(d.id)}" data-state="${esc(d.state)}">
      <div><h3>${esc(d.name)} <span class="pill ${cls}">${label}${d.linked && d.state === "installed" ? " (external)" : ""}</span></h3>
      <p class="what">${esc(d.what)}</p></div>
      <div class="acts">${acts.join("")}</div>
      <div class="meta"><span>Used by: <b>${esc(d.used_by)}</b></span>
        <span>${d.size != null ? `${fmtSize(d.size)} on disk` : esc(d.size_hint)}</span>
        ${d.path && d.state !== "missing" ? `<code>${esc(d.path)}</code>` : ""}</div>
    </article>`;
  }).join("");
}
$("#db-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const d = DBS.find((x) => x.id === b.closest(".db").dataset.id);
  try {
    if (b.dataset.act === "install" || b.dataset.act === "retry") { b.disabled = true; const j = await api(`/api/databases/${d.id}/install`, { retry: b.dataset.act === "retry" }); toast(`${d.name} install started`); await loadDatabases(); openLog(j.id, `${d.name} install`); }
    if (b.dataset.act === "log") openLog(d.job_id, `${d.name} install`);
    if (b.dataset.act === "unlink") { await api(`/api/databases/${d.id}/unlink`, {}); toast("Link removed; the files were not touched"); loadDatabases(); }
    if (b.dataset.act === "link") {
      const p = await browse("path", `${d.name}: use existing copy`, "Use this");
      if (p) { await api(`/api/databases/${d.id}/link`, { path: p }); toast(`${d.name} linked`); loadDatabases(); }
    }
    if (b.dataset.act === "delete") openDelete(d);
  } catch (err) { toast(err.message, true); b.disabled = false; }
});
$("#btn-db-root").addEventListener("click", async () => {
  const p = await browse("dir", "Choose the database folder", "Use this folder", $("#db-root").textContent);
  if (!p) return;
  try { await api("/api/databases/root", { path: p }); toast("Database folder changed"); loadDatabases(); } catch (e) { toast(e.message, true); }
});

let DEL = null;
function openDelete(d) {
  DEL = d;
  $("#del-name").textContent = d.name; $("#del-path").textContent = d.path;
  $("#del-size").textContent = d.size != null ? `Space freed: ${fmtSize(d.size)}` : "";
  $("#del-confirm").value = ""; $("#del-confirm").placeholder = d.name;
  $("#del-ok").disabled = true; $("#del-error").hidden = true;
  $("#dlg-delete").showModal(); $("#del-confirm").focus();
}
$("#del-confirm").addEventListener("input", (e) => ($("#del-ok").disabled = e.target.value !== DEL?.name));
$("#del-ok").addEventListener("click", async () => {
  $("#del-ok").disabled = true;
  try {
    await api(`/api/databases/${DEL.id}/delete`, { confirm: $("#del-confirm").value });
    $("#dlg-delete").close(); toast(`${DEL.name} deleted`); loadDatabases();
  } catch (e) { $("#del-error").textContent = e.message; $("#del-error").hidden = false; }
});

/* generic log dialog (database installs, finished runs) */
const LOG = { id: null, offset: 0, timer: null };
function openLog(jobId, title) {
  LOG.id = jobId; LOG.offset = 0;
  $("#log-title").textContent = title; $("#log-body").textContent = ""; $("#log-stop").hidden = true;
  $("#dlg-log").showModal(); pollLog();
}
async function pollLog() {
  clearTimeout(LOG.timer);
  if (!LOG.id || !$("#dlg-log").open) return;
  try {
    const [job, chunk] = await Promise.all([api(`/api/jobs/${LOG.id}`), api(`/api/jobs/${LOG.id}/log?offset=${LOG.offset}`)]);
    appendLog($("#log-body"), chunk.text); LOG.offset = chunk.offset;
    $("#log-state").textContent = STATE_LABEL[job.status] || job.status;
    $("#log-stop").hidden = !(job.status === "running" && (job.kind === "db-install" || job.kind === "setup"));
    if (job.status === "running") LOG.timer = setTimeout(pollLog, 2000);
    else if (job.kind === "db-install") loadDatabases();
    else if (job.kind === "setup") loadSetup();
  } catch (e) { $("#log-state").textContent = e.message; }
}
$("#log-stop").addEventListener("click", async () => { await api(`/api/jobs/${LOG.id}/stop`, {}); toast("Install stopped"); pollLog(); });
function appendLog(pre, text) {
  if (!text) return;
  const stick = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 60;
  pre.textContent = (pre.textContent + text.replace(/\x1b\[[0-9;]*m/g, "").replace(/\r/g, "\n")).slice(-400000);
  if (stick) pre.scrollTop = pre.scrollHeight;
}
document.addEventListener("click", (e) => { const b = e.target.closest("#qb-update"); if (b) updateQualibact(b); });
