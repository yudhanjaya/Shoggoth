// The research web_search tool and read_page with its one-time Lightpanda setup. Run: node --test tests/ui/search-tool.test.mjs
import assert from "node:assert/strict";

const SEARCH_URL = "http://127.0.0.1:1/ui/search", READ_URL = "http://127.0.0.1:1/ui/read", LP_URL = "http://127.0.0.1:1/ui/lightpanda";
const PAGE = "https://example.com/shoggoth";

const setEnv = () => {
  process.env.SHOGGOTH_SEARCH_KEY = "test-key";
  process.env.SHOGGOTH_SEARCH = "1";
  process.env.SHOGGOTH_SEARCH_URL = SEARCH_URL;
  process.env.SHOGGOTH_READ_URL = READ_URL;
  process.env.SHOGGOTH_LIGHTPANDA_URL = LP_URL;
};
setEnv();
const { default: register, TIMING } = await import("../../shoggoth/pi/shoggoth-search.js");
assert.equal(process.env.SHOGGOTH_SEARCH_KEY, undefined, "gone from the environment as soon as the extension is loaded");
assert.equal(process.env.SHOGGOTH_READ_URL, undefined, "the read route is not left in the environment either");
assert.equal(process.env.SHOGGOTH_LIGHTPANDA_URL, undefined, "nor the lightpanda route");

const tools = [];
register({ registerTool: (t) => tools.push(t) });
const search = tools.find((t) => t.name === "web_search");
const readPage = tools.find((t) => t.name === "read_page");
assert.ok(search && readPage, "both tools are offered");

// A fake server: route(url, opts) answers; every call is recorded.
const calls = [];
let route = async () => { throw new Error("no fetch was expected"); };
globalThis.fetch = async (url, opts = {}) => {
  calls.push({ url: String(url), method: String(opts.method || "GET").toUpperCase(), headers: opts.headers || {} });
  return route(url, opts);
};
const reply = (body) => ({ ok: true, json: async () => body });
const MISSING = {
  error: "Lightpanda isn't set up yet.", code: "missing",
  setup: { installed: false, version: "1.0.6", path: "", supported: true, size: 5000000, update: { state: "idle", bytes: 0, total: 0, version: "1.0.6", error: "" } },
};

const withCtx = (answer) => {
  const asked = [];
  const ctx = { hasUI: true, ui: { select: async (title, options) => { asked.push({ card: JSON.parse(title), options }); return typeof answer === "function" ? answer(options) : answer; } } };
  return { ctx, asked };
};

// ---- read_page: one card, one download, then the page ---------------------------------------------------------------------------------
{
  const { ctx, asked } = withCtx("Download it");
  const updates = [];
  let reads = 0, polls = 0;
  route = async (url) => {
    const u = String(url);
    if (u.startsWith(READ_URL)) {
      reads++;
      return reply(reads === 1 ? MISSING : { title: "Shoggoth", text: "The creature stirs.", cut: false, url: PAGE });
    }
    if (u === LP_URL + "/install") return reply({ started: true, status: { installed: false, update: { state: "downloading", bytes: 0, total: 5000000, version: "1.0.6", error: "" } } });
    if (u === LP_URL) {
      polls++;
      return reply(polls === 1
        ? { installed: false, version: "1.0.6", path: "", supported: true, size: 5000000, update: { state: "downloading", bytes: 2000000, total: 5000000, version: "1.0.6", error: "" } }
        : { installed: true, version: "1.0.6", path: "/x/lightpanda", supported: true, size: 5000000, update: { state: "done", bytes: 5000000, total: 5000000, version: "1.0.6", error: "" } });
    }
    throw new Error("unexpected fetch " + u);
  };
  const realSleep = TIMING.sleep;
  TIMING.sleep = async () => {};
  try {
    const out = await readPage.execute("1", { url: PAGE }, undefined, (m) => updates.push(m.content[0].text), ctx);
    assert.equal(asked.length, 1, "one setup card, once");
    assert.equal(asked[0].card.tool, "lightpanda_setup");
    assert.equal(asked[0].card.what, "Lightpanda");
    assert.equal(asked[0].card.size, 5000000);
    assert.equal(asked[0].card.version, "1.0.6");
    assert.equal(asked[0].card.supported, true);
    assert.deepEqual(asked[0].options, ["Download it", "Not now"]);
    assert.ok(calls.some((c) => c.method === "POST" && c.url === LP_URL + "/install"), "the download was started");
    assert.ok(updates.includes("Downloading Lightpanda… 40%"), "progress is reported: " + JSON.stringify(updates));
    assert.match(out.content[0].text, /^Shoggoth\nhttps:\/\/example\.com\/shoggoth\n\nThe creature stirs\./, "title and url on top of the text");
    assert.ok(calls.every((c) => c.headers.Authorization === "Bearer test-key"), "every call carries the bearer token");
    assert.ok(calls.some((c) => c.url === READ_URL + "?url=" + encodeURIComponent(PAGE)), "the page address is sent");
    assert.equal(asked.length, 1, "no second card once it is set up");
  } finally { TIMING.sleep = realSleep; }
}
console.log("ok: read_page asks once, installs and reads");

