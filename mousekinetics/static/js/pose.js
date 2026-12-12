/* MouseKinetics Studio UI: Review: body position (pose) replay.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- body position (pose) */
const ps = { data: null, models: null, folder: "", drag: null, trace: false, poll: null, batchPoll: null, trainPoll: null, raf: 0, rvfc: 0 };
const POSE_COLORS = ["#ff6b6b", "#ffa94d", "#ffd43b", "#69db7c", "#38d9a9", "#4dabf7", "#9775fa", "#f783ac", "#adb5bd"];

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function poseFrameIndex(t) {
  return poseFrameIndexFor(ps.data, t);
}

function posePointsFor(poseData, i) {
  // [{x, y, c}] in original video pixels (null when the point was not found)
  const f = poseData.pose.frames[i];
  const out = [];
  for (let k = 0; k < poseData.points.length; k++) {
    const x = f[1 + 3 * k];
    out.push(x === null ? null : { x, y: f[2 + 3 * k], c: f[3 + 3 * k] });
  }
  return out;
}

function posePoints(i) {
  return posePointsFor(ps.data, i);
}

function poseFrameIndexFor(poseData, t) {
  const p = poseData && poseData.pose;
  const frames = p && p.frames;
  if (!frames || !frames.length) return -1;
  const n = frames.length;
  const fps = p.fps || 30;
  const t0 = frames[0][0];
  const t1 = frames[n - 1][0];
  if (Number.isFinite(t0) && Number.isFinite(t1) && t0 <= t1) {
    const dt = 1.5 / fps;
    if (t < t0 - dt || t > t1 + dt) return -1;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (frames[mid][0] < t) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(frames[lo - 1][0] - t) <= Math.abs(frames[lo][0] - t)) {
      return lo - 1;
    }
    return lo;
  }
  const i = Math.round(t * fps) - p.first_frame;
  return i < 0 || i >= n ? -1 : i;
}

function videoRectFor(v, poseData) {
  const fig = v.parentElement;
  const W = fig.clientWidth;
  const H = fig.clientHeight;
  const p = poseData && poseData.pose;
  const vw = (p && p.width) || v.videoWidth || 16;
  const vh = (p && p.height) || v.videoHeight || 9;
  const s = Math.min(W / vw, H / vh);
  return { x: (W - vw * s) / 2, y: (H - vh * s) / 2, s, W, H };
}

function videoRect() {
  return videoRectFor($("vidReview"), ps.data);
}

function poseDrawSizes() {
  const mode = ($("selPoseSize") && $("selPoseSize").value) || "sm";
  if (mode === "lg") return { overlayR: 4.8, overlayW: 2.6, replayR: 4.4, replayW: 2.5, cmpR: 4.0, cmpW: 2.2 };
  if (mode === "md") return { overlayR: 3.6, overlayW: 2.0, replayR: 3.5, replayW: 2.0, cmpR: 3.1, cmpW: 1.7 };
  return { overlayR: 2.5, overlayW: 1.4, replayR: 2.6, replayW: 1.5, cmpR: 2.2, cmpW: 1.2 };
}

function setPoseVisible(show) {
  if ($("chkPoseShow")) $("chkPoseShow").checked = Boolean(show);
  const btn = $("btnPoseToggle");
  if (btn) {
    btn.setAttribute("aria-pressed", String(Boolean(show)));
    btn.textContent = show ? "Póz: Be" : "Póz: Ki";
  }
  drawPose();
}

function drawMouseContour(ctx, pts, contour, map, isHotpad, colorHex) {
  let poly = [];
  if (Array.isArray(contour) && contour.length >= 4) {
    for (const q of contour) {
      const m = map({ x: Number(q[0]), y: Number(q[1]) });
      if (m && Number.isFinite(m[0]) && Number.isFinite(m[1])) poly.push(m);
    }
  }
  // Fallback anatomical silhouette if precomputed contour JSON is absent (legacy pose CSVs)
  if (poly.length < 4 && Array.isArray(pts) && pts.length >= 6) {
    const valid = pts.map((p) => (p ? map(p) : null));
    if (isHotpad) {
      const loopIdx = [0, 1, 5, 7, 6, 2];
      const raw = loopIdx.map((idx) => valid[idx]).filter(Boolean);
      if (raw.length >= 4) {
        const cx = raw.reduce((s, p) => s + p[0], 0) / raw.length;
        const cy = raw.reduce((s, p) => s + p[1], 0) / raw.length;
        poly = raw.map((p) => [cx + (p[0] - cx) * 1.28, cy + (p[1] - cy) * 1.28]);
      }
    } else {
      const spineIdx = [0, 1, 2, 4, 5, 7];
      const sp = spineIdx.map((idx) => valid[idx]).filter(Boolean);
      if (sp.length >= 3) {
        let len = 0;
        for (let j = 1; j < sp.length; j++) len += Math.hypot(sp[j][0] - sp[j - 1][0], sp[j][1] - sp[j - 1][1]);
        const rBody = Math.max(5, len * 0.16);
        const upper = [];
        const lower = [];
        for (let j = 0; j < sp.length; j++) {
          const prev = sp[Math.max(0, j - 1)];
          const next = sp[Math.min(sp.length - 1, j + 1)];
          const dx = next[0] - prev[0];
          const dy = next[1] - prev[1];
          const d = Math.hypot(dx, dy) || 1;
          const nx = -dy / d;
          const ny = dx / d;
          const taper = (j === 0 || j === sp.length - 1) ? 0.55 : 1.0;
          upper.push([sp[j][0] + nx * rBody * taper, sp[j][1] + ny * rBody * taper]);
          lower.unshift([sp[j][0] - nx * rBody * taper, sp[j][1] - ny * rBody * taper]);
        }
        poly = [...upper, ...lower];
      }
    }
  }
  if (poly.length < 4) return;
  ctx.save();
  ctx.beginPath();
  const n = poly.length;
  const startMidX = 0.5 * (poly[n - 1][0] + poly[0][0]);
  const startMidY = 0.5 * (poly[n - 1][1] + poly[0][1]);
  ctx.moveTo(startMidX, startMidY);
  for (let k = 0; k < n; k++) {
    const next = poly[(k + 1) % n];
    const midX = 0.5 * (poly[k][0] + next[0]);
    const midY = 0.5 * (poly[k][1] + next[1]);
    ctx.quadraticCurveTo(poly[k][0], poly[k][1], midX, midY);
  }
  ctx.closePath();
  ctx.globalAlpha = 0.14;
  ctx.fillStyle = colorHex || "#5bc0be";
  ctx.fill();
  ctx.globalAlpha = 0.42;
  ctx.strokeStyle = colorHex || "#5bc0be";
  ctx.lineWidth = 1.25;
  ctx.stroke();
  ctx.restore();
}

