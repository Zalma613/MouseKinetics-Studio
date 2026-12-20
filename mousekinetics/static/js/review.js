/* MouseKinetics Studio UI: Review page.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- review */
const rv = { subjects: [], cur: null, decisions: {}, added: [], types: {}, codeOptions: [], idx: -1, suspectIdx: -1, stopAt: null, duration: 0, src: "",
  undo: [], blind: false, blindCodes: {} };

/* Undo (Ctrl/Cmd+Z): a snapshot of the review state before every change, per animal. */
function pushUndo() {
  if (!rv.cur) return;
  rv.undo.push({
    folder: rv.cur.folder,
    decisions: { ...rv.decisions },
    added: rv.added.map((a) => ({ ...a })),
    types: { ...rv.types },
    codes: reviewEvents().map((e) => [e.code, e.label]),
  });
  if (rv.undo.length > 100) rv.undo.shift();
}

function undoReview() {
  const snap = rv.undo.pop();
  if (!snap || !rv.cur || snap.folder !== rv.cur.folder) {
    rv.undo = [];
    setStatus("stReview", "Nincs mit visszavonni.");
    return;
  }
  rv.decisions = snap.decisions;
  rv.added = snap.added;
  rv.types = snap.types;
  reviewEvents().forEach((e, i) => {
    if (snap.codes[i]) [e.code, e.label] = snap.codes[i];
  });
  renderReview();
  saveReview();
  setStatus("stReview", "Visszavonva.", "ok");
}

/* Blind review: animal IDs and sessions hidden, animals in a random order under a code. */
function blindCode(folder) {
  if (!rv.blindCodes[folder]) {
    const used = new Set(Object.values(rv.blindCodes));
    let n = 0;
    do n = 1 + Math.floor(Math.random() * Math.max(99, 3 * rv.subjects.length)); while (used.has(n));
    rv.blindCodes[folder] = n;
    try { sessionStorage.setItem("mks-review-blind-codes", JSON.stringify(rv.blindCodes)); } catch (_) { /* storage unavailable */ }
  }
  return rv.blindCodes[folder];
}

function subjectTitle(x) {
  return rv.blind ? `Vak #${blindCode(x.folder)}` : x.animal;
}

function setReviewBlind(on) {
  rv.blind = !!on;
  try { localStorage.setItem("mks-review-blind", rv.blind ? "1" : ""); } catch (_) { /* storage unavailable */ }
  if ($("chkRevBlind")) $("chkRevBlind").checked = rv.blind;
  const sessField = $("selRevSession") && $("selRevSession").closest(".field");
  if (sessField) sessField.classList.toggle("hidden", rv.blind);
  if (rv.blind && $("selRevSession")) $("selRevSession").value = "";
  renderReviewSubjects();
  refreshCompareOptions();
  if (rv.cur) renderReviewHeading();
}

function renderReviewHeading() {
  const d = rv.cur;
  $("hRevSubject").textContent = rv.blind
    ? `${subjectTitle(d)} · ${TEST_LABELS[d.test] || d.test}`
    : `${d.animal} · ${TEST_LABELS[d.test] || d.test} · ${sessionLabel(d.session)}`;
}

const fmtT = (t) => `${Number(t).toFixed(2).replace(".", ",")} s`;

async function loadReviewSubjects() {
  loadAgreement();
  loadValidationSample();
  showSkeleton($("tblRevSubjects"));
  try {
    const { subjects } = await (await api("/api/review/subjects")).json();
    rv.subjects = subjects;
    if (rv.cur && !subjects.some((x) => x.folder === rv.cur.folder)) {
      rv.cur = null;
      $("secReview").classList.add("hidden");
    }
    const tests = [...new Set(subjects.map((s) => s.test))];
    const sessions = [...new Set(subjects.map((s) => s.session))];
    fillSelect($("selRevTest"), [{ value: "", label: "Mind" }, ...tests.map((t) => ({ value: t, label: TEST_LABELS[t] || t }))]);
    fillSelect($("selRevSession"), [{ value: "", label: "Mind" }, ...sessions.map((k) => ({ value: k, label: sessionLabel(k) }))]);
    renderReviewSubjects();
    refreshCompareOptions();
  } catch (err) {
    setStatus("stReview", err.message, "error");
  }
  revealRows($("tblRevSubjects"));
}

function visibleReviewSubjects() {
  const t = $("selRevTest").value;
  const s = $("selRevSession").value;
  const st = $("selRevState").value;
  const rows = rv.subjects.filter((x) => (!t || x.test === t) && (!s || x.session === s)
    && (!st || (st === "open" ? x.open > 0 : x.open === 0)));
  if (rv.blind) rows.sort((a, b) => blindCode(a.folder) - blindCode(b.folder));
  if ($("selRevOrder") && $("selRevOrder").value === "quality") {
    const q = (x) => (x.quality === null || x.quality === undefined ? 101 : x.quality);
    rows.sort((a, b) => q(a) - q(b));  // stable: ties keep the order above
  }
  return rows;
}

function renderReviewSubjects() {
  const rows = visibleReviewSubjects();
  const body = $("tblRevSubjects").tBodies[0];
  body.innerHTML = "";
  for (const x of rows) {
    const tr = el("tr", { tabIndex: 0 });
    if (rv.cur && rv.cur.folder === x.folder) tr.className = "current";
    for (const v of [subjectTitle(x), TEST_LABELS[x.test] || x.test, rv.blind ? "–" : sessionLabel(x.session), x.runs, x.found, x.open, x.confirmed, x.rejected, x.added]) {
      tr.appendChild(el("td", { textContent: String(v) }));
    }
    if (x.open) tr.children[5].className = "state-unknown";
    const tdQ = el("td", { className: "q-cell" });
    if (x.quality !== null && x.quality !== undefined) {
      const level = x.quality >= 80 ? "good" : (x.quality >= 55 ? "fair" : "poor");
      tdQ.appendChild(el("span", { className: `q-badge q-${level}`, textContent: String(x.quality) }));
    } else tdQ.textContent = "–";
    const why = (x.quality_reasons || []).join("; ");
    tdQ.title = x.quality === null || x.quality === undefined ? (why || "Nincs adat") : (why || "Nincs ismert gond.");
    tr.appendChild(tdQ);
    const open = () => openReview(x.folder);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
    body.appendChild(tr);
  }
  $("revEmpty").classList.toggle("hidden", rv.subjects.length > 0);
  $("tblRevSubjects").closest(".table-wrap").classList.toggle("hidden", !rv.subjects.length);
}

async function openReview(folder, validation = false) {
  try {
    const url = validation ? "/api/review/validation/subject" : "/api/review/subject";
    const who = validation && $("inpReviewer") ? `&reviewer=${encodeURIComponent($("inpReviewer").value.trim())}` : "";
    const d = await (await api(`${url}?folder=${encodeURIComponent(folder)}${who}`)).json();
    rv.cur = d;
    if ($("lblValComplete")) {
      $("lblValComplete").classList.toggle("hidden", !d.validation);
      if ($("valScoreHelp")) $("valScoreHelp").classList.toggle("hidden", !d.validation);
      if ($("btnValNextVideo")) $("btnValNextVideo").classList.add("hidden");
      $("chkValComplete").checked = !!d.complete;
      $("lblValLatency").classList.toggle("hidden", !(d.validation && d.kind === "hotpad"));
      $("inpValLatency").value = d.latency_s === null || d.latency_s === undefined ? "" : d.latency_s;
    }
    rv.decisions = { ...d.decisions };
    rv.added = d.added.map((a) => ({ ...a }));
    rv.types = { ...(d.types || {}) };
    rv.codeOptions = d.code_options || [];
    rv.idx = -1;
    rv.suspectIdx = -1;
    rv.undo = [];
    $("revSaveBadge").textContent = "";
    delete $("revSaveBadge").dataset.state;
    $("secReview").classList.remove("hidden");
    renderReviewHeading();
    setReviewVideo(d);
    renderReview();
    renderReviewSubjects();
    renderHotpadEndpointPanel();
    renderHotpadBeepPanel();
    loadPose(d.folder);
    $("secReview").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    setStatus("stReview", err.message, "error");
  }
}

