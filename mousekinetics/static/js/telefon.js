/* MouseKinetics Studio: camera-only page for a phone (/telefon).
 * It shows the camera, sends a small live picture to the computer, and films what the computer asks for.
 * The film is sent to the computer piece by piece while it is recorded, so the phone needs hardly any free space. */
"use strict";

const $ = (id) => document.getElementById(id);
const T = {
  stream: null, ws: null, canvas: document.createElement("canvas"), inflight: 0, seq: 0, rec: null, job: null, wake: null, retry: 0,
  hasAudio: false, locked: false, torch: false, qcount: {}, qn: 0, tilt: null,
};
const IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

function setMsg(text, cls) {
  $("msg").textContent = text;
  $("dot").className = `dot ${cls || ""}`;
}

function mimeType() {
  if (typeof MediaRecorder === "undefined") return "";
  return ["video/mp4;codecs=avc1,mp4a.40.2", "video/mp4;codecs=avc1", "video/mp4", "video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find((m) => MediaRecorder.isTypeSupported(m)) || "";
}

async function keepAwake() {
  try { if (navigator.wakeLock && !T.wake) T.wake = await navigator.wakeLock.request("screen"); } catch (_) { /* optional */ }
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { T.wake = null; keepAwake(); } });

async function startCamera() {
  $("blocked").classList.add("hidden");
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    $("blockedMsg").textContent = "A kamerához HTTPS-címen kell megnyitni az oldalt. Olvasd be újra a QR-kódot a gép Felvétel oldaláról.";
    $("blocked").classList.remove("hidden");
    return;
  }
  const video = { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 60, min: 30 } };
  const relaxed = { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 60 } }; // nothing is a must
  // the sound is raw on purpose: echo cancelling and noise reduction would also remove the hot plate's steady beep
  const audio = { echoCancellation: false, noiseSuppression: false, autoGainControl: false };
  const open = async (v, a) => {
    try { return await navigator.mediaDevices.getUserMedia({ audio: a, video: v }); } catch (err) {
      if (err && err.name === "OverconstrainedError" && v === video) return open(relaxed, a); // a camera that cannot do 30 fps: take what it gives
      throw err;
    }
  };
  try {
    try {
      T.stream = await open(video, audio);
    } catch (err) {
      if (!err || (err.name !== "NotAllowedError" && err.name !== "NotFoundError" && err.name !== "OverconstrainedError")) throw err;
      T.stream = await open(video, false); // microphone refused or missing: film without sound
    }
    T.hasAudio = T.stream.getAudioTracks().length > 0;
  } catch (err) {
    $("blockedMsg").textContent = `A kamera nem indítható: ${err.message || err.name}. Engedélyezd a kamerát a böngészőben.`;
    $("blocked").classList.remove("hidden");
    return;
  }
  $("vid").srcObject = T.stream;
  await $("vid").play().catch(() => {});
  const st = T.stream.getVideoTracks()[0].getSettings();
  $("info").textContent = `${st.width || "?"} × ${st.height || "?"} @ ${Math.round(st.frameRate || 0) || "?"} fps${T.hasAudio ? " · 🎙" : ""}`;
  setupControls();
  drawGrid();
  keepAwake();
  connect();
}

