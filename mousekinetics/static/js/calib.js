/* MouseKinetics Studio UI: Calibration page.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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

function markerRow(m = { id: "", x_mm: "", y_mm: "", rot: 0 }) {
  const tr = el("tr");
  for (const [key, ph] of [["id", "pl. 0"], ["x_mm", "pl. 12"], ["y_mm", "pl. -20"], ["rot", "0"]]) {
    const td = el("td");
    const inp = el("input", { type: "text", inputMode: "decimal", value: m[key] === "" || m[key] === undefined ? "" : String(m[key]), placeholder: ph });
    inp.dataset.key = key;
    inp.setAttribute("aria-label", key === "id" ? "Marker ID" : (key === "rot" ? "Elforgatás (°)" : `${key.replace("_mm", "")} (mm)`));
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
  renderLenses(data.lenses || []);
  updateGates();
}

function renderLenses(lenses) {
  const body = $("tblLens").tBodies[0];
  body.innerHTML = "";
  $("lensWrap").classList.toggle("hidden", !lenses.length);
  for (const l of lenses) {
    const tr = body.insertRow();
    tr.insertCell().textContent = `${l.width}×${l.height}`;
    tr.insertCell().textContent = String(l.frames);
    const err = tr.insertCell();
    err.textContent = `${fmtNum(l.rms_px, 2)} px`;
    err.className = l.rms_px > 1.0 ? "badge-warn" : "badge-ok";
    tr.insertCell().textContent = `${fmtNum(l.max_correction_px, 1)} px`;
    tr.insertCell().textContent = (l.created || "").replace("T", " ");
    const del = el("button", { className: "btn btn-quiet", type: "button", textContent: "Törlés" });
    del.addEventListener("click", async () => {
      try {
        const q = new URLSearchParams({ width: String(l.width), height: String(l.height) });
        renderCalib(await (await api(`/api/calib/lens?${q}`, { method: "DELETE" })).json());
        setStatus("stLens", "Lencseprofil törölve.", "ok");
      } catch (err2) {
        setStatus("stLens", err2.message, "error");
      }
    });
    tr.insertCell().appendChild(del);
  }
}

async function measureLens() {
  const p = $("inpLensVideo").value.trim();
  if (!p) {
    setStatus("stLens", "Válassz videót.", "error");
    return;
  }
  $("btnLens").disabled = true;
  setStatus("stLens", "Bemérés… (fél perc videónál kb. fél perc)");
  try {
    const data = await (await api("/api/calib/lens", { method: "POST", body: JSON.stringify({ path: p }) })).json();
    renderCalib(data);
    setStatus("stLens", "A lencseprofil elmentve.", "ok");
  } catch (err) {
    setStatus("stLens", err.message, "error");
  } finally {
    $("btnLens").disabled = false;
  }
}

function bindLens() {
  $("btnLensBoard").addEventListener("click", () => downloadPdf("/api/calib/lens/board.pdf", {}, "stLensBoard", "lencse_tabla.pdf"));
  $("btnBrowseLens").addEventListener("click", async () => {
    try {
      const p = await browse("file", "Válaszd ki a táblás videót", cal.exts);
      if (p) $("inpLensVideo").value = p;
    } catch (err) {
      setStatus("stLens", err.message, "error");
    }
  });
  $("btnLens").addEventListener("click", measureLens);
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
    const rot = v.rot === "" || v.rot === undefined ? 0 : Number(v.rot);
    if (!Number.isFinite(rot) || rot % 90 !== 0) throw new Error("Az elforgatás 0, 90, 180 vagy 270 fok lehet.");
    out.push({ id: Number(v.id), x_mm: Number(v.x_mm), y_mm: Number(v.y_mm), rot: ((rot % 360) + 360) % 360 });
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
      ["Becsült bizonytalanság a létrán", f.extrap_mm === null || f.extrap_mm === undefined ? "–" : `${fmtNum(f.extrap_mm, 1)} mm`, f.extrap_mm > 1 ? "badge-warn" : ""],
      ["Felbontás a fokoknál", f.px_per_mm === null ? "–" : `${fmtNum(f.px_per_mm, 2)} px/mm`],
      ["Átlagolt képkockák", String(f.frames_used || 1)],
      ["Lencsekorrekció", f.lens ? "bekapcsolva" : "nincs"],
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
