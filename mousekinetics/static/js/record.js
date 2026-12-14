/* MouseKinetics Studio UI: Recording page.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- phone camera section */
async function pollPhone() {
  clearTimeout(rc.phoneTimer);
  const page = $("page-felvetel");
  if (!page || page.classList.contains("hidden")) { rc.phoneTimer = setTimeout(pollPhone, 3000); return; }
  try {
    const [info, st] = await Promise.all([api("/api/network/info").then((r) => r.json()), api("/api/record/phone-status").then((r) => r.json())]);
    if (rc.phoneUrl !== info.phone_url) {
      rc.phoneUrl = info.phone_url;
      $("imgPhoneQr").src = `/api/network/qr.svg?target=phone&t=${Date.now()}`;
      $("imgPhoneQr").classList.toggle("hidden", !info.phone_url);
    }
    $("phoneUrl").textContent = info.phone_url || "A telefon-hozzáférés (Wi-Fi) ki van kapcsolva, vagy nincs HTTPS-cím. Kapcsold be a vezérlőablakban.";
    const using = rc.status && rc.status.state !== "off" && rc.camIndex === 99;
    $("phoneState").textContent = st.connected ? `A telefon kapcsolódva (${st.width} × ${st.height}, ${st.fps} kép/s a Wi-Fin)` : "A telefon még nem kapcsolódott.";
    renderPhoneChecks(st.checks || []);
    renderPhoneUploads(st.uploads || []);
    $("btnUsePhoneCam").disabled = !st.connected || using;
    setLabel($("btnUsePhoneCam"), using ? "A telefon a kamera" : "Telefon használata kameraként");
  } catch (_) { /* server busy */ }
  rc.phoneTimer = setTimeout(pollPhone, 2500);
}

// A recording the phone is sending right now: how much has arrived and how much the phone still holds.
function renderPhoneUploads(uploads) {
  const ul = $("lstPhoneUploads");
  ul.classList.toggle("hidden", !uploads.length);
  ul.innerHTML = "";
  for (const u of uploads) {
    const total = u.mb + u.pending_mb;
    const li = el("li", {}, [`⬆ ${u.file}: ${u.mb.toFixed(1).replace(".", ",")} MB megérkezett`
      + (u.pending_mb > 0 ? `, ${u.pending_mb.toFixed(1).replace(".", ",")} MB vár a telefonon` : "")
      + (u.idle_s > 10 ? ` · ${u.idle_s} s óta nem jött adat` : "")]);
    ul.appendChild(li);
    if (total > 0) {
      const bar = el("progress", { max: total, value: u.mb });
      bar.style.cssText = "display:block;width:100%;max-width:320px";
      ul.appendChild(bar);
    }
  }
}

// What the computer found in the videos the phone uploaded: missing sound, uneven frame rate, dark or unsharp film.
function renderPhoneChecks(checks) {
  const ul = $("lstPhoneChecks");
  const key = JSON.stringify(checks.map((c) => [c.file, c.time, c.analysis]));
  if (ul.dataset.key === key) return;
  ul.dataset.key = key;
  ul.innerHTML = "";
  ul.classList.toggle("hidden", !checks.length);
  for (const c of checks) {
    const bad = (c.problems || []).length > 0;
    const li = el("li", {}, [`${bad ? "⚠ " : "✓ "}${c.file}: ${bad ? c.problems.join("; ") : "rendben"}${c.audio ? " · hanggal" : ""}${c.analysis ? ` · elemzés: ${c.analysis}` : ""}`]);
    ul.appendChild(li);
  }
}

/* ---------------------------------------------------------------- phone browser as a live camera */
const phoneLive = { stream: null, rec: null, chunks: [], started: 0, ws: null, sendTimer: 0, canvas: null, sending: false, local: null };

