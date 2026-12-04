"""`shoggoth <command>`: see and drive the Shoggoth that is already running, from a terminal or from another program.

It never starts a second Shoggoth behind your back. It finds the running one on this computer (127.0.0.1 only, never the
network), proves who it is with the secret Shoggoth keeps in its config folder (the `ui-token` file, readable only by you; see
uiauth.py), and calls the same /ui routes the page uses. Every command takes --json for output a program can read.

Exit codes: 0 done, 1 something went wrong, 2 the command was typed wrong, 3 waiting for you (a question to answer, or a job
paused for you), 4 Shoggoth isn't running. Standard library only.
"""
import argparse
import hashlib
import http.client
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import store  # noqa: E402

COMMANDS = ("help", "status", "start", "quit", "models", "endpoint", "tasks", "chat", "job", "pending", "answer")
CHANGES = {"start", "quit", "chat", "answer", ("models", "load"), ("models", "unload"),
           ("job", "start"), ("job", "pause"), ("job", "resume"), ("job", "fresh"), ("job", "stop"), ("job", "remove"),
           ("job", "apply"), ("job", "discard"), ("job", "note")}
FINISHED = ("done", "stopped", "failed", "interrupted")
OK, FAILED, USAGE, WAITING, NOT_RUNNING = 0, 1, 2, 3, 4
DEFAULT_PORT = 13306


class Problem(Exception):
    def __init__(self, msg, code=FAILED):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------- finding Shoggoth and talking to it
def profile_id():
    """The same id server.profile_id() gives: which Shoggoth on this computer is yours."""
    return hashlib.sha256(os.path.abspath(store.data_dir()).encode()).hexdigest()[:12]


def ping(port, timeout=1.5):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("GET", "/ui/ping")
        info = json.loads(c.getresponse().read())
        return info if isinstance(info, dict) and info.get("shoggoth") else None
    except (OSError, ValueError):
        return None


def find(port=None):
    """(port, {zest: version, profile}) of your running Shoggoth. Looks where Shoggoth would start: the port and the ten after it."""
    if port:
        info = ping(port)
        if not info:
            raise Problem("Shoggoth isn't running on port %d. Start it with: shoggoth start" % port, NOT_RUNNING)
        return port, info
    base = int(os.environ.get("SHOGGOTH_PORT") or DEFAULT_PORT)
    mine, other = profile_id(), None
    for p in range(base, base + 11):
        info = ping(p, 0.8)
        if info and info.get("profile") == mine:
            return p, info
        if info and other is None:
            other = p
    if other:
        raise Problem("The Shoggoth on port %d belongs to another profile, not this one. Use --port to pick one, or start yours: "
                      "shoggoth start" % other, NOT_RUNNING)
    raise Problem("Shoggoth isn't running. Start it with: shoggoth start", NOT_RUNNING)


def secret():
    """The key the page's server accepts as `Authorization: Bearer`. Read, never made: only Shoggoth itself makes it."""
    if os.environ.get("SHOGGOTH_TOKEN"):
        return os.environ["SHOGGOTH_TOKEN"]
    path = os.path.join(store.config_dir(), "ui-token")
    try:
        with open(path) as f:
            t = f.read().strip()
    except OSError:
        t = ""
    if len(t) < 20:
        raise Problem("Can't read Shoggoth's key (%s). Run this as the same user that runs Shoggoth." % path)
    return t


class Client:
    def __init__(self, port=None):
        self.port, self.info = find(port)
        self.key = secret()

    def _conn(self, timeout):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def call(self, method, path, body=None, timeout=60):
        c = self._conn(timeout)
        headers = {"Authorization": "Bearer " + self.key}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            c.request(method, path, body=data, headers=headers)
            r = c.getresponse()
            raw = r.read()
        except OSError as e:
            raise Problem("Lost touch with Shoggoth (%s)." % (e.strerror or e))
        try:
            d = json.loads(raw or b"{}")
        except ValueError:
            d = {}
        if r.status == 401:
            raise Problem("Shoggoth didn't accept the key. If you started it with SHOGGOTH_TOKEN set, set the same here.")
        if r.status >= 400 or (isinstance(d, dict) and d.get("ok") is False and d.get("error")):
            raise Problem((d.get("error") if isinstance(d, dict) else "") or "Shoggoth said no (%d)." % r.status)
        return d

    def get(self, path, timeout=60):
        return self.call("GET", path, timeout=timeout)

    def post(self, path, body=None, timeout=300):
        return self.call("POST", path, body or {}, timeout=timeout)

    def events(self, path, timeout=60):
        """Server-sent events as (id or None, record). The server sends a ping every 15 seconds, so a quiet minute means it is gone."""
        c = self._conn(timeout)
        try:
            c.request("GET", path, headers={"Authorization": "Bearer " + self.key, "Accept": "text/event-stream"})
            r = c.getresponse()
        except OSError as e:
            raise Problem("Lost touch with Shoggoth (%s)." % (e.strerror or e))
        if r.status != 200:
            try:
                raise Problem(json.loads(r.read()).get("error") or "Shoggoth said no (%d)." % r.status)
            except ValueError:
                raise Problem("Shoggoth said no (%d)." % r.status)
        eid, data = None, []
        while True:
            try:
                line = r.readline()
            except OSError:
                return
            if not line:
                return
            line = line.decode("utf8", "replace").rstrip("\r\n")
            if not line:
                if data:
                    try:
                        yield eid, json.loads("\n".join(data))
                    except ValueError:
                        pass
                eid, data = None, []
            elif line.startswith("id:"):
                eid = int(line[3:].strip() or 0)
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())


