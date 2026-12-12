/* MouseKinetics Studio UI: Shared helpers, page state and step gates.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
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
