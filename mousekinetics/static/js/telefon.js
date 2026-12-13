/* MouseKinetics Studio: camera-only page for a phone (/telefon).
 * It shows the camera, sends a small live picture to the computer, and films what the computer asks for.
 * The film is sent to the computer piece by piece while it is recorded, so the phone needs hardly any free space. */
"use strict";

const $ = (id) => document.getElementById(id);
const T = { stream: null, ws: null, canvas: document.createElement("canvas"), inflight: 0, seq: 0, rec: null, job: null, wake: null, retry: 0 };

function setMsg(text, cls) {
  $("msg").textContent = text;
  $("dot").className = `dot ${cls || ""}`;
}

function mimeType() {
  if (typeof MediaRecorder === "undefined") return "";
  return ["video/mp4;codecs=avc1", "video/mp4", "video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find((m) => MediaRecorder.isTypeSupported(m)) || "";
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
  try {
    T.stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 60, min: 30 } },
    });
  } catch (err) {
    $("blockedMsg").textContent = `A kamera nem indítható: ${err.message}. Engedélyezd a kamerát a böngészőben.`;
    $("blocked").classList.remove("hidden");
    return;
  }
  $("vid").srcObject = T.stream;
  await $("vid").play().catch(() => {});
  const st = T.stream.getVideoTracks()[0].getSettings();
  $("info").textContent = `${st.width || "?"} × ${st.height || "?"} @ ${Math.round(st.frameRate || 0) || "?"} fps`;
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
    try { onCommand(JSON.parse(e.data)); } catch (_) { /* not a command */ }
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
  const rec = new MediaRecorder(T.stream, mime ? { mimeType: mime, videoBitsPerSecond: Number($("selBr").value) } : {});
  const type = rec.mimeType || mime || "video/mp4";
  const ext = type.includes("webm") ? "webm" : "mp4";
  const stem = String(cmd.file || "felvetel").replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_.-]/g, "_");
  const job = { id: newId(), name: `${stem}.${ext}`, meta: cmd, queue: [], n: 0, sentBytes: 0, finished: false, sending: false };
  T.rec = rec;
  T.job = job;
  rec.ondataavailable = (e) => { if (e.data && e.data.size) { job.queue.push(e.data); send(job); } };
  rec.onstop = () => { job.finished = true; send(job); };
  rec.start(1000);
  setMsg(`Felvétel: ${cmd.animal || ""}`, "rec");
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
        $("up").textContent = `Mentve a gépen: ${job.name}`;
        if (T.job === job) T.job = null;
        setMsg("Kapcsolódva a géphez", "ok");
        break;
      }
    }
  } finally {
    job.sending = false;
  }
}

$("btnGear").addEventListener("click", () => $("settings").classList.toggle("open"));
$("btnRetry").addEventListener("click", startCamera);
window.addEventListener("beforeunload", (e) => { if (T.job) { e.preventDefault(); e.returnValue = ""; } });
startCamera();
