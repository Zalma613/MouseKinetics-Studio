/* MouseKinetics Studio UI: Page navigation and the home screen.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- navigation */
function showPage(name, opts = {}) {
  if (lockReason(name)) return;
  if (name === "elemzes" && !state.project) {
    startQuick().then(() => showPage(name, opts)).catch((err) => toast(err.message, { kind: "error" }));
    return;
  }
  setRailOpen(false);
  for (const btn of document.querySelectorAll(".step, .mob-tab")) {
    if (btn.dataset.page === name) btn.setAttribute("aria-current", "step");
    else btn.removeAttribute("aria-current");
  }
  if ($("btnRailSettings")) {
    if (name === "beallitasok") $("btnRailSettings").setAttribute("aria-current", "step");
    else $("btnRailSettings").removeAttribute("aria-current");
  }
  const titleEl = $("mobilePageTitle");
  if (titleEl) titleEl.textContent = (STEP_INFO[name] && STEP_INFO[name].label) || "Főmenü";
  for (const page of document.querySelectorAll(".page")) page.classList.toggle("hidden", page.id !== `page-${name}`);
  const foldEl = opts && opts.openFold ? $(opts.openFold) : null;
  if (foldEl) {
    if (foldEl.tagName === "DETAILS") foldEl.open = true;
    requestAnimationFrame(() => foldEl.scrollIntoView({ behavior: "smooth", block: "start" }));
  } else {
    window.scrollTo(0, 0);
  }
  if (name === "home") loadHomeSummary();
  else if (state.project) loadHomeSummary();
  if (name === "felvetel") pollRec();
  else releaseWakeLock();
  if (name !== "atnezes") pauseCompare();
  if (name === "elemzes") loadAnalysis();
  if (name === "atnezes" && state.project) {
    loadReviewSubjects();
    loadPoseModels();
  }
  if (name === "statisztika" && state.project) loadStats();
  if (name === "naplo" && state.project) loadJournal();
  if (name === "jegyzokonyv" && state.project) loadAudit();
  if (name === "export" && state.project) loadExport();
  if (name === "beallitasok") {
    loadPoseAISettings();
    loadPoseModels();
    loadNetworkInfo();
  }
  updateSkinChrome();
  const h = document.querySelector(`#page-${name} h1`);
  if (h) {
    h.tabIndex = -1;
    h.focus({ preventScroll: true });
  }
}

/* Top bar path, GPU box and status bar of the terminal and hybrid skins (hidden in the other skins). Only real data. */
function updateSkinChrome() {
  const path = $("tbPath");
  if (!path) return;
  const cur = document.querySelector(".step[aria-current='step'][data-page]");
  const page = cur ? cur.dataset.page : "home";
  const label = ((STEP_INFO[page] && STEP_INFO[page].label) || "Főmenü").toLowerCase();
  const proj = state.project && state.project.name ? state.project.name : "";
  const part = (cls, text) => el("span", { className: cls, textContent: text });
  path.textContent = "";
  path.append(part("tb-prompt", "mousekinetics"), part("tb-dir", "  ~/projects/ "));
  if (proj) path.append(part("tb-proj", proj), part("sep", " / "));
  path.append(part("tb-last", label), part("tb-cmd", label));
  $("sbPage").textContent = `0:${label}`;
  $("sbVer").textContent = $("footVersion") ? $("footVersion").textContent : "";
  const dev = window.mksDevice;
  const gpu = $("tbGpu");
  if (gpu) {
    const has = Boolean(dev && dev.device && dev.device !== "cpu");
    gpu.classList.toggle("hidden", !has);
    if (has) $("tbGpuName").textContent = dev.label;
  }
}

function applyStepStates(steps = {}) {
  for (const btn of document.querySelectorAll(".step[data-page]")) {
    const val = steps[btn.dataset.page];
    if (val) btn.dataset.state = val;
    else delete btn.dataset.state;
  }
  for (const card of document.querySelectorAll("#homeDashboard .home-card[data-goto]")) {
    const val = steps[card.dataset.goto];
    if (val) card.dataset.state = val;
    else delete card.dataset.state;
  }
}

