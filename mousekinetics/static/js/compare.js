/* MouseKinetics Studio UI: Review: split-screen compare.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- split-screen compare */
const cmp = { open: false, left: null, right: null, poseL: null, poseR: null, srcL: "", srcR: "", speed: 0.5, raf: 0, groups: {} };

function sessionOrderIdx(key) {
  const sessions = (state.project && state.project.sessions) || [];
  const i = sessions.findIndex((s) => s.key === key);
  return i < 0 ? 999 : i;
}

function effectiveFaultsCount(sub) {
  if (!sub) return 0;
  const dec = sub.decisions || {};
  const evs = sub.events || [];
  const ok = evs.filter((e) => dec[e.id] === "ok").length;
  const no = evs.filter((e) => dec[e.id] === "no").length;
  const added = (sub.added || []).length;
  return (ok || no || added) ? (ok + added) : evs.length;
}

function videoSrcForSubject(d) {
  if (!d || !d.video) return { src: "", note: "A videó nem található." };
  if (d.preview_ready) return { src: `/api/review/video?folder=${encodeURIComponent(d.folder)}&preview=1`, note: "" };
  if (d.video_playable) return { src: `/api/review/video?folder=${encodeURIComponent(d.folder)}`, note: "" };
  return { src: "", note: d.preview_state === "fut" ? "Az előnézet készül…" : "Ehhez a videóhoz még nincs böngészős előnézet (nyisd meg lent az Ellenőrzésben)." };
}

function cmpSubjectSpan(sub) {
  if (!sub) return 60;
  const ts = [...(sub.events || []).map((e) => e.t), ...(sub.runs || []).flatMap((r) => [r.start, r.end]), ...(sub.added || []).map((a) => a.t)];
  const dur = ts.length ? Math.max(...ts) + 5 : 60;
  return Math.max(dur, 1);
}

function cmpOffset(side) {
  const sub = side === "L" ? cmp.left : cmp.right;
  if ($("chkCmpAlignRun").checked && sub && sub.runs && sub.runs.length) {
    return Math.max(0, sub.runs[0].start - 0.5);
  }
  return 0;
}

function cmpSpan() {
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  const dL = (Number.isFinite(vL.duration) && vL.duration > 0) ? vL.duration : cmpSubjectSpan(cmp.left);
  const dR = (Number.isFinite(vR.duration) && vR.duration > 0) ? vR.duration : cmpSubjectSpan(cmp.right);
  return Math.max(1, dL - cmpOffset("L"), dR - cmpOffset("R"));
}

function drawPoseOverlayFor(v, cv, poseData, showPose) {
  const ctx = cv.getContext("2d");
  const r = videoRectFor(v, poseData);
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(r.W * dpr) || cv.height !== Math.round(r.H * dpr)) {
    cv.width = Math.round(r.W * dpr);
    cv.height = Math.round(r.H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.W, r.H);
  if (!showPose || !poseData || !poseData.pose) return;
  const i = poseFrameIndexFor(poseData, v.currentTime || 0);
  if (i < 0) return;
  const sz = poseDrawSizes();
  drawSkeletonFor(ctx, posePointsFor(poseData, i), poseData.bones, (p) => [r.x + p.x * r.s, r.y + p.y * r.s], { r: sz.cmpR, width: sz.cmpW });
}

function drawCompare() {
  const showPose = $("chkCmpPose").checked;
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  drawPoseOverlayFor(vL, $("cnvCmpL"), cmp.poseL, showPose);
  drawPoseOverlayFor(vR, $("cnvCmpR"), cmp.poseR, showPose);
  drawDepthChartFor($("cnvCmpDepthL"), cmp.poseL, vL.currentTime || 0, cmpSubjectSpan(cmp.left));
  drawDepthChartFor($("cnvCmpDepthR"), cmp.poseR, vR.currentTime || 0, cmpSubjectSpan(cmp.right));
}

function updateCompareUI() {
  const vL = $("vidCmpL");
  const vR = $("vidCmpR");
  const relL = Math.max(0, (vL.currentTime || 0) - cmpOffset("L"));
  const relR = Math.max(0, (vR.currentTime || 0) - cmpOffset("R"));
  const rel = cmp.srcL ? relL : relR;
  const span = cmpSpan();
  $("rngCmpSync").value = String(Math.round(Math.max(0, Math.min(1, rel / span)) * 1000));
  $("outCmpTime").textContent = fmtT(rel);
  drawCompare();
}

function cmpLoop() {
  updateCompareUI();
  if (!$("vidCmpL").paused || !$("vidCmpR").paused) {
    cmp.raf = requestAnimationFrame(cmpLoop);
  }
}

function pauseCompare() {
  $("vidCmpL").pause();
  $("vidCmpR").pause();
  cancelAnimationFrame(cmp.raf);
  setLabel($("btnCmpPlay"), "Lejátszás");
}

function seekCompare(relT) {
  const tRel = Math.max(0, Math.min(cmpSpan(), relT));
  if (cmp.srcL) $("vidCmpL").currentTime = cmpOffset("L") + tRel;
  if (cmp.srcR) $("vidCmpR").currentTime = cmpOffset("R") + tRel;
  updateCompareUI();
}

