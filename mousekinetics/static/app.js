"use strict";

const $ = (id) => document.getElementById(id);
const STEPS = ["projekt", "elokeszites", "felvetel", "kalibracio", "elemzes", "atnezes", "statisztika"];
const COL_LABELS = { Egyed_ID: "Állat", Csoport: "Csoport", Bevon: "Bevonva", Megjegyzes: "Megjegyzés", Dozis: "Dózis",
  Bevetel_datum: "Bekerült" };
// life status: kept in its own cell (select + date + reason), not as free-text columns
const STATUS_COLS = ["Allapot", "Allapot_datum", "Allapot_ok"];
const LIFE_LABELS = { el: "Él", elhullott: "Elhullott", kiveve: "Kivéve" };
const animalStatus = (r) => (LIFE_LABELS[(r.Allapot || "").trim().toLowerCase()] ? (r.Allapot || "").trim().toLowerCase() : "el");
const TEST_LABELS = { letra: "Létra", hotpad: "Hotpad" };
const COL_PLACEHOLDERS = { Egyed_ID: "pl. A1", Csoport: "pl. Kontroll", Megjegyzes: "", Dozis: "pl. 0" };
const state = {
  project: null, columns: [], rows: [], presets: {}, saving: false, mode: "create",
  matrix: null, matrixTest: "",
  today: (() => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); })(),
};

/* ---------------------------------------------------------------- helpers */
function setStatus(id, text, kind) {
  const el = $(id);
  el.textContent = text || "";
  el.classList.remove("error", "ok");
  if (kind) el.classList.add(kind);
}

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  if (!res.ok) {
    let msg = `A kérés nem sikerült (${res.status}).`;
    try {
      const j = await res.json();
      if (typeof j.detail === "string") msg = j.detail;
      else if (Array.isArray(j.detail) && j.detail[0] && j.detail[0].msg) msg = j.detail[0].msg;
    } catch (_) { /* not JSON */ }
    throw new Error(msg.charAt(0).toUpperCase() + msg.slice(1));
  }
  return res;
}

function debounce(fn, ms) {
  let t = null;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

const splitList = (text) => text.split(",").map((s) => s.trim()).filter(Boolean);
const isIncluded = (r) => !["nem", "0", "false", "n", "no"].includes((r.Bevon || "igen").trim().toLowerCase());
const el = (tag, props = {}) => Object.assign(document.createElement(tag), props);

function fillSelect(sel, items) {
  const keep = sel.value;
  sel.innerHTML = "";
  for (const it of items) sel.appendChild(el("option", { value: it.value, textContent: it.label }));
  if (items.some((it) => it.value === keep)) sel.value = keep;
}

async function downloadPdf(path, body, statusId, fallbackName) {
  setStatus(statusId, "PDF készül…");
  try {
    const res = await api(path, { method: "POST", body: JSON.stringify(body) });
    const blob = await res.blob();
    const m = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
    const a = el("a", { href: URL.createObjectURL(blob), download: m ? m[1] : fallbackName });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    setStatus(statusId, `Letöltve: ${a.download}`, "ok");
  } catch (err) {
    setStatus(statusId, err.message, "error");
  }
}

/* ---------------------------------------------------------------- step gates */
// A step opens only when what it needs exists; otherwise it is greyed out with the reason.
const STEP_INFO = {
  home: { label: "Főmenü", ready: "Áttekintés" },
  projekt: { label: "Projekt" },
  elokeszites: { label: "Előkészítés", ready: "Kártyák, markerek" },
  felvetel: { label: "Felvétel", ready: "Kamera, QR-indítás" },
  kalibracio: { label: "Kalibráció", ready: "Nem kötelező" },
  elemzes: { label: "Elemzés", ready: "Kötegelt, GPU" },
  atnezes: { label: "Átnézés", ready: "Események ellenőrzése" },
  statisztika: { label: "Statisztika", ready: "Csoportok, jelentés" },
  naplo: { label: "Napló", ready: "Testsúly és más mérések" },
  jegyzokonyv: { label: "Jegyzőkönyv", ready: "Mit, ki, mivel" },
  export: { label: "Export", ready: "Excel, OriginPro, ábrák" },
  beallitasok: { label: "Beállítások", ready: "AI vision, téma, frissítés" },
};

function lockReason(step) {
  const info = STEP_INFO[step];
  if (step === "home" || step === "projekt" || step === "beallitasok") return null;
  if (!state.project) return "Előbb nyiss meg vagy hozz létre egy projektet";
  const animals = state.rows.filter((r) => (r.Egyed_ID || "").trim() && isIncluded(r)).length;
  if (!animals) return "Írj be legalább egy állatot az állattáblába";
  if (info && info.planned) return "Tervezett, egy következő verzióban";
  return null;
}

function updateGates() {
  for (const btn of document.querySelectorAll(".step, .mob-tab")) {
    const step = btn.dataset.page;
    const why = lockReason(step);
    btn.disabled = Boolean(why);
    btn.title = why || "";
    const st = btn.querySelector(".step-state");
    if (!st || step === "home" || step === "projekt" || step === "beallitasok") continue;
    if (STEP_INFO[step].planned) st.textContent = "Tervezett";
    else if (why) st.textContent = state.project ? "Állat kell hozzá" : "Projekt kell hozzá";
    else if (step === "felvetel" && rc.status && rc.status.state === "recording") st.textContent = "Felvétel folyamatban";
    else if (step === "felvetel" && rc.status && rc.status.state === "armed") st.textContent = "Kártyát figyel";
    else if (step === "felvetel" && rc.status && rc.status.state === "preview") st.textContent = "Előnézet";
    else if (step === "kalibracio" && cal.saved.length) st.textContent = `${cal.saved.length} mentett kalibráció`;
    else st.textContent = STEP_INFO[step].ready;
  }
  for (const card of document.querySelectorAll("#homeDashboard .home-card[data-goto]")) {
    const why = lockReason(card.dataset.goto);
    card.disabled = Boolean(why);
    card.title = why || "";
  }
  for (const nav of document.querySelectorAll(".page-foot")) {
    const next = nav.querySelector(".btn-next");
    if (!next) continue;
    const why = lockReason(next.dataset.goto);
    next.disabled = Boolean(why);
    let note = nav.querySelector(".why");
    if (why) {
      if (!note) {
        note = el("p", { className: "why" });
        nav.insertBefore(note, next);
      }
      note.textContent = `${why}.`;
    } else if (note) {
      note.remove();
    }
  }
}

/* ---------------------------------------------------------------- theme */
function _hexToAccentVars(hex, theme) {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex || "").trim());
  if (!m) return null;
  const r = parseInt(m[1].slice(0, 2), 16);
  const g = parseInt(m[1].slice(2, 4), 16);
  const b = parseInt(m[1].slice(4, 6), 16);
  const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  const mix = (c, target, amt) => Math.round(c + (target - c) * amt);
  const target = theme === "light" ? 0 : 255;
  const sr = mix(r, target, 0.22);
  const sg = mix(g, target, 0.22);
  const sb = mix(b, target, 0.22);
  const strong = `#${[sr, sg, sb].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
  return { accent: hex, strong, ink: lum > 0.6 ? "#091014" : "#ffffff" };
}

function applyTheme(choice) {
  const sys = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  const theme = choice === "light" || choice === "dark" ? choice : sys;
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.themeChoice = choice;
  $("imgLogo").src = `/brand/mousekinetics_logo_${theme === "light" ? "light" : "dark"}.svg`;
  if ($("imgMobileLogo")) $("imgMobileLogo").src = `/brand/mousekinetics_logo_${theme === "light" ? "light" : "dark"}.svg`;
  if (document.documentElement.dataset.accent === "custom") {
    let hex = "#5bc0be";
    try { hex = localStorage.getItem("mks-accent-hex") || hex; } catch (_) { /* ignore */ }
    applyAccent("custom", hex);
  }
  const meta = $("metaThemeColor");
  if (meta) {
    const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    meta.setAttribute("content", bg || (theme === "light" ? "#f1f3f6" : "#121214"));
  }
  for (const b of document.querySelectorAll("[data-theme-choice]")) b.setAttribute("aria-pressed", String(b.dataset.themeChoice === choice));
}

function applySkin(choice) {
  const skin = ["studio", "clinical", "lab", "soft"].includes(choice) ? choice : "studio";
  document.documentElement.dataset.skin = skin;
  for (const b of document.querySelectorAll("[data-skin-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.skinChoice === skin));
  }
}

function applyPalette(choice) {
  const pal = ["graphite", "slate", "forest", "warm", "midnight"].includes(choice) ? choice : "graphite";
  document.documentElement.dataset.palette = pal;
  for (const b of document.querySelectorAll("[data-palette-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.paletteChoice === pal));
  }
  const meta = $("metaThemeColor");
  if (meta) {
    const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    if (bg) meta.setAttribute("content", bg);
  }
}

function applyAccent(choice, customHex) {
  const presets = ["teal", "blue", "emerald", "indigo", "violet", "amber", "rose", "cyan"];
  const root = document.documentElement;
  if (choice === "custom") {
    const hex = customHex || ($("inpAccentHex") && $("inpAccentHex").value) || "#5bc0be";
    const vars = _hexToAccentVars(hex, root.dataset.theme || "dark");
    root.dataset.accent = "custom";
    if (vars) {
      root.style.setProperty("--accent", vars.accent);
      root.style.setProperty("--accent-strong", vars.strong);
      root.style.setProperty("--accent-ink", vars.ink);
    }
    if ($("inpAccentHex")) $("inpAccentHex").value = hex;
  } else {
    const acc = presets.includes(choice) ? choice : "teal";
    root.dataset.accent = acc;
    root.style.removeProperty("--accent");
    root.style.removeProperty("--accent-strong");
    root.style.removeProperty("--accent-ink");
  }
  for (const b of document.querySelectorAll("[data-accent-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.accentChoice === root.dataset.accent));
  }
}

function initTheme() {
  let savedHex = "#5bc0be";
  try { savedHex = localStorage.getItem("mks-accent-hex") || savedHex; } catch (_) { /* ignore */ }
  applyTheme(document.documentElement.dataset.themeChoice || "system");
  applySkin(document.documentElement.dataset.skin || "studio");
  applyPalette(document.documentElement.dataset.palette || "graphite");
  applyAccent(document.documentElement.dataset.accent || "teal", savedHex);
  for (const b of document.querySelectorAll("[data-theme-choice]")) {
    b.addEventListener("click", () => {
      try {
        if (b.dataset.themeChoice === "system") localStorage.removeItem("mks-theme");
        else localStorage.setItem("mks-theme", b.dataset.themeChoice);
      } catch (_) { /* storage unavailable: the choice lasts until reload */ }
      applyTheme(b.dataset.themeChoice);
    });
  }
  for (const b of document.querySelectorAll("[data-skin-choice]")) {
    b.addEventListener("click", () => {
      const sk = b.dataset.skinChoice || "studio";
      try { localStorage.setItem("mks-skin", sk); } catch (_) { /* storage unavailable */ }
      applySkin(sk);
    });
  }
  for (const b of document.querySelectorAll("[data-palette-choice]")) {
    b.addEventListener("click", () => {
      const pal = b.dataset.paletteChoice || "graphite";
      try { localStorage.setItem("mks-palette", pal); } catch (_) { /* storage unavailable */ }
      applyPalette(pal);
    });
  }
  for (const b of document.querySelectorAll("[data-accent-choice]")) {
    b.addEventListener("click", () => {
      const acc = b.dataset.accentChoice || "teal";
      try { localStorage.setItem("mks-accent", acc); } catch (_) { /* storage unavailable */ }
      applyAccent(acc);
    });
  }
  if ($("inpAccentHex")) {
    $("inpAccentHex").addEventListener("input", () => {
      const hex = $("inpAccentHex").value;
      try {
        localStorage.setItem("mks-accent", "custom");
        localStorage.setItem("mks-accent-hex", hex);
      } catch (_) { /* storage unavailable */ }
      applyAccent("custom", hex);
    });
  }
  if ($("btnResetAppearance")) {
    $("btnResetAppearance").addEventListener("click", () => {
      try {
        localStorage.removeItem("mks-skin");
        localStorage.removeItem("mks-palette");
        localStorage.removeItem("mks-accent");
        localStorage.removeItem("mks-accent-hex");
      } catch (_) { /* storage unavailable */ }
      applySkin("studio");
      applyPalette("graphite");
      applyAccent("teal");
    });
  }
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
      if (document.documentElement.dataset.themeChoice === "system") applyTheme("system");
    });
  }
}

function setRailOpen(open) {
  const rail = $("appRail");
  const back = $("railBackdrop");
  const btn = $("btnMobileMenu");
  if (!rail || !back || !btn) return;
  rail.classList.toggle("open", open);
  back.classList.toggle("hidden", !open);
  btn.setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("drawer-open", open);
}

/* ---------------------------------------------------------------- navigation */
function showPage(name, opts = {}) {
  if (lockReason(name)) return;
  setRailOpen(false);
  for (const btn of document.querySelectorAll(".step, .mob-tab")) {
    if (btn.dataset.page === name) btn.setAttribute("aria-current", "step");
    else btn.removeAttribute("aria-current");
  }
  if ($("btnRailSettings")) {
    if (name === "beallitasok") $("btnRailSettings").setAttribute("aria-current", "step");
    else $("btnRailSettings").removeAttribute("aria-current");
  }
  const titleEl = $("mobilePageTitle");
  if (titleEl) titleEl.textContent = (STEP_INFO[name] && STEP_INFO[name].label) || "Főmenü";
  for (const page of document.querySelectorAll(".page")) page.classList.toggle("hidden", page.id !== `page-${name}`);
  const foldEl = opts && opts.openFold ? $(opts.openFold) : null;
  if (foldEl) {
    if (foldEl.tagName === "DETAILS") foldEl.open = true;
    requestAnimationFrame(() => foldEl.scrollIntoView({ behavior: "smooth", block: "start" }));
  } else {
    window.scrollTo(0, 0);
  }
  if (name === "home") loadHomeSummary();
  else if (state.project) loadHomeSummary();
  if (name === "felvetel") pollRec();
  else releaseWakeLock();
  if (name !== "atnezes") pauseCompare();
  if (name === "elemzes") loadAnalysis();
  if (name === "atnezes" && state.project) {
    loadReviewSubjects();
    loadPoseModels();
  }
  if (name === "statisztika" && state.project) loadStats();
  if (name === "naplo" && state.project) loadJournal();
  if (name === "jegyzokonyv" && state.project) loadAudit();
  if (name === "export" && state.project) loadExport();
  if (name === "beallitasok") {
    loadPoseAISettings();
    loadPoseModels();
    loadNetworkInfo();
  }
  const h = document.querySelector(`#page-${name} h1`);
  if (h) {
    h.tabIndex = -1;
    h.focus({ preventScroll: true });
  }
}

function applyStepStates(steps = {}) {
  for (const btn of document.querySelectorAll(".step[data-page]")) {
    const val = steps[btn.dataset.page];
    if (val) btn.dataset.state = val;
    else delete btn.dataset.state;
  }
  for (const card of document.querySelectorAll("#homeDashboard .home-card[data-goto]")) {
    const val = steps[card.dataset.goto];
    if (val) card.dataset.state = val;
    else delete card.dataset.state;
  }
}

function renderSuggestedList(container, projects) {
  container.innerHTML = "";
  for (const proj of projects) {
    const isCand = proj.kind === "candidate";
    const card = el("div", { className: "suggested-card" });
    card.dataset.kind = proj.kind;
    const top = el("div", { className: "suggested-card-top" });
    top.append(
      el("strong", { textContent: isCand ? proj.name : `${proj.name} (${proj.code})` }),
      el("span", { className: "suggested-badge", textContent: isCand ? "Felismert mappa" : (proj.source === "recent" ? "Legutóbbi" : "Projekt") }),
    );
    const metaParts = [];
    if (proj.animals) metaParts.push(`${proj.animals} állat`);
    if (proj.videos) metaParts.push(`${proj.videos} videó`);
    if (isCand && proj.signals && proj.signals.length) metaParts.push(proj.signals.slice(0, 3).join(", "));
    const btn = el("button", {
      type: "button",
      className: "btn btn-quiet",
      textContent: isCand ? "Projektként megnyitás" : "Megnyitás",
    });
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const endpoint = isCand ? "/api/project/adopt" : "/api/project/open";
        const p = await (await api(endpoint, { method: "POST", body: JSON.stringify({ folder: proj.folder }) })).json();
        applyProject(p);
        setStatus("stOpen", "");
      } catch (err) {
        setStatus("stOpen", err.message, "error");
        btn.disabled = false;
      }
    });
    card.append(
      top,
      el("span", { className: "suggested-path", textContent: proj.folder }),
      el("span", { className: "suggested-meta", textContent: metaParts.join(" · ") || "MouseKinetics mappa" }),
      btn,
    );
    container.appendChild(card);
  }
}

async function loadSuggestedProjects() {
  if (state.project) return;
  try {
    const { projects } = await (await api("/api/projects/discover")).json();
    const list = projects || [];
    $("homeSuggested").classList.toggle("hidden", !list.length);
    $("projSuggested").classList.toggle("hidden", !list.length);
    renderSuggestedList($("homeSuggestedList"), list);
    renderSuggestedList($("projSuggestedList"), list);
  } catch (_) { /* ignore discovery failures */ }
}

const MATRIX_STATE_LABELS = {
  reviewed: "Kész",
  analyzed: "Elemezve",
  recorded: "Felvéve",
  missing: "–",
  inactive: "N/A",
};

function renderHomeMatrix() {
  const m = state.matrix;
  if (!m) return;
  const tests = m.tests || [];
  if (!tests.includes(state.matrixTest)) state.matrixTest = tests[0] || "";
  const test = state.matrixTest;

  const tabs = $("homeMatrixTests");
  tabs.innerHTML = "";
  for (const t of tests) {
    const b = el("button", { type: "button", className: "btn btn-quiet", textContent: TEST_LABELS[t] || t });
    b.setAttribute("aria-pressed", String(t === test));
    b.addEventListener("click", () => {
      state.matrixTest = t;
      renderHomeMatrix();
    });
    tabs.appendChild(b);
  }

  const tot = (m.totals && m.totals[test]) || { total: 0, recorded: 0, analyzed: 0, reviewed: 0 };
  $("homeMatrixSummary").textContent = test
    ? `${tot.recorded}/${tot.total} felvéve · ${tot.analyzed}/${tot.total} elemezve · ${tot.reviewed}/${tot.total} átnézve`
    : "";

  const empty = !(m.animals && m.animals.length && m.sessions && m.sessions.length && test);
  $("homeMatrixEmpty").classList.toggle("hidden", !empty);
  $("tblHomeMatrix").closest(".matrix-wrap").classList.toggle("hidden", empty);
  if (empty) return;

  const tbl = $("tblHomeMatrix");
  tbl.innerHTML = "";
  const thead = tbl.createTHead().insertRow();
  thead.appendChild(el("th", { scope: "col", textContent: "Állat" }));
  for (const s of m.sessions) {
    thead.appendChild(el("th", { scope: "col", textContent: s.name, title: s.date || "" }));
  }

  const tbody = tbl.createTBody();
  for (const a of m.animals) {
    const tr = el("tr");
    const label = a.group ? `${a.id} (${a.group})` : a.id;
    tr.appendChild(el("th", { scope: "row", textContent: label }));
    const tCells = (a.cells && a.cells[test]) || {};
    for (const s of m.sessions) {
      const td = el("td");
      const info = tCells[s.key] || { state: "missing", folder: "" };
      const btn = el("button", {
        type: "button",
        className: "matrix-cell-btn",
        textContent: MATRIX_STATE_LABELS[info.state] || "–",
      });
      btn.dataset.state = info.state;
      if (info.state === "inactive") {
        btn.disabled = true;
      } else {
        btn.addEventListener("click", () => {
          if ((info.state === "reviewed" || info.state === "analyzed") && info.folder) {
            showPage("atnezes");
            openReview(info.folder);
          } else if (info.state === "recorded") {
            showPage("elemzes");
          } else {
            showPage("felvetel");
          }
        });
      }
      td.appendChild(btn);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

async function loadHomeMatrix() {
  if (!state.project) return;
  try {
    state.matrix = await (await api("/api/home/matrix")).json();
    renderHomeMatrix();
  } catch (_) { /* ignore */ }
}

async function loadHomeSummary() {
  const hasProj = Boolean(state.project);
  $("homeNoProject").classList.toggle("hidden", hasProj);
  $("homeDashboard").classList.toggle("hidden", !hasProj);
  $("homeStats").classList.toggle("hidden", !hasProj);
  $("homeProjBadge").classList.toggle("hidden", !hasProj);
  $("btnHomeSwitch").classList.toggle("hidden", !hasProj);
  $("homeSuggested").classList.toggle("hidden", hasProj);
  $("projSuggested").classList.toggle("hidden", hasProj);
  if (!hasProj) {
    $("homeProjSub").textContent = "Nyiss meg egy meglévő projektet, vagy hozz létre újat a kezdéshez.";
    applyStepStates({});
    loadSuggestedProjects();
    return;
  }
  $("homeProjBadge").textContent = `${state.project.name} (${state.project.code})`;
  $("homeProjSub").textContent = state.project.folder;
  try {
    const s = await (await api("/api/home/summary")).json();
    $("homeStatAnimals").textContent = String(s.animals || 0);
    $("homeStatRecs").textContent = String(s.recordings || 0);
    $("homeStatAnalyzed").textContent = String(s.analyzed || 0);
    $("homeStatReviewed").textContent = String(s.reviewed || 0);
    $("homeStatCalib").textContent = String(s.calibrations || 0);
    $("homeBadgeProj").textContent = `${s.animals || 0} állat`;
    $("homeBadgeCal").textContent = String(s.calibrations || 0);
    $("homeBadgeRev").textContent = String(s.reviewed || 0);
    $("homeBadgeAna").textContent = s.active_jobs ? `${s.active_jobs} aktív` : `${s.analyzed || 0}/${s.recordings || 0}`;
    applyStepStates(s.steps || {});
  } catch (_) { /* ignore */ }
  loadHomeMatrix();
}

/* ---------------------------------------------------------------- project settings form */
function setMode(mode) {
  state.mode = mode;
  const edit = mode === "edit";
  $("noProject").classList.toggle("hidden", edit);
  $("fieldFolder").classList.toggle("hidden", edit);
  $("btnSwitchProject").classList.toggle("hidden", !edit);
  $("secAnimals").classList.toggle("hidden", !edit);
  $("secBackup").classList.toggle("hidden", !edit);
  $("hSettings").textContent = edit ? "Projektbeállítások" : "Új projekt";
  $("leadSettings").textContent = edit
    ? `Mappa: ${state.project.folder}`
    : "A mappába egy beállításfájl és egy üres állattábla kerül.";
  $("btnSaveSettings").textContent = edit ? "Beállítások mentése" : "Projekt létrehozása";
}

function sessionRow(s = { name: "", date: "" }) {
  const tr = el("tr");
  const tdName = el("td");
  const name = el("input", { type: "text", value: s.name || "", placeholder: "pl. Kiindulás" });
  name.setAttribute("aria-label", "Mérési alkalom neve");
  tdName.appendChild(name);
  const tdDate = el("td");
  const date = el("input", { type: "date", value: s.date || "" });
  date.setAttribute("aria-label", "Mérési alkalom dátuma");
  tdDate.appendChild(date);
  const tdDel = el("td", { className: "col-del" });
  const del = el("button", { type: "button", className: "icon-btn", textContent: "×" });
  del.setAttribute("aria-label", "Mérési alkalom törlése");
  del.addEventListener("click", () => {
    tr.remove();
    if (!$("tblSessions").tBodies[0].rows.length) addSession();
  });
  tdDel.appendChild(del);
  tr.append(tdName, tdDate, tdDel);
  return tr;
}

function addSession(s) {
  const tr = sessionRow(s);
  $("tblSessions").tBodies[0].appendChild(tr);
  return tr;
}

function readSettings() {
  const tests = [...document.querySelectorAll(".chkTest")].filter((c) => c.checked).map((c) => c.value)
    .concat(splitList($("inpOtherTests").value));
  const sessions = [...$("tblSessions").tBodies[0].rows].map((tr) => {
    const [n, d] = tr.querySelectorAll("input");
    return { name: n.value.trim(), date: d.value };
  }).filter((s) => s.name);
  return { name: $("inpName").value.trim(), code: $("inpCode").value.trim(), tests, sessions };
}

function fillSettings(p) {
  $("inpName").value = p ? p.name : "";
  $("inpCode").value = p ? p.code : "";
  const known = ["letra", "hotpad"];
  for (const c of document.querySelectorAll(".chkTest")) c.checked = p ? p.tests.includes(c.value) : true;
  $("inpOtherTests").value = p ? p.tests.filter((t) => !known.includes(t)).join(", ") : "";
  $("tblSessions").tBodies[0].innerHTML = "";
  const sess = p && p.sessions.length ? p.sessions : [{ name: "Kiindulás", date: state.today }];
  for (const s of sess) addSession(s);
}

/* ---------------------------------------------------------------- project state */
function applyProject(p, keepTable = false) {
  state.project = p;
  if (!keepTable) {
    state.columns = p.animal_columns.length ? [...p.animal_columns] : ["Egyed_ID", "Csoport", "Bevon", "Megjegyzes"];
    for (const c of ["Csoport", "Bevon"]) if (!state.columns.includes(c)) state.columns.push(c);
    state.rows = p.animals.map((r) => ({ ...r }));
    renderAnimals();
  }
  $("footProject").textContent = `${p.name} (${p.code})`;
  $("footProject").title = p.folder;
  const mp = $("mobileProjPill");
  if (mp) {
    mp.textContent = p.code || p.name;
    mp.classList.remove("hidden");
  }
  document.querySelector('[data-state-for="projekt"]').textContent = p.name;
  setMode("edit");
  if (!keepTable) fillSettings(p);

  const tests = p.tests.map((t) => ({ value: t, label: TEST_LABELS[t] || t }));
  const sessions = p.sessions.map((s) => ({ value: s.key, label: s.date ? `${s.name} (${s.date})` : s.name }));
  for (const id of ["selCardTest", "selNameTest", "selRecTest", "selRemTest", "selImportTest"]) fillSelect($(id), tests);
  for (const id of ["selCardSession", "selNameSession", "selRecSession", "selRemSession", "selImportSession", "selImpResSession"]) fillSelect($(id), sessions);
  fillRecAnimals();
  updatePrepAvailability();
  updateCardPreview();
  updateFilename();
  renderSummary();
  updateGates();
  if (!keepTable) loadCalib();
  loadHomeSummary();
  loadBackup();
  clearTimeout(bkState.soon);
  bkState.soon = setTimeout(loadBackup, 6000); // the copy runs a few seconds after a change
}

/* ---------------------------------------------------------------- animal sheet */
function dataColumns() {
  // Bevon is shown as the checkbox column and the life status in its own cell, after the text columns
  return state.columns.filter((c) => c !== "Bevon" && !STATUS_COLS.includes(c));
}

function renderAnimals() {
  const tbl = $("tblAnimals");
  tbl.innerHTML = "";
  const head = tbl.createTHead().insertRow();
  for (const c of dataColumns()) head.appendChild(el("th", { scope: "col", textContent: COL_LABELS[c] || c }));
  head.appendChild(el("th", { scope: "col", textContent: "Állapot", className: "col-status" }));
  head.appendChild(el("th", { scope: "col", textContent: "Bevonva", className: "col-check" }));
  const thDel = el("th", { scope: "col" });
  thDel.appendChild(el("span", { className: "hidden", textContent: "Törlés" }));
  head.appendChild(thDel);
  const body = tbl.createTBody();
  for (const row of state.rows) body.appendChild(animalRow(row));
  body.appendChild(animalRow(null)); // ghost row: typing into it creates the next animal
  markDuplicates();
  renderSummary();
}

function animalRow(row) {
  const ghost = row === null;
  const tr = el("tr", { className: ghost ? "ghost" : "" });
  tr._row = row;
  if (!ghost) tr.classList.toggle("excluded", !isIncluded(row));
  dataColumns().forEach((c) => {
    const td = el("td", { className: c === "Egyed_ID" ? "col-id" : "" });
    const inp = el("input", { type: "text", value: ghost ? "" : (row[c] || ""), placeholder: ghost ? (COL_PLACEHOLDERS[c] ?? "") : "" });
    inp.dataset.col = c;
    inp.setAttribute("aria-label", COL_LABELS[c] || c);
    inp.addEventListener("input", () => onCellInput(tr, c, inp.value));
    inp.addEventListener("keydown", onSheetKey);
    td.appendChild(inp);
    tr.appendChild(td);
  });
  tr.appendChild(statusCell(tr));
  const tdChk = el("td", { className: "col-check" });
  const chk = el("input", { type: "checkbox", checked: ghost ? true : isIncluded(row) });
  chk.dataset.col = "Bevon";
  chk.setAttribute("aria-label", "Bevonva az elemzésbe");
  chk.addEventListener("change", () => {
    if (!tr._row) return;
    tr._row.Bevon = chk.checked ? "igen" : "nem";
    tr.classList.toggle("excluded", !chk.checked);
    scheduleSave();
  });
  chk.addEventListener("keydown", onSheetKey);
  tdChk.appendChild(chk);
  tr.appendChild(tdChk);
  const tdDel = el("td", { className: "col-del" });
  const del = el("button", { type: "button", className: "icon-btn", textContent: "×", tabIndex: -1 });
  del.setAttribute("aria-label", "Sor törlése");
  del.addEventListener("click", () => {
    if (!tr._row) return;
    state.rows.splice(state.rows.indexOf(tr._row), 1);
    tr.remove();
    markDuplicates();
    scheduleSave();
  });
  tdDel.appendChild(del);
  tr.appendChild(tdDel);
  return tr;
}

function statusCell(tr) {
  const td = el("td", { className: "col-status" });
  const sel = el("select");
  sel.setAttribute("aria-label", "Állapot");
  for (const [v, l] of Object.entries(LIFE_LABELS)) sel.appendChild(el("option", { value: v, textContent: l }));
  const date = el("input", { type: "date" });
  date.setAttribute("aria-label", "Ettől a naptól nincs a kísérletben");
  const why = el("input", { type: "text", placeholder: "ok, pl. elpusztult" });
  why.setAttribute("aria-label", "Az állapot oka");
  const extra = el("span", { className: "status-extra" });
  extra.append(date, why);
  const sync = () => {
    const r = tr._row;
    const st = r ? animalStatus(r) : "el";
    sel.value = st;
    sel.disabled = !r;
    date.value = r ? r.Allapot_datum || "" : "";
    why.value = r ? r.Allapot_ok || "" : "";
    extra.classList.toggle("hidden", st === "el");
    tr.classList.toggle("dead", st !== "el");
  };
  const ensureCols = () => {
    for (const c of STATUS_COLS) if (!state.columns.includes(c)) state.columns.push(c);
  };
  sel.addEventListener("change", () => {
    if (!tr._row) return;
    ensureCols();
    tr._row.Allapot = sel.value === "el" ? "" : sel.value;
    if (sel.value === "el") {
      tr._row.Allapot_datum = "";
      tr._row.Allapot_ok = "";
    } else if (!tr._row.Allapot_datum) {
      tr._row.Allapot_datum = state.today;
    }
    sync();
    renderSummary();
    scheduleSave();
  });
  for (const [inp, col] of [[date, "Allapot_datum"], [why, "Allapot_ok"]]) {
    inp.addEventListener("change", () => {
      if (!tr._row) return;
      ensureCols();
      tr._row[col] = inp.value.trim();
      scheduleSave();
    });
  }
  td.append(sel, extra);
  tr._syncStatus = sync;
  sync();
  return td;
}

function onCellInput(tr, col, value) {
  if (!tr._row) {
    // first keystroke in the ghost row: it becomes a real animal, a new ghost row appears below
    const row = Object.fromEntries(state.columns.map((c) => [c, ""]));
    row.Bevon = "igen";
    state.rows.push(row);
    tr._row = row;
    tr.classList.remove("ghost");
    for (const inp of tr.querySelectorAll('td:not(.col-status) input[type="text"]')) inp.placeholder = "";
    if (tr._syncStatus) tr._syncStatus();
    tr.parentNode.appendChild(animalRow(null));
  }
  tr._row[col] = value.trim();
  if (col === "Egyed_ID") markDuplicates();
  renderSummary(); // counts and step gates follow the typing at once; saving is debounced
  scheduleSave();
}

function cellAt(r, c) {
  const rows = $("tblAnimals").tBodies[0].rows;
  if (r < 0 || r >= rows.length) return null;
  const cells = rows[r].querySelectorAll("td:not(.col-status) input");
  return cells[Math.max(0, Math.min(c, cells.length - 1))] || null;
}

function onSheetKey(e) {
  const inp = e.target;
  const tr = inp.closest("tr");
  const r = tr.sectionRowIndex;
  if (inp.closest(".col-status")) return;
  const cells = [...tr.querySelectorAll("td:not(.col-status) input")];
  const c = cells.indexOf(inp);
  const isText = inp.type === "text";
  const atStart = !isText || (inp.selectionStart === 0 && inp.selectionEnd === 0);
  const atEnd = !isText || inp.selectionEnd === inp.value.length;
  let target = null;
  if (e.key === "Enter" || (e.key === "ArrowDown" && !e.altKey)) {
    if (e.key === "Enter" && inp.type === "checkbox") return; // Enter is not a toggle; Space is
    target = cellAt(r + (e.key === "Enter" && e.shiftKey ? -1 : 1), c);
    if (e.key === "Enter" && !e.shiftKey && tr.nextElementSibling && tr.nextElementSibling.classList.contains("ghost") && c > 0) {
      target = cellAt(r + 1, 0); // finished a row: start the next one at its first cell
    }
  } else if (e.key === "ArrowUp") {
    target = cellAt(r - 1, c);
  } else if (e.key === "ArrowLeft" && atStart) {
    target = cells[c - 1] || null;
  } else if (e.key === "ArrowRight" && atEnd) {
    target = cells[c + 1] || null;
  } else {
    return;
  }
  if (target) {
    e.preventDefault();
    target.focus();
    if (target.type === "text") target.select();
  } else if (e.key === "Enter") {
    e.preventDefault();
  }
}

function markDuplicates() {
  const seen = new Map();
  for (const tr of $("tblAnimals").tBodies[0].rows) {
    if (!tr._row) continue;
    const id = (tr._row.Egyed_ID || "").toUpperCase();
    tr.classList.remove("dup");
    if (!id) continue;
    if (seen.has(id)) {
      tr.classList.add("dup");
      seen.get(id).classList.add("dup");
    } else {
      seen.set(id, tr);
    }
  }
}

function renderSummary() {
  if ($("selRecAnimal")) fillRecAnimals();
  const named = state.rows.filter((r) => (r.Egyed_ID || "").trim());
  const inc = named.filter(isIncluded).length;
  const groups = new Set(named.map((r) => r.Csoport).filter(Boolean));
  const box = $("animalSummary");
  box.innerHTML = "";
  const gone = named.filter((r) => animalStatus(r) !== "el").length;
  const parts = [[named.length, "állat"], [inc, "bevonva"], [groups.size, "csoport"]];
  if (gone) parts.push([gone, "elhullott / kivéve"]);
  for (const [n, label] of parts) {
    const s = el("span");
    s.append(el("b", { textContent: String(n) }), ` ${label}`);
    box.appendChild(s);
  }
  $("footAnimals").textContent = state.project ? `${inc} bevonva / ${named.length}` : "–";
  updateGates();
}

function rowsToCsv() {
  const lines = [state.columns.join(";")];
  for (const r of state.rows) {
    if (!(r.Egyed_ID || "").trim()) continue;
    lines.push(state.columns.map((c) => (r[c] || "").replaceAll(";", ",")).join(";"));
  }
  return lines.join("\n") + "\n";
}

const scheduleSave = debounce(async () => {
  renderSummary();
  const dups = $("tblAnimals").querySelectorAll("tr.dup").length;
  const missing = state.rows.some((r) => !(r.Egyed_ID || "").trim() && Object.values(r).some((v) => v && v !== "igen"));
  if (dups) {
    setStatus("stAnimals", "Két sorban ugyanaz az állatazonosító – javítsd, utána mentődik.", "error");
    return;
  }
  if (missing) {
    setStatus("stAnimals", "Egy sorból hiányzik az állatazonosító – ez a sor nem mentődik.", "error");
  }
  try {
    const p = await (await api("/api/project/animals", { method: "PUT", body: JSON.stringify({ csv_text: rowsToCsv() }) })).json();
    applyProject(p, true);
    if (!missing) setStatus("stAnimals", "Mentve.", "ok");
  } catch (err) {
    setStatus("stAnimals", err.message, "error");
  }
}, 600);

/* ---------------------------------------------------------------- preparation */
function updatePrepAvailability() {
  const has = Boolean(state.project);
  $("needProject").classList.toggle("hidden", has);
  for (const id of ["btnCards", "selCardTest", "selCardSession", "inpCardAnimals",
    "selNameTest", "selNameSession", "inpNameAnimal", "inpNameTrial"]) {
    $(id).disabled = !has;
  }
  if (!has) $("outName").textContent = "Előbb nyiss meg egy projektet.";
}

const updateCardPreview = debounce(() => {
  const only = splitList($("inpCardAnimals").value).map((x) => x.toUpperCase());
  const first = state.rows.find((r) => isIncluded(r) && (r.Egyed_ID || "").trim()
    && (!only.length || only.includes(r.Egyed_ID.toUpperCase())));
  const q = new URLSearchParams({
    animal: first ? first.Egyed_ID : "A1",
    group: first ? (first.Csoport || "") : "Kontroll",
    test: $("selCardTest").value || "letra",
    session: $("selCardSession").value || "",
  });
  $("imgCard").src = `/api/prep/card-preview.svg?${q}`;
}, 200);

function arucoIds() {
  const custom = splitList($("inpArucoIds").value).map(Number).filter((n) => Number.isInteger(n) && n >= 0);
  if (custom.length) return custom;
  const p = state.presets[$("selArucoPreset").value];
  return p ? p.ids : [];
}

const updateMarkerPreview = debounce(() => {
  const ids = arucoIds();
  const dict = $("selArucoDict").value || "DICT_4X4_50";
  const strip = $("markerStrip");
  strip.innerHTML = "";
  for (const id of ids.slice(0, 6)) {
    const fig = el("figure");
    fig.append(
      el("img", { src: `/api/prep/aruco-preview.svg?marker_id=${id}&dictionary=${encodeURIComponent(dict)}`, alt: `ArUco marker ${id}` }),
      el("span", { textContent: `ID ${id}` }),
    );
    strip.appendChild(fig);
  }
  const size = Number($("inpArucoSize").value) || 25;
  $("markerCaption").textContent = ids.length
    ? `${ids.length} marker, ${size} mm-es oldallal${ids.length > 6 ? " (az első 6 látszik)" : ""}.`
    : "Válassz készletet, vagy adj meg azonosítókat.";
}, 150);

const updateFilename = debounce(async () => {
  if (!state.project) return;
  const animal = $("inpNameAnimal").value.trim();
  if (!animal) {
    $("outName").textContent = "Add meg az állatot.";
    setStatus("stName", "");
    return;
  }
  try {
    const r = await (await api("/api/prep/filename", {
      method: "POST",
      body: JSON.stringify({
        test: $("selNameTest").value, session: $("selNameSession").value, animal, trial: Number($("inpNameTrial").value) || 1,
      }),
    })).json();
    $("outName").textContent = r.filename;
    setStatus("stName", "");
  } catch (err) {
    setStatus("stName", err.message, "error");
  }
}, 200);

/* ---------------------------------------------------------------- backup */
const bkState = { data: null };

function fmtWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  const t = d.toLocaleTimeString("hu-HU", { hour: "2-digit", minute: "2-digit" });
  return today ? `ma ${t}` : `${d.toLocaleDateString("hu-HU")} ${t}`;
}

function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "kB", "MB", "GB"];
  const i = Math.min(u.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  return `${(n / 1024 ** i).toFixed(i ? 1 : 0).replace(".", ",")} ${u[i]}`;
}

function renderBackup(d) {
  bkState.data = d;
  const last = d.last && d.last.project === (state.project && state.project.folder) ? d.last : null;
  $("bkWhere").textContent = `Ide ment: ${d.this_project || d.root}`;
  $("bkLast").textContent = !d.enabled ? "Az automatikus mentés ki van kapcsolva."
    : d.running ? "Mentés folyamatban…"
      : last ? `Utolsó mentés: ${fmtWhen(last.time)} – ${last.copied ? `${last.copied} új vagy módosult fájl (${fmtBytes(last.bytes)})` : "minden naprakész volt"}.`
        : "Még nem volt mentés.";
  if (document.activeElement !== $("inpBackupDir")) $("inpBackupDir").value = d.custom || "";
  $("inpBackupDir").placeholder = `alapból: ${d.default_root}`;
  $("chkBackupOn").checked = d.enabled;
  $("chkBackupVideos").checked = d.videos;
  if (d.error) setStatus("stBackup", `A mentés nem sikerült: ${d.error}`, "error");
  $("footBackup").textContent = !d.enabled ? "kikapcsolva" : d.error ? "hiba" : last ? fmtWhen(last.time) : "–";
  $("footBackup").title = d.this_project || d.root;
  const body = $("tblBackups").tBodies[0];
  body.innerHTML = "";
  $("bkNone").classList.toggle("hidden", d.backups.length > 0);
  for (const b of d.backups) {
    const tr = el("tr");
    const btn = el("button", { type: "button", className: "btn", textContent: "Visszaállítás…" });
    btn.addEventListener("click", () => restoreBackup(b));
    const td = el("td");
    td.appendChild(btn);
    tr.append(el("td", { textContent: b.code ? `${b.name} (${b.code})` : b.name }), el("td", { textContent: fmtWhen(b.last) || "–" }),
      el("td", { className: "dim", textContent: b.old_versions.length ? b.old_versions.join(", ") : "–" }), td);
    body.appendChild(tr);
  }
}

async function loadBackup() {
  try {
    renderBackup(await (await api("/api/backup")).json());
  } catch (err) {
    setStatus("stBackup", err.message, "error");
  }
}

async function saveBackupSettings(values) {
  try {
    renderBackup(await (await api("/api/backup/settings", { method: "PUT", body: JSON.stringify(values) })).json());
    setStatus("stBackup", "Beállítás mentve.", "ok");
  } catch (err) {
    setStatus("stBackup", err.message, "error");
  }
}

async function restoreBackup(b) {
  try {
    const target = await browse("folder", "Válassz egy új, üres mappát a visszaállított projektnek");
    if (!target) return;
    const r = await (await api("/api/backup/restore", { method: "POST", body: JSON.stringify({ backup: b.folder, target }) })).json();
    applyProject(r.project);
    setStatus("stBackup", `Visszaállítva ide: ${r.project.folder} (${r.files} fájl). Ez a projekt van most megnyitva.`, "ok");
    loadBackup();
  } catch (err) {
    setStatus("stBackup", err.message, "error");
  }
}

function bindBackup() {
  $("btnBackupNow").addEventListener("click", async () => {
    setStatus("stBackup", "Mentés…");
    try {
      renderBackup(await (await api("/api/backup/run", { method: "POST" })).json());
      setStatus("stBackup", "Mentve.", "ok");
    } catch (err) {
      setStatus("stBackup", err.message, "error");
    }
  });
  $("btnBackupBrowse").addEventListener("click", async () => {
    try {
      const p = await browse("folder", "Válaszd ki a mentési mappát");
      if (p) saveBackupSettings({ folder: p });
    } catch (err) {
      setStatus("stBackup", err.message, "error");
    }
  });
  $("btnBackupDefault").addEventListener("click", () => saveBackupSettings({ folder: "" }));
  $("inpBackupDir").addEventListener("change", () => saveBackupSettings({ folder: $("inpBackupDir").value }));
  $("chkBackupOn").addEventListener("change", () => saveBackupSettings({ enabled: $("chkBackupOn").checked }));
  $("chkBackupVideos").addEventListener("change", () => saveBackupSettings({ videos: $("chkBackupVideos").checked }));
  setInterval(() => {
    if (state.project && !document.hidden) loadBackup();
  }, 20000);
}

/* ---------------------------------------------------------------- native pickers */
async function browse(kind, title, extensions = []) {
  const r = await (await api("/api/dialog", { method: "POST", body: JSON.stringify({ kind, title, extensions }) })).json();
  return r.path;
}

/* ---------------------------------------------------------------- calibration */
const cal = { setup: null, saved: [], video: null, exts: [] };

function fmtNum(v, digits = 1) {
  return v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(digits).replace(".", ",");
}

function factsHtml(box, items) {
  box.innerHTML = "";
  for (const [k, v, cls] of items) {
    const d = el("div");
    const dt = el("dt", { textContent: k });
    const dd = el("dd", { textContent: v });
    if (cls) dd.className = cls;
    d.append(dt, dd);
    box.appendChild(d);
  }
}

function markerRow(m = { id: "", x_mm: "", y_mm: "" }) {
  const tr = el("tr");
  for (const [key, ph] of [["id", "pl. 0"], ["x_mm", "pl. 12"], ["y_mm", "pl. -20"]]) {
    const td = el("td");
    const inp = el("input", { type: "text", inputMode: "decimal", value: m[key] === "" ? "" : String(m[key]), placeholder: ph });
    inp.dataset.key = key;
    inp.setAttribute("aria-label", key === "id" ? "Marker ID" : `${key.replace("_mm", "")} (mm)`);
    inp.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      const rows = [...$("tblMarkers").tBodies[0].rows];
      const r = rows.indexOf(tr) + (e.key === "ArrowUp" ? -1 : 1);
      if (r < 0) return;
      e.preventDefault();
      if (r >= rows.length && e.key === "Enter") $("btnAddMarker").click();
      const target = $("tblMarkers").tBodies[0].rows[r];
      if (target) target.querySelector(`[data-key="${key}"]`).focus();
    });
    td.appendChild(inp);
    tr.appendChild(td);
  }
  const tdDel = el("td", { className: "col-del" });
  const del = el("button", { type: "button", className: "icon-btn", textContent: "×", tabIndex: -1 });
  del.setAttribute("aria-label", "Marker törlése");
  del.addEventListener("click", () => tr.remove());
  tdDel.appendChild(del);
  tr.appendChild(tdDel);
  return tr;
}

