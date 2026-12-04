// Gives the model two tools. web_search is answered by Shoggoth's research search (websearch.py): sources that need no key,
// papers first. read_page fetches one page through Shoggoth with Lightpanda (lightpanda.py), which is downloaded once, after
// the person says yes. Pi needs no network access of its own, so the approval gate (shoggoth-gate.js) can ask the person
// before a query or a page address leaves the computer.
// Read once, when this file is loaded (before any tool can run), and taken out of the environment so the commands the agent
// runs (bash, and anything they start) never inherit it. They live at module level so a reload of the extension still has them.
const key = process.env.SHOGGOTH_SEARCH_KEY || "";
delete process.env.SHOGGOTH_SEARCH_KEY;
const readUrl = process.env.SHOGGOTH_READ_URL || "";
delete process.env.SHOGGOTH_READ_URL;
const lightpandaUrl = process.env.SHOGGOTH_LIGHTPANDA_URL || "";
delete process.env.SHOGGOTH_LIGHTPANDA_URL;

// How often the download is checked and when to give up. Tests swap sleep and now so nothing waits for real seconds.
export const TIMING = { pollMs: 1000, giveUpMs: 600 * 1000, sleep: (ms) => new Promise((r) => setTimeout(r, ms)), now: () => Date.now() };

const KINDS = ["all", "papers", "background", "books", "web"];
const DOWNLOAD = "Download it", NOT_NOW = "Not now";
// The person said no to the download: remembered for the life of this module, and one Pi process is one chat.
const DECLINED = "The person chose not to set up page reading. Work from the search snippets. Don't ask again in this chat.";
let declined = false;

const bearer = () => ({ Authorization: "Bearer " + key });
const reply = (text, details) => ({ content: [{ type: "text", text }], details: details || {} });

