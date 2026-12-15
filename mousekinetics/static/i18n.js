/* Interface language: Hungarian (as written) or English (translated in the browser).
 *
 * The page is written in Hungarian. With English chosen, every text and the placeholder, title, aria-label and alt
 * attributes are translated as they appear (also the ones the program writes later), from window.MKS_EN
 * (i18n_en.js). Paths, file names, logs and anything marked data-no-i18n stay as they are. T() is for text that
 * does not go into the page as DOM text (canvas labels).
 */
(function () {
  "use strict";
  let lang = "en";
  try { lang = localStorage.getItem("mks-lang") || "en"; } catch (_) { /* storage unavailable */ }
  if (!window.MKS_EN || lang === "hu") lang = "hu";
  else lang = "en";
  document.documentElement.lang = lang;
  const D = window.MKS_EN || { exact: {}, subs: [], patterns: [] };
  const pats = D.patterns.map(([re, rep]) => [new RegExp(re, "g"), rep]);
  const ATTRS = ["placeholder", "title", "aria-label", "alt"];
  const SKIP = "script, style, pre, code, .mono, [data-no-i18n], textarea";

  function T(s) {
    if (lang !== "en" || !s || typeof s !== "string") return s;
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    const core = m[2];
    if (!core) return s;
    const hit = D.exact[core];
    if (hit !== undefined) return m[1] + hit + m[3];
    let out = core;
    for (const [re, rep] of pats) out = out.replace(re, rep);
    if (/[a-zA-ZáéíóöőúüűÁÉÍÓÖŐÚÜŰ]{3}/.test(out)) {
      for (const [hu, en] of D.subs) if (out.includes(hu)) out = out.split(hu).join(en);
    }
    const again = D.exact[out.trim()];
    return m[1] + (again !== undefined ? again : out) + m[3];
  }

  function skip(el) {
    return el && el.closest && el.closest(SKIP);
  }

  function doText(node) {
    if (skip(node.parentElement)) return;
    const t = T(node.nodeValue);
    if (t !== node.nodeValue) node.nodeValue = t;
  }

  function doAttrs(el) {
    // a textarea's own text is typed by the person, but its placeholder is ours and gets translated
    if (skip(el) && el.tagName !== "TEXTAREA") return;
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v) {
        const t = T(v);
        if (t !== v) el.setAttribute(a, t);
      }
    }
  }

  function walk(root) {
    if (root.nodeType === 3) { doText(root); return; }
    if (root.nodeType !== 1 || skip(root)) return;
    doAttrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let n = it.nextNode(); n; n = it.nextNode()) {
      if (n.nodeType === 3) doText(n);
      else doAttrs(n);
    }
  }

  function start() {
    // the switch in the sidebar
    for (const b of document.querySelectorAll("[data-ui-lang]")) {
      b.setAttribute("aria-pressed", String(b.dataset.uiLang === lang));
      b.addEventListener("click", () => {
        try { localStorage.setItem("mks-lang", b.dataset.uiLang); } catch (_) { /* storage unavailable */ }
        location.reload();
      });
    }
    if (lang !== "en") return;
    document.title = T(document.title);
    walk(document.body);
    new MutationObserver((list) => {
      for (const m of list) {
        if (m.type === "characterData") doText(m.target);
        else if (m.type === "attributes") doAttrs(m.target);
        else for (const n of m.addedNodes) walk(n);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }

  window.MKS_LANG = lang;
  window.T = T;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