# ---------------------------------------------------------------- output
class Out:
    def __init__(self, as_json):
        self.json = as_json

    def done(self, obj, text):
        """One result: the object with --json, else the text."""
        if self.json:
            print(json.dumps(obj, indent=None, sort_keys=True), flush=True)
        elif text:
            print(text, flush=True)

    def line(self, obj, text):
        """One line of a stream (job watch): a JSON line each with --json."""
        self.done(obj, text)

    def note(self, text):
        """Progress for a person; never on stdout with --json."""
        if not self.json:
            print(text, file=sys.stderr, flush=True)


def ago(seconds):
    s = int(max(0, seconds or 0))
    if s < 90:
        return "%d s" % s
    if s < 5400:
        return "%d min" % round(s / 60)
    return ("%d h" % (s // 3600)) if s % 3600 == 0 else "%.1f h" % (s / 3600)


def parse_time(text):
    """"2h", "90m", "1h30m", "45s", "none"; a plain number is minutes."""
    t = str(text).strip().lower()
    if t in ("0", "none", "no", "off"):
        return 0
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return int(float(t) * 60)
    m = re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)m(?:in)?)?\s*(?:(\d+)s)?", t)
    if not m or not any(m.groups()):
        raise Problem("A time looks like 2h, 90m or 1h30m.", USAGE)
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def short_path(p):
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p and (p == home or p.startswith(home + os.sep)) else (p or "")


# ---------------------------------------------------------------- tasks, chats and jobs

def jobs_of(st):
    """Every job in a /ui/cowork answer: the flat list (it includes jobs started on their own), else the ones under chats."""
    if "jobs" in st:
        return st["jobs"]
    return [j for t in st.get("tasks", []) for j in t.get("jobs", [])]


def resolve(cl, ref, want="any"):
    """A chat or job id from the whole id or its first few letters. Returns (id, the row, "chat" or "job")."""
    ref = str(ref or "").strip()
    if not ref:
        raise Problem("Say which one (its id, or its first few letters).", USAGE)
    st = cl.get("/ui/cowork")
    rows = [(t["id"], t, "chat") for t in st.get("tasks", [])] + [(j["id"], j, "job") for j in jobs_of(st)]
    rows = [r for r in rows if want in ("any", r[2])]
    exact = [r for r in rows if r[0] == ref]
    hits = exact or [r for r in rows if r[0].startswith(ref)]
    if not hits:
        raise Problem("No %s with the id %s." % ("chat or job" if want == "any" else want, ref))
    if len(hits) > 1:
        raise Problem("More than one starts with %s: %s. Type more of the id." % (ref, ", ".join(h[0] for h in hits[:5])), USAGE)
    return hits[0]


def job_obj(d):
    """The stable --json shape of a job (from /ui/cowork/job, or the job rows of /ui/cowork)."""
    keys = ("id", "title", "goal", "state", "round", "rounds_max", "seconds_max", "spent", "check", "check_kind", "copy",
            "copy_state", "doing", "need", "wait_reason", "stuck_msg", "stop_reason", "fresh_count", "review", "started", "finished",
            "last_note")
    out = {k: d.get(k) for k in keys}
    out["in_place"] = not d.get("copy")
    for k in ("origin", "cwd", "parent", "notes"):
        if k in d:
            out[k] = d[k]
    if "results" in d:
        out["results"] = [{k: r.get(k) for k in ("n", "ok", "metric", "summary", "note")} for r in d.get("results") or []]
    return out


def job_state_text(j):
    st = j.get("state") or ""
    bits = [st]
    n = (j.get("round") or 0) + (1 if st == "working" else 0)        # `round` counts finished rounds; while working it is on the next
    if n:
        bits.append("round %d of %d" % (n, j.get("rounds_max") or 0))
    if j.get("spent"):
        bits.append(ago(j["spent"]) + (" of " + ago(j["seconds_max"]) if j.get("seconds_max") else ""))
    return " · ".join(bits)


def job_next_step(j):
    """What a person (or agent) can do now, in one line, or ""."""
    jid = j.get("id", "")
    if j.get("state") == "paused" and j.get("wait_reason") == "stuck":
        return ("It looks stuck: %s\nStart fresh: shoggoth job fresh %s   Keep going: shoggoth job resume %s   Stop: shoggoth job stop %s"
                % (j.get("stuck_msg") or "two rounds got no closer.", jid, jid, jid))
    if j.get("state") == "paused" and j.get("wait_reason") == "review":
        return "Waiting for your OK after the round. Continue: shoggoth job resume %s" % jid
    if j.get("state") == "paused":
        return "Paused. Continue: shoggoth job resume %s" % jid
    if j.get("need"):
        return "It is waiting for an answer. See: shoggoth pending"
    if j.get("state") == "interrupted":
        return "Interrupted when Shoggoth closed. Continue: shoggoth job resume %s" % jid
    if j.get("state") == "done" and j.get("copy") and j.get("copy_state") not in ("applied", "discarded"):
        return "Its changes are in a copy. See them: shoggoth job changes %s   Apply: shoggoth job apply %s" % (jid, jid)
    return ""