/* The one thing to do next, worked out from the project's counts (first unmet condition wins). */
function nextStepFor(s) {
  const c = s.counts || {};
  if (!s.animals) return { page: "projekt", title: "Írd be az állatokat", desc: "Az állattábla még üres.", cta: "Projekt megnyitása" };
  if (!s.recordings && !(c.unidentified || c.short)) return { page: "felvetel", title: "Még nincs felvétel", desc: "Nyomtass ID-kártyát és vegyél fel, vagy add hozzá a meglévő videókat az Elemzésben.", cta: "Ugrás a Felvételhez" };
  if (s.active_jobs) return { page: "elemzes", title: `Fut az elemzés (${s.active_jobs} aktív)`, desc: "Az Elemzés lépésben látod az élő naplót.", cta: "Elemzés megnyitása" };
  // One line per kind of work still open; the first is the headline, the rest are listed under it.
  const todo = [];
  if (c.unidentified) todo.push(`${c.unidentified} azonosítatlan videó`);
  if (c.suggested) todo.push(`${c.suggested} javaslat vár megerősítésre`);
  if (c.to_analyse) todo.push(`${c.to_analyse} elemzésre vár`);
  const srcN = (c.source_unknown || 0) + (c.source_other || 0);
  if (srcN) todo.push(`${srcN} eredmény forrása ismeretlen vagy eltér`);
  if (c.short) todo.push(`${c.short} rövid klip`);
  if (todo.length) {
    return { page: "elemzes", title: todo[0], desc: todo.length > 1 ? todo.slice(1).join(" · ") : "Az Elemzés oldalon kezelheted őket.", cta: "Ugrás az Elemzéshez" };
  }
  if ((s.unreviewed || 0) > 0) return { page: "atnezes", title: `${s.unreviewed} állat átnézése vár`, desc: "Ellenőrizd a talált eseményeket, mielőtt a statisztikát futtatod.", cta: "Átnézés megnyitása" };
  if (!(s.steps && s.steps.statisztika === "done")) return { page: "statisztika", title: "Minden átnézve: jöhet a statisztika", desc: "A csoportok összehasonlítása és a PDF-jelentés.", cta: "Ugrás a Statisztikához" };
  if (!(s.steps && s.steps.export === "done")) return { page: "export", title: "A statisztika kész: exportálhatsz", desc: "Excel, OriginPro-táblák és ábrák cikkhez.", cta: "Ugrás az Exporthoz" };
  return null;
}

function renderNextStep(s) {
  const box = $("homeNext");
  if (!box) return;
  const n = nextStepFor(s);
  box.classList.toggle("hidden", !n);
  if (!n) return;
  setLabel($("homeNextTitle"), n.title);
  $("homeNextDesc").textContent = n.desc;
  $("btnHomeNext").textContent = n.cta;
  $("btnHomeNext").dataset.goto = n.page;
}

async function loadIntegrity() {
  const box = $("homeIntegrity");
  if (!box) return;
  try {
    const { issues } = await (await api("/api/project/integrity")).json();
    box.classList.toggle("hidden", !issues.length);
    const ul = $("homeIntegrityList");
    ul.innerHTML = "";
    for (const it of issues.slice(0, 8)) ul.appendChild(el("li", { textContent: it.fix ? `${it.text}. ${it.fix}` : it.text }));
    if (issues.length > 8) ul.appendChild(el("li", { textContent: `… és még ${issues.length - 8}` }));
  } catch (_) { /* optional */ }
}

// One span per part, so each part ("12 állat", "154 videó") is translated on its own in the English UI.
function suggestedMeta(parts) {
  const box = el("span", { className: "suggested-meta" });
  if (!parts.length) { box.textContent = "MouseKinetics mappa"; return box; }
  parts.forEach((t, i) => {
    if (i) box.append(document.createTextNode(" · "));
    box.append(el("span", { textContent: t }));
  });
  return box;
}

function renderSuggestedList(container, projects) {
  container.innerHTML = "";
  for (const proj of projects) {
    const isCand = proj.kind === "candidate";
    const card = el("div", { className: "suggested-card" });
    card.dataset.kind = proj.kind;
    const top = el("div", { className: "suggested-card-top" });
    top.append(
      el("strong", { textContent: isCand ? proj.name : `${proj.name} (${proj.code})` }),
      el("span", { className: "suggested-badge", textContent: isCand ? "Felismert mappa" : (proj.source === "recent" ? "Legutóbbi" : "Projekt") }),
    );
    const metaParts = [];
    if (proj.animals) metaParts.push(`${proj.animals} állat`);
    if (proj.videos) metaParts.push(`${proj.videos} videó`);
    if (isCand && proj.signals && proj.signals.length) metaParts.push(proj.signals.slice(0, 3).join(", "));
    const btn = el("button", {
      type: "button",
      className: "btn",
      textContent: isCand ? "Projektként megnyitás" : "Megnyitás",
    });
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const endpoint = isCand ? "/api/project/adopt" : "/api/project/open";
        const p = await (await api(endpoint, { method: "POST", body: JSON.stringify({ folder: proj.folder }) })).json();
        applyProject(p);
        setStatus("stOpen", "");
      } catch (err) {
        setStatus("stOpen", err.message, "error");
        btn.disabled = false;
      }
    });
    card.append(
      top,
      el("span", { className: "suggested-path", textContent: proj.folder }),
      suggestedMeta(metaParts),
      btn,
    );
    container.appendChild(card);
  }
}

