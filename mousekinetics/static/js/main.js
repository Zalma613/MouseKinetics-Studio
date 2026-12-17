/* MouseKinetics Studio UI: Startup: health check, global bindings, DOMContentLoaded init, PWA.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- startup */
async function loadHealth() {
  try {
    const h = await (await api("/api/health")).json();
    upd.version = `v${h.version}`;
    renderFootVersion();
    $("footDevice").textContent = h.device.label;
    $("footDevice").title = h.device.label;
    window.mksDevice = h.device;
    updateSkinChrome();
    if ($("homeStatDevice")) $("homeStatDevice").textContent = h.device.label;
    fillSelect($("selArucoDict"), h.aruco_dictionaries.map((d) => ({ value: d, label: d })));
    fillSelect($("selCalDict"), h.aruco_dictionaries.map((d) => ({ value: d, label: d })));
    if (cal.setup) $("selCalDict").value = cal.setup.dictionary;
    state.presets = h.aruco_presets;
    fillSelect($("selArucoPreset"), Object.entries(h.aruco_presets).map(([k, p]) => ({ value: k, label: p.label })));
    updateMarkerPreview();
  } catch (_) {
    $("footDevice").textContent = "nem elérhető";
  }
}


/* G, then a key, switches page without the mouse: H home, 1-7 the steps, N journal, E export, J log, S settings.
 * Off on the Review page (its own keys) and while typing. */
const PAGE_CHORDS = { h: "home", 1: "projekt", 2: "elokeszites", 3: "felvetel", 4: "kalibracio", 5: "elemzes", 6: "atnezes", 7: "statisztika",
  n: "naplo", e: "export", j: "jegyzokonyv", s: "beallitasok" };

function bindPageChords() {
  let armed = 0;
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
    const onReview = !$("page-atnezes").classList.contains("hidden");
    const k = e.key.toLowerCase();
    if (!armed || Date.now() - armed > 1500) {
      armed = 0;
      if (k === "g" && !onReview) armed = Date.now();
      return;
    }
    armed = 0;
    if (PAGE_CHORDS[k] && !onReview) {
      e.preventDefault();
      showPage(PAGE_CHORDS[k]);
    }
  });
  const keys = Object.entries(PAGE_CHORDS);
  for (const btn of document.querySelectorAll(".step[data-page]")) {
    const hit = keys.find(([, page]) => page === btn.dataset.page);
    if (hit) btn.title = `G, majd ${hit[0].toUpperCase()}`;
  }
}