function setReviewVideo(d) {
  const v = $("vidReview");
  let src = "";
  let note = "";
  if (!d.video) note = "A videó nem található, talán elköltözött. Az események lejátszás nélkül is átnézhetők.";
  else if (d.preview_ready) src = `/api/review/video?folder=${encodeURIComponent(d.folder)}&preview=1`;
  else if (d.video_playable) src = `/api/review/video?folder=${encodeURIComponent(d.folder)}`;
  else if (d.preview_state === "fut") note = "Az előnézet készül, ez a videó hosszától függően néhány perc…";
  else note = d.preview_state || "A böngésző nem tudja lejátszani ezt a formátumot. Készíts belőle előnézetet.";
  if (src !== rv.src) {
    rv.src = src;
    if (src) v.src = src;
    else v.removeAttribute("src");
    v.load();
  }
  $("revNoVideo").classList.toggle("hidden", !note);
  $("revNoVideoText").textContent = note;
  $("btnPreview").classList.toggle("hidden", !d.video || d.preview_state === "fut");
  if (d.preview_state === "fut") setTimeout(async () => {
    if (!rv.cur || rv.cur.folder !== d.folder) return;
    const nd = await (await api(`/api/review/subject?folder=${encodeURIComponent(d.folder)}`)).json();
    rv.cur.preview_ready = nd.preview_ready;
    rv.cur.preview_state = nd.preview_state;
    setReviewVideo(nd);
  }, 3000);
}

function reviewEvents() {
  return rv.cur ? rv.cur.events : [];
}

function reviewSpan() {
  if (!rv.cur) return 60; // nothing loaded yet (the pose loop can run before the subject arrives)
  const ts = [...reviewEvents().map((e) => e.t), ...rv.cur.runs.flatMap((r) => [r.start, r.end]), ...rv.added.map((a) => a.t)];
  const dur = rv.duration || (ts.length ? Math.max(...ts) + 5 : 60);
  return Math.max(dur, 1);
}

function renderAiBar() {
  const d = rv.cur;
  $("revAiBar").classList.toggle("hidden", !d || d.kind === "hotpad" || !d.video);
  if (!d) return;
  if (!rv.localModel) loadLocalModel();
  const vs = d.ai_verdicts || {};
  const n = Object.keys(vs).length;
  if (n) {
    const cmp = rv.aiCompare;
    const tail = cmp && cmp.n ? ` · egyezés a te döntéseiddel: ${cmp.agree}/${cmp.n}` : "";
    setStatus("stAiVerdict", `${n} esemény AI-javaslattal${tail}`, "");
  }
}

function localModelText(st) {
  if (!st) return "";
  const m = st.model;
  if (m && m.active) return `Helyi modell aktív: a biztos válaszai ${Math.round(m.cv.accuracy_sure * 100)} %-ban helyesek (keresztvalidáció), az esetek ${Math.round(m.cv.coverage * 100)} %-át dönti el. A nyitott eseményeknél ezt használja először.`;
  if (st.need_real || st.need_rejected) return `Helyi modell: még ${st.need_real} valódi és ${st.need_rejected} elvetett döntés kell (testhelyzet-számítással). Most ${st.real} / ${st.rejected}.`;
  if (m) return `Helyi modell még nem elég pontos (biztos válaszai ${Math.round(m.cv.accuracy_sure * 100)} %-ban helyesek, kell legalább 90 %); több döntéssel újra taníthatod.`;
  return `Helyi modell: ${st.real} valódi és ${st.rejected} elvetett döntés van, taníthatod.`;
}

async function loadLocalModel() {
  try {
    rv.localModel = await (await api("/api/review/local-model")).json();
    $("stLocalModel").textContent = localModelText(rv.localModel);
  } catch (_) { /* optional */ }
}

async function trainLocalModel() {
  try {
    setStatus("stLocalModel", "Tanítás…", "");
    const st = await (await api("/api/review/local-model/train", { method: "POST", body: "{}" })).json();
    rv.localModel = st;
    setStatus("stLocalModel", localModelText(st), st.model && st.model.active ? "ok" : "");
  } catch (err) {
    setStatus("stLocalModel", err.message, "error");
  }
}

async function runAiVerdict() {
  const d = rv.cur;
  if (!d) return;
  const open = reviewEvents().filter((e) => !rv.decisions[e.id]);
  if (!open.length) {
    setStatus("stAiVerdict", "Nincs nyitott esemény.", "");
    return;
  }
  let consent = false;
  let done = 0;
  const ids = open.map((e) => e.id);
  try {
    while (done < ids.length) {
      const chunk = ids.slice(done, done + 6);
      setStatus("stAiVerdict", `AI-ellenőrzés: ${done}/${ids.length}…`, "");
      let res = await (await api("/api/review/ai-verdict", { method: "POST", body: JSON.stringify({ folder: d.folder, event_ids: chunk, confirm_upload: consent }) })).json();
      if (res.needs_consent) {
        if (!(await confirmDialog(`${res.message}\n\nFolytassam?`, { ok: "Küldés" }))) {
          setStatus("stAiVerdict", "Megszakítva, semmi sem lett elküldve.", "");
          return;
        }
        consent = true;
        res = await (await api("/api/review/ai-verdict", { method: "POST", body: JSON.stringify({ folder: d.folder, event_ids: chunk, confirm_upload: true }) })).json();
      }
      d.ai_verdicts = res.ai.verdicts;
      rv.aiCompare = res.compare;
      done += chunk.length;
      renderReview();
    }
    renderAiBar();
    setStatus("stAiVerdict", `AI-javaslat kész ${ids.length} eseményre. Csak javaslat: te döntesz.`, "ok");
  } catch (err) {
    setStatus("stAiVerdict", err.message, "error");
  }
}

async function acceptAiVerdicts() {
  const d = rv.cur;
  if (!d) return;
  try {
    pushUndo();
    const res = await (await api("/api/review/ai-verdict/accept", { method: "POST", body: JSON.stringify({ folder: d.folder }) })).json();
    rv.decisions = { ...res.detail.decisions };
    rv.aiCompare = res.compare;
    renderReview();
    setStatus("stAiVerdict", res.accepted ? `${res.accepted} biztos AI-javaslat rögzítve döntésként.` : "Nincs elfogadható (biztos) javaslat a nyitott eseményeknél.", res.accepted ? "ok" : "");
  } catch (err) {
    setStatus("stAiVerdict", err.message, "error");
  }
}

function renderFiltered() {
  const list = (rv.cur && rv.cur.filtered) || [];
  const box = $("lstFiltered");
  $("wrapFiltered").hidden = !list.length;
  box.innerHTML = "";
  for (const e of list) {
    const restored = rv.decisions[e.id] === "ok";
    const li = el("li", { className: restored ? "" : "filtered-grey" });
    li.style.opacity = restored ? "1" : "0.55";
    li.append(el("span", { textContent: `${e.run}. futás · ${fmtT(e.t)} · ${e.label}${e.reason ? ` · ${e.reason}` : ""} ` }));
    const b = el("button", { type: "button", className: "mini", textContent: restored ? "Újra kizár" : "Visszaállít" });
    b.addEventListener("click", () => {
      pushUndo();
      if (restored) delete rv.decisions[e.id]; else rv.decisions[e.id] = "ok";
      renderReview();
    });
    li.appendChild(b);
    box.appendChild(li);
  }
}