/* ------------------------------------------------------------- live picture to the computer */
function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/record/phone-feed`);
  ws.binaryType = "arraybuffer";
  T.ws = ws;
  ws.onopen = () => { T.retry = 0; setMsg(T.job ? "Felvétel…" : "Kapcsolódva a géphez", T.job ? "rec" : "ok"); pump(ws); };
  ws.onmessage = (e) => {
    if (typeof e.data !== "string") return;
    try {
      const m = JSON.parse(e.data);
      if (m.quality) showQuality(m.quality); else if (m.ack === undefined) onCommand(m);
    } catch (_) { /* not a command */ }
  };
  ws.onclose = () => {
    if (T.ws !== ws) return;
    setMsg("Újracsatlakozás a géphez…", T.job ? "rec" : "");
    setTimeout(connect, Math.min(5000, 500 + 500 * (T.retry += 1)));
  };
}

function pump(ws) {
  const v = $("vid");
  const ctx = T.canvas.getContext("2d", { alpha: false });
  const tick = () => {
    if (T.ws !== ws) return;
    if (ws.readyState === 1 && v.videoWidth && ws.bufferedAmount < 800000 && T.inflight < 3) {
      const scale = Math.min(1, Number($("selW").value) / v.videoWidth);
      const w = Math.round(v.videoWidth * scale);
      const h = Math.round(v.videoHeight * scale);
      if (T.canvas.width !== w) { T.canvas.width = w; T.canvas.height = h; }
      ctx.drawImage(v, 0, 0, w, h);
      const my = T.seq++;
      T.inflight += 1;
      T.canvas.toBlob(async (b) => {
        T.inflight -= 1;
        if (!b || ws.readyState !== 1) return;
        const body = await b.arrayBuffer();
        const out = new Uint8Array(4 + body.byteLength);
        new DataView(out.buffer).setUint32(0, my);
        out.set(new Uint8Array(body), 4);
        if (ws.readyState === 1) ws.send(out);
      }, "image/jpeg", 0.7);
    }
    if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(tick);
    else setTimeout(tick, 8);
  };
  tick();
}

/* ------------------------------------------------------------- recording, sent piece by piece */
function newId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(9)), (x) => x.toString(36).padStart(2, "0")).join("").slice(0, 18);
}

function onCommand(cmd) {
  if (cmd.cmd === "start" && T.stream) startRecording(cmd);
  else if (cmd.cmd === "stop" && T.job && T.rec.state === "recording") T.rec.stop();
}

function startRecording(cmd) {
  if (T.job) T.rec.stop();
  const mime = mimeType();
  const wantAudio = T.hasAudio && ($("selAudio").value === "on" || ($("selAudio").value === "auto" && cmd.test === "hotpad"));
  const tracks = [...T.stream.getVideoTracks(), ...(wantAudio ? T.stream.getAudioTracks() : [])];
  const rec = new MediaRecorder(new MediaStream(tracks), mime ? { mimeType: mime, videoBitsPerSecond: Number($("selBr").value) } : {});
  const type = rec.mimeType || mime || "video/mp4";
  const ext = type.includes("webm") ? "webm" : "mp4";
  const stem = String(cmd.file || "felvetel").replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_.-]/g, "_");
  T.qcount = {}; T.qn = 0;
  const job = { id: newId(), name: `${stem}.${ext}`, meta: cmd, queue: [], n: 0, sentBytes: 0, finished: false, sending: false };
  T.rec = rec;
  T.job = job;
  rec.ondataavailable = (e) => { if (e.data && e.data.size) { job.queue.push(e.data); send(job); } };
  rec.onstop = () => { job.finished = true; send(job); };
  rec.start(1000);
  setMsg(`Felvétel: ${cmd.animal || ""}${wantAudio ? " 🎙" : ""}`, "rec");
  if (cmd.test === "hotpad" && !wantAudio) $("up").textContent = T.hasAudio ? "Hang kikapcsolva: a csippanás nem mérhető" : "Nincs mikrofon-engedély: a csippanás nem mérhető";
}

async function send(job) {
  if (job.sending) return;
  job.sending = true;
  try {
    while (job.queue.length || job.finished) {
      const last = job.finished && job.queue.length <= 1;
      const blob = job.queue[0] || new Blob([]);
      const q = new URLSearchParams({
        id: job.id, n: String(job.n), filename: job.name, last: last ? "1" : "0",
        test: job.meta.test || "", session: job.meta.session || "", animal: job.meta.animal || "",
      });
      let res;
      try {
        res = await fetch(`/api/record/phone-chunk?${q}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob });
      } catch (_) {
        await new Promise((r) => setTimeout(r, 1000)); // Wi-Fi gap: keep the pieces and try again
        continue;
      }
      if (res.status === 409) { // the computer is further back or ahead: continue from where it is
        const exp = Number(res.headers.get("X-Expected"));
        if (Number.isFinite(exp) && exp < job.n) { setMsg("A gép újraindult, a felvétel nem menthető.", ""); if (T.job === job) T.job = null; break; }
        await new Promise((r) => setTimeout(r, 500));
        continue;
      }
      if (!res.ok) { $("up").textContent = (await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`; await new Promise((r) => setTimeout(r, 2000)); continue; }
      job.queue.shift();
      job.n += 1;
      job.sentBytes += blob.size;
      $("up").textContent = `Elküldve: ${(job.sentBytes / 1048576).toFixed(1)} MB` + (job.queue.length > 3 ? ` · vár: ${job.queue.length} s` : "");
      if (last) {
        $("up").textContent = `Mentve a gépen: ${job.name}${recapProblems()}`;
        if (T.job === job) T.job = null;
        setMsg("Kapcsolódva a géphez", "ok");
        break;
      }
    }
  } finally {
    job.sending = false;
  }
}

/* ------------------------------------------------------------- picture check, shown where the camera is */
function showQuality(q) {
  const bad = (q.checks || []).filter((c) => c.state !== "ok" && c.key !== "fps");
  const el = $("qual");
  el.className = `bar top ${bad.length ? (q.state === "bad" ? "bad" : "warn") : ""}`;
  el.classList.toggle("hidden", !bad.length && !T.job);
  el.textContent = bad.length ? bad.map((c) => c.text).join(" · ") : "Kép rendben";
  if (T.job) {
    T.qn += 1;
    bad.forEach((c) => { const k = c.text.split(" (")[0]; T.qcount[k] = (T.qcount[k] || 0) + 1; });
  }
}

function recapProblems() {
  if (!T.qn) return "";
  const parts = Object.entries(T.qcount).filter(([, v]) => v / T.qn > 0.1).map(([k, v]) => `${k} ${Math.round(100 * v / T.qn)}%`);
  return parts.length ? ` · Figyelem: ${parts.join(", ")}` : " · Kép rendben";
}

/* ------------------------------------------------------------- grid, tilt and orientation */
function drawGrid() {
  const c = $("grid");
  c.width = window.innerWidth * (window.devicePixelRatio || 1);
  c.height = window.innerHeight * (window.devicePixelRatio || 1);
  const g = c.getContext("2d");
  g.clearRect(0, 0, c.width, c.height);
  if (!$("chkGrid").checked) return;
  g.strokeStyle = "rgba(255,255,255,.55)";
  g.lineWidth = Math.max(1, c.width / 600);
  g.beginPath();
  for (let i = 1; i < 3; i++) {
    g.moveTo(c.width * i / 3, 0); g.lineTo(c.width * i / 3, c.height);
    g.moveTo(0, c.height * i / 3); g.lineTo(c.width, c.height * i / 3);
  }
  g.stroke();
  g.strokeStyle = "rgba(62,207,142,.9)"; // centre cross
  const cx = c.width / 2, cy = c.height / 2, r = c.width / 28;
  g.beginPath(); g.moveTo(cx - r, cy); g.lineTo(cx + r, cy); g.moveTo(cx, cy - r); g.lineTo(cx, cy + r); g.stroke();
}

function orientationName() { return window.innerWidth > window.innerHeight ? "fekvő" : "álló"; }

function loadRef() {
  try { return JSON.parse(localStorage.getItem("mks-phone-ref") || "null"); } catch (_) { return null; }
}

function onTilt(e) {
  if (e.beta == null || e.gamma == null) return;
  T.tilt = { beta: e.beta, gamma: e.gamma };
  const ref = loadRef();
  const el = $("tilt");
  if (!ref) { el.textContent = `${e.beta.toFixed(0)}° / ${e.gamma.toFixed(0)}°`; el.className = ""; return; }
  const db = e.beta - ref.beta, dg = e.gamma - ref.gamma;
  const off = Math.abs(db) > 1.5 || Math.abs(dg) > 1.5 || ref.orient !== orientationName();
  el.textContent = ref.orient !== orientationName() ? `Más tájolás (${ref.orient})` : `Δ ${db.toFixed(1)}° / ${dg.toFixed(1)}°`;
  el.className = off ? "off" : "";
}

async function enableTilt() {
  try {
    if (typeof DeviceOrientationEvent !== "undefined" && DeviceOrientationEvent.requestPermission) {
      if ((await DeviceOrientationEvent.requestPermission()) !== "granted") return false; // iPhone asks once, on a tap
    }
    window.addEventListener("deviceorientation", onTilt);
    return true;
  } catch (_) { return false; }
}

/* ------------------------------------------------------------- focus, exposure and white balance lock, lamp */
function setupControls() {
  const tr = T.stream.getVideoTracks()[0];
  const caps = tr.getCapabilities ? tr.getCapabilities() : {};
  $("btnTorch").classList.toggle("hidden", !caps.torch);
  const can = ["focusMode", "exposureMode", "whiteBalanceMode"].some((k) => (caps[k] || []).includes("manual"));
  if (!can) {
    $("hint").textContent = IOS
      ? "iPhone: a Safari nem engedi a fókusz- és fényzárat weboldalnak. Állandó fényben és fix távolságból filmezz, a gép ellenőrzi a képet."
      : "Ez a telefon nem enged fókusz- és fényzárat a böngészőből.";
  }
}

async function lockCamera() {
  const tr = T.stream.getVideoTracks()[0];
  const caps = tr.getCapabilities ? tr.getCapabilities() : {};
  const st = tr.getSettings();
  const done = [];
  const tries = [
    ["fókusz", "focusMode", { focusMode: "manual", ...(st.focusDistance != null ? { focusDistance: st.focusDistance } : {}) }, { focusMode: "continuous" }],
    ["fény", "exposureMode", { exposureMode: "manual", ...(st.exposureTime ? { exposureTime: st.exposureTime } : {}), ...(st.iso ? { iso: st.iso } : {}) }, { exposureMode: "continuous" }],
    ["fehéregyensúly", "whiteBalanceMode", { whiteBalanceMode: "manual", ...(st.colorTemperature ? { colorTemperature: st.colorTemperature } : {}) }, { whiteBalanceMode: "continuous" }],
  ];
  for (const [name, key, lockC, freeC] of tries) {
    if (!(caps[key] || []).includes("manual")) continue;
    try { await tr.applyConstraints({ advanced: [T.locked ? freeC : lockC] }); done.push(name); } catch (_) { /* not accepted */ }
  }
  if (!done.length) { $("hint").textContent = "Ez a telefon nem enged zárat a böngészőből."; return; }
  T.locked = !T.locked;
  $("btnLock").textContent = T.locked ? "Zár feloldása" : "Fókusz és fény rögzítése";
  $("hint").textContent = `${T.locked ? "Rögzítve" : "Feloldva"}: ${done.join(", ")}`;
}

async function toggleTorch() {
  const tr = T.stream.getVideoTracks()[0];
  try { await tr.applyConstraints({ advanced: [{ torch: !T.torch }] }); T.torch = !T.torch; } catch (_) { $("hint").textContent = "A lámpa nem kapcsolható."; }
}

async function saveReference() {
  const ok = await enableTilt();
  const t = T.tilt;
  if (t) localStorage.setItem("mks-phone-ref", JSON.stringify({ beta: t.beta, gamma: t.gamma, orient: orientationName() }));
  else localStorage.setItem("mks-phone-ref", JSON.stringify({ beta: 0, gamma: 0, orient: orientationName() }));
  if (T.ws && T.ws.readyState === 1) T.ws.send("reference"); // the computer remembers the picture too, so a bump shows as a warning
  $("hint").textContent = `Mentve: ${orientationName()} tájolás${t ? ", dőlésszög" : ""} és kép. Ha elmozdul, a rács fölött jelzi.`;
  if (!ok) $("hint").textContent += " (a dőlésmérés engedélyét nem kaptuk meg)";
}

$("btnLock").addEventListener("click", lockCamera);
$("btnTorch").addEventListener("click", toggleTorch);
$("btnRef").addEventListener("click", saveReference);
$("chkGrid").addEventListener("change", drawGrid);
window.addEventListener("resize", drawGrid);
if (loadRef()) enableTilt(); // already allowed earlier (everywhere except the first iPhone tap)
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

$("btnGear").addEventListener("click", () => $("settings").classList.toggle("open"));
$("btnRetry").addEventListener("click", startCamera);
window.addEventListener("beforeunload", (e) => { if (T.job) { e.preventDefault(); e.returnValue = ""; } });
startCamera();
