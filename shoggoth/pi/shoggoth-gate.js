// Shoggoth's approval gate for Pi. Loaded with `pi -e`; it is what makes Cowork ask before it acts.
//
// Modes (switch live with the /shoggoth-mode command, start with the SHOGGOTH_APPROVAL variable):
//   ask    reading inside the folders is free; every edit, new file and shell command asks first, and so does reading outside them (default)
//   edits  edits inside a folder you gave it go through; shell commands and anything outside the folders ask
//   auto   nothing asks (the folder boundary is not enforced either)
//   plan   read-only: edits and shell commands are refused so the model can only look and propose (reading outside the folders still asks)
//
// Reading: read, grep, find and ls on a place outside every folder of the chat asks first, because with a hosted model whatever is read
// is sent to the provider. "Allow for this session" covers that folder from then on. A short list of private places (Shoggoth's own
// settings and token, SSH and GPG keys, password stores, keyrings, browser profiles, other programs' environment) is never readable in
// any mode except auto, not even by asking, and not even through a link inside a folder; the model is told to ask the person to paste
// what it needs.
//
// Folders: the working folder plus any others the person added (SHOGGOTH_FOLDERS, a JSON list of {path, access}), where
// access is "write" or "read" ("Look only": edits there are refused in every mode except auto).
//
// Commands the person has said to "always allow" (SHOGGOTH_ALLOW, a JSON list of keys such as "pytest" or "npm test") run
// without asking in ask and edits modes, but only when the whole command line is made of allowed commands joined by
// && || ; or |, with nothing that could hide another command (substitution, redirection, backslashes, newlines).
//
// save_skill is the one exception to all of the above: it always asks the person itself (see shoggoth-skillsmith.js), so the gate stays out of its way.
//
// Questions reach Shoggoth as Pi's extension_ui_request "select" dialogs; Shoggoth draws them as approval cards.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

// propose_job only opens a form for the person to review; nothing is changed until they press Start
const READ_ONLY = new Set(["read", "grep", "find", "ls", "propose_job"]);
// The tools that look at files, each with an optional `path` (grep, find and ls look in the working folder when it is left out)
const LOOKS = new Set(["read", "grep", "find", "ls"]);
const WRITES = new Set(["edit", "write"]);
const ALLOW = "Allow", SESSION = "Allow for this session", DENY = "Don't allow", ALWAYS = "Always allow ";

// Programs that can run anything or reach other machines are never remembered, whatever was approved before.
const NEVER = new Set(["rm", "rmdir", "sudo", "su", "doas", "dd", "mkfs", "chmod", "chown", "sh", "bash", "zsh", "fish", "dash",
  "eval", "exec", "ssh", "scp", "sftp", "rsync", "curl", "wget", "nc", "ncat", "xargs", "find", "env", "nohup", "timeout",
  "watch", "docker", "podman", "kubectl", "systemctl", "kill", "pkill", "killall", "crontab", "mv", "cp", "ln", "shred"]);
// Programs whose first word alone says too little: "python" runs anything, "python -m pytest" does not.
const RUNNERS = new Set(["python", "python3", "node", "npx", "npm", "pnpm", "yarn", "bun", "deno", "pip", "pip3", "uv", "cargo", "go",
  "make", "dotnet", "mvn", "gradle", "poetry", "pipx", "ruby", "bundle", "rake", "php", "composer", "git", "tox", "nox", "perl", "lua",
  "Rscript", "julia"]);
const SCRIPT_RUNNERS = new Set(["npm", "pnpm", "yarn", "bun"]);

function parseList(name) {
  try { const v = JSON.parse(process.env[name] || "[]"); return Array.isArray(v) ? v : []; } catch { return []; }
}

// "pytest -q tests/" -> "pytest";  "python -m pytest -q" -> "python -m pytest";  "npm run build" -> "npm run build"
export function commandKey(segment) {
  const t = segment.trim().split(/\s+/).filter(Boolean);
  if (!t.length || t[0].includes("=")) return null;
  const head = t[0];
  if (NEVER.has(path.basename(head))) return null;
  if (!RUNNERS.has(head)) return head;
  if (SCRIPT_RUNNERS.has(head) && t[1] === "run" && t[2]) return `${head} run ${t[2]}`;
  if (t[1] === "-m" && t[2]) return `${head} -m ${t[2]}`;
  if (t[1] && !t[1].startsWith("-")) return `${head} ${t[1]}`;
  // Any other option first ("python3 -c ...", "node -e ...", "git -c core.sshCommand=... fetch") can run anything: never remembered,
  // so "Always allow python3" can't come to mean "always allow any Python code".
  if (t[1]) return null;
  return head;
}

