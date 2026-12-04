// Drives the demo Shoggoth (run.sh starts it) through every page and the live flows, and saves the pictures the docs use.
//   node shoot.mjs <shoggoth url> <output folder> [shot ...]
// Pictures are 2000 px wide at 1.5x, like the README's. A shot that fails is reported and the rest still run.
import { createRequire } from "node:module";
import { readdirSync, existsSync } from "node:fs";
import { join } from "node:path";
import { homedir } from "node:os";

const require = createRequire(import.meta.url);
const pw = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const [, , BASE, OUT, ...ONLY] = process.argv;
const W = 2000, H = 1167;

function chromium() {
  if (process.env.CHROMIUM) return process.env.CHROMIUM;
  const root = join(homedir(), ".cache", "ms-playwright");
  for (const d of (existsSync(root) ? readdirSync(root) : []).sort().reverse()) {
    for (const exe of ["chrome-headless-shell-linux64/chrome-headless-shell", "chrome-linux64/chrome", "chrome-linux/chrome"])
      if (existsSync(join(root, d, exe))) return join(root, d, exe);
  }
  return undefined;
}

const sleep = ms => new Promise(r => setTimeout(r, ms));
const browser = await pw.chromium.launch({ executablePath: chromium() });
const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1.5 });
await ctx.addInitScript(() => {
  try { localStorage.setItem("shoggoth.picturesNoted", "true"); } catch {}
});
const page = await ctx.newPage();
const api = (path, body) => page.evaluate(([p, b]) => fetch(p, b ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) } : {}).then(r => r.json()), [path, body]);
const ev = (fn, arg) => page.evaluate(fn, arg);
const quiet = () => page.addStyleTag({ content: "#toast{display:none!important}.view.active{animation:none!important}*{caret-color:transparent!important}" });
async function go(view, wait = 1500) {
  await page.goto(BASE + "?v=" + Date.now() + "#" + view); await quiet(); await sleep(wait);     // a fresh page: no dialog left open
}
async function snap(name, h = H) {
  if (ONLY.length && !ONLY.includes(name)) return;
  await page.setViewportSize({ width: W, height: h }); await sleep(400);
  await page.screenshot({ path: join(OUT, name + ".png") });
  await page.setViewportSize({ width: W, height: H });
  console.log("saved " + name);
}
async function until(fn, arg, ms = 30000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await page.evaluate(fn, arg).catch(() => false)) return true; await sleep(300); }
  throw new Error("timed out waiting: " + fn.toString().slice(0, 80));
}
const job = id => ev(i => (CW.alljobs || []).find(j => j.id === i) || {}, id);
const want = (...names) => !ONLY.length || names.some(n => ONLY.includes(n));
async function step(name, fn) { try { await fn(); } catch (e) { console.error("FAILED " + name + ": " + e.message); } }

await page.goto(BASE + "#cowork"); await sleep(3000);
await until(() => S.up === true, null, 30000).catch(() => console.error("the engine never answered its health check"));
const home = await ev(() => CW.home);
const P = n => home + "/projects/" + n;

// ---- the pages that need nothing live
if (want("models")) await step("models", async () => {
  await go("models", 2500);
  await page.getByRole("button", { name: "Recommended for this computer" }).click(); await sleep(1500);
  await snap("models");
});
for (const [view, name] of [["welcome", "welcome"], ["skills", "skills"], ["help", "help"], ["advanced", "advanced"],
                            ["hardware", "hardware"], ["backends", "engines"], ["tuning", "tuning"], ["themes", "themes"], ["speech", "speech"]]) {
  if (!want(name)) continue;
  await step(name, async () => {
    await go(view, 2500);
    // The graphics cards are the real ones, and so are the programs that use them. Their names belong to this computer, not to the demo.
    if (name === "hardware") await page.addStyleTag({ content: '.chip[title^="VRAM held by"]:not(.lem){display:none!important}' });
    await snap(name, name === "welcome" ? 1387 : H);
  });
}
// ---- the Server page with apps asking: one finished, one still writing (the stand-in llama.cpp streams slowly)
if (want("server")) await step("server", async () => {
  await go("server", 2500);
  const ask = (ua, stream, n, text) => fetch("http://127.0.0.1:13408/v1/chat/completions", { method: "POST",
    headers: { "Authorization": "Bearer shoggoth-demo-key-for-screenshots-only", "Content-Type": "application/json", "User-Agent": ua },
    body: JSON.stringify({ model: "Gemma-4-12B-it-MTP-GGUF", stream, demo_tokens: n, messages: [{ role: "user", content: text }] }) }).then(r => r.text()).catch(() => {});
  await ask("continue/1.2", true, 12, "Explain this function");
  await sleep(800);
  ask("Hermes/1.4", true, 120, "Summarise the meeting notes in notes.md");
  await sleep(4000);
  await ev(() => { const h = [...document.querySelectorAll("#v-server h2, #v-server h3")].find(x => /Right now/.test(x.textContent)); if (h) h.scrollIntoView(); }); await sleep(800);
  await snap("server");
});
if (want("model-options")) await step("model-options", async () => {
  await go("models", 2500);
  await ev(() => openOptions((S.models.find(m => /gemma/i.test(m.id) && !/mmproj/i.test(m.id)) || S.models[0]).id)); await sleep(1200);
  await snap("model-options", 1200);
});