function drawSkeletonFor(ctx, pts, bones, map, opts = {}) {
  ctx.lineCap = "round";
  ctx.lineWidth = opts.width || 1.6;
  for (const [a, b] of bones) {
    if (!pts[a] || !pts[b]) continue;
    const A = map(pts[a]);
    const B = map(pts[b]);
    if (!A || !B) continue;
    ctx.strokeStyle = opts.bone || "rgba(255,255,255,0.75)";
    ctx.beginPath();
    ctx.moveTo(A[0], A[1]);
    ctx.lineTo(B[0], B[1]);
    ctx.stroke();
  }
  pts.forEach((pt, k) => {
    if (!pt) return;
    const mapped = map(pt);
    if (!mapped) return;
    const [x, y] = mapped;
    const r = opts.r || 2.6;
    ctx.globalAlpha = pt.c < 0 || pt.c >= 0.45 ? 0.92 : 0.5;
    ctx.fillStyle = POSE_COLORS[k];
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
    if (pt.c < 0) { // corrected by hand
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.lineWidth = opts.width || 1.6;
    }
    ctx.globalAlpha = 1;
  });
}

function drawSkeleton(ctx, pts, map, opts = {}) {
  drawSkeletonFor(ctx, pts, ps.data.bones, map, opts);
}

function drawPoseOverlay(mediaTime) {
  const cv = $("cnvPose");
  const ctx = cv.getContext("2d");
  const r = videoRect();
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(r.W * dpr) || cv.height !== Math.round(r.H * dpr)) {
    cv.width = Math.round(r.W * dpr);
    cv.height = Math.round(r.H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.W, r.H);
  if (!ps.data || !ps.data.pose || !$("chkPoseShow").checked) return;
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  const i = poseFrameIndex(t);
  if (i < 0) return;
  const pts = posePoints(i);
  if (ps.drag) pts[ps.drag.k] = { x: ps.drag.x, y: ps.drag.y, c: -1 };
  const sz = poseDrawSizes();
  drawSkeleton(ctx, pts, (p) => [r.x + p.x * r.s, r.y + p.y * r.s], { r: sz.overlayR, width: sz.overlayW });
}

/* --- plane (mm) or pixel coordinates for the replay */
// lens-distortion correction (OpenCV model k1 k2 p1 p2 k3): picture pixel -> straightened pixel, by fixed-point
// iteration like cv2.undistortPoints
function undistortPx(lens, x, y) {
  const K = lens.K;
  const [k1, k2, p1, p2, k3 = 0] = lens.dist;
  const x0 = (x - K[0][2]) / K[0][0];
  const y0 = (y - K[1][2]) / K[1][1];
  let u = x0;
  let v = y0;
  for (let i = 0; i < 8; i++) {
    const r2 = u * u + v * v;
    const rad = 1 + k1 * r2 + k2 * r2 * r2 + k3 * r2 * r2 * r2;
    const dx = 2 * p1 * u * v + p2 * (r2 + 2 * u * u);
    const dy = p1 * (r2 + 2 * v * v) + 2 * p2 * u * v;
    u = (x0 - dx) / rad;
    v = (y0 - dy) / rad;
  }
  return [u * K[0][0] + K[0][2], v * K[1][1] + K[1][2]];
}

function homography(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}

function replayFrame() {
  // the area drawn: ladder length (mm) when calibrated (static or moving), else the region the body moved in (px)
  const cal = ps.data.calibration;
  if (cal && (cal.H_img_to_mm || cal.frame_mm)) {
    const rungs = (cal.rungs || []).map((r) => r.x_mm);
    const x0 = Math.min(0, cal.start_gate_mm ?? 0, ...rungs) - 15;
    const x1 = Math.max(cal.end_gate_mm ?? 0, ...rungs) + 15;
    const wEff = cal.width || (ps.data.pose && ps.data.pose.width) || 1440;
    // camera-motion compensation: the homography of the still piece the frame belongs to
    const segs = cal.segments || [];
    const hAt = (frameIdx) => {
      const fr = ps.data.pose && ps.data.pose.frames[frameIdx];
      if (!segs.length || !fr) return cal.H_img_to_mm;
      let H = segs[0].H_img_to_mm;
      for (const sg of segs) if (sg.t0 <= fr[0]) H = sg.H_img_to_mm;
      return H;
    };
    const toPlane = cal.H_img_to_mm
      ? (p, frameIdx) => {
          const [x, y] = cal.lens ? undistortPx(cal.lens, p.x, p.y) : [p.x, p.y];
          return homography(hAt(frameIdx), x, y);
        }
      : (p, frameIdx) => {
          const e = cal.frame_mm[frameIdx];
          if (!e) return null;
          return [(p.x - 0.5 * wEff) * e[1] + e[0], (p.y - e[2]) / e[3]];
        };
    return { mm: true, x0, x1, y0: -95, y1: 35, toPlane };
  }
  let xs = [];
  let ys = [];
  for (const f of ps.data.pose.frames) {
    for (let k = 0; k < ps.data.points.length; k++) {
      if (f[1 + 3 * k] !== null) { xs.push(f[1 + 3 * k]); ys.push(f[2 + 3 * k]); }
    }
  }
  if (!xs.length) { xs = [0, ps.data.pose.width || 1]; ys = [0, ps.data.pose.height || 1]; }
  const pad = 20;
  return { mm: false, x0: Math.min(...xs) - pad, x1: Math.max(...xs) + pad, y0: Math.min(...ys) - pad, y1: Math.max(...ys) + pad,
    toPlane: (p) => [p.x, p.y] };
}

function currentRun(t) {
  const runs = (rv.cur && rv.cur.runs) || [];
  return runs.find((r) => t >= r.start - 0.5 && t <= r.end + 0.5) || null;
}