// Sends the live picture to the computer as JPEG frames, so the Recording page can use the phone as its camera.
function startPhoneFeed() {
  stopPhoneFeed();
  const v = $("vidRemLive");
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/api/record/phone-feed`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => {
    if (typeof e.data !== "string") return;
    try { phoneLocalCommand(JSON.parse(e.data)); } catch (_) { /* not a command */ }
  };
  phoneLive.ws = ws;
  const canvas = phoneLive.canvas || document.createElement("canvas");
  phoneLive.canvas = canvas;
  const ctx = canvas.getContext("2d", { alpha: false });
  let seq = 0;
  let inflight = 0;
  let sent = 0;
  let encMs = 0;
  let t0 = performance.now();
  const tick = () => {
    if (phoneLive.ws !== ws) return;
    // up to three frames are encoded at once, because the JPEG encoder is the slow part on a phone
    if (ws.readyState === 1 && $("chkRemLiveSend").checked && v.videoWidth && ws.bufferedAmount < 800000 && inflight < 3) {
      const maxW = Number($("selRemLiveW").value) || 960;
      const scale = Math.min(1, maxW / v.videoWidth);
      const w = Math.round(v.videoWidth * scale);
      const h = Math.round(v.videoHeight * scale);
      if (canvas.width !== w) { canvas.width = w; canvas.height = h; }
      ctx.drawImage(v, 0, 0, w, h);
      const my = seq++;
      const started = performance.now();
      inflight += 1;
      canvas.toBlob(async (b) => {
        inflight -= 1;
        if (!b || ws.readyState !== 1) return;
        const body = await b.arrayBuffer();
        const out = new Uint8Array(4 + body.byteLength);
        new DataView(out.buffer).setUint32(0, my);
        out.set(new Uint8Array(body), 4);
        if (ws.readyState === 1) ws.send(out);
        sent += 1;
        encMs += performance.now() - started;
        const now = performance.now();
        if (now - t0 > 2000) {
          $("remLiveStat").textContent = `Küldés: ${(sent * 1000 / (now - t0)).toFixed(0)} kép/s, kódolás ${(encMs / sent).toFixed(0)} ms/kép, ${Math.round(body.byteLength / 1024)} KB/kép`;
          sent = 0; encMs = 0; t0 = now;
        }
      }, "image/jpeg", 0.7);
    }
    if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(tick);
    else phoneLive.sendTimer = setTimeout(tick, 8);
  };
  ws.onopen = () => tick();
}

async function uploadPhoneVideo(blob, name, animal, test, session) {
  setStatus("stRem", `Feltöltés: ${name} (${Math.round(blob.size / 1048576)} MB)…`);
  try {
    const q = new URLSearchParams({ filename: name, test: test || "", session: session || "", animal: animal || "" }).toString();
    const res = await fetch(`/api/analysis/import-video?${q}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`);
    const data = await res.json();
    setStatus("stRem", `Mentve: ${data.file}`, "ok");
  } catch (err) {
    setStatus("stRem", err.message, "error");
  }
}

// The computer starts and stops a recording (ID card, button); the phone films it at its own full frame rate and uploads it.
function phoneLocalCommand(cmd) {
  if (cmd.cmd === "start") {
    if (!phoneLive.stream || typeof MediaRecorder === "undefined") return;
    if (phoneLive.local && phoneLive.local.rec.state === "recording") phoneLive.local.rec.stop();
    const mime = phoneLiveMime();
    const rec = new MediaRecorder(phoneLive.stream, mime ? { mimeType: mime, videoBitsPerSecond: 16000000 } : {});
    const job = { rec, chunks: [], meta: cmd, mime: rec.mimeType || mime || "video/mp4" };
    phoneLive.local = job;
    rec.ondataavailable = (e) => { if (e.data && e.data.size) job.chunks.push(e.data); };
    rec.onstop = () => {
      const ext = job.mime.includes("webm") ? "webm" : "mp4";
      const stem = String(job.meta.file || "felvetel").replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_.-]/g, "_");
      uploadPhoneVideo(new Blob(job.chunks, { type: job.mime }), `${stem}.${ext}`, job.meta.animal, job.meta.test, job.meta.session);
      if (phoneLive.local === job) phoneLive.local = null;
    };
    rec.start(1000);
    setStatus("stRem", `A telefon felvesz: ${cmd.animal || ""}`);
  } else if (cmd.cmd === "stop" && phoneLive.local && phoneLive.local.rec.state === "recording") {
    phoneLive.local.rec.stop();
  }
}

function stopPhoneFeed() {
  const ws = phoneLive.ws;
  phoneLive.ws = null;
  clearTimeout(phoneLive.sendTimer);
  if (ws) { try { ws.close(); } catch (_) { /* closed */ } }
}

function phoneLiveMime() {
  const opts = ["video/mp4;codecs=avc1", "video/mp4", "video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"];
  return typeof MediaRecorder === "undefined" ? "" : (opts.find((m) => MediaRecorder.isTypeSupported(m)) || "");
}

function bindPhoneLive() {
  const btn = $("btnRemLiveCam");
  if (!btn) return;
  const secure = window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia;
  if (!secure) {
    $("btnRemLiveRec").classList.add("hidden");
    fetch("/api/network/info").then((r) => r.json()).then((d) => {
      $("remLiveInfo").textContent = d.https_url
        ? `Élő kamerához nyisd meg ezt a címet a telefonon (egyszer el kell fogadni a figyelmeztetést): ${d.https_url}`
        : "Élő kamerához kapcsold be a telefon-hozzáférést (Wi-Fi), és nyisd meg a HTTPS-címet.";
    }).catch(() => {});
    btn.disabled = true;
    return;
  }
  btn.addEventListener("click", async () => {
    if (phoneLive.stream) {
      phoneLive.stream.getTracks().forEach((t) => t.stop());
      phoneLive.stream = null;
      $("vidRemLive").classList.add("hidden");
      $("btnRemLiveRec").classList.add("hidden");
      $("lblRemLiveSend").classList.add("hidden");
      $("lblRemLiveW").classList.add("hidden");
      stopPhoneFeed();
      setLabel(btn, "Élő kamera a böngészőből (kísérleti)");
      return;
    }
    try {
      phoneLive.stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 60, min: 30 } },
      });
      const v = $("vidRemLive");
      v.srcObject = phoneLive.stream;
      v.classList.remove("hidden");
      await v.play().catch(() => {});
      const st = phoneLive.stream.getVideoTracks()[0].getSettings();
      const fps = Math.round(Number(st.frameRate) || 0);
      $("remLiveInfo").textContent = `Élő kép: ${st.width || "?"} × ${st.height || "?"} @ ${fps || "?"} fps` +
        (fps && fps < 55 ? " (a böngésző nem adott 60 fps-et; 60 fps-hez használd a Kamera appot)" : "");
      $("btnRemLiveRec").classList.remove("hidden");
      $("lblRemLiveSend").classList.remove("hidden");
      $("lblRemLiveW").classList.remove("hidden");
      startPhoneFeed();
      setLabel(btn, "Élő kamera kikapcsolása");
    } catch (err) {
      phoneLive.stream = null;
      setStatus("stRem", `A kamera nem indítható: ${err.message}`, "error");
    }
  });
  $("btnRemLiveRec").addEventListener("click", () => {
    const b = $("btnRemLiveRec");
    if (phoneLive.rec && phoneLive.rec.state === "recording") { phoneLive.rec.stop(); return; }
    if (!phoneLive.stream || typeof MediaRecorder === "undefined") {
      setStatus("stRem", "Ez a böngésző nem tud videót rögzíteni.", "error");
      return;
    }
    const mime = phoneLiveMime();
    const rec = new MediaRecorder(phoneLive.stream, mime ? { mimeType: mime, videoBitsPerSecond: 16000000 } : {});
    phoneLive.rec = rec;
    phoneLive.chunks = [];
    phoneLive.started = Date.now();
    rec.ondataavailable = (e) => { if (e.data && e.data.size) phoneLive.chunks.push(e.data); };
    rec.onstop = async () => {
      setLabel(b, "● Felvétel indítása");
      const type = rec.mimeType || mime || "video/mp4";
      const ext = type.includes("webm") ? "webm" : "mp4";
      const blob = new Blob(phoneLive.chunks, { type });
      phoneLive.chunks = [];
      const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
      const animal = $("selRemAnimal").value || "ismeretlen";
      const name = `${animal}_${stamp}.${ext}`.replace(/[^A-Za-z0-9_.-]/g, "_");
      await uploadPhoneVideo(blob, name, animal, $("selRemTest").value, $("selRemSession").value);
    };
    rec.start(1000);
    setLabel(b, "■ Felvétel leállítása");
  });
}

/* ---------------------------------------------------------------- recording */
const rc = { status: null, timer: null, liveOn: false, camIndex: null, remote: false, remoteLiveOn: false, wakeLock: null, lastSelKey: "" };

function fillRecAnimals() {
  const ids = state.rows.filter((r) => (r.Egyed_ID || "").trim() && isIncluded(r) && animalStatus(r) === "el").map((r) => r.Egyed_ID.trim());
  const items = ids.map((a) => ({ value: a, label: a }));
  fillSelect($("selRecAnimal"), items);
  if ($("selRemAnimal")) fillSelect($("selRemAnimal"), items);
}

function fmtDuration(s) {
  const t = Math.round(Number(s) || 0);
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

function syncSelectVal(id, val) {
  const sel = $(id);
  if (!sel || !val || document.activeElement === sel) return;
  if ([...sel.options].some((o) => o.value === val)) sel.value = val;
}

async function requestWakeLock() {
  if (!rc.remote || rc.wakeLock || !navigator.wakeLock) return;
  try { rc.wakeLock = await navigator.wakeLock.request("screen"); } catch (_) { /* optional */ }
}

function releaseWakeLock() {
  if (!rc.wakeLock) return;
  try { rc.wakeLock.release(); } catch (_) { /* ignore */ }
  rc.wakeLock = null;
}

function setRemoteMode(on) {
  rc.remote = Boolean(on);
  const page = $("page-felvetel");
  if (page) page.classList.toggle("remote-mode", rc.remote);
  if ($("recRemoteDeck")) $("recRemoteDeck").classList.toggle("hidden", !rc.remote);
  if ($("btnRecRemote")) $("btnRecRemote").setAttribute("aria-pressed", String(rc.remote));
  if (rc.remote) {
    requestWakeLock();
    pollRec();
  } else {
    releaseWakeLock();
  }
  if (rc.status) renderRec(rc.status);
}

async function pushRecSelection(fromRemote = false) {
  if (!state.project) return;
  const animal = $(fromRemote ? "selRemAnimal" : "selRecAnimal").value;
  const test = $(fromRemote ? "selRemTest" : "selRecTest").value;
  const session = $(fromRemote ? "selRemSession" : "selRecSession").value;
  syncSelectVal(fromRemote ? "selRecAnimal" : "selRemAnimal", animal);
  syncSelectVal(fromRemote ? "selRecTest" : "selRemTest", test);
  syncSelectVal(fromRemote ? "selRecSession" : "selRemSession", session);
  rc.lastSelKey = `${animal}|${test}|${session}`;
  try {
    renderRec(await (await api("/api/record/selection", { method: "PUT", body: JSON.stringify({ animal, test, session }) })).json());
  } catch (_) { /* ignore */ }
}

function renderQualityList(ql, st) {
  ql.innerHTML = "";
  for (const c of (st.quality && st.quality.checks) || []) {
    const li = el("li");
    li.dataset.state = c.state;
    li.append(el("b", { textContent: `${c.label}:` }), document.createTextNode(` ${c.text}`));
    ql.appendChild(li);
  }
}

function renderLiveAiList(bar, s, la) {
  bar.classList.toggle("hidden", !s.live_analysis);
  bar.innerHTML = "";
  if (!s.live_analysis) return;
  const addPill = (text, stateVal) => {
    const li = el("li", { textContent: text });
    li.dataset.state = stateVal;
    bar.appendChild(li);
  };
  if (la.error) {
    addPill(`Élő AI: ${la.error}`, "bad");
  } else {
    addPill(la.ready ? "Élő AI: aktív" : "Élő AI: várakozás", la.ready ? "ok" : "warn");
    addPill(la.mouse_detected ? "Egér: látható" : "Egér: keresés…", la.mouse_detected ? "active" : "warn");
    if (la.spine_deg !== null && la.spine_deg !== undefined) addPill(`Gerinc: ${la.spine_deg}°`, "ok");
    if (la.mode === "ladder") addPill(`Mélynyúlás (becsült): ${la.dips_est || 0}`, la.paw_dip ? "bad" : "ok");
    if (la.ai_fps > 0) addPill(`Sebesség: ${la.ai_fps} fps`, "ok");
  }
}

function renderRec(st) {
  rc.status = st;
  const on = st.state !== "off";
  const recording = st.state === "recording";
  const sel = st.selection || {};
  const selKey = `${sel.animal || ""}|${sel.test || ""}|${sel.session || ""}`;
  if (selKey !== "||" && selKey !== rc.lastSelKey) {
    rc.lastSelKey = selKey;
    for (const id of ["selRecAnimal", "selRemAnimal"]) syncSelectVal(id, sel.animal);
    for (const id of ["selRecTest", "selRemTest"]) syncSelectVal(id, sel.test);
    for (const id of ["selRecSession", "selRemSession"]) syncSelectVal(id, sel.session);
  }
  $("btnCamStop").classList.toggle("hidden", !on);
  for (const id of ["btnFindCameras", "selCamSize", "selCamFps"]) $(id).disabled = recording;
  for (const c of document.querySelectorAll(".cam-card")) {
    c.disabled = recording;
    c.setAttribute("aria-checked", String(on && Number(c.dataset.index) === rc.camIndex));
  }
  for (const id of ["secLive", "secManual"]) $(id).classList.toggle("hidden", !on);
  const wantDesktopLive = on && !rc.remote;
  const wantRemoteLive = on && rc.remote;
  if (wantDesktopLive && !rc.liveOn) {
    $("imgLive").src = `/api/record/stream.mjpg?t=${Date.now()}`;
    rc.liveOn = true;
  } else if (!wantDesktopLive && rc.liveOn) {
    $("imgLive").removeAttribute("src");
    rc.liveOn = false;
  }
  if ($("imgRemoteLive")) {
    if (wantRemoteLive && !rc.remoteLiveOn) {
      $("imgRemoteLive").src = `/api/record/stream.mjpg?t=${Date.now()}`;
      rc.remoteLiveOn = true;
    } else if (!wantRemoteLive && rc.remoteLiveOn) {
      $("imgRemoteLive").removeAttribute("src");
      rc.remoteLiveOn = false;
    }
  }
  $("recState").dataset.state = st.state;
  $("recMessage").textContent = st.message || "";
  $("recWarning").textContent = st.warning || "";
  const unk = st.unknown_animal || "";
  $("recUnknown").classList.toggle("hidden", !unk);
  if (unk && $("recUnknownId").textContent !== unk) {
    $("recUnknownId").textContent = unk;
    $("inpUnknownGroup").value = "";
  }
  setLabel($("btnWatch"), st.watching ? "Kártyafigyelés leállítása" : "Kártyafigyelés indítása");
  $("btnWatch").classList.toggle("btn-primary", !st.watching);
  $("btnRecStop").disabled = !recording;
  $("btnRecReference").classList.toggle("hidden", Boolean(st.settings && st.settings.moving_camera));
  const s = st.settings || {};
  $("chkRecLiveAi").checked = Boolean(s.live_analysis);
  if (s.live_mode) $("selRecLiveMode").value = s.live_mode;
  $("chkRecAutoAnalyze").checked = Boolean(s.auto_analyze);
  $("rowRecLiveMode").classList.toggle("hidden", !$("chkRecLiveAi").checked);
  if (on && st.width && st.fps) {
    const reqFps = Number(st.requested_fps || st.fps);
    $("camFpsHint").textContent = (reqFps >= 55 && Number(st.fps) < 40)
      ? `Aktív jel: ${st.width} × ${st.height} @ ${st.fps} fps (a telefonos Continuity Camera / USB-kamera hardveresen 30 fps-re van korlátozva; 60 fps-hez használd a Távirányító mód „Felvétel a telefon kamerájával” gombját, USB kamerát 720p módban, vagy importálj telefonos felvételt).`
      : `Aktív jel: ${st.width} × ${st.height} @ ${st.fps} fps`;
  }
  renderQualityList($("recQuality"), st);
  const la = st.live_analysis || {};
  renderLiveAiList($("recLiveAiStatus"), s, la);
  if ($("remQuality")) renderQualityList($("remQuality"), st);
  if ($("remLiveAi")) renderLiveAiList($("remLiveAi"), s, la);
  const autoMsg = $("recAutoJobMsg");
  autoMsg.classList.toggle("hidden", !st.last_auto_job);
  autoMsg.textContent = st.last_auto_job ? `Automatikus elemzés sorba állítva: ${st.last_auto_job}` : "";
  $("btnRecStop").classList.toggle("btn-primary", recording);
  const r = st.recording;
  $("recFacts").classList.toggle("hidden", !r);
  if (r) {
    factsHtml($("recFacts"), [
      ["Fájl", r.file.split(/[\\/]/).pop()], ["Állat", r.animal], ["Teszt", TEST_LABELS[r.test] || r.test],
      ["Hossz", fmtDuration(r.seconds)], ["Indító", r.trigger],
    ]);
  }
  if ($("recRemoteDeck")) {
    $("remCamOff").classList.toggle("hidden", on);
    $("remStateText").textContent = st.message || "";
    $("remDot").style.background = recording ? "var(--danger)" : (on ? "var(--accent)" : "var(--text-dim)");
    $("remTimer").textContent = r ? fmtDuration(r.seconds) : "0:00";
    $("remTimer").dataset.recording = String(recording);
    const btnRec = $("btnRemRecord");
    btnRec.disabled = !on;
    btnRec.dataset.recording = String(recording);
    btnRec.textContent = recording ? "■ Felvétel leállítása" : "● Felvétel indítása";
    $("btnRemWatch").setAttribute("aria-pressed", String(Boolean(st.watching)));
    $("btnRemWatch").disabled = !on;
    $("btnRemLiveAi").setAttribute("aria-pressed", String(Boolean(s.live_analysis)));
    $("btnRemLiveAi").disabled = !on;
    $("btnRemAutoAna").setAttribute("aria-pressed", String(Boolean(s.auto_analyze)));
    $("btnRemAutoAna").disabled = !on;
  }
  const hist = st.history || [];
  $("secRecHistory").classList.toggle("hidden", !hist.length);
  const body = $("tblRecHistory").tBodies[0];
  body.innerHTML = "";
  const freshRows = freshKeys(body, hist.map((h) => h.file));
  for (const h of hist) {
    const tr = el("tr");
    if (freshRows.has(h.file)) playFx(tr, "row-new", freshRows.get(h.file));
    for (const v of [h.file.split(/[\\/]/).pop(), h.animal, h.session, fmtDuration(h.seconds), h.trigger, h.stop_reason]) tr.appendChild(el("td", { textContent: v }));
    tr.appendChild(el("td", { className: h.quality ? "state-unknown" : "", textContent: h.quality || "rendben" }));
    body.appendChild(tr);
  }
  updateGates();
}

async function pollRec() {
  clearTimeout(rc.timer);
  try {
    renderRec(await (await api("/api/record/status")).json());
  } catch (_) { /* server busy: try again */ }
  const onPage = $("page-felvetel") && !$("page-felvetel").classList.contains("hidden");
  if ((rc.status && rc.status.state !== "off") || onPage) {
    rc.timer = setTimeout(pollRec, rc.status && rc.status.state !== "off" ? 500 : 1500);
  }
}

function recSettingsBody() {
  return {
    stop_on_same_card: $("chkRecSameStop").checked,
    moving_camera: $("chkRecMoving").checked,
    max_seconds: Math.max(1, Number($("inpRecMax").value) || 10) * 60,
    live_analysis: $("chkRecLiveAi").checked,
    live_mode: $("selRecLiveMode").value,
    auto_analyze: $("chkRecAutoAnalyze").checked,
  };
}

// Opens the chosen camera as a live preview; the card search waits for the assistant.
async function startPreview(index) {
  const [w, h] = $("selCamSize").value.split("x").map(Number);
  rc.camIndex = index;
  setStatus("stCamera", "Kamera megnyitása…");
  try {
    const body = { index, width: w, height: h, fps: Number($("selCamFps").value), watch: false, ...recSettingsBody() };
    rc.liveOn = false; // a new camera needs a new stream
    renderRec(await (await api("/api/record/camera", { method: "POST", body: JSON.stringify(body) })).json());
    setStatus("stCamera", "");
    pollRec();
  } catch (err) {
    setStatus("stCamera", err.message, "error");
    pollRec();
  }
}

function renderCameras(cameras) {
  const grid = $("camGrid");
  grid.innerHTML = "";
  for (const c of cameras) {
    const card = el("button", { type: "button", className: "cam-card" });
    card.dataset.index = String(c.index);
    card.setAttribute("role", "radio");
    card.setAttribute("aria-checked", "false");
    const img = el("img", { src: c.thumb, alt: `${c.label} képe a kereséskor` });
    const label = el("span", { textContent: c.label });
    const size = el("small", { textContent: `${c.width} × ${c.height}${c.max_fps >= 60 ? ` · max ${c.max_fps} fps` : ""}` });
    card.append(img, label, size);
    card.addEventListener("click", () => startPreview(c.index));
    grid.appendChild(card);
  }
}

function bindRecording() {
  $("btnUsePhoneCam").addEventListener("click", () => startPreview(99));
  pollPhone();
  $("btnFindCameras").addEventListener("click", async () => {
    setStatus("stCamera", "Kamerák keresése…");
    try {
      if (rc.status && rc.status.state !== "off") {
        await api("/api/record/camera", { method: "DELETE" }); // a camera in use cannot be probed
        await pollRec();
      }
      const { cameras } = await (await api("/api/record/cameras")).json();
      renderCameras(cameras);
      setStatus("stCamera", cameras.length ? "Kattints arra a kamerára, amelyikkel felveszel." : "Nem található kamera. Csatlakoztasd, és engedélyezd a kamerahozzáférést.", cameras.length ? "" : "error");
      if (cameras.length === 1) startPreview(cameras[0].index);
    } catch (err) {
      setStatus("stCamera", err.message, "error");
    }
  });
  $("selCamFps").addEventListener("change", () => {
    const fps = Number($("selCamFps").value);
    if (fps >= 120) {
      if ($("selCamSize").value === "1920x1080" || $("selCamSize").value === "3840x2160") $("selCamSize").value = "1280x720";
      $("camFpsHint").textContent = "120 fps-hez 720p vagy 480p ajánlott.";
    } else if (!rc.status || rc.status.state === "off") {
      $("camFpsHint").textContent = "";
    }
    if (rc.status && rc.status.state !== "off" && rc.camIndex !== null) startPreview(rc.camIndex);
  });
  $("selCamSize").addEventListener("change", () => {
    if (rc.status && rc.status.state !== "off" && rc.camIndex !== null) startPreview(rc.camIndex);
  });
  $("chkRecLiveAi").addEventListener("change", () => {
    $("rowRecLiveMode").classList.toggle("hidden", !$("chkRecLiveAi").checked);
  });
  $("btnCamStop").addEventListener("click", async () => {
    try {
      await api("/api/record/camera", { method: "DELETE" });
    } catch (err) {
      setStatus("stCamera", err.message, "error");
    }
    pollRec();
  });
  for (const id of ["chkRecSameStop", "inpRecMax", "chkRecMoving", "chkRecLiveAi", "selRecLiveMode", "chkRecAutoAnalyze"]) {
    $(id).addEventListener("change", async () => {
      if (!rc.status || rc.status.state === "off") return;
      try {
        renderRec(await (await api("/api/record/settings", { method: "POST", body: JSON.stringify(recSettingsBody()) })).json());
      } catch (err) {
        setStatus("stCamera", err.message, "error");
      }
    });
  }
  $("btnWatch").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/watch", { method: "POST", body: JSON.stringify({ on: !rc.status.watching }) })).json());
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecReference").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/reference", { method: "POST" })).json());
      setStatus("stRecManual", "A mostani látkép a viszonyítási alap.", "ok");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecStop").addEventListener("click", async () => {
    try {
      renderRec(await (await api("/api/record/stop", { method: "POST" })).json());
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnRecManual").addEventListener("click", async () => {
    const body = { animal: $("selRecAnimal").value, test: $("selRecTest").value, session: $("selRecSession").value };
    try {
      renderRec(await (await api("/api/record/start", { method: "POST", body: JSON.stringify(body) })).json());
      setStatus("stRecManual", "");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  for (const id of ["selRecAnimal", "selRecTest", "selRecSession"]) {
    $(id).addEventListener("change", () => pushRecSelection(false));
  }
  if ($("btnRecRemote")) {
    $("btnRecRemote").addEventListener("click", () => setRemoteMode(!rc.remote));
    $("btnRemExit").addEventListener("click", () => setRemoteMode(false));
    $("btnRemStartCam").addEventListener("click", () => startPreview(rc.camIndex !== null ? rc.camIndex : 0));
    for (const id of ["selRemAnimal", "selRemTest", "selRemSession"]) {
      $(id).addEventListener("change", () => pushRecSelection(true));
    }
    const stepAnimal = (delta) => {
      const sel = $("selRemAnimal");
      if (!sel || !sel.options.length) return;
      const cur = sel.selectedIndex < 0 ? 0 : sel.selectedIndex;
      sel.selectedIndex = (cur + delta + sel.options.length) % sel.options.length;
      pushRecSelection(true);
    };
    $("btnRemPrevAnimal").addEventListener("click", () => stepAnimal(-1));
    $("btnRemNextAnimal").addEventListener("click", () => stepAnimal(1));
    $("btnRemRecord").addEventListener("click", async () => {
      const recording = rc.status && rc.status.state === "recording";
      setStatus("stRem", "");
      try {
        if (recording) {
          renderRec(await (await api("/api/record/stop", { method: "POST" })).json());
        } else {
          const body = { animal: $("selRemAnimal").value, test: $("selRemTest").value, session: $("selRemSession").value };
          renderRec(await (await api("/api/record/start", { method: "POST", body: JSON.stringify(body) })).json());
        }
      } catch (err) {
        setStatus("stRem", err.message, "error");
      }
    });
    bindPhoneLive();
    if ($("btnRemPhoneCam")) {
      $("btnRemPhoneCam").addEventListener("click", () => $("inpRemPhoneVideo").click());
      $("inpRemPhoneVideo").addEventListener("change", async (ev) => {
        const f = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (!f) return;
        setStatus("stRem", `Feltöltés: ${f.name}…`);
        try {
          const q = new URLSearchParams({
            filename: f.name,
            test: $("selRemTest").value || "",
            session: $("selRemSession").value || "",
            animal: $("selRemAnimal").value || "",
          }).toString();
          const res = await fetch(`/api/analysis/import-video?${q}`, {
            method: "POST",
            headers: { "Content-Type": "application/octet-stream" },
            body: f,
          });
          if (!res.ok) {
            const j = await res.json().catch(() => ({}));
            throw new Error(j.detail || `HTTP ${res.status}`);
          }
          const data = await res.json();
          setStatus("stRem", `Mentve: ${data.file}${data.animal ? ` (${data.animal})` : ""}`, "ok");
          if (typeof loadHomeSummary === "function") loadHomeSummary();
        } catch (err) {
          setStatus("stRem", err.message, "error");
        }
      });
    }
    $("btnRemWatch").addEventListener("click", () => $("btnWatch").click());
    $("btnRemLiveAi").addEventListener("click", () => {
      $("chkRecLiveAi").checked = !$("chkRecLiveAi").checked;
      $("chkRecLiveAi").dispatchEvent(new Event("change"));
    });
    $("btnRemAutoAna").addEventListener("click", () => {
      $("chkRecAutoAnalyze").checked = !$("chkRecAutoAnalyze").checked;
      $("chkRecAutoAnalyze").dispatchEvent(new Event("change"));
    });
  }
}