// ---- a chat at work: it reads, runs, edits, then asks before it runs the tests again
if (want("work-approve", "work-tools", "chat")) await step("chat", async () => {
  await go("cowork");
  await ev(() => cwOpen("c00000000001")); await sleep(1500);
  await page.fill("#cwinput", "The tests in this folder fail. Find out why and fix it.");
  await page.click("#cwsend");
  await until(() => !!document.querySelector("#cwmsgs .approve"), null, 60000); await sleep(800);
  await snap("work-approve", 1333);
  await ev(() => { CW.tab = "details"; cwSideShow(); cwRenderSide(); }); await sleep(300);
  await snap("work-tools", 1667);
  await page.locator("#cwmsgs .approve button", { hasText: /^Allow$/ }).first().click();
  await until(() => !document.querySelector("#cwmsgs .approve"), null, 15000);
  await until(() => !CW.running, null, 60000); await sleep(1200);
  await ev(() => { const t = cwEl("cwthread"); t.scrollTop = t.scrollHeight; }); await sleep(300);
  await snap("chat");
});

// ---- jobs: one that finishes, one that gets stuck, one still working, one in line
if (want("jobs", "job-working", "job-stuck", "job-done", "job-new", "job-in-chat", "jobs-dark")) await step("jobs", async () => {
  await go("jobs");
  const a = await api("/ui/cowork/job/new", { parent: "c00000000001", job: { goal: "Make the receipt tests pass. Quantities are ignored when the subtotal is worked out; fix that at the source, not in the tests.",
    check: "python3 check.py", check_kind: "command", rounds: 10, seconds: 7200, copy: true, check_in: "stuck", source: "chat", title: "Fix the receipt tests" } });
  await until(i => ["done", "stopped", "failed"].includes(((CW.alljobs || []).find(j => j.id === i) || {}).state), a.id, 90000);
  const b = await api("/ui/cowork/job/new", { parent: "", job: { goal: "Get npm run build to pass.", check: "sh build.sh", check_kind: "command", rounds: 8, seconds: 7200,
    copy: true, check_in: "stuck", folder: P("blog"), source: "cli", project: "pjblog", title: "Get the site to build" } });
  await until(i => ((CW.alljobs || []).find(j => j.id === i) || {}).wait_reason === "stuck", b.id, 90000);
  const c = await api("/ui/cowork/job/new", { parent: "", job: { goal: "Translate the help pages into Sinhala.", check: "every page in help/ has a Sinhala copy", check_kind: "words",
    rounds: 10, seconds: 7200, copy: true, check_in: "stuck", folder: P("notes"), source: "jobs", title: "Translate the help pages into Sinhala" } });
  await until(i => ((CW.alljobs || []).find(j => j.id === i) || {}).state === "working", c.id, 30000);
  await api("/ui/cowork/job/new", { parent: "", job: { goal: "Rename every photo to YYYY-MM-DD place n.jpg, using the date in each photo.", check: "", check_kind: "words",
    rounds: 6, seconds: 3600, copy: true, check_in: "stuck", folder: P("photos"), source: "jobs", title: "Tidy the photo names" } });
  await sleep(2500);
  await go("jobs", 2000); await snap("jobs");
  await ev(i => jbOpen(i), c.id); await sleep(2500); await snap("job-working", 1100);
  await ev(i => jbOpen(i), b.id); await sleep(2500); await snap("job-stuck", 1150);
  await ev(i => jbOpen(i, "changes"), a.id); await sleep(2500);
  await ev(() => { const r = document.querySelector("[data-jbcfile]"); if (r) r.click(); }); await sleep(1200);
  await snap("job-done");
  await ev(() => { JB.form = null; jbOpen("new"); const f = jbFormState(); f.folder = CW.home + "/projects/receipts";
    f.goal = "Add a VAT column to the CSV export, after the subtotal, at 15%."; f.check = "python3 -m unittest"; jbRender(true); });
  await sleep(500); await page.click("[data-jbtry]"); await sleep(2500); await snap("job-new", 1250);
  await go("cowork"); await ev(() => { cwOpen("c00000000001"); CW.tab = "jobs"; cwSideShow(); }); await sleep(2000);
  await ev(() => cwRenderSide()); await sleep(500); await snap("job-in-chat");
  await page.evaluate(() => { localStorage.setItem("shoggoth.theme", JSON.stringify("monokai-pro")); });
  await go("jobs", 2500); await snap("jobs-dark");
  await page.evaluate(() => localStorage.removeItem("shoggoth.theme"));
});

// ---- projects and the All chats page
if (want("all-chats", "project", "search")) await step("browse", async () => {
  await go("cowork", 1500);
  await ev(() => { LB.view = "grid"; lbOpen(null, ""); LB.sel = new Set(["c00000000005", "c00000000006"]); lbRender(true); }); await sleep(1200); await snap("all-chats");
  await ev(() => { LB.sel = new Set(); lbOpen("pjreceipts"); }); await sleep(1200); await snap("project");
  await ev(() => { lbOpen(null, "vat"); }); await sleep(2000); await snap("search");
});

// ---- the four themes the README shows, on a chat with a conversation
for (const [id, name] of [["braun-t3", "theme-braun-t3"], ["teenage-engineering", "theme-teenage-engineering"], ["monokai-pro", "theme-monokai-pro"], ["github-light", "theme-github-light"]]) {
  if (!want(name)) continue;
  await step(name, async () => {
    await page.evaluate(t => localStorage.setItem("shoggoth.theme", JSON.stringify(t)), id);
    await go("cowork", 1500); await ev(() => cwOpen("c00000000001")); await sleep(2000);
    await ev(() => { const t = cwEl("cwthread"); t.scrollTop = t.scrollHeight; }); await sleep(300);
    await snap(name);
  });
}
await page.evaluate(() => localStorage.removeItem("shoggoth.theme")).catch(() => {});
await browser.close();
