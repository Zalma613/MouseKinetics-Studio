"use strict";

const $ = (id) => document.getElementById(id);
const state = { project: null, columns: [], rows: [], presets: {}, dirty: false };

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
      msg = typeof j.detail === "string" ? j.detail : msg;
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

function splitList(text) {
  return text.split(",").map((s) => s.trim()).filter(Boolean);
}

function fillSelect(sel, values) {
  const keep = sel.value;
  sel.innerHTML = "";
  for (const v of values) {
    const o = document.createElement("option");
    o.value = v;
    o.textContent = v;
    sel.appendChild(o);
  }
  if (values.includes(keep)) sel.value = keep;
}

async function downloadPdf(path, body, statusId, fallbackName) {
  setStatus(statusId, "PDF készül…");
  try {
    const res = await api(path, { method: "POST", body: JSON.stringify(body) });
    const blob = await res.blob();
    const m = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    setStatus(statusId, `Letöltve: ${a.download}`, "ok");
  } catch (err) {
    setStatus(statusId, err.message, "error");
  }
}

const isIncluded = (r) => !["nem", "0", "false", "n", "no"].includes((r.Bevon || "igen").trim().toLowerCase());

/* ---------------------------------------------------------------- navigation */
function showPage(name) {
  for (const btn of document.querySelectorAll(".step")) {
    if (btn.dataset.page === name) btn.setAttribute("aria-current", "step");
    else btn.removeAttribute("aria-current");
  }
  for (const page of document.querySelectorAll(".page")) {
    page.classList.toggle("hidden", page.id !== `page-${name}`);
  }
  window.scrollTo(0, 0);
}

/* ---------------------------------------------------------------- project */
function applyProject(p) {
  state.project = p;
  state.columns = p.animal_columns.length ? [...p.animal_columns] : ["Egyed_ID", "Csoport", "Bevon"];
  if (!state.columns.includes("Bevon")) state.columns.push("Bevon");
  state.rows = p.animals.map((r) => ({ ...r }));
  state.dirty = false;

  $("footProject").textContent = `${p.name} (${p.round_code})`;
  $("footProject").title = p.folder;
  document.querySelector('[data-state-for="projekt"]').textContent = p.name;
  document.querySelector('.step[data-page="projekt"]').dataset.state = "done";

  for (const id of ["selCardTest", "selNameTest"]) fillSelect($(id), p.tests);
  for (const id of ["selCardTime", "selNameTime"]) fillSelect($(id), p.timepoints);
  $("secAnimals").classList.remove("hidden");
  renderAnimals();
  updatePrepAvailability();
  updateCardPreview();
  updateFilename();
}

function renderAnimals() {
  const tbl = $("tblAnimals");
  tbl.innerHTML = "";
  const head = tbl.createTHead().insertRow();
  for (const c of state.columns) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = c === "Egyed_ID" ? "Állat (ID)" : c;
    head.appendChild(th);
  }
  const thDel = document.createElement("th");
  thDel.scope = "col";
  thDel.innerHTML = '<span class="hidden">Törlés</span>';
  head.appendChild(thDel);

  const body = tbl.createTBody();
  state.rows.forEach((row, i) => {
    const tr = body.insertRow();
    tr.classList.toggle("excluded", !isIncluded(row));
    for (const c of state.columns) {
      const td = tr.insertCell();
      if (c === "Egyed_ID") td.className = "col-id";
      let input;
      if (c === "Bevon") {
        input = document.createElement("select");
        for (const v of ["igen", "nem"]) {
          const o = document.createElement("option");
          o.value = v;
          o.textContent = v;
          input.appendChild(o);
        }
        input.value = isIncluded(row) ? "igen" : "nem";
      } else {
        input = document.createElement("input");
        input.type = "text";
        input.value = row[c] || "";
      }
      input.setAttribute("aria-label", `${c}, ${i + 1}. sor`);
      input.addEventListener("input", () => {
        row[c] = input.value.trim();
        state.dirty = true;
        if (c === "Bevon") tr.classList.toggle("excluded", !isIncluded(row));
        renderSummary();
      });
      td.appendChild(input);
    }
    const del = tr.insertCell();
    del.className = "col-del";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "icon-btn";
    b.textContent = "×";
    b.setAttribute("aria-label", `${row.Egyed_ID || "üres"} sor törlése`);
    b.addEventListener("click", () => {
      state.rows.splice(i, 1);
      state.dirty = true;
      renderAnimals();
    });
    del.appendChild(b);
  });
  renderSummary();
}