function bind() {
  bindBackup();
  for (const btn of document.querySelectorAll(".step, .mob-tab")) btn.addEventListener("click", () => showPage(btn.dataset.page));
  for (const btn of document.querySelectorAll("[data-goto]")) btn.addEventListener("click", () => showPage(btn.dataset.goto, { openFold: btn.dataset.openFold || "" }));
  bindPageChords();
  const railScroll = document.querySelector(".rail-scroll");
  if (railScroll) {
    railScroll.addEventListener("scroll", updateRailFade, { passive: true });
    window.addEventListener("resize", updateRailFade);
    requestAnimationFrame(updateRailFade);
    window.addEventListener("load", updateRailFade);
  }
  if ($("btnHomeNext")) $("btnHomeNext").addEventListener("click", () => showPage($("btnHomeNext").dataset.goto));
  if ($("btnMobileMenu")) $("btnMobileMenu").addEventListener("click", () => setRailOpen(!$("appRail").classList.contains("open")));
  if ($("btnCloseRail")) $("btnCloseRail").addEventListener("click", () => setRailOpen(false));
  if ($("railBackdrop")) $("railBackdrop").addEventListener("click", () => setRailOpen(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("appRail") && $("appRail").classList.contains("open")) setRailOpen(false); });

  for (const b of document.querySelectorAll("[data-browse]")) {
    b.addEventListener("click", async () => {
      try {
        const p = await browse(b.dataset.browse, b.dataset.title || "");
        if (!p) return;
        $(b.dataset.target).value = p;
        if (b.dataset.target === "inpOpenFolder") $("btnOpen").click();
      } catch (err) {
        setStatus(b.dataset.target === "inpOpenFolder" ? "stOpen" : "stSettings", err.message, "error");
      }
    });
  }

  $("btnAddMarker").addEventListener("click", () => {
    const tr = markerRow();
    $("tblMarkers").tBodies[0].appendChild(tr);
    tr.querySelector("input").focus();
  });
  $("btnSaveMarkers").addEventListener("click", async () => {
    try {
      const body = { markers: readMarkers(), marker_size_mm: Number(String($("inpMarkerSize").value).replace(",", ".")), dictionary: $("selCalDict").value };
      renderCalib(await (await api("/api/calib/setup", { method: "PUT", body: JSON.stringify(body) })).json());
      setStatus("stMarkers", "Markerek mentve.", "ok");
      refreshFrame();
    } catch (err) {
      setStatus("stMarkers", err.message, "error");
    }
  });
  $("btnLoadModel").addEventListener("click", async () => {
    try {
      const p = await browse("file", "Válaszd ki a létramodellt (ladder_model.json)", ["json"]);
      if (!p) return;
      renderCalib(await (await api("/api/calib/model", { method: "POST", body: JSON.stringify({ path: p }) })).json());
      setStatus("stMarkers", "Létramodell betöltve.", "ok");
      refreshFrame();
    } catch (err) {
      setStatus("stMarkers", err.message, "error");
    }
  });
  bindLens();
  bindLayout();
  $("btnBrowseVideo").addEventListener("click", async () => {
    try {
      const p = await browse("file", "Válaszd ki a videót", cal.exts);
      if (!p) return;
      $("inpVideo").value = p;
      loadVideo(p);
    } catch (err) {
      setStatus("stVideo", err.message, "error");
    }
  });
  $("btnLoadVideo").addEventListener("click", () => {
    const p = $("inpVideo").value.trim();
    if (!p) {
      setStatus("stVideo", "Válassz videót.", "error");
      return;
    }
    loadVideo(p);
  });
  $("rngTime").addEventListener("input", () => {
    $("outTime").textContent = `${fmtNum(Number($("rngTime").value), 1)} s`;
    refreshFrame();
  });
  $("btnDrift").addEventListener("click", async () => {
    if (!cal.video) return;
    setStatus("stCalib", "A videó több pontján ellenőrzöm a markereket…");
    try {
      const r = await (await api("/api/calib/drift", { method: "POST", body: JSON.stringify({ path: cal.video.path, t_s: Number($("rngTime").value) }) })).json();
      setStatus("stCalib", r.message.charAt(0).toUpperCase() + r.message.slice(1) + ".", r.ok ? "ok" : "error");
    } catch (err) {
      setStatus("stCalib", err.message, "error");
    }
  });
  $("btnSaveCalib").addEventListener("click", async () => {
    if (!cal.video) return;
    setStatus("stCalib", "Mentés, a kamera ellenőrzésével…");
    try {
      const r = await (await api("/api/calib/save", { method: "POST", body: JSON.stringify({ path: cal.video.path, t_s: Number($("rngTime").value) }) })).json();
      renderCalib(r);
      const camera = r.drift ? ` ${r.drift.message.charAt(0).toUpperCase() + r.drift.message.slice(1)}.` : "";
      setStatus("stCalib", `Mentve: kalibracio/${r.file}.${camera}`, r.drift && r.drift.moved ? "error" : "ok");
    } catch (err) {
      setStatus("stCalib", err.message, "error");
    }
  });

  $("btnOpen").addEventListener("click", async () => {
    setStatus("stOpen", "Megnyitás…");
    try {
      const p = await (await api("/api/project/open", { method: "POST", body: JSON.stringify({ folder: $("inpOpenFolder").value.trim() }) })).json();
      applyProject(p);
      setStatus("stOpen", "");
      setStatus("stSettings", `Megnyitva: ${p.name}`, "ok");
    } catch (err) {
      setStatus("stOpen", err.message, "error");
    }
  });

  $("btnSwitchProject").addEventListener("click", () => {
    state.project = null;
    state.rows = [];
    $("footProject").textContent = "–";
    $("footAnimals").textContent = "–";
    if ($("mobileProjPill")) $("mobileProjPill").classList.add("hidden");
    document.querySelector('[data-state-for="projekt"]').textContent = "Nincs megnyitva";
    applyStepStates({});
    updateGates();
    updatePrepAvailability();
    setMode("create");
    fillSettings(null);
    $("inpFolder").value = "";
    setStatus("stSettings", "");
    loadHomeSummary();
    $("inpOpenFolder").focus();
  });

  $("btnHomeOpen").addEventListener("click", () => {
    showPage("projekt");
    $("inpOpenFolder").focus();
  });
  $("btnHomeCreate").addEventListener("click", () => {
    showPage("projekt");
    $("inpFolder").focus();
  });
  $("btnHomeQuick").addEventListener("click", () => showPage("elemzes", { openFold: "foldVideoImport" }));
  $("btnHomeSwitch").addEventListener("click", () => $("btnSwitchProject").click());
  $("btnDiscoverRefresh").addEventListener("click", loadSuggestedProjects);
  const fv = $("footVersion");
  fv.addEventListener("click", () => { if (fv.classList.contains("is-update")) showPage("beallitasok"); });
  fv.addEventListener("keydown", (e) => { if (e.key === "Enter" && fv.classList.contains("is-update")) showPage("beallitasok"); });
  $("btnInstallUpdate").addEventListener("click", startUpdateInstall);
  if ($("btnSettingsCheckUpd")) $("btnSettingsCheckUpd").addEventListener("click", () => checkForUpdate(true));
  if ($("btnSettingsInstallUpd")) $("btnSettingsInstallUpd").addEventListener("click", startUpdateInstall);
  if ($("btnBrowsePoseLadder")) {
    $("btnBrowsePoseLadder").addEventListener("click", async () => {
      try {
        const p = await browse("file", "Válaszd ki a póz-modellt (.pt)", ["pt"]);
        if (p) $("inpPoseModelLadder").value = p;
      } catch (err) {
        setStatus("stPoseModels", err.message, "error");
      }
    });
  }
  if ($("btnBrowsePoseHotpad")) {
    $("btnBrowsePoseHotpad").addEventListener("click", async () => {
      try {
        const p = await browse("file", "Válaszd ki a hotpad póz-modellt (.pt)", ["pt"]);
        if (p) $("inpPoseModelHotpad").value = p;
      } catch (err) {
        setStatus("stPoseModels", err.message, "error");
      }
    });
  }
  if ($("btnSavePoseLadder")) $("btnSavePoseLadder").addEventListener("click", () => savePoseModel("ladder", $("inpPoseModelLadder").value.trim()));
  if ($("btnResetPoseLadder")) $("btnResetPoseLadder").addEventListener("click", () => savePoseModel("ladder", ""));
  if ($("btnSavePoseHotpad")) $("btnSavePoseHotpad").addEventListener("click", () => savePoseModel("hotpad", $("inpPoseModelHotpad").value.trim()));
  if ($("btnResetPoseHotpad")) $("btnResetPoseHotpad").addEventListener("click", () => savePoseModel("hotpad", ""));
  if ($("btnRefreshPoseModels")) $("btnRefreshPoseModels").addEventListener("click", loadPoseModels);
  if ($("secNetSettings")) {
    $("secNetSettings").addEventListener("toggle", () => {
      if ($("secNetSettings").open) loadNetworkInfo();
    });
  }
  if ($("btnCopyNetUrl")) {
    $("btnCopyNetUrl").addEventListener("click", async () => {
      const val = $("inpNetUrl").value;
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        flashCopied($("btnCopyNetUrl"));
        setStatus("stNetInfo", `Másolva: ${val}`, "ok");
      } catch (_) {
        $("inpNetUrl").select();
      }
    });
  }

  $("btnAddSession").addEventListener("click", () => {
    const tr = addSession({ name: "", date: "" });
    tr.querySelector("input").focus();
  });

  $("btnSaveSettings").addEventListener("click", async () => {
    const body = readSettings();
    try {
      let p;
      if (state.mode === "create") {
        body.folder = $("inpFolder").value.trim();
        if (!body.folder) throw new Error("Add meg a mappát.");
        p = await (await api("/api/project/create", { method: "POST", body: JSON.stringify(body) })).json();
        applyProject(p);
        setStatus("stSettings", `Létrehozva: ${p.name}. Most írd be az állatokat lent.`, "ok");
        const first = $("tblAnimals").querySelector("input");
        if (first) first.focus();
      } else {
        p = await (await api("/api/project/settings", { method: "PUT", body: JSON.stringify(body) })).json();
        applyProject(p, true);
        setStatus("stSettings", "Beállítások mentve.", "ok");
      }
    } catch (err) {
      setStatus("stSettings", err.message, "error");
    }
  });

  $("btnAddCol").addEventListener("click", () => {
    const name = $("inpNewCol").value.trim().replaceAll(";", " ");
    if (!name) return;
    if (state.columns.map((c) => c.toLowerCase()).includes(name.toLowerCase())) {
      setStatus("stAnimals", `Már van ${name} oszlop.`, "error");
      return;
    }
    const at = state.columns.indexOf("Bevon");
    state.columns.splice(at < 0 ? state.columns.length : at, 0, name);
    $("inpNewCol").value = "";
    renderAnimals();
    scheduleSave();
  });
  $("btnUnknownAdd").addEventListener("click", async () => {
    const id = $("recUnknownId").textContent;
    try {
      const p = await (await api("/api/project/animals/add", { method: "POST",
        body: JSON.stringify({ id, group: $("inpUnknownGroup").value.trim() }) })).json();
      applyProject(p);
      renderRec(await (await api("/api/record/unknown/clear", { method: "POST" })).json());
      setStatus("stRecManual", `${id} felvéve az állattáblába.`, "ok");
    } catch (err) {
      setStatus("stRecManual", err.message, "error");
    }
  });
  $("btnUnknownDismiss").addEventListener("click", async () => {
    renderRec(await (await api("/api/record/unknown/clear", { method: "POST" })).json());
  });

  $("btnPaste").addEventListener("click", async () => {
    try {
      const p = await (await api("/api/project/animals", { method: "PUT", body: JSON.stringify({ csv_text: $("txtPaste").value }) })).json();
      applyProject(p);
      $("txtPaste").value = "";
      setStatus("stAnimals", "Beillesztve és mentve.", "ok");
    } catch (err) {
      setStatus("stAnimals", err.message, "error");
    }
  });

  $("btnCards").addEventListener("click", () => {
    const only = splitList($("inpCardAnimals").value);
    downloadPdf("/api/prep/idcards.pdf", {
      test: $("selCardTest").value, session: $("selCardSession").value, animals: only.length ? only : null,
      size: $("selCardSize") ? $("selCardSize").value : "compact",
    }, "stCards", "id_kartyak.pdf");
  });
  if ($("selCardSize")) {
    $("selCardSize").addEventListener("change", () => {
      const lg = $("selCardSize").value === "large";
      $("cardCaption").textContent = lg
        ? "Így néz ki egy kártya. Egy A4-es lapra 8 fér (92×62 mm)."
        : "Így néz ki egy kártya. Egy A4-es lapra 18 fér (60×42 mm).";
    });
  }
  for (const id of ["selCardTest", "selCardSession", "inpCardAnimals"]) $(id).addEventListener("input", updateCardPreview);

  $("btnAruco").addEventListener("click", () => {
    const ids = splitList($("inpArucoIds").value).map(Number).filter((n) => Number.isInteger(n));
    downloadPdf("/api/prep/aruco.pdf", {
      preset: $("selArucoPreset").value, ids: ids.length ? ids : null,
      dictionary: $("selArucoDict").value, size_mm: Number($("inpArucoSize").value),
    }, "stAruco", "aruco.pdf");
  });
  for (const id of ["selArucoPreset", "inpArucoIds", "selArucoDict", "inpArucoSize"]) $(id).addEventListener("input", updateMarkerPreview);
  for (const id of ["selNameTest", "selNameSession", "inpNameAnimal", "inpNameTrial"]) $(id).addEventListener("input", updateFilename);
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  bind();
  bindRecording();
  bindAnalysis();
  bindReview();
  bindStats();
  bindJournal();
  bindAudit();
  bindProfile();
  bindExport();
  setMode("create");
  fillSettings(null);
  showPage("home");
  updatePrepAvailability();
  updateGates();
  pollRec(); // a camera may still be running from before a page reload
  api("/api/project/current").then((r) => r.json()).then((p) => { if (p.open) applyProject(p.project); }).catch(() => {}); // the open project survives a reload
  loadHealth(); // device detection can take a few seconds (PyTorch import); never blocks the controls
  initPwa();
  setTimeout(() => checkForUpdate(false), 1500);
});