function renderReview() {
  const d = rv.cur;
  renderAiBar();
  renderFiltered();
  const evs = reviewEvents();
  const ok = evs.filter((e) => rv.decisions[e.id] === "ok").length;
  const no = evs.filter((e) => rv.decisions[e.id] === "no").length;
  const box = $("revSummary");
  box.innerHTML = "";
  for (const [n, t] of [[d.runs.length, "futás"], [evs.length, "talált esemény"], [evs.length - ok - no, "ellenőrizetlen"], [ok, "megerősítve"], [no, "elvetve"], [rv.added.length, "hozzáadva"]]) {
    const sp = el("span");
    sp.append(el("b", { textContent: String(n) }), document.createTextNode(` ${t}`));
    box.appendChild(sp);
  }
  // event table
  const body = $("tblRevEvents").tBodies[0];
  body.innerHTML = "";
  const opts = rv.codeOptions && rv.codeOptions.length ? rv.codeOptions : [{ code: "PAW", label: "Mancs (lábhiba)" }, { code: "KÉZI", label: "Kézzel hozzáadva" }];
  const makeTypeSel = (curCode, onChange) => {
    const sel = el("select", { className: "ev-type-sel" });
    sel.setAttribute("aria-label", "Esemény típusa");
    let has = false;
    for (const o of opts) {
      if (o.code === curCode) has = true;
      sel.appendChild(el("option", { value: o.code, textContent: o.label }));
    }
    if (curCode && !has) sel.appendChild(el("option", { value: curCode, textContent: curCode }));
    sel.value = curCode || opts[0].code;
    sel.addEventListener("click", (ev) => ev.stopPropagation());
    sel.addEventListener("change", (ev) => {
      ev.stopPropagation();
      onChange(sel.value);
    });
    return sel;
  };
  evs.forEach((e, i) => {
    const isHp = d.kind === "hotpad";
    const ep = d.hotpad_endpoint || null;
    const isEp = isHp && ep && ((ep.event_id && ep.event_id === e.id) || (!ep.event_id && ep.t_end !== null && Math.abs(Number(ep.t_end) - e.t) < 0.05 && ep.source !== "HANG_CSIPPANAS" && !ep.censored));
    const tr = el("tr");
    if (i === rv.idx) tr.className = "current";
    if (isEp) tr.classList.add("is-endpoint");
    tr.appendChild(el("td", { textContent: String(e.run) }));
    tr.appendChild(el("td", { className: "mono", textContent: fmtT(e.t) }));
    const tdType = el("td");
    const sel = makeTypeSel(e.code, (newCode) => {
      pushUndo();
      rv.types[e.id] = newCode;
      e.code = newCode;
      const hit = opts.find((o) => o.code === newCode);
      e.label = hit ? hit.label : newCode;
      renderTimeline();
      renderLadderStrip();
      saveReview();
    });
    tdType.appendChild(sel);
    if (e.rung) tdType.appendChild(el("span", { className: "hint", textContent: ` · ${e.rung}. fok` }));
    const av = (d.ai_verdicts || {})[e.id];
    if (av) {
      const lbl = av.model === "helyi" ? (av.verdict === "ok" ? "Helyi: valódi" : av.verdict === "no" ? "Helyi: nem valódi" : "Helyi: bizonytalan") : av.verdict === "ok" ? "AI: valódi" : av.verdict === "no" ? "AI: nem valódi" : "AI: bizonytalan";
      tdType.appendChild(el("span", { className: `ai-chip ai-${av.verdict}`, textContent: `${lbl} ${Math.round(av.confidence * 100)} %`, title: `${av.note || ""} (${av.model || "AI"}; csak javaslat)` }));
    }
    if ((e.conf_source === "pose" || e.conf_source === "engine") && e.conf !== null && e.conf !== undefined) {
      tdType.appendChild(el("span", {
        className: "hint",
        textContent: ` · biz. ${Math.round(e.conf * 100)} %`,
        title: e.conf_source === "engine" ? "Az elemző motor megbízhatósági értéke (mélység, mancsszín, testhelyzet)" : "A testhelyzet-követés megbízhatósága az esemény körül (a mancspontok átlaga)",
      }));
    }
    tr.appendChild(tdType);
    const td = el("td");
    const grp = el("div", { className: "decide" });
    for (const [v, label] of [["ok", "Valódi"], ["no", "Nem"]]) {
      const b = el("button", { type: "button", textContent: label });
      b.dataset.v = v;
      b.setAttribute("aria-pressed", String(rv.decisions[e.id] === v));
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        decide(i, v);
      });
      grp.appendChild(b);
    }
    if (isHp) {
      const epBtn = el("button", {
        type: "button",
        className: "btn-endpoint" + (e.recommended && !isEp ? " suggested" : ""),
        textContent: isEp ? "★ Mérés vége" : "Végpont",
        title: e.recommended
          ? "Az állat első fájdalomreakciója (nyalás vagy ugrás): ez az ajánlott végpont, nem a kivétel ideje"
          : "Ez az esemény legyen a hotpad mérés vége (mikor már rossz az állatnak)",
      });
      epBtn.setAttribute("aria-pressed", String(Boolean(isEp)));
      epBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        saveHotpadEndpoint({ t_end: e.t, event_id: e.id, event_code: e.code, event_label: e.label, censored: false });
      });
      grp.appendChild(epBtn);
    }
    td.appendChild(grp);
    tr.appendChild(td);
    tr.addEventListener("click", () => gotoEvent(i));
    body.appendChild(tr);
  });
  // added list
  const ul = $("lstAdded");
  ul.innerHTML = "";
  if (!rv.added.length) ul.appendChild(el("li", { className: "dim", textContent: "Nincs. Az S billentyű az aktuális időpontnál vesz fel egyet." }));
  rv.added.forEach((a, i) => {
    const li = el("li");
    const sp = el("span", { textContent: `${fmtT(a.t)} · ${a.run ? `${a.run}. futás` : "futáson kívül"}` });
    sp.addEventListener("click", () => seekReview(a.t - 1.5, a.t + 1.5));
    const selAdd = makeTypeSel(a.code || "KÉZI", (newCode) => {
      a.code = newCode;
      saveReview();
    });
    li.append(sp, selAdd);
    if (d.kind === "hotpad") {
      const ep = d.hotpad_endpoint || null;
      const isEp = Boolean(ep && !ep.censored && ep.t_end !== null && Math.abs(Number(ep.t_end) - a.t) < 0.05 && !ep.event_id);
      const hitLbl = (opts.find((o) => o.code === (a.code || "KÉZI")) || {}).label || a.code || "Kézi végpont";
      const epBtn = el("button", {
        type: "button",
        className: "btn btn-quiet btn-xs btn-endpoint",
        textContent: isEp ? "★ Végpont" : "Végpont",
      });
      epBtn.setAttribute("aria-pressed", String(isEp));
      epBtn.addEventListener("click", () => {
        saveHotpadEndpoint({ t_end: a.t, event_id: "", event_code: a.code || "KÉZI", event_label: hitLbl, censored: false });
      });
      li.appendChild(epBtn);
    }
    const del = el("button", { type: "button", className: "icon-btn", textContent: "×" });
    del.setAttribute("aria-label", "Hozzáadott esemény törlése");
    del.addEventListener("click", () => {
      pushUndo();
      rv.added.splice(i, 1);
      renderReview();
      saveReview();
    });
    li.append(del);
    ul.appendChild(li);
  });
  renderTimeline();
  renderLadderStrip();
}

function renderTimeline() {
  const tl = $("revTimeline");
  for (const n of [...tl.querySelectorAll(".run-band, .tick")]) n.remove();
  const span = reviewSpan();
  const pct = (t) => `${Math.max(0, Math.min(100, (t / span) * 100))}%`;
  for (const r of rv.cur.runs) {
    const b = el("div", { className: "run-band", title: r.label });
    b.style.left = pct(r.start);
    b.style.width = `${Math.max(0.3, ((r.end - r.start) / span) * 100)}%`;
    tl.appendChild(b);
  }
  reviewEvents().forEach((e, i) => {
    const t = el("div", { className: `tick ${rv.decisions[e.id] || ""}${i === rv.idx ? " current" : ""}`, title: `${e.label} · ${fmtT(e.t)}` });
    t.style.left = pct(e.t);
    tl.appendChild(t);
  });
  for (const a of rv.added) {
    const t = el("div", { className: "tick added", title: `Hozzáadva · ${fmtT(a.t)}` });
    t.style.left = pct(a.t);
    tl.appendChild(t);
  }
  if (rv.cur.kind === "hotpad") {
    const ep = rv.cur.hotpad_endpoint;
    const hs = rv.cur.hotpad_summary || {};
    const tEnd = ep && ep.t_end !== undefined && ep.t_end !== null ? Number(ep.t_end) : hs.t_end;
    if (tEnd !== null && tEnd !== undefined && Number.isFinite(Number(tEnd))) {
      const m = el("div", { className: "tick endpoint", title: `Mérés vége · ${fmtT(Number(tEnd))}` });
      m.style.left = pct(Number(tEnd));
      tl.appendChild(m);
    }
  }
  updatePlayhead();
}

function updatePlayhead() {
  if (!rv.cur) return;
  const t = $("vidReview").currentTime || 0;
  $("revPlayhead").style.left = `${Math.min(100, (t / reviewSpan()) * 100)}%`;
  $("outRevTime").textContent = fmtT(t);
}

