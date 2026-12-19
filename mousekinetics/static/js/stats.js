/* MouseKinetics Studio UI: Statistics page, stats explorer and chart builder.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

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
  showBlockSkeleton(sum, 2);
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
  showBlockSkeleton($("statKpis"), 2);
  try {
    sx.data = await (await api("/api/stats")).json();
    renderStats();
    loadStatQualityCheck();
    loadRungProfile();
    loadStatExplorer();
    if (sx.data.runner.state === "fut") pollStats();
  } catch (err) {
    clearBlockSkeleton($("statKpis"));
    setStatus("stStat", err.message, "error");
  }
}

/* ---------------------------------------------------------------- stats explorer & interactive chart builder */
const exp = { data: null, measureId: "", measureXId: "", selSessions: new Set(), selGroups: new Set() };
const CHART_COLORS = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2", "#db2777"];

const _escSvg = escHtml; // shared helper in core.js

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

// Significance is judged on the FDR-corrected q; the raw p stays visible but secondary.
function _sigClass(p, q) {
  const qv = (q !== null && q !== undefined && q !== "" && Number.isFinite(Number(q))) ? Number(q) : null;
  const pv = (p !== null && p !== undefined && p !== "" && Number.isFinite(Number(p))) ? Number(p) : null;
  if (qv !== null && qv < 0.05) return "sig-pill sig";
  if (pv !== null && pv < 0.05) return "sig-pill trend";
  return "sig-pill";
}

function _qStars(q) {
  const qv = Number(q);
  if (q === null || q === undefined || q === "" || !Number.isFinite(qv)) return "";
  return qv < 0.001 ? "***" : qv < 0.01 ? "**" : qv < 0.05 ? "*" : "";
}

function _hasP(t) {
  return t && t.p_value !== null && t.p_value !== undefined && Number.isFinite(Number(t.p_value));
}

