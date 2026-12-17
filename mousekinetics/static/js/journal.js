/* MouseKinetics Studio UI: Journal and audit log.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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
    await loadJrMigrate();
  } catch (err) {
    setStatus("stJrDay", err.message, "error");
  }
}

/* Animal-table columns that hold a Journal measure: the person says which day each belongs to, sees how many values
 * would move, and confirms; only then anything is written (and nothing existing is overwritten). */
async function loadJrMigrate() {
  let cols = [];
  try {
    cols = (await (await api("/api/journal/migrate-preview")).json()).columns || [];
  } catch (_) { /* no preview: the card stays hidden */ }
  renderJrMigrate(cols);
}

const jrSlug = (t) => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]/g, "");

/* The project's own sessions that have a date: offered for every column; a column whose name ends with a session's
 * name ("..._0nap" and "0. nap") gets that session's date suggested. The person still confirms the move. */
function jrSessionDates() {
  return ((state.project && state.project.sessions) || []).filter((x) => x.date).map((x) => ({ name: x.name, date: x.date, slug: jrSlug(x.name) }));
}

function renderJrMigrate(cols) {
  $("jrMigrate").classList.toggle("hidden", !cols.length);
  const body = $("tblJrMigrate").tBodies[0];
  body.textContent = "";
  const sessions = jrSessionDates();
  for (const c of cols) {
    const tr = el("tr");
    const date = el("input", { type: "date" });
    date.setAttribute("aria-label", `${c.column}: a mérés napja`);
    date.dataset.column = c.column;
    date.dataset.quantity = c.quantity;
    date.addEventListener("input", updateJrMigrateButton);
    const pick = el("select");
    pick.setAttribute("aria-label", `${c.column}: alkalom dátuma`);
    pick.append(el("option", { value: "", textContent: "Alkalom…" }));
    for (const x of sessions) pick.append(el("option", { value: x.date, textContent: `${x.name} · ${x.date}` }));
    pick.addEventListener("change", () => { date.value = pick.value; updateJrMigrateButton(); });
    const guess = sessions.find((x) => x.slug && jrSlug(c.column).endsWith(x.slug));
    if (guess) { pick.value = guess.date; date.value = guess.date; }
    tr.append(el("td", { className: "mono", textContent: c.column }), el("td", { textContent: c.quantity_name }),
      el("td", { textContent: String(c.filled) }));
    const td = el("td", { className: "jr-migrate-date" });
    td.append(pick, date);
    tr.appendChild(td);
    body.appendChild(tr);
  }
  updateJrMigrateButton();
}

function jrMigrateItems() {
  return [...$("tblJrMigrate").querySelectorAll("input[type=date]")].filter((i) => i.value)
    .map((i) => ({ column: i.dataset.column, quantity: i.dataset.quantity, date: i.value }));
}

function updateJrMigrateButton() {
  const n = jrMigrateItems().length;
  $("btnJrMigrate").disabled = n === 0;
  const left = $("tblJrMigrate").querySelectorAll("input[type=date]").length - n;
  setStatus("stJrMigrate", n ? `${n} oszlop kerül át a megadott napokra.${left ? ` ${left} dátum nélkül marad.` : ""}` : "Add meg legalább egy oszlop napját.", "");
}

async function runJrMigrate() {
  const items = jrMigrateItems();
  if (!items.length) return;
  if (!(await confirmDialog(`${items.length} oszlop értékei a Naplóba kerülnek, a megadott napokra. Az állattábla nem változik, és a Napló meglévő értékét nem írja felül. Folytassam?`, { ok: "Átvitel" }))) return;
  try {
    const r = await (await api("/api/journal/migrate", { method: "POST", body: JSON.stringify({ items, recorder: $("inpJrRecorder").value.trim() }) })).json();
    await loadJournal();
    setStatus("stJrMigrate", `${r.written} érték átkerült, ${r.kept} már a Naplóban volt (az maradt).`, "ok");
  } catch (err) {
    setStatus("stJrMigrate", err.message, "error");
  }
}

function renderJrDates() {
  fillSelect($("selJrDates"), [{ value: "", label: jr.dates.length ? "Válassz…" : "Még nincs" }, ...jr.dates.map((d) => ({ value: d, label: d }))]);
}