// A simple 2D ladder: rungs along its length, slips pinned where the analysis placed them (moving camera or markers).
function updateBeepDelta() {
  const s = Number($("inpBeepStart").value);
  const e = Number($("inpBeepStop").value);
  const cut = Number($("inpRevBeepCutoff").value) || 30;
  const ok = Number.isFinite(s) && Number.isFinite(e) && s >= 0 && e > s && $("inpBeepStart").value !== "" && $("inpBeepStop").value !== "";
  $("btnBeepApply").disabled = !ok || !(rv.cur && rv.cur.kind === "hotpad");
  if (!ok) {
    $("outBeepDelta").textContent = "—";
    return;
  }
  const raw = e - s;
  const eff = Math.min(raw, cut);
  $("outBeepDelta").textContent = raw >= cut ? `${eff.toFixed(2)} s (cutoff: ${cut.toFixed(0)} s)` : `${eff.toFixed(2)} s`;
}

function jumpAndListenBeep(t) {
  const v = $("vidReview");
  if (!rv.src) return;
  v.playbackRate = 1;
  seekReview(Math.max(0, t - 0.35), t + 0.75);
}

function drawBeepWave(scan) {
  const c = $("cnvBeepWave");
  if (!c) return;
  const env = scan && Array.isArray(scan.envelope) ? scan.envelope : [];
  if (!env.length) {
    c.classList.add("hidden");
    return;
  }
  c.classList.remove("hidden");
  const w = Math.max(300, c.clientWidth || 600);
  const h = 54;
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, w, h);

  const dur = Math.max(scan.duration_s || reviewSpan() || 1, 1);
  const t0 = Number($("inpBeepStart").value);
  const t1 = Number($("inpBeepStop").value);
  if (Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0) {
    const x0 = Math.max(0, (t0 / dur) * w);
    const x1 = Math.min(w, (t1 / dur) * w);
    ctx.fillStyle = "rgba(34, 197, 94, 0.14)";
    ctx.fillRect(x0, 0, Math.max(2, x1 - x0), h);
  }

  const cs = getComputedStyle(document.documentElement);
  const dimCol = cs.getPropertyValue("--line-strong").trim() || "#64748b";
  const barW = Math.max(1.5, w / env.length);
  env.forEach((v, idx) => {
    const bh = Math.max(2, v * (h - 14));
    ctx.fillStyle = v >= 0.45 ? "#f59e0b" : dimCol;
    ctx.fillRect((idx / env.length) * w, h - bh - 4, Math.max(1, barW - 1), bh);
  });

  for (const b of scan.beeps || []) {
    const x = Math.max(2, Math.min(w - 2, (b.t_start / dur) * w));
    ctx.strokeStyle = "#ef4444";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x, 2);
    ctx.lineTo(x, h - 2);
    ctx.stroke();
  }
}

function renderHotpadEndpointPanel() {
  const panel = $("hotpadEndpointPanel");
  if (!panel) return;
  const isHp = Boolean(rv.cur && rv.cur.kind === "hotpad");
  panel.classList.toggle("hidden", !isHp);
  if (!isHp) return;

  const hs = rv.cur.hotpad_summary || {};
  const ep = rv.cur.hotpad_endpoint || null;
  const t0 = ep && ep.t_start !== undefined ? ep.t_start : hs.t0;
  if (t0 !== null && t0 !== undefined && Number.isFinite(Number(t0))) $("inpHpStart").value = Number(t0).toFixed(2);
  else $("inpHpStart").value = "0.00";
  if (ep && ep.cutoff_s) $("inpHpCutoff").value = Number(ep.cutoff_s);

  const badge = $("hpEpBadge");
  const lat = hs.animal_time_s;
  const rx = (ep && ep.censored) || hs.cutoff_reached
    ? "Cutoff"
    : ((ep && ep.event_label) || hs.nociceptive_type || hs.source || "automatikus");
  if (lat !== null && lat !== undefined) {
    const manual = !ep && hs.needs_decision ? " · kézi döntés kell" : "";
    badge.textContent = `${Number(lat).toFixed(2)} s · ${rx}${manual}`;
    badge.className = manual ? "beep-summary-pill" : "beep-summary-pill ok";
  } else {
    badge.textContent = "Még nincs végpont választva";
    badge.className = "beep-summary-pill";
  }
}

async function saveHotpadEndpoint({ t_end = null, censored = false, event_id = "", event_code = "", event_label = "" }) {
  if (!rv.cur || rv.cur.kind !== "hotpad") return;
  const tStart = Number($("inpHpStart").value);
  const cutoffS = Number($("inpHpCutoff").value) || 30;
  if (!Number.isFinite(tStart) || tStart < 0) {
    setStatus("stHpEndpoint", "Adj meg érvényes kezdőidőt (t0).", "error");
    return;
  }
  try {
    const d = await (await api("/api/review/hotpad/endpoint", {
      method: "PUT",
      body: JSON.stringify({
        folder: rv.cur.folder,
        t_start: tStart,
        t_end,
        cutoff_s: cutoffS,
        censored,
        event_id,
        event_code,
        event_label,
        reviewer: $("inpReviewer") ? $("inpReviewer").value.trim() : "",
      }),
    })).json();
    rv.cur = d;
    rv.decisions = { ...d.decisions };
    rv.added = d.added.map((a) => ({ ...a }));
    rv.types = { ...(d.types || {}) };
    rv.codeOptions = d.code_options || [];
    renderReview();
    renderReviewSubjects();
    renderHotpadEndpointPanel();
    renderHotpadBeepPanel();
    const ap = d.endpoint_applied || {};
    const msg = ap.censored
      ? `Végpont mentve: ${Number(ap.latency_s || cutoffS).toFixed(2)} s (Cutoff elérve).`
      : `Végpont mentve: ${Number(ap.latency_s || 0).toFixed(2)} s (${ap.event_label || "kézi időpont"}).`;
    setStatus("stHpEndpoint", msg, "ok");
  } catch (err) {
    setStatus("stHpEndpoint", err.message, "error");
  }
}

function bindHotpadEndpoint() {
  if (!$("btnHpEndNow")) return;
  $("btnHpEndNow").addEventListener("click", () => {
    const t = Number(($("vidReview").currentTime || 0).toFixed(2));
    saveHotpadEndpoint({ t_end: t, censored: false, event_label: "Kézi végpont" });
  });
  $("btnHpCutoff").addEventListener("click", () => {
    saveHotpadEndpoint({ t_end: null, censored: true, event_label: "Cutoff" });
  });
  $("btnHpStartNow").addEventListener("click", () => {
    const curT = Number(($("vidReview").currentTime || 0).toFixed(2));
    $("inpHpStart").value = curT.toFixed(2);
    const ep = rv.cur && rv.cur.hotpad_endpoint;
    const hs = rv.cur && rv.cur.hotpad_summary;
    const existingEnd = (ep && ep.t_end !== undefined && ep.t_end !== null) ? Number(ep.t_end) : (hs && hs.t_end !== null ? Number(hs.t_end) : null);
    if (ep && ep.censored) {
      saveHotpadEndpoint({ t_end: null, censored: true, event_label: "Cutoff" });
    } else if (existingEnd !== null && Number.isFinite(existingEnd) && existingEnd > curT) {
      saveHotpadEndpoint({
        t_end: existingEnd,
        censored: false,
        event_id: (ep && ep.event_id) || "",
        event_code: (ep && ep.event_code) || "",
        event_label: (ep && ep.event_label) || "Kézi végpont",
      });
    } else {
      setStatus("stHpEndpoint", `Kezdés (t0) beállítva: ${curT.toFixed(2)} s — válaszd ki a végpontot.`);
    }
  });
}