function drawReplay(mediaTime) {
  const cv = $("cnvReplay");
  if (!ps.data || !ps.data.pose || cv.classList.contains("hidden")) return;
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth;
  const Hh = cv.clientHeight;
  if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const bg = cssVar("--surface-2", "#232327");
  const ink = cssVar("--text-dim", "#9a9aa3");
  const accent = cssVar("--accent", "#5bc0be");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, Hh);
  const F = replayFrame();
  const s = Math.min((W - 24) / (F.x1 - F.x0), (Hh - 24) / (F.y1 - F.y0));
  const ox = (W - (F.x1 - F.x0) * s) / 2;
  const oy = (Hh - (F.y1 - F.y0) * s) / 2;
  const map = (q, frameIdx) => {
    const res = F.toPlane(q, frameIdx);
    return res ? [ox + (res[0] - F.x0) * s, oy + (res[1] - F.y0) * s] : null;
  };
  const mapMM = (a, b) => [ox + (a - F.x0) * s, oy + (b - F.y0) * s];
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  const cal = ps.data.calibration;
  ctx.font = "12px system-ui, sans-serif";
  const isHotpad = ps.data.mode === "hotpad";
  if (F.mm) {
    // ladder: rung line, rungs, start and goal
    ctx.strokeStyle = ink;
    ctx.lineWidth = 2;
    let [a, b] = mapMM(F.x0 + 10, 0);
    let [c] = mapMM(F.x1 - 10, 0);
    ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(c, b); ctx.stroke();
    ctx.lineWidth = 3;
    for (const r of cal.rungs || []) {
      [a, b] = mapMM(r.x_mm, -2);
      ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(a, b + 6 * s); ctx.stroke();
    }
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    for (const g of [cal.start_gate_mm, cal.end_gate_mm]) {
      if (g === null || g === undefined) continue;
      [a, b] = mapMM(g, -90);
      const [, d] = mapMM(g, 30);
      ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(a, d); ctx.stroke();
    }
    ctx.fillStyle = ink;
    ctx.fillText("start", mapMM(cal.start_gate_mm ?? 0, -88)[0] + 4, mapMM(0, -84)[1]);
    ctx.fillText("goal", mapMM(cal.end_gate_mm ?? 0, -88)[0] - 22, mapMM(0, -84)[1]);
  } else {
    ctx.fillStyle = ink;
    ctx.fillText(isHotpad ? "Top-view reconstruction (px)" : "Uncalibrated: pixels (rung positions unknown)", 10, 16);
  }
  const run = currentRun(t);
  // faults of this run (their place on the ladder) once they happened
  if (F.mm && run) {
    for (const e of reviewEvents()) {
      if (e.run !== run.run || e.pos_mm === null || e.pos_mm === undefined || e.t > t) continue;
      const dec = rv.decisions[e.id];
      ctx.fillStyle = dec === "no" ? ink : cssVar("--danger", "#e5484d");
      const [x, y] = mapMM(e.pos_mm, 14);
      ctx.beginPath(); ctx.moveTo(x, y - 7); ctx.lineTo(x - 6, y + 4); ctx.lineTo(x + 6, y + 4); ctx.closePath(); ctx.fill();
    }
  }
  const frames = ps.data.pose.frames;
  const fps = ps.data.pose.fps;
  const i = poseFrameIndex(t);
  // the whole path of the run, or the last second of the paws
  const pawTrack = (k, from, to, col, alpha) => {
    ctx.strokeStyle = col;
    ctx.globalAlpha = alpha;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let pen = false;
    for (let j = Math.max(0, from); j <= Math.min(frames.length - 1, to); j++) {
      const x = frames[j][1 + 3 * k];
      if (x === null) { pen = false; continue; }
      const pt = map({ x, y: frames[j][2 + 3 * k] }, j);
      if (!pt) { pen = false; continue; }
      if (pen) ctx.lineTo(pt[0], pt[1]); else ctx.moveTo(pt[0], pt[1]);
      pen = true;
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
  };
  const traceIdx = isHotpad ? [0, 4, 7] : [3, 6, 0];
  if (ps.trace && run) {
    const a = Math.round(run.start * fps) - ps.data.pose.first_frame;
    const b = Math.round(run.end * fps) - ps.data.pose.first_frame;
    const step = Math.max(1, Math.round(fps / 5));
    for (let j = Math.max(0, a); j <= Math.min(frames.length - 1, b); j += step) {
      ctx.globalAlpha = 0.18;
      drawSkeleton(ctx, posePoints(j), (q) => map(q, j), { r: 1.5, width: 1, bone: ink });
      ctx.globalAlpha = 1;
    }
    pawTrack(traceIdx[0], a, b, POSE_COLORS[traceIdx[0]], 0.9);
    pawTrack(traceIdx[1], a, b, POSE_COLORS[traceIdx[1]], 0.9);
    pawTrack(traceIdx[2], a, b, POSE_COLORS[traceIdx[2]], 0.6);
  } else if (i >= 0) {
    const back = Math.round(fps);
    pawTrack(traceIdx[0], i - back, i, POSE_COLORS[traceIdx[0]], 0.6);
    pawTrack(traceIdx[1], i - back, i, POSE_COLORS[traceIdx[1]], 0.6);
  }
  const sz = poseDrawSizes();
  if (i >= 0) {
    const curPts = posePoints(i);
    const showOutline = !$("chkPoseOutline") || $("chkPoseOutline").checked;
    if (showOutline) {
      const cnt = (ps.data.contours && ps.data.contours[i]) || null;
      drawMouseContour(ctx, curPts, cnt, (q) => map(q, i), isHotpad, accent);
    }
    drawSkeleton(ctx, curPts, (q) => map(q, i), { r: sz.replayR, width: sz.replayW });
  }
  ctx.fillStyle = ink;
  const runEn = run ? ` · Run ${run.run}` : "";
  const srcEn = F.mm ? ` · ${cal.source === "mozgó kamera regisztráció" ? "moving-camera registration" : (cal.source || "calibrated")}` : "";
  ctx.fillText(`${fmtT(t)}${runEn}${srcEn}`, 10, Hh - 8);
}

function drawDepthChartFor(cv, poseData, curT, span) {
  const ana = poseData && poseData.analysis;
  const series = (ana && ana.series) || [];
  if (!series.length || poseData.mode === "hotpad") {
    cv.classList.add("hidden");
    return;
  }
  cv.classList.remove("hidden");
  const ctx = cv.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth || 600;
  const Hh = cv.clientHeight || 118;
  if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const bg = cssVar("--surface-2", "#232327");
  const ink = cssVar("--text-dim", "#9a9aa3");
  const accent = cssVar("--accent", "#5bc0be");
  const danger = cssVar("--danger", "#e5484d");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, Hh);

  const thresh = ana.threshold || 5;
  let yMin = -12;
  let yMax = Math.max(thresh * 2.2, 18);
  for (const [, f, h] of series) {
    if (f !== null) { yMin = Math.min(yMin, f); yMax = Math.max(yMax, f); }
    if (h !== null) { yMin = Math.min(yMin, h); yMax = Math.max(yMax, h); }
  }
  const padL = 34; const padR = 10; const padT = 10; const padB = 16;
  const safeSpan = Math.max(span || 1, 1);
  const xOf = (t) => padL + (Math.max(0, Math.min(safeSpan, t)) / safeSpan) * (W - padL - padR);
  const yOf = (v) => padT + ((yMax - v) / Math.max(1e-3, yMax - yMin)) * (Hh - padT - padB);

  // Zero (rung) line & threshold line
  ctx.strokeStyle = ink;
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(padL, yOf(0)); ctx.lineTo(W - padR, yOf(0)); ctx.stroke();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = danger;
  ctx.beginPath(); ctx.moveTo(padL, yOf(thresh)); ctx.lineTo(W - padR, yOf(thresh)); ctx.stroke();
  ctx.setLineDash([]);

  const drawLine = (colIdx, col) => {
    ctx.strokeStyle = col;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let pen = false;
    for (const row of series) {
      const v = row[colIdx];
      if (v === null) { pen = false; continue; }
      const x = xOf(row[0]);
      const y = yOf(v);
      if (pen) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      pen = true;
    }
    ctx.stroke();
  };
  drawLine(1, POSE_COLORS[3]);
  drawLine(2, POSE_COLORS[6]);

  for (const s of ana.suspects || []) {
    const x = xOf(s.t);
    const y = yOf(s.depth);
    ctx.fillStyle = s.matched ? accent : danger;
    ctx.beginPath(); ctx.arc(x, y, s.matched ? 3 : 4.2, 0, Math.PI * 2); ctx.fill();
  }

  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.moveTo(xOf(curT), padT); ctx.lineTo(xOf(curT), Hh - padB); ctx.stroke();

  ctx.fillStyle = ink;
  ctx.font = "11px system-ui, sans-serif";
  ctx.fillText(`0 ${ana.unit}`, 4, yOf(0) + 3);
  ctx.fillText("Paw depth (green: forepaw, purple: hindpaw)", padL + 4, 12);
}

