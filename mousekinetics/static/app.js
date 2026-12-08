"use strict";

const $ = (id) => document.getElementById(id);
const state = { project: null };

function setStatus(id, text, kind) {
  const el = $(id);
  el.textContent = text || "";
  el.classList.remove("error", "ok");
  if (kind) el.classList.add(kind);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let msg = `${res.status}`;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch (_) { /* not JSON */ }
    throw new Error(msg);
  }
  return res;
}

async function downloadPdf(path, body, statusId, fallbackName) {
  setStatus(statusId, "Készül…");
  try {
    const res = await api(path, { method: "POST", body: JSON.stringify(body) });
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = cd.match(/filename="([^"]+)"/);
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

function splitList(text) {
  return text.split(",").map((s) => s.trim()).filter(Boolean);
}

function fillSelect(sel, values) {
  sel.innerHTML = "";
  for (const v of values) {
    const o = document.createElement("option");
    o.value = v;
    o.textContent = v;
    sel.appendChild(o);
  }
}

function animalsToCsv(cols, rows) {
  const lines = [cols.join(";")];
  for (const r of rows) lines.push(cols.map((c) => r[c] || "").join(";"));
  return lines.join("\n") + "\n";
}

function showProject(p) {
  state.project = p;
  $("badgeProject").textContent = `Projekt: ${p.name} (${p.round_code})`;
  $("badgeProject").classList.add("ok");
  $("badgeAnimals").textContent = `${p.animals.length} állat · ${p.included} bevonva`;
  $("txtAnimals").value = animalsToCsv(p.animal_columns, p.animals);
  $("txtAnimals").disabled = false;
  $("btnSaveAnimals").disabled = false;
  for (const id of ["selCardTest", "selNameTest"]) fillSelect($(id), p.tests);
  for (const id of ["selCardTime", "selNameTime"]) fillSelect($(id), p.timepoints);
  $("btnCards").disabled = false;
  $("btnName").disabled = false;
}

function selectTab(name) {
  for (const tab of document.querySelectorAll(".tab")) {
    const on = tab.id === `tab-${name}`;
    tab.setAttribute("aria-selected", on ? "true" : "false");
    tab.tabIndex = on ? 0 : -1;
    $(tab.getAttribute("aria-controls")).classList.toggle("hidden", !on);
  }
}

function initTabs() {
  const tabs = [...document.querySelectorAll(".tab")];
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab.id.slice(4)));
    tab.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      next.focus();
      selectTab(next.id.slice(4));
    });
  });
  selectTab("projekt");
}

function init() {
  initTabs();
  $("btnOpen").addEventListener("click", async () => {
    setStatus("stOpen", "Megnyitás…");
    try {
      const p = await (await api("/api/project/open", { method: "POST", body: JSON.stringify({ folder: $("inpOpenFolder").value.trim() }) })).json();
      showProject(p);
      setStatus("stOpen", `Megnyitva: ${p.folder}`, "ok");
    } catch (err) {
      setStatus("stOpen", err.message, "error");
    }
  });

  $("btnCreate").addEventListener("click", async () => {
    setStatus("stCreate", "Létrehozás…");
    const body = {
      folder: $("inpNewFolder").value.trim(),
      name: $("inpNewName").value.trim(),
      round_code: $("inpNewRound").value.trim(),
      tests: splitList($("inpNewTests").value),
      timepoints: splitList($("inpNewTimes").value),
    };
    try {
      const p = await (await api("/api/project/create", { method: "POST", body: JSON.stringify(body) })).json();
      showProject(p);
      setStatus("stCreate", `Létrehozva: ${p.folder}`, "ok");
    } catch (err) {
      setStatus("stCreate", err.message, "error");
    }
  });

  $("btnSaveAnimals").addEventListener("click", async () => {
    try {
      const p = await (await api("/api/project/animals", { method: "PUT", body: JSON.stringify({ csv_text: $("txtAnimals").value }) })).json();
      showProject(p);
      setStatus("stAnimals", "Mentve.", "ok");
    } catch (err) {
      setStatus("stAnimals", err.message, "error");
    }
  });

  $("btnCards").addEventListener("click", () => {
    const only = splitList($("inpCardAnimals").value);
    downloadPdf("/api/prep/idcards.pdf", {
      test: $("selCardTest").value,
      timepoint: $("selCardTime").value,
      date: $("inpCardDate").value.trim(),
      animals: only.length ? only : null,
    }, "stCards", "id_kartyak.pdf");
  });

  $("btnAruco").addEventListener("click", () => {
    const ids = splitList($("inpArucoIds").value).map(Number).filter((n) => Number.isInteger(n));
    downloadPdf("/api/prep/aruco.pdf", {
      preset: $("selArucoPreset").value,
      ids: ids.length ? ids : null,
      dictionary: $("selArucoDict").value,
      size_mm: Number($("inpArucoSize").value),
    }, "stAruco", "aruco.pdf");
  });

  $("btnName").addEventListener("click", async () => {
    try {
      const r = await (await api("/api/prep/filename", {
        method: "POST",
        body: JSON.stringify({
          test: $("selNameTest").value,
          timepoint: $("selNameTime").value,
          animal: $("inpNameAnimal").value.trim(),
          trial: Number($("inpNameTrial").value) || 1,
        }),
      })).json();
      setStatus("stName", r.filename, "ok");
    } catch (err) {
      setStatus("stName", err.message, "error");
    }
  });
}

async function loadHealth() {
  try {
    const h = await (await api("/api/health")).json();
    $("lblVersion").textContent = `v${h.version}`;
    $("badgeDevice").textContent = `Eszköz: ${h.device.label}`;
    fillSelect($("selArucoDict"), h.aruco_dictionaries);
    const preset = $("selArucoPreset");
    preset.innerHTML = "";
    for (const [key, p] of Object.entries(h.aruco_presets)) {
      const o = document.createElement("option");
      o.value = key;
      o.textContent = `${p.label} – ID ${p.ids.join(", ")}`;
      preset.appendChild(o);
    }
  } catch (err) {
    $("badgeDevice").textContent = `Hiba: ${err.message}`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  init();
  loadHealth(); // device detection can take a few seconds (PyTorch import); never blocks the buttons
});