def job_text(j):
    lines = ["%s  (job %s)" % (j.get("title") or j.get("goal"), j.get("id")), "State: " + job_state_text(j)]
    if j.get("doing") and j.get("state") in ("working", "queued"):
        lines.append("Now: " + j["doing"])
    if j.get("check"):
        lines.append("Done when: " + j["check"] + ("" if j.get("check_kind") == "command" else "  (in words)"))
    lines.append("Works in: " + ("the folder itself" if not j.get("copy") else "a copy of " + short_path(j.get("origin", ""))))
    for r in j.get("results") or []:
        if not r.get("n"):
            continue
        res = "passed" if r.get("ok") else "failed" if r.get("ok") is False else "—"
        lines.append("  round %-3d %-6s %s" % (r["n"], res, " · ".join(x for x in (r.get("summary") or "", r.get("note") or "") if x)))
    if j.get("stop_reason") and j.get("state") in FINISHED:
        lines.append("Ended: " + j["stop_reason"])
    nxt = job_next_step(j)
    if nxt:
        lines.append(nxt)
    return "\n".join(lines)


def question_obj(q):
    info = q.get("info") or {}
    return {"id": q.get("id"), "task": q.get("task"), "kind": q.get("kind"), "task_title": q.get("task_title"), "parent": q.get("parent"),
            "method": q.get("method"), "tool": info.get("tool"), "what": info.get("what"), "outside": bool(info.get("outside")),
            "folder": info.get("folder"), "key": info.get("key"), "risks": info.get("risks") or [], "options": q.get("options") or [],
            "title": q.get("title") if not info else None, "message": q.get("message") or None}


VERBS = {"web_search": "search the web for", "read_page": "read a web page", "bash": "run a command", "write": "write a file", "edit": "edit a file", "read": "read a file",
         "grep": "search inside files in", "find": "look for files in", "ls": "list a folder", "save_skill": "save a skill"}


def question_text(q):
    o = question_obj(q)
    head = "%s wants to %s" % ("Job \"%s\"" % o["task_title"] if o["kind"] == "job" else "Chat \"%s\"" % o["task_title"],
                              VERBS.get(o["tool"], "use " + str(o["tool"])) if o["tool"] else "know: " + str(o["title"] or o["message"]))
    lines = ["%s  (question %s)" % (head, o["id"])]
    if o["what"]:
        lines.append("    " + str(o["what"]).replace("\n", "\n    "))
    if o["outside"]:
        lines.append("  This is outside its folder (%s)." % o["folder"])
    if o["risks"]:
        lines.append("  This command %s. Read it before you allow it." % ", and ".join(o["risks"]))
    words = [w for w, opt in (("allow", "Allow"), ("session", "Allow for this session"), ("deny", "Don't allow")) if opt in o["options"]]
    if any(x.startswith("Always allow ") for x in o["options"]):
        words.insert(1, "always")
    if words:
        lines.append("  Answer: shoggoth answer %s %s" % (o["id"], "|".join(words)))
    elif o["method"] == "confirm":
        lines.append("  Answer: shoggoth answer %s yes|no" % o["id"])
    else:
        lines.append("  Answer: shoggoth answer %s \"your answer\"" % o["id"])
    return "\n".join(lines)


def pending_for(cl, task=None):
    qs = cl.get("/ui/cowork/pending").get("pending", [])
    return [q for q in qs if task is None or q.get("task") == task]


# ---------------------------------------------------------------- commands
def cmd_help(cl, a, out):
    out.done({"commands": list(COMMANDS)}, USAGE_TEXT)
    return OK


def cmd_status(cl, a, out):
    setup = cl.get("/ui/setup")
    model = cl.get("/ui/model")
    st = cl.get("/ui/cowork")
    tasks, jobs = st.get("tasks", []), jobs_of(st)
    eng = setup.get("engine") or {}
    obj = {"running": True, "version": cl.info.get("shoggoth"), "port": cl.port, "url": "http://127.0.0.1:%d/" % cl.port,
           "mode": setup.get("mode"), "engine": {"installed": bool(eng.get("installed")), "running": bool(eng.get("running")),
                                                  "version": eng.get("tag") or "", "backend": eng.get("backend_name") or "", "error": eng.get("error")},
           "model": {"loaded": model.get("loaded"), "ctx": model.get("ctx") or 0, "loading": (model.get("loading") or {}).get("model")},
           "chats_working": sum(1 for t in tasks if t.get("running")),
           "jobs": [job_obj(j) for j in jobs if j.get("state") in ("queued", "working", "paused")],
           "waiting_for_you": sum(t.get("need") or 0 for t in tasks)}
    if setup.get("mode") == "builtin":
        e = "llama.cpp %s (%s), %s" % (obj["engine"]["version"] or "?", obj["engine"]["backend"] or "?", "running" if obj["engine"]["running"] else "not running") \
            if obj["engine"]["installed"] else "llama.cpp isn't set up yet"
    else:
        e = "connected servers only"
    lines = ["Shoggoth %s is running on port %d." % (obj["version"], cl.port), "Engine: " + e,
             "Model in memory: " + ("%s (%d tokens of context)" % (obj["model"]["loaded"], obj["model"]["ctx"]) if obj["model"]["loaded"] else "none")
             + (", loading " + obj["model"]["loading"] if obj["model"]["loading"] else "")]
    if obj["chats_working"]:
        lines.append("Chats answering: %d" % obj["chats_working"])
    for j in obj["jobs"]:
        lines.append("Job %s  %s  %s" % (j["id"], job_state_text(j), j["title"]))
    if obj["waiting_for_you"]:
        lines.append("Waiting for your answer: %d. See: shoggoth pending" % obj["waiting_for_you"])
    out.done(obj, "\n".join(lines))
    return OK