// nothing to continue yet: the "new project" card leads, so a beginner sees where to start
function markFirstRun(first) {
  const box = $("homeNoProject");
  if (!box) return;
  box.classList.toggle("first-run", first);
  const kicker = $("btnHomeCreate").querySelector(".home-card-kicker");
  setLabel(kicker, first ? "Kezdd itt" : "Új kísérlet");
}

async function loadSuggestedProjects() {
  if (state.project) return;
  // the search can take a second: grey bars hold the place so the list does not pop in from nothing
  const boxes = [["homeSuggested", "homeSuggestedList"], ["projSuggested", "projSuggestedList"]];
  for (const [wrap, list] of boxes) {
    if ($(list).childElementCount) continue;
    $(wrap).classList.remove("hidden");
    showBlockSkeleton($(list), 3);
  }
  try {
    const { projects } = await (await api("/api/projects/discover")).json();
    const list = projects || [];
    for (const [, l] of boxes) clearBlockSkeleton($(l));
    if (state.project) {  // a project was opened while the search ran: the list must not appear above "Következő lépés"
      for (const [wrap] of boxes) $(wrap).classList.add("hidden");
      return;
    }
    $("homeSuggested").classList.toggle("hidden", !list.length);
    $("projSuggested").classList.toggle("hidden", !list.length);
    markFirstRun(!list.length);
    renderSuggestedList($("homeSuggestedList"), list);
    renderSuggestedList($("projSuggestedList"), list);
  } catch (_) {
    for (const [wrap, l] of boxes) {
      clearBlockSkeleton($(l));
      if (!$(l).childElementCount) $(wrap).classList.add("hidden");
    }
  }
}

const MATRIX_STATE_LABELS = {
  reviewed: "Kész",
  analyzed: "Elemezve",
  source: "Forrás ismeretlen",
  recorded: "Felvéve",
  missing: "–",
  inactive: "N/A",
};

