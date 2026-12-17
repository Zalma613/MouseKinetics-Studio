/* MouseKinetics Studio UI: Shared helpers, page state and step gates.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";


const $ = (id) => document.getElementById(id);
/** Text for HTML or SVG markup (innerHTML, template strings): names typed by the user must never become tags. */
function escHtml(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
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
/* Microanimations: only transform, opacity, filter (and the check's stroke) move; styles.css turns them all off
 * for prefers-reduced-motion. Each helper restarts its CSS animation only when what it shows really changes. */
const CHECK_SVG = '<svg class="status-check" viewBox="0 0 16 16" aria-hidden="true">'
  + '<circle cx="8" cy="8" r="7"></circle><path d="M4.8 8.3l2.1 2.1 4.3-4.6"></path></svg>';

function replayAnim(node, cls) {
  node.classList.remove(cls);
  void node.offsetWidth; // restart the animation
  node.classList.add(cls);
}

function setStatus(id, text, kind) {
  const el = $(id);
  const changed = el.dataset.msg !== (text || "") || el.dataset.kind !== (kind || "");
  el.textContent = text || "";
  el.dataset.msg = text || "";
  el.dataset.kind = kind || "";
  el.classList.remove("error", "ok", "status-in", "status-shake");
  if (kind) el.classList.add(kind);
  if (kind === "ok" && text) el.insertAdjacentHTML("afterbegin", changed ? CHECK_SVG : CHECK_SVG.replace("status-check", "status-check still"));
  if (changed && text && kind) replayAnim(el, kind === "error" ? "status-shake" : "status-in");
}

// a button/label whose text changes with the state (Futtatás → Számítás…): the new text fades in softly
function setLabel(node, text) {
  if (!node) return;
  const prev = node.dataset.label;
  node.dataset.label = text;
  // compared with the last Hungarian text, not textContent, which i18n may have translated
  if (prev === text && node.textContent) return;
  // the text sits in its own span, so only the words animate, not the button's background
  const span = el("span", { className: "label-text", textContent: text });
  node.replaceChildren(span);
  if (prev !== undefined) span.classList.add("label-swap");
}

// Lists that are re-rendered from scratch on every poll (jobs, recordings): remembers when each key first
// appeared, so a "new" highlight continues across re-renders instead of restarting. The first render marks nothing.
const FX_SEEN = new WeakMap();
function freshKeys(owner, keys, ms = 1600) {
  const now = performance.now();
  let seen = FX_SEEN.get(owner);
  const first = !seen;
  if (!seen) { seen = new Map(); FX_SEEN.set(owner, seen); }
  const fresh = new Map();
  for (const k of keys) {
    if (!seen.has(k)) seen.set(k, first ? -Infinity : now);
    const age = now - seen.get(k);
    if (age < ms) fresh.set(k, age);
  }
  return fresh;
}

// adds an effect class that continues where the previous render left it (age in ms)
function playFx(node, cls, age = 0, ageVar = "--fx-age") {
  node.classList.add(cls);
  node.style.setProperty(ageVar, `${-Math.round(age)}ms`);
}

// copy buttons: the label turns into "Kimásolva" with a check for a moment
function flashCopied(btn) {
  if (!btn) return;
  if (!btn.dataset.copyLabel) btn.dataset.copyLabel = btn.dataset.label || btn.textContent.trim();
  clearTimeout(btn._copyTimer);
  setLabel(btn, "Kimásolva");
  btn.querySelector(".label-text").insertAdjacentHTML("afterbegin", CHECK_SVG);
  btn.classList.add("is-copied");
  btn._copyTimer = setTimeout(() => {
    btn.classList.remove("is-copied");
    setLabel(btn, btn.dataset.copyLabel);
  }, 1600);
}

// an in-app replacement for window.confirm(): same look as the other dialogs, Esc or Mégse = no
function confirmDialog(message, { ok = "Folytatás", cancel = "Mégse" } = {}) {
  let dlg = $("dlgConfirm");
  if (!dlg) {
    dlg = el("dialog", { id: "dlgConfirm", className: "keys-dialog confirm-dialog" });
    dlg.setAttribute("aria-labelledby", "txtConfirm");
    dlg.innerHTML = '<p id="txtConfirm" class="confirm-text"></p><div class="actions">'
      + '<button class="btn btn-quiet" type="button" value="no"></button><button class="btn btn-primary" type="button" value="yes"></button></div>';
    document.body.appendChild(dlg);
  }
  const [no, yes] = dlg.querySelectorAll("button");
  dlg.querySelector(".confirm-text").textContent = message;
  no.textContent = cancel;
  yes.textContent = ok;
  if (!dlg.showModal) return Promise.resolve(window.confirm(message));
  return new Promise((resolve) => {
    const finish = (val) => { dlg.close(); resolve(val); };
    no.onclick = () => finish(false);
    yes.onclick = () => finish(true);
    dlg.oncancel = (e) => { e.preventDefault(); finish(false); };
    dlg.showModal();
    yes.focus();
  });
}

// toast: a short message in the corner (e.g. an analysis finished while you were on another page), optional action
function toast(text, { kind = "", action = "", onAction = null, timeout = 7000 } = {}) {
  let host = $("toastHost");
  if (!host) {
    host = el("div", { id: "toastHost", className: "toast-host" });
    host.setAttribute("role", "status");
    host.setAttribute("aria-live", "polite");
    document.body.appendChild(host);
  }
  const t = el("div", { className: `toast ${kind}` });
  if (kind === "ok") t.insertAdjacentHTML("afterbegin", CHECK_SVG);
  t.appendChild(el("span", { className: "toast-text", textContent: text }));
  const close = () => {
    if (t.classList.contains("out")) return;
    t.classList.add("out");
    setTimeout(() => t.remove(), 160);
  };
  if (action && onAction) {
    const b = el("button", { type: "button", className: "btn btn-quiet btn-xs", textContent: action });
    b.addEventListener("click", () => { onAction(); close(); });
    t.appendChild(b);
  }
  const x = el("button", { type: "button", className: "toast-x", textContent: "×" });
  x.setAttribute("aria-label", "Bezárás");
  x.addEventListener("click", close);
  t.appendChild(x);
  host.appendChild(t);
  let timer = setTimeout(close, timeout);
  t.addEventListener("mouseenter", () => clearTimeout(timer));
  t.addEventListener("mouseleave", () => { timer = setTimeout(close, 2500); });
  return close;
}

// tables that load from the server: grey placeholder rows while the first load runs, then the real rows fade in
function showSkeleton(table, rows = 4, fallbackCols = 4) {
  const body = table && table.tBodies[0];
  if (!body || body.rows.length) return;
  const cols = (table.tHead && table.tHead.rows[0] && table.tHead.rows[0].cells.length) || fallbackCols;
  const wrap = table.closest(".table-wrap");
  if (wrap) wrap.classList.remove("hidden");
  for (let r = 0; r < rows; r++) {
    const tr = el("tr", { className: "skeleton-row" });
    tr.setAttribute("aria-hidden", "true");
    for (let c = 0; c < cols; c++) {
      const td = el("td");
      const bar = el("span", { className: "skel" });
      bar.style.width = `${40 + ((r * 7 + c * 13) % 5) * 12}%`;
      td.appendChild(bar);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
  table.dataset.skeleton = "1";
}

function revealRows(table) {
  if (!table || table.dataset.skeleton !== "1") return;
  delete table.dataset.skeleton;
  const body = table.tBodies[0];
  for (const tr of body.querySelectorAll(".skeleton-row")) tr.remove();
  const wrap = table.closest(".table-wrap");
  if (wrap && !body.rows.length) wrap.classList.add("hidden");
  [...body.rows].slice(0, 14).forEach((tr, i) => {
    tr.classList.add("reveal");
    tr.style.animationDelay = `${i * 28}ms`;
  });
}

// a block (card list, summary, chart area) that loads from the server: grey bars until the real content replaces them
function showBlockSkeleton(node, lines = 3) {
  if (!node || node.childElementCount) return;
  const box = el("div", { className: "skeleton-block" });
  box.setAttribute("aria-hidden", "true");
  for (let i = 0; i < lines; i++) {
    const bar = el("span", { className: "skel" });
    bar.style.width = `${90 - ((i * 17) % 4) * 14}%`;
    box.appendChild(bar);
  }
  node.appendChild(box);
  node.setAttribute("aria-busy", "true");
}

function clearBlockSkeleton(node) {
  if (!node) return;
  for (const b of node.querySelectorAll(":scope > .skeleton-block")) b.remove();
  node.removeAttribute("aria-busy");
}

// small values (the numbers on the home page): a grey bar replaces the old figure until the answer is in
function markLoading(...nodes) {
  for (const n of nodes) if (n) n.classList.add("is-loading");
}

function unmarkLoading(...nodes) {
  for (const n of nodes) if (n) n.classList.remove("is-loading");
}

// a counter: only the digits that changed pop in, one after the other
function setCount(node, value) {
  if (!node) return;
  const next = String(value);
  const prev = node.dataset.count;
  if (prev === next) return;
  node.dataset.count = next;
  node.textContent = "";
  let k = 0;
  const off = prev === undefined ? -1 : next.length - prev.length;
  [...next].forEach((ch, i) => {
    const span = el("span", { className: "digit", textContent: ch });
    if (prev !== undefined && prev[i - off] !== ch) {
      span.classList.add("digit-pop");
      span.style.animationDelay = `${k++ * 40}ms`;
    }
    node.appendChild(span);
  });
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
/* Text order that reads digit runs as numbers (…_2 before …_10), for every table that sorts names. */
const naturalCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const naturalCompare = (a, b) => naturalCollator.compare(String(a ?? ""), String(b ?? ""));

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
  elemzes: { label: "Elemzés", ready: "Videók feldolgozása" },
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
  if (step === "elemzes" && (!state.project || state.project.quick)) return null; // one video needs no project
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
    // a running step's state text shimmers softly
    st.classList.toggle("shimmer", !why && ((step === "felvetel" && rc.status && rc.status.state === "recording")
      || (step === "elemzes" && typeof an !== "undefined" && an.jobs.some((j) => j.state === "fut" || j.state === "sorban"))));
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

/* One-click install of the analysis packages from any page that needs them (Export, Statistics). */
function bindPackageInstall(btnId, statusId, onDone) {
  const btn = $(btnId);
  if (!btn) return;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      await api("/api/analysis/engine/install", { method: "POST" });
      setStatus(statusId, "A csomagok települnek… (a napló az Elemzés lépésben látszik)");
      const wait = async () => {
        const r = await (await api("/api/analysis/engine")).json();
        if (r.installer.state === "fut") return setTimeout(wait, 2000);
        btn.disabled = false;
        const failed = r.installer.state === "hiba";
        setStatus(statusId, failed ? "A telepítés nem sikerült; a napló az Elemzés lépésben." : "A csomagok telepítve.", failed ? "error" : "ok");
        if (onDone) onDone();
      };
      wait();
    } catch (err) {
      btn.disabled = false;
      setStatus(statusId, err.message, "error");
    }
  });
}

// details: the content opens softly when a person opens it (not when a re-render recreates an open one)
document.addEventListener("click", (e) => {
  const sum = e.target.closest && e.target.closest("summary");
  const det = sum && sum.parentElement;
  if (!det || det.tagName !== "DETAILS" || det.open) return;
  requestAnimationFrame(() => {
    if (!det.open) return;
    for (const c of det.children) if (c.tagName !== "SUMMARY") replayAnim(c, "panel-in");
  });
});

/* Warning for results whose source video is unknown or a different file (the statistics and the export use them anyway). */
function showSourceIssues(boxId, textId, si) {
  const n = si ? (si.unknown || 0) + (si.other || 0) : 0;
  $(boxId).classList.toggle("hidden", n === 0);
  if (n) $(textId).textContent = `${n} eredmény forrása nem ellenőrizhető (${si.unknown} importált, ${si.other} másik videóból készült): a számítás ezeket is használja. Ellenőrizd az Elemzés lépésben.`;
}