def cmd_start(a, out):
    port = a.port or int(os.environ.get("SHOGGOTH_PORT") or DEFAULT_PORT)
    try:
        p, info = find(a.port)
        out.done({"running": True, "started": False, "port": p, "version": info.get("shoggoth")}, "Shoggoth is already running on port %d." % p)
        return OK
    except Problem as e:
        if e.code != NOT_RUNNING:
            raise
    if os.environ.get("APPIMAGE"):
        # through the AppImage again: this one's files go away when this command ends, and the new Shoggoth must outlive it
        args = [os.environ["APPIMAGE"], "--port", str(port)]
    else:
        args = [sys.executable] + (["-I"] if sys.flags.isolated else []) + [os.path.join(HERE, "server.py"), "--port", str(port), "--app"]
    args += ["--no-browser", "--keep-running"] if a.no_window else []
    log = os.path.join(store.data_dir(), "shoggoth-cli-start.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "ab") as f:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True, close_fds=True)
    out.note("Starting Shoggoth…")
    end = time.time() + 60
    while time.time() < end:
        time.sleep(0.5)
        try:
            p, info = find(None if not a.port else a.port)
            out.done({"running": True, "started": True, "port": p, "version": info.get("shoggoth"), "window": not a.no_window},
                     "Shoggoth %s is running on port %d.%s" % (info.get("shoggoth"), p, "" if not a.no_window else " It has no window and keeps running until: shoggoth quit"))
            return OK
        except Problem:
            continue
    raise Problem("Shoggoth didn't start within a minute. What it said is in %s" % log)


def cmd_quit(cl, a, out):
    cl.post("/ui/quit")
    out.done({"ok": True}, "Shoggoth is closing. Chats stop, and a working job comes back as interrupted next time.")
    return OK


def cmd_models(cl, a, out):
    if a.action == "load":
        body = {"model": a.name}
        if a.ctx:
            body["ctx"] = a.ctx
        out.note("Loading %s…" % a.name)
        r = cl.post("/ui/model/load", body, timeout=900)
        out.done({"ok": True, "model": a.name, "ctx": r.get("ctx")}, "Loaded %s." % a.name)
        return OK
    if a.action == "unload":
        cl.post("/ui/model/unload", {"model": a.name})
        out.done({"ok": True, "model": a.name}, "Unloaded %s." % a.name)
        return OK
    ms = cl.get("/ui/cowork/models").get("models", [])
    state = cl.get("/ui/model")
    rows = [{"id": m.get("id"), "title": m.get("title") or m.get("id"), "engine": m.get("engine"), "loaded": bool(m.get("live")),
             "ctx": m.get("ctx") or 0, "tools": m.get("tools"), "vision": m.get("vision"), "reasoning": m.get("reasoning")} for m in ms]
    if not rows:
        text = "No models yet. Download one in Shoggoth's Models page."
    else:
        w = max(len(r["id"]) for r in rows)
        text = "\n".join("%s %-*s  %s" % ("*" if r["loaded"] else " ", w, r["id"], r["engine"] or "") for r in rows) + "\n* = in memory now"
    out.done({"models": rows, "loaded": state.get("loaded"), "loading": (state.get("loading") or {}).get("model")}, text)
    return OK


def cmd_endpoint(cl, a, out):
    g = cl.get("/ui/server").get("gateway") or {}
    obj = {"url": g.get("url"), "key": g.get("key"), "enabled": bool(g.get("enabled")), "running": bool(g.get("running")),
           "error": g.get("error"), "lan_url": g.get("lan_url")}
    lines = ["Address: %s" % obj["url"], "Key:     %s" % obj["key"]]
    if not obj["running"]:
        lines.append("It isn't answering right now%s. Turn it on in Advanced, then Server." % (": " + obj["error"] if obj["error"] else ""))
    lines.append("Any app that talks to an OpenAI-style server can use it, for example:")
    lines.append("  curl %s/models -H 'Authorization: Bearer %s'" % (obj["url"], obj["key"]))
    out.done(obj, "\n".join(lines))
    return OK


def cmd_tasks(cl, a, out):
    st = cl.get("/ui/cowork")
    tasks = st.get("tasks", [])
    rows = []
    for t in tasks:
        rows.append({"id": t["id"], "title": t.get("title"), "folder": t.get("cwd"), "home": bool(t.get("home")), "mode": t.get("mode"),
                     "model": t.get("model"), "state": t.get("state") or "", "running": bool(t.get("running")),
                     "need": t.get("need") or 0, "doing": t.get("doing") or "", "jobs": [job_obj(j) for j in t.get("jobs", [])]})
    lines = []
    for r in rows:
        lines.append("%s  %-30s %s%s" % (r["id"], (r["title"] or "")[:30], short_path(r["folder"]),
                                          ("  · " + r["doing"]) if r["doing"] else ""))
        for j in r["jobs"]:
            lines.append("  └ job %s  %-26s %s" % (j["id"], (j["title"] or "")[:26], job_state_text(j)))
    alone = [job_obj(j) for j in jobs_of(st) if not j.get("parent")]
    for j in alone:
        lines.append("job %s  %-30s %s" % (j["id"], (j["title"] or "")[:30], job_state_text(j)))
    out.done({"chats": rows, "jobs": alone}, "\n".join(lines) or "No chats yet.")
    return OK


def _history_reply(msgs):
    for m in reversed(msgs or []):
        if m.get("role") == "assistant":
            c = m.get("content")
            text = c if isinstance(c, str) else "\n".join(x.get("text", "") for x in (c or []) if isinstance(x, dict) and x.get("type") == "text")
            if text.strip():
                return text.strip()
    return ""


def converse(cl, cid, message, out, stream=True, timeout=3600):
    """Send `message` to chat `cid` (or with None, wait for what it is doing now) and follow it until it answers, asks, or fails.
    Returns (state, reply, question): state is "done", "asking" or "error"."""
    q = queue.Queue()

    def read():
        try:
            for eid, rec in cl.events("/ui/cowork/stream?id=%s&since=-1" % quote(cid), timeout=max(60, min(timeout, 600))):
                q.put(rec)
        except Problem as e:
            q.put({"type": "shoggoth_cli_error", "message": str(e)})
        q.put({"type": "shoggoth_cli_closed"})

    threading.Thread(target=read, daemon=True).start()
    history, end = [], time.time() + timeout

    def take(limit):
        try:
            return q.get(timeout=max(0.1, min(limit, end - time.time())))
        except queue.Empty:
            raise Problem("No answer within %s. It may still be working: shoggoth chat %s --wait" % (ago(timeout), cid))

    while True:                                     # the replay up to now: its history, then shoggoth_ready
        rec = take(120)
        t = rec.get("type")
        if t == "shoggoth_history":
            history = rec.get("messages") or []
        elif t == "shoggoth_ready":
            break
        elif t in ("shoggoth_cli_error", "shoggoth_cli_closed", "shoggoth_error"):
            return "error", "", rec.get("message") or "The chat stopped before it was ready."
    if message is None:
        asked = pending_for(cl, cid)
        if asked:
            return "asking", "", asked[0]
        row = resolve(cl, cid, "chat")[1]
        if not row.get("running"):
            return "done", _history_reply(history), None
    else:
        # What came straight after the replay is the tail of an earlier answer (a reply that settled as we connected): not ours.
        # Everything from here on is, even when the model answers before the POST below returns.
        while True:
            try:
                rec = q.get(timeout=0.3)
            except queue.Empty:
                break
            if rec.get("type") in ("shoggoth_cli_error", "shoggoth_cli_closed"):
                return "error", "", rec.get("message") or "The chat stopped before it was ready."
        cl.post("/ui/cowork/cmd", {"id": cid, "cmd": {"type": "prompt", "message": message}}, timeout=900)
    reply, started_text = "", False
    while True:
        rec = take(end - time.time())
        t = rec.get("type")
        if t == "extension_ui_request" and rec.get("method") in ("select", "confirm", "input", "editor"):
            asked = [x for x in pending_for(cl, cid) if x.get("id") == rec.get("id")]
            if asked:
                if stream and started_text and not out.json:
                    print(flush=True)
                return "asking", reply, asked[0]
            continue
        if t == "extension_ui_request" and rec.get("method") == "notify":
            out.note(rec.get("message") or "")
            continue
        if t == "message_update":
            e = rec.get("assistantMessageEvent") or {}
            if e.get("type") == "text_delta" and stream and not out.json:
                sys.stdout.write(e.get("delta") or "")
                sys.stdout.flush()
                started_text = True
        elif t == "message_end":
            m = rec.get("message") or {}
            if m.get("role") == "assistant":
                text = "\n".join(c.get("text", "") for c in (m.get("content") or []) if isinstance(c, dict) and c.get("type") == "text").strip()
                if text:
                    reply = text
                    if stream and started_text and not out.json:
                        print(flush=True)
                        started_text = False
        elif t == "tool_execution_start":
            out.note("· " + str(rec.get("toolName") or "tool") + (": " + _tool_what(rec.get("args")) if _tool_what(rec.get("args")) else ""))
        elif t == "agent_settled":
            return "done", reply, None
        elif t in ("shoggoth_error", "shoggoth_load_failed", "shoggoth_cli_error"):
            return "error", reply, rec.get("message") or "Something went wrong."
        elif t in ("shoggoth_exit", "shoggoth_cli_closed"):
            return "error", reply, "The chat stopped before it answered."


def _tool_what(args):
    a = args or {}
    s = str(a.get("command") or a.get("path") or a.get("file_path") or a.get("query") or a.get("pattern") or "")
    s = " ".join(s.split())
    return s[:100] + ("…" if len(s) > 100 else "")


def finish_conversation(out, cid, state, reply, question, stream):
    obj = {"chat": cid, "state": state, "reply": reply, "question": question_obj(question) if isinstance(question, dict) else None,
           "error": question if isinstance(question, str) else None}
    if state == "asking":
        text = question_text(question) + "\nThen keep reading the reply: shoggoth chat %s --wait" % cid
        if reply and not stream:
            text = reply + "\n\n" + text
        out.done(obj, text)
        return WAITING
    if state == "error":
        out.done(obj, ((reply + "\n\n") if reply and not stream else "") + "Error: " + str(question))
        return FAILED
    out.done(obj, "" if stream else reply)
    return OK


def cmd_chat(cl, a, out):
    message = a.message
    if message == "-":
        message = sys.stdin.read()
    if a.wait and message and not a.chat:
        a.chat, message = message, None             # shoggoth chat ID --wait
    if a.wait and message:
        raise Problem("Give a message, or --wait to keep reading the last one, not both.", USAGE)
    if not message and not a.wait:
        raise Problem("Say what to ask, for example: shoggoth chat \"Explain this folder\" --folder .", USAGE)
    if a.chat:
        cid = resolve(cl, a.chat, "chat")[0]
        if a.folder:
            raise Problem("--folder is for a new chat. This chat already has its folder.", USAGE)
        if a.mode:
            cl.post("/ui/cowork/mode", {"id": cid, "mode": a.mode})
        if a.model:
            cl.post("/ui/cowork/model", {"id": cid, "model": a.model})
    else:
        if a.wait:
            raise Problem("Say which chat to wait for: shoggoth chat ID --wait", USAGE)
        body = {"cwd": os.path.abspath(os.path.expanduser(a.folder)) if a.folder else "", "model": a.model or ""}
        if a.mode:
            body["mode"] = a.mode
        cid = cl.post("/ui/cowork/new", body)["task"]["id"]
        out.note("New chat %s" % cid)
    stream = not a.no_stream
    state, reply, question = converse(cl, cid, None if a.wait else message, out, stream=stream, timeout=a.timeout)
    return finish_conversation(out, cid, state, reply, question, stream)


def cmd_pending(cl, a, out):
    qs = pending_for(cl)
    out.done({"pending": [question_obj(q) for q in qs]}, "\n\n".join(question_text(q) for q in qs) or "Nothing is waiting for an answer.")
    return OK


CHANGE_WORDS = {"A": "added", "M": "changed", "D": "deleted"}
ANSWER_WORDS = {"allow": "Allow", "yes": "Allow", "session": "Allow for this session", "deny": "Don't allow", "no": "Don't allow"}


def cmd_answer(cl, a, out):
    qs = pending_for(cl)
    hits = [q for q in qs if q.get("id") == a.question] or [q for q in qs if str(q.get("id", "")).startswith(a.question)]
    if not hits:
        raise Problem("No question %s is waiting. It may have been answered already. See: shoggoth pending" % a.question)
    if len(hits) > 1:
        raise Problem("More than one question starts with %s. Type more of its id." % a.question, USAGE)
    q = hits[0]
    word = a.answer.strip()
    ans = {"id": q["id"]}
    opts = q.get("options") or []
    if q.get("method") == "select":
        if word in opts:
            ans["value"] = word
        elif word.lower() == "always":
            al = [o for o in opts if o.startswith("Always allow ")]
            if not al:
                raise Problem("\"Always allow\" isn't offered for this one. Answer allow, session or deny.", USAGE)
            ans["value"] = al[0]
        elif ANSWER_WORDS.get(word.lower()) in opts:
            ans["value"] = ANSWER_WORDS[word.lower()]
        else:
            raise Problem("Answer one of: %s" % ", ".join(opts), USAGE)
    elif q.get("method") == "confirm":
        if word.lower() not in ("yes", "no", "allow", "deny", "y", "n"):
            raise Problem("Answer yes or no.", USAGE)
        ans["confirmed"] = word.lower() in ("yes", "allow", "y")
    else:
        ans["value"] = a.answer
    cl.post("/ui/cowork/answer", {"id": q["task"], "answer": ans})
    out.done({"ok": True, "question": q["id"], "task": q["task"], "answer": ans.get("value", ans.get("confirmed"))},
             "Answered. %s" % ("Keep reading: shoggoth chat %s --wait" % q["task"] if q.get("kind") != "job" else "Follow it: shoggoth job watch %s" % q["task"]))
    return OK


# ---- jobs
def cmd_job(cl, a, out):
    act = a.action
    if act == "start":
        return job_start(cl, a, out)
    jid = resolve(cl, a.id, "job")[0]
    if act == "show":
        d = cl.get("/ui/cowork/job?id=" + quote(jid))
        out.done(job_obj(d), job_text(d))
        return OK
    if act == "watch":
        return job_watch(cl, jid, a, out)
    if act in ("pause", "resume", "fresh", "stop", "remove"):
        cl.post("/ui/cowork/job/ctl", {"id": jid, "action": act})
        d = cl.get("/ui/cowork/job?id=" + quote(jid)) if act != "remove" else {"id": jid, "state": "removed"}
        said = {"pause": "It pauses after the step it is on.", "resume": "It carries on.", "stop": "It stops after the step it is on.",
                "fresh": "It starts again with a clear memory and a note on what it already tried. The files keep the changes so far.",
                "remove": "Removed."}[act]
        out.done(dict(job_obj(d) if act != "remove" else d, ok=True, action=act), said)
        return OK
    if act == "note":
        cl.post("/ui/cowork/cmd", {"id": jid, "cmd": {"type": "prompt", "message": a.text}})
        out.done({"ok": True}, "Noted. The job reads it now, or at the start of its next round.")
        return OK
    if act == "changes":
        d = cl.get("/ui/cowork/job/changes?id=" + quote(jid))
        files = d.get("files") or []
        obj = {"id": jid, "mode": d.get("mode"), "state": d.get("state") or "", "origin": d.get("origin"),
               "files": [{"path": f.get("path"), "change": CHANGE_WORDS.get(f.get("status"), f.get("status")), "added": f.get("add", 0),
                          "removed": f.get("del", 0), "binary": bool(f.get("binary"))} for f in files]}
        if d.get("mode") == "none":
            text = {"applied": "Its changes were applied.", "discarded": "Its copy was thrown away.", "gone": "Its copy is gone."}.get(
                d.get("state"), "This job has no copy to show changes from.")
        elif not files:
            text = "No changes yet."
        else:
            text = "\n".join("%-8s %s  (+%d -%d)" % (f["change"], f["path"], f["added"], f["removed"]) for f in obj["files"])
            text += "\n" + ("Already in your folder (it works in the folder itself)." if d.get("mode") == "live"
                            else "Apply all: shoggoth job apply %s   Some: --only PATH   See one: shoggoth job diff %s PATH" % (jid, jid))
        out.done(obj, text)
        return OK
    if act == "diff":
        d = cl.get("/ui/cowork/job/diff?id=%s&path=%s" % (quote(jid), quote(a.path)))
        out.done({"id": jid, "path": a.path, "diff": d.get("text", ""), "truncated": bool(d.get("truncated"))}, d.get("text", ""))
        return OK
    if act == "apply":
        r = cl.post("/ui/cowork/job/apply", {"id": jid, "only": a.only or None})
        applied, skipped = r.get("applied") or [], r.get("conflicts") or []
        text = "Applied %d file%s to your folder." % (len(applied), "" if len(applied) == 1 else "s")
        for c in skipped:
            text += "\nSkipped %s: %s" % (c.get("path"), c.get("reason"))
        if r.get("remaining"):
            text += "\n%d change%s not applied yet." % (r["remaining"], "" if r["remaining"] == 1 else "s")
        out.done({"ok": True, "id": jid, "applied": applied, "skipped": skipped, "remaining": r.get("remaining", 0)}, text)
        return OK
    if act == "discard":
        cl.post("/ui/cowork/job/discard", {"id": jid})
        out.done({"ok": True, "id": jid}, "Threw away its copy. Your folder is as it was.")
        return OK
    raise Problem("unknown job command", USAGE)


def job_start(cl, a, out):
    goal = a.goal if a.goal != "-" else sys.stdin.read()
    if not (goal or "").strip():
        raise Problem("Say what the job should get done.", USAGE)
    spec = {"goal": goal, "check": a.check or "", "rounds": a.rounds, "copy": not a.in_place, "review": bool(a.review),
            "allow": a.allow or [], "source": "cli"}
    if a.chat:
        parent = resolve(cl, a.chat, "chat")[0]
    elif a.folder:
        folder = os.path.abspath(os.path.expanduser(a.folder))
        if not os.path.isdir(folder):
            raise Problem("The folder %s doesn't exist." % folder)
        parent, spec["folder"] = "", folder           # a job of its own: it shows on the Jobs page, not under a chat
    if a.check_kind:
        spec["check_kind"] = a.check_kind
    if a.time is not None:
        spec["seconds"] = parse_time(a.time)
    if a.model:
        spec["model"] = a.model
    if a.title:
        spec["title"] = a.title
    jid = cl.post("/ui/cowork/job/new", {"parent": parent, "job": spec})["id"]
    d = cl.get("/ui/cowork/job?id=" + quote(jid))
    out.done(dict(job_obj(d), chat=parent or None), "Started job %s in %s.\nFollow it: shoggoth job watch %s" % (
        jid, "a copy of " + short_path(d.get("origin", "")) if d.get("copy") else short_path(d.get("origin", "")), jid))
    return OK


def job_watch(cl, jid, a, out):
    """A line each time the job's state, round or step changes. Ends when it finishes, or (unless --keep-going) when it needs you."""
    last, end = None, time.time() + (a.timeout or 10 ** 9)
    seen_waits = set()
    while time.time() < end:
        try:
            for _, st in cl.events("/ui/cowork/live", timeout=60):
                j = next((j for j in jobs_of(st) if j["id"] == jid), None)
                if j is None:
                    raise Problem("The job %s is gone." % jid)
                key = (j.get("state"), j.get("round"), j.get("doing"), j.get("need"), j.get("wait_reason"))
                if key != last:
                    last = key
                    obj = dict(job_obj(j), event="update")
                    out.line(obj, "%s  %s%s" % (time.strftime("%H:%M:%S"), job_state_text(j), ("  · " + j["doing"]) if j.get("doing") else ""))
                if j.get("state") in FINISHED:
                    d = cl.get("/ui/cowork/job?id=" + quote(jid))
                    out.line(dict(job_obj(d), event="end"), job_text(d))
                    return OK if j["state"] == "done" else FAILED
                if j.get("need") or j.get("state") == "paused":
                    qs = pending_for(cl, jid)
                    mark = tuple(sorted(q["id"] for q in qs)) + ((j.get("state"), j.get("wait_reason")) if j.get("state") == "paused" else ())
                    if mark not in seen_waits:
                        seen_waits.add(mark)
                        said = "\n\n".join([question_text(q) for q in qs] + ([job_next_step(j)] if j.get("state") == "paused" else []))
                        if not a.keep_going:
                            out.line(dict(job_obj(j), event="waiting", questions=[question_obj(q) for q in qs]), said)
                            return WAITING
                        out.note(said)
                if time.time() >= end:
                    break
        except Problem as e:
            if "gone" in str(e):
                raise
            time.sleep(1)                           # the stream dropped: look again
            find(cl.port)
    raise Problem("Still going after %s. Keep watching: shoggoth job watch %s" % (ago(a.timeout), jid))


# ---------------------------------------------------------------- the command line
USAGE_TEXT = """Use the Shoggoth that is running on this computer, from a terminal.

  shoggoth status                     is it running, the engine, the model in memory, jobs
  shoggoth start [--no-window]        start Shoggoth if it isn't running
  shoggoth quit                       close Shoggoth
  shoggoth models                     the models you can use (* = in memory now)
  shoggoth models load NAME | unload NAME
  shoggoth endpoint                   the address and key other apps use for your models
  shoggoth tasks                      your chats, and the jobs under them
  shoggoth chat "MESSAGE" [--folder DIR] [--chat ID] [--mode ask|edits|auto|plan]
  shoggoth chat ID --wait             keep reading a chat's reply (after answering a question)
  shoggoth job start "GOAL" --folder DIR [--check "CMD" | --check "in words"] [--rounds N] [--time 2h] [--in-place] [--review]
  shoggoth job show|watch ID
  shoggoth job pause|resume|fresh|stop|remove ID
  shoggoth job note ID "TEXT"         a note it reads in its next round
  shoggoth job changes ID | diff ID PATH | apply ID [--only PATH ...] | discard ID
  shoggoth pending                    questions waiting for your OK
  shoggoth answer QUESTION allow|session|always|deny

Every command takes --json. Ids can be shortened to their first few letters.
Exit codes: 0 done, 1 failed, 2 typed wrong, 3 waiting for you, 4 Shoggoth isn't running."""


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON a program can read")
    common.add_argument("--port", type=int, default=argparse.SUPPRESS, help="the port Shoggoth is on (it is found by itself)")
    ap = argparse.ArgumentParser(prog="shoggoth", description="Use the running Shoggoth from a terminal.", parents=[common],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=USAGE_TEXT)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("help", parents=[common])
    sub.add_parser("status", parents=[common])
    s = sub.add_parser("start", parents=[common])
    s.add_argument("--no-window", action="store_true", help="run without a window, until `shoggoth quit`")
    sub.add_parser("quit", parents=[common])
    s = sub.add_parser("models", parents=[common])
    s.add_argument("action", nargs="?", choices=("list", "load", "unload"), default="list")
    s.add_argument("name", nargs="?")
    s.add_argument("--ctx", help="context size in tokens, or auto (load only)")
    sub.add_parser("endpoint", parents=[common])
    sub.add_parser("tasks", parents=[common])
    s = sub.add_parser("chat", parents=[common])
    s.add_argument("message", nargs="?", help="what to ask; - reads it from standard input")
    s.add_argument("--chat", help="an existing chat (id or its first letters)")
    s.add_argument("--folder", help="the folder a new chat works in")
    s.add_argument("--mode", choices=("ask", "edits", "auto", "plan"))
    s.add_argument("--model")
    s.add_argument("--wait", action="store_true", help="keep reading the chat's current reply")
    s.add_argument("--no-stream", action="store_true", help="print the reply once it is finished")
    s.add_argument("--timeout", type=int, default=3600, help="seconds to wait for the reply (default 3600)")
    s = sub.add_parser("job", parents=[common])
    js = s.add_subparsers(dest="action", required=True)
    st = js.add_parser("start", parents=[common])
    st.add_argument("goal", help="what it should get done; - reads it from standard input")
    st.add_argument("--folder")
    st.add_argument("--chat")
    st.add_argument("--check", help="a command that succeeds when it is done, or what done looks like in words")
    st.add_argument("--check-kind", choices=("command", "words"))
    st.add_argument("--rounds", type=int, default=10)
    st.add_argument("--time", help="the most time it may use: 2h, 90m, none (default 2h)")
    st.add_argument("--in-place", action="store_true", help="work in the folder itself, not a copy")
    st.add_argument("--review", action="store_true", help="wait for your OK after each round")
    st.add_argument("--allow", action="append", help="a command it may run without asking, such as \"python3 -m pytest\"; remembered for the folder (repeat for more)")
    st.add_argument("--model")
    st.add_argument("--title")
    for name in ("show", "pause", "resume", "fresh", "stop", "remove", "changes", "discard"):
        js.add_parser(name, parents=[common]).add_argument("id")
    w = js.add_parser("watch", parents=[common])
    w.add_argument("id")
    w.add_argument("--keep-going", action="store_true", help="keep watching when it waits for you")
    w.add_argument("--timeout", type=int, default=0, help="stop watching after this many seconds")
    n = js.add_parser("note", parents=[common])
    n.add_argument("id")
    n.add_argument("text")
    d = js.add_parser("diff", parents=[common])
    d.add_argument("id")
    d.add_argument("path")
    ap_ = js.add_parser("apply", parents=[common])
    ap_.add_argument("id")
    ap_.add_argument("--only", action="append", help="apply only this file (repeat for more)")
    sub.add_parser("pending", parents=[common])
    s = sub.add_parser("answer", parents=[common])
    s.add_argument("question")
    s.add_argument("answer", help="allow, session, always, deny (or yes/no, or the text it asked for)")
    return ap


def inside_agent():
    """Is this running in the shell of one of Shoggoth's own agents? It must not answer its own questions or start more work."""
    return any(os.environ.get(k) for k in ("SHOGGOTH_APPROVAL", "SHOGGOTH_INJECT", "SHOGGOTH_FOLDERS"))   # set for Pi by agent._env


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:
        return USAGE if e.code else OK
    a.json = getattr(a, "json", False)
    a.port = getattr(a, "port", None)
    out = Out(a.json)
    key = a.cmd if a.cmd not in ("job", "models") else (a.cmd, a.action)
    try:
        if a.cmd == "models" and a.action in ("load", "unload") and not a.name:
            raise Problem("Say which model: shoggoth models %s NAME" % a.action, USAGE)
        if (key in CHANGES or a.cmd in CHANGES) and inside_agent():
            raise Problem("This is running inside one of Shoggoth's own agents. From there the command line can look, but not "
                          "answer questions or start and change work. Ask the person instead.")
        if a.cmd == "help":
            return cmd_help(None, a, out)
        if a.cmd == "start":
            return cmd_start(a, out)
        cl = Client(a.port)
        return {"status": cmd_status, "quit": cmd_quit, "models": cmd_models, "endpoint": cmd_endpoint, "tasks": cmd_tasks,
                "chat": cmd_chat, "job": cmd_job, "pending": cmd_pending, "answer": cmd_answer}[a.cmd](cl, a, out)
    except Problem as e:
        if a.json:
            print(json.dumps({"ok": False, "error": str(e), "code": e.code, "running": e.code != NOT_RUNNING}), flush=True)
        else:
            print(str(e), file=sys.stderr, flush=True)
        return e.code
    except KeyboardInterrupt:
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