function _sigBadge(p, q, method, reason = "") {
  if (p === null || p === undefined || !Number.isFinite(Number(p))) {
    return el("span", { className: "dim", textContent: reason ? "kevés adat" : "–", title: reason });
  }
  const hasQ = q !== null && q !== undefined && q !== "" && Number.isFinite(Number(q));
  const star = _qStars(q);
  const main = hasQ ? `q=${fmtP(q)}${star ? " " + star : ""}` : `p=${fmtP(p)}`;
  const span = el("span", {
    className: _sigClass(p, q),
    title: `${method || ""} · p=${fmtP(p)}${hasQ ? ` · q(FDR)=${fmtP(q)}` : ""}`.trim(),
  });
  span.appendChild(document.createTextNode(main));
  if (hasQ) span.appendChild(el("small", { className: "dim", textContent: ` p=${fmtP(p)}` }));
  return span;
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

async function runMixedModel() {
  const f1 = ($("selExpGroupCol") && $("selExpGroupCol").value) || "Csoport";
  const f2 = ($("selMdlFactor2") && $("selMdlFactor2").value) || "";
  const base = ($("selExpBase") && $("selExpBase").value) || "";
  const comp = ($("selExpComp") && $("selExpComp").value) || "";
  const useRev = $("chkStatReview") ? $("chkStatReview").checked : true;
  const note = $("mdlNote");
  const tb = $("tblMixedModel").tBodies[0];
  tb.innerHTML = "";
  note.textContent = "Számolás…";
  try {
    const factors = [f1, f2].filter(Boolean).join(",");
    const r = await api(`/api/stats/model?factors=${encodeURIComponent(factors)}&use_review=${useRev ? 1 : 0}&baseline=${encodeURIComponent(base)}&compare=${encodeURIComponent(comp)}`);
    const d = await r.json();
    if (!d.ready) {
      note.textContent = d.reason === "no_statsmodels" ? "A kevert modellhez a statsmodels csomag kell (Elemzés → csomagok)." : "Nincs elég adat a modellhez.";
      return;
    }
    let sig = 0;
    for (const m of d.measures) {
      if (m.error) {
        const tr = el("tr");
        tr.append(el("td", { textContent: m.label }), el("td", { colSpan: 5, className: "dim", textContent: "nincs elég adat vagy a modell nem illeszkedett" }));
        tb.appendChild(tr);
        continue;
      }
      for (const t of m.terms) {
        const tr = el("tr");
        tr.append(el("td", { textContent: m.label }), el("td", { textContent: t.term === "time" ? "idő" : t.term.replace("time", "idő") }),
          el("td", { className: "mono", textContent: String(t.chi2) }), el("td", { className: "mono", textContent: String(t.df) }),
          el("td", { className: "mono", textContent: fmtP(t.p_value) }));
        const tdq = el("td");
        tdq.appendChild(_sigBadge(t.p_value, t.q_FDR, "Wald"));
        tr.appendChild(tdq);
        if (t.q_FDR !== null && t.q_FDR !== undefined && t.q_FDR < 0.05) sig++;
        tb.appendChild(tr);
      }
    }
    note.textContent = `Modell: ${d.formula}. Szignifikáns tag (q < 0,05): ${sig}.`;
  } catch (_) {
    note.textContent = "A modell nem futott le.";
  }
}

async function runCountModel(kind) {
  const f1 = ($("selExpGroupCol") && $("selExpGroupCol").value) || "Csoport";
  const f2 = ($("selMdlFactor2") && $("selMdlFactor2").value) || "";
  const useRev = $("chkStatReview") ? $("chkStatReview").checked : true;
  const note = $("cmNote");
  const tb = $("tblCountModel").tBodies[0];
  tb.innerHTML = "";
  note.textContent = "Számolás…";
  try {
    const factors = [f1, f2].filter(Boolean).join(",");
    const url = kind === "surv" ? "/api/stats/survival-model" : "/api/stats/count-model";
    const d = await (await api(`${url}?factors=${encodeURIComponent(factors)}&use_review=${useRev ? 1 : 0}`)).json();
    if (!d.ready) {
      note.textContent = d.reason === "no_statsmodels" ? "A modellhez a statsmodels csomag kell (Elemzés → csomagok)."
        : d.reason === "mixed_caps" ? `A hotpad-próbák eltérő pontozási plafonnal (${(d.caps || []).join(", ")} s) készültek, ezeket nem lehet összehasonlítani.`
        : "Nincs elég adat a modellhez.";
      return;
    }
    if (d.error) {
      note.textContent = d.error === "too_few_data" ? "Túl kevés adat a modellhez (legalább 4 állat kell)." : "A modell nem illeszkedett.";
      return;
    }
    for (const t of d.terms) {
      const tr = el("tr");
      tr.append(el("td", { textContent: t.term === "time" ? "idő" : t.term.replace("time", "idő") }), el("td", { className: "mono", textContent: String(t.chi2) }),
        el("td", { className: "mono", textContent: String(t.df) }), el("td", { className: "mono", textContent: fmtP(t.p_value) }));
      const tdq = el("td");
      tdq.appendChild(_sigBadge(t.p_value, t.q_FDR, "Wald"));
      tr.appendChild(tdq);
      tb.appendChild(tr);
    }
    const extra = kind === "surv"
      ? ` ${d.n_animals} állat, ${d.n_events} esemény, ${d.n_censored} cenzorált (plafon: ${d.cap_s} s); kimaradt ismételt mérés: ${d.dropped_measurements}; döntés nélküli próba kizárva: ${d.excluded_undecided}.`
      : ` ${d.n_runs} futás, ${d.n_animals} állat (${d.runs_per_animal} futás/állat); offset: ${d.exposure_note}. ${d.model_note}`;
    note.textContent = `${d.model}: ${d.formula}.${extra}`;
  } catch (_) {
    note.textContent = "A modell nem futott le.";
  }
}

async function loadStatExplorer() {
  if (!$("secStatExplorer")) return;
  const useRev = $("chkStatReview") ? $("chkStatReview").checked : true;
  const gcol = ($("selExpGroupCol") && $("selExpGroupCol").value) || "Csoport";
  const stest = ($("selExpStatTest") && $("selExpStatTest").value) || "auto";
  const base = ($("selExpBase") && $("selExpBase").value) || "";
  const comp = ($("selExpComp") && $("selExpComp").value) || "";
  const minN = ($("selExpMinN") && $("selExpMinN").value) || "3";
  const qs = `min_group_n=${encodeURIComponent(minN)}&use_review=${useRev ? 1 : 0}&group_col=${encodeURIComponent(gcol)}&stat_test=${encodeURIComponent(stest)}&baseline=${encodeURIComponent(base)}&compare=${encodeURIComponent(comp)}`;
  if ($("lnkExpCsv")) $("lnkExpCsv").href = `/api/stats/explore.csv?${qs}`;
  showSkeleton($("tblExpAll"), 4, 5);
  try {
    const d = await (await api(`/api/stats/explore?${qs}`)).json();
    exp.data = d;
    revealRows($("tblExpAll"));
    renderStatExplorer();
  } catch (err) {
    revealRows($("tblExpAll"));
    clearBlockSkeleton($("statKpis"));
    if ($("expEmpty")) {
      $("expEmpty").textContent = err.message;
      $("expEmpty").classList.remove("hidden");
    }
  }
}

function _rowChanged(r) {
  const moved = r.delta_mean !== null && r.delta_mean !== undefined && Math.abs(r.delta_mean) > 1e-9;
  return moved || _rowSignificant(r);
}

// Significant after the FDR correction (q < 0.05) in any of the three comparisons.
function _rowSignificant(r) {
  return [r.change_q, r.between_q, r.delta_between_q].some((q) => q !== null && q !== undefined && q !== "" && Number(q) < 0.05);
}

function renderStatKpis() {
  const d = exp.data;
  const box = $("statKpis");
  if (!box) return;
  box.innerHTML = "";
  if (!d || !d.ready) return;
  const nAnimals = new Set((d.measures || []).flatMap((m) => (m.animals || []).map((a) => a.id))).size;
  const changed = new Set((d.overview_rows || []).filter(_rowChanged).map((r) => r.measure_id)).size;
  const sigN = new Set((d.overview_rows || []).filter(_rowSignificant).map((r) => r.measure_id)).size;
  const total = new Set((d.overview_rows || []).map((r) => r.measure_id)).size;
  for (const [label, value] of [
    ["Csoportok", `${(d.groups || []).length} csoport · ${nAnimals} állat`],
    ["Összehasonlítás", `${d.baseline} → ${d.compare}`],
    ["Nem nulla változás", `${changed} / ${total} mutató`],
    ["Szignifikáns (q < 0,05)", `${sigN} / ${total} mutató`],
  ]) {
    const k = el("div", { className: "stat-kpi" });
    k.append(el("span", { className: "stat-kpi-l", textContent: label }), el("b", { textContent: value }));
    box.appendChild(k);
  }
  const badge = $("badgeStatSetup");
  if (badge) badge.textContent = (d.groups || []).length ? `${(d.groups || []).length} csoport` : "";
}

/* tabs: overview | chart | setup | results */
// the accent underline slides to the selected tab (one element moved with transform, not a border per tab)
function moveStatTabInk() {
  const bar = document.querySelector(".stat-tabs");
  const tab = bar && bar.querySelector('.stat-tab[aria-selected="true"]');
  if (!tab || !bar.offsetWidth) return;
  let ink = bar.querySelector(".stat-tab-ink");
  if (!ink) {
    ink = el("span", { className: "stat-tab-ink" });
    ink.setAttribute("aria-hidden", "true");
    bar.appendChild(ink);
    bar.classList.add("has-ink");
    new ResizeObserver(() => moveStatTabInk()).observe(bar);
  }
  ink.style.transform = `translateX(${tab.offsetLeft}px) scaleX(${tab.offsetWidth})`;
  if (!ink.classList.contains("ready")) requestAnimationFrame(() => ink.classList.add("ready"));
}

function showStatTab(name) {
  for (const b of document.querySelectorAll(".stat-tab")) {
    const on = b.dataset.statTab === name;
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.tabIndex = on ? 0 : -1;
  }
  for (const p of document.querySelectorAll(".stat-panel")) {
    const show = p.dataset.statPanel === name;
    const wasHidden = p.classList.contains("hidden");
    p.classList.toggle("hidden", !show);
    if (show && wasHidden) replayAnim(p, "panel-in");
  }
  moveStatTabInk();
  try { sessionStorage.setItem("mks-stat-tab", name); } catch (_) { /* private mode */ }
}

function renderStatExplorer() {
  const d = exp.data;
  if (!d) return;
  const cols = (d.group_columns || []).filter((c) => !c.numeric && c.n_values >= 1);
  if ($("selExpGroupCol")) {
    fillSelect($("selExpGroupCol"), cols.length ? cols.map((c) => ({ value: c.name, label: c.name })) : [{ value: "", label: "Mind" }]);
    if (d.group_col && cols.some((c) => c.name === d.group_col)) $("selExpGroupCol").value = d.group_col;
    if ($("selMdlFactor2")) {
      const keep = $("selMdlFactor2").value;
      fillSelect($("selMdlFactor2"), [{ value: "", label: "–" }, ...cols.map((c) => ({ value: c.name, label: c.name }))]);
      $("selMdlFactor2").value = keep;
    }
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
  renderStatKpis();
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
        if (gi === 0) tdP.appendChild(_sigBadge(bLast.p_value, bLast.q_FDR, bLast.method, bLast.reason));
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
    const allRows = d.overview_rows || [];
    const bn = $("expBaselineNote");
    if (bn) {
      bn.classList.toggle("hidden", !d.baseline_missing);
      bn.textContent = d.baseline_missing ? `Az „Előtte” alkalomhoz (${d.baseline}) még nincs elemzett adat, ezért a változás nem számolható.` : "";
    }
    const onlyChanged = !$("chkExpOnlyChanged") || $("chkExpOnlyChanged").checked;
    const changedIds = new Set(allRows.filter(_rowChanged).map((r) => r.measure_id));
    const rows = onlyChanged && changedIds.size ? allRows.filter((r) => changedIds.has(r.measure_id)) : allRows;
    const hiddenN = new Set(allRows.map((r) => r.measure_id)).size - new Set(rows.map((r) => r.measure_id)).size;
    const note = $("expHiddenNote");
    if (note) {
      note.classList.toggle("hidden", !hiddenN);
      note.textContent = hiddenN ? `${hiddenN} mutatóban nincs változás, ezért rejtve van. A „Csak a változó mutatók” jelölőnégyzettel megjeleníthető.` : "";
    }
    for (const r of rows) {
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
      tdCp.appendChild(_sigBadge(r.change_p, r.change_q, r.change_method, r.change_reason));
      tr.appendChild(tdCp);
      const tdBp = el("td");
      if (firstOfM) tdBp.appendChild(_sigBadge(r.between_p, r.between_q, r.between_method, r.between_reason));
      tr.appendChild(tdBp);
      const tdDp = el("td");
      if (firstOfM) tdDp.appendChild(_sigBadge(r.delta_between_p, r.delta_between_q, r.delta_between_method, r.delta_between_reason));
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
  showStatTab("chart");
  window.scrollTo({ top: 0, behavior: "smooth" });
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
      if (showSig && bt && _hasP(bt) && xCenters.length >= 2) {
        const yB = Math.max(pad.t + 12, topMost - 16);
        const pTxt = `p=${bt.p_value < 0.001 ? "<0.001" : bt.p_value.toFixed(3)} ${bt.sig}`;
        drawBracket(xCenters[0], xCenters[xCenters.length - 1], yB, pTxt);
        note += `${sn}: ${bt.method} ${pTxt}${effectNote(bt)} · `;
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
        if (!bt || !_hasP(bt)) return;
        const pTxt = bt.sig !== "ns" ? bt.sig : `p=${bt.p_value.toFixed(2)}`;
        out.push(`<text x="${xAt(si).toFixed(1)}" y="${pad.t + 14}" fill="${fg}" font-size="11" font-weight="600" text-anchor="middle">${_escSvg(pTxt)}</text>`);
        note += `${sn}: ${bt.method} p=${bt.p_value.toFixed(4)} (${bt.sig})${effectNote(bt)} · `;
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
      if (showSig && ct && _hasP(ct)) {
        const pTxt = `${ct.p_value < 0.001 ? "p<0.001" : `p=${ct.p_value.toFixed(3)}`} ${ct.sig}`;
        out.push(`<text x="${((xL + xR) / 2).toFixed(1)}" y="${pad.t + 14}" fill="${fg}" font-size="11" font-weight="600" text-anchor="middle">${_escSvg(pTxt)}</text>`);
        note += `${g}: ${ct.method} ${pTxt}${effectNote(ct)} · `;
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
    if (showSig && dbt && _hasP(dbt) && xCenters.length >= 2) {
      const yB = Math.max(pad.t + 12, topMost - 16);
      const pTxt = `Δ ${dbt.p_value < 0.001 ? "p<0.001" : `p=${dbt.p_value.toFixed(3)}`} ${dbt.sig}`;
      drawBracket(xCenters[0], xCenters[xCenters.length - 1], yB, pTxt);
      note = `Between-group Δ: ${dbt.method} ${pTxt}${effectNote(dbt)}`;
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
  showBlockSkeleton(sum, 2);
  try {
    const d = await (await api("/api/stats/quality-check")).json();
    clearBlockSkeleton(sum);
    renderStatQualityCheck(d);
  } catch (err) {
    clearBlockSkeleton(sum);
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
  if ($("secStatQC")) $("secStatQC").open = Boolean(counts.error);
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
  return { sessions, comparisons, color: $("selStatColor").value, facet: $("selStatFacet").value, use_review: $("chkStatReview").checked, include_undecided_hotpad: $("chkStatUndecided").checked, approve_fallback_scale: $("chkStatFallbackScale").checked,
    covariate: $("selStatCov").value, primary: $("selStatPrimary").value };
}

const saveStatSettings = debounce(async () => {
  try {
    await api("/api/stats/settings", { method: "PUT", body: JSON.stringify(statSettings()) });
  } catch (err) {
    setStatus("stStat", err.message, "error");
  }
}, 400);

/* Effect size and the reason for the chosen test, appended to the chart notes. */
function effectNote(t) {
  if (!t) return "";
  const parts = [];
  const e = t.effect;
  if (e && e.g !== undefined) parts.push(`g = ${e.g.toFixed(2)} [${e.lo.toFixed(2)}; ${e.hi.toFixed(2)}]`);
  else if (e && e.dz !== undefined) parts.push(`dz = ${e.dz.toFixed(2)} [${e.lo.toFixed(2)}; ${e.hi.toFixed(2)}]`);
  if (t.eta_sq !== null && t.eta_sq !== undefined) parts.push(`η² = ${t.eta_sq.toFixed(2)}`);
  if (t.why) parts.push(t.why);
  return parts.length ? ` (${parts.join("; ")})` : "";
}

function renderStats() {
  const d = sx.data;
  const s = d.settings;
  const locked = s.locked || null;
  setLabel($("btnStatLock"), locked ? "Zárolás feloldása" : "Elemzési terv zárolása");
  $("statPlanState").textContent = locked
    ? `Az elemzési terv zárolva: ${locked.at.replace("T", " ")}. A beállítások nem módosíthatók, a futtatás a zárolt tervet használja.`
    : "Nincs zárolt elemzési terv: az eredmények felderítő jellegűek. A zárolás rögzíti a beállításokat (dátummal, auditnaplóval).";
  showSourceIssues("statSourceIssues", "statSourceIssuesText", d.source_issues);
  $("statMissing").classList.toggle("hidden", !d.missing.length);
  $("statMissingText").textContent = `A statisztikához hiányzik néhány Python-csomag (${d.missing.join(", ")}). Egy kattintással telepíthetők.`;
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
    : "Csak a bejelölt alkalmak számítanak, a projektbeli sorrendben.";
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
  $("chkStatUndecided").checked = !!s.include_undecided_hotpad;
  $("chkStatFallbackScale").checked = !!s.approve_fallback_scale;
  fillSelect($("selStatCov"), [{ value: "", label: "Nincs" }, ...(d.quantities || []).map((q) => ({ value: q.key, label: q.unit ? `${q.name} (${q.unit})` : q.name }))]);
  $("selStatCov").value = s.covariate || "";
  fillSelect($("selStatPrimary"), [{ value: "", label: "— válassz —" }, ...(d.primary_options || [])]);
  $("selStatPrimary").value = s.primary || "";
  renderStatRunner(d.runner);
  renderStatResults(d.results);
}

function renderStatRunner(r) {
  const running = r.state === "fut";
  $("btnStatRun").disabled = running || Boolean(sx.data && sx.data.missing.length);
  setLabel($("btnStatRun"), running ? "Számítás…" : "Statisztika futtatása");
  $("statLog").classList.toggle("hidden", !r.log.length);
  $("statLogText").textContent = r.log.join("\n");
  if (r.state === "hiba") $("statLog").open = true;
  if (running) setStatus("stStat", `Számítás… ${r.elapsed_s ? fmtElapsed(r.elapsed_s) : ""}`);
  else if (r.state === "hiba") setStatus("stStat", r.message, "error");
  else if (r.state === "kész") setStatus("stStat", "Kész. Az eredmények az Eredmények fülön vannak.", "ok");
  if (sx.wasRunning && r.state === "kész") showStatTab("results");
  sx.wasRunning = running;
}

function renderStatResults(res) {
  $("secStatResults").classList.toggle("hidden", !res || !res.ready);
  if ($("statNoResults")) $("statNoResults").classList.toggle("hidden", Boolean(res && res.ready));
  if ($("badgeStatResults")) $("badgeStatResults").textContent = res && res.ready ? `${(res.summary || {}).significant_q05 ?? 0} szignifikáns` : "";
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
  if (res.plan && res.plan.text) box.appendChild(el("span", { className: res.plan.state === "locked" ? "" : "warn", textContent: res.plan.text }));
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
    for (const v of [t.teszt, t.osszehasonlitas, t.mutato, t.n_allat, t.modszer, t.hatasmeret_szoveg ?? ""]) tr.appendChild(el("td", { textContent: v }));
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
  for (const b of document.querySelectorAll(".stat-tab")) b.addEventListener("click", () => showStatTab(b.dataset.statTab));
  const tabs = [...document.querySelectorAll(".stat-tab")];
  for (const b of tabs) {
    b.addEventListener("keydown", (e) => {
      const i = tabs.indexOf(b);
      const j = e.key === "ArrowRight" ? (i + 1) % tabs.length : e.key === "ArrowLeft" ? (i - 1 + tabs.length) % tabs.length : -1;
      if (j < 0) return;
      e.preventDefault();
      tabs[j].focus();
      showStatTab(tabs[j].dataset.statTab);
    });
  }
  if ($("chkExpOnlyChanged")) $("chkExpOnlyChanged").addEventListener("change", renderStatExplorer);
  bindPackageInstall("btnStatInstall", "stStatPkg", loadStats);
  for (const id of ["selStatColor", "selStatFacet", "chkStatReview", "selStatCov", "selStatPrimary"]) $(id).addEventListener("change", saveStatSettings);
  if ($("chkStatReview")) $("chkStatReview").addEventListener("change", () => { loadRungProfile(); loadStatExplorer(); });
  if ($("selRungMetric")) $("selRungMetric").addEventListener("change", () => sx.rungProfile && renderRungProfile(sx.rungProfile));
  if ($("btnRungRefresh")) $("btnRungRefresh").addEventListener("click", loadRungProfile);
  for (const id of ["selExpGroupCol", "selExpBase", "selExpComp", "selExpStatTest", "selExpMinN"]) {
    if ($(id)) $(id).addEventListener("change", loadStatExplorer);
  }
  if ($("selExpView")) $("selExpView").addEventListener("change", renderStatExplorer);
  if ($("btnExpRefresh")) $("btnExpRefresh").addEventListener("click", loadStatExplorer);
  if ($("btnMixedModel")) $("btnMixedModel").addEventListener("click", runMixedModel);
  if ($("btnCountModel")) $("btnCountModel").addEventListener("click", () => runCountModel("count"));
  if ($("btnSurvModel")) $("btnSurvModel").addEventListener("click", () => runCountModel("surv"));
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
  $("btnStatLock").addEventListener("click", async () => {
    try {
      if (sx.data.settings.locked) {
        if (!(await confirmDialog("Feloldod az elemzési tervet? A feloldás az auditnaplóba kerül, és az ezután futtatott eredmények nem a zárolt tervből készülnek.", { ok: "Feloldás" }))) return;
        await api("/api/stats/plan/unlock", { method: "POST", body: JSON.stringify({ reason: "Feloldva a felhasználó kérésére" }) });
      } else {
        await api("/api/stats/plan/lock", { method: "POST", body: JSON.stringify(statSettings()) });
      }
      await loadStats();
    } catch (err) {
      setStatus("stStat", err.message, "error");
    }
  });
  $("btnStatFolder").addEventListener("click", () => sx.folder && openFolder(sx.folder, "stStat"));
}
