// Opens the running app in every skin x theme x accent and checks that each page still draws:
// no script error, no sideways scrolling, readable text. Optionally saves a screenshot of each combination.
// Usage: node tools/skin_screens.js http://127.0.0.1:8010 [screenshot-folder]   (needs the "playwright" package)
const { chromium } = require("playwright");

const SKINS = ["studio", "clinical", "lab", "soft", "telemetry", "terminal", "hybrid"];
const DARK_ONLY = ["telemetry", "terminal", "hybrid"];
const ACCENTS = ["teal", "rose", "amber"];
const PAGES = ["home", "elemzes", "statisztika"];

const lum = (rgb) => {
  const [r, g, b] = rgb.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

(async () => {
  const base = process.argv[2];
  const shots = process.argv[3] || "";
  const browser = await chromium.launch();
  const problems = [];
  for (const skin of SKINS) {
    for (const theme of DARK_ONLY.includes(skin) ? ["dark"] : ["light", "dark"]) {
      for (const accent of ACCENTS) {
        const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
        await ctx.addInitScript(([s, t, a]) => {
          localStorage.setItem("mks-skin", s); localStorage.setItem("mks-theme", t);
          localStorage.setItem("mks-accent", a); localStorage.setItem("mks-lang", "en");
        }, [skin, theme, accent]);
        const page = await ctx.newPage();
        const errors = [];
        page.on("pageerror", (e) => errors.push(String(e)));
        await page.goto(base);
        await page.waitForTimeout(600);
        await page.evaluate(() => document.querySelectorAll("dialog[open]").forEach((d) => d.close()));
        for (const name of PAGES) {
          const tag = `${skin}/${theme}/${accent}/${name}`;
          await page.evaluate((n) => showPage(n), name);
          await page.waitForTimeout(150);
          const info = await page.evaluate(() => {
            const parse = (c) => (c.match(/[\d.]+/g) || []).slice(0, 4).map(Number);
            const h = document.querySelector(".page.active h1, section.page:not(.hidden) h1");
            const out = { overflow: document.documentElement.scrollWidth - window.innerWidth, h1: !!h };
            if (h) {
              let bg = [0, 0, 0, 0], n = h;
              while (n && bg[3] === 0) { bg = parse(getComputedStyle(n).backgroundColor); if (bg.length < 4) bg[3] = 1; n = n.parentElement; }
              out.fg = parse(getComputedStyle(h).color).slice(0, 3);
              out.bg = bg.slice(0, 3);
            }
            return out;
          });
          if (info.overflow > 2) problems.push(`${tag}: page scrolls sideways by ${info.overflow}px`);
          if (info.fg && info.bg && ratio(info.fg, info.bg) < 4.5) problems.push(`${tag}: heading contrast ${ratio(info.fg, info.bg).toFixed(1)}`);
          if (shots && accent === "teal") await page.screenshot({ path: `${shots}/${skin}-${theme}-${name}.png` });
        }
        for (const e of errors) problems.push(`${skin}/${theme}/${accent}: script error ${e}`);
        await ctx.close();
      }
    }
  }
  await browser.close();
  if (problems.length) { console.log(problems.join("\n")); process.exit(1); }
  console.log("ok");
})();