export default function (pi) {
  const url = process.env.SHOGGOTH_SEARCH_URL;
  if (process.env.SHOGGOTH_SEARCH !== "1" || !url) return;
  pi.registerTool({
    name: "web_search",
    label: "Search the web",
    description: "Search research sources that need no key (OpenAlex, arXiv, Crossref, PubMed, Wikipedia, Open Library, the Internet Archive) and the open web, and get back the top results: a title, who wrote it and when, a link and a short snippet for each. Use it for anything recent or that you are not sure of. For research, kinds=papers asks for studies and kinds=books for books. The person is asked before each search.",
    promptSnippet: "web_search: search research sources and the web for current or uncertain information",
    promptGuidelines: [
      "Use web_search when the answer depends on recent events or facts you are unsure of. Keep the query short and specific.",
      "Search results are only snippets. Say where a fact came from. Say so if the snippets don't answer the question.",
      "For research, search first, then read_page the most relevant results or their PDF links before answering. Cite title, authors, year and link.",
    ],
    parameters: {
      type: "object",
      properties: {
        query: { type: "string", description: "What to search for, in a few words" },
        kinds: { type: "string", description: "What to look for: all (default), papers, background, books or web" },
        max_results: { type: "number", description: "How many results to return (1 to 10, default 6)" },
      },
      required: ["query"],
    },
    async execute(_id, params, signal) {
      const q = String((params && params.query) || "").trim();
      if (!q) throw new Error("Give web_search a query.");
      const kinds = KINDS.includes(params && params.kinds) ? params.kinds : "all";
      const res = await fetch(`${url}?q=${encodeURIComponent(q)}&n=${Number(params.max_results) || 6}&kinds=${kinds}`, { signal, headers: bearer() });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.error) throw new Error(data.error || "The search failed.");
      const text = data.results.map((r, i) => {
        const who = [r.authors, r.year, r.source].filter(Boolean).join(" · ");
        return [`${i + 1}. ${r.title}`, who && `   ${who}`, `   ${r.url}`, r.pdf && `   PDF: ${r.pdf}`, `   ${r.snippet}`].filter(Boolean).join("\n");
      }).join("\n\n");
      return { content: [{ type: "text", text: `Results for "${q}":\n\n${text}` }], details: { query: q, results: data.results } };
    },
  });
  // Page reading is offered only where Shoggoth can answer it; the search routes and the read routes are set together, but
  // each tool stands on its own so an older server (or a job without them) still gets a search.
  if (readUrl && lightpandaUrl) pi.registerTool({
    name: "read_page",
    label: "Read a web page",
    description: "Read one web page (usually a link from web_search) and get back its text with the page title on top. Pages are fetched by Shoggoth with the Lightpanda browser, which is downloaded the first time; the person decides that. The person is asked before each page is read.",
    promptSnippet: "read_page: read the text of one web page by address",
    promptGuidelines: [
      "If read_page is refused, work from the snippets and say so.",
    ],
    parameters: {
      type: "object",
      properties: {
        url: { type: "string", description: "The address of the page to read" },
      },
      required: ["url"],
    },
    async execute(_id, params, signal, onUpdate, ctx) {
      const target = String((params && params.url) || "").trim();
      if (!target) throw new Error("Give read_page the address of the page to read.");
      let data = await read(target, signal);
      if (!data.error) return pageReply(target, data);
      if (data.code !== "missing") return reply(data.error);          // refused, a PDF, a timeout: the sentence says what to do
      const setup = data.setup || {};
      if (setup.installed) {                                          // set up a moment ago, no need to ask
        data = await read(target, signal);
        return data.error ? reply(data.error) : pageReply(target, data);
      }
      if (declined) return reply(DECLINED);
      if (!ctx || !ctx.hasUI) return reply("Page reading isn't set up yet and there is no one here to ask. Work from the search snippets.");
      if (setup.supported === false) return reply("Page reading isn't available on this computer: Lightpanda has no download for it. Work from the search snippets.");
      const card = JSON.stringify({ tool: "lightpanda_setup", what: "Lightpanda", size: setup.size, version: setup.version, supported: setup.supported });
      const choice = await ctx.ui.select(card, [DOWNLOAD, NOT_NOW]);
      if (choice !== DOWNLOAD) {
        declined = true;                                              // a dismissed card counts as no, like save_skill
        return reply(DECLINED);
      }
      await fetch(`${lightpandaUrl}/install`, { method: "POST", signal, headers: bearer() }).catch(() => {});   // if this fails, the polling below says so
      const failed = await waitInstalled(signal, onUpdate);
      if (failed) return reply(failed);
      data = await read(target, signal);
      return data.error ? reply(data.error) : pageReply(target, data);
    },
  });

  // One ask of the status route, tolerant of a dropped connection: an unreadable answer is not a download error.
  async function statusOnce(signal) {
    try {
      const res = await fetch(lightpandaUrl, { signal, headers: bearer() });
      return await res.json().catch(() => ({}));
    } catch { return {}; }
  }

  // Waits for the download, reporting progress, and returns a sentence when it ended in error or took too long; null when it is done.
  async function waitInstalled(signal, onUpdate) {
    const deadline = TIMING.now() + TIMING.giveUpMs;
    let said = -1, saidInstalling = false;
    while (true) {
      const st = await statusOnce(signal);
      const upd = st.update || {};
      if (upd.state === "error") {
        return `Lightpanda couldn't be downloaded${upd.error ? ` (${upd.error})` : ""}. Work from the search snippets; the download can be tried again from the Engines page.`;
      }
      if (st.installed || upd.state === "done") return null;
      if (TIMING.now() >= deadline) {
        return "Lightpanda is still downloading after ten minutes, so this page was left for now. Work from the search snippets; the download carries on and the page can be read again in a little while.";
      }
      if (typeof onUpdate === "function") {
        if (upd.state === "downloading" && upd.total > 0) {
          const pct = Math.min(100, Math.floor((upd.bytes / upd.total) * 100));
          if (pct !== said) { said = pct; onUpdate({ content: [{ type: "text", text: `Downloading Lightpanda… ${pct}%` }] }); }
        } else if (upd.state === "installing" && !saidInstalling) {
          saidInstalling = true;
          onUpdate({ content: [{ type: "text", text: "Setting up Lightpanda…" }] });
        }
      }
      await TIMING.sleep(TIMING.pollMs);
    }
  }

  async function read(target, signal) {
    try {
      const res = await fetch(`${readUrl}?url=${encodeURIComponent(target)}`, { signal, headers: bearer() });
      return await res.json().catch(() => ({}));
    } catch {
      return { error: "The page reader didn't answer. Try again, or work from the search snippets.", code: "failed" };
    }
  }

  function pageReply(target, d) {
    const where = d.url || target;
    const cut = d.cut ? "\n\n(The page was longer than the 40,000 characters Shoggoth keeps, so it was cut short.)" : "";
    return reply(`${d.title || where}\n${where}\n\n${d.text}${cut}`, { url: where, title: d.title || "", cut: !!d.cut });
  }
}