function detectMobileInfo() {
  const ua = navigator.userAgent || "";
  const isIOS = /iPhone|iPad|iPod/i.test(ua) || (navigator.maxTouchPoints > 1 && /Macintosh/i.test(ua));
  const isAndroid = /Android/i.test(ua);
  const isCoarseSmall = Boolean(
    window.matchMedia && window.matchMedia("(pointer: coarse)").matches && window.innerWidth <= 900,
  );
  const isMobile = isIOS || isAndroid || isCoarseSmall;
  const isStandalone = Boolean(
    (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || window.navigator.standalone === true,
  );
  return { isMobile, isIOS, isAndroid, isStandalone };
}

function initPwa() {
  // the worker is for installing the app: only over HTTPS (the phone page registers its own), and a failure is not an error
  if ("serviceWorker" in navigator && location.protocol === "https:") {
    navigator.serviceWorker.register("/sw.js").catch((e) => console.debug("service worker not registered", e));
  }
  let deferredPrompt = null;
  const DISMISS_KEY = "mks-pwa-dismissed";
  const banner = $("pwaInstallBanner");
  const desc = $("pwaBannerDesc");
  const btnBanner = $("btnPwaBannerInstall");
  const btnDismiss = $("btnPwaBannerDismiss");
  const btnSettings = $("btnPwaInstall");
  const dlg = $("dlgPwaGuide");
  const btnCloseDlg = $("btnClosePwaGuide");

  const isDismissed = () => {
    try {
      const ts = Number(localStorage.getItem(DISMISS_KEY) || "0");
      return ts > 0 && (Date.now() - ts) < 7 * 86400 * 1000;
    } catch (_) {
      return false;
    }
  };

  const renderGuide = (info) => {
    const list = $("lstPwaSteps");
    const note = $("pwaGuideNote");
    if (!list) return;
    list.innerHTML = "";
    let steps;
    let noteTxt = "";
    if (info.isIOS) {
      steps = [
        "Koppints alul a Megosztás (↑) ikonra a Safari böngészőben.",
        "Görgess lefelé, és válaszd a „Főképernyőhöz adás” opciót.",
        "Koppints a „Hozzáadás” gombra — az ikon megjelenik a főképernyőn.",
      ];
      noteTxt = "iPhone-on Safariban nyisd meg a címet a főképernyőhöz adáshoz.";
    } else if (info.isAndroid) {
      steps = [
        "Koppints a böngésző jobb felső sarkában a Menü (⋮) ikonra.",
        "Válaszd a „Főképernyőhöz adás” vagy „Alkalmazás telepítése” lehetőséget.",
        "Erősítsd meg a „Telepítés” / „Hozzáadás” gombbal.",
      ];
      noteTxt = "Helyi Wi-Fi címen a főképernyőhöz adás a böngésző menüjéből megy.";
    } else {
      steps = [
        "Nyisd meg a böngésző menüjét vagy a megosztás gombot.",
        "Válaszd a „Főképernyőhöz adás” vagy „Alkalmazás telepítése” lehetőséget.",
      ];
    }
    for (const txt of steps) list.appendChild(el("li", { textContent: txt }));
    if (note) note.textContent = noteTxt;
  };

  const updateUI = () => {
    const info = detectMobileInfo();
    if (info.isStandalone) {
      if (banner) banner.classList.add("hidden");
      if (btnSettings) btnSettings.classList.add("hidden");
      if ($("stPwaHint")) $("stPwaHint").textContent = "Alkalmazásként telepítve.";
      return;
    }
    if (desc) {
      if (deferredPrompt) desc.textContent = "Telepítsd a főképernyőre teljes képernyős alkalmazásként.";
      else if (info.isIOS) desc.textContent = "Teljes képernyős app: Megosztás (↑) → Főképernyőhöz adás.";
      else desc.textContent = "Teljes képernyős app: böngésző menü (⋮) → Főképernyőhöz adás.";
    }
    const canShow = Boolean(deferredPrompt) || info.isMobile;
    if (banner) banner.classList.toggle("hidden", !canShow || isDismissed());
    if (btnSettings) btnSettings.classList.toggle("hidden", !canShow);
  };

  const triggerInstall = async () => {
    if (deferredPrompt) {
      deferredPrompt.prompt();
      await deferredPrompt.userChoice.catch(() => null);
      deferredPrompt = null;
      updateUI();
      return;
    }
    renderGuide(detectMobileInfo());
    if (dlg && dlg.showModal) dlg.showModal();
  };

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    updateUI();
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    if (banner) banner.classList.add("hidden");
    if (btnSettings) btnSettings.classList.add("hidden");
    if ($("stPwaHint")) $("stPwaHint").textContent = "Alkalmazásként telepítve.";
  });
  if (btnBanner) btnBanner.addEventListener("click", triggerInstall);
  if (btnSettings) btnSettings.addEventListener("click", triggerInstall);
  if (btnDismiss) {
    btnDismiss.addEventListener("click", () => {
      try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (_) { /* storage unavailable */ }
      if (banner) banner.classList.add("hidden");
    });
  }
  if (btnCloseDlg && dlg) btnCloseDlg.addEventListener("click", () => dlg.close());
  if (dlg) {
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) dlg.close();
    });
  }
  updateUI();
}