function renderHotpadBeepPanel() {
  const fold = $("hotpadBeepFold");
  const panel = $("hotpadBeepPanel");
  if (!panel) return;
  const isHp = Boolean(rv.cur && rv.cur.kind === "hotpad");
  if (fold) fold.classList.toggle("hidden", !isHp);
  panel.classList.toggle("hidden", !isHp);
  if (!isHp) return;

  const hs = rv.cur.hotpad_summary || {};
  if (fold) {
    fold.open = Boolean(rv.cur.beep_cache || hs.source === "HANG_CSIPPANAS");
  }
  const pill = $("beepCurrentSummary");
  if (hs.animal_time_s !== null && hs.animal_time_s !== undefined) {
    const srcLbl = hs.source === "HANG_CSIPPANAS" ? "hang csippanás" : (hs.source || "videó");
    pill.textContent = `${Number(hs.animal_time_s).toFixed(2)} s (${srcLbl})`;
    pill.className = "beep-summary-pill ok";
  } else {
    pill.textContent = hs.warning || "Nincs még mért idő";
    pill.className = "beep-summary-pill";
  }

  const scan = rv.cur.beep_cache || null;
  const sug = (scan && scan.suggestion) || {};
  if (hs.t0 !== null && hs.t0 !== undefined) $("inpBeepStart").value = Number(hs.t0).toFixed(2);
  else if (sug.t_start !== null && sug.t_start !== undefined) $("inpBeepStart").value = Number(sug.t_start).toFixed(2);
  else $("inpBeepStart").value = "";

  if (hs.t_end !== null && hs.t_end !== undefined) $("inpBeepStop").value = Number(hs.t_end).toFixed(2);
  else if (sug.t_stop !== null && sug.t_stop !== undefined) $("inpBeepStop").value = Number(sug.t_stop).toFixed(2);
  else $("inpBeepStop").value = "";

  $("btnBeepScan").disabled = !rv.cur.video;
  const chips = $("beepChips");
  chips.innerHTML = "";
  if (scan && Array.isArray(scan.beeps)) {
    if (!scan.beeps.length) {
      setStatus("stBeep", sug.note || "Nincs csippanás. Csökkentsd a küszöböt, vagy add meg kézzel az időket.", "error");
    } else {
      setStatus("stBeep", sug.note || `${scan.beeps.length} csippanás felismerve.`, "ok");
    }
    const curS = Number($("inpBeepStart").value);
    const curE = Number($("inpBeepStop").value);
    scan.beeps.forEach((b, idx) => {
      const chip = el("div", { className: "beep-chip" });
      if (Number.isFinite(curS) && Math.abs(curS - b.t_start) < 0.08) chip.classList.add("selected-start");
      if (Number.isFinite(curE) && Math.abs(curE - b.t_start) < 0.08) chip.classList.add("selected-stop");
      const playBtn = el("button", { type: "button", className: "beep-chip-play", title: "Ugrás ide és lejátszás hanggal" });
      playBtn.append(
        el("strong", { textContent: `#${idx + 1} · ${b.t_start.toFixed(2)} s` }),
        el("span", { className: "beep-chip-meta", textContent: `${Math.round(b.freq_hz)} Hz · ${Math.round(b.snr_db)} dB` }),
      );
      playBtn.addEventListener("click", () => jumpAndListenBeep(b.t_start));
      const bStart = el("button", { type: "button", className: "btn btn-quiet btn-xs", textContent: "Kezdés" });
      bStart.addEventListener("click", () => {
        $("inpBeepStart").value = b.t_start.toFixed(2);
        updateBeepDelta();
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
      });
      const bStop = el("button", { type: "button", className: "btn btn-quiet btn-xs", textContent: "Vég" });
      bStop.addEventListener("click", () => {
        $("inpBeepStop").value = b.t_start.toFixed(2);
        updateBeepDelta();
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
      });
      chip.append(playBtn, bStart, bStop);
      chips.appendChild(chip);
    });
  } else {
    setStatus("stBeep", "");
  }
  drawBeepWave(scan);
  updateBeepDelta();
}

function renderHotpadBeepChipsSelection() {
  const scan = rv.cur && rv.cur.beep_cache;
  if (!scan || !Array.isArray(scan.beeps)) return;
  const curS = Number($("inpBeepStart").value);
  const curE = Number($("inpBeepStop").value);
  const nodes = $("beepChips").querySelectorAll(".beep-chip");
  scan.beeps.forEach((b, idx) => {
    const ch = nodes[idx];
    if (!ch) return;
    ch.classList.toggle("selected-start", Number.isFinite(curS) && Math.abs(curS - b.t_start) < 0.08);
    ch.classList.toggle("selected-stop", Number.isFinite(curE) && Math.abs(curE - b.t_start) < 0.08);
  });
}

function renderLadderStrip() {
  const svg = $("revLadder");
  const lad = rv.cur.ladder;
  const pins = reviewEvents().filter((e) => e.pos_mm !== null && e.pos_mm !== undefined);
  const show = lad && lad.length_mm && pins.length;
  svg.classList.toggle("hidden", !show);
  if (!show) return;
  const W = 1000;
  const L = lad.length_mm;
  const x = (mm) => 20 + (mm / L) * (W - 40);
  const n = lad.rungs || 0;
  let out = `<line x1="${x(0)}" y1="26" x2="${x(L)}" y2="26" stroke="var(--line-strong)" stroke-width="2"/>`;
  out += `<line x1="${x(0)}" y1="46" x2="${x(L)}" y2="46" stroke="var(--line-strong)" stroke-width="2"/>`;
  const rungMM = lad.rung_mm && lad.rung_mm.length ? lad.rung_mm : [...Array(n).keys()].map((i) => (L / Math.max(1, n - 1)) * i);
  for (const mm of rungMM) {
    const xx = x(mm);
    out += `<line x1="${xx}" y1="26" x2="${xx}" y2="46" stroke="var(--text-dim)" stroke-width="1"/>`;
  }
  for (const mm of [lad.start_mm, lad.end_mm]) if (mm !== null && mm !== undefined) out += `<line x1="${x(mm)}" y1="14" x2="${x(mm)}" y2="58" stroke="var(--accent)" stroke-width="2"/>`;
  reviewEvents().forEach((e, i) => {
    if (e.pos_mm === null || e.pos_mm === undefined) return;
    const dec = rv.decisions[e.id];
    const col = dec === "ok" ? "var(--ok)" : dec === "no" ? "var(--text-dim)" : "var(--warn)";
    out += `<circle cx="${x(e.pos_mm)}" cy="36" r="${i === rv.idx ? 8 : 6}" fill="${col}" stroke="var(--bg, #000)" stroke-width="1.5"><title>Run ${escHtml(e.run)} · ${escHtml(e.code || e.label)}</title></circle>`;
  });
  svg.setAttribute("viewBox", `0 0 ${W} 64`);
  svg.innerHTML = out;
}

function seekReview(from, until) {
  const v = $("vidReview");
  if (!rv.src) return;
  v.currentTime = Math.max(0, from);
  rv.stopAt = until;
  v.play().catch(() => {});
}

function gotoEvent(i) {
  const evs = reviewEvents();
  if (!evs.length) return;
  rv.idx = Math.max(0, Math.min(evs.length - 1, i));
  const e = evs[rv.idx];
  renderReview();
  const row = $("tblRevEvents").tBodies[0].rows[rv.idx];
  if (row) row.scrollIntoView({ block: "nearest" });
  seekReview(e.t - 1.5, (e.end || e.t) + 1.5);
}

/* B: jump to the undecided event the engine was least sure about (only events that carry a confidence). */
function gotoLeastConfident() {
  const evs = reviewEvents();
  let best = -1;
  evs.forEach((ev, i) => {
    if (rv.decisions[ev.id] || ev.conf === null || ev.conf === undefined) return;
    if (best < 0 || ev.conf < evs[best].conf) best = i;
  });
  if (best < 0) {
    setStatus("stReview", "Nincs döntetlen, megbízhatósággal rendelkező esemény.", "");
    return;
  }
  gotoEvent(best);
  setStatus("stReview", `Legbizonytalanabb nyitott esemény: ${(evs[best].conf * (evs[best].conf <= 1 ? 100 : 1)).toFixed(0)} %`, "");
}

function decide(i, v) {
  const e = reviewEvents()[i];
  if (!e) return;
  pushUndo();
  rv.decisions[e.id] = rv.decisions[e.id] === v ? undefined : v;
  if (!rv.decisions[e.id]) delete rv.decisions[e.id];
  rv.idx = i;
  renderReview();
  saveReview();
}

const saveReview = debounce(async () => {
  if (!rv.cur) return;
  const badge = $("revSaveBadge");
  badge.textContent = "Mentés…";
  delete badge.dataset.state;
  const reviewer = $("inpReviewer").value.trim();
  try {
    const validation = !!rv.cur.validation;
    const d = await (await api(validation ? "/api/review/validation/subject" : "/api/review/subject", {
      method: "PUT",
      body: JSON.stringify(validation
        ? { folder: rv.cur.folder, marks: rv.added, complete: $("chkValComplete").checked, reviewer,
            latency_s: rv.cur.kind === "hotpad" && $("inpValLatency").value !== "" ? Number($("inpValLatency").value) : null }
        : { folder: rv.cur.folder, decisions: rv.decisions, added: rv.added, types: rv.types, reviewer, blind: rv.blind }),
    })).json();
    if (validation) { loadValidationSample(); offerNextVideo(d); }
    const row = rv.subjects.find((x) => x.folder === d.folder);
    if (row && !validation) Object.assign(row, d.summary);
    renderReviewSubjects();
    badge.textContent = "Mentve";
    badge.dataset.state = "saved";
    setStatus("stReview", `Mentve ${new Date().toLocaleTimeString("hu-HU", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`, "ok");
  } catch (err) {
    badge.textContent = "Hiba";
    setStatus("stReview", err.message, "error");
  }
}, 400);