function drawDepthChart(mediaTime) {
  const t = typeof mediaTime === "number" && Number.isFinite(mediaTime) ? mediaTime : ($("vidReview").currentTime || 0);
  drawDepthChartFor($("cnvDepth"), ps.data, t, reviewSpan());
}

function renderPoseSuspects() {
  const box = $("poseSuspects");
  const ana = ps.data && ps.data.analysis;
  const suspects = (ana && ana.suspects) || [];
  const hasSusp = suspects.length > 0 && !(ps.data && ps.data.mode === "hotpad");
  $("btnPrevSuspect").classList.toggle("hidden", !hasSusp);
  $("btnNextSuspect").classList.toggle("hidden", !hasSusp);
  if (!hasSusp) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  const unmatched = suspects.filter((s) => !s.matched).length;
  box.innerHTML = "";
  const hdr = el("div", { textContent: `Gyanús pontok a pózból: ${unmatched} új · ${suspects.length - unmatched} már jelölve` });
  const list = el("div", { className: "suspects-list" });
  for (const s of suspects) {
    const chip = el("div", { className: `suspect-chip${s.matched ? "" : " unmatched"}` });
    const rungTxt = s.rung ? ` · ${s.rung}. fok` : "";
    const jump = el("button", { type: "button", className: "btn btn-quiet", textContent: `${fmtT(s.t)} · ${s.label} (${s.depth} ${s.unit}${rungTxt})` });
    jump.addEventListener("click", () => seekReview(s.t - 1.2, s.t + 1.2));
    chip.appendChild(jump);
    if (!s.matched) {
      const add = el("button", { type: "button", className: "btn", textContent: "+ Hozzáadás" });
      add.addEventListener("click", () => {
        pushUndo();
        rv.added.push({ t: s.t, run: s.run || 0, code: s.code, note: `${s.label} (${s.depth} ${s.unit})` });
        rv.added.sort((a, b) => a.t - b.t);
        s.matched = true;
        renderReview();
        renderPoseSuspects();
        drawDepthChart();
        saveReview();
      });
      chip.appendChild(add);
    }
    list.appendChild(chip);
  }
  box.append(hdr, list);
}

function renderPoseMetrics() {
  const dl = $("poseMetrics");
  const ov = ps.data && ps.data.analysis && ps.data.analysis.overall;
  if (!ov) {
    dl.classList.add("hidden");
    dl.innerHTML = "";
    return;
  }
  const labels = {
    Gerinc_Szog_fok: ["Gerincszög", "°"],
    Orr_Lehajlas_pct: ["Orr-lehajlás", "%"],
    Max_Mancs_Melyseg_mm: ["Max. mancs-mélység", "mm"],
    Lepeshossz_mm: ["Lépéshossz", "mm"],
    Lepesfrekvencia_Hz: ["Lépésfrekvencia", "Hz"],
    Poz_Sebesseg_cm_mp: ["Póz-sebesség", "cm/s"],
    Hotpad_TestHossz_px: ["Átlagos testhossz", "px"],
    Hotpad_Osszehuzodas_pct: ["Test-összehúzódás", "%"],
    Hotpad_Fordulasi_Seb_fok_mp: ["Fordulási sebesség", "°/s"],
    Hotpad_Gerinc_Gorbulet_fok: ["Gerincgörbület", "°"],
  };
  dl.innerHTML = "";
  let any = false;
  for (const [k, [lbl, unit]] of Object.entries(labels)) {
    if (ov[k] === null || ov[k] === undefined) continue;
    any = true;
    dl.append(el("dt", { textContent: lbl }), el("dd", { textContent: `${ov[k]} ${unit}` }));
  }
  dl.classList.toggle("hidden", !any);
}

function drawPose(mediaTime) {
  drawPoseOverlay(mediaTime);
  drawReplay(mediaTime);
  drawDepthChart(mediaTime);
}

function stopPoseLoop() {
  const v = $("vidReview");
  if (ps.raf) { cancelAnimationFrame(ps.raf); ps.raf = 0; }
  if (ps.rvfc && v && typeof v.cancelVideoFrameCallback === "function") {
    v.cancelVideoFrameCallback(ps.rvfc);
    ps.rvfc = 0;
  }
}

function poseLoop(_now, meta) {
  const v = $("vidReview");
  const t = meta && Number.isFinite(meta.mediaTime) ? meta.mediaTime : undefined;
  drawPose(t);
  if (!v.paused) {
    if (typeof v.requestVideoFrameCallback === "function") {
      ps.rvfc = v.requestVideoFrameCallback(poseLoop);
    } else {
      ps.raf = requestAnimationFrame(poseLoop);
    }
  }
}