function renderCompareDelta() {
  const box = $("cmpDelta");
  if (!cmp.left || !cmp.right) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const fL = effectiveFaultsCount(cmp.left);
  const fR = effectiveFaultsCount(cmp.right);
  const cards = [
    { label: "Lábhibák (érvényes)", a: fL, b: fR, unit: "db", lowerBetter: true },
    { label: "Futások", a: cmp.left.runs.length, b: cmp.right.runs.length, unit: "db", neutral: true },
  ];
  const ovL = cmp.poseL && cmp.poseL.analysis && cmp.poseL.analysis.overall;
  const ovR = cmp.poseR && cmp.poseR.analysis && cmp.poseR.analysis.overall;
  if (ovL && ovR) {
    for (const [key, label, unit, lowerBetter] of [
      ["Max_Mancs_Melyseg_mm", "Max. mancs-mélység", "mm", true],
      ["Gerinc_Szog_fok", "Gerincszög", "°", false],
      ["Lepeshossz_mm", "Lépéshossz", "mm", false],
      ["Poz_Sebesseg_cm_mp", "Póz-sebesség", "cm/s", false],
    ]) {
      if (ovL[key] !== null && ovL[key] !== undefined && ovR[key] !== null && ovR[key] !== undefined) {
        cards.push({ label, a: Number(ovL[key]), b: Number(ovR[key]), unit, lowerBetter });
      }
    }
  }
  box.innerHTML = "";
  for (const c of cards) {
    const card = el("div", { className: "compare-delta-card" });
    card.appendChild(el("span", { className: "compare-delta-label", textContent: c.label }));
    const row = el("div", { className: "compare-delta-vals" });
    const diff = Math.round((c.b - c.a) * 100) / 100;
    const sign = diff > 0 ? "+" : "";
    let cls = "delta-neutral";
    if (!c.neutral && diff !== 0) {
      const improved = c.lowerBetter ? diff < 0 : diff > 0;
      cls = improved ? "delta-better" : "delta-worse";
    }
    const fmtV = (v) => String(v).replace(".", ",");
    row.append(
      el("span", { textContent: `${fmtV(c.a)} → ${fmtV(c.b)} ${c.unit}` }),
      el("span", { className: `compare-delta-pill ${cls}`, textContent: `${sign}${fmtV(diff)} ${c.unit}` }),
    );
    card.appendChild(row);
    box.appendChild(card);
  }
  box.classList.remove("hidden");
}

async function loadCompareSide(side, folder) {
  if (!folder) return;
  const isL = side === "L";
  const v = $(isL ? "vidCmpL" : "vidCmpR");
  const noVid = $(isL ? "noVidCmpL" : "noVidCmpR");
  try {
    const [d, p] = await Promise.all([
      api(`/api/review/subject?folder=${encodeURIComponent(folder)}`).then((r) => r.json()),
      api(`/api/review/pose?folder=${encodeURIComponent(folder)}`).then((r) => r.json()).catch(() => null),
    ]);
    if (isL) { cmp.left = d; cmp.poseL = p; }
    else { cmp.right = d; cmp.poseR = p; }
    $(isL ? "hCmpLeft" : "hCmpRight").textContent = `${d.animal} · ${TEST_LABELS[d.test] || d.test} · ${sessionLabel(d.session)}`;
    $(isL ? "metaCmpLeft" : "metaCmpRight").textContent = `${d.runs.length} futás · ${effectiveFaultsCount(d)} hiba`;
    const { src, note } = videoSrcForSubject(d);
    const curSrc = isL ? cmp.srcL : cmp.srcR;
    if (src !== curSrc) {
      if (isL) cmp.srcL = src; else cmp.srcR = src;
      if (src) v.src = src;
      else v.removeAttribute("src");
      v.load();
    }
    noVid.textContent = note;
    noVid.classList.toggle("hidden", !note);
    renderCompareDelta();
    seekCompare(0);
  } catch (err) {
    setStatus("stCompare", err.message, "error");
  }
}

function syncCompareSideSelects() {
  const pairKey = $("selCmpPair").value;
  const items = pairKey === "__free__" ? rv.subjects : (cmp.groups[pairKey] || rv.subjects);
  const opts = items.map((x) => ({
    value: x.folder,
    label: pairKey === "__free__"
      ? `${x.animal} · ${TEST_LABELS[x.test] || x.test} · ${sessionLabel(x.session)}`
      : `${sessionLabel(x.session)} (${x.runs} futás, ${x.confirmed + x.added || x.found} hiba)`,
  }));
  fillSelect($("selCmpLeft"), opts);
  fillSelect($("selCmpRight"), opts);
  if (opts.length >= 2) {
    $("selCmpLeft").value = opts[0].value;
    $("selCmpRight").value = opts[pairKey === "__free__" ? 1 : opts.length - 1].value;
  }
}

