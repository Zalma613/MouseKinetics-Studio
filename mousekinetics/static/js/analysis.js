/* MouseKinetics Studio UI: Analysis page.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- analysis */
const an = { items: [], sources: [], kinds: {}, selected: new Set(), timer: null, jobs: [], loaded: false, missing: [], engineTimer: null, columns: [], extraOn: new Set(JSON.parse(localStorage.getItem("mks-vid-extra") || "[]")), sort: { key: "", dir: 1 } };
const STATUS_LABELS = {
  "rövid": ["Hibás / rövid felvétel", "state-unknown"], "nem állat": ["Nem állat-felvétel", "state-unknown"],
  javasolt: ["Javasolt azonosítás", "state-unknown"], "új": ["Még nem elemzett", "state-new"], elemezve: ["Elemezve", "state-done"], ismeretlen: ["Ismeretlen állat", "state-unknown"],
  "eltérő forrás": ["Másik videó eredménye", "state-unknown"], "forrás ismeretlen": ["Elemezve, forrás ismeretlen", "state-unknown"] };

// Short names for the table: the full status goes into the tooltip, so a row stays one line high.
const STATUS_SHORT = { "rövid": "Hibás", "nem állat": "Nem állat", javasolt: "Javasolt", "új": "Új", elemezve: "Elemezve",
  ismeretlen: "Ismeretlen", "eltérő forrás": "Másik videó", "forrás ismeretlen": "Forrás?" };

/* Quick analysis (one video, no project): a short note on the page, and, once the videos are of several
 * animals, a gentle offer to keep them as a project. */
function updateQuickUi() {
  const quick = Boolean(state.project && state.project.quick);
  $("quickNotice").classList.toggle("hidden", !quick);
  $("lblImportSession").classList.toggle("hidden", quick);
  const animals = new Set(an.items.map((i) => i.animal).filter(Boolean));
  $("quickOffer").classList.toggle("hidden", !(quick && animals.size > 1 && !an.quickOfferDismissed));
}

async function promoteQuick() {
  const name = $("inpQuickName").value.trim();
  if (!name) {
    setStatus("stQuickOffer", "Add meg a projekt nevét.", "error");
    $("inpQuickName").focus();
    return;
  }
  $("btnQuickPromote").disabled = true;
  try {
    const p = await (await api("/api/quick/promote", { method: "POST", body: JSON.stringify({ name }) })).json();
    applyProject(p, true);
    setStatus("stQuickOffer", "");
    toast("A projekt elkészült.", { kind: "ok" });
  } catch (err) {
    setStatus("stQuickOffer", err.message, "error");
  }
  $("btnQuickPromote").disabled = false;
}

function sessionLabel(key) {
  const s = state.project && state.project.sessions.find((x) => x.key.toLowerCase() === String(key).toLowerCase());
  return s ? s.name : key;
}

async function loadEngine(refresh = false) {
  try {
    renderEngine(await (await api(`/api/analysis/engine${refresh ? "?refresh=1" : ""}`)).json());
  } catch (err) {
    setStatus("stEngine", err.message, "error");
  }
}

function renderEngine(r) {
  clearTimeout(an.engineTimer);
  an.engine = r.found ? r.engine : null;
  an.missing = r.missing || [];
  const inst = r.installer || { state: "", log: [] };
  $("engineFacts").classList.toggle("hidden", !r.found);
  if (r.found) {
    const e = r.engine;
    factsHtml($("engineFacts"), [
      ["Motor", e.bundled ? `Beépített · MouseAnalyzer ${e.version}` : `Külső mappa · MouseAnalyzer ${e.version || ""}`],
      ["Számítás", $("footDevice").textContent],
      ["Csomagok", inst.state === "fut" ? "Telepítés folyamatban…" : an.missing.length ? `${an.missing.length} hiányzik` : "Minden megvan", an.missing.length && inst.state !== "fut" ? "bad" : ""],
    ]);
    if (!e.bundled) $("inpEngine").value = e.folder;
    $("btnBundledEngine").classList.toggle("hidden", e.bundled);
    $("engineAdvanced").open = $("engineAdvanced").open || !e.bundled;
    $("engineLead").textContent = e.bundled
      ? "Beépített MouseAnalyzer, külön telepítés nélkül."
      : "Külön MouseAnalyzer mappa van használatban.";
  } else {
    $("engineLead").textContent = "A beépített elemző hiányzik. Töltsd le újra a programot, vagy add meg lent egy MouseAnalyzer mappát.";
  }
  const needInstall = r.found && an.missing.length && inst.state !== "fut";
  $("engineMissing").classList.toggle("hidden", !needInstall);
  if (needInstall) {
    $("engineMissingText").textContent = `Az elemzéshez még hiányzik néhány Python-csomag (${an.missing.join(", ")}). A telepítés egyszer kell, és a mérettől függően néhány perc.`;
  }
  $("installLog").classList.toggle("hidden", !inst.log.length);
  if (inst.log.length) {
    $("installLogText").textContent = inst.log.join("\n");
    if (inst.state === "hiba") $("installLog").open = true;
  }
  if (inst.state === "fut") {
    setStatus("stEngine", "A csomagok települnek…");
    an.engineTimer = setTimeout(() => loadEngine(), 2000);
  } else if (inst.state === "hiba") {
    setStatus("stEngine", "A telepítés nem sikerült. A részletek a telepítési naplóban vannak.", "error");
  } else if (inst.state === "kész" && !an.missing.length) {
    setStatus("stEngine", "A csomagok telepítve.", "ok");
  } else if (inst.state === "kész") {
    loadEngine(true);
    return;
  }
  updateRunButton();
  if ($("secEngine") && (!r.found || (an.missing && an.missing.length) || inst.state === "fut" || inst.state === "hiba" || (r.engine && !r.engine.bundled))) {
    $("secEngine").open = true;
  }
}

