/* MouseKinetics Studio UI: Export page and the OriginPro configurator.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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
