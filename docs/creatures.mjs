// Draws the README's creature pictures with the app's own creature generator, so they always match what the app shows.
//   node docs/creatures.mjs <shoggoth url> [picture ...]
// Pictures: ladder (docs/readme/ladder.png) and the three the banner uses, creature-lfm, creature-gemma12 and creature-qwen36
// (docs/readme/). Name some to draw only those. Run `node docs/banner.mjs` afterwards to draw the banner again.
// Needs playwright-core (PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core) and a Chromium (CHROMIUM=/path/to/chrome),
// like packaging/dev/screenshots/shoot.mjs. Any running Shoggoth will do, because only the page's own script is used.
import { createRequire } from "node:module";
import { readdirSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const pw = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const OUT = join(dirname(fileURLToPath(import.meta.url)), "readme");
const [, , BASE, ...ONLY] = process.argv;
if (!BASE) { console.error("usage: node docs/creatures.mjs <shoggoth url> [picture ...]"); process.exit(1); }

function chromium() {
  if (process.env.CHROMIUM) return process.env.CHROMIUM;
  const root = join(homedir(), ".cache", "ms-playwright");
  for (const d of (existsSync(root) ? readdirSync(root) : []).sort().reverse())
    for (const exe of ["chrome-headless-shell-linux64/chrome-headless-shell", "chrome-linux64/chrome", "chrome-linux/chrome"])
      if (existsSync(join(root, d, exe))) return join(root, d, exe);
}

// A creature comes from a model's name, so a picture is a list of names. `crop` fits the picture to the creature itself.
const PICTURES = {
  ladder: { width: 1400, height: 320, labels: true, crop: true,
    models: [["Qwen3.6-9B", "9B"], ["Qwen3.6-35B", "35B"], ["Qwen3.6-100B", "100B"]] },
  "creature-lfm": { crop: true, models: [["LFM2.5-8B-A1B"]] },
  "creature-gemma12": { crop: true, models: [["Gemma-4-12B-it"]] },
  "creature-qwen36": { crop: true, models: [["Qwen3.6-35B-A3B"]] }
};

const browser = await pw.chromium.launch({ executablePath: chromium() });
const page = await (await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: 2 })).newPage();
await page.goto(BASE + "?v=" + Date.now() + "#cowork");
await page.waitForFunction(() => typeof crPic === "function", null, { timeout: 30000 });
await page.addStyleTag({ content: "html,body{background:transparent!important}body>*:not(#crsheet){visibility:hidden!important}" });

for (const [name, pic] of Object.entries(PICTURES)) {
  if (ONLY.length && !ONLY.includes(name)) continue;
  const box = await page.evaluate(({ pic }) => {
    document.getElementById("crsheet")?.remove();
    const el = document.createElement("div");
    el.id = "crsheet";
    const cell = pic.labels ? "flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end" : "display:inline-block";
    el.style.cssText = "position:fixed;left:0;top:0;z-index:99999;display:flex;align-items:flex-end;" + (pic.width ? `width:${pic.width}px;height:${pic.height}px` : "");
    el.innerHTML = pic.models.map(([title, label]) =>
      `<div style="${cell}">` + (pic.labels ? `<div style="display:flex;flex-direction:column;align-items:center">` : "") +
      crPic({ title }, { label: false, crop: pic.crop }) + (pic.labels ? `</div>` : "") +
      (label ? `<b style="font:700 44px/1 'Chakra Petch',sans-serif;color:#3a3a35;margin-top:22px">${label}</b>` : "") + `</div>`).join("");
    document.body.appendChild(el);
    if (pic.crop) crCrop(el);
    const svgs = [...el.querySelectorAll("svg.cr")];
    if (pic.labels) {       // one scale for all of them, so that a bigger model is a bigger creature
      const vb = svgs.map(s => s.getAttribute("viewBox").split(" ").map(Number)), k = 230 / Math.max(...vb.map(v => v[3]));
      svgs.forEach((s, i) => { s.style.width = vb[i][2] * k + "px"; s.style.height = vb[i][3] * k + "px"; });
    } else svgs.forEach(s => { s.style.width = "400px"; s.style.height = "auto"; });
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, width: Math.ceil(r.width), height: Math.ceil(r.height) };
  }, { pic });
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(OUT, name + ".png"), omitBackground: true, clip: box });
  console.log("saved docs/readme/" + name + ".png");
}
await browser.close();