function runAt(t) {
  const r = rv.cur.runs.find((x) => t >= x.start - 0.5 && t <= x.end + 0.5);
  return r ? r.run : 0;
}

function setReviewSpeed(speed) {
  const v = $("vidReview");
  for (const b of document.querySelectorAll(".speed button")) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.speed) === speed));
  }
  v.playbackRate = speed;
}

function gotoNextUnreviewed() {
  const evs = reviewEvents();
  if (!evs.length) return;
  const start = Math.max(0, rv.idx + 1);
  for (let off = 0; off < evs.length; off += 1) {
    const i = (start + off) % evs.length;
    if (!rv.decisions[evs[i].id]) {
      gotoEvent(i);
      return;
    }
  }
  setStatus("stReview", "Minden esemény ellenőrizve.", "ok");
}

function gotoSuspect(dir) {
  const suspects = (ps.data && ps.data.analysis && ps.data.analysis.suspects) || [];
  if (!suspects.length) return;
  if (rv.suspectIdx < 0 || rv.suspectIdx >= suspects.length) {
    rv.suspectIdx = dir >= 0 ? 0 : suspects.length - 1;
  } else {
    rv.suspectIdx = (rv.suspectIdx + dir + suspects.length) % suspects.length;
  }
  const s = suspects[rv.suspectIdx];
  seekReview(s.t - 1.2, s.t + 1.2);
  setStatus("stPose", `${rv.suspectIdx + 1}/${suspects.length}: ${s.label} (${fmtT(s.t)})`);
}

function gotoSubjectOffset(delta) {
  const rows = visibleReviewSubjects();
  if (!rows.length || !rv.cur) return;
  const idx = rows.findIndex((x) => x.folder === rv.cur.folder);
  const next = idx < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, idx + delta));
  if (rows[next] && rows[next].folder !== rv.cur.folder) openReview(rows[next].folder);
}

function addManualEvent(code) {
  const v = $("vidReview");
  const t = Math.round((v.currentTime || 0) * 1000) / 1000;
  pushUndo();
  rv.added.push({ t, run: runAt(t), code, note: "" });
  rv.added.sort((a, b) => a.t - b.t);
  renderReview();
  saveReview();
}

function onReviewKey(e) {
  if ($("page-atnezes").classList.contains("hidden")) return;
  if (e.target.closest("input, select, textarea")) return;
  if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "z") {
    if (!rv.cur) return;
    e.preventDefault();
    undoReview();
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "?") {
    e.preventDefault();
    const dlg = $("dlgRevKeys");
    if (dlg.open) dlg.close();
    else if (dlg.showModal) dlg.showModal();
    return;
  }
  if (!rv.cur) return;
  const v = $("vidReview");
  const k = e.key.toLowerCase();
  if (e.shiftKey && e.key === "ArrowRight") {
    e.preventDefault();
    gotoSubjectOffset(1);
  } else if (e.shiftKey && e.key === "ArrowLeft") {
    e.preventDefault();
    gotoSubjectOffset(-1);
  } else if (k === " ") {
    e.preventDefault();
    rv.stopAt = null;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  } else if (k === "arrowright") {
    e.preventDefault();
    gotoEvent(rv.idx + 1);
  } else if (k === "arrowleft") {
    e.preventDefault();
    gotoEvent(rv.idx - 1);
  } else if (k === "u") {
    e.preventDefault();
    gotoNextUnreviewed();
  } else if (k === "b") {
    e.preventDefault();
    gotoLeastConfident();
  } else if (e.key === "[" || e.key === "]") {
    e.preventDefault();
    gotoSuspect(e.key === "]" ? 1 : -1);
  } else if ((e.key === "," || e.key === ".") && rv.src) {
    e.preventDefault();
    v.pause();
    const fps = (rv.cur && rv.cur.fps) || (ps.data && ps.data.pose && ps.data.pose.fps) || 30;
    v.currentTime = Math.max(0, v.currentTime + (e.key === "." ? 1 : -1) / fps);
  } else if (["1", "2", "3", "4"].includes(e.key)) {
    e.preventDefault();
    setReviewSpeed([0.25, 0.5, 1, 2][Number(e.key) - 1]);
  } else if ((k === "j" || k === "n") && rv.idx >= 0) {
    e.preventDefault();
    decide(rv.idx, k === "j" ? "ok" : "no");
    if (rv.idx < reviewEvents().length - 1) setTimeout(() => gotoEvent(rv.idx + 1), 250);
  } else if (k === "p") {
    e.preventDefault();
    setPoseVisible(!($("chkPoseShow") && $("chkPoseShow").checked));
  } else if (k === "s") {
    e.preventDefault();
    addManualEvent("KÉZI");
  } else if ((k === "f" || k === "h") && rv.cur.kind !== "hotpad") {
    e.preventDefault();
    addManualEvent(k === "f" ? "FOREPAW" : "HINDPAW");
  }
}

// ---- paw-depth threshold suggested from the review decisions ----
let thrData = null;

function thrRateText(r) {
  if (!r) return "";
  return ` (érzékenység ${Math.round(r.sensitivity * 100)}%, specificitás ${Math.round(r.specificity * 100)}%)`;
}

function renderThreshold(d) {
  thrData = d;
  const tb = $("tblThreshold").tBodies[0];
  tb.innerHTML = "";
  const units = Object.entries(d.units || {});
  if (!units.length) {
    const tr = el("tr");
    tr.appendChild(el("td", { colSpan: 7, textContent: "Még nincs átnézett mancshiba testhelyzet-adattal." }));
    tb.appendChild(tr);
  }
  for (const [unit, r] of units) {
    const tr = el("tr");
    const cur = `${r.in_use} ${unit}${r.in_use !== r.default ? "" : " (alapértelmezett)"}${thrRateText(r.in_use_rates)}`;
    const sug = r.suggested != null
      ? `${r.suggested} ${unit}${thrRateText(r.suggested_rates)}`
      : `Kevés adat (legalább ${d.min_each} megerősített és ${d.min_each} elvetett kell)`;
    const cvTxt = r.cv ? `${Math.round(r.cv.sensitivity * 100)}% / ${Math.round(r.cv.specificity * 100)}% (${r.cv.animals} állat, ${r.cv.folds} részre osztva)` : (r.suggested != null ? "kevés állat a keresztvalidációhoz" : "–");
    const val = r.validation;
    const vr = val && val.rates ? val.rates.suggested || val.rates.in_use : null;
    const valTxt = vr ? `precizitás ${pctTxt(vr.precision)}, recall ${pctTxt(vr.recall)} (${val.recordings} felvétel)` : "nincs pontozott minta";
    for (const t of [unit, r.real, r.rejected, cur, sug, cvTxt, valTxt]) tr.appendChild(el("td", { textContent: String(t) }));
    tb.appendChild(tr);
  }
  $("thrScope").textContent = `A javaslat csak a hangoló részből készül (${d.tuning_recordings} felvétel; a validációs minta ${d.validation_left_out} felvétele kimarad).`;
  $("btnThrApply").disabled = !units.some(([, r]) => r.suggested != null && r.suggested !== r.in_use);
}

async function loadThreshold() {
  try {
    renderThreshold(await (await api("/api/review/threshold")).json());
    setStatus("stThr", "");
  } catch (err) {
    setStatus("stThr", err.message, "error");
  }
}

async function saveThreshold(body, msg) {
  try {
    body.who = $("inpReviewer") ? $("inpReviewer").value.trim() : "";
    renderThreshold(await (await api("/api/review/threshold", { method: "PUT", body: JSON.stringify(body) })).json());
    setStatus("stThr", msg, "ok");
  } catch (err) {
    setStatus("stThr", err.message, "error");
  }
}

