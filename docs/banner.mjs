// Renders docs/banner.html to docs/banner.png (3200 x 880, transparent corners), with the fonts embedded in
// shoggoth/index.html and the icon from packaging/shoggoth.svg, so the banner uses exactly what the app ships.
//   node docs/banner.mjs
// Needs playwright-core (PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core) and a Chromium (CHROMIUM=/path/to/chrome),
// like packaging/dev/screenshots/shoot.mjs.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, readdirSync, existsSync, rmSync } from "node:fs";
import { join, dirname } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath, pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const pw = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const DOCS = dirname(fileURLToPath(import.meta.url)), REPO = join(DOCS, "..");

function chromium() {
  if (process.env.CHROMIUM) return process.env.CHROMIUM;
  const root = join(homedir(), ".cache", "ms-playwright");
  for (const d of (existsSync(root) ? readdirSync(root) : []).sort().reverse())
    for (const exe of ["chrome-headless-shell-linux64/chrome-headless-shell", "chrome-linux64/chrome", "chrome-linux/chrome"])
      if (existsSync(join(root, d, exe))) return join(root, d, exe);
}

const app = readFileSync(join(REPO, "shoggoth", "index.html"), "utf8");
const fonts = (app.match(/@font-face\{[^}]*\}/g) || []).join("\n");
const icon = readFileSync(join(REPO, "packaging", "shoggoth.svg"), "utf8").replace(/<\?xml[^>]*>/, "").replace(/ width="\d+" height="\d+"/, "");
const page = readFileSync(join(DOCS, "banner.html"), "utf8").replace("/*FONTS*/", fonts).replace("<!--ICON-->", icon);
const tmp = join(DOCS, ".banner-render.html");
writeFileSync(tmp, page);
try {
  const browser = await pw.chromium.launch({ executablePath: chromium() });
  const p = await browser.newPage({ viewport: { width: 1600, height: 440 }, deviceScaleFactor: 2 });
  await p.goto(pathToFileURL(tmp).href);
  await p.evaluate(() => document.fonts.ready);
  await p.screenshot({ path: join(DOCS, "banner.png"), omitBackground: true });
  await browser.close();
  console.log("saved docs/banner.png");
} finally { rmSync(tmp, { force: true }); }