async function loadVideos() {
  showSkeleton($("tblVideos"));
  try {
    renderVideos(await (await api("/api/analysis/videos")).json());
  } catch (err) {
    setStatus("stVideos", err.message, "error");
  }
  revealRows($("tblVideos"));
}

function renderSources() {
  const ul = $("lstSources");
  ul.innerHTML = "";
  ul.appendChild(el("li", { className: "fixed", textContent: "Felvétel (felvetelek mappa)" }));
  for (const src of an.sources) {
    const li = el("li", { title: src });
    li.appendChild(el("span", { textContent: src.split(/[\\/]/).pop() }));
    const del = el("button", { type: "button", className: "icon-btn", textContent: "×" });
    del.setAttribute("aria-label", `${src} eltávolítása a forrásokból`);
    del.addEventListener("click", async () => {
      try {
        renderVideos(await (await api("/api/analysis/sources/remove", { method: "POST", body: JSON.stringify({ folder: src }) })).json());
      } catch (err) {
        setStatus("stVideos", err.message, "error");
      }
    });
    const tpl = el("input", { type: "text", className: "src-template", placeholder: "{animal}_{trial}", value: (an.templates || {})[src] || "" });
    tpl.title = "Fájlnév-sablon ehhez a mappához (pl. {animal}_{trial}); üresen hagyva a program magától keres";
    tpl.setAttribute("aria-label", "Fájlnév-sablon");
    tpl.addEventListener("change", async () => {
      try {
        renderVideos(await (await api("/api/analysis/template", { method: "POST", body: JSON.stringify({ folder: src, template: tpl.value }) })).json());
      } catch (err) {
        setStatus("stVideos", err.message, "error");
      }
    });
    li.appendChild(tpl);
    li.appendChild(del);
    ul.appendChild(li);
  }
}

function renderVideos(r) {
  an.items = r.items;
  an.sources = r.sources;
  an.templates = r.templates || {};
  an.kinds = r.kinds;
  an.columns = r.animal_columns || [];
  if (an.sort.key.startsWith("f:") && !an.columns.includes(an.sort.key.slice(2))) an.sort = { key: "", dir: 1 };
  renderColMenu();
  const paths = new Set(r.items.map((i) => i.path));
  for (const p of [...an.selected]) if (!paths.has(p)) an.selected.delete(p);
  renderSources();
  const tests = [...new Set(r.items.map((i) => i.test).filter(Boolean))];
  const sessions = [...new Set(r.items.map((i) => i.session).filter(Boolean))];
  fillSelect($("selVidTest"), [{ value: "", label: "Mind" }, ...tests.map((t) => ({ value: t, label: TEST_LABELS[t] || t }))]);
  fillSelect($("selVidSession"), [{ value: "", label: "Mind" }, ...sessions.map((k) => ({ value: k, label: sessionLabel(k) }))]);
  fillSelect($("selKindLetra"), (r.kinds.letra || []).map((k) => ({ value: k.value, label: k.label })));
  if ($("selKindHotpad")) {
    fillSelect($("selKindHotpad"), (r.kinds.hotpad || []).map((k) => ({ value: k.value, label: k.label })));
    if ($("foldBeepOpts")) $("foldBeepOpts").classList.toggle("hidden", $("selKindHotpad").value !== "hotpad-hang");
  }
  renderVideoTable();
  updateQuickUi();
  if ($("foldVideoImport") && (!r.items || !r.items.length)) $("foldVideoImport").open = true;
}

function visibleVideos() {
  const t = $("selVidTest").value;
  const s = $("selVidSession").value;
  const st = $("selVidStatus").value;
  return an.items.filter((i) => (!t || i.test === t) && (!s || i.session === s) && (!st || i.status === st));
}

/* Sorting of the video list: click a column title (first click ascending, second descending, third back to the
 * original order). Animal-sheet columns (group, dose, ...) are columns of their own. Numbers sort as numbers. */