function bindThreshold() {
  if (!$("foldThreshold")) return;
  $("foldThreshold").addEventListener("toggle", () => { if ($("foldThreshold").open) loadThreshold(); });
  $("btnThrApply").addEventListener("click", () => {
    if (!thrData) return;
    const body = {};
    for (const [unit, r] of Object.entries(thrData.units || {})) {
      body[`depth_${unit}`] = r.suggested != null ? r.suggested : (thrData.current || {})[`depth_${unit}`] ?? null;
    }
    saveThreshold(body, "Mentve. A gyanús mancsbelépéseket mostantól ezzel a küszöbbel jelöli.");
  });
  $("btnThrReset").addEventListener("click", () => saveThreshold({ depth_mm: null, depth_px: null }, "Visszaállítva az alapértelmezett küszöbre."));
}

/* Agreement between reviewers (Cohen's kappa), shown only when an animal was reviewed by two different people. */
const KAPPA_WORDS = { poor: "gyenge", slight: "csekély", fair: "mérsékelt", moderate: "közepes", substantial: "jelentős", "almost perfect": "közel tökéletes" };

async function loadAgreement() {
  const box = $("secAgree");
  if (!box) return;
  try {
    const d = await (await api("/api/review/agreement")).json();
    box.classList.toggle("hidden", !d.subjects.length);
    if (!d.subjects.length) return;
    const o = d.overall;
    $("agreeSummary").textContent = o.kappa === null
      ? `${o.n} közös esemény, a kappa nem értelmezhető`
      : `κ = ${o.kappa.toFixed(2)} (${KAPPA_WORDS[o.label] || o.label}) · ${Math.round(o.observed * 100)} % egyezés · ${o.n} esemény`;
    const tbody = $("tblAgree").tBodies[0];
    tbody.innerHTML = "";
    for (const s of d.subjects) {
      const diffs = s.differences.map((x) => `${x.t.toFixed(2)} s`).join(", ");
      const tr = el("tr");
      for (const text of [s.animal, TEST_LABELS[s.test] || s.test, sessionLabel(s.session), s.reviewers.join(" / "), String(s.n),
        s.observed === null ? "–" : `${Math.round(s.observed * 100)} %`, s.kappa === null ? "–" : s.kappa.toFixed(2), diffs || "–"]) {
        tr.appendChild(el("td", { textContent: text }));
      }
      tbody.appendChild(tr);
    }
  } catch (_) { /* optional card */ }
}