function renderCalib(data) {
  cal.setup = data.setup;
  cal.saved = data.saved;
  cal.exts = data.video_exts;
  const m = data.model;
  $("modelSummary").innerHTML = "";
  for (const [n, label] of [[m.rung_count, "fok"], [`${fmtNum(m.length_mm, 0)} mm`, "hosszú létra"], [m.source === "projekt" ? "saját" : "alapértelmezett", "létramodell"]]) {
    const s = el("span");
    s.append(el("b", { textContent: String(n) }), ` ${label}`);
    $("modelSummary").appendChild(s);
  }
  const body = $("tblMarkers").tBodies[0];
  body.innerHTML = "";
  for (const mk of data.setup.markers) body.appendChild(markerRow(mk));
  $("inpMarkerSize").value = data.setup.marker_size_mm;
  if ($("selCalDict").options.length) $("selCalDict").value = data.setup.dictionary;
  renderSaved();
  updateGates();
}

function renderSaved() {
  const body = $("tblSaved").tBodies[0];
  body.innerHTML = "";
  $("secSaved").classList.toggle("hidden", !cal.saved.length);
  for (const s of cal.saved) {
    const tr = body.insertRow();
    tr.insertCell().textContent = s.video || s.file;
    tr.insertCell().textContent = s.rms_mm === null || s.rms_mm === undefined ? "–" : `${fmtNum(s.rms_mm, 2)} mm`;
    const cam = tr.insertCell();
    cam.textContent = s.moved === true ? "elmozdult" : (s.moved === false ? "stabil" : "nem ellenőrzött");
    cam.className = s.moved === true ? "badge-warn" : (s.moved === false ? "badge-ok" : "");
    tr.insertCell().textContent = (s.created || "").replace("T", " ");
  }
}

async function loadCalib() {
  if (!state.project) return;
  try {
    renderCalib(await (await api("/api/calib")).json());
  } catch (err) {
    setStatus("stMarkers", err.message, "error");
  }
}

function readMarkers() {
  const out = [];
  for (const tr of $("tblMarkers").tBodies[0].rows) {
    const v = Object.fromEntries([...tr.querySelectorAll("input")].map((i) => [i.dataset.key, i.value.trim().replace(",", ".")]));
    if (!v.id && !v.x_mm && !v.y_mm) continue;
    if ([v.id, v.x_mm, v.y_mm].some((x) => x === "" || Number.isNaN(Number(x)))) throw new Error("Minden markernél add meg az azonosítót és a két koordinátát számmal.");
    out.push({ id: Number(v.id), x_mm: Number(v.x_mm), y_mm: Number(v.y_mm) });
  }
  return out;
}

const refreshFrame = debounce(async () => {
  if (!cal.video) return;
  const t = Number($("rngTime").value);
  $("outTime").textContent = `${fmtNum(t, 1)} s`;
  const fig = $("imgFrame").parentElement;
  fig.classList.add("loading");
  const q = new URLSearchParams({ path: cal.video.path, t_s: String(t) });
  $("imgFrame").onload = () => fig.classList.remove("loading");
  $("imgFrame").onerror = () => fig.classList.remove("loading");
  $("imgFrame").src = `/api/calib/frame.jpg?${q}`;
  try {
    const r = await (await api("/api/calib/detect", { method: "POST", body: JSON.stringify({ path: cal.video.path, t_s: t }) })).json();
    const f = r.fit;
    factsHtml($("fitFacts"), [
      ["Felismert markerek", f.found_ids.length ? f.found_ids.join(", ") : "nincs"],
      ["Felhasznált", f.used_ids.length ? f.used_ids.join(", ") : "–"],
      ["Pontosság (átlag)", f.rms_mm === null ? "–" : `${fmtNum(f.rms_mm, 2)} mm`, f.ok ? "badge-ok" : "badge-warn"],
      ["Legnagyobb eltérés", f.max_err_mm === null ? "–" : `${fmtNum(f.max_err_mm, 2)} mm`],
      ["Ellenőrző hiba (kihagyott markerek)", f.check_rms_mm === null || f.check_rms_mm === undefined ? "– (legalább 3 marker kell)"
        : `${fmtNum(f.check_rms_mm, 2)} mm (${f.check_markers} marker)`, f.check_rms_mm > 2.5 ? "badge-warn" : ""],
      ["Felbontás a fokoknál", f.px_per_mm === null ? "–" : `${fmtNum(f.px_per_mm, 2)} px/mm`],
      ["Átlagolt képkockák", String(f.frames_used || 1)],
    ]);
    const unknown = f.unknown_ids.length ? ` A ${f.unknown_ids.join(", ")} azonosítójú marker nincs a táblázatban.` : "";
    setStatus("stFit", (f.message.charAt(0).toUpperCase() + f.message.slice(1)) + "." + unknown, f.ok && f.message === "rendben" ? "ok" : (f.ok ? "" : "error"));
    $("btnSaveCalib").disabled = !f.ok;
  } catch (err) {
    setStatus("stFit", err.message, "error");
    $("btnSaveCalib").disabled = true;
  }
}, 250);

async function loadVideo(path) {
  setStatus("stVideo", "Betöltés, ID-kártya keresése…");
  try {
    const r = await (await api("/api/calib/video", { method: "POST", body: JSON.stringify({ path }) })).json();
    cal.video = r.video;
    const v = r.video;
    const items = [
      ["Fájl", v.name], ["Felbontás", `${v.width} × ${v.height}`], ["Képkocka/s", fmtNum(v.fps, 0)],
      ["Hossz", `${fmtNum(v.duration_s, 1)} s`],
    ];
    if (r.id_card.found) {
      const c = r.id_card.card;
      const known = state.rows.some((r) => (r.Egyed_ID || "").toUpperCase() === c.animal.toUpperCase());
      items.push(["ID-kártya", `${c.animal} · ${c.test} · ${c.time}${known ? "" : " (nincs az állattáblában)"}`, known ? "badge-ok" : "badge-warn"]);
    } else {
      items.push(["ID-kártya", "nem található", "badge-warn"]);
    }
    factsHtml($("videoFacts"), items);
    $("videoFacts").classList.remove("hidden");
    setStatus("stVideo", "");
    $("secMeasure").classList.remove("hidden");
    $("rngTime").max = String(Math.max(0, v.duration_s - 0.1));
    $("rngTime").value = String(Math.min(v.duration_s / 2, Math.max(0, v.duration_s - 0.1)));
    setStatus("stCalib", "");
    refreshFrame();
  } catch (err) {
    setStatus("stVideo", err.message, "error");
  }
}

/* ---------------------------------------------------------------- startup */
async function loadHealth() {
  try {
    const h = await (await api("/api/health")).json();
    $("footVersion").textContent = `v${h.version}`;
    $("footDevice").textContent = h.device.label;
    $("footDevice").title = h.device.label;
    if ($("homeStatDevice")) $("homeStatDevice").textContent = h.device.label;
    fillSelect($("selArucoDict"), h.aruco_dictionaries.map((d) => ({ value: d, label: d })));
    fillSelect($("selCalDict"), h.aruco_dictionaries.map((d) => ({ value: d, label: d })));
    if (cal.setup) $("selCalDict").value = cal.setup.dictionary;
    state.presets = h.aruco_presets;
    fillSelect($("selArucoPreset"), Object.entries(h.aruco_presets).map(([k, p]) => ({ value: k, label: p.label })));
    updateMarkerPreview();
  } catch (_) {
    $("footDevice").textContent = "nem elérhető";
  }
}


/* ---------------------------------------------------------------- recording */
const rc = { status: null, timer: null, liveOn: false, camIndex: null, remote: false, remoteLiveOn: false, wakeLock: null, lastSelKey: "" };

function fillRecAnimals() {
  const ids = state.rows.filter((r) => (r.Egyed_ID || "").trim() && isIncluded(r) && animalStatus(r) === "el").map((r) => r.Egyed_ID.trim());
  const items = ids.map((a) => ({ value: a, label: a }));
  fillSelect($("selRecAnimal"), items);
  if ($("selRemAnimal")) fillSelect($("selRemAnimal"), items);
}

function fmtDuration(s) {
  const t = Math.round(Number(s) || 0);
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

function syncSelectVal(id, val) {
  const sel = $(id);
  if (!sel || !val || document.activeElement === sel) return;
  if ([...sel.options].some((o) => o.value === val)) sel.value = val;
}

async function requestWakeLock() {
  if (!rc.remote || rc.wakeLock || !navigator.wakeLock) return;
  try { rc.wakeLock = await navigator.wakeLock.request("screen"); } catch (_) { /* optional */ }
}

function releaseWakeLock() {
  if (!rc.wakeLock) return;
  try { rc.wakeLock.release(); } catch (_) { /* ignore */ }
  rc.wakeLock = null;
}

function setRemoteMode(on) {
  rc.remote = Boolean(on);
  const page = $("page-felvetel");
  if (page) page.classList.toggle("remote-mode", rc.remote);
  if ($("recRemoteDeck")) $("recRemoteDeck").classList.toggle("hidden", !rc.remote);
  if ($("btnRecRemote")) $("btnRecRemote").setAttribute("aria-pressed", String(rc.remote));
  if (rc.remote) {
    requestWakeLock();
    pollRec();
  } else {
    releaseWakeLock();
  }
  if (rc.status) renderRec(rc.status);
}

async function pushRecSelection(fromRemote = false) {
  if (!state.project) return;
  const animal = $(fromRemote ? "selRemAnimal" : "selRecAnimal").value;
  const test = $(fromRemote ? "selRemTest" : "selRecTest").value;
  const session = $(fromRemote ? "selRemSession" : "selRecSession").value;
  syncSelectVal(fromRemote ? "selRecAnimal" : "selRemAnimal", animal);
  syncSelectVal(fromRemote ? "selRecTest" : "selRemTest", test);
  syncSelectVal(fromRemote ? "selRecSession" : "selRemSession", session);
  rc.lastSelKey = `${animal}|${test}|${session}`;
  try {
    renderRec(await (await api("/api/record/selection", { method: "PUT", body: JSON.stringify({ animal, test, session }) })).json());
  } catch (_) { /* ignore */ }
}

function renderQualityList(ql, st) {
  ql.innerHTML = "";
  for (const c of (st.quality && st.quality.checks) || []) {
    const li = el("li");
    li.dataset.state = c.state;
    li.append(el("b", { textContent: `${c.label}:` }), document.createTextNode(` ${c.text}`));
    ql.appendChild(li);
  }
}

function renderLiveAiList(bar, s, la) {
  bar.classList.toggle("hidden", !s.live_analysis);
  bar.innerHTML = "";
  if (!s.live_analysis) return;
  const addPill = (text, stateVal) => {
    const li = el("li", { textContent: text });
    li.dataset.state = stateVal;
    bar.appendChild(li);
  };
  if (la.error) {
    addPill(`Élő AI: ${la.error}`, "bad");
  } else {
    addPill(la.ready ? "Élő AI: aktív" : "Élő AI: várakozás", la.ready ? "ok" : "warn");
    addPill(la.mouse_detected ? "Egér: látható" : "Egér: keresés…", la.mouse_detected ? "active" : "warn");
    if (la.spine_deg !== null && la.spine_deg !== undefined) addPill(`Gerinc: ${la.spine_deg}°`, "ok");
    if (la.mode === "ladder") addPill(`Mélynyúlás (becsült): ${la.dips_est || 0}`, la.paw_dip ? "bad" : "ok");
    if (la.ai_fps > 0) addPill(`Sebesség: ${la.ai_fps} fps`, "ok");
  }
}

function renderRec(st) {
  rc.status = st;
  const on = st.state !== "off";
  const recording = st.state === "recording";
  const sel = st.selection || {};
  const selKey = `${sel.animal || ""}|${sel.test || ""}|${sel.session || ""}`;
  if (selKey !== "||" && selKey !== rc.lastSelKey) {
    rc.lastSelKey = selKey;
    for (const id of ["selRecAnimal", "selRemAnimal"]) syncSelectVal(id, sel.animal);
    for (const id of ["selRecTest", "selRemTest"]) syncSelectVal(id, sel.test);
    for (const id of ["selRecSession", "selRemSession"]) syncSelectVal(id, sel.session);
  }
  $("btnCamStop").classList.toggle("hidden", !on);
  for (const id of ["btnFindCameras", "selCamSize", "selCamFps"]) $(id).disabled = recording;
  for (const c of document.querySelectorAll(".cam-card")) {
    c.disabled = recording;
    c.setAttribute("aria-checked", String(on && Number(c.dataset.index) === rc.camIndex));
  }
  for (const id of ["secLive", "secManual"]) $(id).classList.toggle("hidden", !on);
  const wantDesktopLive = on && !rc.remote;
  const wantRemoteLive = on && rc.remote;
  if (wantDesktopLive && !rc.liveOn) {
    $("imgLive").src = `/api/record/stream.mjpg?t=${Date.now()}`;
    rc.liveOn = true;
  } else if (!wantDesktopLive && rc.liveOn) {
    $("imgLive").removeAttribute("src");
    rc.liveOn = false;
  }
  if ($("imgRemoteLive")) {
    if (wantRemoteLive && !rc.remoteLiveOn) {
      $("imgRemoteLive").src = `/api/record/stream.mjpg?t=${Date.now()}`;
      rc.remoteLiveOn = true;
    } else if (!wantRemoteLive && rc.remoteLiveOn) {
      $("imgRemoteLive").removeAttribute("src");
      rc.remoteLiveOn = false;
    }
  }
  $("recState").dataset.state = st.state;
  $("recMessage").textContent = st.message || "";
  $("recWarning").textContent = st.warning || "";
  const unk = st.unknown_animal || "";
  $("recUnknown").classList.toggle("hidden", !unk);
  if (unk && $("recUnknownId").textContent !== unk) {
    $("recUnknownId").textContent = unk;
    $("inpUnknownGroup").value = "";
  }
  $("btnWatch").textContent = st.watching ? "Kártyafigyelés leállítása" : "Kártyafigyelés indítása";
  $("btnWatch").classList.toggle("btn-primary", !st.watching);
  $("btnRecStop").disabled = !recording;
  $("btnRecReference").classList.toggle("hidden", Boolean(st.settings && st.settings.moving_camera));
  const s = st.settings || {};
  $("chkRecLiveAi").checked = Boolean(s.live_analysis);
  if (s.live_mode) $("selRecLiveMode").value = s.live_mode;
  $("chkRecAutoAnalyze").checked = Boolean(s.auto_analyze);
  $("rowRecLiveMode").classList.toggle("hidden", !$("chkRecLiveAi").checked);
  if (on && st.width && st.fps) {
    const reqFps = Number(st.requested_fps || st.fps);
    $("camFpsHint").textContent = (reqFps >= 55 && Number(st.fps) < 40)
      ? `Aktív jel: ${st.width} × ${st.height} @ ${st.fps} fps (a telefonos Continuity Camera / USB-kamera hardveresen 30 fps-re van korlátozva; 60/120 fps-hez USB kamera 720p módban vagy telefonos nagy sebességű felvétel importja javasolt).`
      : `Aktív jel: ${st.width} × ${st.height} @ ${st.fps} fps`;
  }
  renderQualityList($("recQuality"), st);
  const la = st.live_analysis || {};
  renderLiveAiList($("recLiveAiStatus"), s, la);
  if ($("remQuality")) renderQualityList($("remQuality"), st);
  if ($("remLiveAi")) renderLiveAiList($("remLiveAi"), s, la);
  const autoMsg = $("recAutoJobMsg");
  autoMsg.classList.toggle("hidden", !st.last_auto_job);
  autoMsg.textContent = st.last_auto_job ? `Automatikus elemzés sorba állítva: ${st.last_auto_job}` : "";
  $("btnRecStop").classList.toggle("btn-primary", recording);
  const r = st.recording;
  $("recFacts").classList.toggle("hidden", !r);
  if (r) {
    factsHtml($("recFacts"), [
      ["Fájl", r.file.split(/[\\/]/).pop()], ["Állat", r.animal], ["Teszt", TEST_LABELS[r.test] || r.test],
      ["Hossz", fmtDuration(r.seconds)], ["Indító", r.trigger],
    ]);
  }
  if ($("recRemoteDeck")) {
    $("remCamOff").classList.toggle("hidden", on);
    $("remStateText").textContent = st.message || "";
    $("remDot").style.background = recording ? "var(--danger)" : (on ? "var(--accent)" : "var(--text-dim)");
    $("remTimer").textContent = r ? fmtDuration(r.seconds) : "0:00";
    $("remTimer").dataset.recording = String(recording);
    const btnRec = $("btnRemRecord");
    btnRec.disabled = !on;
    btnRec.dataset.recording = String(recording);
    btnRec.textContent = recording ? "■ Felvétel leállítása" : "● Felvétel indítása";
    $("btnRemWatch").setAttribute("aria-pressed", String(Boolean(st.watching)));
    $("btnRemWatch").disabled = !on;
    $("btnRemLiveAi").setAttribute("aria-pressed", String(Boolean(s.live_analysis)));
    $("btnRemLiveAi").disabled = !on;
    $("btnRemAutoAna").setAttribute("aria-pressed", String(Boolean(s.auto_analyze)));
    $("btnRemAutoAna").disabled = !on;
  }
  const hist = st.history || [];
  $("secRecHistory").classList.toggle("hidden", !hist.length);
  const body = $("tblRecHistory").tBodies[0];
  body.innerHTML = "";
  for (const h of hist) {
    const tr = el("tr");
    for (const v of [h.file.split(/[\\/]/).pop(), h.animal, h.session, fmtDuration(h.seconds), h.trigger, h.stop_reason]) tr.appendChild(el("td", { textContent: v }));
    tr.appendChild(el("td", { className: h.quality ? "state-unknown" : "", textContent: h.quality || "rendben" }));
    body.appendChild(tr);
  }
  updateGates();
}

async function pollRec() {
  clearTimeout(rc.timer);
  try {
    renderRec(await (await api("/api/record/status")).json());
  } catch (_) { /* server busy: try again */ }
  const onPage = $("page-felvetel") && !$("page-felvetel").classList.contains("hidden");
  if ((rc.status && rc.status.state !== "off") || onPage) {
    rc.timer = setTimeout(pollRec, rc.status && rc.status.state !== "off" ? 500 : 1500);
  }
}

function recSettingsBody() {
  return {
    stop_on_same_card: $("chkRecSameStop").checked,
    moving_camera: $("chkRecMoving").checked,
    max_seconds: Math.max(1, Number($("inpRecMax").value) || 10) * 60,
    live_analysis: $("chkRecLiveAi").checked,
    live_mode: $("selRecLiveMode").value,
    auto_analyze: $("chkRecAutoAnalyze").checked,
  };
}

// Opens the chosen camera as a live preview; the card search waits for the assistant.
async function startPreview(index) {
  const [w, h] = $("selCamSize").value.split("x").map(Number);
  rc.camIndex = index;
  setStatus("stCamera", "Kamera megnyitása…");
  try {
    const body = { index, width: w, height: h, fps: Number($("selCamFps").value), watch: false, ...recSettingsBody() };
    rc.liveOn = false; // a new camera needs a new stream
    renderRec(await (await api("/api/record/camera", { method: "POST", body: JSON.stringify(body) })).json());
    setStatus("stCamera", "");
    pollRec();
  } catch (err) {
    setStatus("stCamera", err.message, "error");
    pollRec();
  }
}

function renderCameras(cameras) {
  const grid = $("camGrid");
  grid.innerHTML = "";
  for (const c of cameras) {
    const card = el("button", { type: "button", className: "cam-card" });
    card.dataset.index = String(c.index);
    card.setAttribute("role", "radio");
    card.setAttribute("aria-checked", "false");
    const img = el("img", { src: c.thumb, alt: `${c.label} képe a kereséskor` });
    const label = el("span", { textContent: c.label });
    const size = el("small", { textContent: `${c.width} × ${c.height}${c.max_fps >= 60 ? ` · max ${c.max_fps} fps` : ""}` });
    card.append(img, label, size);
    card.addEventListener("click", () => startPreview(c.index));
    grid.appendChild(card);
  }
}

function bindRecording() {
  $("btnFindCameras").addEventListener("click", async () => {
    setStatus("stCamera", "Kamerák keresése…");
    try {
      if (rc.status && rc.status.state !== "off") {
        await api("/api/record/camera", { method: "DELETE" }); // a camera in use cannot be probed
        await pollRec();
      }
      const { cameras } = await (await api("/api/record/cameras")).json();
      renderCameras(cameras);
      setStatus("stCamera", cameras.length ? "Kattints arra a kamerára, amelyikkel felveszel." : "Nem található kamera. Csatlakoztasd, és engedélyezd a kamerahozzáférést.", cameras.length ? "" : "error");
      if (cameras.length === 1) startPreview(cameras[0].index);
    } catch (err) {
      setStatus("stCamera", err.message, "error");
    }
  });
  $("selCamFps").addEventListener("change", () => {
    const fps = Number($("selCamFps").value);
    if (fps >= 120) {
      if ($("selCamSize").value === "1920x1080" || $("selCamSize").value === "3840x2160") $("selCamSize").value = "1280x720";
      $("camFpsHint").textContent = "120 fps módban a 720p/480p felbontás ajánlott a stabil képsebességhez (ha a kamera támogatja).";
    } else if (!rc.status || rc.status.state === "off") {
      $("camFpsHint").textContent = "";
    }
    if (rc.status && rc.status.state !== "off" && rc.camIndex !== null) startPreview(rc.camIndex);
  });
  $("selCamSize").addEventListener("change", () => {
    if (rc.status && rc.status.state !== "off" && rc.camIndex !== null) startPreview(rc.camIndex);
  });
  $("chkRecLiveAi").addEventListener("change", () => {
    $("rowRecLiveMode").classList.toggle("hidden", !$("chkRecLiveAi").checked);
  });
  $("btnCamStop").addEventListener("click", async () => {
    try {
      await api("/api/record/camera", { method: "DELETE" });
    } catch (err) {
      setStatus("stCamera", err.message, "error");
    }
    pollRec();
  });
  for (const id of ["chkRecSameStop", "inpRecMax", "chkRecMoving", "chkRecLiveAi", "selRecLiveMode", "chkRecAutoAnalyze"]) {
    $(id).addEventListener("change", async () => {
      if (!rc.status || rc.status.state === "off") return;
      try {
        renderRec(await (await api("/api/record/settings", { method: "POST", body: JSON.stringify(recSettingsBody()) })).json());
      } catch (err) {
        setStatus("stCamera", err.message, "error");
      }
    });
  }
  $("btnWatch").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/watch", { method: "POST", body: JSON.stringify({ on: !rc.status.watching }) })).json());
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecReference").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/reference", { method: "POST" })).json());
      setStatus("stRecManual", "A mostani látkép a viszonyítási alap.", "ok");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecStop").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/stop", { method: "POST" })).json());
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecManual").addEventListener("click", async () => {
    const body = { animal: $("selRecAnimal").value, test: $("selRecTest").value, session: $("selRecSession").value };
    try {
      renderRec(await (await api("/api/record/start", { method: "POST", body: JSON.stringify(body) })).json());
      setStatus("stRecManual", "");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  for (const id of ["selRecAnimal", "selRecTest", "selRecSession"]) {
    $(id).addEventListener("change", () => pushRecSelection(false));
  }
  if ($("btnRecRemote")) {
    $("btnRecRemote").addEventListener("click", () => setRemoteMode(!rc.remote));
    $("btnRemExit").addEventListener("click", () => setRemoteMode(false));
    $("btnRemStartCam").addEventListener("click", () => startPreview(rc.camIndex !== null ? rc.camIndex : 0));
    for (const id of ["selRemAnimal", "selRemTest", "selRemSession"]) {
      $(id).addEventListener("change", () => pushRecSelection(true));
    }
    const stepAnimal = (delta) => {
      const sel = $("selRemAnimal");
      if (!sel || !sel.options.length) return;
      const cur = sel.selectedIndex < 0 ? 0 : sel.selectedIndex;
      sel.selectedIndex = (cur + delta + sel.options.length) % sel.options.length;
      pushRecSelection(true);
    };
    $("btnRemPrevAnimal").addEventListener("click", () => stepAnimal(-1));
    $("btnRemNextAnimal").addEventListener("click", () => stepAnimal(1));
    $("btnRemRecord").addEventListener("click", async () => {
      const recording = rc.status && rc.status.state === "recording";
      setStatus("stRem", "");
      try {
        if (recording) {
          renderRec(await (await api("/api/record/stop", { method: "POST" })).json());
        } else {
          const body = { animal: $("selRemAnimal").value, test: $("selRemTest").value, session: $("selRemSession").value };
          renderRec(await (await api("/api/record/start", { method: "POST", body: JSON.stringify(body) })).json());
        }
      } catch (err) {
        setStatus("stRem", err.message, "error");
      }
    });
    $("btnRemWatch").addEventListener("click", () => $("btnWatch").click());
    $("btnRemLiveAi").addEventListener("click", () => {
      $("chkRecLiveAi").checked = !$("chkRecLiveAi").checked;
      $("chkRecLiveAi").dispatchEvent(new Event("change"));
    });
    $("btnRemAutoAna").addEventListener("click", () => {
      $("chkRecAutoAnalyze").checked = !$("chkRecAutoAnalyze").checked;
      $("chkRecAutoAnalyze").dispatchEvent(new Event("change"));
    });
  }
}