async function loadJrDay() {
  const d = $("inpJrDate").value;
  if (!d) return;
  showSkeleton($("tblJrDay"), 4, 5);
  try {
    jr.day = await (await api(`/api/journal/day?date=${encodeURIComponent(d)}`)).json();
  } finally {
    revealRows($("tblJrDay"));
  }
  renderJrDay();
  renderJrQuick();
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
  // a real date scale: the distance on the axis follows the days between the measurements, not their number
  const day = (dd) => Date.parse(`${dd}T00:00:00Z`) / 86400000;
  const d0 = day(dates[0]);
  const span = day(dates[dates.length - 1]) - d0;
  const x = (dd) => L + (!(span > 0) ? (W - L - R) / 2 : ((day(dd) - d0) / span) * (W - L - R));
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const groups = [...new Set(ids.map((a) => d.groups[a] || "–"))].sort();
  const pal = ["#4C9F9A", "#D98B3A", "#7A8BD6", "#C2577A", "#8FA84B", "#9C7BB5"];
  const col = (g) => pal[groups.indexOf(g) % pal.length];
  let svg = "";
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4;
    svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="var(--text-dim)">${v.toFixed(1)}</text>`;
  }
  let lastX = -Infinity;
  for (const dd of dates) {
    if (x(dd) - lastX < 44) continue; // labels that would overlap are left out; the points stay
    lastX = x(dd);
    svg += `<text x="${lastX}" y="${H - 14}" text-anchor="middle" font-size="11" fill="var(--text-dim)">${escHtml(dd.slice(5))}</text><line x1="${lastX}" x2="${lastX}" y1="${H - B}" y2="${H - B + 4}" stroke="var(--line-strong)"/>`;
  }
  for (const a of ids) {
    const pts = d.series[a].map((p) => `${x(p[0])},${y(p[1])}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="${col(d.groups[a] || "–")}" stroke-opacity="0.35" stroke-width="1.2"><title>${escHtml(a)}</title></polyline>`;
  }
  for (const g of groups) {
    const mean = dates.map((dd) => {
      const v = ids.filter((a) => (d.groups[a] || "–") === g).map((a) => (d.series[a].find((p) => p[0] === dd) || [])[1]).filter((v) => v !== undefined);
      return v.length ? [dd, v.reduce((s, z) => s + z, 0) / v.length] : null;
    }).filter(Boolean);
    svg += `<polyline points="${mean.map((p) => `${x(p[0])},${y(p[1])}`).join(" ")}" fill="none" stroke="${col(g)}" stroke-width="3"/>`;
    for (const p of mean) svg += `<circle cx="${x(p[0])}" cy="${y(p[1])}" r="3.5" fill="${col(g)}"><title>${escHtml(g)}: ${p[1].toFixed(2)}</title></circle>`;
  }
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escHtml(d.quantity.name)} idősora">${svg}</svg>`;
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

/* ---------------------------------------------------------------- quick entry (phone, dictation) */
// One animal at a time: a line said or typed ("13-as állat, 14,34 érték, 20 tömeg") is understood by the server
// (/api/journal/parse) and fills the form below it; nothing is saved until the person presses Mentés.
function renderJrQuick() {
  if (!jr.day) return;
  const keepAnimal = $("selJrQAnimal").value;
  fillSelect($("selJrQAnimal"), [{ value: "", label: "Válassz…" }, ...jr.animals.map((a) => {
    const gone = (jr.day.inactive || {})[a.id];
    return { value: a.id, label: `${a.id}${a.group ? ` · ${a.group}` : ""}${gone ? ` (${gone})` : ""}` };
  })]);
  $("selJrQAnimal").value = jr.animals.some((a) => a.id === keepAnimal) ? keepAnimal : "";
  const box = $("jrQValues");
  const kept = {};
  for (const i of box.querySelectorAll("input")) kept[i.dataset.q] = i.value;
  box.innerHTML = "";
  for (const q of jr.q) {
    const f = el("div", { className: "field" });
    const id = `inpJrQ_${q.key}`;
    const lab = el("label", { textContent: q.name });
    if (q.unit) lab.append(el("span", { textContent: ` (${q.unit})` }));  // separate node: the name is translated on its own
    lab.htmlFor = id;
    const inp = el("input", { type: "text", id, inputMode: "decimal", autocomplete: "off", value: kept[q.key] || "" });
    inp.dataset.q = q.key;
    const note = el("span", { className: "prev" });
    inp.addEventListener("input", updateJrQuickNotes);
    f.append(lab, inp, note);
    box.appendChild(f);
  }
  $("jrQDate").textContent = `Mérési nap: ${$("inpJrDate").value}`;
  updateJrQuickNotes();
}

function updateJrQuickNotes() {
  const animal = $("selJrQAnimal").value;
  for (const inp of $("jrQValues").querySelectorAll("input")) {
    const q = jr.q.find((x) => x.key === inp.dataset.q);
    const prev = animal && jr.day && jr.day.previous[animal] ? jr.day.previous[animal][q.key] : undefined;
    const val = parseHu(inp.value);
    const fl = Number.isNaN(val) ? ["nem szám"] : jrFlags(q, val, prev ? prev.value : null);
    const note = inp.parentElement.querySelector(".prev");
    note.textContent = fl.length ? fl.join(", ") : prev ? `előző: ${fmtNumHu(prev.value)} (${prev.date.slice(5)})` : "";
    inp.parentElement.classList.toggle("flag", fl.length > 0);
  }
}

const understandJrSay = debounce(async () => {
  const text = $("inpJrSay").value.trim();
  if (!text) { setStatus("stJrSay", ""); return; }
  try {
    const r = await (await api("/api/journal/parse", { method: "POST", body: JSON.stringify({ text }) })).json();
    if (r.animal) $("selJrQAnimal").value = r.animal;
    for (const inp of $("jrQValues").querySelectorAll("input")) {
      if (r.values[inp.dataset.q] !== undefined) inp.value = fmtNumHu(r.values[inp.dataset.q]);
    }
    updateJrQuickNotes();
    const known = $("selJrQAnimal").value !== "";
    // a second line may only add the missing value for the animal already chosen
    const problems = r.problems.filter((p) => !(known && !r.animal && p.startsWith("Melyik állat")));
    const gone = known ? (jr.day.inactive || {})[$("selJrQAnimal").value] : "";
    if (gone) problems.push(`${$("selJrQAnimal").value}: ${gone}`);
    setStatus("stJrSay", problems.length ? problems.join(" · ") : "Értettem, ellenőrizd az űrlapot.", problems.length ? "error" : "ok");
  } catch (err) {
    setStatus("stJrSay", err.message, "error");
  }
}, 500);

function clearJrQuick() {
  $("inpJrSay").value = "";
  $("selJrQAnimal").value = "";
  for (const i of $("jrQValues").querySelectorAll("input")) i.value = "";
  updateJrQuickNotes();
  setStatus("stJrSay", "");
}

async function saveJrQuick() {
  const animal = $("selJrQAnimal").value;
  const cells = {};
  for (const inp of $("jrQValues").querySelectorAll("input")) {
    const t = inp.value.trim();
    if (!t) continue;
    if (Number.isNaN(parseHu(t))) { setStatus("stJrSay", `Nem szám: ${t}`, "error"); inp.focus(); return; }
    cells[inp.dataset.q] = t;
  }
  if (!animal) { setStatus("stJrSay", "Válaszd ki az állatot.", "error"); $("selJrQAnimal").focus(); return; }
  if (!Object.keys(cells).length) { setStatus("stJrSay", "Még nincs mért érték.", "error"); return; }
  const recorder = $("inpJrRecorder").value.trim();
  try {
    const d = await (await api("/api/journal/day", { method: "PUT", body: JSON.stringify({ date: $("inpJrDate").value, values: { [animal]: cells }, recorder }) })).json();
    jr.day.values = d.values;
    if (!jr.dates.includes(d.date)) { jr.dates = [d.date, ...jr.dates].sort().reverse(); renderJrDates(); }
    const said = jr.q.filter((q) => cells[q.key] !== undefined).map((q) => `${q.name} ${fmtNumHu(parseHu(cells[q.key]))}${q.unit ? ` ${q.unit}` : ""}`).join(", ");
    $("jrQRecent").prepend(el("li", { textContent: `${animal}: ${said}` }));
    while ($("jrQRecent").children.length > 5) $("jrQRecent").lastChild.remove();
    renderJrDay();
    clearJrQuick();
    setStatus("stJrSay", `Mentve: ${animal}`, "ok");
    loadJrSeries();
    $("inpJrSay").focus();
  } catch (err) {
    setStatus("stJrSay", err.message, "error");
  }
}

function bindJournal() {
  $("btnJrMigrate").addEventListener("click", runJrMigrate);
  $("inpJrSay").addEventListener("input", understandJrSay);
  $("selJrQAnimal").addEventListener("change", updateJrQuickNotes);
  $("btnJrQSave").addEventListener("click", saveJrQuick);
  $("btnJrQClear").addEventListener("click", clearJrQuick);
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
  showSkeleton($("tblAudit"));
  try {
    const r = await (await api("/api/audit")).json();
    au.events = r.events;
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
  revealRows($("tblAudit"));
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
  $("btnAuditUser").addEventListener("click", () => openProfileDialog());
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
      flashCopied($("btnCopyMethods"));
      setStatus("stMethods", "Vágólapra másolva.", "ok");
    } catch (_) {
      $("txtMethods").select();
      setStatus("stMethods", "Jelöld ki és másold (Cmd+C / Ctrl+C).");
    }
  });
}
