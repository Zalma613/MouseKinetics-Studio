/* MouseKinetics Studio UI: Preparation page, backup and native file pickers.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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
  showSkeleton($("tblBackups"), 2, 4);
  try {
    renderBackup(await (await api("/api/backup")).json());
  } catch (err) {
    setStatus("stBackup", err.message, "error");
  }
  revealRows($("tblBackups"));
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