/* ---------------------------------------------------------------- analysis */
const an = { items: [], sources: [], kinds: {}, selected: new Set(), timer: null, jobs: [], loaded: false, missing: [], engineTimer: null };
const STATUS_LABELS = { "új": ["Még nem elemzett", "state-new"], elemezve: ["Elemezve", "state-done"], ismeretlen: ["Ismeretlen állat", "state-unknown"] };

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
      ? "A program a beépített MouseAnalyzer-elemzőkkel dolgozik, külön telepítés nélkül."
      : "A program most egy külön MouseAnalyzer mappát használ a beépített elemzők helyett.";
  } else {
    $("engineLead").textContent = "A beépített elemző hiányzik ebből a telepítésből. Töltsd le újra a programot, vagy adj meg egy MouseAnalyzer mappát lent.";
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
  try {
    renderVideos(await (await api("/api/analysis/videos")).json());
  } catch (err) {
    setStatus("stVideos", err.message, "error");
  }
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
    li.appendChild(del);
    ul.appendChild(li);
  }
}

function renderVideos(r) {
  an.items = r.items;
  an.sources = r.sources;
  an.kinds = r.kinds;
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
  if ($("foldVideoImport") && (!r.items || !r.items.length)) $("foldVideoImport").open = true;
}

function visibleVideos() {
  const t = $("selVidTest").value;
  const s = $("selVidSession").value;
  const st = $("selVidStatus").value;
  return an.items.filter((i) => (!t || i.test === t) && (!s || i.session === s) && (!st || i.status === st));
}

function renderVideoTable() {
  const rows = visibleVideos();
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
    const tdName = el("td", { className: "mono", textContent: it.name, title: it.path });
    tr.appendChild(tdName);
    tr.appendChild(el("td", { textContent: it.animal || "–" }));
    tr.appendChild(el("td", { textContent: it.test ? TEST_LABELS[it.test] || it.test : "–" }));
    tr.appendChild(el("td", { textContent: it.session ? sessionLabel(it.session) : "–" }));
    tr.appendChild(el("td", { textContent: it.status === "ismeretlen" ? "–" : `p${it.trial}` }));
    tr.appendChild(el("td", { className: "dim", textContent: it.how || "–" }));
    const [label, cls] = STATUS_LABELS[it.status] || [it.status, ""];
    const tdS = el("td", { className: cls, textContent: it.warning ? `${label} · ${it.warning}` : label });
    tr.appendChild(tdS);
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
  const box = $("vidSummary");
  box.innerHTML = "";
  for (const [n, t] of [[an.items.length, "videó"], [an.items.filter((i) => i.status === "új").length, "még nem elemzett"],
    [an.items.filter((i) => i.status === "ismeretlen").length, "ismeretlen állat"], [sel.length, "kijelölve"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  $("btnIdentify").disabled = unknown === 0;
  updateRunButton();
}

function updateRunButton() {
  const sel = an.items.filter((i) => an.selected.has(i.path));
  const unknown = sel.filter((i) => i.status === "ismeretlen").length;
  let why = "";
  if (!an.engine) why = "Nem található az elemző motor.";
  else if (an.missing && an.missing.length) why = "Előbb telepítsd az elemzéshez szükséges csomagokat (fent).";
  else if (!sel.length) why = "Jelöld ki az elemzendő videókat.";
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
  $("secJobs").classList.toggle("hidden", !r.jobs.length);
  const ol = $("lstJobs");
  const openLogs = new Set([...ol.querySelectorAll("details[open]")].map((d) => d.dataset.id));
  ol.innerHTML = "";
  for (const j of r.jobs) {
    const li = el("li", { className: "job" });
    li.dataset.state = j.state;
    const head = el("div", { className: "job-head" });
    head.appendChild(el("b", { textContent: `${j.kind_label} · ${sessionLabel(j.session)}` }));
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
  document.querySelector('.step[data-page="elemzes"] .step-state').textContent = r.busy ? "Elemzés fut" : STEP_INFO.elemzes.ready;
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
      loadVideos();
      loadResults();
    }
  } catch (_) { /* try again */ }
  if (busy) an.timer = setTimeout(pollJobs, 1500);
}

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
  pollJobs();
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
  $("btnRun").addEventListener("click", async () => {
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

/* ---------------------------------------------------------------- review */
const rv = { subjects: [], cur: null, decisions: {}, added: [], types: {}, codeOptions: [], idx: -1, suspectIdx: -1, stopAt: null, duration: 0, src: "",
  undo: [], blind: false, blindCodes: {} };

/* Undo (Ctrl/Cmd+Z): a snapshot of the review state before every change, per animal. */
function pushUndo() {
  if (!rv.cur) return;
  rv.undo.push({
    folder: rv.cur.folder,
    decisions: { ...rv.decisions },
    added: rv.added.map((a) => ({ ...a })),
    types: { ...rv.types },
    codes: reviewEvents().map((e) => [e.code, e.label]),
  });
  if (rv.undo.length > 100) rv.undo.shift();
}

function undoReview() {
  const snap = rv.undo.pop();
  if (!snap || !rv.cur || snap.folder !== rv.cur.folder) {
    rv.undo = [];
    setStatus("stReview", "Nincs mit visszavonni.");
    return;
  }
  rv.decisions = snap.decisions;
  rv.added = snap.added;
  rv.types = snap.types;
  reviewEvents().forEach((e, i) => {
    if (snap.codes[i]) [e.code, e.label] = snap.codes[i];
  });
  renderReview();
  saveReview();
  setStatus("stReview", "Visszavonva.", "ok");
}

/* Blind review: animal IDs and sessions hidden, animals in a random order under a code. */
function blindCode(folder) {
  if (!rv.blindCodes[folder]) {
    const used = new Set(Object.values(rv.blindCodes));
    let n = 0;
    do n = 1 + Math.floor(Math.random() * Math.max(99, 3 * rv.subjects.length)); while (used.has(n));
    rv.blindCodes[folder] = n;
    try { sessionStorage.setItem("mks-review-blind-codes", JSON.stringify(rv.blindCodes)); } catch (_) { /* storage unavailable */ }
  }
  return rv.blindCodes[folder];
}

function subjectTitle(x) {
  return rv.blind ? `Vak #${blindCode(x.folder)}` : x.animal;
}

function setReviewBlind(on) {
  rv.blind = !!on;
  try { localStorage.setItem("mks-review-blind", rv.blind ? "1" : ""); } catch (_) { /* storage unavailable */ }
  if ($("chkRevBlind")) $("chkRevBlind").checked = rv.blind;
  const sessField = $("selRevSession") && $("selRevSession").closest(".field");
  if (sessField) sessField.classList.toggle("hidden", rv.blind);
  if (rv.blind && $("selRevSession")) $("selRevSession").value = "";
  renderReviewSubjects();
  refreshCompareOptions();
  if (rv.cur) renderReviewHeading();
}

function renderReviewHeading() {
  const d = rv.cur;
  $("hRevSubject").textContent = rv.blind
    ? `${subjectTitle(d)} · ${TEST_LABELS[d.test] || d.test}`
    : `${d.animal} · ${TEST_LABELS[d.test] || d.test} · ${sessionLabel(d.session)}`;
}

const fmtT = (t) => `${Number(t).toFixed(2).replace(".", ",")} s`;

async function loadReviewSubjects() {
  try {
    const { subjects } = await (await api("/api/review/subjects")).json();
    rv.subjects = subjects;
    if (rv.cur && !subjects.some((x) => x.folder === rv.cur.folder)) {
      rv.cur = null;
      $("secReview").classList.add("hidden");
    }
    const tests = [...new Set(subjects.map((s) => s.test))];
    const sessions = [...new Set(subjects.map((s) => s.session))];
    fillSelect($("selRevTest"), [{ value: "", label: "Mind" }, ...tests.map((t) => ({ value: t, label: TEST_LABELS[t] || t }))]);
    fillSelect($("selRevSession"), [{ value: "", label: "Mind" }, ...sessions.map((k) => ({ value: k, label: sessionLabel(k) }))]);
    renderReviewSubjects();
    refreshCompareOptions();
  } catch (err) {
    setStatus("stReview", err.message, "error");
  }
}

function visibleReviewSubjects() {
  const t = $("selRevTest").value;
  const s = $("selRevSession").value;
  const st = $("selRevState").value;
  const rows = rv.subjects.filter((x) => (!t || x.test === t) && (!s || x.session === s)
    && (!st || (st === "open" ? x.open > 0 : x.open === 0)));
  if (rv.blind) rows.sort((a, b) => blindCode(a.folder) - blindCode(b.folder));
  return rows;
}

function renderReviewSubjects() {
  const rows = visibleReviewSubjects();
  const body = $("tblRevSubjects").tBodies[0];
  body.innerHTML = "";
  for (const x of rows) {
    const tr = el("tr", { tabIndex: 0 });
    if (rv.cur && rv.cur.folder === x.folder) tr.className = "current";
    for (const v of [subjectTitle(x), TEST_LABELS[x.test] || x.test, rv.blind ? "–" : sessionLabel(x.session), x.runs, x.found, x.open, x.confirmed, x.rejected, x.added]) {
      tr.appendChild(el("td", { textContent: String(v) }));
    }
    if (x.open) tr.children[5].className = "state-unknown";
    const open = () => openReview(x.folder);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
    body.appendChild(tr);
  }
  $("revEmpty").classList.toggle("hidden", rv.subjects.length > 0);
  $("tblRevSubjects").closest(".table-wrap").classList.toggle("hidden", !rv.subjects.length);
}

async function openReview(folder) {
  try {
    const d = await (await api(`/api/review/subject?folder=${encodeURIComponent(folder)}`)).json();
    rv.cur = d;
    rv.decisions = { ...d.decisions };
    rv.added = d.added.map((a) => ({ ...a }));
    rv.types = { ...(d.types || {}) };
    rv.codeOptions = d.code_options || [];
    rv.idx = -1;
    rv.suspectIdx = -1;
    rv.undo = [];
    $("revSaveBadge").textContent = "";
    delete $("revSaveBadge").dataset.state;
    $("secReview").classList.remove("hidden");
    renderReviewHeading();
    setReviewVideo(d);
    renderReview();
    renderReviewSubjects();
    renderHotpadEndpointPanel();
    renderHotpadBeepPanel();
    loadPose(d.folder);
    $("secReview").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    setStatus("stReview", err.message, "error");
  }
}

function setReviewVideo(d) {
  const v = $("vidReview");
  let src = "";
  let note = "";
  if (!d.video) note = "A videó nem található: a fájl azóta elköltözhetett. Az események így is átnézhetők, de lejátszás nélkül.";
  else if (d.preview_ready) src = `/api/review/video?folder=${encodeURIComponent(d.folder)}&preview=1`;
  else if (d.video_playable) src = `/api/review/video?folder=${encodeURIComponent(d.folder)}`;
  else if (d.preview_state === "fut") note = "Az előnézet készül, ez a videó hosszától függően néhány perc…";
  else note = d.preview_state || "Ezt a videóformátumot a böngésző nem tudja lejátszani. Készíts belőle előnézetet (egyszer kell).";
  if (src !== rv.src) {
    rv.src = src;
    if (src) v.src = src;
    else v.removeAttribute("src");
    v.load();
  }
  $("revNoVideo").classList.toggle("hidden", !note);
  $("revNoVideoText").textContent = note;
  $("btnPreview").classList.toggle("hidden", !d.video || d.preview_state === "fut");
  if (d.preview_state === "fut") setTimeout(async () => {
    if (!rv.cur || rv.cur.folder !== d.folder) return;
    const nd = await (await api(`/api/review/subject?folder=${encodeURIComponent(d.folder)}`)).json();
    rv.cur.preview_ready = nd.preview_ready;
    rv.cur.preview_state = nd.preview_state;
    setReviewVideo(nd);
  }, 3000);
}

function reviewEvents() {
  return rv.cur ? rv.cur.events : [];
}

function reviewSpan() {
  const ts = [...reviewEvents().map((e) => e.t), ...rv.cur.runs.flatMap((r) => [r.start, r.end]), ...rv.added.map((a) => a.t)];
  const dur = rv.duration || (ts.length ? Math.max(...ts) + 5 : 60);
  return Math.max(dur, 1);
}

function renderReview() {
  const d = rv.cur;
  const evs = reviewEvents();
  const ok = evs.filter((e) => rv.decisions[e.id] === "ok").length;
  const no = evs.filter((e) => rv.decisions[e.id] === "no").length;
  const box = $("revSummary");
  box.innerHTML = "";
  for (const [n, t] of [[d.runs.length, "futás"], [evs.length, "talált esemény"], [evs.length - ok - no, "ellenőrizetlen"], [ok, "megerősítve"], [no, "elvetve"], [rv.added.length, "hozzáadva"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  // event table
  const body = $("tblRevEvents").tBodies[0];
  body.innerHTML = "";
  const opts = rv.codeOptions && rv.codeOptions.length ? rv.codeOptions : [{ code: "PAW", label: "Mancs (lábhiba)" }, { code: "KÉZI", label: "Kézzel hozzáadva" }];
  const makeTypeSel = (curCode, onChange) => {
    const sel = el("select", { className: "ev-type-sel" });
    sel.setAttribute("aria-label", "Esemény típusa");
    let has = false;
    for (const o of opts) {
      if (o.code === curCode) has = true;
      sel.appendChild(el("option", { value: o.code, textContent: o.label }));
    }
    if (curCode && !has) sel.appendChild(el("option", { value: curCode, textContent: curCode }));
    sel.value = curCode || opts[0].code;
    sel.addEventListener("click", (ev) => ev.stopPropagation());
    sel.addEventListener("change", (ev) => {
      ev.stopPropagation();
      onChange(sel.value);
    });
    return sel;
  };
  evs.forEach((e, i) => {
    const isHp = d.kind === "hotpad";
    const ep = d.hotpad_endpoint || null;
    const isEp = isHp && ep && ((ep.event_id && ep.event_id === e.id) || (!ep.event_id && ep.t_end !== null && Math.abs(Number(ep.t_end) - e.t) < 0.05 && ep.source !== "HANG_CSIPPANAS" && !ep.censored));
    const tr = el("tr");
    if (i === rv.idx) tr.className = "current";
    if (isEp) tr.classList.add("is-endpoint");
    tr.appendChild(el("td", { textContent: String(e.run) }));
    tr.appendChild(el("td", { className: "mono", textContent: fmtT(e.t) }));
    const tdType = el("td");
    const sel = makeTypeSel(e.code, (newCode) => {
      pushUndo();
      rv.types[e.id] = newCode;
      e.code = newCode;
      const hit = opts.find((o) => o.code === newCode);
      e.label = hit ? hit.label : newCode;
      renderTimeline();
      renderLadderStrip();
      saveReview();
    });
    tdType.appendChild(sel);
    if (e.rung) tdType.appendChild(el("span", { className: "hint", textContent: ` · ${e.rung}. fok` }));
    tr.appendChild(tdType);
    const td = el("td");
    const grp = el("div", { className: "decide" });
    for (const [v, label] of [["ok", "Valódi"], ["no", "Nem"]]) {
      const b = el("button", { type: "button", textContent: label });
      b.dataset.v = v;
      b.setAttribute("aria-pressed", String(rv.decisions[e.id] === v));
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        decide(i, v);
      });
      grp.appendChild(b);
    }
    if (isHp) {
      const epBtn = el("button", {
        type: "button",
        className: "btn-endpoint",
        textContent: isEp ? "★ Mérés vége" : "Végpont",
        title: "Ez az esemény legyen a hotpad mérés vége (mikor már rossz az állatnak)",
      });
      epBtn.setAttribute("aria-pressed", String(Boolean(isEp)));
      epBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        saveHotpadEndpoint({ t_end: e.t, event_id: e.id, event_code: e.code, event_label: e.label, censored: false });
      });
      grp.appendChild(epBtn);
    }
    td.appendChild(grp);
    tr.appendChild(td);
    tr.addEventListener("click", () => gotoEvent(i));
    body.appendChild(tr);
  });
  // added list
  const ul = $("lstAdded");
  ul.innerHTML = "";
  if (!rv.added.length) ul.appendChild(el("li", { className: "dim", textContent: "Nincs. Az S billentyű az aktuális időpontnál vesz fel egyet." }));
  rv.added.forEach((a, i) => {
    const li = el("li");
    const sp = el("span", { textContent: `${fmtT(a.t)} · ${a.run ? `${a.run}. futás` : "futáson kívül"}` });
    sp.addEventListener("click", () => seekReview(a.t - 1.5, a.t + 1.5));
    const selAdd = makeTypeSel(a.code || "KÉZI", (newCode) => {
      a.code = newCode;
      saveReview();
    });
    li.append(sp, selAdd);
    if (d.kind === "hotpad") {
      const ep = d.hotpad_endpoint || null;
      const isEp = Boolean(ep && !ep.censored && ep.t_end !== null && Math.abs(Number(ep.t_end) - a.t) < 0.05 && !ep.event_id);
      const hitLbl = (opts.find((o) => o.code === (a.code || "KÉZI")) || {}).label || a.code || "Kézi végpont";
      const epBtn = el("button", {
        type: "button",
        className: "btn btn-quiet btn-xs btn-endpoint",
        textContent: isEp ? "★ Végpont" : "Végpont",
      });
      epBtn.setAttribute("aria-pressed", String(isEp));
      epBtn.addEventListener("click", () => {
        saveHotpadEndpoint({ t_end: a.t, event_id: "", event_code: a.code || "KÉZI", event_label: hitLbl, censored: false });
      });
      li.appendChild(epBtn);
    }
    const del = el("button", { type: "button", className: "icon-btn", textContent: "×" });
    del.setAttribute("aria-label", "Hozzáadott esemény törlése");
    del.addEventListener("click", () => {
      pushUndo();
      rv.added.splice(i, 1);
      renderReview();
      saveReview();
    });
    li.append(del);
    ul.appendChild(li);
  });
  renderTimeline();
  renderLadderStrip();
}

function renderTimeline() {
  const tl = $("revTimeline");
  for (const n of [...tl.querySelectorAll(".run-band, .tick")]) n.remove();
  const span = reviewSpan();
  const pct = (t) => `${Math.max(0, Math.min(100, (t / span) * 100))}%`;
  for (const r of rv.cur.runs) {
    const b = el("div", { className: "run-band", title: r.label });
    b.style.left = pct(r.start);
    b.style.width = `${Math.max(0.3, ((r.end - r.start) / span) * 100)}%`;
    tl.appendChild(b);
  }
  reviewEvents().forEach((e, i) => {
    const t = el("div", { className: `tick ${rv.decisions[e.id] || ""}${i === rv.idx ? " current" : ""}`, title: `${e.label} · ${fmtT(e.t)}` });
    t.style.left = pct(e.t);
    tl.appendChild(t);
  });
  for (const a of rv.added) {
    const t = el("div", { className: "tick added", title: `Hozzáadva · ${fmtT(a.t)}` });
    t.style.left = pct(a.t);
    tl.appendChild(t);
  }
  if (rv.cur.kind === "hotpad") {
    const ep = rv.cur.hotpad_endpoint;
    const hs = rv.cur.hotpad_summary || {};
    const tEnd = ep && ep.t_end !== undefined && ep.t_end !== null ? Number(ep.t_end) : hs.t_end;
    if (tEnd !== null && tEnd !== undefined && Number.isFinite(Number(tEnd))) {
      const m = el("div", { className: "tick endpoint", title: `Mérés vége · ${fmtT(Number(tEnd))}` });
      m.style.left = pct(Number(tEnd));
      tl.appendChild(m);
    }
  }
  updatePlayhead();
}

function updatePlayhead() {
  if (!rv.cur) return;
  const t = $("vidReview").currentTime || 0;
  $("revPlayhead").style.left = `${Math.min(100, (t / reviewSpan()) * 100)}%`;
  $("outRevTime").textContent = fmtT(t);
}

// A simple 2D ladder: rungs along its length, slips pinned where the analysis placed them (moving camera or markers).
function updateBeepDelta() {
  const s = Number($("inpBeepStart").value);
  const e = Number($("inpBeepStop").value);
  const cut = Number($("inpRevBeepCutoff").value) || 30;
  const ok = Number.isFinite(s) && Number.isFinite(e) && s >= 0 && e > s && $("inpBeepStart").value !== "" && $("inpBeepStop").value !== "";
  $("btnBeepApply").disabled = !ok || !(rv.cur && rv.cur.kind === "hotpad");
  if (!ok) {
    $("outBeepDelta").textContent = "—";
    return;
  }
  const raw = e - s;
  const eff = Math.min(raw, cut);
  $("outBeepDelta").textContent = raw >= cut ? `${eff.toFixed(2)} s (cutoff: ${cut.toFixed(0)} s)` : `${eff.toFixed(2)} s`;
}

function jumpAndListenBeep(t) {
  const v = $("vidReview");
  if (!rv.src) return;
  v.playbackRate = 1;
  seekReview(Math.max(0, t - 0.35), t + 0.75);
}

function drawBeepWave(scan) {
  const c = $("cnvBeepWave");
  if (!c) return;
  const env = scan && Array.isArray(scan.envelope) ? scan.envelope : [];
  if (!env.length) {
    c.classList.add("hidden");
    return;
  }
  c.classList.remove("hidden");
  const w = Math.max(300, c.clientWidth || 600);
  const h = 54;
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, w, h);

  const dur = Math.max(scan.duration_s || reviewSpan() || 1, 1);
  const t0 = Number($("inpBeepStart").value);
  const t1 = Number($("inpBeepStop").value);
  if (Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0) {
    const x0 = Math.max(0, (t0 / dur) * w);
    const x1 = Math.min(w, (t1 / dur) * w);
    ctx.fillStyle = "rgba(34, 197, 94, 0.14)";
    ctx.fillRect(x0, 0, Math.max(2, x1 - x0), h);
  }

  const cs = getComputedStyle(document.documentElement);
  const dimCol = cs.getPropertyValue("--line-strong").trim() || "#64748b";
  const barW = Math.max(1.5, w / env.length);
  env.forEach((v, idx) => {
    const bh = Math.max(2, v * (h - 14));
    ctx.fillStyle = v >= 0.45 ? "#f59e0b" : dimCol;
    ctx.fillRect((idx / env.length) * w, h - bh - 4, Math.max(1, barW - 1), bh);
  });

  for (const b of scan.beeps || []) {
    const x = Math.max(2, Math.min(w - 2, (b.t_start / dur) * w));
    ctx.strokeStyle = "#ef4444";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x, 2);
    ctx.lineTo(x, h - 2);
    ctx.stroke();
  }
}

function renderHotpadEndpointPanel() {
  const panel = $("hotpadEndpointPanel");
  if (!panel) return;
  const isHp = Boolean(rv.cur && rv.cur.kind === "hotpad");
  panel.classList.toggle("hidden", !isHp);
  if (!isHp) return;

  const hs = rv.cur.hotpad_summary || {};
  const ep = rv.cur.hotpad_endpoint || null;
  const t0 = ep && ep.t_start !== undefined ? ep.t_start : hs.t0;
  if (t0 !== null && t0 !== undefined && Number.isFinite(Number(t0))) $("inpHpStart").value = Number(t0).toFixed(2);
  else $("inpHpStart").value = "0.00";
  if (ep && ep.cutoff_s) $("inpHpCutoff").value = Number(ep.cutoff_s);

  const badge = $("hpEpBadge");
  const lat = hs.animal_time_s;
  const rx = (ep && ep.censored) || hs.cutoff_reached
    ? "Cutoff"
    : ((ep && ep.event_label) || hs.nociceptive_type || hs.source || "automatikus");
  if (lat !== null && lat !== undefined) {
    badge.textContent = `${Number(lat).toFixed(2)} s · ${rx}`;
    badge.className = "beep-summary-pill ok";
  } else {
    badge.textContent = "Még nincs végpont választva";
    badge.className = "beep-summary-pill";
  }
}

async function saveHotpadEndpoint({ t_end = null, censored = false, event_id = "", event_code = "", event_label = "" }) {
  if (!rv.cur || rv.cur.kind !== "hotpad") return;
  const tStart = Number($("inpHpStart").value);
  const cutoffS = Number($("inpHpCutoff").value) || 30;
  if (!Number.isFinite(tStart) || tStart < 0) {
    setStatus("stHpEndpoint", "Adj meg érvényes kezdőidőt (t0).", "error");
    return;
  }
  try {
    const d = await (await api("/api/review/hotpad/endpoint", {
      method: "PUT",
      body: JSON.stringify({
        folder: rv.cur.folder,
        t_start: tStart,
        t_end,
        cutoff_s: cutoffS,
        censored,
        event_id,
        event_code,
        event_label,
        reviewer: $("inpReviewer") ? $("inpReviewer").value.trim() : "",
      }),
    })).json();
    rv.cur = d;
    rv.decisions = { ...d.decisions };
    rv.added = d.added.map((a) => ({ ...a }));
    rv.types = { ...(d.types || {}) };
    rv.codeOptions = d.code_options || [];
    renderReview();
    renderReviewSubjects();
    renderHotpadEndpointPanel();
    renderHotpadBeepPanel();
    const ap = d.endpoint_applied || {};
    const msg = ap.censored
      ? `Végpont mentve: ${Number(ap.latency_s || cutoffS).toFixed(2)} s (Cutoff elérve).`
      : `Végpont mentve: ${Number(ap.latency_s || 0).toFixed(2)} s (${ap.event_label || "kézi időpont"}).`;
    setStatus("stHpEndpoint", msg, "ok");
  } catch (err) {
    setStatus("stHpEndpoint", err.message, "error");
  }
}

function bindHotpadEndpoint() {
  if (!$("btnHpEndNow")) return;
  $("btnHpEndNow").addEventListener("click", () => {
    const t = Number(($("vidReview").currentTime || 0).toFixed(2));
    saveHotpadEndpoint({ t_end: t, censored: false, event_label: "Kézi végpont" });
  });
  $("btnHpCutoff").addEventListener("click", () => {
    saveHotpadEndpoint({ t_end: null, censored: true, event_label: "Cutoff" });
  });
  $("btnHpStartNow").addEventListener("click", () => {
    const curT = Number(($("vidReview").currentTime || 0).toFixed(2));
    $("inpHpStart").value = curT.toFixed(2);
    const ep = rv.cur && rv.cur.hotpad_endpoint;
    const hs = rv.cur && rv.cur.hotpad_summary;
    const existingEnd = (ep && ep.t_end !== undefined && ep.t_end !== null) ? Number(ep.t_end) : (hs && hs.t_end !== null ? Number(hs.t_end) : null);
    if (ep && ep.censored) {
      saveHotpadEndpoint({ t_end: null, censored: true, event_label: "Cutoff" });
    } else if (existingEnd !== null && Number.isFinite(existingEnd) && existingEnd > curT) {
      saveHotpadEndpoint({
        t_end: existingEnd,
        censored: false,
        event_id: (ep && ep.event_id) || "",
        event_code: (ep && ep.event_code) || "",
        event_label: (ep && ep.event_label) || "Kézi végpont",
      });
    } else {
      setStatus("stHpEndpoint", `Kezdés (t0) beállítva: ${curT.toFixed(2)} s — válaszd ki a végpontot.`);
    }
  });
}

function renderHotpadBeepPanel() {
  const fold = $("hotpadBeepFold");
  const panel = $("hotpadBeepPanel");
  if (!panel) return;
  const isHp = Boolean(rv.cur && rv.cur.kind === "hotpad");
  if (fold) fold.classList.toggle("hidden", !isHp);
  panel.classList.toggle("hidden", !isHp);
  if (!isHp) return;

  const hs = rv.cur.hotpad_summary || {};
  if (fold) {
    fold.open = Boolean(rv.cur.beep_cache || hs.source === "HANG_CSIPPANAS");
  }
  const pill = $("beepCurrentSummary");
  if (hs.animal_time_s !== null && hs.animal_time_s !== undefined) {
    const srcLbl = hs.source === "HANG_CSIPPANAS" ? "hang csippanás" : (hs.source || "videó");
    pill.textContent = `${Number(hs.animal_time_s).toFixed(2)} s (${srcLbl})`;
    pill.className = "beep-summary-pill ok";
  } else {
    pill.textContent = hs.warning || "Nincs még mért idő";
    pill.className = "beep-summary-pill";
  }

  const scan = rv.cur.beep_cache || null;
  const sug = (scan && scan.suggestion) || {};
  if (hs.t0 !== null && hs.t0 !== undefined) $("inpBeepStart").value = Number(hs.t0).toFixed(2);
  else if (sug.t_start !== null && sug.t_start !== undefined) $("inpBeepStart").value = Number(sug.t_start).toFixed(2);
  else $("inpBeepStart").value = "";

  if (hs.t_end !== null && hs.t_end !== undefined) $("inpBeepStop").value = Number(hs.t_end).toFixed(2);
  else if (sug.t_stop !== null && sug.t_stop !== undefined) $("inpBeepStop").value = Number(sug.t_stop).toFixed(2);
  else $("inpBeepStop").value = "";

  $("btnBeepScan").disabled = !rv.cur.video;
  const chips = $("beepChips");
  chips.innerHTML = "";
  if (scan && Array.isArray(scan.beeps)) {
    if (!scan.beeps.length) {
      setStatus("stBeep", sug.note || "Nem található csippanás. Állítsd a küszöböt alacsonyabbra, vagy add meg kézzel az időket.", "error");
    } else {
      setStatus("stBeep", sug.note || `${scan.beeps.length} csippanás felismerve.`, "ok");
    }
    const curS = Number($("inpBeepStart").value);
    const curE = Number($("inpBeepStop").value);
    scan.beeps.forEach((b, idx) => {
      const chip = el("div", { className: "beep-chip" });
      if (Number.isFinite(curS) && Math.abs(curS - b.t_start) < 0.08) chip.classList.add("selected-start");
      if (Number.isFinite(curE) && Math.abs(curE - b.t_start) < 0.08) chip.classList.add("selected-stop");
      const playBtn = el("button", { type: "button", className: "beep-chip-play", title: "Ugrás ide és lejátszás hanggal" });
      playBtn.append(
        el("strong", { textContent: `#${idx + 1} · ${b.t_start.toFixed(2)} s` }),
        el("span", { className: "beep-chip-meta", textContent: `${Math.round(b.freq_hz)} Hz · ${Math.round(b.snr_db)} dB` }),
      );
      playBtn.addEventListener("click", () => jumpAndListenBeep(b.t_start));
      const bStart = el("button", { type: "button", className: "btn btn-quiet btn-xs", textContent: "Kezdés" });
      bStart.addEventListener("click", () => {
        $("inpBeepStart").value = b.t_start.toFixed(2);
        updateBeepDelta();
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
      });
      const bStop = el("button", { type: "button", className: "btn btn-quiet btn-xs", textContent: "Vég" });
      bStop.addEventListener("click", () => {
        $("inpBeepStop").value = b.t_start.toFixed(2);
        updateBeepDelta();
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
      });
      chip.append(playBtn, bStart, bStop);
      chips.appendChild(chip);
    });
  } else {
    setStatus("stBeep", "");
  }
  drawBeepWave(scan);
  updateBeepDelta();
}

function renderHotpadBeepChipsSelection() {
  const scan = rv.cur && rv.cur.beep_cache;
  if (!scan || !Array.isArray(scan.beeps)) return;
  const curS = Number($("inpBeepStart").value);
  const curE = Number($("inpBeepStop").value);
  const nodes = $("beepChips").querySelectorAll(".beep-chip");
  scan.beeps.forEach((b, idx) => {
    const ch = nodes[idx];
    if (!ch) return;
    ch.classList.toggle("selected-start", Number.isFinite(curS) && Math.abs(curS - b.t_start) < 0.08);
    ch.classList.toggle("selected-stop", Number.isFinite(curE) && Math.abs(curE - b.t_start) < 0.08);
  });
}

function renderLadderStrip() {
  const svg = $("revLadder");
  const lad = rv.cur.ladder;
  const pins = reviewEvents().filter((e) => e.pos_mm !== null && e.pos_mm !== undefined);
  const show = lad && lad.length_mm && pins.length;
  svg.classList.toggle("hidden", !show);
  if (!show) return;
  const W = 1000;
  const L = lad.length_mm;
  const x = (mm) => 20 + (mm / L) * (W - 40);
  const n = lad.rungs || 0;
  let out = `<line x1="${x(0)}" y1="26" x2="${x(L)}" y2="26" stroke="var(--line-strong)" stroke-width="2"/>`;
  out += `<line x1="${x(0)}" y1="46" x2="${x(L)}" y2="46" stroke="var(--line-strong)" stroke-width="2"/>`;
  const rungMM = lad.rung_mm && lad.rung_mm.length ? lad.rung_mm : [...Array(n).keys()].map((i) => (L / Math.max(1, n - 1)) * i);
  for (const mm of rungMM) {
    const xx = x(mm);
    out += `<line x1="${xx}" y1="26" x2="${xx}" y2="46" stroke="var(--text-dim)" stroke-width="1"/>`;
  }
  for (const mm of [lad.start_mm, lad.end_mm]) if (mm !== null && mm !== undefined) out += `<line x1="${x(mm)}" y1="14" x2="${x(mm)}" y2="58" stroke="var(--accent)" stroke-width="2"/>`;
  reviewEvents().forEach((e, i) => {
    if (e.pos_mm === null || e.pos_mm === undefined) return;
    const dec = rv.decisions[e.id];
    const col = dec === "ok" ? "var(--ok)" : dec === "no" ? "var(--text-dim)" : "var(--warn)";
    out += `<circle cx="${x(e.pos_mm)}" cy="36" r="${i === rv.idx ? 8 : 6}" fill="${col}" stroke="var(--bg, #000)" stroke-width="1.5"><title>Run ${e.run} · ${e.code || e.label}</title></circle>`;
  });
  svg.setAttribute("viewBox", `0 0 ${W} 64`);
  svg.innerHTML = out;
}

function seekReview(from, until) {
  const v = $("vidReview");
  if (!rv.src) return;
  v.currentTime = Math.max(0, from);
  rv.stopAt = until;
  v.play().catch(() => {});
}

function gotoEvent(i) {
  const evs = reviewEvents();
  if (!evs.length) return;
  rv.idx = Math.max(0, Math.min(evs.length - 1, i));
  const e = evs[rv.idx];
  renderReview();
  const row = $("tblRevEvents").tBodies[0].rows[rv.idx];
  if (row) row.scrollIntoView({ block: "nearest" });
  seekReview(e.t - 1.5, (e.end || e.t) + 1.5);
}

function decide(i, v) {
  const e = reviewEvents()[i];
  if (!e) return;
  pushUndo();
  rv.decisions[e.id] = rv.decisions[e.id] === v ? undefined : v;
  if (!rv.decisions[e.id]) delete rv.decisions[e.id];
  rv.idx = i;
  renderReview();
  saveReview();
}

const saveReview = debounce(async () => {
  if (!rv.cur) return;
  const badge = $("revSaveBadge");
  badge.textContent = "Mentés…";
  delete badge.dataset.state;
  const reviewer = $("inpReviewer").value.trim();
  try { localStorage.setItem("mks-reviewer", reviewer); } catch (_) { /* storage unavailable */ }
  try {
    const d = await (await api("/api/review/subject", {
      method: "PUT",
      body: JSON.stringify({ folder: rv.cur.folder, decisions: rv.decisions, added: rv.added, types: rv.types, reviewer, blind: rv.blind }),
    })).json();
    const row = rv.subjects.find((x) => x.folder === d.folder);
    if (row) Object.assign(row, d.summary);
    renderReviewSubjects();
    badge.textContent = "Mentve";
    badge.dataset.state = "saved";
    setStatus("stReview", `Mentve ${new Date().toLocaleTimeString("hu-HU", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`, "ok");
  } catch (err) {
    badge.textContent = "Hiba";
    setStatus("stReview", err.message, "error");
  }
}, 400);

function runAt(t) {
  const r = rv.cur.runs.find((x) => t >= x.start - 0.5 && t <= x.end + 0.5);
  return r ? r.run : 0;
}

function setReviewSpeed(speed) {
  const v = $("vidReview");
  for (const b of document.querySelectorAll(".speed button")) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.speed) === speed));
  }
  v.playbackRate = speed;
}