function renderSummary() {
  const named = state.rows.filter((r) => (r.Egyed_ID || "").trim());
  const inc = named.filter(isIncluded).length;
  const groups = new Set(named.map((r) => r.Csoport).filter(Boolean));
  const el = $("animalSummary");
  el.innerHTML = "";
  const parts = [[named.length, "állat"], [inc, "bevonva"], [groups.size, "csoport"]];
  for (const [n, label] of parts) {
    const s = document.createElement("span");
    const b = document.createElement("b");
    b.textContent = String(n);
    s.append(b, ` ${label}`);
    el.appendChild(s);
  }
  if (state.dirty) {
    const s = document.createElement("span");
    s.style.color = "var(--warn)";
    s.textContent = "Nincs mentve";
    el.appendChild(s);
  }
  $("footAnimals").textContent = state.project ? `${inc} bevonva / ${named.length}` : "–";
}

function rowsToCsv() {
  const lines = [state.columns.join(";")];
  for (const r of state.rows) {
    if (!(r.Egyed_ID || "").trim()) continue;
    lines.push(state.columns.map((c) => (r[c] || "").replaceAll(";", ",")).join(";"));
  }
  return lines.join("\n") + "\n";
}

async function saveAnimals(csvText) {
  try {
    const p = await (await api("/api/project/animals", { method: "PUT", body: JSON.stringify({ csv_text: csvText }) })).json();
    applyProject(p);
    setStatus("stAnimals", "Állattábla mentve.", "ok");
    return true;
  } catch (err) {
    setStatus("stAnimals", err.message, "error");
    return false;
  }
}

/* ---------------------------------------------------------------- preparation */
function updatePrepAvailability() {
  const has = Boolean(state.project);
  $("needProject").classList.toggle("hidden", has);
  for (const id of ["btnCards", "selCardTest", "selCardTime", "inpCardDate", "inpCardAnimals",
    "selNameTest", "selNameTime", "inpNameAnimal", "inpNameTrial"]) {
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
    group: first ? (first.Csoport || "") : "",
    test: $("selCardTest").value || "",
    timepoint: $("selCardTime").value || "",
    date: $("inpCardDate").value.trim(),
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
    const fig = document.createElement("figure");
    const img = document.createElement("img");
    img.src = `/api/prep/aruco-preview.svg?marker_id=${id}&dictionary=${encodeURIComponent(dict)}`;
    img.alt = `ArUco marker ${id}`;
    const cap = document.createElement("span");
    cap.textContent = `ID ${id}`;
    fig.append(img, cap);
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
        test: $("selNameTest").value, timepoint: $("selNameTime").value, animal, trial: Number($("inpNameTrial").value) || 1,
      }),
    })).json();
    $("outName").textContent = r.filename;
    setStatus("stName", "");
  } catch (err) {
    setStatus("stName", err.message, "error");
  }
}, 200);

/* ---------------------------------------------------------------- startup */
async function loadHealth() {
  try {
    const h = await (await api("/api/health")).json();
    $("footVersion").textContent = `v${h.version}`;
    $("footDevice").textContent = h.device.label;
    $("footDevice").title = h.device.label;
    fillSelect($("selArucoDict"), h.aruco_dictionaries);
    state.presets = h.aruco_presets;
    const sel = $("selArucoPreset");
    sel.innerHTML = "";
    for (const [key, p] of Object.entries(h.aruco_presets)) {
      const o = document.createElement("option");
      o.value = key;
      o.textContent = p.label;
      sel.appendChild(o);
    }
    updateMarkerPreview();
  } catch (_) {
    $("footDevice").textContent = "nem elérhető";
  }
}

