// The web search key is read once and removed from the environment, so the agent's shell never inherits it. Run: node tests/ui/search-key.test.mjs
import assert from "node:assert/strict";
process.env.SHOGGOTH_SEARCH_KEY = "scoped-key";
process.env.SHOGGOTH_SEARCH = "1";
process.env.SHOGGOTH_SEARCH_URL = "http://127.0.0.1:1/ui/search";
const { default: register } = await import("../../shoggoth/pi/shoggoth-search.js");
assert.equal(process.env.SHOGGOTH_SEARCH_KEY, undefined, "gone from the environment as soon as the extension is loaded");

const tools = [];
register({ registerTool: (t) => tools.push(t) });
let seen;
globalThis.fetch = async (_url, opts) => { seen = opts.headers.Authorization; return { ok: true, json: async () => ({ results: [] }) }; };
await tools[0].execute("1", { query: "x" });
assert.equal(seen, "Bearer scoped-key", "the tool still has it");
console.log("ok");