function gotoNextUnreviewed() {
  const evs = reviewEvents();
  if (!evs.length) return;
  const start = Math.max(0, rv.idx + 1);
  for (let off = 0; off < evs.length; off += 1) {
    const i = (start + off) % evs.length;
    if (!rv.decisions[evs[i].id]) {
      gotoEvent(i);
      return;
    }
  }
  setStatus("stReview", "Minden esemény ellenőrizve.", "ok");
}

function gotoSuspect(dir) {
  const suspects = (ps.data && ps.data.analysis && ps.data.analysis.suspects) || [];
  if (!suspects.length) return;
  if (rv.suspectIdx < 0 || rv.suspectIdx >= suspects.length) {
    rv.suspectIdx = dir >= 0 ? 0 : suspects.length - 1;
  } else {
    rv.suspectIdx = (rv.suspectIdx + dir + suspects.length) % suspects.length;
  }
  const s = suspects[rv.suspectIdx];
  seekReview(s.t - 1.2, s.t + 1.2);
  setStatus("stPose", `${rv.suspectIdx + 1}/${suspects.length}: ${s.label} (${fmtT(s.t)})`);
}

function gotoSubjectOffset(delta) {
  const rows = visibleReviewSubjects();
  if (!rows.length || !rv.cur) return;
  const idx = rows.findIndex((x) => x.folder === rv.cur.folder);
  const next = idx < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, idx + delta));
  if (rows[next] && rows[next].folder !== rv.cur.folder) openReview(rows[next].folder);
}

function addManualEvent(code) {
  const v = $("vidReview");
  const t = Math.round((v.currentTime || 0) * 1000) / 1000;
  pushUndo();
  rv.added.push({ t, run: runAt(t), code, note: "" });
  rv.added.sort((a, b) => a.t - b.t);
  renderReview();
  saveReview();
}

function onReviewKey(e) {
  if ($("page-atnezes").classList.contains("hidden")) return;
  if (e.target.closest("input, select, textarea")) return;
  if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "z") {
    if (!rv.cur) return;
    e.preventDefault();
    undoReview();
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "?") {
    e.preventDefault();
    const dlg = $("dlgRevKeys");
    if (dlg.open) dlg.close();
    else if (dlg.showModal) dlg.showModal();
    return;
  }
  if (!rv.cur) return;
  const v = $("vidReview");
  const k = e.key.toLowerCase();
  if (e.shiftKey && e.key === "ArrowRight") {
    e.preventDefault();
    gotoSubjectOffset(1);
  } else if (e.shiftKey && e.key === "ArrowLeft") {
    e.preventDefault();
    gotoSubjectOffset(-1);
  } else if (k === " ") {
    e.preventDefault();
    rv.stopAt = null;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  } else if (k === "arrowright") {
    e.preventDefault();
    gotoEvent(rv.idx + 1);
  } else if (k === "arrowleft") {
    e.preventDefault();
    gotoEvent(rv.idx - 1);
  } else if (k === "u") {
    e.preventDefault();
    gotoNextUnreviewed();
  } else if (e.key === "[" || e.key === "]") {
    e.preventDefault();
    gotoSuspect(e.key === "]" ? 1 : -1);
  } else if ((e.key === "," || e.key === ".") && rv.src) {
    e.preventDefault();
    v.pause();
    const fps = (rv.cur && rv.cur.fps) || (ps.data && ps.data.pose && ps.data.pose.fps) || 30;
    v.currentTime = Math.max(0, v.currentTime + (e.key === "." ? 1 : -1) / fps);
  } else if (["1", "2", "3", "4"].includes(e.key)) {
    e.preventDefault();
    setReviewSpeed([0.25, 0.5, 1, 2][Number(e.key) - 1]);
  } else if ((k === "j" || k === "n") && rv.idx >= 0) {
    e.preventDefault();
    decide(rv.idx, k === "j" ? "ok" : "no");
    if (rv.idx < reviewEvents().length - 1) setTimeout(() => gotoEvent(rv.idx + 1), 250);
  } else if (k === "p") {
    e.preventDefault();
    setPoseVisible(!($("chkPoseShow") && $("chkPoseShow").checked));
  } else if (k === "s") {
    e.preventDefault();
    addManualEvent("KÉZI");
  } else if ((k === "f" || k === "h") && rv.cur.kind !== "hotpad") {
    e.preventDefault();
    addManualEvent(k === "f" ? "FOREPAW" : "HINDPAW");
  }
}

/* ---------------------------------------------------------------- body position (pose) */
const ps = { data: null, models: null, folder: "", drag: null, trace: false, poll: null, batchPoll: null, trainPoll: null, raf: 0, rvfc: 0 };
const POSE_COLORS = ["#ff6b6b", "#ffa94d", "#ffd43b", "#69db7c", "#38d9a9", "#4dabf7", "#9775fa", "#f783ac", "#adb5bd"];

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function poseFrameIndex(t) {
  return poseFrameIndexFor(ps.data, t);
}

function posePointsFor(poseData, i) {
  // [{x, y, c}] in original video pixels (null when the point was not found)
  const f = poseData.pose.frames[i];
  const out = [];
  for (let k = 0; k < poseData.points.length; k++) {
    const x = f[1 + 3 * k];
    out.push(x === null ? null : { x, y: f[2 + 3 * k], c: f[3 + 3 * k] });
  }
  return out;
}

function posePoints(i) {
  return posePointsFor(ps.data, i);
}

function poseFrameIndexFor(poseData, t) {
  const p = poseData && poseData.pose;
  const frames = p && p.frames;
  if (!frames || !frames.length) return -1;
  const n = frames.length;
  const fps = p.fps || 30;
  const t0 = frames[0][0];
  const t1 = frames[n - 1][0];
  if (Number.isFinite(t0) && Number.isFinite(t1) && t0 <= t1) {
    const dt = 1.5 / fps;
    if (t < t0 - dt || t > t1 + dt) return -1;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (frames[mid][0] < t) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(frames[lo - 1][0] - t) <= Math.abs(frames[lo][0] - t)) {
      return lo - 1;
    }
    return lo;
  }
  const i = Math.round(t * fps) - p.first_frame;
  return i < 0 || i >= n ? -1 : i;
}

function videoRectFor(v, poseData) {
  const fig = v.parentElement;
  const W = fig.clientWidth;
  const H = fig.clientHeight;
  const p = poseData && poseData.pose;
  const vw = (p && p.width) || v.videoWidth || 16;
  const vh = (p && p.height) || v.videoHeight || 9;
  const s = Math.min(W / vw, H / vh);
  return { x: (W - vw * s) / 2, y: (H - vh * s) / 2, s, W, H };
}

function videoRect() {
  return videoRectFor($("vidReview"), ps.data);
}

function poseDrawSizes() {
  const mode = ($("selPoseSize") && $("selPoseSize").value) || "sm";
  if (mode === "lg") return { overlayR: 4.8, overlayW: 2.6, replayR: 4.4, replayW: 2.5, cmpR: 4.0, cmpW: 2.2 };
  if (mode === "md") return { overlayR: 3.6, overlayW: 2.0, replayR: 3.5, replayW: 2.0, cmpR: 3.1, cmpW: 1.7 };
  return { overlayR: 2.5, overlayW: 1.4, replayR: 2.6, replayW: 1.5, cmpR: 2.2, cmpW: 1.2 };
}

function setPoseVisible(show) {
  if ($("chkPoseShow")) $("chkPoseShow").checked = Boolean(show);
  const btn = $("btnPoseToggle");
  if (btn) {
    btn.setAttribute("aria-pressed", String(Boolean(show)));
    btn.textContent = show ? "Póz: Be" : "Póz: Ki";
  }
  drawPose();
}

function drawMouseContour(ctx, pts, contour, map, isHotpad, colorHex) {
  let poly = [];
  if (Array.isArray(contour) && contour.length >= 4) {
    for (const q of contour) {
      const m = map({ x: Number(q[0]), y: Number(q[1]) });
      if (m && Number.isFinite(m[0]) && Number.isFinite(m[1])) poly.push(m);
    }
  }
  // Fallback anatomical silhouette if precomputed contour JSON is absent (legacy pose CSVs)
  if (poly.length < 4 && Array.isArray(pts) && pts.length >= 6) {
    const valid = pts.map((p) => (p ? map(p) : null));
    if (isHotpad) {
      const loopIdx = [0, 1, 5, 7, 6, 2];
      const raw = loopIdx.map((idx) => valid[idx]).filter(Boolean);
      if (raw.length >= 4) {
        const cx = raw.reduce((s, p) => s + p[0], 0) / raw.length;
        const cy = raw.reduce((s, p) => s + p[1], 0) / raw.length;
        poly = raw.map((p) => [cx + (p[0] - cx) * 1.28, cy + (p[1] - cy) * 1.28]);
      }
    } else {
      const spineIdx = [0, 1, 2, 4, 5, 7];
      const sp = spineIdx.map((idx) => valid[idx]).filter(Boolean);
      if (sp.length >= 3) {
        let len = 0;
        for (let j = 1; j < sp.length; j++) len += Math.hypot(sp[j][0] - sp[j - 1][0], sp[j][1] - sp[j - 1][1]);
        const rBody = Math.max(5, len * 0.16);
        const upper = [];
        const lower = [];
        for (let j = 0; j < sp.length; j++) {
          const prev = sp[Math.max(0, j - 1)];
          const next = sp[Math.min(sp.length - 1, j + 1)];
          const dx = next[0] - prev[0];
          const dy = next[1] - prev[1];
          const d = Math.hypot(dx, dy) || 1;
          const nx = -dy / d;
          const ny = dx / d;
          const taper = (j === 0 || j === sp.length - 1) ? 0.55 : 1.0;
          upper.push([sp[j][0] + nx * rBody * taper, sp[j][1] + ny * rBody * taper]);
          lower.unshift([sp[j][0] - nx * rBody * taper, sp[j][1] - ny * rBody * taper]);
        }
        poly = [...upper, ...lower];
      }
    }
  }
  if (poly.length < 4) return;
  ctx.save();
  ctx.beginPath();
  const n = poly.length;
  const startMidX = 0.5 * (poly[n - 1][0] + poly[0][0]);
  const startMidY = 0.5 * (poly[n - 1][1] + poly[0][1]);
  ctx.moveTo(startMidX, startMidY);
  for (let k = 0; k < n; k++) {
    const next = poly[(k + 1) % n];
    const midX = 0.5 * (poly[k][0] + next[0]);
    const midY = 0.5 * (poly[k][1] + next[1]);
    ctx.quadraticCurveTo(poly[k][0], poly[k][1], midX, midY);
  }
  ctx.closePath();
  ctx.globalAlpha = 0.14;
  ctx.fillStyle = colorHex || "#5bc0be";
  ctx.fill();
  ctx.globalAlpha = 0.42;
  ctx.strokeStyle = colorHex || "#5bc0be";
  ctx.lineWidth = 1.25;
  ctx.stroke();
  ctx.restore();
}

function drawSkeletonFor(ctx, pts, bones, map, opts = {}) {
  ctx.lineCap = "round";
  ctx.lineWidth = opts.width || 1.6;
  for (const [a, b] of bones) {
    if (!pts[a] || !pts[b]) continue;
    const A = map(pts[a]);
    const B = map(pts[b]);
    if (!A || !B) continue;
    ctx.strokeStyle = opts.bone || "rgba(255,255,255,0.75)";
    ctx.beginPath();
    ctx.moveTo(A[0], A[1]);
    ctx.lineTo(B[0], B[1]);
    ctx.stroke();
  }
  pts.forEach((pt, k) => {
    if (!pt) return;
    const mapped = map(pt);
    if (!mapped) return;
    const [x, y] = mapped;
    const r = opts.r || 2.6;
    ctx.globalAlpha = pt.c < 0 || pt.c >= 0.45 ? 0.92 : 0.5;
    ctx.fillStyle = POSE_COLORS[k];
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
    if (pt.c < 0) { // corrected by hand
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.lineWidth = opts.width || 1.6;
    }
    ctx.globalAlpha = 1;
  });
}

function drawSkeleton(ctx, pts, map, opts = {}) {
  drawSkeletonFor(ctx, pts, ps.data.bones, map, opts);
}

function drawPoseOverlay(mediaTime) {
  const cv = $("cnvPose");
  const ctx = cv.getContext("2d");
  const r = videoRect();
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(r.W * dpr) || cv.height !== Math.round(r.H * dpr)) {
    cv.width = Math.round(r.W * dpr);
    cv.height = Math.round(r.H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.W, r.H);
  if (!ps.data || !ps.data.pose || !$("chkPoseShow").checked) return;
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  const i = poseFrameIndex(t);
  if (i < 0) return;
  const pts = posePoints(i);
  if (ps.drag) pts[ps.drag.k] = { x: ps.drag.x, y: ps.drag.y, c: -1 };
  const sz = poseDrawSizes();
  drawSkeleton(ctx, pts, (p) => [r.x + p.x * r.s, r.y + p.y * r.s], { r: sz.overlayR, width: sz.overlayW });
}

/* --- plane (mm) or pixel coordinates for the replay */
function homography(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}

function replayFrame() {
  // the area drawn: ladder length (mm) when calibrated (static or moving), else the region the body moved in (px)
  const cal = ps.data.calibration;
  if (cal && (cal.H_img_to_mm || cal.frame_mm)) {
    const rungs = (cal.rungs || []).map((r) => r.x_mm);
    const x0 = Math.min(0, cal.start_gate_mm ?? 0, ...rungs) - 15;
    const x1 = Math.max(cal.end_gate_mm ?? 0, ...rungs) + 15;
    const wEff = cal.width || (ps.data.pose && ps.data.pose.width) || 1440;
    const toPlane = cal.H_img_to_mm
      ? (p) => homography(cal.H_img_to_mm, p.x, p.y)
      : (p, frameIdx) => {
          const e = cal.frame_mm[frameIdx];
          if (!e) return null;
          return [(p.x - 0.5 * wEff) * e[1] + e[0], (p.y - e[2]) / e[3]];
        };
    return { mm: true, x0, x1, y0: -95, y1: 35, toPlane };
  }
  let xs = [];
  let ys = [];
  for (const f of ps.data.pose.frames) {
    for (let k = 0; k < ps.data.points.length; k++) {
      if (f[1 + 3 * k] !== null) { xs.push(f[1 + 3 * k]); ys.push(f[2 + 3 * k]); }
    }
  }
  if (!xs.length) { xs = [0, ps.data.pose.width || 1]; ys = [0, ps.data.pose.height || 1]; }
  const pad = 20;
  return { mm: false, x0: Math.min(...xs) - pad, x1: Math.max(...xs) + pad, y0: Math.min(...ys) - pad, y1: Math.max(...ys) + pad,
    toPlane: (p) => [p.x, p.y] };
}

function currentRun(t) {
  const runs = (rv.cur && rv.cur.runs) || [];
  return runs.find((r) => t >= r.start - 0.5 && t <= r.end + 0.5) || null;
}

function drawReplay(mediaTime) {
  const cv = $("cnvReplay");
  if (!ps.data || !ps.data.pose || cv.classList.contains("hidden")) return;
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth;
  const Hh = cv.clientHeight;
  if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const bg = cssVar("--surface-2", "#232327");
  const ink = cssVar("--text-dim", "#9a9aa3");
  const accent = cssVar("--accent", "#5bc0be");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, Hh);
  const F = replayFrame();
  const s = Math.min((W - 24) / (F.x1 - F.x0), (Hh - 24) / (F.y1 - F.y0));
  const ox = (W - (F.x1 - F.x0) * s) / 2;
  const oy = (Hh - (F.y1 - F.y0) * s) / 2;
  const map = (q, frameIdx) => {
    const res = F.toPlane(q, frameIdx);
    return res ? [ox + (res[0] - F.x0) * s, oy + (res[1] - F.y0) * s] : null;
  };
  const mapMM = (a, b) => [ox + (a - F.x0) * s, oy + (b - F.y0) * s];
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  const cal = ps.data.calibration;
  ctx.font = "12px system-ui, sans-serif";
  const isHotpad = ps.data.mode === "hotpad";
  if (F.mm) {
    // ladder: rung line, rungs, start and goal
    ctx.strokeStyle = ink;
    ctx.lineWidth = 2;
    let [a, b] = mapMM(F.x0 + 10, 0);
    let [c] = mapMM(F.x1 - 10, 0);
    ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(c, b); ctx.stroke();
    ctx.lineWidth = 3;
    for (const r of cal.rungs || []) {
      [a, b] = mapMM(r.x_mm, -2);
      ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(a, b + 6 * s); ctx.stroke();
    }
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    for (const g of [cal.start_gate_mm, cal.end_gate_mm]) {
      if (g === null || g === undefined) continue;
      [a, b] = mapMM(g, -90);
      const [, d] = mapMM(g, 30);
      ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(a, d); ctx.stroke();
    }
    ctx.fillStyle = ink;
    ctx.fillText("start", mapMM(cal.start_gate_mm ?? 0, -88)[0] + 4, mapMM(0, -84)[1]);
    ctx.fillText("goal", mapMM(cal.end_gate_mm ?? 0, -88)[0] - 22, mapMM(0, -84)[1]);
  } else {
    ctx.fillStyle = ink;
    ctx.fillText(isHotpad ? "Top-view reconstruction (px)" : "Uncalibrated: pixels (rung positions unknown)", 10, 16);
  }
  const run = currentRun(t);
  // faults of this run (their place on the ladder) once they happened
  if (F.mm && run) {
    for (const e of reviewEvents()) {
      if (e.run !== run.run || e.pos_mm === null || e.pos_mm === undefined || e.t > t) continue;
      const dec = rv.decisions[e.id];
      ctx.fillStyle = dec === "no" ? ink : cssVar("--danger", "#e5484d");
      const [x, y] = mapMM(e.pos_mm, 14);
      ctx.beginPath(); ctx.moveTo(x, y - 7); ctx.lineTo(x - 6, y + 4); ctx.lineTo(x + 6, y + 4); ctx.closePath(); ctx.fill();
    }
  }
  const frames = ps.data.pose.frames;
  const fps = ps.data.pose.fps;
  const i = poseFrameIndex(t);
  // the whole path of the run, or the last second of the paws
  const pawTrack = (k, from, to, col, alpha) => {
    ctx.strokeStyle = col;
    ctx.globalAlpha = alpha;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let pen = false;
    for (let j = Math.max(0, from); j <= Math.min(frames.length - 1, to); j++) {
      const x = frames[j][1 + 3 * k];
      if (x === null) { pen = false; continue; }
      const pt = map({ x, y: frames[j][2 + 3 * k] }, j);
      if (!pt) { pen = false; continue; }
      if (pen) ctx.lineTo(pt[0], pt[1]); else ctx.moveTo(pt[0], pt[1]);
      pen = true;
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
  };
  const traceIdx = isHotpad ? [0, 4, 7] : [3, 6, 0];
  if (ps.trace && run) {
    const a = Math.round(run.start * fps) - ps.data.pose.first_frame;
    const b = Math.round(run.end * fps) - ps.data.pose.first_frame;
    const step = Math.max(1, Math.round(fps / 5));
    for (let j = Math.max(0, a); j <= Math.min(frames.length - 1, b); j += step) {
      ctx.globalAlpha = 0.18;
      drawSkeleton(ctx, posePoints(j), (q) => map(q, j), { r: 1.5, width: 1, bone: ink });
      ctx.globalAlpha = 1;
    }
    pawTrack(traceIdx[0], a, b, POSE_COLORS[traceIdx[0]], 0.9);
    pawTrack(traceIdx[1], a, b, POSE_COLORS[traceIdx[1]], 0.9);
    pawTrack(traceIdx[2], a, b, POSE_COLORS[traceIdx[2]], 0.6);
  } else if (i >= 0) {
    const back = Math.round(fps);
    pawTrack(traceIdx[0], i - back, i, POSE_COLORS[traceIdx[0]], 0.6);
    pawTrack(traceIdx[1], i - back, i, POSE_COLORS[traceIdx[1]], 0.6);
  }
  const sz = poseDrawSizes();
  if (i >= 0) {
    const curPts = posePoints(i);
    const showOutline = !$("chkPoseOutline") || $("chkPoseOutline").checked;
    if (showOutline) {
      const cnt = (ps.data.contours && ps.data.contours[i]) || null;
      drawMouseContour(ctx, curPts, cnt, (q) => map(q, i), isHotpad, accent);
    }
    drawSkeleton(ctx, curPts, (q) => map(q, i), { r: sz.replayR, width: sz.replayW });
  }
  ctx.fillStyle = ink;
  const runEn = run ? ` · Run ${run.run}` : "";
  const srcEn = F.mm ? ` · ${cal.source === "mozgó kamera regisztráció" ? "moving-camera registration" : (cal.source || "calibrated")}` : "";
  ctx.fillText(`${fmtT(t)}${runEn}${srcEn}`, 10, Hh - 8);
}

function drawDepthChartFor(cv, poseData, curT, span) {
  const ana = poseData && poseData.analysis;
  const series = (ana && ana.series) || [];
  if (!series.length || poseData.mode === "hotpad") {
    cv.classList.add("hidden");
    return;
  }
  cv.classList.remove("hidden");
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth || 600;
  const Hh = cv.clientHeight || 118;
  if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const bg = cssVar("--surface-2", "#232327");
  const ink = cssVar("--text-dim", "#9a9aa3");
  const accent = cssVar("--accent", "#5bc0be");
  const danger = cssVar("--danger", "#e5484d");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, Hh);

  const thresh = ana.threshold || 5;
  let yMin = -12;
  let yMax = Math.max(thresh * 2.2, 18);
  for (const [, f, h] of series) {
    if (f !== null) { yMin = Math.min(yMin, f); yMax = Math.max(yMax, f); }
    if (h !== null) { yMin = Math.min(yMin, h); yMax = Math.max(yMax, h); }
  }
  const padL = 34; const padR = 10; const padT = 10; const padB = 16;
  const safeSpan = Math.max(span || 1, 1);
  const xOf = (t) => padL + (Math.max(0, Math.min(safeSpan, t)) / safeSpan) * (W - padL - padR);
  const yOf = (v) => padT + ((yMax - v) / Math.max(1e-3, yMax - yMin)) * (Hh - padT - padB);

  // Zero (rung) line & threshold line
  ctx.strokeStyle = ink;
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(padL, yOf(0)); ctx.lineTo(W - padR, yOf(0)); ctx.stroke();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = danger;
  ctx.beginPath(); ctx.moveTo(padL, yOf(thresh)); ctx.lineTo(W - padR, yOf(thresh)); ctx.stroke();
  ctx.setLineDash([]);

  const drawLine = (colIdx, col) => {
    ctx.strokeStyle = col;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let pen = false;
    for (const row of series) {
      const v = row[colIdx];
      if (v === null) { pen = false; continue; }
      const x = xOf(row[0]);
      const y = yOf(v);
      if (pen) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      pen = true;
    }
    ctx.stroke();
  };
  drawLine(1, POSE_COLORS[3]);
  drawLine(2, POSE_COLORS[6]);

  for (const s of ana.suspects || []) {
    const x = xOf(s.t);
    const y = yOf(s.depth);
    ctx.fillStyle = s.matched ? accent : danger;
    ctx.beginPath(); ctx.arc(x, y, s.matched ? 3 : 4.2, 0, Math.PI * 2); ctx.fill();
  }

  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.moveTo(xOf(curT), padT); ctx.lineTo(xOf(curT), Hh - padB); ctx.stroke();

  ctx.fillStyle = ink;
  ctx.font = "11px system-ui, sans-serif";
  ctx.fillText(`0 ${ana.unit}`, 4, yOf(0) + 3);
  ctx.fillText("Paw depth (green: forepaw, purple: hindpaw)", padL + 4, 12);
}

function drawDepthChart(mediaTime) {
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  drawDepthChartFor($("cnvDepth"), ps.data, t, reviewSpan());
}

function renderPoseSuspects() {
  const box = $("poseSuspects");
  const ana = ps.data && ps.data.analysis;
  const suspects = (ana && ana.suspects) || [];
  const hasSusp = suspects.length > 0 && !(ps.data && ps.data.mode === "hotpad");
  $("btnPrevSuspect").classList.toggle("hidden", !hasSusp);
  $("btnNextSuspect").classList.toggle("hidden", !hasSusp);
  if (!hasSusp) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  const unmatched = suspects.filter((s) => !s.matched).length;
  box.innerHTML = "";
  const hdr = el("div", { textContent: `Gyanús pontok a pózból: ${unmatched} új · ${suspects.length - unmatched} már jelölve` });
  const list = el("div", { className: "suspects-list" });
  for (const s of suspects) {
    const chip = el("div", { className: `suspect-chip${s.matched ? "" : " unmatched"}` });
    const rungTxt = s.rung ? ` · ${s.rung}. fok` : "";
    const jump = el("button", { type: "button", className: "btn btn-quiet", textContent: `${fmtT(s.t)} · ${s.label} (${s.depth} ${s.unit}${rungTxt})` });
    jump.addEventListener("click", () => seekReview(s.t - 1.2, s.t + 1.2));
    chip.appendChild(jump);
    if (!s.matched) {
      const add = el("button", { type: "button", className: "btn", textContent: "+ Hozzáadás" });
      add.addEventListener("click", () => {
        pushUndo();
        rv.added.push({ t: s.t, run: s.run || 0, code: s.code, note: `${s.label} (${s.depth} ${s.unit})` });
        rv.added.sort((a, b) => a.t - b.t);
        s.matched = true;
        renderReview();
        renderPoseSuspects();
        drawDepthChart();
        saveReview();
      });
      chip.appendChild(add);
    }
    list.appendChild(chip);
  }
  box.append(hdr, list);
}

function renderPoseMetrics() {
  const dl = $("poseMetrics");
  const ov = ps.data && ps.data.analysis && ps.data.analysis.overall;
  if (!ov) {
    dl.classList.add("hidden");
    dl.innerHTML = "";
    return;
  }
  const labels = {
    Gerinc_Szog_fok: ["Gerincszög", "°"],
    Orr_Lehajlas_pct: ["Orr-lehajlás", "%"],
    Max_Mancs_Melyseg_mm: ["Max. mancs-mélység", "mm"],
    Lepeshossz_mm: ["Lépéshossz", "mm"],
    Lepesfrekvencia_Hz: ["Lépésfrekvencia", "Hz"],
    Poz_Sebesseg_cm_mp: ["Póz-sebesség", "cm/s"],
    Hotpad_TestHossz_px: ["Átlagos testhossz", "px"],
    Hotpad_Osszehuzodas_pct: ["Test-összehúzódás", "%"],
    Hotpad_Fordulasi_Seb_fok_mp: ["Fordulási sebesség", "°/s"],
    Hotpad_Gerinc_Gorbulet_fok: ["Gerincgörbület", "°"],
  };
  dl.innerHTML = "";
  let any = false;
  for (const [k, [lbl, unit]] of Object.entries(labels)) {
    if (ov[k] === null || ov[k] === undefined) continue;
    any = true;
    dl.append(el("dt", { textContent: lbl }), el("dd", { textContent: `${ov[k]} ${unit}` }));
  }
  dl.classList.toggle("hidden", !any);
}

function drawPose(mediaTime) {
  drawPoseOverlay(mediaTime);
  drawReplay(mediaTime);
  drawDepthChart(mediaTime);
}

function stopPoseLoop() {
  const v = $("vidReview");
  if (ps.raf) { cancelAnimationFrame(ps.raf); ps.raf = 0; }
  if (ps.rvfc && v && typeof v.cancelVideoFrameCallback === "function") {
    v.cancelVideoFrameCallback(ps.rvfc);
    ps.rvfc = 0;
  }
}

function poseLoop(_now, meta) {
  const v = $("vidReview");
  const t = meta && Number.isFinite(meta.mediaTime) ? meta.mediaTime : undefined;
  drawPose(t);
  if (!v.paused) {
    if (typeof v.requestVideoFrameCallback === "function") {
      ps.rvfc = v.requestVideoFrameCallback(poseLoop);
    } else {
      ps.raf = requestAnimationFrame(poseLoop);
    }
  }
}