function renderHomeMatrix() {
  const m = state.matrix;
  if (!m) return;
  const tests = m.tests || [];
  if (!tests.includes(state.matrixTest)) state.matrixTest = tests[0] || "";
  const test = state.matrixTest;

  const tabs = $("homeMatrixTests");
  tabs.innerHTML = "";
  for (const t of tests) {
    const b = el("button", { type: "button", className: "btn btn-quiet", textContent: TEST_LABELS[t] || t });
    b.setAttribute("aria-pressed", String(t === test));
    b.addEventListener("click", () => {
      state.matrixTest = t;
      renderHomeMatrix();
    });
    tabs.appendChild(b);
  }

  const tot = (m.totals && m.totals[test]) || { total: 0, recorded: 0, analyzed: 0, reviewed: 0 };
  $("homeMatrixSummary").textContent = test
    ? `${tot.recorded}/${tot.total} felvéve · ${tot.analyzed}/${tot.total} elemezve · ${tot.reviewed}/${tot.total} átnézve${tot.source ? ` · ${tot.source} forrása ismeretlen` : ""}`
    : "";

  const empty = !(m.animals && m.animals.length && m.sessions && m.sessions.length && test);
  $("homeMatrixEmpty").classList.toggle("hidden", !empty);
  $("tblHomeMatrix").closest(".matrix-wrap").classList.toggle("hidden", empty);
  if (empty) return;

  const tbl = $("tblHomeMatrix");
  tbl.innerHTML = "";
  const thead = tbl.createTHead().insertRow();
  thead.appendChild(el("th", { scope: "col", textContent: "Állat" }));
  for (const s of m.sessions) {
    thead.appendChild(el("th", { scope: "col", textContent: s.name, title: s.date || "" }));
  }

  // a compact grid: one small coloured square per animal and session (hover or focus names the state), the animals grouped
  // by their group and each group foldable
  const collapsed = state.matrixCollapsed || (state.matrixCollapsed = new Set());
  const groupOf = (a) => a.group || "";
  const hasGroups = m.animals.some((a) => groupOf(a));
  const animals = hasGroups ? [...m.animals].sort((x, y) => collator.compare(groupOf(x) || "￿", groupOf(y) || "￿")) : m.animals;
  const ncol = m.sessions.length + 1;
  const tbody = tbl.createTBody();
  let lastGroup = null;
  for (const a of animals) {
    const g = groupOf(a);
    if (hasGroups && g !== lastGroup) {
      lastGroup = g;
      const n = animals.filter((x) => groupOf(x) === g).length;
      const open = !collapsed.has(g);
      const gr = el("tr", { className: "matrix-group-row" });
      const th = el("th", { scope: "rowgroup", colSpan: ncol });
      const gb = el("button", { type: "button", className: "matrix-group-btn", textContent: `${open ? "▾" : "▸"} ${g || "Csoport nélkül"} (${n})` });
      gb.setAttribute("aria-expanded", String(open));
      gb.addEventListener("click", () => {
        if (collapsed.has(g)) collapsed.delete(g);
        else collapsed.add(g);
        renderHomeMatrix();
      });
      th.appendChild(gb);
      gr.appendChild(th);
      tbody.appendChild(gr);
    }
    if (hasGroups && collapsed.has(g)) continue;
    const tr = el("tr");
    tr.appendChild(el("th", { scope: "row", textContent: a.id }));
    const tCells = (a.cells && a.cells[test]) || {};
    for (const s of m.sessions) {
      const td = el("td");
      const info = tCells[s.key] || { state: "missing", folder: "" };
      const word = MATRIX_STATE_LABELS[info.state] || "–";
      const btn = el("button", { type: "button", className: "matrix-cell-btn", title: `${a.id} · ${s.name}: ${word}` });
      btn.setAttribute("aria-label", `${a.id}, ${s.name}: ${word}`);
      btn.dataset.state = info.state;
      if (info.state === "inactive") {
        btn.disabled = true;
      } else {
        btn.addEventListener("click", () => {
          if ((info.state === "reviewed" || info.state === "analyzed" || info.state === "source") && info.folder) {
            showPage("atnezes");
            openReview(info.folder);
          } else if (info.state === "recorded") {
            showPage("elemzes");
          } else {
            showPage("felvetel");
          }
        });
      }
      td.appendChild(btn);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

async function loadHomeMatrix() {
  if (!state.project) return;
  if (!state.matrix) showSkeleton($("tblHomeMatrix"), 4, 6);
  try {
    state.matrix = await (await api("/api/home/matrix")).json();
    renderHomeMatrix();
  } catch (_) { /* ignore */ }
  revealRows($("tblHomeMatrix"));
}

async function loadHomeSummary() {
  const hasProj = Boolean(state.project);
  $("homeNoProject").classList.toggle("hidden", hasProj);
  $("homeDashboard").classList.toggle("hidden", !hasProj);
  $("homeStats").classList.toggle("hidden", !hasProj);
  $("homeProjBadge").classList.toggle("hidden", !hasProj);
  $("btnHomeSwitch").classList.toggle("hidden", !hasProj);
  $("homeSuggested").classList.toggle("hidden", hasProj);
  $("projSuggested").classList.toggle("hidden", hasProj);
  if (!hasProj) {
    $("homeProjSub").textContent = "Nyiss meg egy meglévő projektet, vagy hozz létre újat a kezdéshez.";
    applyStepStates({});
    loadSuggestedProjects();
    return;
  }
  $("homeProjBadge").textContent = `${state.project.name} (${state.project.code})`;
  $("homeProjSub").textContent = state.project.folder;
  const pills = ["homeStatAnimals", "homeStatRecs", "homeStatAnalyzed", "homeStatReviewed", "homeStatCalib"].map($);
  const firstLoad = !$("homeStatAnimals").dataset.count;
  if (firstLoad) markLoading(...pills);
  try {
    const s = await (await api("/api/home/summary")).json();
    setCount($("homeStatAnimals"), s.animals || 0);
    setCount($("homeStatRecs"), s.recordings || 0);
    setCount($("homeStatAnalyzed"), s.analyzed || 0);
    setCount($("homeStatReviewed"), s.reviewed || 0);
    setCount($("homeStatCalib"), s.calibrations || 0);
    $("homeBadgeProj").textContent = `${s.animals || 0} állat`;
    $("homeBadgeCal").textContent = String(s.calibrations || 0);
    $("homeBadgeRev").textContent = s.review_total ? `${s.reviewed || 0}/${s.review_total}` : String(s.reviewed || 0);
    $("homeBadgeAna").textContent = s.active_jobs ? `${s.active_jobs} aktív` : `${s.analyzed || 0}/${s.recordings || 0}`;
    applyStepStates(s.steps || {});
    renderNextStep(s);
  } catch (_) { /* ignore */ }
  unmarkLoading(...pills);
  loadHomeMatrix();
  loadIntegrity();
}

/* Sidebar: a soft fade at the bottom shows that more steps are scrolled out of view. */
function updateRailFade() {
  const sc = document.querySelector(".rail-scroll");
  if (!sc) return;
  const more = sc.scrollHeight - sc.scrollTop - sc.clientHeight > 4;
  sc.dataset.more = more ? "1" : "0";
}