function renderPoseState() {
  const d = ps.data;
  const has = Boolean(d && d.pose && d.pose.frames.length);
  const running = d && d.runner && d.runner.state === "fut";
  const hotpad = (d && d.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad");
  $("posePanel").classList.remove("hidden");
  $("poseLead").textContent = hotpad
    ? "A program a beépített hotpad testhelyzet-modellel képkockánként megkeresi az egér nyolc felülnézeti testpontját (orr, fülek, nyak, hát, csípő, faroktő), rárajzolja a videóra, és alatta visszajátssza a mozgást."
    : "A program a beépített elemző motorral (YOLO + anatómiai illesztés, nagyított egér-kivágással) képkockánként megkeresi az egér kilenc testpontját, rárajzolja a videóra, és alatta a létrán is visszajátssza a mozgást.";
  setLabel($("btnPoseRun"), has ? "Újraszámolás" : "Testhelyzet számítása");
  $("btnPoseRun").disabled = Boolean(running) || !(rv.cur && rv.cur.video);
  $("cnvReplay").classList.toggle("hidden", !has);
  $("poseActions").classList.toggle("hidden", !has);
  $("chkPoseEdit").disabled = !has;
  if ($("btnPoseToggle")) {
    $("btnPoseToggle").classList.toggle("hidden", !has);
    const vis = Boolean($("chkPoseShow") && $("chkPoseShow").checked);
    $("btnPoseToggle").setAttribute("aria-pressed", String(vis));
    setLabel($("btnPoseToggle"), vis ? "Póz: Be" : "Póz: Ki");
  }
  let msg = "";
  let kind;
  if (running) msg = `Számolás: ${d.runner.message}`;
  else if (d && d.runner && d.runner.state === "hiba") { msg = d.runner.message; kind = "error"; }
  else if (has) {
    const n = d.pose.frames.length;
    const nPts = (d.points || []).length || 9;
    const found = d.pose.frames.filter((f) => {
      for (let k = 0; k < nPts; k++) if (f[1 + 3 * k] !== null) return true;
      return false;
    }).length;
    const eng = d.pose.engine ? ` · Motor: ${d.pose.engine}${d.custom_model ? " (saját)" : ""}` : "";
    const spaceNote = hotpad ? "" : (d.calibration ? " A létra milliméterben." : " A videó nincs kalibrálva: a rekonstrukció képpontban.");
    msg = `${n} képkocka, ${Math.round((found / n) * 100)}%-ban megtalálta az egeret${d.pose.fixed ? `; ${d.pose.fixed} képkockán kézzel javítva` : ""}.${eng}${spaceNote}`;
  } else if (rv.cur && !rv.cur.video) msg = "A videó nem található, így a testhelyzet nem számolható.";
  setStatus("stPose", msg, kind);
  if (d && d.points) {
    const sig = d.points.join(",");
    if ($("selPosePoint").dataset.sig !== sig) {
      $("selPosePoint").dataset.sig = sig;
      fillSelect($("selPosePoint"), [{ value: "", label: "–" }, ...d.points.map((p, k) => ({ value: String(k), label: d.labels[k] }))]);
    }
  }
  renderPoseSuspects();
  renderPoseMetrics();
  drawPose();
  loadPoseTrainStatus();
  if (ps.models) renderPoseModels(ps.models);
}

function renderAiProviderFields(pid) {
  if (!ps.aiMeta || !ps.aiMeta.providers) return;
  const meta = ps.aiMeta.providers.find((x) => x.id === pid) || ps.aiMeta.providers[0];
  if (!meta) return;
  const dl = $("dlAiModels");
  if (dl) dl.replaceChildren(...(meta.models || []).map((m) => el("option", { value: m })));
  $("inpAiModel").value = meta.model || meta.default_model || "";
  $("fldAiBaseUrl").classList.toggle("hidden", meta.id !== "openai_compat");
  $("inpAiBaseUrl").value = meta.base_url || meta.default_base_url || "";
  $("inpAiKey").placeholder = meta.key_placeholder || "";
  $("btnAiClear").classList.toggle("hidden", meta.source !== "settings");
  let txt = "Nincs kulcs megadva";
  if (meta.source === "local") txt = "Helyi szerver (kulcs nem szükséges)";
  else if (meta.configured) txt = `Kulcs beállítva (${meta.key_hint || meta.source})`;
  setStatus("stAiConfig", txt);
  if ($("revAiSummary")) {
    const modelTxt = meta.model || meta.default_model || "";
    $("revAiSummary").textContent = `${meta.label}${modelTxt ? ` (${modelTxt})` : ""} — ${txt}`;
  }
}

async function loadPoseAISettings() {
  try {
    const s = await (await api("/api/ai/settings")).json();
    ps.aiMeta = s;
    fillSelect($("selAiProvider"), (s.providers || []).map((p) => ({ value: p.id, label: p.label })));
    $("selAiProvider").value = s.provider;
    renderAiProviderFields(s.provider);
  } catch (_) { /* ignore */ }
}

function renderPoseModels(d) {
  if (!d) return;
  ps.models = d;
  if ($("poseModelRecDir") && d.recommended_dir) $("poseModelRecDir").textContent = d.recommended_dir;
  const act = d.active || {};
  const lad = act.ladder || {};
  const hp = act.hotpad || {};
  const srcLabel = (s) => ({ selected: "saját", trained: "tanított", builtin: "beépített", missing: "nincs" }[s] || s);

  if ($("poseModelBadge")) {
    const badge = $("poseModelBadge");
    const isHotpad = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad");
    const cur = isHotpad ? hp : lad;
    if (cur && cur.name) {
      badge.textContent = `Modell: ${cur.name} (${srcLabel(cur.source)})`;
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
  }
  const activeRow = $("poseModelActiveRow");
  if (activeRow) {
    activeRow.innerHTML = "";
    for (const [lbl, info] of [["Létra", lad], ["Hotpad", hp]]) {
      const txt = info && info.name ? `${lbl}: ${info.name} (${srcLabel(info.source)})` : `${lbl}: nincs modell`;
      activeRow.appendChild(el("span", { className: "pose-model-pill", textContent: txt }));
    }
  }
  if ($("inpPoseModelLadder")) $("inpPoseModelLadder").value = (d.custom && d.custom.ladder) || "";
  if ($("inpPoseModelHotpad")) $("inpPoseModelHotpad").value = (d.custom && d.custom.hotpad) || "";

  const list = $("lstPoseModels");
  if (!list) return;
  list.innerHTML = "";
  const items = d.discovered || [];
  if (!items.length) {
    list.appendChild(el("p", { className: "hint-line", textContent: "Nem találtam külső póz-modellt a Dokumentumok / Letöltések / models mappákban." }));
    return;
  }
  for (const m of items) {
    const card = el("div", { className: "model-card" });
    const info = el("div", { className: "model-card-info" });
    const top = el("div", { className: "model-card-top" });
    const badge = el("span", {
      className: `model-badge ${m.compatible ? "ok" : "warn"}`,
      textContent: m.compatible ? `YOLO .pt (${m.size_mb} MB)` : "SLEAP (.ckpt)",
    });
    top.append(el("strong", { textContent: m.name }), badge);
    info.append(top, el("span", { className: "model-path", textContent: m.path }), el("span", { className: "hint-line", textContent: m.note }));
    card.appendChild(info);
    if (m.compatible) {
      const acts = el("div", { className: "actions", style: "margin-top: 0" });
      for (const [k, lbl] of [["ladder", "Létra"], ["hotpad", "Hotpad"]]) {
        const b = el("button", { type: "button", className: k === m.suggested_kind ? "btn btn-primary btn-xs" : "btn btn-quiet btn-xs", textContent: `Használat (${lbl})` });
        b.addEventListener("click", () => savePoseModel(k, m.path));
        acts.appendChild(b);
      }
      card.appendChild(acts);
    }
    list.appendChild(card);
  }
}

async function loadPoseModels() {
  try {
    const d = await (await api("/api/pose/models")).json();
    renderPoseModels(d);
  } catch (_) { /* ignore */ }
}

async function savePoseModel(kind, path) {
  try {
    const d = await (await api("/api/pose/models", { method: "PUT", body: JSON.stringify({ kind, path }) })).json();
    renderPoseModels(d);
    const cur = (d.active && d.active[kind]) || {};
    setStatus("stPoseModels", path ? `${kind === "hotpad" ? "Hotpad" : "Létra"} modell beállítva: ${cur.name}` : "Visszaállítva az alapértelmezett modellre.", "ok");
    if (rv.cur) loadPose(rv.cur.folder);
  } catch (err) {
    setStatus("stPoseModels", err.message, "error");
  }
}

function poseEvalText(mod) {
  const e = mod && mod.eval && mod.eval.new;
  return e && e.n ? `, ${String(Number(e.err).toFixed(1)).replace(".", ",")} px hiba ${e.n} ellenőrző képkockán` : "";
}

async function loadPoseTrainStatus() {
  if (!state.project) return;
  try {
    const t = await (await api("/api/review/pose/train")).json();
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    const cnt = (t.samples && t.samples[kind]) || 0;
    const mod = t.models && t.models[kind];
    $("poseTrainInfo").textContent = `${cnt} javított képkocka a projektben (${kind === "hotpad" ? "hotpad" : "létra"}).`
      + (mod ? ` Saját modell aktív (${mod.samples} minta, ${mod.epochs} korszak${poseEvalText(mod)}).` : " Legalább 4 javított képkocka kell a továbbtanításhoz.");
    $("btnPoseTrain").disabled = t.state === "fut" || cnt < 4;
    $("btnPoseTrainReset").classList.toggle("hidden", !mod);
    if (t.state === "fut") {
      setStatus("stPoseTrain", t.message);
      clearTimeout(ps.trainPoll);
      ps.trainPoll = setTimeout(loadPoseTrainStatus, 2000);
    } else if (t.state === "kész") {
      setStatus("stPoseTrain", t.message, t.adopted === false ? "" : "ok");
    } else if (t.state === "hiba") {
      setStatus("stPoseTrain", t.message, "error");
    } else {
      setStatus("stPoseTrain", "");
    }
  } catch (_) { /* ignore */ }
}

async function pollPoseBatch() {
  try {
    const b = await (await api("/api/review/pose/batch")).json();
    const running = b.state === "fut";
    if ($("foldPoseBatch") && running) $("foldPoseBatch").open = true;
    $("btnPoseBatch").disabled = running;
    $("btnPoseBatchCancel").classList.toggle("hidden", !running);
    setStatus("stPoseBatch", b.message || "", b.state === "hiba" ? "error" : (b.state === "kész" ? "ok" : undefined));
    if (running) {
      clearTimeout(ps.batchPoll);
      ps.batchPoll = setTimeout(pollPoseBatch, 1800);
    } else if (rv.cur) {
      loadPose(rv.cur.folder);
    }
  } catch (err) {
    setStatus("stPoseBatch", err.message, "error");
  }
}

async function loadPose(folder) {
  ps.folder = folder;
  ps.trace = false;
  $("btnPoseTrace").setAttribute("aria-pressed", "false");
  try {
    ps.data = await (await api(`/api/review/pose?folder=${encodeURIComponent(folder)}`)).json();
  } catch (err) {
    ps.data = null;
    setStatus("stPose", err.message, "error");
    return;
  }
  renderPoseState();
  clearTimeout(ps.poll);
  if (ps.data.runner && ps.data.runner.state === "fut") ps.poll = setTimeout(() => { if (ps.folder === folder) loadPose(folder); }, 1500);
  if (ps.data.batch && ps.data.batch.state === "fut") pollPoseBatch();
}

function poseHit(e) {
  // nearest point under the pointer, in original video pixels
  const r = videoRect();
  const fig = $("cnvPose").getBoundingClientRect();
  const x = (e.clientX - fig.left - r.x) / r.s;
  const y = (e.clientY - fig.top - r.y) / r.s;
  const i = poseFrameIndex($("vidReview").currentTime || 0);
  let best = null;
  if (i >= 0) {
    posePoints(i).forEach((p, k) => {
      if (!p) return;
      const d = Math.hypot(p.x - x, p.y - y) * r.s;
      if (d < 14 && (!best || d < best.d)) best = { k, d };
    });
  }
  return { x, y, i, best };
}

function drawLoupe(x, y) {
  const v = $("vidReview");
  const L = $("cnvLoupe");
  const ctx = L.getContext("2d");
  const p = ps.data.pose;
  const fx = (v.videoWidth || p.width) / (p.width || v.videoWidth); // a downscaled preview has fewer pixels
  const half = 14;
  ctx.imageSmoothingEnabled = false;
  ctx.clearRect(0, 0, L.width, L.height);
  try {
    ctx.drawImage(v, (x - half) * fx, (y - half) * fx, 2 * half * fx, 2 * half * fx, 0, 0, L.width, L.height);
  } catch (_) { /* frame not ready */ }
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(L.width / 2, 0); ctx.lineTo(L.width / 2, L.height);
  ctx.moveTo(0, L.height / 2); ctx.lineTo(L.width, L.height / 2);
  ctx.stroke();
}

async function saveFix(i, k, xy) {
  const p = ps.data.pose;
  const f = p.frames[i];
  if (xy) f.splice(1 + 3 * k, 3, xy[0], xy[1], -1);
  try {
    await api("/api/review/pose/fix", { method: "PUT", body: JSON.stringify({ folder: ps.folder, frame: p.first_frame + i,
      point: ps.data.points[k], x: xy ? xy[0] : null, y: xy ? xy[1] : null, who: $("inpReviewer").value.trim() }) });
    if (!xy) await loadPose(ps.folder);
    else drawPose();
  } catch (err) {
    setStatus("stPose", err.message, "error");
  }
}

function bindPose() {
  const cv = $("cnvPose");
  const v = $("vidReview");
  v.addEventListener("play", () => {
    stopPoseLoop();
    if (typeof v.requestVideoFrameCallback === "function") {
      ps.rvfc = v.requestVideoFrameCallback(poseLoop);
    } else {
      ps.raf = requestAnimationFrame(poseLoop);
    }
  });
  v.addEventListener("pause", stopPoseLoop);
  for (const ev of ["seeked", "timeupdate", "loadeddata"]) v.addEventListener(ev, () => { if (v.paused) drawPose(); });
  window.addEventListener("resize", drawPose);
  $("chkPoseShow").addEventListener("change", () => setPoseVisible($("chkPoseShow").checked));
  if ($("btnPoseToggle")) $("btnPoseToggle").addEventListener("click", () => setPoseVisible(!$("chkPoseShow").checked));
  if ($("chkPoseOutline")) $("chkPoseOutline").addEventListener("change", drawPose);
  if ($("selPoseSize")) $("selPoseSize").addEventListener("change", drawPose);
  $("chkPoseEdit").addEventListener("change", () => {
    const on = $("chkPoseEdit").checked;
    cv.classList.toggle("editing", on);
    $("poseEditHint").classList.toggle("hidden", !on);
    $("lblPosePoint").classList.toggle("hidden", !on);
    if (on) { v.pause(); $("chkPoseShow").checked = true; drawPose(); }
  });
  cv.addEventListener("pointerdown", (e) => {
    if (!$("chkPoseEdit").checked || !ps.data || !ps.data.pose) return;
    const h = poseHit(e);
    if (h.i < 0) return;
    const add = $("selPosePoint").value;
    const k = h.best ? h.best.k : add !== "" ? Number(add) : null;
    if (k === null) return;
    v.pause();
    ps.drag = { k, i: h.i, x: h.x, y: h.y };
    cv.setPointerCapture(e.pointerId);
    $("cnvLoupe").classList.remove("hidden");
    drawLoupe(h.x, h.y);
    drawPoseOverlay();
  });
  cv.addEventListener("pointermove", (e) => {
    if (!ps.drag) return;
    const h = poseHit(e);
    ps.drag.x = Math.round(h.x * 2) / 2; // half-pixel steps
    ps.drag.y = Math.round(h.y * 2) / 2;
    drawLoupe(ps.drag.x, ps.drag.y);
    drawPoseOverlay();
  });
  const end = () => {
    if (!ps.drag) return;
    const { k, i, x, y } = ps.drag;
    ps.drag = null;
    $("cnvLoupe").classList.add("hidden");
    $("selPosePoint").value = "";
    saveFix(i, k, [x, y]);
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("dblclick", (e) => {
    const h = poseHit(e);
    if (h.best && posePoints(h.i)[h.best.k].c < 0) saveFix(h.i, h.best.k, null);
  });
  $("btnPoseRun").addEventListener("click", async () => {
    try {
      const runs_only = $("chkPoseRunsOnly").checked;
      const high_accuracy = Boolean($("chkPoseHighAcc") && $("chkPoseHighAcc").checked);
      ps.data = await (await api("/api/review/pose", { method: "POST", body: JSON.stringify({ folder: rv.cur.folder, runs_only, high_accuracy }) })).json();
      renderPoseState();
      ps.poll = setTimeout(() => loadPose(rv.cur.folder), 1500);
    } catch (err) {
      setStatus("stPose", err.message, "error");
    }
  });
  $("btnPoseBatch").addEventListener("click", async () => {
    const folders = visibleReviewSubjects().map((x) => x.folder);
    try {
      await (await api("/api/review/pose/batch", {
        method: "POST",
        body: JSON.stringify({
          folders,
          runs_only: $("chkPoseBatchRuns").checked,
          only_missing: $("chkPoseBatchMissing").checked,
          high_accuracy: Boolean($("chkPoseBatchHighAcc") && $("chkPoseBatchHighAcc").checked),
        }),
      })).json();
      pollPoseBatch();
    } catch (err) {
      setStatus("stPoseBatch", err.message, "error");
    }
  });
  $("btnPoseBatchCancel").addEventListener("click", async () => {
    await api("/api/review/pose/cancel", { method: "POST" });
    pollPoseBatch();
  });
  $("cnvDepth").addEventListener("click", (e) => {
    const rect = $("cnvDepth").getBoundingClientRect();
    const x = e.clientX - rect.left;
    const span = reviewSpan();
    const frac = Math.max(0, Math.min(1, (x - 34) / Math.max(1, rect.width - 44)));
    const t = frac * span;
    v.currentTime = t;
  });
  $("selAiProvider").addEventListener("change", () => renderAiProviderFields($("selAiProvider").value));
  $("btnAiSave").addEventListener("click", async () => {
    const prov = $("selAiProvider").value;
    try {
      await api("/api/ai/settings", {
        method: "PUT",
        body: JSON.stringify({
          provider: prov,
          api_key: $("inpAiKey").value,
          model: $("inpAiModel").value,
          base_url: prov === "openai_compat" ? $("inpAiBaseUrl").value : null,
        }),
      });
      $("inpAiKey").value = "";
      await loadPoseAISettings();
    } catch (err) {
      setStatus("stAiConfig", err.message, "error");
    }
  });
  $("btnAiClear").addEventListener("click", async () => {
    await api("/api/ai/settings", { method: "PUT", body: JSON.stringify({ provider: $("selAiProvider").value, clear: true }) });
    await loadPoseAISettings();
  });
  const runAICheck = async (suspects) => {
    if (!rv.cur) return;
    const prov = $("selAiProvider").value;
    const fi = ps.data && ps.data.pose ? (ps.data.pose.first_frame + Math.max(0, poseFrameIndex(v.currentTime || 0))) : Math.round((v.currentTime || 0) * 30);
    setStatus("stPoseAI", "AI vision elemzés folyamatban…");
    try {
      const res = await (await api("/api/review/pose/ai-check", {
        method: "POST",
        body: JSON.stringify({
          folder: rv.cur.folder,
          frame: suspects ? null : fi,
          suspects,
          apply: true,
          provider: prov,
          model: $("inpAiModel").value,
          base_url: prov === "openai_compat" ? $("inpAiBaseUrl").value : null,
        }),
      })).json();
      ps.data = { ...res.state, runner: ps.data && ps.data.runner };
      renderPoseState();
      const notes = (res.results || []).slice(0, 3).map((r) => `#${r.frame} [${r.event_assessment}]: ${r.note}`).join(" | ");
      setStatus("stPoseAI", `${res.checked} képkocka ellenőrizve, ${res.applied_points} pont frissítve (${res.provider}/${res.model}). ${notes}`, "ok");
    } catch (err) {
      setStatus("stPoseAI", err.message, "error");
    }
  };
  $("btnPoseAICur").addEventListener("click", () => runAICheck(false));
  $("btnPoseAISuspect").addEventListener("click", () => runAICheck(true));
  $("btnPoseTrain").addEventListener("click", async () => {
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    try {
      await api("/api/review/pose/train", { method: "POST", body: JSON.stringify({ kind, epochs: Number($("inpPoseEpochs").value) || 15 }) });
      loadPoseTrainStatus();
    } catch (err) {
      setStatus("stPoseTrain", err.message, "error");
    }
  });
  $("btnPoseTrainReset").addEventListener("click", async () => {
    const kind = (ps.data && ps.data.mode === "hotpad") || (rv.cur && rv.cur.test === "hotpad") ? "hotpad" : "ladder";
    await api(`/api/review/pose/train?kind=${encodeURIComponent(kind)}`, { method: "DELETE" });
    await loadPoseTrainStatus();
    if (rv.cur) loadPose(rv.cur.folder);
  });
  loadPoseAISettings();
  $("btnPoseTrace").addEventListener("click", () => {
    ps.trace = !ps.trace;
    $("btnPoseTrace").setAttribute("aria-pressed", String(ps.trace));
    drawReplay();
  });
  $("btnPoseSave").addEventListener("click", () => {
    $("cnvReplay").toBlob((b) => {
      if (!b) return;
      const a = el("a", { href: URL.createObjectURL(b), download: rv.blind ? `vak_${blindCode(rv.cur.folder)}_reconstruction.png` : `${rv.cur.animal}_${rv.cur.session}_reconstruction.png` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    });
  });
}

function bindHotpadBeep() {
  if (!$("btnBeepScan")) return;
  $("btnBeepScan").addEventListener("click", async () => {
    if (!rv.cur || rv.cur.kind !== "hotpad") return;
    setStatus("stBeep", "Hangsáv elemzése (csippanások keresése)…");
    $("btnBeepScan").disabled = true;
    try {
      const scan = await (await api("/api/review/hotpad/beeps", {
        method: "POST",
        body: JSON.stringify({
          folder: rv.cur.folder,
          freq_min: Number($("inpRevBeepFmin").value) || 800,
          freq_max: Number($("inpRevBeepFmax").value) || 6000,
          min_snr_db: Number($("inpRevBeepSnr").value) || 12,
          cutoff_s: Number($("inpRevBeepCutoff").value) || 30,
        }),
      })).json();
      rv.cur.beep_cache = scan;
      renderHotpadBeepPanel();
      if (scan.suggestion) {
        if (scan.suggestion.t_start !== null && scan.suggestion.t_start !== undefined) {
          $("inpBeepStart").value = Number(scan.suggestion.t_start).toFixed(2);
        }
        if (scan.suggestion.t_stop !== null && scan.suggestion.t_stop !== undefined) {
          $("inpBeepStop").value = Number(scan.suggestion.t_stop).toFixed(2);
        }
        renderHotpadBeepChipsSelection();
        drawBeepWave(scan);
        updateBeepDelta();
      }
    } catch (err) {
      setStatus("stBeep", err.message, "error");
    } finally {
      $("btnBeepScan").disabled = !(rv.cur && rv.cur.video);
    }
  });
  $("btnBeepStartNow").addEventListener("click", () => {
    $("inpBeepStart").value = ($("vidReview").currentTime || 0).toFixed(2);
    updateBeepDelta();
    renderHotpadBeepChipsSelection();
    drawBeepWave(rv.cur && rv.cur.beep_cache);
  });
  $("btnBeepStopNow").addEventListener("click", () => {
    $("inpBeepStop").value = ($("vidReview").currentTime || 0).toFixed(2);
    updateBeepDelta();
    renderHotpadBeepChipsSelection();
    drawBeepWave(rv.cur && rv.cur.beep_cache);
  });
  for (const id of ["inpBeepStart", "inpBeepStop", "inpRevBeepCutoff"]) {
    $(id).addEventListener("input", () => {
      updateBeepDelta();
      renderHotpadBeepChipsSelection();
      drawBeepWave(rv.cur && rv.cur.beep_cache);
    });
  }
  $("cnvBeepWave").addEventListener("click", (e) => {
    const scan = rv.cur && rv.cur.beep_cache;
    if (!scan || !scan.duration_s) return;
    const rect = $("cnvBeepWave").getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    jumpAndListenBeep(frac * scan.duration_s);
  });
  $("btnBeepApply").addEventListener("click", async () => {
    if (!rv.cur || rv.cur.kind !== "hotpad") return;
    const tStart = Number($("inpBeepStart").value);
    const tStop = Number($("inpBeepStop").value);
    const cut = Number($("inpRevBeepCutoff").value) || 30;
    try {
      const d = await (await api("/api/review/hotpad/beeps/apply", {
        method: "PUT",
        body: JSON.stringify({ folder: rv.cur.folder, t_start: tStart, t_stop: tStop, cutoff_s: cut }),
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
      const ap = d.beep_applied || {};
      setStatus("stBeep", `Mentve: ${Number(ap.latency_s || 0).toFixed(2)} s (hang csippanás).`, "ok");
    } catch (err) {
      setStatus("stBeep", err.message, "error");
    }
  });
}

function bindReview() {
  bindPose();
  bindHotpadEndpoint();
  bindThreshold();
  $("btnAiVerdict").addEventListener("click", runAiVerdict);
  $("btnLocalTrain").addEventListener("click", trainLocalModel);
  $("btnAiAccept").addEventListener("click", acceptAiVerdicts);
  bindHotpadBeep();
  for (const id of ["selRevTest", "selRevSession", "selRevState", "selRevOrder"]) $(id).addEventListener("change", renderReviewSubjects);
  try { $("inpReviewer").value = localStorage.getItem("mks-reviewer") || ""; } catch (_) { /* storage unavailable */ }
  $("inpReviewer").addEventListener("input", saveReview);
  try {
    rv.blindCodes = JSON.parse(sessionStorage.getItem("mks-review-blind-codes") || "{}") || {};
    rv.blind = localStorage.getItem("mks-review-blind") === "1";
  } catch (_) { /* storage unavailable */ }
  if ($("chkRevBlind")) {
    $("chkRevBlind").addEventListener("change", () => setReviewBlind($("chkRevBlind").checked));
    setReviewBlind(rv.blind);
  }
  const v = $("vidReview");
  v.addEventListener("timeupdate", () => {
    if (rv.stopAt !== null && v.currentTime >= rv.stopAt) {
      v.pause();
      rv.stopAt = null;
    }
    updatePlayhead();
  });
  v.addEventListener("loadedmetadata", () => {
    rv.duration = v.duration || 0;
    v.playbackRate = Number(document.querySelector(".speed [aria-pressed='true']").dataset.speed);
    if (rv.cur) renderTimeline();
  });
  v.addEventListener("play", () => { setLabel($("btnPlay"), "Szünet"); });
  v.addEventListener("pause", () => { setLabel($("btnPlay"), "Lejátszás"); });
  $("btnPlay").addEventListener("click", () => {
    rv.stopAt = null;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  });
  $("btnPrevEv").addEventListener("click", () => gotoEvent(rv.idx - 1));
  $("btnNextEv").addEventListener("click", () => gotoEvent(rv.idx + 1));
  $("btnNextUnrev").addEventListener("click", gotoNextUnreviewed);
  $("btnPrevSuspect").addEventListener("click", () => gotoSuspect(-1));
  $("btnNextSuspect").addEventListener("click", () => gotoSuspect(1));
  $("btnRevKeys").addEventListener("click", () => { if ($("dlgRevKeys").showModal) $("dlgRevKeys").showModal(); });
  $("btnCloseRevKeys").addEventListener("click", () => $("dlgRevKeys").close());
  for (const b of document.querySelectorAll(".speed button")) {
    b.addEventListener("click", () => setReviewSpeed(Number(b.dataset.speed)));
  }
  $("revTimeline").addEventListener("click", (e) => {
    const r = $("revTimeline").getBoundingClientRect();
    const t = ((e.clientX - r.left) / r.width) * reviewSpan();
    rv.stopAt = null;
    if (rv.src) v.currentTime = Math.max(0, t);
    updatePlayhead();
  });
  $("btnPreview").addEventListener("click", async () => {
    try {
      const d = await (await api("/api/review/preview", { method: "POST", body: JSON.stringify({ folder: rv.cur.folder }) })).json();
      setReviewVideo(d);
    } catch (err) {
      setStatus("stReview", err.message, "error");
    }
  });
  document.addEventListener("keydown", onReviewKey);
  bindCompare();
}