function renderPoseState() {
  const d = ps.data;
  const has = Boolean(d && d.pose && d.pose.frames.length);
  const running = d && d.runner && d.runner.state === "fut";
  const hotpad = (d && d.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad");
  $("posePanel").classList.remove("hidden");
  $("poseLead").textContent = hotpad
    ? "A program a beépített hotpad testhelyzet-modellel képkockánként megkeresi az egér nyolc felülnézeti testpontját (orr, fülek, nyak, hát, csípő, faroktő), rárajzolja a videóra, és alatta visszajátssza a mozgást."
    : "A program a beépített elemző motorral (YOLO + anatómiai illesztés, nagyított egér-kivágással) képkockánként megkeresi az egér kilenc testpontját, rárajzolja a videóra, és alatta a létrán is visszajátssza a mozgást.";
  $("btnPoseRun").textContent = has ? "Újraszámolás" : "Testhelyzet számítása";
  $("btnPoseRun").disabled = Boolean(running) || !(rv.cur && rv.cur.video);
  $("cnvReplay").classList.toggle("hidden", !has);
  $("poseActions").classList.toggle("hidden", !has);
  $("chkPoseEdit").disabled = !has;
  if ($("btnPoseToggle")) {
    $("btnPoseToggle").classList.toggle("hidden", !has);
    const vis = Boolean($("chkPoseShow") && $("chkPoseShow").checked);
    $("btnPoseToggle").setAttribute("aria-pressed", String(vis));
    $("btnPoseToggle").textContent = vis ? "Póz: Be" : "Póz: Ki";
  }
  let msg = "";
  let kind;
  if (running) msg = `Számolás: ${d.runner.message}`;
  else if (d && d.runner && d.runner.state === "hiba") { msg = d.runner.message; kind = "error"; }
  else if (has) {
    const n = d.pose.frames.length;
    const nPts = (d.points || []).length || 9;
    const found = d.pose.frames.filter((f) => {
      for (let k = 0; k < nPts; k++) if (f[1 + 3 * k] !== null) return true;
      return false;
    }).length;
    const eng = d.pose.engine ? ` · Motor: ${d.pose.engine}${d.custom_model ? " (saját)" : ""}` : "";
    const spaceNote = hotpad ? "" : (d.calibration ? " A létra milliméterben." : " A videó nincs kalibrálva: a rekonstrukció képpontban.");
    msg = `${n} képkocka, ${Math.round((found / n) * 100)}%-ban megtalálta az egeret${d.pose.fixed ? `; ${d.pose.fixed} képkockán kézzel javítva` : ""}.${eng}${spaceNote}`;
  } else if (rv.cur && !rv.cur.video) msg = "A videó nem található, így a testhelyzet nem számolható.";
  setStatus("stPose", msg, kind);
  if (d && d.points) {
    const sig = d.points.join(",");
    if ($("selPosePoint").dataset.sig !== sig) {
      $("selPosePoint").dataset.sig = sig;
      fillSelect($("selPosePoint"), [{ value: "", label: "–" }, ...d.points.map((p, k) => ({ value: String(k), label: d.labels[k] }))]);
    }
  }
  renderPoseSuspects();
  renderPoseMetrics();
  drawPose();
  loadPoseTrainStatus();
  if (ps.models) renderPoseModels(ps.models);
}

function renderAiProviderFields(pid) {
  if (!ps.aiMeta || !ps.aiMeta.providers) return;
  const meta = ps.aiMeta.providers.find((x) => x.id === pid) || ps.aiMeta.providers[0];
  if (!meta) return;
  const dl = $("dlAiModels");
  if (dl) dl.replaceChildren(...(meta.models || []).map((m) => el("option", { value: m })));
  $("inpAiModel").value = meta.model || meta.default_model || "";
  $("fldAiBaseUrl").classList.toggle("hidden", meta.id !== "openai_compat");
  $("inpAiBaseUrl").value = meta.base_url || meta.default_base_url || "";
  $("inpAiKey").placeholder = meta.key_placeholder || "";
  $("btnAiClear").classList.toggle("hidden", meta.source !== "settings");
  let txt = "Nincs kulcs megadva";
  if (meta.source === "local") txt = "Helyi szerver (kulcs nem szükséges)";
  else if (meta.configured) txt = `Kulcs beállítva (${meta.key_hint || meta.source})`;
  setStatus("stAiConfig", txt);
  if ($("revAiSummary")) {
    const modelTxt = meta.model || meta.default_model || "";
    $("revAiSummary").textContent = `${meta.label}${modelTxt ? ` (${modelTxt})` : ""} — ${txt}`;
  }
}

async function loadPoseAISettings() {
  try {
    const s = await (await api("/api/ai/settings")).json();
    ps.aiMeta = s;
    fillSelect($("selAiProvider"), (s.providers || []).map((p) => ({ value: p.id, label: p.label })));
    $("selAiProvider").value = s.provider;
    renderAiProviderFields(s.provider);
  } catch (_) { /* ignore */ }
}

function renderPoseModels(d) {
  if (!d) return;
  ps.models = d;
  if ($("poseModelRecDir") && d.recommended_dir) $("poseModelRecDir").textContent = d.recommended_dir;
  const act = d.active || {};
  const lad = act.ladder || {};
  const hp = act.hotpad || {};
  const srcLabel = (s) => ({ selected: "saját", trained: "tanított", builtin: "beépített", missing: "nincs" }[s] || s);

  if ($("poseModelBadge")) {
    const badge = $("poseModelBadge");
    const isHotpad = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad");
    const cur = isHotpad ? hp : lad;
    if (cur && cur.name) {
      badge.textContent = `Modell: ${cur.name} (${srcLabel(cur.source)})`;
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
  }
  const activeRow = $("poseModelActiveRow");
  if (activeRow) {
    activeRow.innerHTML = "";
    for (const [lbl, info] of [["Létra", lad], ["Hotpad", hp]]) {
      const txt = info && info.name ? `${lbl}: ${info.name} (${srcLabel(info.source)})` : `${lbl}: nincs modell`;
      activeRow.appendChild(el("span", { className: "pose-model-pill", textContent: txt }));
    }
  }
  if ($("inpPoseModelLadder")) $("inpPoseModelLadder").value = (d.custom && d.custom.ladder) || "";
  if ($("inpPoseModelHotpad")) $("inpPoseModelHotpad").value = (d.custom && d.custom.hotpad) || "";

  const list = $("lstPoseModels");
  if (!list) return;
  list.innerHTML = "";
  const items = d.discovered || [];
  if (!items.length) {
    list.appendChild(el("p", { className: "hint-line", textContent: "Nem találtam külső póz-modellt a Dokumentumok / Letöltések / models mappákban." }));
    return;
  }
  for (const m of items) {
    const card = el("div", { className: "model-card" });
    const info = el("div", { className: "model-card-info" });
    const top = el("div", { className: "model-card-top" });
    const badge = el("span", {
      className: `model-badge ${m.compatible ? "ok" : "warn"}`,
      textContent: m.compatible ? `YOLO .pt (${m.size_mb} MB)` : "SLEAP (.ckpt)",
    });
    top.append(el("strong", { textContent: m.name }), badge);
    info.append(top, el("span", { className: "model-path", textContent: m.path }), el("span", { className: "hint-line", textContent: m.note }));
    card.appendChild(info);
    if (m.compatible) {
      const acts = el("div", { className: "actions", style: "margin-top: 0" });
      for (const [k, lbl] of [["ladder", "Létra"], ["hotpad", "Hotpad"]]) {
        const b = el("button", { type: "button", className: k === m.suggested_kind ? "btn btn-primary btn-xs" : "btn btn-quiet btn-xs", textContent: `Használat (${lbl})` });
        b.addEventListener("click", () => savePoseModel(k, m.path));
        acts.appendChild(b);
      }
      card.appendChild(acts);
    }
    list.appendChild(card);
  }
}

async function loadPoseModels() {
  try {
    const d = await (await api("/api/pose/models")).json();
    renderPoseModels(d);
  } catch (_) { /* ignore */ }
}

async function savePoseModel(kind, path) {
  try {
    const d = await (await api("/api/pose/models", { method: "PUT", body: JSON.stringify({ kind, path }) })).json();
    renderPoseModels(d);
    const cur = (d.active && d.active[kind]) || {};
    setStatus("stPoseModels", path ? `${kind === "hotpad" ? "Hotpad" : "Létra"} modell beállítva: ${cur.name}` : "Visszaállítva az alapértelmezett modellre.", "ok");
    if (rv.cur) loadPose(rv.cur.folder);
  } catch (err) {
    setStatus("stPoseModels", err.message, "error");
  }
}

async function loadPoseTrainStatus() {
  if (!state.project) return;
  try {
    const t = await (await api("/api/review/pose/train")).json();
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    const cnt = (t.samples && t.samples[kind]) || 0;
    const mod = t.models && t.models[kind];
    $("poseTrainInfo").textContent = `${cnt} javított képkocka a projektben (${kind === "hotpad" ? "hotpad" : "létra"}).`
      + (mod ? ` Saját modell aktív (${mod.samples} minta, ${mod.epochs} korszak).` : " Legalább 4 javított képkocka kell a továbbtanításhoz.");
    $("btnPoseTrain").disabled = t.state === "fut" || cnt < 4;
    $("btnPoseTrainReset").classList.toggle("hidden", !mod);
    if (t.state === "fut") {
      setStatus("stPoseTrain", t.message);
      clearTimeout(ps.trainPoll);
      ps.trainPoll = setTimeout(loadPoseTrainStatus, 2000);
    } else if (t.state === "kész") {
      setStatus("stPoseTrain", t.message, "ok");
    } else if (t.state === "hiba") {
      setStatus("stPoseTrain", t.message, "error");
    } else {
      setStatus("stPoseTrain", "");
    }
  } catch (_) { /* ignore */ }
}

async function pollPoseBatch() {
  try {
    const b = await (await api("/api/review/pose/batch")).json();
    const running = b.state === "fut";
    if ($("foldPoseBatch") && running) $("foldPoseBatch").open = true;
    $("btnPoseBatch").disabled = running;
    $("btnPoseBatchCancel").classList.toggle("hidden", !running);
    setStatus("stPoseBatch", b.message || "", b.state === "hiba" ? "error" : (b.state === "kész" ? "ok" : undefined));
    if (running) {
      clearTimeout(ps.batchPoll);
      ps.batchPoll = setTimeout(pollPoseBatch, 1800);
    } else if (rv.cur) {
      loadPose(rv.cur.folder);
    }
  } catch (err) {
    setStatus("stPoseBatch", err.message, "error");
  }
}

async function loadPose(folder) {
  ps.folder = folder;
  ps.trace = false;
  $("btnPoseTrace").setAttribute("aria-pressed", "false");
  try {
    ps.data = await (await api(`/api/review/pose?folder=${encodeURIComponent(folder)}`)).json();
  } catch (err) {
    ps.data = null;
    setStatus("stPose", err.message, "error");
    return;
  }
  renderPoseState();
  clearTimeout(ps.poll);
  if (ps.data.runner && ps.data.runner.state === "fut") ps.poll = setTimeout(() => { if (ps.folder === folder) loadPose(folder); }, 1500);
  if (ps.data.batch && ps.data.batch.state === "fut") pollPoseBatch();
}

function poseHit(e) {
  // nearest point under the pointer, in original video pixels
  const r = videoRect();
  const fig = $("cnvPose").getBoundingClientRect();
  const x = (e.clientX - fig.left - r.x) / r.s;
  const y = (e.clientY - fig.top - r.y) / r.s;
  const i = poseFrameIndex($("vidReview").currentTime || 0);
  let best = null;
  if (i >= 0) {
    posePoints(i).forEach((p, k) => {
      if (!p) return;
      const d = Math.hypot(p.x - x, p.y - y) * r.s;
      if (d < 14 && (!best || d < best.d)) best = { k, d };
    });
  }
  return { x, y, i, best };
}

function drawLoupe(x, y) {
  const v = $("vidReview");
  const L = $("cnvLoupe");
  const ctx = L.getContext("2d");
  const p = ps.data.pose;
  const fx = (v.videoWidth || p.width) / (p.width || v.videoWidth); // a downscaled preview has fewer pixels
  const half = 14;
  ctx.imageSmoothingEnabled = false;
  ctx.clearRect(0, 0, L.width, L.height);
  try {
    ctx.drawImage(v, (x - half) * fx, (y - half) * fx, 2 * half * fx, 2 * half * fx, 0, 0, L.width, L.height);
  } catch (_) { /* frame not ready */ }
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(L.width / 2, 0); ctx.lineTo(L.width / 2, L.height);
  ctx.moveTo(0, L.height / 2); ctx.lineTo(L.width, L.height / 2);
  ctx.stroke();
}

async function saveFix(i, k, xy) {
  const p = ps.data.pose;
  const f = p.frames[i];
  if (xy) f.splice(1 + 3 * k, 3, xy[0], xy[1], -1);
  try {
    await api("/api/review/pose/fix", { method: "PUT", body: JSON.stringify({ folder: ps.folder, frame: p.first_frame + i,
      point: ps.data.points[k], x: xy ? xy[0] : null, y: xy ? xy[1] : null, who: $("inpReviewer").value.trim() }) });
    if (!xy) await loadPose(ps.folder);
    else drawPose();
  } catch (err) {
    setStatus("stPose", err.message, "error");
  }
}

function bindPose() {
  const cv = $("cnvPose");
  const v = $("vidReview");
  v.addEventListener("play", () => {
    stopPoseLoop();
    if (typeof v.requestVideoFrameCallback === "function") {
      ps.rvfc = v.requestVideoFrameCallback(poseLoop);
    } else {
      ps.raf = requestAnimationFrame(poseLoop);
    }
  });
  v.addEventListener("pause", stopPoseLoop);
  for (const ev of ["seeked", "timeupdate", "loadeddata"]) v.addEventListener(ev, () => { if (v.paused) drawPose(); });
  window.addEventListener("resize", drawPose);
  $("chkPoseShow").addEventListener("change", () => setPoseVisible($("chkPoseShow").checked));
  if ($("btnPoseToggle")) $("btnPoseToggle").addEventListener("click", () => setPoseVisible(!$("chkPoseShow").checked));
  if ($("chkPoseOutline")) $("chkPoseOutline").addEventListener("change", drawPose);
  if ($("selPoseSize")) $("selPoseSize").addEventListener("change", drawPose);
  $("chkPoseEdit").addEventListener("change", () => {
    const on = $("chkPoseEdit").checked;
    cv.classList.toggle("editing", on);
    $("poseEditHint").classList.toggle("hidden", !on);
    $("lblPosePoint").classList.toggle("hidden", !on);
    if (on) { v.pause(); $("chkPoseShow").checked = true; drawPose(); }
  });
  cv.addEventListener("pointerdown", (e) => {
    if (!$("chkPoseEdit").checked || !ps.data || !ps.data.pose) return;
    const h = poseHit(e);
    if (h.i < 0) return;
    const add = $("selPosePoint").value;
    const k = h.best ? h.best.k : add !== "" ? Number(add) : null;
    if (k === null) return;
    v.pause();
    ps.drag = { k, i: h.i, x: h.x, y: h.y };
    cv.setPointerCapture(e.pointerId);
    $("cnvLoupe").classList.remove("hidden");
    drawLoupe(h.x, h.y);
    drawPoseOverlay();
  });
  cv.addEventListener("pointermove", (e) => {
    if (!ps.drag) return;
    const h = poseHit(e);
    ps.drag.x = Math.round(h.x * 2) / 2; // half-pixel steps
    ps.drag.y = Math.round(h.y * 2) / 2;
    drawLoupe(ps.drag.x, ps.drag.y);
    drawPoseOverlay();
  });
  const end = () => {
    if (!ps.drag) return;
    const { k, i, x, y } = ps.drag;
    ps.drag = null;
    $("cnvLoupe").classList.add("hidden");
    $("selPosePoint").value = "";
    saveFix(i, k, [x, y]);
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("dblclick", (e) => {
    const h = poseHit(e);
    if (h.best && posePoints(h.i)[h.best.k].c < 0) saveFix(h.i, h.best.k, null);
  });
  $("btnPoseRun").addEventListener("click", async () => {
    try {
      const runs_only = $("chkPoseRunsOnly").checked;
      const high_accuracy = Boolean($("chkPoseHighAcc") && $("chkPoseHighAcc").checked);
      ps.data = await (await api("/api/review/pose", { method: "POST", body: JSON.stringify({ folder: rv.cur.folder, runs_only, high_accuracy }) })).json();
      renderPoseState();
      ps.poll = setTimeout(() => loadPose(rv.cur.folder), 1500);
    } catch (err) {
      setStatus("stPose", err.message, "error");
    }
  });
  $("btnPoseBatch").addEventListener("click", async () => {
    const folders = visibleReviewSubjects().map((x) => x.folder);
    try {
      await (await api("/api/review/pose/batch", {
        method: "POST",
        body: JSON.stringify({
          folders,
          runs_only: $("chkPoseBatchRuns").checked,
          only_missing: $("chkPoseBatchMissing").checked,
          high_accuracy: Boolean($("chkPoseBatchHighAcc") && $("chkPoseBatchHighAcc").checked),
        }),
      })).json();
      pollPoseBatch();
    } catch (err) {
      setStatus("stPoseBatch", err.message, "error");
    }
  });
  $("btnPoseBatchCancel").addEventListener("click", async () => {
    await api("/api/review/pose/cancel", { method: "POST" });
    pollPoseBatch();
  });
  $("cnvDepth").addEventListener("click", (e) => {
    const rect = $("cnvDepth").getBoundingClientRect();
    const x = e.clientX - rect.left;
    const span = reviewSpan();
    const frac = Math.max(0, Math.min(1, (x - 34) / Math.max(1, rect.width - 44)));
    const t = frac * span;
    v.currentTime = t;
  });
  $("selAiProvider").addEventListener("change", () => renderAiProviderFields($("selAiProvider").value));
  $("btnAiSave").addEventListener("click", async () => {
    const prov = $("selAiProvider").value;
    try {
      await api("/api/ai/settings", {
        method: "PUT",
        body: JSON.stringify({
          provider: prov,
          api_key: $("inpAiKey").value,
          model: $("inpAiModel").value,
          base_url: prov === "openai_compat" ? $("inpAiBaseUrl").value : null,
        }),
      });
      $("inpAiKey").value = "";
      await loadPoseAISettings();
    } catch (err) {
      setStatus("stAiConfig", err.message, "error");
    }
  });
  $("btnAiClear").addEventListener("click", async () => {
    await api("/api/ai/settings", { method: "PUT", body: JSON.stringify({ provider: $("selAiProvider").value, clear: true }) });
    await loadPoseAISettings();
  });
  const runAICheck = async (suspects) => {
    if (!rv.cur) return;
    const prov = $("selAiProvider").value;
    const fi = ps.data && ps.data.pose ? (ps.data.pose.first_frame + Math.max(0, poseFrameIndex(v.currentTime || 0))) : Math.round((v.currentTime || 0) * 30);
    setStatus("stPoseAI", "AI vision elemzés folyamatban…");
    try {
      const res = await (await api("/api/review/pose/ai-check", {
        method: "POST",
        body: JSON.stringify({
          folder: rv.cur.folder,
          frame: suspects ? null : fi,
          suspects,
          apply: true,
          provider: prov,
          model: $("inpAiModel").value,
          base_url: prov === "openai_compat" ? $("inpAiBaseUrl").value : null,
        }),
      })).json();
      ps.data = { ...res.state, runner: ps.data && ps.data.runner };
      renderPoseState();
      const notes = (res.results || []).slice(0, 3).map((r) => `#${r.frame} [${r.event_assessment}]: ${r.note}`).join(" | ");
      setStatus("stPoseAI", `${res.checked} képkocka ellenőrizve, ${res.applied_points} pont frissítve (${res.provider}/${res.model}). ${notes}`, "ok");
    } catch (err) {
      setStatus("stPoseAI", err.message, "error");
    }
  };
  $("btnPoseAICur").addEventListener("click", () => runAICheck(false));
  $("btnPoseAISuspect").addEventListener("click", () => runAICheck(true));
  $("btnPoseTrain").addEventListener("click", async () => {
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    try {
      await api("/api/review/pose/train", { method: "POST", body: JSON.stringify({ kind, epochs: Number($("inpPoseEpochs").value) || 15 }) });
      loadPoseTrainStatus();
    } catch (err) {
      setStatus("stPoseTrain", err.message, "error");
    }
  });
  $("btnPoseTrainReset").addEventListener("click", async () => {
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    await api(`/api/review/pose/train?kind=${encodeURIComponent(kind)}`, { method: "DELETE" });
    await loadPoseTrainStatus();
    if (rv.cur) loadPose(rv.cur.folder);
  });
  loadPoseAISettings();
  $("btnPoseTrace").addEventListener("click", () => {
    ps.trace = !ps.trace;
    $("btnPoseTrace").setAttribute("aria-pressed", String(ps.trace));
    drawReplay();
  });
  $("btnPoseSave").addEventListener("click", () => {
    $("cnvReplay").toBlob((b) => {
      if (!b) return;
      const a = el("a", { href: URL.createObjectURL(b), download: rv.blind ? `vak_${blindCode(rv.cur.folder)}_reconstruction.png` : `${rv.cur.animal}_${rv.cur.session}_reconstruction.png` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    });
  });
}

function bindHotpadBeep() {
  if (!$("btnBeepScan")) return;
  $("btnBeepScan").addEventListener("click", async () => {
    if (!rv.cur || rv.cur.kind !== "hotpad") return;
    setStatus("stBeep", "Hangsáv elemzése (csippanások keresése)…");
    $("btnBeepScan").disabled = true;
    try {
      const scan = await (await api("/api/review/hotpad/beeps", {
        method: "POST",
        body: JSON.stringify({
          folder: rv.cur.folder,
          freq_min: Number($("inpRevBeepFmin").value) || 800,
          freq_max: Number($("inpRevBeepFmax").value) || 6000,
          min_snr_db: Number($("inpRevBeepSnr").value) || 12,
          cutoff_s: Number($("inpRevBeepCutoff").value) || 30,
        }),
      })).json();
      rv.cur.beep_cache = scan;
      renderHotpadBeepPanel();
      if (scan.suggestion) {
        if (scan.suggestion.t_start !== null && scan.suggestion.t_start !== undefined) {
          $("inpBeepStart").value = Number(scan.suggestion.t_start).toFixed(2);
        }
        if (scan.suggestion.t_stop !== null && scan.suggestion.t_stop !== undefined) {
          $("inpBeepStop").value = Number(scan.suggestion.t_stop).toFixed(2);
        }
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
        updateBeepDelta();
      }
    } catch (err) {
      setStatus("stBeep", err.message, "error");
    } finally {
      $("btnBeepScan").disabled = !(rv.cur && rv.cur.video);
    }
  });
  $("btnBeepStartNow").addEventListener("click", () => {
    $("inpBeepStart").value = ($("vidReview").currentTime || 0).toFixed(2);
    updateBeepDelta();
    renderHotpadBeepChipsSelection();
    drawBeepWave(rv.cur && rv.cur.beep_cache);
  });
  $("btnBeepStopNow").addEventListener("click", () => {
    $("inpBeepStop").value = ($("vidReview").currentTime || 0).toFixed(2);
    updateBeepDelta();
    renderHotpadBeepChipsSelection();
    drawBeepWave(rv.cur && rv.cur.beep_cache);
  });
  for (const id of ["inpBeepStart", "inpBeepStop", "inpRevBeepCutoff"]) {
    $(id).addEventListener("input", () => {
      updateBeepDelta();
      renderHotpadBeepChipsSelection();
      drawBeepWave(rv.cur && rv.cur.beep_cache);
    });
  }
  $("cnvBeepWave").addEventListener("click", (e) => {
    const scan = rv.cur && rv.cur.beep_cache;
    if (!scan || !scan.duration_s) return;
    const rect = $("cnvBeepWave").getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    jumpAndListenBeep(frac * scan.duration_s);
  });
  $("btnBeepApply").addEventListener("click", async () => {
    if (!rv.cur || rv.cur.kind !== "hotpad") return;
    const tStart = Number($("inpBeepStart").value);
    const tStop = Number($("inpBeepStop").value);
    const cut = Number($("inpRevBeepCutoff").value) || 30;
    try {
      const d = await (await api("/api/review/hotpad/beeps/apply", {
        method: "PUT",
        body: JSON.stringify({ folder: rv.cur.folder, t_start: tStart, t_stop: tStop, cutoff_s: cut }),
      })).json();
      rv.cur = d;
      rv.decisions = { ...d.decisions };
      rv.added = d.added.map((a) => ({ ...a }));
      rv.types = { ...(d.types || {}) };
      rv.codeOptions = d.code_options || [];
      renderReview();
      renderReviewSubjects();
      renderHotpadEndpointPanel();
      renderHotpadBeepPanel();
      const ap = d.beep_applied || {};
      setStatus("stBeep", `Mentve: ${Number(ap.latency_s || 0).toFixed(2)} s (hang csippanás).`, "ok");
    } catch (err) {
      setStatus("stBeep", err.message, "error");
    }
  });
}

function bindReview() {
  bindPose();
  bindHotpadEndpoint();
  bindHotpadBeep();
  for (const id of ["selRevTest", "selRevSession", "selRevState"]) $(id).addEventListener("change", renderReviewSubjects);
  try { $("inpReviewer").value = localStorage.getItem("mks-reviewer") || ""; } catch (_) { /* storage unavailable */ }
  $("inpReviewer").addEventListener("input", saveReview);
  try {
    rv.blindCodes = JSON.parse(sessionStorage.getItem("mks-review-blind-codes") || "{}") || {};
    rv.blind = localStorage.getItem("mks-review-blind") === "1";
  } catch (_) { /* storage unavailable */ }
  if ($("chkRevBlind")) {
    $("chkRevBlind").addEventListener("change", () => setReviewBlind($("chkRevBlind").checked));
    setReviewBlind(rv.blind);
  }
  const v = $("vidReview");
  v.addEventListener("timeupdate", () => {
    if (rv.stopAt !== null && v.currentTime >= rv.stopAt) {
      v.pause();
      rv.stopAt = null;
    }
    updatePlayhead();
  });
  v.addEventListener("loadedmetadata", () => {
    rv.duration = v.duration || 0;
    v.playbackRate = Number(document.querySelector(".speed [aria-pressed='true']").dataset.speed);
    if (rv.cur) renderTimeline();
  });
  v.addEventListener("play", () => { $("btnPlay").textContent = "Szünet"; });
  v.addEventListener("pause", () => { $("btnPlay").textContent = "Lejátszás"; });
  $("btnPlay").addEventListener("click", () => {
    rv.stopAt = null;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  });
  $("btnPrevEv").addEventListener("click", () => gotoEvent(rv.idx - 1));
  $("btnNextEv").addEventListener("click", () => gotoEvent(rv.idx + 1));
  $("btnNextUnrev").addEventListener("click", gotoNextUnreviewed);
  $("btnPrevSuspect").addEventListener("click", () => gotoSuspect(-1));
  $("btnNextSuspect").addEventListener("click", () => gotoSuspect(1));
  $("btnRevKeys").addEventListener("click", () => { if ($("dlgRevKeys").showModal) $("dlgRevKeys").showModal(); });
  $("btnCloseRevKeys").addEventListener("click", () => $("dlgRevKeys").close());
  for (const b of document.querySelectorAll(".speed button")) {
    b.addEventListener("click", () => setReviewSpeed(Number(b.dataset.speed)));
  }
  $("revTimeline").addEventListener("click", (e) => {
    const r = $("revTimeline").getBoundingClientRect();
    const t = ((e.clientX - r.left) / r.width) * reviewSpan();
    rv.stopAt = null;
    if (rv.src) v.currentTime = Math.max(0, t);
    updatePlayhead();
  });
  $("btnPreview").addEventListener("click", async () => {
    try {
      const d = await (await api("/api/review/preview", { method: "POST", body: JSON.stringify({ folder: rv.cur.folder }) })).json();
      setReviewVideo(d);
    } catch (err) {
      setStatus("stReview", err.message, "error");
    }
  });
  document.addEventListener("keydown", onReviewKey);
  bindCompare();
}

/* ---------------------------------------------------------------- split-screen compare */
const cmp = { open: false, left: null, right: null, poseL: null, poseR: null, srcL: "", srcR: "", speed: 0.5, raf: 0, groups: {} };

function sessionOrderIdx(key) {
  const sessions = (state.project && state.project.sessions) || [];
  const i = sessions.findIndex((s) => s.key === key);
  return i < 0 ? 999 : i;
}

function effectiveFaultsCount(sub) {
  if (!sub) return 0;
  const dec = sub.decisions || {};
  const evs = sub.events || [];
  const ok = evs.filter((e) => dec[e.id] === "ok").length;
  const no = evs.filter((e) => dec[e.id] === "no").length;
  const added = (sub.added || []).length;
  return (ok || no || added) ? (ok + added) : evs.length;
}

function videoSrcForSubject(d) {
  if (!d || !d.video) return { src: "", note: "A videó nem található." };
  if (d.preview_ready) return { src: `/api/review/video?folder=${encodeURIComponent(d.folder)}&preview=1`, note: "" };
  if (d.video_playable) return { src: `/api/review/video?folder=${encodeURIComponent(d.folder)}`, note: "" };
  return { src: "", note: d.preview_state === "fut" ? "Az előnézet készül…" : "Ehhez a videóhoz még nincs böngészős előnézet (nyisd meg lent az Ellenőrzésben)." };
}

function cmpSubjectSpan(sub) {
  if (!sub) return 60;
  const ts = [...(sub.events || []).map((e) => e.t), ...(sub.runs || []).flatMap((r) => [r.start, r.end]), ...(sub.added || []).map((a) => a.t)];
  const dur = ts.length ? Math.max(...ts) + 5 : 60;
  return Math.max(dur, 1);
}

function cmpOffset(side) {
  const sub = side === "L" ? cmp.left : cmp.right;
  if ($("chkCmpAlignRun").checked && sub && sub.runs && sub.runs.length) {
    return Math.max(0, sub.runs[0].start - 0.5);
  }
  return 0;
}

function cmpSpan() {
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  const dL = (Number.isFinite(vL.duration) && vL.duration > 0) ? vL.duration : cmpSubjectSpan(cmp.left);
  const dR = (Number.isFinite(vR.duration) && vR.duration > 0) ? vR.duration : cmpSubjectSpan(cmp.right);
  return Math.max(1, dL - cmpOffset("L"), dR - cmpOffset("R"));
}

function drawPoseOverlayFor(v, cv, poseData, showPose) {
  const ctx = cv.getContext("2d");
  const r = videoRectFor(v, poseData);
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(r.W * dpr) || cv.height !== Math.round(r.H * dpr)) {
    cv.width = Math.round(r.W * dpr);
    cv.height = Math.round(r.H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.W, r.H);
  if (!showPose || !poseData || !poseData.pose) return;
  const i = poseFrameIndexFor(poseData, v.currentTime || 0);
  if (i < 0) return;
  const sz = poseDrawSizes();
  drawSkeletonFor(ctx, posePointsFor(poseData, i), poseData.bones, (p) => [r.x + p.x * r.s, r.y + p.y * r.s], { r: sz.cmpR, width: sz.cmpW });
}

function drawCompare() {
  const showPose = $("chkCmpPose").checked;
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  drawPoseOverlayFor(vL, $("cnvCmpL"), cmp.poseL, showPose);
  drawPoseOverlayFor(vR, $("cnvCmpR"), cmp.poseR, showPose);
  drawDepthChartFor($("cnvCmpDepthL"), cmp.poseL, vL.currentTime || 0, cmpSubjectSpan(cmp.left));
  drawDepthChartFor($("cnvCmpDepthR"), cmp.poseR, vR.currentTime || 0, cmpSubjectSpan(cmp.right));
}

function updateCompareUI() {
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  const relL = Math.max(0, (vL.currentTime || 0) - cmpOffset("L"));
  const relR = Math.max(0, (vR.currentTime || 0) - cmpOffset("R"));
  const rel = cmp.srcL ? relL : relR;
  const span = cmpSpan();
  $("rngCmpSync").value = String(Math.round(Math.max(0, Math.min(1, rel / span)) * 1000));
  $("outCmpTime").textContent = fmtT(rel);
  drawCompare();
}

function cmpLoop() {
  updateCompareUI();
  if (!$("vidCmpL").paused || !$("vidCmpR").paused) {
    cmp.raf = requestAnimationFrame(cmpLoop);
  }
}

function pauseCompare() {
  $("vidCmpL").pause();
  $("vidCmpR").pause();
  cancelAnimationFrame(cmp.raf);
  $("btnCmpPlay").textContent = "Lejátszás";
}

function seekCompare(relT) {
  const tRel = Math.max(0, Math.min(cmpSpan(), relT));
  if (cmp.srcL) $("vidCmpL").currentTime = cmpOffset("L") + tRel;
  if (cmp.srcR) $("vidCmpR").currentTime = cmpOffset("R") + tRel;
  updateCompareUI();
}

function renderCompareDelta() {
  const box = $("cmpDelta");
  if (!cmp.left || !cmp.right) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const fL = effectiveFaultsCount(cmp.left);
  const fR = effectiveFaultsCount(cmp.right);
  const cards = [
    { label: "Lábhibák (érvényes)", a: fL, b: fR, unit: "db", lowerBetter: true },
    { label: "Futások", a: cmp.left.runs.length, b: cmp.right.runs.length, unit: "db", neutral: true },
  ];
  const ovL = cmp.poseL && cmp.poseL.analysis && cmp.poseL.analysis.overall;
  const ovR = cmp.poseR && cmp.poseR.analysis && cmp.poseR.analysis.overall;
  if (ovL && ovR) {
    for (const [key, label, unit, lowerBetter] of [
      ["Max_Mancs_Melyseg_mm", "Max. mancs-mélység", "mm", true],
      ["Gerinc_Szog_fok", "Gerincszög", "°", false],
      ["Lepeshossz_mm", "Lépéshossz", "mm", false],
      ["Poz_Sebesseg_cm_mp", "Póz-sebesség", "cm/s", false],
    ]) {
      if (ovL[key] !== null && ovL[key] !== undefined && ovR[key] !== null && ovR[key] !== undefined) {
        cards.push({ label, a: Number(ovL[key]), b: Number(ovR[key]), unit, lowerBetter });
      }
    }
  }
  box.innerHTML = "";
  for (const c of cards) {
    const card = el("div", { className: "compare-delta-card" });
    card.appendChild(el("span", { className: "compare-delta-label", textContent: c.label }));
    const row = el("div", { className: "compare-delta-vals" });
    const diff = Math.round((c.b - c.a) * 100) / 100;
    const sign = diff > 0 ? "+" : "";
    let cls = "delta-neutral";
    if (!c.neutral && diff !== 0) {
      const improved = c.lowerBetter ? diff < 0 : diff > 0;
      cls = improved ? "delta-better" : "delta-worse";
    }
    const fmtV = (v) => String(v).replace(".", ",");
    row.append(
      el("span", { textContent: `${fmtV(c.a)} → ${fmtV(c.b)} ${c.unit}` }),
      el("span", { className: `compare-delta-pill ${cls}`, textContent: `${sign}${fmtV(diff)} ${c.unit}` }),
    );
    card.appendChild(row);
    box.appendChild(card);
  }
  box.classList.remove("hidden");
}

async function loadCompareSide(side, folder) {
  if (!folder) return;
  const isL = side === "L";
  const v = $(isL ? "vidCmpL" : "vidCmpR");
  const noVid = $(isL ? "noVidCmpL" : "noVidCmpR");
  try {
    const [d, p] = await Promise.all([
      api(`/api/review/subject?folder=${encodeURIComponent(folder)}`).then((r) => r.json()),
      api(`/api/review/pose?folder=${encodeURIComponent(folder)}`).then((r) => r.json()).catch(() => null),
    ]);
    if (isL) { cmp.left = d; cmp.poseL = p; }
    else { cmp.right = d; cmp.poseR = p; }
    $(isL ? "hCmpLeft" : "hCmpRight").textContent = `${d.animal} · ${TEST_LABELS[d.test] || d.test} · ${sessionLabel(d.session)}`;
    $(isL ? "metaCmpLeft" : "metaCmpRight").textContent = `${d.runs.length} futás · ${effectiveFaultsCount(d)} hiba`;
    const { src, note } = videoSrcForSubject(d);
    const curSrc = isL ? cmp.srcL : cmp.srcR;
    if (src !== curSrc) {
      if (isL) cmp.srcL = src; else cmp.srcR = src;
      if (src) v.src = src;
      else v.removeAttribute("src");
      v.load();
    }
    noVid.textContent = note;
    noVid.classList.toggle("hidden", !note);
    renderCompareDelta();
    seekCompare(0);
  } catch (err) {
    setStatus("stCompare", err.message, "error");
  }
}

function syncCompareSideSelects() {
  const pairKey = $("selCmpPair").value;
  const items = pairKey === "__free__" ? rv.subjects : (cmp.groups[pairKey] || rv.subjects);
  const opts = items.map((x) => ({
    value: x.folder,
    label: pairKey === "__free__"
      ? `${x.animal} · ${TEST_LABELS[x.test] || x.test} · ${sessionLabel(x.session)}`
      : `${sessionLabel(x.session)} (${x.runs} futás, ${x.confirmed + x.added || x.found} hiba)`,
  }));
  fillSelect($("selCmpLeft"), opts);
  fillSelect($("selCmpRight"), opts);
  if (opts.length >= 2) {
    $("selCmpLeft").value = opts[0].value;
    $("selCmpRight").value = opts[pairKey === "__free__" ? 1 : opts.length - 1].value;
  }
}

function refreshCompareOptions() {
  const btn = $("btnRevCompare");
  if (!btn) return;
  const groups = {};
  for (const s of rv.subjects) {
    const key = `${s.animal}:::${s.test}`;
    groups[key] = groups[key] || [];
    groups[key].push(s);
  }
  for (const arr of Object.values(groups)) {
    arr.sort((a, b) => sessionOrderIdx(a.session) - sessionOrderIdx(b.session));
  }
  cmp.groups = groups;
  const multi = Object.entries(groups).filter(([, arr]) => arr.length >= 2);
  btn.disabled = rv.subjects.length < 2 || rv.blind;  // the comparison names the animals and sessions
  btn.title = rv.blind ? "Vak átnézés közben nem érhető el" : "";
  if ((rv.subjects.length < 2 || rv.blind) && cmp.open) {
    cmp.open = false;
    $("secCompare").classList.add("hidden");
    btn.setAttribute("aria-pressed", "false");
    pauseCompare();
    return;
  }
  const pairOpts = multi.map(([k, arr]) => ({
    value: k,
    label: `${arr[0].animal} · ${TEST_LABELS[arr[0].test] || arr[0].test} (${arr.length} alkalom)`,
  }));
  pairOpts.push({ value: "__free__", label: "Szabad választás (bármely két mérés)" });
  const prevPair = $("selCmpPair").value;
  fillSelect($("selCmpPair"), pairOpts);
  if (pairOpts.some((o) => o.value === prevPair)) $("selCmpPair").value = prevPair;
  syncCompareSideSelects();
  if (cmp.open) {
    loadCompareSide("L", $("selCmpLeft").value);
    loadCompareSide("R", $("selCmpRight").value);
  }
}

function bindCompare() {
  const btn = $("btnRevCompare");
  if (!btn) return;
  const toggleOpen = (open) => {
    cmp.open = open;
    $("secCompare").classList.toggle("hidden", !open);
    btn.setAttribute("aria-pressed", String(open));
    if (open) {
      loadCompareSide("L", $("selCmpLeft").value);
      loadCompareSide("R", $("selCmpRight").value);
      $("secCompare").scrollIntoView({ behavior: "smooth", block: "start" });
    } else {
      pauseCompare();
    }
  };
  btn.addEventListener("click", () => toggleOpen(!cmp.open));
  $("btnCmpClose").addEventListener("click", () => toggleOpen(false));
  $("selCmpPair").addEventListener("change", () => {
    pauseCompare();
    syncCompareSideSelects();
    loadCompareSide("L", $("selCmpLeft").value);
    loadCompareSide("R", $("selCmpRight").value);
  });
  $("selCmpLeft").addEventListener("change", () => {
    pauseCompare();
    loadCompareSide("L", $("selCmpLeft").value);
  });
  $("selCmpRight").addEventListener("change", () => {
    pauseCompare();
    loadCompareSide("R", $("selCmpRight").value);
  });
  $("btnCmpPlay").addEventListener("click", () => {
    const vL = $("vidCmpL");
    const vR = $("vidCmpR");
    if (!vL.paused || !vR.paused) {
      pauseCompare();
      return;
    }
    vL.playbackRate = cmp.speed;
    vR.playbackRate = cmp.speed;
    if (cmp.srcL) vL.play().catch(() => {});
    if (cmp.srcR) vR.play().catch(() => {});
    $("btnCmpPlay").textContent = "Szünet";
    cmpLoop();
  });
  $("btnCmpRestart").addEventListener("click", () => {
    pauseCompare();
    seekCompare(0);
  });
  for (const b of document.querySelectorAll(".cmp-speed button")) {
    b.addEventListener("click", () => {
      cmp.speed = Number(b.dataset.speed);
      for (const x of document.querySelectorAll(".cmp-speed button")) {
        x.setAttribute("aria-pressed", String(Number(x.dataset.speed) === cmp.speed));
      }
      $("vidCmpL").playbackRate = cmp.speed;
      $("vidCmpR").playbackRate = cmp.speed;
    });
  }
  $("rngCmpSync").addEventListener("input", () => {
    const frac = Number($("rngCmpSync").value) / 1000;
    seekCompare(frac * cmpSpan());
  });
  $("chkCmpPose").addEventListener("change", drawCompare);
  $("chkCmpAlignRun").addEventListener("change", () => {
    pauseCompare();
    seekCompare(0);
  });
  for (const [cvId, side] of [["cnvCmpDepthL", "L"], ["cnvCmpDepthR", "R"]]) {
    $(cvId).addEventListener("click", (e) => {
      const cv = $(cvId);
      const sub = side === "L" ? cmp.left : cmp.right;
      const rect = cv.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left - 34) / Math.max(1, rect.width - 44)));
      const absT = frac * cmpSubjectSpan(sub);
      seekCompare(Math.max(0, absT - cmpOffset(side)));
    });
  }
  for (const vId of ["vidCmpL", "vidCmpR"]) {
    const v = $(vId);
    v.addEventListener("loadedmetadata", () => seekCompare(0));
    v.addEventListener("pause", () => {
      if ($("vidCmpL").paused && $("vidCmpR").paused) $("btnCmpPlay").textContent = "Lejátszás";
    });
  }
}

/* ---------------------------------------------------------------- statistics */
const sx = { data: null, timer: null, rungProfile: null };
const FIG_LABELS = {
  hotpad_kaplan_meier: "Hotpad: Kaplan–Meier görbék", letra_hiba_hoterkep: "Létra: hibák helye",
};

function fmtP(v) {
  const x = Number(v);
  if (v === "" || v === null || v === undefined || Number.isNaN(x)) return "–";
  return x < 0.001 ? "< 0,001" : x.toFixed(3).replace(".", ",");
}

async function loadRungProfile() {
  const sum = $("rungProfileSummary");
  if (!sum) return;
  const useRev = $("chkStatReview") ? $("chkStatReview").checked : true;
  if ($("lnkRungCsv")) $("lnkRungCsv").href = `/api/stats/rung-profile.csv?use_review=${useRev ? 1 : 0}`;
  try {
    sx.rungProfile = await (await api(`/api/stats/rung-profile?use_review=${useRev ? 1 : 0}`)).json();
    renderRungProfile(sx.rungProfile);
  } catch (_) {
    sum.innerHTML = "";
  }
}

function renderRungProfile(d) {
  const sum = $("rungProfileSummary");
  const hmBox = $("rungHeatmapBox");
  const hsBox = $("rungHotspots");
  const pawBox = $("pawBreakdownBox");
  const empty = $("rungEmpty");
  const noRungs = $("rungNoRungsNote");
  if (!d || !sum) return;
  sum.innerHTML = "";
  const tot = d.totals || {};
  if (d.ready) {
    sum.appendChild(el("span", { className: "qc-pill", textContent: `${tot.runs || 0} futás · ${tot.total_paw || 0} mancshiba` }));
    if (tot.total_paw > 0) {
      const fp = Math.round((100 * (tot.forepaw || 0)) / tot.total_paw);
      const hp = Math.round((100 * (tot.hindpaw || 0)) / tot.total_paw);
      if (fp || hp) sum.appendChild(el("span", { className: "qc-pill", textContent: `Mellső ${fp}% · Hátsó ${hp}%` }));
    }
  }
  if ($("secRungHeatmap") && d.ready && (tot.total_paw || 0) > 0) $("secRungHeatmap").open = true;

  empty.classList.toggle("hidden", Boolean(d.ready));
  if (!d.ready) {
    hmBox.classList.add("hidden");
    hsBox.classList.add("hidden");
    pawBox.classList.add("hidden");
    noRungs.classList.add("hidden");
    return;
  }

  const showRungs = Boolean(d.has_rungs && d.rungs && d.rungs.length);
  noRungs.classList.toggle("hidden", showRungs);
  hmBox.classList.toggle("hidden", !showRungs);
  hsBox.classList.toggle("hidden", !(showRungs && d.hotspots && d.hotspots.length));

  if (showRungs) {
    const metric = ($("selRungMetric") && $("selRungMetric").value) || "per_run";
    const maxVal = Math.max(metric === "count" ? (d.max_count || 0) : (d.max_per_run || 0), 0.001);
    hsBox.innerHTML = "";
    hsBox.appendChild(el("strong", { textContent: "Legkritikusabb fokok:" }));
    for (const h of d.hotspots || []) {
      hsBox.appendChild(el("span", { className: "qc-pill", textContent: `${h.rung}. fok: ${h.count} db (${fmtNumHu(h.per_run)}/futás)` }));
    }

    hmBox.innerHTML = "";
    const tbl = el("table", { className: "rung-hm-table" });
    const thead = el("thead");
    const hr = el("tr");
    hr.appendChild(el("th", { className: "rung-row-lbl", textContent: "Csoport · Alkalom" }));
    for (const rId of d.rungs) hr.appendChild(el("th", { textContent: String(rId) }));
    hr.appendChild(el("th", { textContent: "Össz." }));
    thead.appendChild(hr);
    tbl.appendChild(thead);

    const tbody = el("tbody");
    for (const row of d.heatmap || []) {
      const tr = el("tr");
      tr.appendChild(el("td", { className: "rung-row-lbl", textContent: `${row.group} · ${row.session} (n=${row.animals})` }));
      for (const rId of d.rungs) {
        const k = String(rId);
        const val = metric === "count" ? (row.counts[k] || 0) : (row.per_run[k] || 0);
        const cnt = row.counts[k] || 0;
        const pct = Math.min(82, Math.round((val / maxVal) * 82));
        const td = el("td", {
          className: "rung-cell",
          textContent: cnt ? (metric === "count" ? String(cnt) : fmtNumHu(Number(val.toFixed(2)))) : "·",
          title: `${row.group} · ${row.session} — ${rId}. fok: ${cnt} hiba (${fmtNumHu(row.per_run[k] || 0)}/futás)`,
        });
        if (cnt > 0) td.style.background = `color-mix(in srgb, var(--danger) ${Math.max(14, pct)}%, var(--surface))`;
        tr.appendChild(td);
      }
      tr.appendChild(el("td", { textContent: String(row.total_faults) }));
      tbody.appendChild(tr);
    }
    tbl.appendChild(tbody);
    hmBox.appendChild(tbl);
  }

  const pb = d.paw_breakdown || [];
  pawBox.classList.toggle("hidden", !pb.length);
  if (pb.length) {
    const bars = $("pawBars");
    const tbody = $("tblPawBreakdown").tBodies[0];
    bars.innerHTML = "";
    tbody.innerHTML = "";
    for (const r of pb) {
      const brow = el("div", { className: "paw-bar-row" });
      brow.appendChild(el("span", { textContent: `${r.group} · ${r.session}` }));
      const stack = el("div", { className: "paw-stack-bar" });
      if (r.fore_pct > 0) stack.appendChild(el("span", { className: "paw-seg-fore", style: `width: ${r.fore_pct}%`, title: `Mellső: ${r.forepaw} (${r.fore_pct}%)` }));
      if (r.hind_pct > 0) stack.appendChild(el("span", { className: "paw-seg-hind", style: `width: ${r.hind_pct}%`, title: `Hátsó: ${r.hindpaw} (${r.hind_pct}%)` }));
      if (r.gen_pct > 0) stack.appendChild(el("span", { className: "paw-seg-gen", style: `width: ${r.gen_pct}%`, title: `Egyéb: ${r.general_paw} (${r.gen_pct}%)` }));
      brow.appendChild(stack);
      brow.appendChild(el("span", { className: "mono", textContent: `${r.forepaw} / ${r.hindpaw} / ${r.general_paw}` }));
      bars.appendChild(brow);

      const tr = el("tr");
      tr.append(
        el("td", { textContent: r.group }),
        el("td", { textContent: r.session }),
        el("td", { textContent: String(r.animals) }),
        el("td", { textContent: String(r.runs) }),
        el("td", { textContent: `${r.forepaw} (${fmtNumHu(r.fore_pct)}%)` }),
        el("td", { textContent: `${r.hindpaw} (${fmtNumHu(r.hind_pct)}%)` }),
        el("td", { textContent: String(r.general_paw) }),
        el("td", { textContent: fmtNumHu(r.total_paw_per_run) }),
        el("td", { textContent: String(r.nose) }),
      );
      tbody.appendChild(tr);
    }
  }
}

async function loadStats() {
  try {
    sx.data = await (await api("/api/stats")).json();
    renderStats();
    loadStatQualityCheck();
    loadRungProfile();
    loadStatExplorer();
    if (sx.data.runner.state === "fut") pollStats();
  } catch (err) {
    setStatus("stStat", err.message, "error");
  }
}

/* ---------------------------------------------------------------- stats explorer & interactive chart builder */
const exp = { data: null, measureId: "", measureXId: "", selSessions: new Set(), selGroups: new Set() };
const CHART_COLORS = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2", "#db2777"];

function _escSvg(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function _fmtStatNum(v, dec = 2) {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return "–";
  const n = Number(v);
  return (Math.abs(n) >= 1000 ? n.toFixed(0) : (Math.abs(n) < 0.1 && n !== 0 ? n.toFixed(3) : n.toFixed(dec))).replace(".", ",");
}

function _fmtDelta(v, pct) {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return "–";
  const n = Number(v);
  const sign = n > 0 ? "+" : "";
  const pStr = (pct !== null && pct !== undefined && Number.isFinite(Number(pct)))
    ? ` (${Number(pct) > 0 ? "+" : ""}${Number(pct).toFixed(1).replace(".", ",")}%)`
    : "";
  return `${sign}${_fmtStatNum(n)}${pStr}`;
}

function _sigBadge(p, q, method) {
  if (p === null || p === undefined || !Number.isFinite(Number(p))) return el("span", { className: "dim", textContent: "–" });
  const pv = Number(p);
  const star = pv < 0.001 ? "***" : pv < 0.01 ? "**" : pv < 0.05 ? "*" : "ns";
  const cls = pv < 0.05 ? "sig-pill sig" : pv < 0.10 ? "sig-pill trend" : "sig-pill";
  const qTip = (q !== null && q !== undefined && Number.isFinite(Number(q))) ? ` · q(FDR)=${fmtP(q)}` : "";
  return el("span", {
    className: cls,
    textContent: `p=${fmtP(pv)}${star !== "ns" ? " " + star : ""}`,
    title: `${method || ""}${qTip}`.trim(),
  });
}

function _hashJitter(id) {
  let h = 2166136261;
  const s = String(id || "");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 1000) / 500 - 1;
}

function _niceTicks(lo, hi, count = 5) {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return { min: 0, max: 1, ticks: [0, 0.5, 1] };
  if (hi <= lo) {
    const pad = Math.abs(lo) * 0.2 || 1;
    lo -= pad;
    hi += pad;
  }
  const span = hi - lo;
  const rawStep = span / Math.max(2, count);
  const mag = 10 ** Math.floor(Math.log10(rawStep));
  const norm = rawStep / mag;
  const mult = norm <= 1.2 ? 1 : norm <= 2.5 ? 2 : norm <= 5.5 ? 5 : 10;
  const step = mult * mag;
  const niceMin = Math.floor(lo / step) * step;
  const niceMax = Math.ceil(hi / step) * step;
  const ticks = [];
  for (let v = niceMin; v <= niceMax + step * 0.01; v += step) ticks.push(Number(v.toPrecision(10)));
  return { min: niceMin, max: niceMax, ticks };
}

function _studentTPValue(r, n) {
  if (n < 3 || Math.abs(r) >= 1) return Math.abs(r) >= 1 && n >= 3 ? 0 : 1;
  const df = n - 2;
  const t = Math.abs(r) * Math.sqrt(df / (1 - r * r));
  const x = df / (df + t * t);
  const logGamma = (z) => {
    const g = 7;
    const c = [0.9999999999998099, 676.5203681218851, -1259.1392167224028, 771.3234287776531, -176.6150291621406, 12.507343278686905, -0.13857109526572012, 9.984369578019572e-6, 1.5056327351493116e-7];
    let z0 = z - 1;
    let sum = c[0];
    for (let i = 1; i < g + 2; i++) sum += c[i] / (z0 + i);
    const t0 = z0 + g + 0.5;
    return 0.5 * Math.log(2 * Math.PI) + (z0 + 0.5) * Math.log(t0) - t0 + Math.log(sum);
  };
  const betacf = (a, b, x0) => {
    let qab = a + b, qap = a + 1, qam = a - 1;
    let c = 1, d = 1 - qab * x0 / qap;
    if (Math.abs(d) < 1e-30) d = 1e-30;
    d = 1 / d;
    let h = d;
    for (let m = 1; m <= 80; m++) {
      const m2 = 2 * m;
      let aa = m * (b - m) * x0 / ((qam + m2) * (a + m2));
      d = 1 + aa * d; if (Math.abs(d) < 1e-30) d = 1e-30;
      c = 1 + aa / c; if (Math.abs(c) < 1e-30) c = 1e-30;
      d = 1 / d; h *= d * c;
      aa = -(a + m) * (qab + m) * x0 / ((a + m2) * (qap + m2));
      d = 1 + aa * d; if (Math.abs(d) < 1e-30) d = 1e-30;
      c = 1 + aa / c; if (Math.abs(c) < 1e-30) c = 1e-30;
      d = 1 / d;
      const del = d * c;
      h *= del;
      if (Math.abs(del - 1) < 1e-9) break;
    }
    return h;
  };
  const a = 0.5 * df, b = 0.5;
  const bt = Math.exp(logGamma(a + b) - logGamma(a) - logGamma(b) + a * Math.log(x) + b * Math.log(1 - x));
  return Math.max(0, Math.min(1, x < (a + 1) / (a + b + 2) ? bt * betacf(a, b, x) / a : 1 - bt * betacf(b, a, 1 - x) / b));
}

async function loadStatExplorer() {
  if (!$("secStatExplorer")) return;
  const useRev = $("chkStatReview") ? $("chkStatReview").checked : true;
  const gcol = ($("selExpGroupCol") && $("selExpGroupCol").value) || "Csoport";
  const stest = ($("selExpStatTest") && $("selExpStatTest").value) || "auto";
  const base = ($("selExpBase") && $("selExpBase").value) || "";
  const comp = ($("selExpComp") && $("selExpComp").value) || "";
  const qs = `use_review=${useRev ? 1 : 0}&group_col=${encodeURIComponent(gcol)}&stat_test=${encodeURIComponent(stest)}&baseline=${encodeURIComponent(base)}&compare=${encodeURIComponent(comp)}`;
  if ($("lnkExpCsv")) $("lnkExpCsv").href = `/api/stats/explore.csv?${qs}`;
  try {
    const d = await (await api(`/api/stats/explore?${qs}`)).json();
    exp.data = d;
    renderStatExplorer();
  } catch (err) {
    if ($("expEmpty")) {
      $("expEmpty").textContent = err.message;
      $("expEmpty").classList.remove("hidden");
    }
  }
}

function renderStatExplorer() {
  const d = exp.data;
  if (!d) return;
  const cols = (d.group_columns || []).filter((c) => !c.numeric && c.n_values >= 1);
  if ($("selExpGroupCol")) {
    fillSelect($("selExpGroupCol"), cols.length ? cols.map((c) => ({ value: c.name, label: c.name })) : [{ value: "", label: "Mind" }]);
    if (d.group_col && cols.some((c) => c.name === d.group_col)) $("selExpGroupCol").value = d.group_col;
  }
  const sOpts = (d.sessions || []).map((s) => ({ value: s.name, label: s.name }));
  if ($("selExpBase")) {
    fillSelect($("selExpBase"), sOpts);
    if (d.baseline) $("selExpBase").value = d.baseline;
  }
  if ($("selExpComp")) {
    fillSelect($("selExpComp"), sOpts);
    if (d.compare) $("selExpComp").value = d.compare;
  }

  const ready = Boolean(d.ready && d.measures && d.measures.length);
  $("expEmpty").classList.toggle("hidden", ready);
  $("tblExpAll").closest(".table-wrap").classList.toggle("hidden", !ready);
  if ($("secChartBuilder")) $("secChartBuilder").classList.toggle("hidden", !ready);
  if (!ready) return;

  const view = ($("selExpView") && $("selExpView").value) || "change";
  const thead = $("tblExpAll").tHead;
  const tbody = $("tblExpAll").tBodies[0];
  thead.innerHTML = "";
  tbody.innerHTML = "";

  const mMap = Object.fromEntries(d.measures.map((m) => [m.id, m]));
  if (view === "sessions") {
    const hr = el("tr");
    for (const h of ["Mutató", "Csoport", ...(d.sessions || []).map((s) => s.name), "Csoport p (utolsó)"]) {
      hr.appendChild(el("th", { scope: "col", textContent: h }));
    }
    thead.appendChild(hr);
    for (const m of d.measures) {
      const bLast = (m.between_tests || {})[d.compare] || {};
      const groups = (d.groups || []).filter((g) => (d.sessions || []).some((s) => ((m.summary[g] || {})[s.name] || {}).n > 0));
      groups.forEach((g, gi) => {
        const tr = el("tr");
        if (m.id === exp.measureId) tr.classList.add("current");
        tr.appendChild(el("td", { textContent: m.unit ? `${m.label} (${m.unit})` : m.label }));
        tr.appendChild(el("td", { textContent: g }));
        for (const s of d.sessions || []) {
          const st = (m.summary[g] || {})[s.name] || {};
          const txt = st.n ? `${_fmtStatNum(st.mean)}${st.sem !== null ? ` ± ${_fmtStatNum(st.sem)}` : ""} (n=${st.n})` : "–";
          tr.appendChild(el("td", { className: "mono", textContent: txt }));
        }
        const tdP = el("td");
        if (gi === 0) tdP.appendChild(_sigBadge(bLast.p_value, bLast.q_FDR, bLast.method));
        tr.appendChild(tdP);
        tr.addEventListener("click", () => selectExplorerMeasure(m.id));
        tbody.appendChild(tr);
      });
    }
  } else {
    const hr = el("tr");
    for (const h of ["Mutató", "Csoport", `Előtte (${d.baseline})`, `Utána (${d.compare})`, "Változás (Δ / %)", "Változás p", "Csoport p (Utána)", "Δ csoport p", "Módszer"]) {
      hr.appendChild(el("th", { scope: "col", textContent: h }));
    }
    thead.appendChild(hr);
    const seenRow = new Set();
    for (const r of d.overview_rows || []) {
      const m = mMap[r.measure_id];
      const tr = el("tr");
      if (r.measure_id === exp.measureId) tr.classList.add("current");
      const firstOfM = !seenRow.has(r.measure_id);
      seenRow.add(r.measure_id);

      tr.appendChild(el("td", { textContent: r.unit ? `${r.label} (${r.unit})` : r.label }));
      tr.appendChild(el("td", { textContent: r.group }));
      tr.appendChild(el("td", { className: "mono", textContent: r.baseline_n ? `${_fmtStatNum(r.baseline_mean)}${r.baseline_sem !== null ? ` ± ${_fmtStatNum(r.baseline_sem)}` : ""} (n=${r.baseline_n})` : "–" }));
      tr.appendChild(el("td", { className: "mono", textContent: r.compare_n ? `${_fmtStatNum(r.compare_mean)}${r.compare_sem !== null ? ` ± ${_fmtStatNum(r.compare_sem)}` : ""} (n=${r.compare_n})` : "–" }));
      const tdD = el("td", { className: `mono ${r.delta_mean > 0 ? "delta-up" : r.delta_mean < 0 ? "delta-down" : ""}`, textContent: _fmtDelta(r.delta_mean, r.delta_pct) });
      tr.appendChild(tdD);
      const tdCp = el("td");
      tdCp.appendChild(_sigBadge(r.change_p, r.change_q, r.change_method));
      tr.appendChild(tdCp);
      const tdBp = el("td");
      if (firstOfM) tdBp.appendChild(_sigBadge(r.between_p, r.between_q, r.between_method));
      tr.appendChild(tdBp);
      const tdDp = el("td");
      if (firstOfM) tdDp.appendChild(_sigBadge(r.delta_between_p, r.delta_between_q, r.delta_between_method));
      tr.appendChild(tdDp);
      const methods = [r.change_method, firstOfM ? r.between_method : ""].filter(Boolean).join(" / ");
      tr.appendChild(el("td", { className: "dim", textContent: methods || "–" }));
      tr.addEventListener("click", () => selectExplorerMeasure(r.measure_id));
      tbody.appendChild(tr);
    }
  }

  // Sync chart builder controls
  const mOpts = d.measures.map((m) => ({ value: m.id, label: m.unit ? `${m.label} (${m.unit})` : m.label }));
  if (!exp.measureId || !mMap[exp.measureId]) exp.measureId = d.measures[0].id;
  fillSelect($("selChartMeasure"), mOpts);
  $("selChartMeasure").value = exp.measureId;
  if (!exp.measureXId || !mMap[exp.measureXId]) exp.measureXId = (d.measures[1] || d.measures[0]).id;
  fillSelect($("selChartMeasureX"), mOpts);
  $("selChartMeasureX").value = exp.measureXId;

  const allSess = (d.sessions || []).map((s) => s.name);
  exp.selSessions = new Set([...exp.selSessions].filter((s) => allSess.includes(s)));
  if (!exp.selSessions.size) allSess.forEach((s) => exp.selSessions.add(s));
  const sessBox = $("chartSessions");
  sessBox.innerHTML = "";
  for (const s of allSess) {
    const lbl = el("label", { className: "qc-pill" });
    const chk = el("input", { type: "checkbox", checked: exp.selSessions.has(s) });
    chk.addEventListener("change", () => {
      if (chk.checked) exp.selSessions.add(s);
      else if (exp.selSessions.size > 1) exp.selSessions.delete(s);
      else { chk.checked = true; return; }
      renderCustomChart(false);
    });
    lbl.append(chk, document.createTextNode(s));
    sessBox.appendChild(lbl);
  }

  const allGrps = d.groups || [];
  exp.selGroups = new Set([...exp.selGroups].filter((g) => allGrps.includes(g)));
  if (!exp.selGroups.size) allGrps.forEach((g) => exp.selGroups.add(g));
  const grpBox = $("chartGroups");
  grpBox.innerHTML = "";
  for (const g of allGrps) {
    const lbl = el("label", { className: "qc-pill" });
    const chk = el("input", { type: "checkbox", checked: exp.selGroups.has(g) });
    chk.addEventListener("change", () => {
      if (chk.checked) exp.selGroups.add(g);
      else if (exp.selGroups.size > 1) exp.selGroups.delete(g);
      else { chk.checked = true; return; }
      renderCustomChart(false);
    });
    lbl.append(chk, document.createTextNode(g));
    grpBox.appendChild(lbl);
  }

  renderCustomChart(false);
}

function selectExplorerMeasure(mid) {
  exp.measureId = mid;
  if ($("selChartMeasure")) $("selChartMeasure").value = mid;
  renderStatExplorer();
  if ($("secChartBuilder")) $("secChartBuilder").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function _buildChartSvg(forExport = false) {
  const d = exp.data;
  if (!d || !d.measures || !d.measures.length) return { svg: "", note: "" };
  const m = d.measures.find((x) => x.id === ($("selChartMeasure").value || exp.measureId)) || d.measures[0];
  const mx = d.measures.find((x) => x.id === $("selChartMeasureX").value) || d.measures[0];
  const ctype = $("selChartType").value || "box";
  const errMode = $("selChartErr").value || "mean_sem";
  const showPts = Boolean($("chkChartPoints") && $("chkChartPoints").checked);
  const showSig = Boolean($("chkChartSig") && $("chkChartSig").checked);
  if ($("fldChartMeasureX")) $("fldChartMeasureX").classList.toggle("hidden", ctype !== "scatter");

  const sessList = (d.sessions || []).map((s) => s.name).filter((s) => exp.selSessions.has(s));
  const grpList = (d.groups || []).filter((g) => exp.selGroups.has(g));
  const gColor = (g) => CHART_COLORS[(d.groups.indexOf(g) >= 0 ? d.groups.indexOf(g) : 0) % CHART_COLORS.length];

  const W = 760, H = 440;
  const pad = { l: 74, r: 28, t: 54, b: 68 };
  const pw = W - pad.l - pad.r;
  const ph = H - pad.t - pad.b;

  const bg = forExport ? "#ffffff" : cssVar("--surface", "#18181b");
  const fg = forExport ? "#111827" : cssVar("--text", "#f4f4f5");
  const dim = forExport ? "#4b5563" : cssVar("--text-dim", "#a1a1aa");
  const gridCol = forExport ? "#e5e7eb" : cssVar("--line", "#2c2c31");
  const yLabel = forExport ? (m.label_en || m.label) : m.label;
  const unitTxt = m.unit ? ` (${m.unit})` : "";
  const customTitle = ($("inpChartTitle") && $("inpChartTitle").value.trim()) || "";
  const baseLbl = d.baseline, compLbl = d.compare;

  // Gather values to determine Y scale
  const ys = [];
  if (ctype === "delta") {
    for (const a of m.animals) {
      if (grpList.includes(a.group) && a.delta !== null) ys.push(a.delta);
    }
    ys.push(0);
  } else if (ctype === "before_after") {
    for (const a of m.animals) {
      if (!grpList.includes(a.group)) continue;
      if (a.values[baseLbl] !== null) ys.push(a.values[baseLbl]);
      if (a.values[compLbl] !== null) ys.push(a.values[compLbl]);
    }
  } else if (ctype === "scatter") {
    for (const a of m.animals) {
      if (!grpList.includes(a.group)) continue;
      const vy = a.values[compLbl];
      const ax = mx.animals.find((x) => x.id === a.id);
      const vx = ax ? ax.values[compLbl] : null;
      if (vy !== null && vx !== null) ys.push(vy);
    }
  } else {
    const activeS = (ctype === "line") ? sessList : (sessList.length ? sessList : [compLbl]);
    for (const s of activeS) {
      for (const g of grpList) {
        const st = (m.summary[g] || {})[s] || {};
        if (!st.n) continue;
        const center = errMode === "median_iqr" ? st.median : st.mean;
        const err = errMode === "median_iqr" ? (st.iqr || 0) * 0.5 : (errMode === "mean_sd" ? (st.sd || 0) : (st.sem || 0));
        if (Number.isFinite(center)) { ys.push(center + err, center - err); }
        if (st.min !== null) ys.push(st.min);
        if (st.max !== null) ys.push(st.max);
      }
    }
    if (ctype === "bar") ys.push(0);
  }

  let yMin = ys.length ? Math.min(...ys) : 0;
  let yMax = ys.length ? Math.max(...ys) : 1;
  const yPad = (yMax - yMin) * (showSig ? 0.18 : 0.1) || 1;
  if (ctype === "bar" && yMin >= 0) yMin = 0; else yMin -= yPad * 0.35;
  yMax += yPad;
  const yScale = _niceTicks(yMin, yMax, 5);
  const toY = (v) => pad.t + ph - ((v - yScale.min) / Math.max(1e-9, yScale.max - yScale.min)) * ph;

  const out = [];
  out.push(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="font-family: 'IBM Plex Sans', system-ui, sans-serif;">`);
  out.push(`<rect x="0" y="0" width="${W}" height="${H}" fill="${bg}"/>`);

  let defaultTitle = `${yLabel}${unitTxt}`;
  if (ctype === "delta") defaultTitle = `${yLabel}${unitTxt} — Δ (${baseLbl} → ${compLbl})`;
  else if (ctype === "before_after") defaultTitle = `${yLabel}${unitTxt} — ${baseLbl} vs ${compLbl}`;
  else if (ctype === "scatter") defaultTitle = `${forExport ? (mx.label_en || mx.label) : mx.label} vs ${yLabel} (${compLbl})`;
  out.push(`<text x="${pad.l}" y="28" fill="${fg}" font-size="15" font-weight="600">${_escSvg(customTitle || defaultTitle)}</text>`);

  // Horizontal gridlines & Y ticks
  for (const tv of yScale.ticks) {
    const yy = toY(tv);
    if (yy < pad.t - 2 || yy > pad.t + ph + 2) continue;
    out.push(`<line x1="${pad.l}" y1="${yy.toFixed(1)}" x2="${W - pad.r}" y2="${yy.toFixed(1)}" stroke="${gridCol}" stroke-width="1"/>`);
    out.push(`<text x="${pad.l - 8}" y="${(yy + 4).toFixed(1)}" fill="${dim}" font-size="11" text-anchor="end">${_escSvg(String(Number(tv.toFixed(3))))}</text>`);
  }
  out.push(`<line x1="${pad.l}" y1="${pad.t}" x2="${pad.l}" y2="${pad.t + ph}" stroke="${dim}" stroke-width="1.2"/>`);
  out.push(`<line x1="${pad.l}" y1="${pad.t + ph}" x2="${W - pad.r}" y2="${pad.t + ph}" stroke="${dim}" stroke-width="1.2"/>`);
  out.push(`<text x="18" y="${pad.t + ph / 2}" fill="${dim}" font-size="12" text-anchor="middle" transform="rotate(-90 18 ${pad.t + ph / 2})">${_escSvg(yLabel + unitTxt)}</text>`);

  // Legend (top right)
  let lx = W - pad.r;
  for (let gi = grpList.length - 1; gi >= 0; gi--) {
    const g = grpList[gi];
    const lblW = g.length * 7 + 22;
    lx -= lblW;
    out.push(`<rect x="${lx}" y="18" width="10" height="10" rx="2" fill="${gColor(g)}"/>`);
    out.push(`<text x="${lx + 14}" y="27" fill="${fg}" font-size="11">${_escSvg(g)}</text>`);
  }

  let note = "";
  const drawBracket = (x1, x2, yB, txt) => {
    out.push(`<path d="M ${x1.toFixed(1)} ${(yB + 6).toFixed(1)} V ${yB.toFixed(1)} H ${x2.toFixed(1)} V ${(yB + 6).toFixed(1)}" fill="none" stroke="${fg}" stroke-width="1.1"/>`);
    out.push(`<text x="${((x1 + x2) / 2).toFixed(1)}" y="${(yB - 4).toFixed(1)}" fill="${fg}" font-size="11" font-weight="600" text-anchor="middle">${_escSvg(txt)}</text>`);
  };

  if (ctype === "box" || ctype === "bar") {
    const activeS = sessList.length ? sessList : [compLbl];
    const slotW = pw / Math.max(1, activeS.length);
    const subW = Math.min(72, (slotW * 0.78) / Math.max(1, grpList.length));
    activeS.forEach((sn, si) => {
      const cxSlot = pad.l + (si + 0.5) * slotW;
      out.push(`<text x="${cxSlot.toFixed(1)}" y="${H - 36}" fill="${fg}" font-size="12" text-anchor="middle">${_escSvg(sn)}</text>`);
      const xCenters = [];
      let topMost = pad.t + ph;
      grpList.forEach((g, gi) => {
        const cx = cxSlot + (gi - (grpList.length - 1) / 2) * (subW + 6);
        xCenters.push(cx);
        const st = (m.summary[g] || {})[sn] || {};
        if (!st.n) return;
        const col = gColor(g);
        if (ctype === "box") {
          const yQ1 = toY(st.q1), yQ3 = toY(st.q3), yMed = toY(st.median), yWlo = toY(st.whisker_lo), yWhi = toY(st.whisker_hi);
          topMost = Math.min(topMost, yWhi);
          const bw = Math.max(16, subW * 0.65);
          out.push(`<line x1="${cx.toFixed(1)}" y1="${yWhi.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yWlo.toFixed(1)}" stroke="${col}" stroke-width="1.4"/>`);
          out.push(`<line x1="${(cx - bw * 0.3).toFixed(1)}" y1="${yWhi.toFixed(1)}" x2="${(cx + bw * 0.3).toFixed(1)}" y2="${yWhi.toFixed(1)}" stroke="${col}" stroke-width="1.4"/>`);
          out.push(`<line x1="${(cx - bw * 0.3).toFixed(1)}" y1="${yWlo.toFixed(1)}" x2="${(cx + bw * 0.3).toFixed(1)}" y2="${yWlo.toFixed(1)}" stroke="${col}" stroke-width="1.4"/>`);
          const topY = Math.min(yQ1, yQ3), boxH = Math.max(2, Math.abs(yQ1 - yQ3));
          out.push(`<rect x="${(cx - bw / 2).toFixed(1)}" y="${topY.toFixed(1)}" width="${bw.toFixed(1)}" height="${boxH.toFixed(1)}" rx="2" fill="${col}" fill-opacity="0.25" stroke="${col}" stroke-width="1.6"/>`);
          out.push(`<line x1="${(cx - bw / 2).toFixed(1)}" y1="${yMed.toFixed(1)}" x2="${(cx + bw / 2).toFixed(1)}" y2="${yMed.toFixed(1)}" stroke="${fg}" stroke-width="2.2"/>`);
        } else {
          const val = errMode === "median_iqr" ? st.median : st.mean;
          const err = errMode === "median_iqr" ? (st.iqr || 0) * 0.5 : (errMode === "mean_sd" ? (st.sd || 0) : (st.sem || 0));
          const y0 = toY(0), yV = toY(val), yHi = toY(val + err), yLo = toY(val - err);
          topMost = Math.min(topMost, yHi, yV);
          const bw = Math.max(16, subW * 0.72);
          out.push(`<rect x="${(cx - bw / 2).toFixed(1)}" y="${Math.min(y0, yV).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.5, Math.abs(y0 - yV)).toFixed(1)}" rx="3" fill="${col}" fill-opacity="0.72"/>`);
          if (err > 0) {
            out.push(`<line x1="${cx.toFixed(1)}" y1="${yHi.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yLo.toFixed(1)}" stroke="${fg}" stroke-width="1.3"/>`);
            out.push(`<line x1="${(cx - 5).toFixed(1)}" y1="${yHi.toFixed(1)}" x2="${(cx + 5).toFixed(1)}" y2="${yHi.toFixed(1)}" stroke="${fg}" stroke-width="1.3"/>`);
            out.push(`<line x1="${(cx - 5).toFixed(1)}" y1="${yLo.toFixed(1)}" x2="${(cx + 5).toFixed(1)}" y2="${yLo.toFixed(1)}" stroke="${fg}" stroke-width="1.3"/>`);
          }
        }
        if (showPts) {
          for (const a of m.animals) {
            if (a.group !== g || a.values[sn] === null) continue;
            const px = cx + _hashJitter(a.id) * Math.min(10, subW * 0.24);
            const py = toY(a.values[sn]);
            topMost = Math.min(topMost, py);
            out.push(`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3.4" fill="${col}" stroke="${bg}" stroke-width="0.9"><title>${_escSvg(a.id)}: ${_escSvg(String(a.values[sn]))}</title></circle>`);
          }
        }
      });
      const bt = (m.between_tests || {})[sn];
      if (showSig && bt && xCenters.length >= 2) {
        const yB = Math.max(pad.t + 12, topMost - 16);
        const pTxt = `p=${bt.p_value < 0.001 ? "<0.001" : bt.p_value.toFixed(3)} ${bt.sig}`;
        drawBracket(xCenters[0], xCenters[xCenters.length - 1], yB, pTxt);
        note += `${sn}: ${bt.method} ${pTxt} · `;
      }
    });
  } else if (ctype === "line") {
    const activeS = sessList.length ? sessList : [compLbl];
    const xAt = (si) => activeS.length === 1 ? pad.l + pw * 0.5 : pad.l + (si + 0.4) * (pw / (activeS.length - 0.2));
    activeS.forEach((sn, si) => {
      out.push(`<text x="${xAt(si).toFixed(1)}" y="${H - 36}" fill="${fg}" font-size="12" text-anchor="middle">${_escSvg(sn)}</text>`);
    });
    grpList.forEach((g) => {
      const col = gColor(g);
      if (showPts) {
        for (const a of m.animals) {
          if (a.group !== g) continue;
          const pts = activeS.map((sn, si) => a.values[sn] !== null ? `${xAt(si).toFixed(1)},${toY(a.values[sn]).toFixed(1)}` : null).filter(Boolean);
          if (pts.length >= 2) out.push(`<polyline points="${pts.join(" ")}" fill="none" stroke="${col}" stroke-opacity="0.22" stroke-width="1.1"/>`);
        }
      }
      const linePts = [];
      activeS.forEach((sn, si) => {
        const st = (m.summary[g] || {})[sn] || {};
        if (!st.n) return;
        const val = errMode === "median_iqr" ? st.median : st.mean;
        const err = errMode === "median_iqr" ? (st.iqr || 0) * 0.5 : (errMode === "mean_sd" ? (st.sd || 0) : (st.sem || 0));
        const x = xAt(si), y = toY(val);
        linePts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
        if (err > 0) {
          out.push(`<line x1="${x.toFixed(1)}" y1="${toY(val + err).toFixed(1)}" x2="${x.toFixed(1)}" y2="${toY(val - err).toFixed(1)}" stroke="${col}" stroke-width="1.3"/>`);
        }
        out.push(`<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.2" fill="${col}" stroke="${bg}" stroke-width="1.2"/>`);
      });
      if (linePts.length >= 2) out.push(`<polyline points="${linePts.join(" ")}" fill="none" stroke="${col}" stroke-width="2.4"/>`);
    });
    if (showSig) {
      activeS.forEach((sn, si) => {
        const bt = (m.between_tests || {})[sn];
        if (!bt) return;
        const pTxt = bt.sig !== "ns" ? bt.sig : `p=${bt.p_value.toFixed(2)}`;
        out.push(`<text x="${xAt(si).toFixed(1)}" y="${pad.t + 14}" fill="${fg}" font-size="11" font-weight="600" text-anchor="middle">${_escSvg(pTxt)}</text>`);
        note += `${sn}: ${bt.method} p=${bt.p_value.toFixed(4)} (${bt.sig}) · `;
      });
    }
  } else if (ctype === "before_after") {
    const slotW = pw / Math.max(1, grpList.length);
    grpList.forEach((g, gi) => {
      const col = gColor(g);
      const xL = pad.l + (gi + 0.25) * slotW;
      const xR = pad.l + (gi + 0.75) * slotW;
      out.push(`<text x="${((xL + xR) / 2).toFixed(1)}" y="${H - 22}" fill="${fg}" font-size="12" font-weight="600" text-anchor="middle">${_escSvg(g)}</text>`);
      out.push(`<text x="${xL.toFixed(1)}" y="${H - 40}" fill="${dim}" font-size="10" text-anchor="middle">${_escSvg(baseLbl)}</text>`);
      out.push(`<text x="${xR.toFixed(1)}" y="${H - 40}" fill="${dim}" font-size="10" text-anchor="middle">${_escSvg(compLbl)}</text>`);
      for (const a of m.animals) {
        if (a.group !== g || a.values[baseLbl] === null || a.values[compLbl] === null) continue;
        const y1 = toY(a.values[baseLbl]), y2 = toY(a.values[compLbl]);
        out.push(`<line x1="${xL.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${xR.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-opacity="0.42" stroke-width="1.3"/>`);
        if (showPts) {
          out.push(`<circle cx="${xL.toFixed(1)}" cy="${y1.toFixed(1)}" r="3.2" fill="${col}"><title>${_escSvg(a.id)}: ${a.values[baseLbl]} → ${a.values[compLbl]}</title></circle>`);
          out.push(`<circle cx="${xR.toFixed(1)}" cy="${y2.toFixed(1)}" r="3.2" fill="${col}"/>`);
        }
      }
      const s0 = (m.summary[g] || {})[baseLbl] || {}, s1 = (m.summary[g] || {})[compLbl] || {};
      if (s0.n && s1.n) {
        const ym0 = toY(errMode === "median_iqr" ? s0.median : s0.mean);
        const ym1 = toY(errMode === "median_iqr" ? s1.median : s1.mean);
        out.push(`<line x1="${xL.toFixed(1)}" y1="${ym0.toFixed(1)}" x2="${xR.toFixed(1)}" y2="${ym1.toFixed(1)}" stroke="${fg}" stroke-width="2.6"/>`);
        out.push(`<circle cx="${xL.toFixed(1)}" cy="${ym0.toFixed(1)}" r="4.8" fill="${col}" stroke="${fg}" stroke-width="1.5"/>`);
        out.push(`<circle cx="${xR.toFixed(1)}" cy="${ym1.toFixed(1)}" r="4.8" fill="${col}" stroke="${fg}" stroke-width="1.5"/>`);
      }
      const ct = (m.change_tests || {})[g];
      if (showSig && ct) {
        const pTxt = `${ct.p_value < 0.001 ? "p<0.001" : `p=${ct.p_value.toFixed(3)}`} ${ct.sig}`;
        out.push(`<text x="${((xL + xR) / 2).toFixed(1)}" y="${pad.t + 14}" fill="${fg}" font-size="11" font-weight="600" text-anchor="middle">${_escSvg(pTxt)}</text>`);
        note += `${g}: ${ct.method} ${pTxt} · `;
      }
    });
  } else if (ctype === "delta") {
    const yZero = toY(0);
    out.push(`<line x1="${pad.l}" y1="${yZero.toFixed(1)}" x2="${W - pad.r}" y2="${yZero.toFixed(1)}" stroke="${dim}" stroke-dasharray="4 3" stroke-width="1.2"/>`);
    const slotW = pw / Math.max(1, grpList.length);
    const xCenters = [];
    let topMost = pad.t + ph;
    grpList.forEach((g, gi) => {
      const cx = pad.l + (gi + 0.5) * slotW;
      xCenters.push(cx);
      out.push(`<text x="${cx.toFixed(1)}" y="${H - 36}" fill="${fg}" font-size="12" text-anchor="middle">${_escSvg(g)}</text>`);
      const ds = (m.delta_summary || {})[g] || {};
      if (!ds.n) return;
      const col = gColor(g);
      const val = errMode === "median_iqr" ? ds.median : ds.mean;
      const err = errMode === "median_iqr" ? (ds.iqr || 0) * 0.5 : (errMode === "mean_sd" ? (ds.sd || 0) : (ds.sem || 0));
      const yV = toY(val), yHi = toY(val + err), yLo = toY(val - err);
      topMost = Math.min(topMost, yHi, yV);
      const bw = Math.min(64, slotW * 0.45);
      out.push(`<rect x="${(cx - bw / 2).toFixed(1)}" y="${Math.min(yZero, yV).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.5, Math.abs(yZero - yV)).toFixed(1)}" rx="3" fill="${col}" fill-opacity="0.72"/>`);
      if (err > 0) {
        out.push(`<line x1="${cx.toFixed(1)}" y1="${yHi.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yLo.toFixed(1)}" stroke="${fg}" stroke-width="1.3"/>`);
      }
      if (showPts) {
        for (const a of m.animals) {
          if (a.group !== g || a.delta === null) continue;
          const px = cx + _hashJitter(a.id) * Math.min(12, bw * 0.35);
          const py = toY(a.delta);
          topMost = Math.min(topMost, py);
          out.push(`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3.4" fill="${col}" stroke="${bg}" stroke-width="0.9"><title>${_escSvg(a.id)}: Δ=${a.delta}</title></circle>`);
        }
      }
    });
    const dbt = m.delta_between_test;
    if (showSig && dbt && xCenters.length >= 2) {
      const yB = Math.max(pad.t + 12, topMost - 16);
      const pTxt = `Δ ${dbt.p_value < 0.001 ? "p<0.001" : `p=${dbt.p_value.toFixed(3)}`} ${dbt.sig}`;
      drawBracket(xCenters[0], xCenters[xCenters.length - 1], yB, pTxt);
      note = `Between-group Δ: ${dbt.method} ${pTxt}`;
    }
  } else if (ctype === "scatter") {
    const pts = [];
    for (const a of m.animals) {
      if (!grpList.includes(a.group)) continue;
      const vy = a.values[compLbl];
      const ax = mx.animals.find((z) => z.id === a.id);
      const vx = ax ? ax.values[compLbl] : null;
      if (vy !== null && vx !== null) pts.push({ id: a.id, g: a.group, x: vx, y: vy });
    }
    const xs = pts.map((p) => p.x);
    const xPad = ((xs.length ? Math.max(...xs) - Math.min(...xs) : 1) * 0.1) || 1;
    const xScale = _niceTicks((xs.length ? Math.min(...xs) : 0) - xPad, (xs.length ? Math.max(...xs) : 1) + xPad, 5);
    const toX = (v) => pad.l + ((v - xScale.min) / Math.max(1e-9, xScale.max - xScale.min)) * pw;
    for (const tv of xScale.ticks) {
      const xx = toX(tv);
      if (xx < pad.l - 2 || xx > W - pad.r + 2) continue;
      out.push(`<line x1="${xx.toFixed(1)}" y1="${pad.t}" x2="${xx.toFixed(1)}" y2="${pad.t + ph}" stroke="${gridCol}" stroke-width="1"/>`);
      out.push(`<text x="${xx.toFixed(1)}" y="${H - 36}" fill="${dim}" font-size="11" text-anchor="middle">${_escSvg(String(Number(tv.toFixed(3))))}</text>`);
    }
    const xLbl = (forExport ? (mx.label_en || mx.label) : mx.label) + (mx.unit ? ` (${mx.unit})` : "");
    out.push(`<text x="${pad.l + pw / 2}" y="${H - 14}" fill="${dim}" font-size="12" text-anchor="middle">${_escSvg(xLbl)}</text>`);
    for (const p of pts) {
      out.push(`<circle cx="${toX(p.x).toFixed(1)}" cy="${toY(p.y).toFixed(1)}" r="4.5" fill="${gColor(p.g)}" stroke="${bg}" stroke-width="1"><title>${_escSvg(p.id)} (${_escSvg(p.g)}): ${p.x}, ${p.y}</title></circle>`);
    }
    if (pts.length >= 3) {
      const mx0 = pts.reduce((s, p) => s + p.x, 0) / pts.length;
      const my0 = pts.reduce((s, p) => s + p.y, 0) / pts.length;
      let sxx = 0, syy = 0, sxy = 0;
      for (const p of pts) {
        sxx += (p.x - mx0) ** 2;
        syy += (p.y - my0) ** 2;
        sxy += (p.x - mx0) * (p.y - my0);
      }
      if (sxx > 1e-12 && syy > 1e-12) {
        const slope = sxy / sxx;
        const intercept = my0 - slope * mx0;
        const r = sxy / Math.sqrt(sxx * syy);
        const pv = _studentTPValue(r, pts.length);
        out.push(`<line x1="${toX(xScale.min).toFixed(1)}" y1="${toY(slope * xScale.min + intercept).toFixed(1)}" x2="${toX(xScale.max).toFixed(1)}" y2="${toY(slope * xScale.max + intercept).toFixed(1)}" stroke="${fg}" stroke-width="1.6" stroke-dasharray="5 3"/>`);
        const rTxt = `Pearson r = ${r.toFixed(3)}, p = ${pv < 0.001 ? "<0.001" : pv.toFixed(3)} (n=${pts.length})`;
        if (showSig) out.push(`<text x="${pad.l + 8}" y="${pad.t + 16}" fill="${fg}" font-size="11" font-weight="600">${_escSvg(rTxt)}</text>`);
        note = rTxt;
      }
    }
  }

  out.push("</svg>");
  return { svg: out.join(""), note: note.replace(/ · $/, "") };
}