const trialText = (it) => (it.status === "ismeretlen" ? "–" : `p${it.trial}`);
const VID_COLS = () => [
  { key: "name", label: "Fájl", val: (i) => i.name, cell: (i) => el("td", { className: "mono", textContent: i.name, title: i.path }) },
  { key: "animal", label: "Állat", val: (i) => i.animal, cell: (i) => el("td", { textContent: i.animal || "–" }) },
  { key: "test", label: "Teszt", val: (i) => (i.test ? TEST_LABELS[i.test] || i.test : ""),
    cell: (i) => el("td", { textContent: i.test ? TEST_LABELS[i.test] || i.test : "–" }) },
  { key: "session", label: "Alkalom", val: (i) => (i.session ? sessionOrderIdx(i.session) : ""),
    cell: (i) => el("td", { textContent: i.session ? sessionLabel(i.session) : "–" }) },
  { key: "trial", label: "Próba", val: (i) => (i.status === "ismeretlen" ? "" : i.trial), cell: (i) => el("td", { textContent: trialText(i) }) },
  { key: "status", label: "Állapot", val: (i) => (STATUS_LABELS[i.status] || [i.status])[0],
    cell: (i) => {
      const full = (STATUS_LABELS[i.status] || [i.status, ""]);
      const td = el("td", { className: "nowrap" });
      td.append(el("span", { className: `vid-chip ${full[1]}`, textContent: STATUS_SHORT[i.status] || full[0], title: full[0] }));
      return td;
    } },
  { key: "how", label: "Azonosítva", val: (i) => i.how || "", cell: (i) => el("td", { className: "dim nowrap", textContent: i.how || "–" }) },
  { key: "warning", label: "Figyelmeztetés", val: (i) => i.warning || "", cell: (i) => el("td", { className: "dim vid-warn", textContent: i.warning || "–", title: i.warning || "" }) },
  // animal-sheet columns (group, dose, blood values ...) are off until picked in the Columns menu, so the important ones stay in view
  ...an.columns.filter((c) => an.extraOn.has(c)).map((c) => ({ key: `f:${c}`, label: COL_LABELS[c] || c, val: (i) => (i.fields || {})[c] || "",
    cell: (i) => el("td", { textContent: (i.fields || {})[c] || "–" }) })),
];

function sortedVideos(rows) {
  const col = VID_COLS().find((c) => c.key === an.sort.key);
  if (!col) return rows;
  // empty values always last, whichever way it is sorted
  return rows.map((r, n) => [r, n]).sort(([a, na], [b, nb]) => {
    const va = String(col.val(a) ?? ""), vb = String(col.val(b) ?? "");
    if (!va !== !vb) return va ? -1 : 1;
    return naturalCompare(va, vb) * an.sort.dir || na - nb;
  }).map(([r]) => r);
}

/* "Columns" menu: which animal-sheet columns the video list shows besides the fixed ones. The choice is remembered. */
function renderColMenu() {
  const box = $("vidColList");
  if (!box) return;
  box.textContent = "";
  $("vidColMenu").classList.toggle("hidden", !an.columns.length);
  for (const c of an.columns) {
    const chk = el("input", { type: "checkbox", checked: an.extraOn.has(c) });
    chk.addEventListener("change", () => {
      if (chk.checked) an.extraOn.add(c);
      else an.extraOn.delete(c);
      localStorage.setItem("mks-vid-extra", JSON.stringify([...an.extraOn]));
      if (!chk.checked && an.sort.key === `f:${c}`) an.sort = { key: "", dir: 1 };
      renderVideoTable();
    });
    const lab = el("label", { className: "col-menu-item" });
    lab.append(chk, document.createTextNode(` ${COL_LABELS[c] || c}`));
    box.appendChild(lab);
  }
}

function renderVideoHead() {
  const hr = $("tblVideos").tHead.rows[0];
  const all = hr.cells[0];
  hr.textContent = "";
  hr.appendChild(all);
  for (const c of VID_COLS()) {
    const on = an.sort.key === c.key;
    const th = el("th", { scope: "col", className: "sortable" });
    th.setAttribute("aria-sort", on ? (an.sort.dir > 0 ? "ascending" : "descending") : "none");
    const b = el("button", { type: "button", className: "sort-btn", textContent: c.label });
    b.appendChild(el("span", { className: "sort-mark", textContent: on ? (an.sort.dir > 0 ? " ↑" : " ↓") : "" }));
    b.addEventListener("click", () => {
      an.sort = !on ? { key: c.key, dir: 1 } : an.sort.dir > 0 ? { key: c.key, dir: -1 } : { key: "", dir: 1 };
      renderVideoTable();
    });
    th.appendChild(b);
    hr.appendChild(th);
  }
}