/* Validation sample: random recordings scored without the detector's events, then compared with it. */
const CODE_NAMES = { PAW: "Mancs", FOREPAW: "Mellső láb", HINDPAW: "Hátsó láb", SLIP: "Megcsúszás", DEEP: "Mély lelépés", NOSE: "Orr", TAIL: "Farok" };
const pctTxt = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`);
const ciTxt = (v, ci) => (v === null || v === undefined ? "–" : `${pctTxt(v)}${ci ? ` (${pctTxt(ci[0])}–${pctTxt(ci[1])})` : ""}`);

async function loadValidationSample() {
  if (!$("secValSample")) return;
  loadValGuide();
  try {
    const d = await (await api("/api/review/validation/sample")).json();
    const tbody = $("tblValSample").tBodies[0];
    tbody.innerHTML = "";
    const done = d.items.filter((x) => x.complete_count >= 2).length;
    const one = d.items.filter((x) => x.complete_count === 1).length;
    $("valSummary").textContent = d.drawn ? `${done}/${d.items.length} kétszer, ${one} egyszer pontozva · mag ${d.seed}` : "még nincs kisorsolva";
    for (const it of d.items) {
      const tr = el("tr");
      const who = (it.scorers || []).map((x) => `${x.name}${x.complete ? " ✓" : ""}`).join(", ") || "–";
      const state = it.complete_count >= 2 ? "kész (2 pontozó)" : it.complete ? "kész (1 pontozó)" : "vár";
      for (const text of [`${it.animal}${it.kind === "hotpad" ? " (forrólap)" : ""}`, sessionLabel(it.session), it.group, String(it.marks), state, who]) {
        tr.appendChild(el("td", { textContent: text }));
      }
      const td = el("td");
      const b = el("button", { type: "button", className: "btn btn-quiet", textContent: "Pontozás" });
      b.addEventListener("click", () => openReview(it.folder, true));
      td.appendChild(b);
      if (it.complete_count >= 2 && it.kind !== "hotpad") {
        const adj = el("button", { type: "button", className: "btn btn-quiet", textContent: "Döntnök" });
        adj.addEventListener("click", () => openAdjudication(it.folder));
        td.appendChild(adj);
      }
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    const rep = await (await api("/api/review/validation")).json();
    const smp = rep.sample;
    if (smp && smp.scored_recordings) {
      const o = smp.overall.all;
      const parts = [`Szenzitivitás (recall) ${ciTxt(o.sensitivity, o.sensitivity_ci)} · precizitás ${ciTxt(o.precision, o.precision_ci)} (95% CI) · F1 ${pctTxt(o.f1)} · ${smp.scored_recordings} felvétel, ${o.tp + o.fn} kézi jelölés`];
      const sc = smp.scorers;
      if (sc && sc.recordings) {
        const k = sc.type_kappa.kappa;
        const icc = sc.count_icc.icc;
        parts.push(`Pontozók közt (${sc.recordings} felvétel): egyező jelölés F1 ${pctTxt(sc.f1)}, típus-κ ${k === null ? "–" : k.toFixed(2)}, ICC(2,1) ${icc === null ? "–" : icc.toFixed(2)}`);
      }
      for (const s of smp.by_scorer || []) parts.push(`Pontozó ${s.scorer} jelöléseihez (${s.recordings} felvétel): recall ${ciTxt(s.sensitivity, s.sensitivity_ci)}, precision ${ciTxt(s.precision, s.precision_ci)}`);
      const rf = smp.references;
      if (rf && rf.two_scorer_recordings) {
        if (rf.bounds) parts.push(`Két pontozónál a referencia: közös jelölések (metszet) recall ${pctTxt(rf.bounds.sensitivity[1])} / precision ${pctTxt(rf.bounds.precision[0])}; minden jelölés (unió) recall ${pctTxt(rf.bounds.sensitivity[0])} / precision ${pctTxt(rf.bounds.precision[1])}. A valódi érték e két határ között van.`);
        if (rf.adjudicated) parts.push(`Döntnökkel (${rf.adjudicated_recordings} felvétel): recall ${ciTxt(rf.adjudicated.sensitivity, rf.adjudicated.sensitivity_ci)}, precision ${ciTxt(rf.adjudicated.precision, rf.adjudicated.precision_ci)}`);
        if (rf.needs_adjudication) parts.push(`${rf.needs_adjudication} felvételen még nincs döntnöki döntés az eltérésekről.`);
      }
      const ba = smp.hotpad && smp.hotpad.bland_altman;
      if (ba && ba.n) parts.push(`Forrólap (motor − stopper, ${ba.n} állat): eltérés ${ba.bias.toFixed(2)} s${ba.loa_low === null ? "" : `, 95% LoA ${ba.loa_low.toFixed(2)}…${ba.loa_high.toFixed(2)} s`}`);
      if (smp.ai && smp.ai.recordings) parts.push(`AI-pontozó (${smp.ai.model}, ${smp.ai.recordings} felvétel; mintavétel: ${smp.ai.sampling || "ismeretlen"}) az emberi referenciához képest: recall ${ciTxt(smp.ai.recall, smp.ai.sensitivity_ci)}, precision ${ciTxt(smp.ai.precision, smp.ai.precision_ci)}, F1 ${pctTxt(smp.ai.f1)}`);
      if (smp.ai && smp.ai.truncated) parts.push(`AI-pontozó: ${smp.ai.truncated} felvételt kihagytunk, mert a hosszuk miatt nem nézte végig.`);
      parts.push(`Motor ${smp.engine || "?"}`);
      const rep = $("valReport");
      rep.textContent = "";
      for (const t of parts) rep.appendChild(el("div", { textContent: t }));
      const cb = $("tblValCat").tBodies[0];
      cb.innerHTML = "";
      for (const c of smp.by_category || []) {
        const tr = el("tr");
        for (const text of [CODE_NAMES[c.category] || c.category, c.tp, c.fp, c.fn, pctTxt(c.precision), pctTxt(c.recall), pctTxt(c.f1)]) tr.appendChild(el("td", { textContent: String(text) }));
        cb.appendChild(tr);
      }
      $("wrapValCat").classList.toggle("hidden", !(smp.by_category || []).length);
    } else {
      $("valReport").textContent = "";
      $("wrapValCat").classList.add("hidden");
    }
  } catch (_) { /* optional card */ }
}

let adjFolder = "";

async function openAdjudication(folder) {
  adjFolder = folder;
  const d = await (await api(`/api/review/validation/adjudication?folder=${encodeURIComponent(folder)}`)).json();
  const box = $("valAdjList");
  box.innerHTML = "";
  const decided = (d.adjudication && d.adjudication.decisions) || {};
  if (!d.disagreements.length) box.appendChild(el("div", { textContent: "Nincs eltérő jelölés: a két pontozó ugyanazt jelölte." }));
  for (const m of d.disagreements) {
    const lab = el("label", { className: "check-line" });
    const cb = el("input", { type: "checkbox" });
    cb.dataset.key = m.key;
    cb.checked = decided[m.key] === true;
    lab.append(cb, ` ${m.t.toFixed(2)} s · ${CODE_NAMES[m.code] || m.code} (${m.run ? `${m.run}. futás` : "futás ?"})`);
    box.appendChild(lab);
  }
  $("wrapValAdj").classList.remove("hidden");
}

async function saveAdjudication() {
  const decisions = {};
  document.querySelectorAll("#valAdjList input[type=checkbox]").forEach((c) => { decisions[c.dataset.key] = c.checked; });
  try {
    await api("/api/review/validation/adjudication", { method: "PUT", body: JSON.stringify({
      folder: adjFolder, decisions, complete: true, adjudicator: ($("inpReviewer") && $("inpReviewer").value.trim()) || "" }) });
    setStatus("stValAdj", "Mentve.", "ok");
    loadValidationSample();
  } catch (err) {
    setStatus("stValAdj", err.message, "error");
  }
}

function bindValidationSample() {
  if ($("btnValAiAll")) $("btnValAiAll").addEventListener("click", runAiAll);
  if ($("btnValAdjSave")) $("btnValAdjSave").addEventListener("click", saveAdjudication);
  if ($("btnValDraw")) {
    $("btnValDraw").addEventListener("click", async () => {
      const seed = $("inpValSeed").value.trim();
      const body = { share: Number($("selValShare").value), who: ($("inpReviewer") && $("inpReviewer").value.trim()) || "" };
      if (seed) body.seed = Number(seed);
      try {
        await api("/api/review/validation/sample", { method: "POST", body: JSON.stringify(body) });
        setStatus("stValSample", "Kisorsolva.", "ok");
        loadValidationSample();
      } catch (err) {
        setStatus("stValSample", err.message, "error");
      }
    });
  }
  if ($("chkValComplete")) $("chkValComplete").addEventListener("change", () => saveReview());
  if ($("inpValLatency")) $("inpValLatency").addEventListener("input", () => saveReview());
}


/* Guided scoring: one panel says what to do now, one button does it. */
let valGuide = null;
const VAL_MARK = { done: "✓", todo: "▶", wait: "○", opt: "+" };

async function loadValGuide() {
  if (!$("valGuide")) return;
  const who = ($("inpReviewer") && $("inpReviewer").value.trim()) || "";
  try {
    valGuide = await (await api(`/api/review/validation/guide?reviewer=${encodeURIComponent(who)}`)).json();
  } catch (_) { return; }
  const g = valGuide;
  const ol = $("valSteps");
  ol.innerHTML = "";
  for (const st of g.steps) {
    const li = el("li", { className: `val-${st.state}${st.key === g.current ? " val-current" : ""}` });
    li.appendChild(el("span", { className: "val-mark", textContent: VAL_MARK[st.state] || "○" }));
    const box = el("div");
    box.appendChild(el("div", { className: "val-step-title", textContent: st.title }));
    if (st.text) box.appendChild(el("div", { className: "val-step-text", textContent: st.text }));
    if (st.key === g.current && st.detail) box.appendChild(el("div", { className: "val-step-text", textContent: st.detail }));
    li.appendChild(box);
    ol.appendChild(li);
  }
  const go = $("btnValGuideGo");
  const act = valGuideAction(g);
  $("valGuideNow").textContent = act.headline;
  go.textContent = act.label;
  go.classList.toggle("hidden", !act.run);
  go.onclick = act.run;
  const ai = $("btnValAiAll");
  ai.classList.toggle("hidden", !(g.total && g.ai_todo.length));
  ai.disabled = !g.ai_ready;
  ai.title = g.ai_ready ? "" : "Előbb állítsd be az AI API-kulcsot a Beállításokban.";
}

function valGuideAction(g) {
  switch (g.current) {
    case "draw":
      return { headline: "1. lépés: sorsold ki a pontozandó felvételeket.", label: "Minta kisorsolása (10%)", run: async () => {
        try {
          await api("/api/review/validation/sample", { method: "POST", body: JSON.stringify({ share: 0.1, who: ($("inpReviewer") && $("inpReviewer").value.trim()) || "" }) });
          loadValidationSample();
        } catch (err) { setStatus("stValSample", err.message, "error"); }
      } };
    case "me":
      return { headline: "Ki fog pontozni? Válaszd ki a profilodat, a pontozás a nevedhez kötődik.", label: "Profil kiválasztása", run: () => openProfileDialog() };
    case "score": {
      const next = g.mine_todo[0];
      return { headline: `${g.reviewer}, még ${g.mine_todo.length} videó vár rád (${g.mine_done}/${g.assigned == null ? g.total : g.assigned} kész).`, label: `Következő videó: ${next.label}`, run: () => openReview(next.folder, true) };
    }
    case "second":
      return { headline: `A te részed kész. Most egy MÁSIK embernek kell ugyanezt megcsinálnia a saját profiljával (eddig: ${g.humans.join(", ") || "senki"}).`, label: "Profil váltása", run: () => openProfileDialog() };
    case "adjudicate": {
      const a = g.adjudicate[0];
      if (!a) return { headline: `${g.adjudicate_all} felvételen eltér a két pontozó. Az eltéréseket egy harmadik embernek kell eldöntenie (nem annak, aki pontozott).`, label: "Profil váltása", run: () => openProfileDialog() };
      return { headline: `Döntnöki lépés: ${g.adjudicate.length} felvételen eltér a két pontozó jelölése.`, label: `Eltérések eldöntése: ${a.label}`, run: () => { openAdjudication(a.folder); $("wrapValAdj").scrollIntoView({ behavior: "smooth" }); } };
    }
    default:
      return { headline: "Kész: a pontozás lezárult, a riport lent látható.", label: "", run: null };
  }
}

function offerNextVideo(d) {
  const b = $("btnValNextVideo");
  if (!b) return;
  loadValGuide().then(() => {
    const todo = (valGuide && valGuide.mine_todo) || [];
    const next = todo.find((x) => x.folder !== d.folder);
    b.classList.toggle("hidden", !(d.complete && next));
    b.textContent = next ? `Kész, következő videó: ${next.label}` : "Kész, következő videó";
    b.onclick = () => openReview(next.folder, true);
  });
}

async function runAiAll() {
  const g = valGuide;
  if (!g || !g.ai_todo.length) return;
  let consent = false;
  let done = 0;
  let cut = 0;
  $("btnValAiAll").disabled = true;
  try {
    for (const it of g.ai_todo) {
      setStatus("stValAi", `AI pontoz: ${done}/${g.ai_todo.length} (${it.label}), ez videónként percekig tarthat…`, "");
      let res = await (await api("/api/review/validation/ai", { method: "POST", body: JSON.stringify({ folder: it.folder, confirm_upload: consent }) })).json();
      if (res.needs_consent) {
        if (!(await confirmDialog(`${res.message}\n\nFolytassam?`, { ok: "Küldés" }))) { setStatus("stValAi", "Megszakítva, semmi sem lett elküldve.", ""); return; }
        consent = true;
        res = await (await api("/api/review/validation/ai", { method: "POST", body: JSON.stringify({ folder: it.folder, confirm_upload: true }) })).json();
      }
      done += 1;
      if (res.truncated) cut += 1;
    }
    setStatus("stValAi", cut ? `Kész: ${done - cut} videót végignézett, ${cut} túl hosszú volt, ezeket a riport kihagyja.` : `Kész: az AI ${done} videót végignézett.`, cut ? "warn" : "ok");
  } catch (err) {
    setStatus("stValAi", err.message, "error");
  } finally {
    await loadValGuide();
    loadValidationSample();
  }
}