function renderCustomChart() {
  const host = $("chartSvgHost");
  if (!host) return;
  const { svg, note } = _buildChartSvg(false);
  host.innerHTML = svg;
  if ($("chartStatNote")) $("chartStatNote").textContent = note;
}

function downloadChartSvg() {
  const { svg } = _buildChartSvg(true);
  if (!svg) return;
  const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `mousekinetics_chart_${$("selChartType").value}.svg` });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

function downloadChartPng() {
  const { svg } = _buildChartSvg(true);
  if (!svg) return;
  const img = new Image();
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
  img.onload = () => {
    const cv = document.createElement("canvas");
    cv.width = 760 * 3;
    cv.height = 440 * 3;
    const ctx = cv.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, cv.width, cv.height);
    ctx.drawImage(img, 0, 0, cv.width, cv.height);
    URL.revokeObjectURL(url);
    cv.toBlob((b) => {
      if (!b) return;
      const a = el("a", { href: URL.createObjectURL(b), download: `mousekinetics_chart_${$("selChartType").value}.png` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    }, "image/png");
  };
  img.src = url;
}

async function loadStatQualityCheck() {
  const list = $("lstStatQC");
  const sum = $("statQCSummary");
  if (!list || !sum) return;
  try {
    const d = await (await api("/api/stats/quality-check")).json();
    renderStatQualityCheck(d);
  } catch (err) {
    sum.innerHTML = "";
    list.innerHTML = "";
    list.appendChild(el("p", { className: "status error", textContent: err.message }));
  }
}

function renderStatQualityCheck(d) {
  const sum = $("statQCSummary");
  const list = $("lstStatQC");
  sum.innerHTML = "";
  const counts = d.counts || {};
  if ($("secStatQC")) $("secStatQC").open = Boolean(counts.error || counts.warn);
  if (d.ok) {
    sum.appendChild(el("span", { className: "qc-pill", textContent: "✓ Minden rendben — indítható a statisztika" }));
    sum.lastChild.dataset.sev = "ok";
  } else {
    if (counts.error) {
      const p = el("span", { className: "qc-pill", textContent: `✕ ${counts.error} hiba` });
      p.dataset.sev = "error";
      sum.appendChild(p);
    }
    if (counts.warn) {
      const p = el("span", { className: "qc-pill", textContent: `⚠ ${counts.warn} figyelmeztetés` });
      p.dataset.sev = "warn";
      sum.appendChild(p);
    }
    if (counts.ok) {
      const p = el("span", { className: "qc-pill", textContent: `✓ ${counts.ok} rendben` });
      p.dataset.sev = "ok";
      sum.appendChild(p);
    }
  }
  const icons = { ok: "✓", warn: "⚠", error: "✕" };
  list.innerHTML = "";
  for (const c of d.checks || []) {
    const item = el("div", { className: "qc-item" });
    item.dataset.sev = c.severity;
    const row = el("div", { className: "qc-row" });
    const main = el("div", { className: "qc-main" });
    main.append(
      el("span", { className: "qc-dot", textContent: icons[c.severity] || "•" }),
      el("span", { className: "qc-title", textContent: c.title }),
      el("span", { className: "qc-msg", textContent: c.summary }),
    );
    row.appendChild(main);
    if (c.severity !== "ok" && c.goto) {
      const go = el("button", { type: "button", className: "btn btn-quiet", textContent: "Ugrás →" });
      go.addEventListener("click", () => showPage(c.goto));
      row.appendChild(go);
    }
    item.appendChild(row);
    if (c.items && c.items.length) {
      const det = el("details", { className: "qc-details" });
      const total = c.items.length + (c.more || 0);
      det.appendChild(el("summary", { textContent: `Részletek (${total})` }));
      const chips = el("div", { className: "qc-chips" });
      for (const txt of c.items) chips.appendChild(el("span", { className: "qc-chip", textContent: txt }));
      if (c.more) chips.appendChild(el("span", { className: "qc-chip", textContent: `+${c.more} további…` }));
      det.appendChild(chips);
      item.appendChild(det);
    }
    list.appendChild(item);
  }
}

function statSettings() {
  const sessions = [...document.querySelectorAll("#tblStatData tbody input:checked")].map((c) => c.dataset.key);
  const comparisons = [...document.querySelectorAll("#tblStatComps tbody tr")]
    .filter((tr) => tr.querySelector("input").checked)
    .map((tr) => ({ factor: tr.dataset.col, type: tr.querySelector("select").value }));
  return { sessions, comparisons, color: $("selStatColor").value, facet: $("selStatFacet").value, use_review: $("chkStatReview").checked,
    covariate: $("selStatCov").value };
}

const saveStatSettings = debounce(async () => {
  try {
    await api("/api/stats/settings", { method: "PUT", body: JSON.stringify(statSettings()) });
  } catch (err) {
    setStatus("stStat", err.message, "error");
  }
}, 400);

function renderStats() {
  const d = sx.data;
  const s = d.settings;
  $("statMissing").classList.toggle("hidden", !d.missing.length);
  $("statMissingText").textContent = `A statisztikához hiányzik néhány Python-csomag (${d.missing.join(", ")}). Az Elemzés lépésben egy kattintással telepíthetők.`;
  const life = d.life_events || [];
  $("statLife").classList.toggle("hidden", !life.length);
  $("statLife").textContent = life.length
    ? "Nem végig volt a kísérletben: " + life.map((e) => `${e.animal} – ${e.status || "később került be"}${e.joined ? `, bekerült ${e.joined}` : ""}`).join("; ")
      + ". Az addigi (illetve a bekerülés utáni) adataik szerepelnek, a többi alkalomnál nincs adatuk."
    : "";
  // data per session
  const body = $("tblStatData").tBodies[0];
  body.innerHTML = "";
  let open = 0;
  for (const r of d.overview) {
    const tr = el("tr");
    const td = el("td", { className: "col-check" });
    const chk = el("input", { type: "checkbox", checked: s.sessions.includes(r.session) });
    chk.dataset.key = r.session;
    chk.setAttribute("aria-label", `${r.name} bevonása`);
    chk.addEventListener("change", saveStatSettings);
    td.appendChild(chk);
    tr.appendChild(td);
    tr.appendChild(el("td", { textContent: r.name }));
    tr.appendChild(el("td", { textContent: String(r.letra) }));
    tr.appendChild(el("td", { textContent: String(r.hotpad) }));
    const tdo = el("td", { textContent: String(r.open_events) });
    if (r.open_events) tdo.className = "state-unknown";
    tr.appendChild(tdo);
    body.appendChild(tr);
    if (s.sessions.includes(r.session)) open += r.open_events;
  }
  $("statDataLead").textContent = open
    ? `A bevont alkalmakban még ${open} esemény nincs átnézve: ezek a program döntése szerint számítanak. Csak a bejelölt alkalmak kerülnek a számításba.`
    : "Csak a bejelölt mérési alkalmak kerülnek a számításba, a projektben megadott sorrendben.";
  // comparisons
  const cb = $("tblStatComps").tBodies[0];
  cb.innerHTML = "";
  const usable = d.columns.filter((c) => c.n_values >= 2);
  for (const c of usable) {
    const cmp = s.comparisons.find((x) => x.factor === c.name);
    const tr = el("tr");
    tr.dataset.col = c.name;
    const td = el("td", { className: "col-check" });
    const chk = el("input", { type: "checkbox", checked: Boolean(cmp) });
    chk.setAttribute("aria-label", `Összehasonlítás ${c.name} szerint`);
    chk.addEventListener("change", saveStatSettings);
    td.appendChild(chk);
    tr.appendChild(td);
    tr.appendChild(el("td", { textContent: c.name }));
    tr.appendChild(el("td", { className: "dim", textContent: c.values.slice(0, 6).join(", ") + (c.n_values > 6 ? ` … (${c.n_values})` : "") }));
    const tdt = el("td");
    const sel = el("select");
    sel.setAttribute("aria-label", `${c.name} típusa`);
    for (const [v, l] of [["categorical", "Csoportok"], ["numeric", "Szám (trend)"]]) sel.appendChild(el("option", { value: v, textContent: l }));
    sel.value = cmp ? cmp.type : (c.numeric ? "numeric" : "categorical");
    if (!c.numeric) sel.querySelector('option[value="numeric"]').disabled = true;
    sel.addEventListener("change", saveStatSettings);
    tdt.appendChild(sel);
    tr.appendChild(tdt);
    cb.appendChild(tr);
  }
  $("statNoCols").classList.toggle("hidden", usable.length > 0);
  $("tblStatComps").closest(".table-wrap").classList.toggle("hidden", !usable.length);
  const opts = [{ value: "", label: "Nincs" }, ...usable.map((c) => ({ value: c.name, label: c.name }))];
  fillSelect($("selStatColor"), opts);
  fillSelect($("selStatFacet"), opts);
  $("selStatColor").value = s.color || "";
  $("selStatFacet").value = s.facet || "";
  $("chkStatReview").checked = s.use_review !== false;
  fillSelect($("selStatCov"), [{ value: "", label: "Nincs" }, ...(d.quantities || []).map((q) => ({ value: q.key, label: q.unit ? `${q.name} (${q.unit})` : q.name }))]);
  $("selStatCov").value = s.covariate || "";
  renderStatRunner(d.runner);
  renderStatResults(d.results);
}

function renderStatRunner(r) {
  const running = r.state === "fut";
  $("btnStatRun").disabled = running || Boolean(sx.data && sx.data.missing.length);
  $("btnStatRun").textContent = running ? "Számítás…" : "Statisztika futtatása";
  $("statLog").classList.toggle("hidden", !r.log.length);
  $("statLogText").textContent = r.log.join("\n");
  if (r.state === "hiba") $("statLog").open = true;
  if (running) setStatus("stStat", `Számítás… ${r.elapsed_s ? fmtElapsed(r.elapsed_s) : ""}`);
  else if (r.state === "hiba") setStatus("stStat", r.message, "error");
  else if (r.state === "kész") setStatus("stStat", "Kész. Az eredmények lent.", "ok");
}

function renderStatResults(res) {
  $("secStatResults").classList.toggle("hidden", !res || !res.ready);
  if (!res || !res.ready) return;
  const sm = res.summary || {};
  const box = $("statSummary");
  box.innerHTML = "";
  for (const [n, t] of [[sm.tests ?? res.tests.length, "teszt"], [sm.significant_q05 ?? 0, "szignifikáns (q < 0,05)"], [sm.nominal_p05 ?? 0, "csak korrekció nélkül"],
    [sm.runs ?? 0, "létrafutás"], [sm.hotpad ?? 0, "hotpad-mérés"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  box.appendChild(el("span", { textContent: `számítva: ${res.updated}` }));
  $("lnkStatReport").classList.toggle("hidden", !res.report);
  if (res.report) $("lnkStatReport").href = `/api/stats/file?name=${encodeURIComponent(res.report)}`;
  sx.folder = res.folder;
  const body = $("tblStatTests").tBodies[0];
  body.innerHTML = "";
  for (const t of res.tests) {
    const tr = el("tr");
    const q = Number(t.q);
    const p = Number(t.p);
    if (t.q !== "" && q < 0.05) tr.className = "sig";
    else if (t.p !== "" && p < 0.05) tr.className = "nominal";
    for (const v of [t.teszt, t.osszehasonlitas, t.mutato, t.n_allat, t.modszer]) tr.appendChild(el("td", { textContent: v }));
    tr.appendChild(el("td", { className: "mono", textContent: fmtP(t.p) }));
    tr.appendChild(el("td", { className: "mono", textContent: fmtP(t.q) }));
    body.appendChild(tr);
  }
  const grid = $("statFigs");
  grid.innerHTML = "";
  for (const f of res.figures) {
    const stem = f.replace(/\.png$/, "");
    const label = FIG_LABELS[stem] || stem.replace(/^letra_/, "Létra: ").replace(/^kovarians_/, "Kovariáns: ").replace(/_/g, " ");
    const fig = el("figure");
    const a = el("a", { href: `/api/stats/file?name=${encodeURIComponent(`abrak/${f}`)}`, target: "_blank", rel: "noopener" });
    a.appendChild(el("img", { src: `/api/stats/file?name=${encodeURIComponent(`abrak/${f}`)}&t=${encodeURIComponent(res.updated)}`, alt: label, loading: "lazy" }));
    fig.append(a, el("figcaption", { textContent: label }));
    grid.appendChild(fig);
  }
}

async function pollStats() {
  clearTimeout(sx.timer);
  try {
    const r = await (await api("/api/stats/status")).json();
    renderStatRunner(r.runner);
    if (r.results) renderStatResults(r.results);
    if (r.runner.state === "fut") sx.timer = setTimeout(pollStats, 1000);
  } catch (_) {
    sx.timer = setTimeout(pollStats, 2000);
  }
}

function bindStats() {
  for (const id of ["selStatColor", "selStatFacet", "chkStatReview", "selStatCov"]) $(id).addEventListener("change", saveStatSettings);
  if ($("chkStatReview")) $("chkStatReview").addEventListener("change", () => { loadRungProfile(); loadStatExplorer(); });
  if ($("selRungMetric")) $("selRungMetric").addEventListener("change", () => sx.rungProfile && renderRungProfile(sx.rungProfile));
  if ($("btnRungRefresh")) $("btnRungRefresh").addEventListener("click", loadRungProfile);
  for (const id of ["selExpGroupCol", "selExpBase", "selExpComp", "selExpStatTest"]) {
    if ($(id)) $(id).addEventListener("change", loadStatExplorer);
  }
  if ($("selExpView")) $("selExpView").addEventListener("change", renderStatExplorer);
  if ($("btnExpRefresh")) $("btnExpRefresh").addEventListener("click", loadStatExplorer);
  for (const id of ["selChartMeasure", "selChartMeasureX", "selChartType", "selChartErr", "inpChartTitle", "chkChartPoints", "chkChartSig"]) {
    if ($(id)) $(id).addEventListener("change", () => {
      if (id === "selChartMeasure") exp.measureId = $("selChartMeasure").value;
      if (id === "selChartMeasureX") exp.measureXId = $("selChartMeasureX").value;
      renderCustomChart();
    });
  }
  if ($("btnChartSvg")) $("btnChartSvg").addEventListener("click", downloadChartSvg);
  if ($("btnChartPng")) $("btnChartPng").addEventListener("click", downloadChartPng);
  if ($("btnStatQC")) $("btnStatQC").addEventListener("click", loadStatQualityCheck);
  $("btnStatRun").addEventListener("click", async () => {
    try {
      const r = await (await api("/api/stats/run", { method: "POST", body: JSON.stringify(statSettings()) })).json();
      renderStatRunner(r.runner);
      pollStats();
    } catch (err) {
      setStatus("stStat", err.message, "error");
    }
  });
  $("btnStatFolder").addEventListener("click", () => sx.folder && openFolder(sx.folder, "stStat"));
}

/* ---------------------------------------------------------------- journal */
const jr = { q: [], animals: [], dates: [], day: null, pending: {} };
const fmtNumHu = (v) => (v === null || v === undefined || v === "" ? "" : String(v).replace(".", ","));
const todayIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

async function loadJournal() {
  try {
    const r = await (await api("/api/journal")).json();
    Object.assign(jr, { q: r.quantities, animals: r.animals, dates: r.dates });
    if (!$("inpJrDate").value) $("inpJrDate").value = todayIso();
    renderJrDates();
    renderJrQuantities();
    fillSelect($("selJrSeries"), jr.q.map((q) => ({ value: q.key, label: q.unit ? `${q.name} (${q.unit})` : q.name })));
    await loadJrDay();
    loadJrSeries();
  } catch (err) {
    setStatus("stJrDay", err.message, "error");
  }
}

function renderJrDates() {
  fillSelect($("selJrDates"), [{ value: "", label: jr.dates.length ? "Válassz…" : "Még nincs" }, ...jr.dates.map((d) => ({ value: d, label: d }))]);
}

async function loadJrDay() {
  const d = $("inpJrDate").value;
  if (!d) return;
  jr.day = await (await api(`/api/journal/day?date=${encodeURIComponent(d)}`)).json();
  renderJrDay();
}

function jrFlags(q, v, prev) {
  const out = [];
  if (v === null || Number.isNaN(v)) return out;
  if (q.min !== null && q.min !== undefined && v < q.min) out.push("a normál tartomány alatt");
  if (q.max !== null && q.max !== undefined && v > q.max) out.push("a normál tartomány fölött");
  if (prev && q.change_pct && Math.abs(v - prev) / Math.abs(prev) * 100 > q.change_pct) {
    const pct = ((v - prev) / Math.abs(prev)) * 100;
    out.push(`${pct > 0 ? "+" : ""}${pct.toFixed(0)}% az előzőhöz képest`);
  }
  return out;
}

const parseHu = (s) => {
  const t = String(s).trim().replace(",", ".").replace(/\s/g, "");
  return t === "" ? null : Number(t);
};

function renderJrDay() {
  const head = $("tblJrDay").tHead;
  const body = $("tblJrDay").tBodies[0];
  head.innerHTML = "";
  body.innerHTML = "";
  const hr = el("tr");
  hr.append(el("th", { scope: "col", textContent: "Állat" }), el("th", { scope: "col", textContent: "Csoport" }));
  for (const q of jr.q) hr.appendChild(el("th", { scope: "col", textContent: q.unit ? `${q.name} (${q.unit})` : q.name }));
  head.appendChild(hr);
  $("jrNoAnimals").classList.toggle("hidden", jr.animals.length > 0);
  for (const a of jr.animals) {
    const tr = el("tr");
    const gone = (jr.day.inactive || {})[a.id];
    tr.classList.toggle("inactive", Boolean(gone));
    tr.append(el("td", { className: "mono", textContent: a.id }),
      el("td", { className: "dim", textContent: gone ? `${a.group || "–"} · ${gone}` : a.group || "–" }));
    for (const q of jr.q) {
      const td = el("td");
      const v = jr.day.values[a.id] ? jr.day.values[a.id][q.key] : undefined;
      const prev = jr.day.previous[a.id] ? jr.day.previous[a.id][q.key] : undefined;
      const inp = el("input", { type: "text", inputMode: "decimal", value: fmtNumHu(v) });
      inp.setAttribute("aria-label", `${a.id}, ${q.name}`);
      inp.dataset.animal = a.id;
      inp.dataset.q = q.key;
      const note = el("span", { className: "prev", textContent: prev ? `előző: ${fmtNumHu(prev.value)} (${prev.date.slice(5)})` : "" });
      const mark = () => {
        const val = parseHu(inp.value);
        const fl = Number.isNaN(val) ? ["nem szám"] : jrFlags(q, val, prev ? prev.value : null);
        td.classList.toggle("flag", fl.length > 0);
        inp.title = fl.join(", ");
        note.textContent = fl.length ? fl.join(", ") : prev ? `előző: ${fmtNumHu(prev.value)} (${prev.date.slice(5)})` : "";
      };
      inp.addEventListener("input", () => {
        mark();
        (jr.pending[a.id] ||= {})[q.key] = inp.value.trim();
        saveJrDay();
      });
      inp.addEventListener("keydown", onJrKey);
      inp.addEventListener("focus", () => inp.select());
      mark();
      if (gone && v === undefined) inp.disabled = true; // not in the experiment that day
      td.append(inp, note);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
}

function onJrKey(e) {
  const inp = e.target;
  const tr = inp.closest("tr");
  const rows = [...tr.parentElement.rows];
  const r = rows.indexOf(tr);
  const cells = [...tr.querySelectorAll("input")];
  const c = cells.indexOf(inp);
  const at = (ri, ci) => (rows[ri] ? rows[ri].querySelectorAll("input")[ci] : null);
  let t = null;
  if (e.key === "Enter" || e.key === "ArrowDown") t = at(r + (e.key === "Enter" && e.shiftKey ? -1 : 1), c);
  else if (e.key === "ArrowUp") t = at(r - 1, c);
  else if (e.key === "ArrowLeft" && inp.selectionStart === 0 && inp.selectionEnd === 0) t = cells[c - 1];
  else if (e.key === "ArrowRight" && inp.selectionEnd === inp.value.length) t = cells[c + 1];
  else return;
  e.preventDefault();
  if (t) t.focus();
}

const saveJrDay = debounce(async () => {
  const values = jr.pending;
  jr.pending = {};
  if (!Object.keys(values).length) return;
  const recorder = $("inpJrRecorder").value.trim();
  try { localStorage.setItem("mks-recorder", recorder); } catch (_) { /* storage unavailable */ }
  try {
    const d = await (await api("/api/journal/day", { method: "PUT", body: JSON.stringify({ date: $("inpJrDate").value, values, recorder }) })).json();
    jr.day.values = d.values;
    if (!jr.dates.includes(d.date)) {
      jr.dates = [d.date, ...jr.dates].sort().reverse();
      renderJrDates();
    }
    setStatus("stJrDay", `Mentve ${new Date().toLocaleTimeString("hu-HU", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`, "ok");
    loadJrSeries();
  } catch (err) {
    for (const [a, cells] of Object.entries(values)) Object.assign((jr.pending[a] ||= {}), cells);
    setStatus("stJrDay", err.message, "error");
  }
}, 600);

function renderJrQuantities() {
  const body = $("tblJrQ").tBodies[0];
  body.innerHTML = "";
  for (const q of jr.q) addJrQRow(q);
}

function addJrQRow(q = { key: "", name: "", unit: "", min: null, max: null, change_pct: null }) {
  const body = $("tblJrQ").tBodies[0];
  const tr = el("tr");
  tr.dataset.key = q.key || "";
  for (const [f, v, label] of [["name", q.name, "Név"], ["unit", q.unit, "Mértékegység"], ["min", fmtNumHu(q.min), "Normál alsó"],
    ["max", fmtNumHu(q.max), "Normál felső"], ["change_pct", fmtNumHu(q.change_pct), "Jelzés változásnál"]]) {
    const td = el("td");
    const inp = el("input", { type: "text", value: v ?? "" });
    inp.dataset.f = f;
    inp.setAttribute("aria-label", label);
    td.appendChild(inp);
    tr.appendChild(td);
  }
  const tdd = el("td", { className: "col-del" });
  const del = el("button", { type: "button", className: "icon-btn", textContent: "×" });
  del.setAttribute("aria-label", "Mennyiség törlése");
  del.addEventListener("click", () => tr.remove());
  tdd.appendChild(del);
  tr.appendChild(tdd);
  body.appendChild(tr);
  return tr;
}

async function loadJrSeries() {
  const key = $("selJrSeries").value;
  if (!key) return;
  try {
    renderJrChart(await (await api(`/api/journal/series?q=${encodeURIComponent(key)}`)).json());
  } catch (_) { /* nothing yet */ }
}

// Thin line per animal, thick line per group mean (by date).
function renderJrChart(d) {
  const box = $("jrChart");
  const ids = Object.keys(d.series);
  if (!ids.length) {
    box.innerHTML = "";
    box.appendChild(el("p", { className: "empty", textContent: "Ehhez a mennyiséghez még nincs mérés." }));
    return;
  }
  const dates = [...new Set(ids.flatMap((a) => d.series[a].map((p) => p[0])))].sort();
  const vals = ids.flatMap((a) => d.series[a].map((p) => p[1]));
  let lo = Math.min(...vals);
  let hi = Math.max(...vals);
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08;
  lo -= pad; hi += pad;
  const W = 900, H = 320, L = 56, R = 16, T = 12, B = 40;
  const x = (dd) => L + (dates.length === 1 ? (W - L - R) / 2 : (dates.indexOf(dd) / (dates.length - 1)) * (W - L - R));
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const groups = [...new Set(ids.map((a) => d.groups[a] || "–"))].sort();
  const pal = ["#4C9F9A", "#D98B3A", "#7A8BD6", "#C2577A", "#8FA84B", "#9C7BB5"];
  const col = (g) => pal[groups.indexOf(g) % pal.length];
  let svg = "";
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4;
    svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="var(--text-dim)">${v.toFixed(1)}</text>`;
  }
  const step = Math.max(1, Math.ceil(dates.length / 8));
  dates.forEach((dd, i) => {
    if (i % step === 0) svg += `<text x="${x(dd)}" y="${H - 14}" text-anchor="middle" font-size="11" fill="var(--text-dim)">${dd.slice(5)}</text>`;
  });
  for (const a of ids) {
    const pts = d.series[a].map((p) => `${x(p[0])},${y(p[1])}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="${col(d.groups[a] || "–")}" stroke-opacity="0.35" stroke-width="1.2"><title>${a}</title></polyline>`;
  }
  for (const g of groups) {
    const mean = dates.map((dd) => {
      const v = ids.filter((a) => (d.groups[a] || "–") === g).map((a) => (d.series[a].find((p) => p[0] === dd) || [])[1]).filter((v) => v !== undefined);
      return v.length ? [dd, v.reduce((s, z) => s + z, 0) / v.length] : null;
    }).filter(Boolean);
    svg += `<polyline points="${mean.map((p) => `${x(p[0])},${y(p[1])}`).join(" ")}" fill="none" stroke="${col(g)}" stroke-width="3"/>`;
    for (const p of mean) svg += `<circle cx="${x(p[0])}" cy="${y(p[1])}" r="3.5" fill="${col(g)}"><title>${g}: ${p[1].toFixed(2)}</title></circle>`;
  }
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${d.quantity.name} idősora">${svg}</svg>`;
  const leg = el("div", { className: "legend" });
  for (const g of groups) {
    const sp = el("span", { textContent: `${g} (csoportátlag)` });
    const sw = el("i");
    sw.style.background = col(g);
    sp.prepend(sw);
    leg.appendChild(sp);
  }
  box.appendChild(leg);
}

function bindJournal() {
  try { $("inpJrRecorder").value = localStorage.getItem("mks-recorder") || ""; } catch (_) { /* storage unavailable */ }
  $("inpJrDate").addEventListener("change", () => {
    jr.pending = {};
    loadJrDay();
  });
  $("btnJrToday").addEventListener("click", () => {
    $("inpJrDate").value = todayIso();
    loadJrDay();
  });
  $("selJrDates").addEventListener("change", () => {
    if (!$("selJrDates").value) return;
    $("inpJrDate").value = $("selJrDates").value;
    loadJrDay();
  });
  $("selJrSeries").addEventListener("change", loadJrSeries);
  $("btnJrAddQ").addEventListener("click", () => addJrQRow().querySelector("input").focus());
  $("btnJrSaveQ").addEventListener("click", async () => {
    const quantities = [...$("tblJrQ").tBodies[0].rows].map((tr) => {
      const g = (f) => tr.querySelector(`[data-f="${f}"]`).value.trim();
      const n = (f) => (g(f) === "" ? null : parseHu(g(f)));
      return { key: tr.dataset.key, name: g("name"), unit: g("unit"), min: n("min"), max: n("max"), change_pct: n("change_pct") };
    }).filter((q) => q.name);
    if (quantities.some((q) => [q.min, q.max, q.change_pct].some((v) => v !== null && Number.isNaN(v)))) {
      setStatus("stJrQ", "A tartomány és a százalék csak szám lehet.", "error");
      return;
    }
    try {
      const r = await (await api("/api/journal/quantities", { method: "PUT", body: JSON.stringify({ quantities }) })).json();
      jr.q = r.quantities;
      renderJrQuantities();
      fillSelect($("selJrSeries"), jr.q.map((q) => ({ value: q.key, label: q.unit ? `${q.name} (${q.unit})` : q.name })));
      renderJrDay();
      loadJrSeries();
      setStatus("stJrQ", "Mentve.", "ok");
    } catch (err) {
      setStatus("stJrQ", err.message, "error");
    }
  });
}

/* ---------------------------------------------------------------- audit log */
const au = { events: [], lang: window.MKS_LANG === "hu" ? "hu" : "en" }; // methods text follows the interface language at first

async function loadAudit() {
  try {
    const r = await (await api("/api/audit")).json();
    au.events = r.events;
    $("inpAuditUser").value = r.user_name;
    $("inpAuditUser").placeholder = r.default_user || "név";
    factsHtml($("auditEnv"), [["Studio", `v${r.environment.studio}`], ["Motor", `MouseAnalyzer ${r.environment.engine}`],
      ["Python", r.environment.python], ["Rendszer", r.environment.platform]]);
    const cur = $("selAuditAction").value;
    fillSelect($("selAuditAction"), [{ value: "", label: "Mind" }, ...Object.entries(r.actions).map(([k, v]) => ({ value: k, label: v }))]);
    $("selAuditAction").value = cur;
    renderAudit();
    loadMethods();
  } catch (err) {
    setStatus("stAuditUser", err.message, "error");
  }
}

function renderAudit() {
  const a = $("selAuditAction").value;
  const rows = au.events.filter((e) => !a || e.action === a);
  const body = $("tblAudit").tBodies[0];
  body.innerHTML = "";
  for (const e of rows) {
    const tr = el("tr", { tabIndex: 0 });
    for (const v of [e.time.replace("T", " "), e.label, e.who || "–", e.text, `v${e.studio}`]) tr.appendChild(el("td", { textContent: v }));
    const show = () => {
      $("auditDetail").classList.remove("hidden");
      $("auditDetail").open = true;
      $("auditDetailTitle").textContent = `Részletek: ${e.label}, ${e.time.replace("T", " ")}`;
      $("auditDetailText").textContent = JSON.stringify({ ...e.details, studio: e.studio, engine: e.engine, ki: e.who }, null, 2);
    };
    tr.addEventListener("click", show);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter") show(); });
    body.appendChild(tr);
  }
  $("auditEmpty").classList.toggle("hidden", au.events.length > 0);
  $("tblAudit").closest(".table-wrap").classList.toggle("hidden", !au.events.length);
}

async function loadMethods() {
  try {
    const r = await (await api(`/api/audit/methods?lang=${au.lang}`)).json();
    $("txtMethods").value = r.text;
  } catch (_) { /* no project */ }
}

function bindAudit() {
  $("selAuditAction").addEventListener("change", renderAudit);
  $("btnAuditUser").addEventListener("click", async () => {
    try {
      await api("/api/audit/user", { method: "PUT", body: JSON.stringify({ name: $("inpAuditUser").value }) });
      setStatus("stAuditUser", "Mentve.", "ok");
    } catch (err) {
      setStatus("stAuditUser", err.message, "error");
    }
  });
  for (const b of document.querySelectorAll("[data-lang]")) {
    b.setAttribute("aria-pressed", String(b.dataset.lang === au.lang));
    b.addEventListener("click", () => {
      au.lang = b.dataset.lang;
      for (const o of document.querySelectorAll("[data-lang]")) o.setAttribute("aria-pressed", String(o === b));
      loadMethods();
    });
  }
  $("btnCopyMethods").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("txtMethods").value);
      setStatus("stMethods", "Vágólapra másolva.", "ok");
    } catch (_) {
      $("txtMethods").select();
      setStatus("stMethods", "Jelöld ki és másold (Cmd+C / Ctrl+C).");
    }
  });
}

/* ---------------------------------------------------------------- export */
const ORIGIN_PLOT_LABELS = {
  line_err: "Idősoros vonaldiagram",
  bar_err: "Oszlopdiagram",
  box_jitter: "Boxplot / pontok",
  before_after: "Előtte–Utána",
  raw_wide: "Nyers tábla",
};
const ORIGIN_SUM_LABELS = {
  mean_sem: "Átlag ± SEM",
  mean_sd: "Átlag ± SD",
  median_iqr: "Medián ± IQR",
};
const ORIGIN_STAT_LABELS = {
  auto: "Automatikus statisztika",
  parametric: "Paraméteres próba",
  nonparametric: "Nem-paraméteres próba",
  none: "Statisztika nélkül",
};

function defaultOriginOpts() {
  return {
    plots: ["line_err"],
    summary: "mean_sem",
    stat_test: "auto",
    include_individual: true,
    include_stats_table: true,
    include_script: true,
  };
}

function loadOriginOpts() {
  const def = defaultOriginOpts();
  try {
    const raw = JSON.parse(localStorage.getItem("mks-origin-opts") || "null");
    if (!raw || typeof raw !== "object") return def;
    const plots = Array.isArray(raw.plots) ? raw.plots.filter((p) => p in ORIGIN_PLOT_LABELS) : def.plots;
    return {
      plots: plots.length ? plots : def.plots,
      summary: raw.summary in ORIGIN_SUM_LABELS ? raw.summary : def.summary,
      stat_test: raw.stat_test in ORIGIN_STAT_LABELS ? raw.stat_test : def.stat_test,
      include_individual: raw.include_individual !== false,
      include_stats_table: raw.include_stats_table !== false,
      include_script: raw.include_script !== false,
    };
  } catch (_) {
    return def;
  }
}

const ex = { timer: null, folder: null, origin: loadOriginOpts() };

function updateOriginSummary() {
  const bar = $("originConfigBar");
  const sum = $("originConfigSummary");
  if (!bar || !sum) return;
  bar.classList.toggle("hidden", !$("chkExOrigin").checked);
  const o = ex.origin || defaultOriginOpts();
  const plotTxt = o.plots.map((p) => ORIGIN_PLOT_LABELS[p] || p).join(", ");
  const parts = [plotTxt, ORIGIN_SUM_LABELS[o.summary] || o.summary, ORIGIN_STAT_LABELS[o.stat_test] || o.stat_test];
  if (o.include_script) parts.push(".ogs szkript");
  sum.textContent = parts.join(" · ");
}

function openOriginDialog(mode) {
  const dlg = $("dlgOriginExport");
  if (!dlg) return;
  const o = ex.origin || defaultOriginOpts();
  for (const c of dlg.querySelectorAll('input[name="originPlot"]')) {
    c.checked = o.plots.includes(c.value);
  }
  for (const r of dlg.querySelectorAll('input[name="originSummary"]')) {
    r.checked = r.value === o.summary;
  }
  $("selOriginStat").value = o.stat_test;
  $("chkOriginIndiv").checked = Boolean(o.include_individual);
  $("chkOriginStatsTbl").checked = Boolean(o.include_stats_table);
  $("chkOriginScript").checked = Boolean(o.include_script);
  $("btnOriginSaveOnly").classList.toggle("hidden", mode !== "config");
  setStatus("stOriginDlg", "");
  dlg.showModal();
}

function readOriginDialog() {
  const dlg = $("dlgOriginExport");
  const plots = [...dlg.querySelectorAll('input[name="originPlot"]:checked')].map((c) => c.value);
  if (!plots.length) {
    setStatus("stOriginDlg", "Válassz legalább egy grafikon-típust.", "error");
    return null;
  }
  const sumEl = dlg.querySelector('input[name="originSummary"]:checked');
  const next = {
    plots,
    summary: sumEl ? sumEl.value : "mean_sem",
    stat_test: $("selOriginStat").value || "auto",
    include_individual: $("chkOriginIndiv").checked,
    include_stats_table: $("chkOriginStatsTbl").checked,
    include_script: $("chkOriginScript").checked,
  };
  ex.origin = next;
  try { localStorage.setItem("mks-origin-opts", JSON.stringify(next)); } catch (_) { /* storage unavailable */ }
  updateOriginSummary();
  return next;
}

async function runExportWithOpts(originOpts) {
  const formats = [["chkExExcel", "excel"], ["chkExOrigin", "origin"], ["chkExFigs", "figures"]].filter(([id]) => $(id).checked).map(([, f]) => f);
  const body = {
    formats, use_review: $("chkExReview").checked, width_mm: Number($("selExWidth").value), font_pt: Number($("selExFont").value),
    figure_formats: [...document.querySelectorAll("[data-figfmt]:checked")].map((c) => c.dataset.figfmt),
  };
  if (originOpts) body.origin = originOpts;
  try {
    const r = await (await api("/api/export/run", { method: "POST", body: JSON.stringify(body) })).json();
    renderExRunner(r.runner);
    pollExport();
  } catch (err) {
    setStatus("stEx", err.message, "error");
  }
}

async function loadExport() {
  updateOriginSummary();
  try {
    const r = await (await api("/api/export")).json();
    $("exMissing").classList.toggle("hidden", !r.missing.length);
    $("exMissingText").textContent = `Az Excelhez és az ábrákhoz hiányzik néhány Python-csomag (${r.missing.join(", ")}). A telepítés egyszer kell.`;
    renderExRunner(r.runner);
    renderExFiles(r.files);
    if (r.runner.state === "fut") pollExport();
  } catch (err) {
    setStatus("stEx", err.message, "error");
  }
}

function renderExRunner(r) {
  $("btnExRun").disabled = r.state === "fut";
  $("exLog").classList.toggle("hidden", !r.log.length);
  $("exLogText").textContent = r.log.join("\n");
  if (r.state === "hiba") $("exLog").open = true;
  if (r.state === "fut") setStatus("stEx", "Készül…");
  else if (r.state === "hiba") setStatus("stEx", r.message, "error");
  else if (r.state === "kész") setStatus("stEx", "Kész. A fájlok lent.", "ok");
}

function renderExFiles(f) {
  $("secExFiles").classList.toggle("hidden", !f || !f.ready);
  if (!f || !f.ready) return;
  ex.folder = f.folder;
  const box = $("exSummary");
  box.innerHTML = "";
  for (const [n, t] of [[f.files.length, "fájl"], [f.files.filter((x) => x.name.startsWith("abrak/")).length, "ábrafájl"], [f.files.filter((x) => x.name.startsWith("origin/")).length, "OriginPro-tábla"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  box.appendChild(el("span", { textContent: `készült: ${f.updated}` }));
  const body = $("tblExFiles").tBodies[0];
  body.innerHTML = "";
  for (const x of f.files) {
    const tr = el("tr");
    const td = el("td", { className: "mono" });
    td.appendChild(el("a", { href: `/api/export/file?name=${encodeURIComponent(x.name)}`, textContent: x.name, target: "_blank", rel: "noopener" }));
    tr.append(td, el("td", { textContent: `${fmtNumHu(x.size_kb)} kB` }));
    body.appendChild(tr);
  }
}

async function pollExport() {
  clearTimeout(ex.timer);
  try {
    const r = await (await api("/api/export/status")).json();
    renderExRunner(r.runner);
    if (r.files) renderExFiles(r.files);
    if (r.runner.state === "fut") ex.timer = setTimeout(pollExport, 1000);
  } catch (_) {
    ex.timer = setTimeout(pollExport, 2000);
  }
}

function bindExport() {
  updateOriginSummary();
  $("chkExOrigin").addEventListener("change", updateOriginSummary);
  $("btnOriginOpts").addEventListener("click", () => openOriginDialog("config"));
  $("btnExRun").addEventListener("click", async () => {
    if ($("chkExOrigin").checked) {
      openOriginDialog("run");
      return;
    }
    await runExportWithOpts(null);
  });
  const dlgOrg = $("dlgOriginExport");
  if (dlgOrg) {
    $("btnOriginCancel").addEventListener("click", () => dlgOrg.close());
    dlgOrg.addEventListener("click", (e) => { if (e.target === dlgOrg) dlgOrg.close(); });
    $("btnOriginSaveOnly").addEventListener("click", () => {
      if (readOriginDialog()) dlgOrg.close();
    });
    $("btnOriginConfirm").addEventListener("click", async () => {
      const opts = readOriginDialog();
      if (!opts) return;
      dlgOrg.close();
      await runExportWithOpts(opts);
    });
  }
  $("btnExFolder").addEventListener("click", () => ex.folder && openFolder(ex.folder, "stEx"));
  $("btnExInstall").addEventListener("click", async () => {
    $("btnExInstall").disabled = true;
    try {
      await api("/api/analysis/engine/install", { method: "POST" });
      setStatus("stEx", "A csomagok települnek… (a napló az Elemzés lépésben látszik)");
      const wait = async () => {
        const r = await (await api("/api/analysis/engine")).json();
        if (r.installer.state === "fut") return setTimeout(wait, 2000);
        $("btnExInstall").disabled = false;
        setStatus("stEx", r.installer.state === "hiba" ? "A telepítés nem sikerült; a napló az Elemzés lépésben." : "A csomagok telepítve.",
          r.installer.state === "hiba" ? "error" : "ok");
        loadExport();
      };
      wait();
    } catch (err) {
      $("btnExInstall").disabled = false;
      setStatus("stEx", err.message, "error");
    }
  });
}

function bind() {
  bindBackup();
  for (const btn of document.querySelectorAll(".step, .mob-tab")) btn.addEventListener("click", () => showPage(btn.dataset.page));
  for (const btn of document.querySelectorAll("[data-goto]")) btn.addEventListener("click", () => showPage(btn.dataset.goto, { openFold: btn.dataset.openFold || "" }));
  if ($("btnMobileMenu")) $("btnMobileMenu").addEventListener("click", () => setRailOpen(!$("appRail").classList.contains("open")));
  if ($("btnCloseRail")) $("btnCloseRail").addEventListener("click", () => setRailOpen(false));
  if ($("railBackdrop")) $("railBackdrop").addEventListener("click", () => setRailOpen(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("appRail") && $("appRail").classList.contains("open")) setRailOpen(false); });

  for (const b of document.querySelectorAll("[data-browse]")) {
    b.addEventListener("click", async () => {
      try {
        const p = await browse(b.dataset.browse, b.dataset.title || "");
        if (!p) return;
        $(b.dataset.target).value = p;
        if (b.dataset.target === "inpOpenFolder") $("btnOpen").click();
      } catch (err) {
        setStatus(b.dataset.target === "inpOpenFolder" ? "stOpen" : "stSettings", err.message, "error");
      }
    });
  }

  $("btnAddMarker").addEventListener("click", () => {
    const tr = markerRow();
    $("tblMarkers").tBodies[0].appendChild(tr);
    tr.querySelector("input").focus();
  });
  $("btnSaveMarkers").addEventListener("click", async () => {
    try {
      const body = { markers: readMarkers(), marker_size_mm: Number(String($("inpMarkerSize").value).replace(",", ".")), dictionary: $("selCalDict").value };
      renderCalib(await (await api("/api/calib/setup", { method: "PUT", body: JSON.stringify(body) })).json());
      setStatus("stMarkers", "Markerek mentve.", "ok");
      refreshFrame();
    } catch (err) {
      setStatus("stMarkers", err.message, "error");
    }
  });
  $("btnLoadModel").addEventListener("click", async () => {
    try {
      const p = await browse("file", "Válaszd ki a létramodellt (ladder_model.json)", ["json"]);
      if (!p) return;
      renderCalib(await (await api("/api/calib/model", { method: "POST", body: JSON.stringify({ path: p }) })).json());
      setStatus("stMarkers", "Létramodell betöltve.", "ok");
      refreshFrame();
    } catch (err) {
      setStatus("stMarkers", err.message, "error");
    }
  });
  $("btnBrowseVideo").addEventListener("click", async () => {
    try {
      const p = await browse("file", "Válaszd ki a videót", cal.exts);
      if (!p) return;
      $("inpVideo").value = p;
      loadVideo(p);
    } catch (err) {
      setStatus("stVideo", err.message, "error");
    }
  });
  $("btnLoadVideo").addEventListener("click", () => {
    const p = $("inpVideo").value.trim();
    if (!p) {
      setStatus("stVideo", "Válassz videót.", "error");
      return;
    }
    loadVideo(p);
  });
  $("rngTime").addEventListener("input", () => {
    $("outTime").textContent = `${fmtNum(Number($("rngTime").value), 1)} s`;
    refreshFrame();
  });
  $("btnDrift").addEventListener("click", async () => {
    if (!cal.video) return;
    setStatus("stCalib", "A videó több pontján ellenőrzöm a markereket…");
    try {
      const r = await (await api("/api/calib/drift", { method: "POST", body: JSON.stringify({ path: cal.video.path, t_s: Number($("rngTime").value) }) })).json();
      setStatus("stCalib", r.message.charAt(0).toUpperCase() + r.message.slice(1) + ".", r.ok ? "ok" : "error");
    } catch (err) {
      setStatus("stCalib", err.message, "error");
    }
  });
  $("btnSaveCalib").addEventListener("click", async () => {
    if (!cal.video) return;
    setStatus("stCalib", "Mentés, a kamera ellenőrzésével…");
    try {
      const r = await (await api("/api/calib/save", { method: "POST", body: JSON.stringify({ path: cal.video.path, t_s: Number($("rngTime").value) }) })).json();
      renderCalib(r);
      const camera = r.drift ? ` ${r.drift.message.charAt(0).toUpperCase() + r.drift.message.slice(1)}.` : "";
      setStatus("stCalib", `Mentve: kalibracio/${r.file}.${camera}`, r.drift && r.drift.moved ? "error" : "ok");
    } catch (err) {
      setStatus("stCalib", err.message, "error");
    }
  });

  $("btnOpen").addEventListener("click", async () => {
    setStatus("stOpen", "Megnyitás…");
    try {
      const p = await (await api("/api/project/open", { method: "POST", body: JSON.stringify({ folder: $("inpOpenFolder").value.trim() }) })).json();
      applyProject(p);
      setStatus("stOpen", "");
      setStatus("stSettings", `Megnyitva: ${p.name}`, "ok");
    } catch (err) {
      setStatus("stOpen", err.message, "error");
    }
  });

  $("btnSwitchProject").addEventListener("click", () => {
    state.project = null;
    state.rows = [];
    $("footProject").textContent = "–";
    $("footAnimals").textContent = "–";
    if ($("mobileProjPill")) $("mobileProjPill").classList.add("hidden");
    document.querySelector('[data-state-for="projekt"]').textContent = "Nincs megnyitva";
    applyStepStates({});
    updateGates();
    updatePrepAvailability();
    setMode("create");
    fillSettings(null);
    $("inpFolder").value = "";
    setStatus("stSettings", "");
    loadHomeSummary();
    $("inpOpenFolder").focus();
  });

  $("btnHomeOpen").addEventListener("click", () => {
    showPage("projekt");
    $("inpOpenFolder").focus();
  });
  $("btnHomeCreate").addEventListener("click", () => {
    showPage("projekt");
    $("inpFolder").focus();
  });
  $("btnHomeSwitch").addEventListener("click", () => $("btnSwitchProject").click());
  $("btnDiscoverRefresh").addEventListener("click", loadSuggestedProjects);
  if ($("footUpdatePill")) $("footUpdatePill").addEventListener("click", () => showPage("beallitasok"));
  $("btnInstallUpdate").addEventListener("click", startUpdateInstall);
  if ($("btnSettingsCheckUpd")) $("btnSettingsCheckUpd").addEventListener("click", () => checkForUpdate(true));
  if ($("btnSettingsInstallUpd")) $("btnSettingsInstallUpd").addEventListener("click", startUpdateInstall);
  if ($("btnBrowsePoseLadder")) {
    $("btnBrowsePoseLadder").addEventListener("click", async () => {
      try {
        const p = await browse("file", "Válaszd ki a póz-modellt (.pt)", ["pt"]);
        if (p) $("inpPoseModelLadder").value = p;
      } catch (err) {
        setStatus("stPoseModels", err.message, "error");
      }
    });
  }
  if ($("btnBrowsePoseHotpad")) {
    $("btnBrowsePoseHotpad").addEventListener("click", async () => {
      try {
        const p = await browse("file", "Válaszd ki a hotpad póz-modellt (.pt)", ["pt"]);
        if (p) $("inpPoseModelHotpad").value = p;
      } catch (err) {
        setStatus("stPoseModels", err.message, "error");
      }
    });
  }
  if ($("btnSavePoseLadder")) $("btnSavePoseLadder").addEventListener("click", () => savePoseModel("ladder", $("inpPoseModelLadder").value.trim()));
  if ($("btnResetPoseLadder")) $("btnResetPoseLadder").addEventListener("click", () => savePoseModel("ladder", ""));
  if ($("btnSavePoseHotpad")) $("btnSavePoseHotpad").addEventListener("click", () => savePoseModel("hotpad", $("inpPoseModelHotpad").value.trim()));
  if ($("btnResetPoseHotpad")) $("btnResetPoseHotpad").addEventListener("click", () => savePoseModel("hotpad", ""));
  if ($("btnRefreshPoseModels")) $("btnRefreshPoseModels").addEventListener("click", loadPoseModels);
  if ($("secNetSettings")) {
    $("secNetSettings").addEventListener("toggle", () => {
      if ($("secNetSettings").open) loadNetworkInfo();
    });
  }
  if ($("btnCopyNetUrl")) {
    $("btnCopyNetUrl").addEventListener("click", async () => {
      const val = $("inpNetUrl").value;
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        setStatus("stNetInfo", `Másolva: ${val}`, "ok");
      } catch (_) {
        $("inpNetUrl").select();
      }
    });
  }

  $("btnAddSession").addEventListener("click", () => {
    const tr = addSession({ name: "", date: "" });
    tr.querySelector("input").focus();
  });

  $("btnSaveSettings").addEventListener("click", async () => {
    const body = readSettings();
    try {
      let p;
      if (state.mode === "create") {
        body.folder = $("inpFolder").value.trim();
        if (!body.folder) throw new Error("Add meg a mappát.");
        p = await (await api("/api/project/create", { method: "POST", body: JSON.stringify(body) })).json();
        applyProject(p);
        setStatus("stSettings", `Létrehozva: ${p.name}. Most írd be az állatokat lent.`, "ok");
        const first = $("tblAnimals").querySelector("input");
        if (first) first.focus();
      } else {
        p = await (await api("/api/project/settings", { method: "PUT", body: JSON.stringify(body) })).json();
        applyProject(p, true);
        setStatus("stSettings", "Beállítások mentve.", "ok");
      }
    } catch (err) {
      setStatus("stSettings", err.message, "error");
    }
  });

  $("btnAddCol").addEventListener("click", () => {
    const name = $("inpNewCol").value.trim().replaceAll(";", " ");
    if (!name) return;
    if (state.columns.map((c) => c.toLowerCase()).includes(name.toLowerCase())) {
      setStatus("stAnimals", `Már van ${name} oszlop.`, "error");
      return;
    }
    const at = state.columns.indexOf("Bevon");
    state.columns.splice(at < 0 ? state.columns.length : at, 0, name);
    $("inpNewCol").value = "";
    renderAnimals();
    scheduleSave();
  });
  $("btnUnknownAdd").addEventListener("click", async () => {
    const id = $("recUnknownId").textContent;
    try {
      const p = await (await api("/api/project/animals/add", { method: "POST",
        body: JSON.stringify({ id, group: $("inpUnknownGroup").value.trim() }) })).json();
      applyProject(p);
      renderRec(await (await api("/api/record/unknown/clear", { method: "POST" })).json());
      setStatus("stRecManual", `${id} felvéve az állattáblába.`, "ok");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnUnknownDismiss").addEventListener("click", async () => {
    renderRec(await (await api("/api/record/unknown/clear", { method: "POST" })).json());
  });

  $("btnPaste").addEventListener("click", async () => {
    try {
      const p = await (await api("/api/project/animals", { method: "PUT", body: JSON.stringify({ csv_text: $("txtPaste").value }) })).json();
      applyProject(p);
      $("txtPaste").value = "";
      setStatus("stAnimals", "Beillesztve és mentve.", "ok");
    } catch (err) {
      setStatus("stAnimals", err.message, "error");
    }
  });

  $("btnCards").addEventListener("click", () => {
    const only = splitList($("inpCardAnimals").value);
    downloadPdf("/api/prep/idcards.pdf", {
      test: $("selCardTest").value, session: $("selCardSession").value, animals: only.length ? only : null,
      size: $("selCardSize") ? $("selCardSize").value : "compact",
    }, "stCards", "id_kartyak.pdf");
  });
  if ($("selCardSize")) {
    $("selCardSize").addEventListener("change", () => {
      const lg = $("selCardSize").value === "large";
      $("cardCaption").textContent = lg
        ? "Így néz ki egy kártya. Egy A4-es lapra 8 fér (92×62 mm)."
        : "Így néz ki egy kártya. Egy A4-es lapra 18 fér (60×42 mm).";
    });
  }
  for (const id of ["selCardTest", "selCardSession", "inpCardAnimals"]) $(id).addEventListener("input", updateCardPreview);

  $("btnAruco").addEventListener("click", () => {
    const ids = splitList($("inpArucoIds").value).map(Number).filter((n) => Number.isInteger(n));
    downloadPdf("/api/prep/aruco.pdf", {
      preset: $("selArucoPreset").value, ids: ids.length ? ids : null,
      dictionary: $("selArucoDict").value, size_mm: Number($("inpArucoSize").value),
    }, "stAruco", "aruco.pdf");
  });
  for (const id of ["selArucoPreset", "inpArucoIds", "selArucoDict", "inpArucoSize"]) $(id).addEventListener("input", updateMarkerPreview);
  for (const id of ["selNameTest", "selNameSession", "inpNameAnimal", "inpNameTrial"]) $(id).addEventListener("input", updateFilename);
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  bind();
  bindRecording();
  bindAnalysis();
  bindReview();
  bindStats();
  bindJournal();
  bindAudit();
  bindExport();
  setMode("create");
  fillSettings(null);
  showPage("home");
  updatePrepAvailability();
  updateGates();
  pollRec(); // a camera may still be running from before a page reload
  api("/api/project").then((r) => r.json()).then((p) => applyProject(p)).catch(() => {}); // the open project survives a reload
  loadHealth(); // device detection can take a few seconds (PyTorch import); never blocks the controls
  initPwa();
  setTimeout(() => checkForUpdate(false), 1500);
});

function detectMobileInfo() {
  const ua = navigator.userAgent || "";
  const isIOS = /iPhone|iPad|iPod/i.test(ua) || (navigator.maxTouchPoints > 1 && /Macintosh/i.test(ua));
  const isAndroid = /Android/i.test(ua);
  const isCoarseSmall = Boolean(
    window.matchMedia && window.matchMedia("(pointer: coarse)").matches && window.innerWidth <= 900,
  );
  const isMobile = isIOS || isAndroid || isCoarseSmall;
  const isStandalone = Boolean(
    (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || window.navigator.standalone === true,
  );
  return { isMobile, isIOS, isAndroid, isStandalone };
}

function initPwa() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  let deferredPrompt = null;
  const DISMISS_KEY = "mks-pwa-dismissed";
  const banner = $("pwaInstallBanner");
  const desc = $("pwaBannerDesc");
  const btnBanner = $("btnPwaBannerInstall");
  const btnDismiss = $("btnPwaBannerDismiss");
  const btnSettings = $("btnPwaInstall");
  const dlg = $("dlgPwaGuide");
  const btnCloseDlg = $("btnClosePwaGuide");

  const isDismissed = () => {
    try {
      const ts = Number(localStorage.getItem(DISMISS_KEY) || "0");
      return ts > 0 && (Date.now() - ts) < 7 * 86400 * 1000;
    } catch (_) {
      return false;
    }
  };

  const renderGuide = (info) => {
    const list = $("lstPwaSteps");
    const note = $("pwaGuideNote");
    if (!list) return;
    list.innerHTML = "";
    let steps;
    let noteTxt = "";
    if (info.isIOS) {
      steps = [
        "Koppints alul a Megosztás (↑) ikonra a Safari böngészőben.",
        "Görgess lefelé, és válaszd a „Főképernyőhöz adás” opciót.",
        "Koppints a „Hozzáadás” gombra — az ikon megjelenik a főképernyőn.",
      ];
      noteTxt = "Ha iPhone-on Chrome-ból nyitottad meg, nyisd meg a címet Safariban a főképernyőhöz adáshoz.";
    } else if (info.isAndroid) {
      steps = [
        "Koppints a böngésző jobb felső sarkában a Menü (⋮) ikonra.",
        "Válaszd a „Főképernyőhöz adás” vagy „Alkalmazás telepítése” lehetőséget.",
        "Erősítsd meg a „Telepítés” / „Hozzáadás” gombbal.",
      ];
      noteTxt = "Helyi Wi-Fi (HTTP) címen a mobil böngészők a menüből engedik a főképernyőhöz adást.";
    } else {
      steps = [
        "Nyisd meg a böngésző menüjét vagy a megosztás gombot.",
        "Válaszd a „Főképernyőhöz adás” vagy „Alkalmazás telepítése” lehetőséget.",
      ];
    }
    for (const txt of steps) list.appendChild(el("li", { textContent: txt }));
    if (note) note.textContent = noteTxt;
  };

  const updateUI = () => {
    const info = detectMobileInfo();
    if (info.isStandalone) {
      if (banner) banner.classList.add("hidden");
      if (btnSettings) btnSettings.classList.add("hidden");
      if ($("stPwaHint")) $("stPwaHint").textContent = "Alkalmazásként telepítve.";
      return;
    }
    if (desc) {
      if (deferredPrompt) desc.textContent = "Telepítsd a főképernyőre teljes képernyős alkalmazásként.";
      else if (info.isIOS) desc.textContent = "Teljes képernyős app: Megosztás (↑) → Főképernyőhöz adás.";
      else desc.textContent = "Teljes képernyős app: böngésző menü (⋮) → Főképernyőhöz adás.";
    }
    const canShow = Boolean(deferredPrompt) || info.isMobile;
    if (banner) banner.classList.toggle("hidden", !canShow || isDismissed());
    if (btnSettings) btnSettings.classList.toggle("hidden", !canShow);
  };

  const triggerInstall = async () => {
    if (deferredPrompt) {
      deferredPrompt.prompt();
      await deferredPrompt.userChoice.catch(() => null);
      deferredPrompt = null;
      updateUI();
      return;
    }
    renderGuide(detectMobileInfo());
    if (dlg && dlg.showModal) dlg.showModal();
  };

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    updateUI();
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    if (banner) banner.classList.add("hidden");
    if (btnSettings) btnSettings.classList.add("hidden");
    if ($("stPwaHint")) $("stPwaHint").textContent = "Alkalmazásként telepítve.";
  });
  if (btnBanner) btnBanner.addEventListener("click", triggerInstall);
  if (btnSettings) btnSettings.addEventListener("click", triggerInstall);
  if (btnDismiss) {
    btnDismiss.addEventListener("click", () => {
      try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (_) { /* storage unavailable */ }
      if (banner) banner.classList.add("hidden");
    });
  }
  if (btnCloseDlg && dlg) btnCloseDlg.addEventListener("click", () => dlg.close());
  if (dlg) {
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) dlg.close();
    });
  }
  updateUI();
}