function refreshCompareOptions() {
  const btn = $("btnRevCompare");
  if (!btn) return;
  const groups = {};
  for (const s of rv.subjects) {
    const key = `${s.animal}:::${s.test}`;
    groups[key] = groups[key] || [];
    groups[key].push(s);
  }
  for (const arr of Object.values(groups)) {
    arr.sort((a, b) => sessionOrderIdx(a.session) - sessionOrderIdx(b.session));
  }
  cmp.groups = groups;
  const multi = Object.entries(groups).filter(([, arr]) => arr.length >= 2);
  btn.disabled = rv.subjects.length < 2 || rv.blind;  // the comparison names the animals and sessions
  btn.title = rv.blind ? "Vak átnézés közben nem érhető el"
    : rv.subjects.length < 2 ? "Legalább két elemzett felvétel kell az összehasonlításhoz" : "";
  if ((rv.subjects.length < 2 || rv.blind) && cmp.open) {
    cmp.open = false;
    $("secCompare").classList.add("hidden");
    btn.setAttribute("aria-pressed", "false");
    pauseCompare();
    return;
  }
  const pairOpts = multi.map(([k, arr]) => ({
    value: k,
    label: `${arr[0].animal} · ${TEST_LABELS[arr[0].test] || arr[0].test} (${arr.length} alkalom)`,
  }));
  pairOpts.push({ value: "__free__", label: "Szabad választás (bármely két mérés)" });
  const prevPair = $("selCmpPair").value;
  fillSelect($("selCmpPair"), pairOpts);
  if (pairOpts.some((o) => o.value === prevPair)) $("selCmpPair").value = prevPair;
  syncCompareSideSelects();
  if (cmp.open) {
    loadCompareSide("L", $("selCmpLeft").value);
    loadCompareSide("R", $("selCmpRight").value);
  }
}

function bindCompare() {
  const btn = $("btnRevCompare");
  if (!btn) return;
  const toggleOpen = (open) => {
    cmp.open = open;
    $("secCompare").classList.toggle("hidden", !open);
    btn.setAttribute("aria-pressed", String(open));
    if (open) {
      loadCompareSide("L", $("selCmpLeft").value);
      loadCompareSide("R", $("selCmpRight").value);
      $("secCompare").scrollIntoView({ behavior: "smooth", block: "start" });
    } else {
      pauseCompare();
    }
  };
  btn.addEventListener("click", () => toggleOpen(!cmp.open));
  $("btnCmpClose").addEventListener("click", () => toggleOpen(false));
  $("selCmpPair").addEventListener("change", () => {
    pauseCompare();
    syncCompareSideSelects();
    loadCompareSide("L", $("selCmpLeft").value);
    loadCompareSide("R", $("selCmpRight").value);
  });
  $("selCmpLeft").addEventListener("change", () => {
    pauseCompare();
    loadCompareSide("L", $("selCmpLeft").value);
  });
  $("selCmpRight").addEventListener("change", () => {
    pauseCompare();
    loadCompareSide("R", $("selCmpRight").value);
  });
  $("btnCmpPlay").addEventListener("click", () => {
    const vL = $("vidCmpL");
    const vR = $("vidCmpR");
    if (!vL.paused || !vR.paused) {
      pauseCompare();
      return;
    }
    vL.playbackRate = cmp.speed;
    vR.playbackRate = cmp.speed;
    if (cmp.srcL) vL.play().catch(() => {});
    if (cmp.srcR) vR.play().catch(() => {});
    setLabel($("btnCmpPlay"), "Szünet");
    cmpLoop();
  });
  $("btnCmpRestart").addEventListener("click", () => {
    pauseCompare();
    seekCompare(0);
  });
  for (const b of document.querySelectorAll(".cmp-speed button")) {
    b.addEventListener("click", () => {
      cmp.speed = Number(b.dataset.speed);
      for (const x of document.querySelectorAll(".cmp-speed button")) {
        x.setAttribute("aria-pressed", String(Number(x.dataset.speed) === cmp.speed));
      }
      $("vidCmpL").playbackRate = cmp.speed;
      $("vidCmpR").playbackRate = cmp.speed;
    });
  }
  $("rngCmpSync").addEventListener("input", () => {
    const frac = Number($("rngCmpSync").value) / 1000;
    seekCompare(frac * cmpSpan());
  });
  $("chkCmpPose").addEventListener("change", drawCompare);
  $("chkCmpAlignRun").addEventListener("change", () => {
    pauseCompare();
    seekCompare(0);
  });
  for (const [cvId, side] of [["cnvCmpDepthL", "L"], ["cnvCmpDepthR", "R"]]) {
    $(cvId).addEventListener("click", (e) => {
      const cv = $(cvId);
      const sub = side === "L" ? cmp.left : cmp.right;
      const rect = cv.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left - 34) / Math.max(1, rect.width - 44)));
      const absT = frac * cmpSubjectSpan(sub);
      seekCompare(Math.max(0, absT - cmpOffset(side)));
    });
  }
  for (const vId of ["vidCmpL", "vidCmpR"]) {
    const v = $(vId);
    v.addEventListener("loadedmetadata", () => seekCompare(0));
    v.addEventListener("pause", () => {
      if ($("vidCmpL").paused && $("vidCmpR").paused) setLabel($("btnCmpPlay"), "Lejátszás");
    });
  }
}
