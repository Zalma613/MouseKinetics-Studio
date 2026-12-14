/* MouseKinetics Studio UI: Light/dark theme, layout skins, palettes and accent colors.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html. */
"use strict";

/* ---------------------------------------------------------------- theme */
function _hexToAccentVars(hex, theme) {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex || "").trim());
  if (!m) return null;
  const r = parseInt(m[1].slice(0, 2), 16);
  const g = parseInt(m[1].slice(2, 4), 16);
  const b = parseInt(m[1].slice(4, 6), 16);
  const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  const mix = (c, target, amt) => Math.round(c + (target - c) * amt);
  const target = theme === "light" ? 0 : 255;
  const sr = mix(r, target, 0.22);
  const sg = mix(g, target, 0.22);
  const sb = mix(b, target, 0.22);
  const strong = `#${[sr, sg, sb].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
  return { accent: hex, strong, ink: lum > 0.6 ? "#091014" : "#ffffff" };
}

function applyTheme(choice) {
  const sys = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  const theme = choice === "light" || choice === "dark" ? choice : sys;
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.themeChoice = choice;
  $("imgLogo").src = `/brand/mousekinetics_logo_${theme === "light" ? "light" : "dark"}.svg`;
  if ($("imgMobileLogo")) $("imgMobileLogo").src = `/brand/mousekinetics_logo_${theme === "light" ? "light" : "dark"}.svg`;
  if (document.documentElement.dataset.accent === "custom") {
    let hex = "#5bc0be";
    try { hex = localStorage.getItem("mks-accent-hex") || hex; } catch (_) { /* ignore */ }
    applyAccent("custom", hex);
  }
  const meta = $("metaThemeColor");
  if (meta) {
    const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    meta.setAttribute("content", bg || (theme === "light" ? "#f1f3f6" : "#121214"));
  }
  for (const b of document.querySelectorAll("[data-theme-choice]")) b.setAttribute("aria-pressed", String(b.dataset.themeChoice === choice));
}

/* Telemetry, Terminal and Hybrid are dark in every theme, so their accents use the dark variants. */
const DARK_SKINS = ["telemetry", "terminal", "hybrid"];
const SKIN_ACCENTS = {
  telemetry: ["#94e2d5", "#cba6f7", "#89b4fa", "#a6e3a1"],
  hybrid: ["#94e2d5", "#cba6f7", "#89b4fa", "#f9e2af"],
  terminal: ["#3fe08a", "#ffb000", "#5ccfe6", "#f5f5f5"],
};

function effectiveTheme() {
  const root = document.documentElement;
  return DARK_SKINS.includes(root.dataset.skin) ? "dark" : (root.dataset.theme || "dark");
}

function renderSkinAccents(skin) {
  const box = $("skinAccentRow");
  if (!box) return;
  const list = SKIN_ACCENTS[skin] || [];
  box.classList.toggle("hidden", !list.length);
  box.textContent = "";
  const cur = document.documentElement.dataset.accent === "custom"
    ? (($("inpAccentHex") && $("inpAccentHex").value) || "").toLowerCase() : "";
  for (const hex of list) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "accent-swatch";
    b.style.setProperty("--sw", hex);
    b.title = hex;
    b.setAttribute("aria-label", `Stílus-szín ${hex}`);
    b.setAttribute("aria-pressed", String(cur === hex));
    b.addEventListener("click", () => {
      try {
        localStorage.setItem("mks-accent", "custom");
        localStorage.setItem("mks-accent-hex", hex);
      } catch (_) { /* storage unavailable */ }
      applyAccent("custom", hex);
      renderSkinAccents(document.documentElement.dataset.skin);
    });
    box.appendChild(b);
  }
}

function applySkin(choice) {
  const skin = ["studio", "clinical", "lab", "soft", "telemetry", "terminal", "hybrid"].includes(choice) ? choice : "studio";
  document.documentElement.dataset.skin = skin;
  for (const b of document.querySelectorAll("[data-skin-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.skinChoice === skin));
  }
  if (document.documentElement.dataset.accent === "custom") {
    let hex = "";
    try { hex = localStorage.getItem("mks-accent-hex") || ""; } catch (_) { /* ignore */ }
    if (hex) applyAccent("custom", hex);
  }
  renderSkinAccents(skin);
}

function applyPalette(choice) {
  const pal = ["graphite", "slate", "forest", "warm", "midnight"].includes(choice) ? choice : "graphite";
  document.documentElement.dataset.palette = pal;
  for (const b of document.querySelectorAll("[data-palette-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.paletteChoice === pal));
  }
  const meta = $("metaThemeColor");
  if (meta) {
    const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    if (bg) meta.setAttribute("content", bg);
  }
}

function applyAccent(choice, customHex) {
  const presets = ["teal", "blue", "emerald", "indigo", "violet", "amber", "rose", "cyan"];
  const root = document.documentElement;
  if (choice === "custom") {
    const hex = customHex || ($("inpAccentHex") && $("inpAccentHex").value) || "#5bc0be";
    const vars = _hexToAccentVars(hex, effectiveTheme());
    root.dataset.accent = "custom";
    if (vars) {
      root.style.setProperty("--accent", vars.accent);
      root.style.setProperty("--accent-strong", vars.strong);
      root.style.setProperty("--accent-ink", vars.ink);
    }
    if ($("inpAccentHex")) $("inpAccentHex").value = hex;
  } else {
    const acc = presets.includes(choice) ? choice : "teal";
    root.dataset.accent = acc;
    root.style.removeProperty("--accent");
    root.style.removeProperty("--accent-strong");
    root.style.removeProperty("--accent-ink");
  }
  for (const b of document.querySelectorAll("[data-accent-choice]")) {
    b.setAttribute("aria-pressed", String(b.dataset.accentChoice === root.dataset.accent));
  }
}

function initTheme() {
  let savedHex = "#5bc0be";
  try { savedHex = localStorage.getItem("mks-accent-hex") || savedHex; } catch (_) { /* ignore */ }
  applyTheme(document.documentElement.dataset.themeChoice || "system");
  applySkin(document.documentElement.dataset.skin || "studio");
  applyPalette(document.documentElement.dataset.palette || "graphite");
  applyAccent(document.documentElement.dataset.accent || "teal", savedHex);
  for (const b of document.querySelectorAll("[data-theme-choice]")) {
    b.addEventListener("click", () => {
      try {
        if (b.dataset.themeChoice === "system") localStorage.removeItem("mks-theme");
        else localStorage.setItem("mks-theme", b.dataset.themeChoice);
      } catch (_) { /* storage unavailable: the choice lasts until reload */ }
      applyTheme(b.dataset.themeChoice);
    });
  }
  for (const b of document.querySelectorAll("[data-skin-choice]")) {
    b.addEventListener("click", () => {
      const sk = b.dataset.skinChoice || "studio";
      try { localStorage.setItem("mks-skin", sk); } catch (_) { /* storage unavailable */ }
      applySkin(sk);
    });
  }
  for (const b of document.querySelectorAll("[data-palette-choice]")) {
    b.addEventListener("click", () => {
      const pal = b.dataset.paletteChoice || "graphite";
      try { localStorage.setItem("mks-palette", pal); } catch (_) { /* storage unavailable */ }
      applyPalette(pal);
    });
  }
  for (const b of document.querySelectorAll("[data-accent-choice]")) {
    b.addEventListener("click", () => {
      const acc = b.dataset.accentChoice || "teal";
      try { localStorage.setItem("mks-accent", acc); } catch (_) { /* storage unavailable */ }
      applyAccent(acc);
    });
  }
  if ($("inpAccentHex")) {
    $("inpAccentHex").addEventListener("input", () => {
      const hex = $("inpAccentHex").value;
      try {
        localStorage.setItem("mks-accent", "custom");
        localStorage.setItem("mks-accent-hex", hex);
      } catch (_) { /* storage unavailable */ }
      applyAccent("custom", hex);
    });
  }
  if ($("btnResetAppearance")) {
    $("btnResetAppearance").addEventListener("click", () => {
      try {
        localStorage.removeItem("mks-skin");
        localStorage.removeItem("mks-palette");
        localStorage.removeItem("mks-accent");
        localStorage.removeItem("mks-accent-hex");
      } catch (_) { /* storage unavailable */ }
      applySkin("studio");
      applyPalette("graphite");
      applyAccent("teal");
    });
  }
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
      if (document.documentElement.dataset.themeChoice === "system") applyTheme("system");
    });
  }
}

function setRailOpen(open) {
  const rail = $("appRail");
  const back = $("railBackdrop");
  const btn = $("btnMobileMenu");
  if (!rail || !back || !btn) return;
  rail.classList.toggle("open", open);
  back.classList.toggle("hidden", !open);
  btn.setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("drawer-open", open);
}