/* ---------------------------------------------------------------- in-app updater */
const upd = { data: null, poll: null, manual: false };

function renderUpdate(u) {
  if (!u) return;
  upd.data = u;
  const st = u.state || "idle";
  const showBanner = Boolean(u.available) || ["downloading", "installing", "restarting", "opened", "error"].includes(st);
  $("homeUpdateBanner").classList.toggle("hidden", !showBanner);

  const pill = $("footUpdatePill");
  if (u.available && u.latest_version) {
    pill.textContent = `Új: ${u.latest_version}`;
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }

  const sizeTxt = u.asset_size_mb ? ` (${u.asset_size_mb} MB)` : "";
  $("updBannerTitle").textContent = u.available
    ? `Új verzió érhető el: ${u.latest_version}${sizeTxt}`
    : (st === "error" ? "Frissítés" : (u.latest_version || "Frissítés"));

  let msg = u.message || "";
  if (st === "downloading" && u.total_mb) {
    msg = `${u.downloaded_mb} / ${u.total_mb} MB (${u.progress_pct}%)`;
  }
  $("updBannerMsg").textContent = msg;

  const notes = (u.release_notes || "").trim();
  $("updNotesWrap").classList.toggle("hidden", !notes);
  $("updNotesText").textContent = notes;

  const busy = ["downloading", "installing", "restarting"].includes(st);
  const prog = $("updProgress");
  prog.classList.toggle("hidden", !["downloading", "installing"].includes(st));
  if (st === "downloading") prog.value = u.progress_pct || 0;
  else if (st === "installing") prog.removeAttribute("value");
  else prog.value = 100;

  const btnInst = $("btnInstallUpdate");
  btnInst.classList.toggle("hidden", !u.can_auto_install && !busy);
  btnInst.disabled = busy || st === "opened";
  btnInst.textContent = st === "downloading"
    ? "Letöltés…"
    : (st === "installing" ? "Telepítés…" : (st === "restarting" ? "Újraindítás…" : "Letöltés és telepítés"));

  const lnk = $("lnkUpdateRelease");
  lnk.href = u.release_url || "#";
  lnk.classList.toggle("hidden", !u.release_url);

  const btnChk = $("btnSettingsCheckUpd");
  if (btnChk) {
    btnChk.disabled = st === "checking" || busy;
    if (upd.manual && st !== "checking") {
      upd.manual = false;
      btnChk.textContent = "Frissítés keresése";
    }
  }

  clearTimeout(upd.poll);
  if (["checking", "downloading", "installing"].includes(st)) {
    upd.poll = setTimeout(pollUpdateStatus, 500);
  }
  if ($("stSettingsUpd")) {
    const baseMsg = msg || `v${u.current_version || ""}`;
    setStatus("stSettingsUpd", baseMsg, st === "error" || st === "offline" ? "error" : (u.available ? "" : "ok"));
  }
  if ($("btnSettingsInstallUpd")) {
    $("btnSettingsInstallUpd").classList.toggle("hidden", !u.available || (!u.can_auto_install && !busy));
    $("btnSettingsInstallUpd").disabled = busy || st === "opened";
  }
  if ($("secUpdateSettings") && (u.available || ["downloading", "installing", "restarting", "error"].includes(st))) {
    $("secUpdateSettings").open = true;
  }
}