function bind() {
  for (const btn of document.querySelectorAll(".step")) btn.addEventListener("click", () => showPage(btn.dataset.page));
  for (const btn of document.querySelectorAll("[data-goto]")) btn.addEventListener("click", () => showPage(btn.dataset.goto));

  $("btnOpen").addEventListener("click", async () => {
    setStatus("stOpen", "Megnyitás…");
    try {
      const p = await (await api("/api/project/open", { method: "POST", body: JSON.stringify({ folder: $("inpOpenFolder").value.trim() }) })).json();
      applyProject(p);
      setStatus("stOpen", `Megnyitva: ${p.name}`, "ok");
    } catch (err) {
      setStatus("stOpen", err.message, "error");
    }
  });

  $("btnCreate").addEventListener("click", async () => {
    const body = {
      folder: $("inpNewFolder").value.trim(),
      name: $("inpNewName").value.trim(),
      round_code: $("inpNewRound").value.trim(),
      tests: splitList($("inpNewTests").value),
      timepoints: splitList($("inpNewTimes").value),
    };
    if (!body.folder || !body.name) {
      setStatus("stCreate", "Add meg a mappát és a nevet.", "error");
      return;
    }
    setStatus("stCreate", "Létrehozás…");
    try {
      const p = await (await api("/api/project/create", { method: "POST", body: JSON.stringify(body) })).json();
      applyProject(p);
      setStatus("stCreate", `Létrehozva: ${p.name}. Az állattáblát lent töltheted ki.`, "ok");
    } catch (err) {
      setStatus("stCreate", err.message, "error");
    }
  });

  $("btnAddRow").addEventListener("click", () => {
    state.rows.push(Object.fromEntries(state.columns.map((c) => [c, c === "Bevon" ? "igen" : ""])));
    state.dirty = true;
    renderAnimals();
    const first = $("tblAnimals").querySelector("tbody tr:last-child input");
    if (first) first.focus();
  });
  $("btnSaveAnimals").addEventListener("click", () => saveAnimals(rowsToCsv()));
  $("btnPaste").addEventListener("click", async () => {
    const text = $("txtPaste").value.replaceAll("\t", ";");
    if (await saveAnimals(text)) $("txtPaste").value = "";
  });

  $("btnCards").addEventListener("click", () => {
    const only = splitList($("inpCardAnimals").value);
    downloadPdf("/api/prep/idcards.pdf", {
      test: $("selCardTest").value, timepoint: $("selCardTime").value, date: $("inpCardDate").value.trim(),
      animals: only.length ? only : null,
    }, "stCards", "id_kartyak.pdf");
  });
  for (const id of ["selCardTest", "selCardTime", "inpCardDate", "inpCardAnimals"]) $(id).addEventListener("input", updateCardPreview);

  $("btnAruco").addEventListener("click", () => {
    const ids = splitList($("inpArucoIds").value).map(Number).filter((n) => Number.isInteger(n));
    downloadPdf("/api/prep/aruco.pdf", {
      preset: $("selArucoPreset").value, ids: ids.length ? ids : null,
      dictionary: $("selArucoDict").value, size_mm: Number($("inpArucoSize").value),
    }, "stAruco", "aruco.pdf");
  });
  for (const id of ["selArucoPreset", "inpArucoIds", "selArucoDict", "inpArucoSize"]) $(id).addEventListener("input", updateMarkerPreview);

  for (const id of ["selNameTest", "selNameTime", "inpNameAnimal", "inpNameTrial"]) $(id).addEventListener("input", updateFilename);

  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) e.preventDefault();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bind();
  showPage("projekt");
  updatePrepAvailability();
  loadHealth(); // device detection can take a few seconds (PyTorch import); never blocks the controls
});
