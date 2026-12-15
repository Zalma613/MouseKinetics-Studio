/* MouseKinetics Studio UI: Project page: settings form, project state, animal sheet.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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
  setLabel($("btnSaveSettings"), edit ? "Beállítások mentése" : "Projekt létrehozása");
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
  const sess = p && p.sessions.length ? p.sessions : [{ name: document.documentElement.lang === "en" ? "Baseline" : "Kiindulás", date: state.today }];
  for (const s of sess) addSession(s);
}

/* ---------------------------------------------------------------- project state */
/* One video without a project: the program makes a hidden project folder and goes straight to the analysis. */
async function startQuick() {
  const p = await (await api("/api/quick/start", { method: "POST" })).json();
  applyProject(p);
  return p;
}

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
  if (typeof updateSkinChrome === "function") updateSkinChrome();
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
  updateQuickUi();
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