async function loadNetworkInfo() {
  try {
    const d = await (await api("/api/network/info")).json();
    const card = $("netCard");
    if (d.lan_enabled && d.lan_url) {
      setStatus("stNetInfo", `Telefon / Wi-Fi elérés bekapcsolva: ${d.lan_url}`, "ok");
      $("inpNetUrl").value = d.lan_url;
      $("imgNetQr").src = `/api/network/qr.svg?t=${Date.now()}`;
      card.classList.remove("hidden");
    } else if (d.lan_enabled) {
      setStatus("stNetInfo", "Telefon / Wi-Fi elérés bekapcsolva, de nem található helyi Wi-Fi IP-cím.");
      card.classList.add("hidden");
    } else {
      setStatus("stNetInfo", `Csak helyi gépről elérhető (${d.local_url}). Kapcsold be az asztali ablakban: TELEFON / WI-FI → BE.`);
      card.classList.add("hidden");
    }
  } catch (_) { /* ignore */ }
}

async function pollUpdateStatus() {
  try {
    renderUpdate(await (await api("/api/update/status")).json());
  } catch (_) { /* server might be restarting */ }
}

async function checkForUpdate(force = false) {
  upd.manual = force;
  const btn = $("btnSettingsCheckUpd");
  if (force && btn) {
    btn.disabled = true;
    btn.textContent = "Keresés…";
  }
  try {
    const data = await (await api(`/api/update/check?force=${force ? "true" : "false"}`, { method: "POST" })).json();
    renderUpdate(data);
  } catch (_) {
    upd.manual = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Frissítés keresése";
    }
  }
}

async function startUpdateInstall() {
  $("btnInstallUpdate").disabled = true;
  try {
    const data = await (await api("/api/update/install", { method: "POST" })).json();
    renderUpdate(data);
  } catch (err) {
    $("updBannerMsg").textContent = err.message;
    $("btnInstallUpdate").disabled = false;
  }
}