// ---- a platform Lightpanda has no download for never asks --------------------------------------------------------------------------------
{
  const before = calls.length;
  const { ctx, asked } = withCtx(() => { throw new Error("no card was expected"); });
  route = async (url) => (String(url).startsWith(READ_URL)
    ? reply({ ...MISSING, setup: { ...MISSING.setup, supported: false } })
    : reply({}));
  const out = await readPage.execute("2", { url: PAGE }, undefined, undefined, ctx);
  assert.equal(asked.length, 0, "no card on an unsupported machine");
  assert.match(out.content[0].text, /isn't available on this computer/);
  assert.ok(!calls.slice(before).some((c) => c.url.endsWith("/install")), "no download on an unsupported machine");
}
console.log("ok: unsupported platform never asks");

// ---- the download gives up after ten minutes ---------------------------------------------------------------------------------------------
{
  let t = 0;
  const realNow = TIMING.now, realSleep = TIMING.sleep;
  TIMING.now = () => (t += 1000);                      // a second for every look at the clock
  TIMING.sleep = async () => {};
  try {
    const { ctx, asked } = withCtx("Download it");
    let polls = 0;
    route = async (url) => {
      const u = String(url);
      if (u.startsWith(READ_URL)) return reply(MISSING);
      if (u === LP_URL + "/install") return reply({ started: true, status: {} });
      if (u === LP_URL) { polls++; return reply({ installed: false, version: "1.0.6", path: "", supported: true, size: 1, update: { state: "downloading", bytes: 1, total: 2, version: "1.0.6", error: "" } }); }
      throw new Error("unexpected fetch " + u);
    };
    const out = await readPage.execute("3", { url: PAGE }, undefined, undefined, ctx);
    assert.match(out.content[0].text, /ten minutes|snippets/);
    assert.ok(polls >= 600, "polled the whole ten minutes (polls=" + polls + ")");
    assert.ok(polls <= 605, "and then stopped (polls=" + polls + ")");
    assert.equal(asked.length, 1);
  } finally { TIMING.now = realNow; TIMING.sleep = realSleep; }
}
assert.equal(TIMING.pollMs, 1000, "the real interval is one second");
assert.equal(TIMING.giveUpMs, 600000, "the real give-up is ten minutes");
console.log("ok: the download gives up after ten minutes");

// ---- web_search: research sources, kinds and the new result lines --------------------------------------------------------------------------------
{
  assert.match(search.description, /Wikipedia/);
  assert.match(search.description, /papers?/);
  assert.ok(!/DuckDuckGo/i.test(search.description), "the description is no longer about DuckDuckGo alone");
  assert.match(search.promptGuidelines.join(" "), /read_page/);
  route = async () => reply({ results: [
    { title: "Papers about llamas", url: "https://arxiv.org/a", snippet: "One.", source: "arXiv", kind: "paper", year: "2024", authors: "J. Doe", doi: "", pdf: "https://arxiv.org/pdf/a" },
    { title: "A wiki page", url: "https://en.wikipedia.org/wiki/Llama", snippet: "Two.", source: "Wikipedia", kind: "background", year: "", authors: "", doi: "", pdf: "" },
  ] });
  const out = await search.execute("1", { query: "llamas", kinds: "papers" });
  assert.ok(calls.at(-1).url.includes("kinds=papers"), "the kinds choice is sent");
  const text = out.content[0].text;
  assert.match(text, /J\. Doe · 2024 · arXiv/);
  assert.match(text, /PDF: https:\/\/arxiv\.org\/pdf\/a/);
  assert.match(text, /Wikipedia/, "a result with no author or year still names its source");
  assert.ok(!text.includes(" ·  · "), "empty fields leave no stray separators");
  await search.execute("2", { query: "x" });
  assert.ok(calls.at(-1).url.includes("kinds=all"), "kinds defaults to all");
  await assert.rejects(() => search.execute("3", { query: "  " }), /query/);
}
console.log("ok: web_search names its sources and formats results");

// ---- "Not now" is remembered for the life of the module (a fresh copy of it, so other tests keep their own state) --------------------------------------
setEnv();
const declinedExt = await import("../../shoggoth/pi/shoggoth-search.js?declined");
const tools2 = [];
declinedExt.default({ registerTool: (t) => tools2.push(t) });
const readPage2 = tools2.find((t) => t.name === "read_page");
{
  const before = calls.length;
  const { ctx, asked } = withCtx("Not now");
  route = async (url) => (String(url).startsWith(READ_URL) ? reply(MISSING) : reply({}));
  const DECLINED = "The person chose not to set up page reading. Work from the search snippets. Don't ask again in this chat.";
  const out = await readPage2.execute("1", { url: PAGE }, undefined, undefined, ctx);
  assert.equal(out.content[0].text, DECLINED);
  assert.ok(!calls.slice(before).some((c) => c.method === "POST"), "no download was started");
  const out2 = await readPage2.execute("2", { url: PAGE }, undefined, undefined, withCtx(() => { throw new Error("no second card"); }).ctx);
  assert.equal(out2.content[0].text, DECLINED);
  assert.equal(asked.length, 1, "the second read does not show the card again");
}
console.log("ok: a declined setup is remembered for the chat");

// ---- with no one to ask, the tool says so instead of asking --------------------------------------------------------------------------------------------
setEnv();
const headlessExt = await import("../../shoggoth/pi/shoggoth-search.js?headless");
const tools3 = [];
headlessExt.default({ registerTool: (t) => tools3.push(t) });
const readPage3 = tools3.find((t) => t.name === "read_page");
{
  const before = calls.length;
  route = async (url) => (String(url).startsWith(READ_URL) ? reply(MISSING) : reply({}));
  const out = await readPage3.execute("1", { url: PAGE }, undefined, undefined, { hasUI: false, ui: {} });
  assert.match(out.content[0].text, /no one here to ask|snippets/);
  assert.ok(!calls.slice(before).some((c) => c.url.endsWith("/install")), "no download without a yes");
  const out2 = await readPage3.execute("2", { url: PAGE }, undefined, undefined, undefined);
  assert.match(out2.content[0].text, /no one here to ask|snippets/, "no context at all is treated the same way");
}
console.log("ok: with no one to ask, the tool says so");

// ---- the gate: read_page asks like web_search, with the URL, and its own session yes --------------------------------------------------------------------
{
  const gate = (await import("../../shoggoth/pi/shoggoth-gate.js")).default;
  const keep = process.env.SHOGGOTH_APPROVAL;
  const start = (mode, answer = "Allow") => {
    process.env.SHOGGOTH_APPROVAL = mode;
    let handler;
    gate({ on: (ev, fn) => { if (ev === "tool_call") handler = fn; }, registerCommand: () => {}, getAllTools: () => [] });
    const asked = [];
    const ctx = { ui: { select: async (title) => { asked.push(JSON.parse(title)); return answer; }, setStatus() {}, notify() {} } };
    return { asked, call: (toolName, input) => handler({ toolName, input }, ctx) };
  };
  try {
    const g = start("ask");
    assert.equal(await g.call("read_page", { url: PAGE }), undefined);
    assert.equal(g.asked.length, 1);
    assert.equal(g.asked[0].tool, "read_page");
    assert.equal(g.asked[0].what, PAGE, "the card names the page address");

    const s = start("ask", "Allow for this session");
    await s.call("read_page", { url: PAGE });
    await s.call("read_page", { url: "https://example.com/other" });
    assert.equal(s.asked.length, 1, "the session yes covers later reads");

    const both = start("ask", "Allow for this session");
    await both.call("web_search", { query: "x" });
    await both.call("read_page", { url: PAGE });
    assert.equal(both.asked.length, 2, "search and read get their own yes");

    const no = start("ask", "Don't allow");
    const blocked = await no.call("read_page", { url: PAGE });
    assert.ok(blocked && blocked.block, "a refused read is blocked");

    const auto = start("auto");
    assert.equal(await auto.call("read_page", { url: PAGE }), undefined);
    assert.equal(auto.asked.length, 0, "auto never asks");

    const plan = start("plan", "Allow");
    assert.equal(await plan.call("read_page", { url: PAGE }), undefined);
    assert.equal(plan.asked.length, 1, "read-only mode still asks");
  } finally { process.env.SHOGGOTH_APPROVAL = keep; }
}
console.log("ok: the gate asks for read_page like web_search");
console.log("pass");