function renderVideoTable() {
  renderVideoHead();
  const rows = sortedVideos(visibleVideos());
  const cols = VID_COLS();
  const body = $("tblVideos").tBodies[0];
  body.innerHTML = "";
  for (const it of rows) {
    const tr = el("tr");
    const tdC = el("td", { className: "col-check" });
    const chk = el("input", { type: "checkbox", checked: an.selected.has(it.path) });
    chk.setAttribute("aria-label", `${it.name} kijelölése`);
    chk.addEventListener("change", () => {
      if (chk.checked) an.selected.add(it.path);
      else an.selected.delete(it.path);
      updateVideoSummary();
    });
    tdC.appendChild(chk);
    tr.appendChild(tdC);
    for (const c of cols) tr.appendChild(c.cell(it));
    body.appendChild(tr);
  }
  $("vidEmpty").classList.toggle("hidden", an.items.length > 0);
  $("tblVideos").closest(".table-wrap").classList.toggle("hidden", !an.items.length);
  const visSel = rows.filter((i) => an.selected.has(i.path)).length;
  $("chkVidAll").checked = rows.length > 0 && visSel === rows.length;
  $("chkVidAll").indeterminate = visSel > 0 && visSel < rows.length;
  updateVideoSummary();
}

function updateVideoSummary() {
  const sel = an.items.filter((i) => an.selected.has(i.path));
  const unknown = sel.filter((i) => i.status === "ismeretlen").length;
  const suggested = sel.filter((i) => i.status === "javasolt").length;
  const box = $("vidSummary");
  box.innerHTML = "";
  for (const [n, t] of [[an.items.length, "videó"], [an.items.filter((i) => i.status === "új").length, "még nem elemzett"],
    [an.items.filter((i) => i.status === "ismeretlen").length, "ismeretlen állat"], [sel.length, "kijelölve"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  $("btnIdentify").disabled = unknown === 0;
  $("btnConfirmIds").disabled = suggested === 0;
  $("btnNotAnimal").disabled = sel.length === 0;
  updateRunButton();
}

function updateRunButton() {
  const sel = an.items.filter((i) => an.selected.has(i.path));
  const unknown = sel.filter((i) => i.status === "ismeretlen").length;
  const suggested = sel.filter((i) => i.status === "javasolt").length;
  const unusable = sel.filter((i) => i.status === "rövid" || i.status === "nem állat").length;
  let why = "";
  if (!an.engine) why = "Nem található az elemző motor.";
  else if (an.missing && an.missing.length) why = "Előbb telepítsd az elemzéshez szükséges csomagokat (fent).";
  else if (!sel.length) why = "Jelöld ki az elemzendő videókat.";
  else if (suggested) why = `${suggested} kijelölt videó azonosítása csak javaslat: erősítsd meg („Javaslatok megerősítése”), vagy vedd ki a kijelölésből.`;
  else if (unusable) why = `${unusable} kijelölt videó nem elemezhető (rövid vagy nem állat-felvétel): vedd ki a kijelölésből.`;
  else if (unknown) why = `${unknown} kijelölt videóról nem tudni, kié: azonosítsd az ID-kártyáról, vagy vedd ki a kijelölésből.`;
  $("btnRun").disabled = Boolean(why);
  if (why || $("stRun").dataset.kind !== "job") {
    setStatus("stRun", why);
    $("stRun").dataset.kind = "";
  }
}

function fmtElapsed(s) {
  const m = Math.floor(s / 60);
  return m ? `${m} perc ${s % 60} mp` : `${s} mp`;
}

function renderJobs(r) {
  an.jobs = r.jobs;
  if (r.parallel && $("selParallel") && document.activeElement !== $("selParallel")) $("selParallel").value = String(r.parallel);
  $("secJobs").classList.toggle("hidden", !r.jobs.length);
  const ol = $("lstJobs");
  const openLogs = new Set([...ol.querySelectorAll("details[open]")].map((d) => d.dataset.id));
  ol.innerHTML = "";
  const freshJobs = freshKeys(ol, r.jobs.map((j) => String(j.id)));
  // state changes since the last poll: "kész" plays the check, "hiba" shakes once
  const freshStates = freshKeys(an, r.jobs.map((j) => `${j.id}:${j.state}`), 1200);
  if (!an.barFrac) an.barFrac = {};
  const bars = [];
  for (const j of r.jobs) {
    const li = el("li", { className: "job" });
    li.dataset.state = j.state;
    if (freshJobs.has(String(j.id))) playFx(li, "row-new", freshJobs.get(String(j.id)));
    const stateAge = freshStates.get(`${j.id}:${j.state}`);
    if (stateAge !== undefined && j.state === "kész") playFx(li, "job-just-done", stateAge, "--fx-state-age");
    if (stateAge !== undefined && j.state === "hiba") playFx(li, "job-just-failed", stateAge, "--fx-state-age");
    const head = el("div", { className: "job-head" });
    const title = el("b", { textContent: `${j.kind_label} · ${sessionLabel(j.session)}` });
    if (j.state === "kész") title.insertAdjacentHTML("afterbegin", CHECK_SVG);
    head.appendChild(title);
    head.appendChild(el("span", { className: "job-meta", textContent: `${j.videos} videó · ${j.state}${j.elapsed_s ? ` · ${fmtElapsed(j.elapsed_s)}` : ""}` }));
    const actions = el("div", { className: "job-actions" });
    if (j.state === "fut" || j.state === "sorban") {
      const stop = el("button", { type: "button", className: "btn btn-quiet", textContent: "Leállítás" });
      stop.addEventListener("click", async () => renderJobs(await (await api("/api/analysis/cancel", { method: "POST", body: JSON.stringify({ id: j.id }) })).json()));
      actions.appendChild(stop);
    } else {
      const open = el("button", { type: "button", className: "btn btn-quiet", textContent: "Mappa megnyitása" });
      open.addEventListener("click", () => openFolder(j.out_dir, "stRun"));
      actions.appendChild(open);
    }
    head.appendChild(actions);
    li.appendChild(head);
    if (j.message) li.appendChild(el("p", { textContent: j.message }));
    if (j.state === "fut" && j.progress && j.progress.total > 1) {
      const pr = j.progress;
      // own bar instead of <progress>: the fill grows smoothly (transform) from where the last poll left it
      const bar = el("div", { className: "job-progress", role: "progressbar" });
      bar.setAttribute("aria-label", "Elemzés előrehaladása");
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", String(pr.total));
      bar.setAttribute("aria-valuenow", String(pr.done));
      const fill = el("div", { className: "job-progress-fill" });
      const frac = Math.max(0, Math.min(1, pr.done / pr.total));
      fill.style.transform = `scaleX(${an.barFrac[j.id] ?? 0})`;
      bars.push([fill, frac]);
      an.barFrac[j.id] = frac;
      bar.appendChild(fill);
      li.appendChild(bar);
      li.appendChild(el("p", { className: "job-eta", textContent: `${pr.done}/${pr.total} videó kész${pr.eta_s != null ? ` · még kb. ${fmtElapsed(pr.eta_s)}` : ""}` }));
    }
    if (j.log.length) {
      const det = el("details");
      det.dataset.id = String(j.id);
      det.open = openLogs.has(String(j.id)) || j.state === "hiba";
      det.appendChild(el("summary", { textContent: "Napló" }));
      const pre = el("pre", { textContent: j.log.join("\n") });
      det.appendChild(pre);
      li.appendChild(det);
      if (det.open) pre.scrollTop = pre.scrollHeight;
    }
    ol.appendChild(li);
  }
  if (bars.length) {
    void ol.offsetWidth; // start the transition from the previous value
    for (const [fill, frac] of bars) fill.style.transform = `scaleX(${frac})`;
  }
  const stEl = document.querySelector('.step[data-page="elemzes"] .step-state');
  stEl.textContent = r.busy ? "Elemzés fut" : STEP_INFO.elemzes.ready;
  stEl.classList.toggle("shimmer", Boolean(r.busy));
}

async function pollJobs() {
  clearTimeout(an.timer);
  let busy = false;
  try {
    const r = await (await api("/api/analysis/jobs")).json();
    const wasBusy = an.jobs.some((j) => j.state === "fut" || j.state === "sorban");
    renderJobs(r);
    busy = r.busy;
    if (wasBusy && !busy) {
      notifyJobsDone(r.jobs);
      loadVideos();
      loadResults();
    }
  } catch (_) { /* try again */ }
  if (busy) an.timer = setTimeout(pollJobs, 1500);
}

/* A desktop notification when a long analysis ends while the tab is in the background (asked for at the start). */
function notifyJobsDone(jobs) {
  const last = jobs.find((j) => j.state === "kész" || j.state === "hiba");
  if (!last) return;
  const ok = last.state === "kész";
  const text = ok ? "Az elemzés elkészült." : "Az elemzés hibával leállt.";
  if (document.hidden) document.title = `${ok ? "✓" : "⚠"} ${document.title.replace(/^[✓⚠] /, "")}`;
  const onPage = !$("page-elemzes").classList.contains("hidden");
  toast(text, { kind: ok ? "ok" : "error", action: onPage ? "" : "Megnézem", onAction: () => showPage("elemzes") });
  try {
    if ("Notification" in window && Notification.permission === "granted" && document.hidden) new Notification("MouseKinetics Studio", { body: text });
  } catch (_) { /* notifications unavailable */ }
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) document.title = document.title.replace(/^[✓⚠] /, ""); });

function renderResults(results) {
  const list = results || [];
  $("secResults").classList.toggle("hidden", !list.length);
  const body = $("tblResults").tBodies[0];
  body.innerHTML = "";
  for (const r of list) {
    const tr = el("tr");
    tr.appendChild(el("td", { textContent: TEST_LABELS[r.test] || r.test }));
    tr.appendChild(el("td", { textContent: sessionLabel(r.session) }));
    tr.appendChild(el("td", { textContent: String(r.subjects) }));
    tr.appendChild(el("td", { className: "mono", textContent: r.tables.join(", ") || "–" }));
    const td = el("td");
    const b = el("button", { type: "button", className: "btn btn-quiet", textContent: "Mappa megnyitása" });
    b.addEventListener("click", () => openFolder(r.folder, "stRun"));
    td.appendChild(b);
    tr.appendChild(td);
    body.appendChild(tr);
  }
}

async function loadResults() {
  try {
    const { results } = await (await api("/api/analysis/results")).json();
    renderResults(results);
  } catch (_) { /* no project */ }
}

async function openFolder(folder, statusId) {
  try {
    await api("/api/analysis/open", { method: "POST", body: JSON.stringify({ folder }) });
  } catch (err) {
    setStatus(statusId, err.message, "error");
  }
}

function loadAnalysis() {
  if (!state.project) return;
  loadEngine();
  loadVideos();
  loadResults();
  loadInterrupted();
  pollJobs();
}

/* Runs that were cut short (app closed, crash, power cut): offer to continue with the videos still missing. */
async function loadInterrupted() {
  const box = $("secInterrupted");
  if (!box) return;
  try {
    const { runs } = await (await api("/api/analysis/interrupted")).json();
    box.classList.toggle("hidden", !runs.length);
    const ul = $("lstInterrupted");
    ul.innerHTML = "";
    for (const r of runs) {
      const li = el("li");
      li.appendChild(el("span", { textContent: `${TEST_LABELS[r.test] || r.test} · ${sessionLabel(r.session)}: ${r.done}/${r.total} videó kész, ${r.left} hátra. ` }));
      const b = el("button", { type: "button", className: "btn btn-primary", textContent: r.left ? "Folytatás" : "Lezárás" });
      b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          renderJobs(await (await api("/api/analysis/resume", { method: "POST", body: JSON.stringify({ out_dir: r.out_dir }) })).json());
          pollJobs();
        } catch (err) {
          setStatus("stRun", err.message, "error");
        }
        loadInterrupted();
      });
      li.appendChild(b);
      ul.appendChild(li);
    }
  } catch (_) { /* optional */ }
}