// null when the line can't be reasoned about, else the keys of its segments (null entries are never-allowed programs).
export function lineKeys(cmd) {
  const s = String(cmd || "");
  if (/[`<>\\\n\r]|\$\(|\$\{|\(|\)|&(?!&)/.test(s.replace(/&&/g, ""))) return null;
  const parts = s.split(/&&|\|\||;|\|/).map((x) => x.trim());
  if (parts.some((x) => !x)) return null;
  return parts.map(commandKey);
}

// What a command could do beyond looking around, in words the card shows beside it. A reading of the text, not a guarantee: the command
// is still the thing to read. Exported so it can be tested.
// A program name only counts where a command starts (after ; && || | or a wrapper like sudo or xargs), so "echo rmdir" says nothing.
const at = (names, rest = "") => new RegExp("(?:^|[;&|(\\n])\\s*(?:(?:sudo|xargs|nohup|time|env|exec|command)\\s+)*(?:" + names + ")\\b" + rest);
const RISKS = [
  [at("curl|wget|ssh|scp|sftp|rsync|nc|ncat|ftp|telnet"), "can use the internet"],
  [at("git", "\\s+(?:push|pull|fetch|clone)\\b"), "can use the internet"],
  [at("pip3?|pipx|uv|npm|pnpm|yarn|bun|cargo|gem|apt(?:-get)?|dnf|yum|pacman|brew|snap|flatpak", "\\s+(?:install|add|i|remove|uninstall|upgrade|update|get)\\b"), "installs or removes software"],
  [at("go", "\\s+(?:get|install)\\b"), "installs or removes software"],
  [/\|\s*(?:sudo\s+)?(?:ba|z)?sh\b/, "installs or removes software"],
  [at("rm|rmdir|shred|unlink|truncate|trash"), "can delete or overwrite files"],
  [at("find", "[^;|&]*-delete\\b"), "can delete or overwrite files"],
  [at("git", "\\s+(?:clean|reset\\s+--hard|restore)\\b"), "can delete or overwrite files"],
  [at("sudo|su|doas|pkexec"), "runs with administrator rights"],
  [at("kill|pkill|killall|systemctl|crontab|reboot|shutdown|mkfs|dd|chmod|chown"), "changes the system or other programs"],
  [/(?:\.ssh|\.gnupg|\.password-store|\.mozilla|keyrings|kwalletd|ui-token|\.config\/(?:shoggoth|google-chrome|chromium|BraveSoftware|microsoft-edge|vivaldi)|\.local\/share\/shoggoth|\/proc\/[^\s/]+\/(?:environ|mem)\b)/, "reads private files"],
];
export function risksOf(command) {
  const text = String(command || "");
  return [...new Set(RISKS.filter(([re]) => re.test(text)).map(([, say]) => say))];
}

// ---- Private places -----------------------------------------------------------------------------------------------------------------
// Where Shoggoth keeps its own settings and data, the same places shoggoth/store.py uses.
function ownFolders(env, home) {
  const out = [];
  for (const [over, xdg, fallback] of [["SHOGGOTH_CONFIG_DIR", "XDG_CONFIG_HOME", ".config"], ["SHOGGOTH_DATA_DIR", "XDG_DATA_HOME", ".local/share"]]) {
    if (env[over]) out.push(env[over]);
    for (const base of [env[xdg], path.join(home, fallback)]) if (base) out.push(path.join(base, "shoggoth"));
  }
  try { out.push(path.join(os.tmpdir(), "shoggoth-" + os.userInfo().uid)); } catch { /* no user info: the other places still count */ }
  return out;
}

// Places a model may never read, in any mode except auto. Exported so it can be tested.
export function secretPlaces(env = process.env, home = os.homedir()) {
  const h = (...p) => path.join(home, ...p);
  const config = env.XDG_CONFIG_HOME || h(".config");
  const data = env.XDG_DATA_HOME || h(".local/share");
  const places = [
    ...ownFolders(env, home),
    h(".ssh"), h(".gnupg"), h(".password-store"),
    path.join(data, "keyrings"), path.join(data, "kwalletd"), h(".local/share/keyrings"), h(".local/share/kwalletd"),
    h(".mozilla"), h(".thunderbird"), h(".config/google-chrome"), h(".config/chromium"), h(".config/BraveSoftware"),
    h(".config/microsoft-edge"), h(".config/vivaldi"), h(".config/opera"),
    path.join(config, "google-chrome"), path.join(config, "chromium"), path.join(config, "BraveSoftware"),
    path.join(config, "microsoft-edge"), path.join(config, "vivaldi"),
    h("snap/firefox"), h("snap/chromium"), h("snap/brave"), h(".var/app/org.mozilla.firefox"), h(".var/app/org.chromium.Chromium"),
    h(".var/app/com.brave.Browser"), h(".var/app/com.google.Chrome"),
  ];
  return [...new Set(places.map((p) => path.resolve(p)))];
}

// The real place a path points to, links followed. A path that does not exist yet is resolved from its nearest existing parent, so a
// link in the middle of it still counts.
export function realish(p) {
  let abs = path.resolve(p), tail = "";
  for (let i = 0; i < 64; i++) {
    try { return path.join(fs.realpathSync(abs), tail); } catch { /* try the parent */ }
    const up = path.dirname(abs);
    if (up === abs) break;
    tail = path.join(path.basename(abs), tail);
    abs = up;
  }
  return path.resolve(p);
}

const within = (parent, child) => { const r = path.relative(parent, child); return r === "" || (!r.startsWith("..") && !path.isAbsolute(r)); };
// Another program's environment and memory hold its secrets; /proc/<pid>/cmdline and the rest of /proc are fine.
const PROC_SECRET = /^\/proc\/[^/]+\/(?:task\/[^/]+\/)?(?:environ|mem)$/;

// Is this path (as written, or once links are followed) one of the private places? `places` is secretPlaces().
export function isSecretPath(p, places) {
  const lexical = path.resolve(p), real = realish(p);
  if (PROC_SECRET.test(lexical) || PROC_SECRET.test(real)) return true;
  return places.some((s) => [s, realish(s)].some((x) => within(x, lexical) || within(x, real)));
}

// What a model wrote for a path, as the tools understand it: a leading @ is dropped and ~ is the home folder.
function toPath(raw, base, home) {
  let t = String(raw || "").replace(/^@/, "");
  if (t === "~") t = home; else if (t.startsWith("~/")) t = path.join(home, t.slice(2));
  return path.resolve(base, t);
}

export default function (pi) {
  let mode = process.env.SHOGGOTH_APPROVAL || "ask";
  const askSearch = process.env.SHOGGOTH_SEARCH_ASK !== "0";      // the person can let searches through without asking; reading a page always asks
  const home = path.resolve(process.cwd());
  const extra = parseList("SHOGGOTH_FOLDERS").map((f) => ({ path: path.resolve(String(f.path || "")), access: f.access === "read" ? "read" : "write" }));
  const folders = [{ path: home, access: "write" }, ...extra.filter((f) => f.path !== home)];
  const granted = new Set();                 // "edit" / "write" approved for the rest of the session
  const allowed = new Set(parseList("SHOGGOTH_ALLOW").map(String));
  const looked = new Set();                  // folders outside the chat that the person let it read for the rest of the session
  const userHome = os.homedir();
  const secrets = secretPlaces(process.env, userHome);
  const realFolders = folders.map((f) => realish(f.path));

  // The folder a path belongs to (the deepest one), or null when it is outside all of them.
  const folderOf = (p) => {
    const abs = path.resolve(home, String(p || ""));
    let best = null;
    for (const f of folders) {
      const rel = path.relative(f.path, abs);
      if (!rel.startsWith("..") && !path.isAbsolute(rel) && (!best || f.path.length > best.path.length)) best = f;
    }
    return best;
  };

  pi.registerCommand("shoggoth-mode", {
    description: "Set how often Shoggoth asks before acting: ask, edits, auto or plan",
    handler: async (arg, ctx) => {
      const next = String(arg || "").trim();
      if (!["ask", "edits", "auto", "plan"].includes(next)) {
        ctx.ui.notify("Mode must be ask, edits, auto or plan", "error");
        return;
      }
      mode = next;
      if (next === "ask" || next === "plan") { granted.clear(); looked.clear(); }
      ctx.ui.setStatus("shoggoth-mode", next);
    },
  });

  // save_skill (shoggoth-skillsmith.js) asks the person itself, in every mode, with a card showing the whole skill. If the gate asked
  // as well there would be two cards for one decision, and in plan mode the gate would refuse it before the person could answer.
  // So the gate lets it through, but only when the tool really is the one from shoggoth-skillsmith.js: a tool of the same name from
  // anywhere else (a package) is not recognised, and is gated like any other.
  // Compared by full path to the copy that sits beside this gate, not by file name: a package could ship its own
  // shoggoth-skillsmith.js, and a name match alone would let its save_skill through ungated.
  const real = (p) => { try { return fs.realpathSync(p); } catch { return path.resolve(p); } };
  const SKILLSMITH = real(path.join(path.dirname(new URL(import.meta.url).pathname), "shoggoth-skillsmith.js"));
  const isSkillsmith = () => {
    try {
      const t = pi.getAllTools().find((x) => x.name === "save_skill");
      const p = String((t && t.sourceInfo && t.sourceInfo.path) || "");
      return !!p && real(p) === SKILLSMITH;
    } catch { return false; }
  };

  // Reading is free inside the chat's folders, but a place outside them (or one of the private places, whatever the folder) is not.
  // Returns a block for the model, or undefined to let the read through.
  async function checkLook(tool, input, ctx) {
    const given = input && input.path;
    if (given === undefined || given === null || given === "") return undefined;     // no path means the working folder
    const abs = toPath(given, home, userHome);
    if (isSecretPath(abs, secrets)) {
      return { block: true, reason: `${abs} is one of the private places Shoggoth never lets a model read (passwords, keys, browser data, its own settings). Do not try another way in. If you need something from there, ask the user to paste it into the chat.` };
    }
    const real = realish(abs);
    if (realFolders.some((f) => within(f, real))) return undefined;
    let isDir = false;
    try { isDir = fs.statSync(real).isDirectory(); } catch { /* a file that is not there: its folder is what counts */ }
    const dir = isDir ? real : path.dirname(real);
    if ([...looked].some((d) => within(d, real))) return undefined;
    const title = JSON.stringify({ tool, what: abs, outside: true, folder: home, key: null, risks: [] });
    const choice = await ctx.ui.select(title, [ALLOW, SESSION, DENY]);
    if (choice === SESSION && dir !== path.parse(dir).root) looked.add(dir);       // never the whole disk
    if (choice === ALLOW || choice === SESSION) return undefined;
    return { block: true, reason: "The user did not allow reading outside this chat's folders. Work with what is inside them, or ask what they would like instead." };
  }

  pi.on("tool_call", async (event, ctx) => {
    const tool = event.toolName;
    if (tool === "save_skill" && isSkillsmith()) return undefined;
    // A web search reads nothing on this computer but sends the person's words to search sources, and read_page fetches a page
    // from the internet; both ask in every mode except "auto" (including read-only plan mode). "Allow for this session" covers
    // the rest of the conversation, and each tool gets its own yes: letting searches through says nothing about reading pages.
    if ((tool === "web_search" || tool === "read_page") && mode !== "auto" && !granted.has(tool) && (tool === "read_page" || askSearch)) {
      const what = tool === "read_page"
        ? String((event.input && event.input.url) || "")
        : String((event.input && event.input.query) || "");
      const choice = await ctx.ui.select(JSON.stringify({ tool, what, outside: false, folder: home, key: null }), [ALLOW, SESSION, DENY]);
      if (choice === SESSION) granted.add(tool);
      if (choice === ALLOW || choice === SESSION) return undefined;
      return { block: true, reason: tool === "read_page"
        ? "The user did not allow reading this page. Work from the search snippets, or ask what they would like instead."
        : "The user did not allow this search. Answer from what you know, or ask what they would like instead." };
    }
    if (tool === "web_search" && !askSearch) return undefined;     // the person chose to let searches through; nothing on this computer is touched
    if (LOOKS.has(tool) && mode !== "auto") {
      const blocked = await checkLook(tool, event.input, ctx);
      if (blocked) return blocked;
    }
    if (READ_ONLY.has(tool) || mode === "auto") return undefined;

    if (mode === "plan") {
      return { block: true, reason: "Shoggoth is in read-only (plan) mode. Describe what you would change instead of changing it." };
    }
    const target = event.input && (event.input.path || event.input.file_path);
    const where = WRITES.has(tool) && target ? folderOf(target) : null;
    const outside = WRITES.has(tool) && target && !where;

    if (WRITES.has(tool) && where && where.access === "read") {
      return { block: true, reason: `${where.path} is set to Look only for this chat, so nothing there can be changed. Tell the user, or suggest the change instead of making it.` };
    }
    if (mode === "edits" && WRITES.has(tool) && !outside) return undefined;
    if (granted.has(tool) && !outside) return undefined;

    let key = null, unallowed = [];
    if (tool === "bash") {
      const keys = lineKeys(event.input && event.input.command);
      const ok = (k) => k && (k === "cd" || allowed.has(k));       // changing directory is harmless on its own
      if (keys && keys.every(ok)) return undefined;
      if (keys) {
        unallowed = [...new Set(keys.filter((k) => !ok(k)))];
        if (unallowed.length === 1 && unallowed[0]) key = unallowed[0];
      }
    }

    const what = tool === "bash" ? String(event.input.command || "")
      : WRITES.has(tool) ? String(target || "")
      : JSON.stringify(event.input || {}).slice(0, 400);
    const title = JSON.stringify({ tool, what, outside: !!outside, folder: home, key, risks: tool === "bash" ? risksOf(event.input && event.input.command) : [] });
    const options = [ALLOW];
    if (tool === "bash") { if (key) options.push(ALWAYS + key); }
    else if (!outside) options.push(SESSION);
    options.push(DENY);
    const choice = await ctx.ui.select(title, options);
    if (choice === SESSION) granted.add(tool);
    if (typeof choice === "string" && choice.startsWith(ALWAYS) && key) { allowed.add(key); return undefined; }
    if (choice === ALLOW || choice === SESSION) return undefined;
    return { block: true, reason: "The user did not allow this action. Ask what they would like instead." };
  });
}
