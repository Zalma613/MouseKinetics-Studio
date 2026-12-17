/* MouseKinetics Studio UI: In-app updater.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- in-app updater */
const upd = { data: null, poll: null, manual: false, version: "" };

/* The side menu has one version item: "v1.10.50", or "v1.10.50 → v1.10.51" (a link to the settings) when a newer one exists. */
function renderFootVersion() {
  const e = $("footVersion");
  if (!e) return;
  const u = upd.data;
  const newer = Boolean(u && u.available && u.latest_version);
  e.textContent = newer ? `${upd.version} → ${u.latest_version}` : upd.version || "…";
  e.classList.toggle("is-update", newer);
  e.title = newer ? "Új verzió érhető el" : "";
  if (newer) e.setAttribute("role", "button");
  else e.removeAttribute("role");
  e.tabIndex = newer ? 0 : -1;
}

/* One line for the update banner: the first line of the release notes, never a repeat of the title. */
function updateSubtitle(u, st, msg) {
  if (st !== "available" && st !== "idle") return msg;
  const first = (u.release_notes || "").split("\n").map((l) => l.replace(/^[#>*\-\s]+/, "").replace(/\*\*/g, "").trim()).find(Boolean) || "";
  return first.length > 140 ? `${first.slice(0, 137)}…` : first;
}

function renderUpdate(u) {
  if (!u) return;
  upd.data = u;
  const st = u.state || "idle";
  const showBanner = Boolean(u.available) || ["downloading", "installing", "restarting", "opened", "error"].includes(st);
  $("homeUpdateBanner").classList.toggle("hidden", !showBanner);

  renderFootVersion();

  const sizeTxt = u.asset_size_mb ? ` (${u.asset_size_mb} MB)` : "";
  $("updBannerTitle").textContent = u.available
    ? `Új verzió érhető el: ${u.latest_version}${sizeTxt}`
    : (st === "error" ? "Frissítés" : (u.latest_version || "Frissítés"));

  let msg = u.message || "";
  if (st === "downloading" && u.total_mb) {
    msg = `${u.downloaded_mb} / ${u.total_mb} MB (${u.progress_pct}%)`;
  }
  $("updBannerMsg").textContent = updateSubtitle(u, st, msg);

  const notes = (u.release_notes || "").trim();
  $("updNotesWrap").classList.toggle("hidden", !notes);
  $("updNotesText").textContent = notes;

  const busy = ["downloading", "installing", "restarting"].includes(st);
  const prog = $("updProgress");
  prog.classList.toggle("hidden", !["downloading", "installing"].includes(st));
  if (st === "downloading") prog.value = u.progress_pct || 0;
  else if (st === "installing") prog.removeAttribute("value");
  else prog.value = 100;

  const btnInst = $("btnInstallUpdate");
  btnInst.classList.toggle("hidden", !u.can_auto_install && !busy);
  btnInst.disabled = busy || st === "opened";
  btnInst.textContent = st === "downloading"
    ? "Letöltés…"
    : (st === "installing" ? "Telepítés…" : (st === "restarting" ? "Újraindítás…" : "Letöltés és telepítés"));

  const lnk = $("lnkUpdateRelease");
  lnk.href = u.release_url || "#";
  lnk.classList.toggle("hidden", !u.release_url);

  const btnChk = $("btnSettingsCheckUpd");
  if (btnChk) {
    btnChk.disabled = st === "checking" || busy;
    if (upd.manual && st !== "checking") {
      upd.manual = false;
      btnChk.textContent = "Frissítés keresése";
    }
  }

  clearTimeout(upd.poll);
  if (["checking", "downloading", "installing"].includes(st)) {
    upd.poll = setTimeout(pollUpdateStatus, 500);
  }
  if ($("stSettingsUpd")) {
    const baseMsg = msg || `v${u.current_version || ""}`;
    setStatus("stSettingsUpd", baseMsg, st === "error" || st === "offline" ? "error" : (u.available ? "" : "ok"));
  }
  if ($("btnSettingsInstallUpd")) {
    $("btnSettingsInstallUpd").classList.toggle("hidden", !u.available || (!u.can_auto_install && !busy));
    $("btnSettingsInstallUpd").disabled = busy || st === "opened";
  }
  if ($("secUpdateSettings") && (u.available || ["downloading", "installing", "restarting", "error"].includes(st))) {
    $("secUpdateSettings").open = true;
  }
}

async function loadNetworkInfo() {
  try {
    const d = await (await api("/api/network/info")).json();
    const card = $("netCard");
    if (d.lan_enabled && d.lan_url) {
      setStatus("stNetInfo", `Telefon / Wi-Fi elérés bekapcsolva: ${d.lan_url}`, "ok");
      $("inpNetUrl").value = d.lan_url;
      $("imgNetQr").src = `/api/network/qr.svg?t=${Date.now()}`;
      card.classList.remove("hidden");
    } else if (d.lan_enabled) {
      setStatus("stNetInfo", "A Wi-Fi elérés be van kapcsolva, de nincs helyi Wi-Fi IP-cím.");
      card.classList.add("hidden");
    } else {
      setStatus("stNetInfo", `Csak helyi gépről elérhető (${d.local_url}). Kapcsold be az asztali ablakban: TELEFON / WI-FI → BE.`);
      card.classList.add("hidden");
    }
  } catch (_) { /* ignore */ }
}

async function pollUpdateStatus() {
  try {
    renderUpdate(await (await api("/api/update/status")).json());
  } catch (_) { /* server might be restarting */ }
}

async function checkForUpdate(force = false) {
  upd.manual = force;
  const btn = $("btnSettingsCheckUpd");
  if (force && btn) {
    btn.disabled = true;
    btn.textContent = "Keresés…";
  }
  try {
    const data = await (await api(`/api/update/check?force=${force ? "true" : "false"}`, { method: "POST" })).json();
    renderUpdate(data);
  } catch (_) {
    upd.manual = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Frissítés keresése";
    }
  }
}

async function startUpdateInstall() {
  $("btnInstallUpdate").disabled = true;
  try {
    const data = await (await api("/api/update/install", { method: "POST" })).json();
    renderUpdate(data);
  } catch (err) {
    $("updBannerMsg").textContent = err.message;
    $("btnInstallUpdate").disabled = false;
  }
}