async function importVideoFiles(fileList) {
  const files = [...(fileList || [])].filter((f) => f && f.name);
  if (!files.length) return;
  const defTest = $("selImportTest").value || "";
  const defSess = $("selImportSession").value || "";
  let matched = 0;
  let lastErr = "";
  for (let i = 0; i < files.length; i += 1) {
    const f = files[i];
    setStatus("stImport", `Importálás (${i + 1}/${files.length}): ${f.name}…`);
    try {
      const q = new URLSearchParams({ filename: f.name, test: defTest, session: defSess }).toString();
      const res = await fetch(`/api/analysis/import-video?${q}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: f,
      });
      if (!res.ok) {
        const j = await res.json().catch(() => ({}));
        throw new Error(j.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      if (data.matched_by && data.matched_by !== "ismeretlen") matched += 1;
      if (state.project.quick && data.path && data.matched_by !== "ismeretlen") an.selected.add(data.path); // one video: ready to run
      renderVideos(data);
    } catch (err) {
      lastErr = `${f.name}: ${err.message}`;
    }
  }
  loadHomeSummary();
  if (lastErr) setStatus("stImport", lastErr, "error");
  else setStatus("stImport", `${files.length} videó importálva (${matched} automatikusan párosítva).`, "ok");
}

function bindAnalysis() {
  $("btnQuickPromote").addEventListener("click", promoteQuick);
  $("inpQuickName").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); promoteQuick(); } });
  $("btnQuickDismiss").addEventListener("click", () => { an.quickOfferDismissed = true; updateQuickUi(); });
  const dz = $("dropImport");
  const inp = $("inpImportFiles");
  dz.addEventListener("click", () => inp.click());
  dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); inp.click(); } });
  inp.addEventListener("change", () => { importVideoFiles(inp.files); inp.value = ""; });
  dz.addEventListener("dragenter", (e) => { e.preventDefault(); dz.classList.add("drag-over"); });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag-over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    replayAnim(dz, "drop-in");
    importVideoFiles(e.dataTransfer && e.dataTransfer.files);
  });
  $("btnBrowseEngine").addEventListener("click", async () => {
    try {
      const p = await browse("folder", "Válaszd ki a MouseAnalyzer mappát");
      if (p) $("inpEngine").value = p;
    } catch (err) {
      setStatus("stEngine", err.message, "error");
    }
  });
  $("btnSaveEngine").addEventListener("click", async () => {
    try {
      renderEngine(await (await api("/api/analysis/engine", { method: "PUT", body: JSON.stringify({ folder: $("inpEngine").value.trim() }) })).json());
      setStatus("stEngine", "A program mostantól ezt a MouseAnalyzer mappát használja.", "ok");
    } catch (err) {
      setStatus("stEngine", err.message, "error");
    }
  });
  $("btnBundledEngine").addEventListener("click", async () => {
    try {
      renderEngine(await (await api("/api/analysis/engine", { method: "DELETE" })).json());
      $("inpEngine").value = "";
      setStatus("stEngine", "A program újra a beépített motort használja.", "ok");
    } catch (err) {
      setStatus("stEngine", err.message, "error");
    }
  });
  $("btnInstallPkgs").addEventListener("click", async () => {
    try {
      renderEngine(await (await api("/api/analysis/engine/install", { method: "POST" })).json());
    } catch (err) {
      setStatus("stEngine", err.message, "error");
    }
  });
  $("btnAddSource").addEventListener("click", async () => {
    try {
      const p = await browse("folder", "Válaszd ki a videók mappáját");
      if (!p) return;
      renderVideos(await (await api("/api/analysis/sources", { method: "POST", body: JSON.stringify({ folder: p }) })).json());
      setStatus("stVideos", "");
    } catch (err) {
      setStatus("stVideos", err.message, "error");
    }
  });
  $("btnRescan").addEventListener("click", loadVideos);
  for (const id of ["selVidTest", "selVidSession", "selVidStatus"]) $(id).addEventListener("change", renderVideoTable);
  $("chkVidAll").addEventListener("change", () => {
    for (const it of visibleVideos()) {
      if ($("chkVidAll").checked) an.selected.add(it.path);
      else an.selected.delete(it.path);
    }
    renderVideoTable();
  });
  $("btnIdentify").addEventListener("click", async () => {
    const paths = an.items.filter((i) => an.selected.has(i.path) && i.status === "ismeretlen").map((i) => i.path);
    setStatus("stVideos", `ID-kártya keresése ${paths.length} videó elején…`);
    $("btnIdentify").disabled = true;
    try {
      const r = await (await api("/api/analysis/identify", { method: "POST", body: JSON.stringify({ paths }) })).json();
      renderVideos(r);
      const miss = r.checked - r.found;
      setStatus("stVideos", miss ? `${r.found} videó azonosítva; ${miss} videó elején nem látszik ID-kártya.` : `${r.found} videó azonosítva.`, miss ? "error" : "ok");
    } catch (err) {
      setStatus("stVideos", err.message, "error");
      updateVideoSummary();
    }
  });
  $("btnConfirmIds").addEventListener("click", async () => {
    const paths = an.items.filter((i) => an.selected.has(i.path) && i.status === "javasolt").map((i) => i.path);
    $("btnConfirmIds").disabled = true;
    try {
      const body = { paths, test: $("selImportTest").value || "", session: $("selImportSession").value || "" };
      const r = await (await api("/api/analysis/confirm", { method: "POST", body: JSON.stringify(body) })).json();
      renderVideos(r);
      setStatus("stVideos", r.skipped ? `${r.confirmed} azonosítás megerősítve; ${r.skipped} videónál hiányzik a teszt vagy az alkalom.` : `${r.confirmed} azonosítás megerősítve.`, r.skipped ? "error" : "ok");
    } catch (err) {
      setStatus("stVideos", err.message, "error");
      updateVideoSummary();
    }
  });
  $("btnNotAnimal").addEventListener("click", async () => {
    const sel = an.items.filter((i) => an.selected.has(i.path));
    const on = !sel.every((i) => i.status === "nem állat"); // all marked already: the button takes the mark off
    try {
      const r = await (await api("/api/analysis/not-animal", { method: "POST", body: JSON.stringify({ paths: sel.map((i) => i.path), on }) })).json();
      renderVideos(r);
      setStatus("stVideos", on ? (r.moved ? `${r.changed} videó megjelölve: nem állat-felvétel (${r.moved} átkerült a kalibracio/felvetelek mappába).` : `${r.changed} videó megjelölve: nem állat-felvétel.`) : `${r.changed} videó jelölése levéve.`, "ok");
    } catch (err) {
      setStatus("stVideos", err.message, "error");
      updateVideoSummary();
    }
  });
  $("selParallel").addEventListener("change", async () => {
    try {
      renderJobs(await (await api("/api/analysis/parallel", { method: "POST", body: JSON.stringify({ parallel: Number($("selParallel").value) }) })).json());
    } catch (_) { /* the setting stays as it was */ }
  });
  $("btnRun").addEventListener("click", async () => {
    try {
      if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
    } catch (_) { /* ignore */ }
    const body = {
      paths: an.items.filter((i) => an.selected.has(i.path)).map((i) => i.path),
      kinds: {
        letra: $("selKindLetra").value || "letra",
        hotpad: ($("selKindHotpad") && $("selKindHotpad").value) || "hotpad",
      },
      runs: Number($("inpRuns").value) || 3, gate_cm: Number($("inpGateCm").value) || 60,
      cutoff_s: Number($("inpCutoff").value) || 30, score_cap_s: Number($("inpScoreCap").value),
      beep_freq_min: Number($("inpBeepFreqMin") && $("inpBeepFreqMin").value) || 800,
      beep_freq_max: Number($("inpBeepFreqMax") && $("inpBeepFreqMax").value) || 6000,
      beep_min_snr: Number($("inpBeepMinSnr") && $("inpBeepMinSnr").value) || 12,
      cfr: !$("chkCfr") || $("chkCfr").checked,
      report_video: !$("chkReportVideo") || $("chkReportVideo").checked,
    };
    try {
      const r = await (await api("/api/analysis/run", { method: "POST", body: JSON.stringify(body) })).json();
      renderJobs(r);
      an.selected.clear();
      renderVideoTable();
      setStatus("stRun", "Az elemzés elindult. Követheted lent, a Futások alatt.", "ok");
      $("stRun").dataset.kind = "job";
      pollJobs();
    } catch (err) {
      setStatus("stRun", err.message, "error");
      $("stRun").dataset.kind = "job";
    }
  });

  const selKindHotpad = $("selKindHotpad");
  if (selKindHotpad && $("foldBeepOpts")) {
    selKindHotpad.addEventListener("change", () => {
      $("foldBeepOpts").classList.toggle("hidden", selKindHotpad.value !== "hotpad-hang");
    });
  }
  const syncImpResBtn = () => {
    if ($("btnImpResRun")) $("btnImpResRun").disabled = !$("inpImpResFolder").value.trim();
  };
  const previewImpRes = async () => {
    const folder = $("inpImpResFolder").value.trim();
    if (!folder) {
      $("impResPreview").classList.add("hidden");
      syncImpResBtn();
      return;
    }
    syncImpResBtn();
    setStatus("stImpRes", "Eredménymappa vizsgálata…");
    try {
      const d = await (await api("/api/analysis/import-results/preview", {
        method: "POST",
        body: JSON.stringify({
          folder,
          video_folder: $("inpImpResVideo").value.trim(),
          test: $("selImpResTest").value,
        }),
      })).json();
      if (!$("selImpResTest").value && d.test) $("selImpResTest").value = d.test;
      const box = $("impResPreview");
      const chips = $("impResPreviewChips");
      chips.innerHTML = "";
      for (const it of (d.items || []).slice(0, 24)) {
        const extra = it.video_name ? " · videó ✓" : "";
        const miss = it.matched ? "" : " (új)";
        chips.appendChild(el("span", { className: "qc-chip", textContent: `${it.animal}${miss}${extra}` }));
      }
      if ((d.items || []).length > 24) {
        chips.appendChild(el("span", { className: "qc-chip", textContent: `+${d.items.length - 24} további…` }));
      }
      $("impResPreviewSummary").textContent = `${TEST_LABELS[d.test] || d.test}: ${d.count} egyed-eredmény · ${d.videos_found} videó · ${d.unknown_count} új állat`;
      box.classList.remove("hidden");
      setStatus("stImpRes", "");
    } catch (err) {
      $("impResPreview").classList.add("hidden");
      setStatus("stImpRes", err.message, "error");
    }
  };
  if ($("inpImpResFolder")) $("inpImpResFolder").addEventListener("input", syncImpResBtn);
  if ($("btnBrowseImpRes")) {
    $("btnBrowseImpRes").addEventListener("click", async () => {
      try {
        const p = await browse("folder", "Válaszd ki a MouseAnalyzer eredménymappát");
        if (!p) return;
        $("inpImpResFolder").value = p;
        previewImpRes();
      } catch (err) {
        setStatus("stImpRes", err.message, "error");
      }
    });
  }
  if ($("btnBrowseImpResVid")) {
    $("btnBrowseImpResVid").addEventListener("click", async () => {
      try {
        const p = await browse("folder", "Válaszd ki a videók mappáját");
        if (!p) return;
        $("inpImpResVideo").value = p;
        if ($("inpImpResFolder").value.trim()) previewImpRes();
      } catch (err) {
        setStatus("stImpRes", err.message, "error");
      }
    });
  }
  if ($("btnImpResPreview")) $("btnImpResPreview").addEventListener("click", previewImpRes);
  if ($("btnImpResRun")) {
    $("btnImpResRun").addEventListener("click", async () => {
      const folder = $("inpImpResFolder").value.trim();
      const session = $("selImpResSession").value;
      if (!folder || !session) return;
      setStatus("stImpRes", "Eredmények importálása…");
      $("btnImpResRun").disabled = true;
      try {
        const res = await (await api("/api/analysis/import-results", {
          method: "POST",
          body: JSON.stringify({
            folder,
            session,
            test: $("selImpResTest").value,
            video_folder: $("inpImpResVideo").value.trim(),
            add_unknown: $("chkImpResAddAnimals").checked,
            overwrite: $("chkImpResOverwrite").checked,
          }),
        })).json();
        if (res.project) applyProject(res.project, true);
        renderResults(res.results || []);
        loadAnalysis();
        loadHomeSummary();
        setStatus("stImpRes", `${res.imported} egyed-eredmény importálva (${res.videos_linked} videó kapcsolva). Folytathatod az Átnézéssel vagy Statisztikával.`, "ok");
      } catch (err) {
        setStatus("stImpRes", err.message, "error");
      } finally {
        syncImpResBtn();
      }
    });
  }
}
