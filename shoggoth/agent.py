"""Cowork: runs the Pi coding agent (https://pi.dev) against Shoggoth's own llama.cpp (or any engine) and relays it to the browser.

One `pi --mode rpc` child process per Cowork task, talking JSON lines over stdin/stdout. Shoggoth keeps each task's
event stream in memory so the page can reconnect, stores the task list in its data folder, and leaves the transcript
itself to Pi (which writes it to a session file we point at a per-task folder). Standard library only.

A task is either a chat (kind "chat": a conversation, optionally in folders) or a job (kind "job": a goal a chat
hands off to run in the background, in rounds, checked after each one). A job is a task of its own with its own Pi
process and transcript, parented to the chat that started it; a small orchestrator thread per job runs the rounds.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import engines
import folders as folderstore
import pipkgs
import piup
import projects
import searchindex
import enginebase
import router
import connections
import skills
import store
import uiauth
import util
import workcopy

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "pi", "shoggoth-gate.js")
SKILLS_EXT = os.path.join(HERE, "pi", "shoggoth-skills.js")
SEARCH_EXT = os.path.join(HERE, "pi", "shoggoth-search.js")
JOB_EXT = os.path.join(HERE, "pi", "shoggoth-job.js")
SKILLSMITH_EXT = os.path.join(HERE, "pi", "shoggoth-skillsmith.js")
MODES = ("ask", "edits", "auto", "plan")
FORWARD = {"prompt", "steer", "follow_up", "abort", "clear_queue", "get_state", "get_session_stats", "set_model",
           "set_thinking_level", "compact", "get_available_models", "get_commands", "new_session"}
IDLE_STOP = 20 * 60          # a quiet task's process is stopped after this long; reopening it resumes the transcript
JOB_PROMPT = ("This is a background job. Nobody is watching each step, so work on your own toward the goal and only stop to ask "
              "the user something when you are truly blocked. Work in rounds: in each one make the most useful progress you can, "
              "then stop and say in one short sentence what you changed.")
MAKE_SKILL_PROMPT = ("Look back over this conversation. If something here worked and will come up again, distil it into a skill: "
                     "the steps that worked, in order, short enough for a small model, with one example. Call save_skill with a "
                     "short name, a description saying when to use it, and the numbered steps as the body. If nothing here is "
                     "worth keeping, say so in one sentence and save nothing.")
JOB_ACTIVE = ("queued", "working", "paused")
DEFAULT_ROUNDS = 10
CHECK_IN = ("stuck", "round", "never")      # when a job stops to ask: only when stuck, after every round, or never
DEFAULT_SECONDS = 2 * 3600

DEFAULT_CTX = 131072         # 128k: the chat context window unless the person picks another in the chat bar
_lock = threading.RLock()
_load_lock = threading.Lock()   # one model load at a time; a second request waits, then finds it already loaded
_loading = {"model": None, "ctx": 0, "since": 0}      # the load in progress, for the chat bar
_sessions = {}               # id -> Session (running processes only)
_start_locks = {}            # id -> Lock, so starting one task never blocks reading the list
_ui_port = {"v": 13306}
_ctl = {}                    # job id -> Ctl for jobs whose orchestrator thread is alive
_owner = {}                  # folder path -> job id of the live (not copy) job working there
_down = {"on": False}        # Shoggoth is shutting down: jobs keep their state so the next start can offer to continue them
_changed = threading.Condition()
_ver = {"n": 0}


def set_ui_port(port):
    _ui_port["v"] = int(port)


def touch():
    """Something the sidebar shows has changed; wakes everyone waiting on the live stream."""
    with _changed:
        _ver["n"] += 1
        _changed.notify_all()


def wait_change(since, timeout=15):
    with _changed:
        if _ver["n"] == since:
            _changed.wait(timeout)
        return _ver["n"]


# ---------------------------------------------------------------- finding Pi
def find_pi():
    """Returns ([command...], where) for the Pi we run: the one in the AppImage, SHOGGOTH_PI, or `pi` on the PATH."""
    if os.environ.get("SHOGGOTH_PI"):
        return [os.environ["SHOGGOTH_PI"]], "SHOGGOTH_PI"
    cmd, source = piup.command()                 # the bundled Pi or one Shoggoth downloaded, whichever is chosen
    if cmd:
        return cmd, source
    found = shutil.which("pi")
    return ([found], "PATH") if found else (None, "")


def version():
    cmd, _ = find_pi()
    if not cmd:
        return ""
    try:
        r = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=20, env=_env())
        return (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


# ---------------------------------------------------------------- Pi's own configuration (rewritten every start)
def agent_dir():
    return os.path.join(store.data_dir(), "cowork", "agent")


def chat_models():
    """Every model a chat can use, from every engine, in one list (see router.chat_models)."""
    return router.chat_models()


def loaded_state(model):
    """(in memory?, its context window in tokens or 0 when the engine doesn't say)."""
    return router.loaded(model)


def model_max_ctx(model):
    """The longest context the model was trained for, when the engine knows it (0 when it doesn't)."""
    return router.max_ctx(model)


def chat_ctx_setting():
    """The chat context setting as the person chose it: "auto" (each model gets the most that fits, see library.pick_context) or a number."""
    v = (store.load().get("chat") or {}).get("ctx")
    if v in (None, "", "auto"):
        return "auto"
    try:
        return max(2048, int(v))
    except (TypeError, ValueError):
        return "auto"


def chat_ctx():
    """The person's chosen context window for chats in tokens; DEFAULT_CTX when it is automatic (want_ctx then asks the library)."""
    v = chat_ctx_setting()
    return DEFAULT_CTX if v == "auto" else v


def _auto_ctx(model):
    """The window the library picked for this model (the most that fits here), or 0 when it isn't in the library."""
    def table():
        import library
        out = {}
        for e in library.catalog():
            if e.get("ctx"):
                for name in [e.get("ref")] + list((e.get("ids") or {}).values()):
                    if name:
                        out.setdefault(name, int(e["ctx"]))
        return out
    try:
        return util.cached("auto-ctx", 15, table).get(model, 0)
    except Exception:  # noqa: BLE001 - a library problem falls back to the default window
        return 0


def want_ctx(model):
    """What a load of `model` asks for: the chat setting (or, when it is automatic, the library's pick), never more than the model can do."""
    if router.fixed_ctx(model):
        return model_max_ctx(model)         # some engines decide the window when they start
    n, top = chat_ctx(), model_max_ctx(model)
    if chat_ctx_setting() == "auto":
        n = _auto_ctx(model) or n
    # "128k" models are listed as 128000; only a model with clearly less room than asked for is held back
    return top if top and top * 1.05 < n else n


def model_ctx(model):
    """The context window this model has (loaded) or is about to get (not loaded yet), in tokens."""
    isl, ctx = loaded_state(model)
    return ctx if isl and ctx else want_ctx(model)


def model_state():
    """What the chat bar shows: the model in memory, how much context it has, and what Shoggoth is loading right now.

    `auto_ctx` is what a load would ask for while the setting is "auto", so the chat bar can say "Auto (32k)" instead of only "auto"."""
    name, ctx = None, 0
    live = [m for m in router.chat_models() if m["live"]]           # the engines' own lists (llama.cpp: router GET /models, status loaded)
    if live:
        name, ctx = live[0]["id"], live[0]["ctx"]
    with _lock:
        loading = dict(_loading) if _loading["model"] else None
    auto = 0
    if chat_ctx_setting() == "auto":
        for m in router.chat_models():                            # the loaded one first, else the first model a chat could pick
            auto = _auto_ctx(m["id"]) or 0
            if auto and (m["live"] or not live):
                break
    return {"loaded": name, "ctx": ctx, "chat_ctx": chat_ctx_setting(), "auto_ctx": auto, "loading": loading, "default_ctx": DEFAULT_CTX,
            "step": router.state()["step"]}


def _busy_with(model):
    return [s for s in list(_sessions.values()) if s.running and s.task.get("model") == model]


def _engine_busy(pid):
    """Is any chat answering through engine `pid`? The router asks before it stops an engine to make room."""
    for s in list(_sessions.values()):
        if s.running:
            p, _ = router.resolve(s.task.get("model", ""))
            if p is not None and p.id == pid:
                return True
    return False


router.busy_checks.append(_engine_busy)


def load_model(model, ctx=None, force=False):
    """Put `model` in memory with a context window of `ctx` (the chat setting when not given). Waits until it is ready.
    Returns (ok, message, ctx). A model that is already loaded at that size is left alone; at another size it is reloaded."""
    if not model:
        return False, "Choose a model first.", 0
    with _load_lock:
        ctx = int(ctx) if ctx and ctx != "auto" else want_ctx(model)
        isl, cur = loaded_state(model)
        if isl and (cur == ctx or router.fixed_ctx(model)) and not force:
            return True, "", cur or ctx
        if isl and _busy_with(model):
            return False, "It is answering right now. Wait for it to finish, or stop it, then try again.", cur
        with _lock:
            _loading.update(model=model, ctx=ctx, since=time.time())
        touch()
        try:
            ep = router.activate(model, opts={"ctx": ctx, "exact": True, "force": force})
        except enginebase.EngineError as e:
            return False, str(e), cur
        finally:
            with _lock:
                _loading.update(model=None, ctx=0, since=0)
            touch()
        return True, "", (ep.get("ctx") or ctx) if router.fixed_ctx(model) else ctx


def unload_model(model):
    """Free the model's memory. Returns (ok, message)."""
    if _busy_with(model):
        return False, "It is answering right now. Wait for it to finish, or stop it, then try again."
    ok, msg = router.deactivate(model or None)
    touch()
    return ok, msg


def set_chat_ctx(tokens):
    """Remember the context window chats ask for ("auto" or a number of tokens), and let idle chats pick it up on their next message."""
    tokens = "auto" if tokens in (None, "", "auto") else max(2048, min(int(tokens), 1048576))
    if tokens != chat_ctx_setting():
        s = store.load()
        s["chat"] = dict(s.get("chat") or {}, ctx=tokens, ctx_set=True)
        store.save(s)
        restart_idle()           # Pi is told each model's window when it starts
    return tokens


def ensure_loaded(model, s=None):
    """Before a prompt goes to `model`: have it running at the chat context size, starting its engine (and freeing memory) if needed.
    The page is told, so it can say "Loading the model" instead of sitting silent. Raises ValueError when it can't be done."""
    if not model:
        return
    try:
        router.held()                      # a tune has the graphics cards, even for a model that is loaded
    except enginebase.EngineError as e:
        raise ValueError(str(e))
    want = want_ctx(model)
    isl, cur = loaded_state(model)
    if isl and (not cur or cur >= want or router.fixed_ctx(model)):
        return
    if s:
        s.push({"type": "shoggoth_loading", "model": model, "ctx": want})

    def step(text):
        if s:
            s.push({"type": "shoggoth_loading_step", "model": model, "text": text})
    with _load_lock:
        with _lock:
            _loading.update(model=model, ctx=want, since=time.time())
        touch()
        try:
            ep = router.activate(model, progress=step, opts={"ctx": want})
        except enginebase.EngineError as e:
            raise ValueError(str(e))
        finally:
            with _lock:
                _loading.update(model=None, ctx=0, since=0)
    touch()
    if s:
        s.push({"type": "shoggoth_loaded", "model": model, "ctx": (ep.get("ctx") or want) if router.fixed_ctx(model) else want})


def _pi_model(m, window):
    # A model that thinks aloud can spend thousands of tokens before it answers, so the answer limit is generous:
    # a quarter of the window, up to 32k. The old fixed 16k cut a long think off mid-answer.
    return {"id": m["id"], "name": m["id"], "reasoning": m["reasoning"], "input": ["text", "image"] if m["vision"] else ["text"],
            "contextWindow": window, "maxTokens": max(4096, min(32768, window // 4))}


def model_api(m):
    """The API format Pi should use for one model: the model's own `api` when the list carries one, else the `formats` rules of the hosted
    service it comes from (engines.d), else OpenAI chat completions."""
    if m.get("api") in engines.APIS:
        return m["api"]
    entry = connections.get(m.get("engine") or "") or {}
    return engines.api_for(entry.get("engine") or "", m.get("pi_model") or m.get("id"))


def _provider_map(models, default, ctx=0):
    """The `providers` part of Pi's models.json (Pi's word): one Pi provider per engine (or connection), each with its models."""
    providers, groups = {}, {}
    for m in models:
        groups.setdefault(m["pi_provider"], []).append(m)
    for name, ms in groups.items():
        first = ms[0]
        if first.get("pi_url"):                                  # an engine with its own server per model: talk to it directly
            url, key = first["pi_url"], first.get("pi_key") or name
        else:
            ep = router.get(first["engine"]).pi_endpoint(_ui_port["v"]) or {}
            url, key = ep.get("base_url", ""), ep.get("key", name)
        entries = []
        for m in ms:
            window = m["ctx"] if router.fixed_ctx(m["id"]) else (ctx if (ctx and m["id"] == default) else min(m["ctx"] or DEFAULT_CTX, DEFAULT_CTX))
            e = _pi_model(dict(m, id=m["pi_model"]), window)
            api = model_api(m)
            e["api"] = api                                       # per model: one service can speak three formats
            if api != "openai-completions":
                e["baseUrl"] = engines.pi_base_url(api, url)
            entries.append(e)
        providers[name] = {"baseUrl": url, "api": "openai-completions", "apiKey": key,
                           "compat": {"supportsDeveloperRole": False, "supportsUsageInStreaming": True},
                           "models": entries}
        if any(e["api"] == "anthropic-messages" for e in entries):
            providers[name]["authHeader"] = True                 # services that front Claude may want the key as a Bearer token as well as x-api-key
    return providers


def write_config(models, default, ctx=0):
    d = agent_dir()
    os.makedirs(d, exist_ok=True)
    providers = _provider_map(models, default, ctx)
    _write(os.path.join(d, "models.json"), {"providers": providers})
    chosen = router.info(default) or {}
    settings = {"defaultProvider": chosen.get("pi_provider", "llamacpp"), "defaultProjectTrust": "never", "quietStartup": True,
                "enableInstallTelemetry": False, "autoCompaction": True,
                # Pi's resizer needs photon-node, which the AppImage doesn't ship, and fails every picture without it; the chat box already shrinks them
                "images": {"autoResize": False}}
    if default:
        settings["defaultModel"] = chosen.get("pi_model", default)
    if pi_packages():
        settings["packages"] = pi_packages()
    _write(os.path.join(d, "settings.json"), settings)


def sync_models():
    """Rewrite Pi's models.json from the engines' current lists, keeping the chosen default. A removed source's models go at once."""
    path = os.path.join(agent_dir(), "models.json")
    if not os.path.isfile(path):
        return
    default = ""
    try:
        with open(os.path.join(agent_dir(), "settings.json")) as f:
            default = str((json.load(f) or {}).get("defaultModel") or "")
    except (OSError, ValueError):
        pass
    models = chat_models()
    chosen = next((m["id"] for m in models if str(m.get("pi_model") or m["id"]) == default), default)
    _write(path, {"providers": _provider_map(models, chosen, 0)})


def pi_packages():
    """The unpacked folders of the Pi packages that are switched on. A package is on once installed, until the person switches it off. Pi loads a folder
    path as a local package as is; its skills are not loaded from here (--no-skills), skills.live_dir() hands them over instead."""
    return [p["dir"] for p in pipkgs.active()]


def _sync_packages():
    """Make settings.json's `packages` match what is switched on right now, so installing or removing a package applies to the
    next task that starts without waiting for the next write_config."""
    path = os.path.join(agent_dir(), "settings.json")
    try:
        with open(path) as f:
            cur = json.load(f)
    except (OSError, ValueError):
        return
    want = pi_packages()
    if (cur.get("packages") or []) == want:
        return
    if want:
        cur["packages"] = want
    else:
        cur.pop("packages", None)
    _write(path, cur)


def _write(path, obj):
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:      # it can hold the key to Shoggoth's own address
        json.dump(obj, f, indent=2)
    os.replace(tmp, path)


def search_enabled():
    return bool((store.load().get("search") or {}).get("enabled", True))


def search_config():
    return dict(store.load().get("search") or {})


def search_public():
    """What the page may see: the on/off switch and the email, never a key (search needs none)."""
    c = search_config()
    return {"enabled": bool(c.get("enabled", True)), "email": str(c.get("email") or ""), "ask": bool(c.get("ask", True))}


def set_search(enabled=None, email=None, ask=None):
    """Change the web search settings. The email is optional: OpenAlex gives searches sent with one their own daily allowance."""
    s = store.load()
    c = dict(s.get("search") or {})
    was = (bool(c.get("enabled", True)), bool(c.get("ask", True)))
    if ask is not None:
        c["ask"] = bool(ask)
    if enabled is not None:
        c["enabled"] = bool(enabled)
    if email is not None:
        addr = str(email).strip()[:200]
        if addr and "@" not in addr:
            raise ValueError("That doesn't look like an email address. Type one like name@example.com, or leave the field empty.")
        c["email"] = addr
    s["search"] = c
    store.save(s)
    if was != (bool(c.get("enabled", True)), bool(c.get("ask", True))):
        restart_idle()       # Pi learns whether it has the tool, and whether to ask first, when it starts


def _env(mode="ask", inject=(), extra_folders=(), allow=(), jobs=False, own_skills="", task_id="", model=""):
    e = dict(os.environ)
    for k in ("SHOGGOTH_OWN_SKILLS", "SHOGGOTH_TASK_ID", "SHOGGOTH_MODEL"):
        e.pop(k, None)                     # never inherited: save_skill is offered only where Shoggoth says so
    e.pop("SHOGGOTH_TOKEN", None)          # the master secret, if it was set in our own environment: the agent's shell must not see it
    e.update(PI_CODING_AGENT_DIR=agent_dir(), PI_OFFLINE="1", PI_TELEMETRY="0", PI_SKIP_VERSION_CHECK="1",
             SHOGGOTH_APPROVAL=mode, SHOGGOTH_INJECT=json.dumps(list(inject)), NO_COLOR="1",
             SHOGGOTH_FOLDERS=json.dumps(list(extra_folders)), SHOGGOTH_ALLOW=json.dumps(list(allow)),
             SHOGGOTH_SEARCH="1" if search_enabled() else "0", SHOGGOTH_SEARCH_ASK="0" if (store.load().get("search") or {}).get("ask") is False else "1", SHOGGOTH_SEARCH_URL="http://127.0.0.1:%d/ui/search" % _ui_port["v"],
             SHOGGOTH_READ_URL="http://127.0.0.1:%d/ui/read" % _ui_port["v"],
             SHOGGOTH_LIGHTPANDA_URL="http://127.0.0.1:%d/ui/lightpanda" % _ui_port["v"],
             SHOGGOTH_SEARCH_KEY=uiauth.search_token(), SHOGGOTH_JOBS="1" if jobs else "0",
             LIGHTPANDA_DISABLE_TELEMETRY="true", LIGHTPANDA_DISABLE_CORE_DUMP="1")   # a lightpanda the agent runs itself reports nothing
    if own_skills:                         # the folder save_skill writes to; without it the tool does not exist
        e.update(SHOGGOTH_OWN_SKILLS=own_skills, SHOGGOTH_TASK_ID=task_id, SHOGGOTH_MODEL=model)
    return e


# ---------------------------------------------------------------- the task list
def _index_path():
    return os.path.join(store.data_dir(), "cowork", "tasks.json")


def _load_index():
    try:
        with open(_index_path()) as f:
            return json.load(f).get("tasks", [])
    except (OSError, ValueError):
        return []


def _save_index(tasks):
    os.makedirs(os.path.dirname(_index_path()), exist_ok=True)
    _write(_index_path(), {"tasks": tasks})


def _update_meta(sid, **kw):
    with _lock:
        tasks = _load_index()
        for t in tasks:
            if t["id"] == sid:
                t.update(kw)
        _save_index(tasks)
    touch()


def _update_job(sid, **kw):
    with _lock:
        tasks = _load_index()
        for t in tasks:
            if t["id"] == sid and t.get("job"):
                t["job"].update(kw)
                t["updated"] = time.time()
        _save_index(tasks)
    touch()


def get_task(sid):
    for t in _load_index():
        if t["id"] == sid:
            return t
    return None


def _is_job(t):
    return bool(t) and t.get("kind") == "job"


def _spent(j):
    """Seconds a job has actually been working (not counting time paused or stopped)."""
    s = j.get("spent_before", 0)
    if j.get("resumed_at"):
        s += time.time() - j["resumed_at"]
    return s


def _doing(sid):
    s = _sessions.get(sid)
    return s.doing if s and s.alive() else ""


def _job_summary(t, parent_seen=0):
    j = t["job"]
    s = _sessions.get(t["id"])
    need = (len(s.pending) if s else 0) + (1 if j.get("wait_reason") in ("review", "stuck") and j["state"] == "paused" else 0)
    results = j.get("results", [])
    series = [r.get("metric") for r in results]
    doing = ""
    if j["state"] == "queued":
        doing = "Waiting in line for the model"
    elif j["state"] == "paused":
        doing = {"review": "Waiting for you to continue", "stuck": "Stuck, waiting for you"}.get(j.get("wait_reason"), "Paused")
    elif j["state"] == "working":
        doing = ("Waiting for you" if need else (s.doing if s and s.alive() and s.doing else "Thinking…"))
    return {"id": t["id"], "title": t["title"], "goal": j["goal"], "state": j["state"], "round": j.get("round", 0),
            "rounds_max": j.get("rounds_max", DEFAULT_ROUNDS), "seconds_max": j.get("seconds_max", 0), "spent": _spent(j),
            "series": series, "check": j.get("check", ""), "check_kind": j.get("check_kind", "words"), "copy": bool(j.get("copy")), "watched": bool(j.get("watched")),
            "copy_state": j.get("copy_state", ""), "doing": doing, "need": need, "started": j.get("started", 0),
            "finished": j.get("finished", 0), "stop_reason": j.get("stop_reason", ""), "after_msgs": j.get("after_msgs", 0),
            "unseen": bool(j.get("finished") and j["finished"] > parent_seen), "review": bool(j.get("review")),
            "wait_reason": j.get("wait_reason", ""), "stuck_msg": j.get("stuck_msg", "") if j.get("wait_reason") == "stuck" else "",
            "fresh_count": j.get("fresh_count", 0), "updated": t.get("updated", 0), "last_note": j.get("last_note", ""),
            "check_in": j.get("check_in") or ("round" if j.get("review") else "stuck"), "source": j.get("source") or ("chat" if t.get("parent") else "jobs"),
            "project": t.get("project", ""),
            "parent": t.get("parent", ""), "origin": j.get("origin", ""), "model": t.get("model", ""), "line_at": j.get("line_at") or j.get("created", 0),
            "created": j.get("created") or t.get("created", 0)}


def all_jobs():
    """Every job, newest first, for the Jobs page: the ones a chat started and the ones started on their own."""
    with _lock:
        tasks = _load_index()
    chats = {t["id"]: t for t in tasks if not _is_job(t)}
    out = []
    for t in tasks:
        if _is_job(t):
            p = chats.get(t.get("parent"))
            row = _job_summary(t, (p or {}).get("seen", 0) if p else t.get("seen", 0))
            row["parent_title"] = p["title"] if p else ""
            out.append(row)
    line = sorted((j for j in out if j["state"] == "queued"), key=lambda j: j["line_at"])
    for i, j in enumerate(line):
        j["line"] = i + 1
    return sorted(out, key=lambda j: j["created"], reverse=True)


def list_tasks():
    """The chats for the sidebar, each with its jobs nested inside, and a state the list shows as a glyph."""
    with _lock:
        tasks = _load_index()
    kids = {}
    for t in tasks:
        if _is_job(t):
            kids.setdefault(t.get("parent"), []).append(t)
    out = []
    for t in tasks:
        if _is_job(t):
            continue
        s = _sessions.get(t["id"])
        seen = t.get("seen", 0)
        jobs = [_job_summary(k, seen) for k in sorted(kids.get(t["id"], []), key=lambda k: k["job"].get("started") or k.get("created", 0))]
        row = dict(t)
        row["live"] = bool(s and s.alive())
        row["running"] = bool(s and s.running)
        own_need = len(s.pending) if s else 0
        row["waiting"] = bool(own_need)
        row["jobs"] = jobs
        need = own_need + sum(j["need"] for j in jobs)
        working = row["running"] or any(j["state"] in ("queued", "working") and not j["need"] for j in jobs)
        if need:
            state = "need"
        elif working:
            state = "work"
        elif any(j["state"] == "paused" for j in jobs):
            state = "paused"
        elif any(j["state"] == "interrupted" for j in jobs):
            state = "interrupted"
        elif any(j["unseen"] and j["state"] == "done" for j in jobs):
            state = "done"
        elif any(j["unseen"] and j["state"] in ("stopped", "failed") for j in jobs):
            state = "stopped"
        else:
            state = ""
        row["state"] = state
        row["need"] = need
        live_jobs = [j for j in jobs if j["state"] == "working"]
        if state == "work" and live_jobs:
            j = live_jobs[0]
            row["doing"] = ("Round %d · %s" % (max(j["round"], 1) if j["state"] == "working" else j["round"], _lower(j["doing"]))) if j["doing"] else "Round %d" % max(j["round"], 1)
        elif state == "need":
            nj = [j for j in jobs if j["need"]]
            row["doing"] = ("Wants your answer · " + nj[0]["title"]) if nj and not own_need else "Wants your answer"
        elif state == "paused":
            row["doing"] = "Paused · " + [j for j in jobs if j["state"] == "paused"][0]["title"]
        elif row["running"]:
            row["doing"] = s.doing or "Working…"
        else:
            row["doing"] = ""
        row["sort"] = max([t.get("updated", 0)] + [j["updated"] for j in jobs])
        out.append(row)
    return sorted(out, key=lambda t: t["sort"], reverse=True)


def _lower(s):
    return s[:1].lower() + s[1:] if s else s


def state():
    cmd, where = find_pi()
    return {"pi": {"found": bool(cmd), "where": where, "version": piup.summary()["active"] and piup.summary()["active"]["version"]},
            "tasks": list_tasks(), "jobs": all_jobs(), "projects": projects.summary(_load_index()), "offers": projects.offers(_load_index()),
            "modes": list(MODES), "folders": folderstore.recent(8), "busy": busy(), "search": search_public(), "home": home_dir()}


def _clean_folders(extra, cwd):
    out, seen = [], {os.path.realpath(cwd)} if cwd else set()
    for f in extra or []:
        if not isinstance(f, dict):
            continue
        p = os.path.realpath(os.path.expanduser(str(f.get("path", ""))))
        if not p or p in seen:
            continue
        if not os.path.isdir(p):
            raise ValueError("The folder %s doesn't exist." % p)
        seen.add(p)
        out.append({"path": p, "access": "read" if f.get("access") == "read" else "write"})
    return out


def home_dir():
    return os.path.realpath(os.path.expanduser("~"))


def create(cwd, mode=None, model="", extra_folders=None, project=""):
    """Every chat is a working session with the full toolset (read, edit, run commands) in a folder. Without a folder
    it works in the person's home folder, which the page says plainly, and which starts on "Ask first".
    In a project, it starts in the project's folder when none is given."""
    sid = uuid.uuid4().hex[:12]
    proj = projects.get(project) if project else None
    if project and not proj:
        raise ValueError("No such project.")
    if proj and proj.get("folder") and not str(cwd or "").strip():
        cwd = proj["folder"]
    home = not str(cwd or "").strip()
    cwd = home_dir() if home else os.path.realpath(os.path.expanduser(str(cwd)))
    if not os.path.isdir(cwd):
        raise ValueError("That folder doesn't exist.")
    if mode not in MODES:
        mode = "ask" if home else (folderstore.get(cwd)["mode"] or "ask")
    task = {"id": sid, "kind": "chat", "title": "New chat", "cwd": cwd, "chat": False, "home": home, "mode": mode, "model": model,
            "folders": _clean_folders(extra_folders, cwd), "created": time.time(), "updated": time.time(),
            "seen": time.time(), "project": project or ""}
    if not home:
        folderstore.touch(cwd)
    with _lock:
        _save_index(_load_index() + [task])
    touch()
    return task


def delete(sid):
    if not re.fullmatch(r"[0-9a-f]{12}", str(sid)):           # ids are made here; anything else is not one of ours (and is never a path)
        return
    t = get_task(sid)
    stop(sid)
    ids = {sid}
    if t and not _is_job(t):
        ids |= {k["id"] for k in _load_index() if _is_job(k) and k.get("parent") == sid}
    for jid in ids:
        c = _ctl.get(jid)
        if c:
            c.stop = True
            c.cont.set()
        stop(jid)
        shutil.rmtree(os.path.join(store.data_dir(), "cowork", "sessions", jid), ignore_errors=True)
        shutil.rmtree(_copy_root(jid), ignore_errors=True)
        shutil.rmtree(os.path.join(store.data_dir(), "cowork", "jobs", jid), ignore_errors=True)
    with _lock:
        _save_index([k for k in _load_index() if k["id"] not in ids])
    for x in ids:                                             # out of search now, not at the next refresh
        try:
            searchindex.forget(x)
        except Exception:                                     # noqa: BLE001 - a broken index must never stop a delete
            pass
    touch()


def set_folder(sid, cwd):
    """Give a chat a folder to work in (or move a task to another one). Takes effect on the next start."""
    t = get_task(sid)
    if _is_job(t):
        raise ValueError("A job's folder can't be changed.")
    cwd = os.path.realpath(os.path.expanduser(str(cwd or "")))
    if not os.path.isdir(cwd):
        raise ValueError("That folder doesn't exist.")
    s = _sessions.get(sid)
    if s and s.running:
        raise ValueError("Wait for it to finish its current answer first.")
    stop(sid)
    home = cwd == home_dir()
    if not home:
        folderstore.touch(cwd)
    extra = [f for f in (t or {}).get("folders", []) if f["path"] != cwd]
    _update_meta(sid, cwd=cwd, chat=False, home=home, folders=extra)


def set_folders(sid, extra):
    """Replace the extra folders (beyond the working folder) a chat can see, each Look only or Can change."""
    t = get_task(sid)
    if not t or _is_job(t):
        raise ValueError("no such chat")
    s = _sessions.get(sid)
    if s and s.running:
        raise ValueError("Wait for it to finish its current answer first.")
    clean = _clean_folders(extra, t["cwd"])
    stop(sid)
    for f in clean:
        folderstore.touch(f["path"])
    _update_meta(sid, folders=clean)


def seen(sid):
    """The person has looked at this chat: finished jobs under it stop showing as new."""
    _update_meta(sid, seen=time.time())


# ---------------------------------------------------------------- one running agent
KINDS = ("think", "write", "cmd", "wait")


class Session:
    def __init__(self, task):
        self.task = task
        self.id = task["id"]
        self.cond = threading.Condition()
        self.events = []            # [(seq, record)]
        self.seq = 0
        self.running = False
        self.pending = {}           # extension_ui_request id -> record, until answered
        self.loading = False        # its model is being brought up: an engine change must not stop the chat under it
        self.last = time.time()
        self.watchers = 0
        self.proc = None
        self.cmd_id = 0
        self.snapshot_id = None
        self.settled_seq = 0
        self.settled_n = 0
        self.ready = threading.Event()
        self.ready_rec = None
        self.doing = ""
        self.last_text = ""
        self.msg_count = 0
        self.tl = []                # [[start, end, kind]] what the agent has been doing, for the ribbon
        self._seg = None
        if _is_job(task):
            self.tl = _load_tl(task["id"])

    # -- the activity ribbon
    def mark(self, kind):
        now = time.time()
        if self._seg and self._seg[1] == kind:
            return
        if self._seg:
            t0, k = self._seg
            if self.tl and self.tl[-1][2] == k and t0 - self.tl[-1][1] < 2:
                self.tl[-1][1] = now
            else:
                self.tl.append([t0, now, k])
            self._seg = None
        if kind:
            self._seg = (now, kind)
        if len(self.tl) > 800:
            self.tl = self.tl[-600:]

    def timeline(self):
        out = [list(x) for x in self.tl]
        if self._seg:
            out.append([self._seg[0], time.time(), self._seg[1]])
        return out

    def save_tl(self):
        if _is_job(self.task):
            _save_tl(self.id, self.timeline() if not self._seg else self.tl)

    # -- process
    def start(self):
        cmd, _ = find_pi()
        if not cmd:
            raise RuntimeError("Pi isn't installed.")
        t = self.task
        sdir = os.path.join(store.data_dir(), "cowork", "sessions", self.id)
        os.makedirs(sdir, exist_ok=True)
        args = cmd + ["--mode", "rpc", "--session-dir", sdir, "--no-approve", "-e", GATE, "-e", SKILLS_EXT, "-e", SEARCH_EXT, "-e", JOB_EXT, "-e", SKILLSMITH_EXT]
        # Every chat is a co-work session with Pi's full toolset; one without a project folder works in the home folder.
        live, _ = skills.live_dir()
        inject = skills.bootstrap()
        args += ["--no-skills", "--skill", live]
        if any(f.endswith(".jsonl") for f in os.listdir(sdir)):
            args.append("--continue")
        note = _folders_note(t)
        if _is_job(t):
            note = (JOB_PROMPT + " " + note).strip()
        proj = projects.get(t.get("project"))
        if proj and proj.get("instructions", "").strip():
            note = (note + "\n\nThis chat is part of the project \"%s\". The person's standing instructions for it:\n%s" % (
                proj["name"], proj["instructions"].strip())).strip()
        if note:
            args += ["--append-system-prompt", note]
        if t.get("model"):
            chosen = router.info(t["model"]) or {}
            args += ["--provider", chosen.get("pi_provider", "llamacpp"), "--model", chosen.get("pi_model", router.canon(t["model"]))]
        extra = [f for f in t.get("folders", [])]
        _sync_packages()
        # A background job has nobody to ask, so it cannot propose skills (without SHOGGOTH_OWN_SKILLS the tool is not offered).
        own = "" if _is_job(t) else skills.own_skills_dir()
        allow = list(folderstore.get(_origin(t))["allow"]) + list((t.get("job") or {}).get("allow", []))
        self.proc = subprocess.Popen(args, cwd=t["cwd"], env=_env(t.get("mode", "ask"), inject, extra, allow, jobs=not _is_job(t),
                                                  own_skills=own, task_id=self.id, model=t.get("model", "")),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        self.send({"type": "get_messages"}, snapshot=True)
        self.send({"type": "get_state"})

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def send(self, cmd, snapshot=False):
        self.cmd_id += 1
        cmd = dict(cmd)
        cmd.setdefault("id", "z%d" % self.cmd_id)
        if snapshot:
            self.snapshot_id = cmd["id"]
        try:
            self.proc.stdin.write((json.dumps(cmd) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.push({"type": "shoggoth_error", "message": "The agent stopped. Send a message to start it again."})
        return cmd["id"]

    def stop(self):
        if self.alive():
            try:
                self.proc.stdin.close()
                self.proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
        self.running = False
        self.mark(None)
        self.save_tl()

    # -- events
    def push(self, rec):
        with self.cond:
            self.seq += 1
            self.events.append((self.seq, rec))
            self.cond.notify_all()
            seq = self.seq
        if rec.get("type") in ("agent_start", "agent_settled", "extension_ui_request", "shoggoth_answered", "shoggoth_exit", "shoggoth_error",
                               "tool_execution_start", "tool_execution_end", "shoggoth_ready", "queue_update"):
            touch()
        return seq

    def _read(self):
        for raw in self.proc.stdout:
            line = raw.rstrip(b"\r\n")
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            self._handle(rec)
        self.running = False
        self.mark(None)
        self.save_tl()
        self.push({"type": "shoggoth_exit", "code": self.proc.poll()})

    def _read_err(self):
        tail = []
        for raw in self.proc.stderr:
            tail = (tail + [raw.decode("utf8", "replace").rstrip()])[-12:]
        if tail and self.proc.poll():
            self.err = "\n".join(tail)
            self.push({"type": "shoggoth_error", "message": self.err})

    def _handle(self, rec):
        t = rec.get("type")
        self.last = time.time()
        if t == "response" and rec.get("id") == self.snapshot_id:
            self.snapshot_id = None
            if rec.get("success"):
                msgs = (rec.get("data") or {}).get("messages", [])
                self.msg_count = len(msgs)
                self._compact({"type": "shoggoth_history", "messages": msgs})
            self.ready.set()
            return
        if t == "agent_start":
            self.running = True
            self.mark("think")
        elif t == "agent_settled":
            self.running = False
            self.doing = ""
            self.mark(None)
            self.save_tl()
            self.settled_n += 1
            if not _is_job(self.task):
                _update_meta(self.id, updated=time.time())
            self.settled_seq = self.push(rec)
            self.send({"type": "get_messages"}, snapshot=True)
            return
        elif t == "message_update":
            e = rec.get("assistantMessageEvent") or {}
            rec = _slim(rec)
            k = e.get("type", "")
            if k.startswith("thinking"):
                if self._seg is None or self._seg[1] != "think":
                    self.doing = "Thinking…"
                    self.mark("think")
                    touch()
            elif k.startswith("text"):
                if self._seg is None or self._seg[1] != "write":
                    self.doing = "Writing a reply…"
                    self.mark("write")
                    touch()
        elif t == "message_end":
            msg = rec.get("message") or {}
            self.msg_count += 1
            if msg.get("role") == "assistant":
                text = "\n".join(c.get("text", "") for c in (msg.get("content") or []) if c.get("type") == "text").strip()
                if text:
                    self.last_text = text
        elif t == "tool_execution_start":
            self.doing = _phrase(rec.get("toolName"), rec.get("args"))
            self.mark("write" if rec.get("toolName") in ("edit", "write") else "cmd")
        elif t == "tool_execution_end":
            self.doing = "Thinking…"
            self.mark("think")
            res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
            det = res.get("details") if isinstance(res.get("details"), dict) else {}
            if rec.get("toolName") == "save_skill" and not rec.get("isError") and det.get("saved") is True:
                # Pi's message only says it happened; skills.saved() checks the folder on disk before doing anything
                threading.Thread(target=skills.saved, args=(str(det.get("name") or ""),), daemon=True).start()
        elif t == "extension_ui_request":
            if rec.get("method") in ("select", "confirm", "input", "editor"):
                self.pending[rec["id"]] = rec
                self.doing = "Waiting for you"
                self.mark("wait")
        elif t == "session_info_changed" and rec.get("name") and not _is_job(self.task):
            _update_meta(self.id, title=str(rec["name"])[:120])
        self.push(rec)

    def _compact(self, snap):
        """Replace everything up to now with one history record, so a reconnecting page replays a short log."""
        with self.cond:
            keep = [(self.settled_seq, self.ready_rec)] if self.ready_rec else []
            self.events = [(self.settled_seq, snap)] + keep + [e for e in self.events if e[0] > self.settled_seq]
            self.cond.notify_all()

    def answer(self, rec):
        self.pending.pop(rec.get("id"), None)
        self.proc.stdin.write((json.dumps(rec) + "\n").encode())
        self.proc.stdin.flush()
        self.doing = "Thinking…"
        self.mark("think")
        self.push({"type": "shoggoth_answered", "id": rec.get("id")})

    def since(self, cursor, wait=15):
        with self.cond:
            if not [e for e in self.events if e[0] > cursor]:
                self.cond.wait(wait)
            return [e for e in self.events if e[0] > cursor]


def _slim(rec):
    """Pi attaches the whole message so far to every streamed word. Over a long think that is hundreds of megabytes
    for the page to download and parse, so only the new word goes on (and the tool's name when its call starts)."""
    e = rec.get("assistantMessageEvent")
    if not isinstance(e, dict):
        return rec
    e = dict(e)
    part = e.pop("partial", None)
    if e.get("type") == "toolcall_start":
        try:
            e["name"] = part["content"][e["contentIndex"]]["name"]
        except (KeyError, IndexError, TypeError):
            pass
    out = {k: v for k, v in rec.items() if k != "message"}
    out["assistantMessageEvent"] = e
    return out


def _phrase(tool, args):
    a = args or {}
    name = os.path.basename(str(a.get("path") or a.get("file_path") or "")) or "a file"
    if tool == "read":
        return "Reading " + name
    if tool == "edit":
        return "Editing " + name
    if tool == "write":
        return "Writing " + name
    if tool == "bash":
        c = " ".join(str(a.get("command", "")).split())
        return "Running " + (c[:38] + "…" if len(c) > 38 else c or "a command")
    if tool in ("grep", "find", "ls"):
        return "Searching the folder"
    return "Using " + str(tool)


HOME_NOTE = ("Your working folder is the user's home folder, not a project, so it holds everything they own. Look around freely, but "
             "do not change or delete anything there unless asked, leave hidden files and settings alone, and put anything new you "
             "create in a sensible subfolder (named for the task) rather than loose in the home folder. You can run shell commands.")


def _folders_note(t):
    extra = t.get("folders") or []
    if t.get("home"):
        extra_note = _extra_note(extra)
        return (HOME_NOTE + " " + extra_note).strip()
    if not extra:
        return ""
    return _extra_note(extra)


def _extra_note(extra):
    if not extra:
        return ""
    rows = ["%s (%s)" % (f["path"], "look only, do not change anything there" if f["access"] == "read" else "you may change files there")
            for f in extra]
    return "Besides your working folder you can also use these folders by absolute path: " + "; ".join(rows) + "."


def _origin(t):
    """The real folder a task belongs to: for a job working on a copy, the folder it was copied from."""
    return (t.get("job") or {}).get("origin") or t["cwd"]


# ---------------------------------------------------------------- activity ribbon on disk
def _tl_path(jid):
    return os.path.join(store.data_dir(), "cowork", "jobs", jid, "timeline.json")


def _load_tl(jid):
    try:
        with open(_tl_path(jid)) as f:
            return [list(x) for x in json.load(f)]
    except (OSError, ValueError):
        return []


def _save_tl(jid, tl):
    try:
        os.makedirs(os.path.dirname(_tl_path(jid)), exist_ok=True)
        _write(_tl_path(jid), tl[-800:])
    except OSError:
        pass


# ---------------------------------------------------------------- manager
def session(sid, start=True):
    with _lock:
        s = _sessions.get(sid)
        if s and s.alive():
            return s
    task = get_task(sid)
    if not task or not start:
        return None
    with _lock:
        gate = _start_locks.setdefault(sid, threading.Lock())
    with gate:
        with _lock:
            s = _sessions.get(sid)
            if s and s.alive():
                return s
        task = get_task(sid)
        if not task:
            return None
        models = chat_models()
        if not task.get("model") and models:
            loaded = [m["id"] for m in models if m.get("live")]          # what the engines say is in memory (llama.cpp: GET /models, loaded)
            task["model"] = next((m["id"] for m in models if m["id"] in loaded), models[0]["id"])
            _update_meta(sid, model=task["model"])
        ctx = model_ctx(task.get("model", "")) if task.get("model") else 0
        write_config(models, task.get("model", ""), ctx)
        s = Session(task)
        s.start()
        s.ready.wait(20)          # the transcript so far goes out before anything new happens
        s.ready_rec = {"type": "shoggoth_ready", "model": task.get("model", ""), "ctx": ctx, "mode": task.get("mode", "ask"),
                       "cwd": task["cwd"], "chat": bool(task.get("chat")), "home": bool(task.get("home")), "models": [m["id"] for m in models],
                       "kind": task.get("kind", "chat"), "folders": task.get("folders", []), "parent": task.get("parent", "")}
        s.push(s.ready_rec)
        with _lock:
            _sessions[sid] = s
        return s


def stop(sid):
    with _lock:
        s = _sessions.pop(sid, None)
    if s:
        s.stop()
    touch()


def stop_all():
    _down["on"] = True
    for sid in list(_sessions):
        stop(sid)


def command(sid, cmd):
    """Forward one browser command to Pi. A prompt on a task that is already busy becomes steering."""
    kind = cmd.get("type")
    if kind not in FORWARD:
        raise ValueError("unknown command")
    t = get_task(sid)
    if kind == "prompt" and _is_job(t):
        s = _sessions.get(sid)
        if not (s and s.running):
            # between rounds there is nothing to steer: keep the note for the next round
            j = t["job"]
            _update_job(sid, notes=list(j.get("notes", [])) + [" ".join(str(cmd.get("message", "")).split())])
            return {"ok": True, "queued": True}
    s = session(sid)
    if s is None:
        raise ValueError("no such task")
    if kind == "prompt":
        t = get_task(sid)
        if t and t["title"] in ("New task", "New chat"):
            _update_meta(sid, title=" ".join(str(cmd.get("message", "")).split())[:60] or "New chat")
        notes = (t or {}).get("pending_notes") or []
        if notes:
            cmd = dict(cmd, message="<shoggoth-note>%s</shoggoth-note>\n%s" % (" ".join(notes), cmd.get("message", "")))
            _update_meta(sid, pending_notes=[])
        if s.running:
            cmd = dict(cmd, streamingBehavior="steer")
        else:
            s.loading = True
            try:
                ensure_loaded((t or {}).get("model", ""), s)
            except ValueError as e:
                s.push({"type": "shoggoth_load_failed", "message": str(e), "model": (t or {}).get("model", "")})
                raise
            finally:
                s.loading = False
    s.send(cmd)
    return {"ok": True}


def make_skill(sid):
    """The chat menu's "Make a skill from this chat": send the chat's Pi session the fixed prompt that asks it to distil what worked
    and call save_skill. The approval card for the save still comes from skillsmith, so nothing is kept without the person's yes."""
    t = get_task(sid)
    if not t:
        raise ValueError("That chat isn't here any more.")
    if _is_job(t):
        raise ValueError("That is a background job, not a chat, so there is no one to ask about a skill.")
    command(sid, {"type": "prompt", "message": MAKE_SKILL_PROMPT})
    return {"ok": True, "prompt": MAKE_SKILL_PROMPT}


def set_mode(sid, mode):
    if mode not in MODES:
        raise ValueError("unknown mode")
    t = get_task(sid)
    _update_meta(sid, mode=mode)
    if t and not t.get("chat") and not t.get("home") and not _is_job(t):
        folderstore.remember_mode(t["cwd"], mode)
    s = session(sid, start=False)
    if s:
        s.task["mode"] = mode
        s.send({"type": "prompt", "message": "/shoggoth-mode " + mode})


def remember_allow(sid, key):
    """The person chose 'Always allow <key>' on an approval: keep it for the folder, so it holds next time."""
    t = get_task(sid)
    if t and folderstore.allow_add(_origin(t), key):
        return True
    return False


def restart_idle():
    """After the skills change, idle tasks restart on their next message; a task that is working keeps what it has."""
    for sid, s in list(_sessions.items()):
        if not s.running and not s.loading and not s.pending and sid not in _ctl:
            stop(sid)


skills.on_changed.append(restart_idle)       # a skill a model saved (and you approved) is picked up by idle chats on their next message


def reaper():
    while True:
        time.sleep(30)
        now = time.time()
        for sid, s in list(_sessions.items()):
            if not s.alive():
                _sessions.pop(sid, None)
            elif not s.running and not s.loading and not s.pending and not s.watchers and sid not in _ctl and now - s.last > IDLE_STOP:
                stop(sid)
            elif s.alive():
                s.save_tl()


# ---------------------------------------------------------------- jobs
class Ctl:
    def __init__(self):
        self.stop = False
        self.pause = False
        self.fresh = False          # the person chose Start fresh: clear the model's history before the next round
        self.cont = threading.Event()
        self.thread = None


def _copy_root(jid):
    return os.path.join(store.data_dir(), "cowork", "copies", jid)


def busy():
    """Is a job working, or a question waiting for an answer? Shoggoth stays open while this is true, even with no browser tab.
    A job paused for you is not counted: if Shoggoth closes meanwhile, it comes back as interrupted and can be continued."""
    for jid, c in list(_ctl.items()):
        if c.thread and c.thread.is_alive() and ((get_task(jid) or {}).get("job") or {}).get("state") in ("working", "queued"):
            return True
    return any(s.alive() and (s.running or s.pending) for s in list(_sessions.values()))


def _short(text, n=60):
    t = " ".join(str(text or "").split())
    return t[:n].rstrip() + ("…" if len(t) > n else "")


def create_job(parent, spec):
    """Start a background job. From a chat (parent is its id), or on its own with spec["folder"] (the Jobs page, the command line).
    spec: goal, check, check_kind, rounds, seconds, check_in (stuck | round | never; the old review=True means round), copy, allow,
    folder, model, title, source (chat | jobs | cli)."""
    if parent:
        p = get_task(parent)
        if not p or _is_job(p):
            raise ValueError("no such chat")
    else:
        if not spec.get("folder") and spec.get("project"):
            spec = dict(spec, folder=(projects.get(spec["project"]) or {}).get("folder", ""))
        folder = os.path.realpath(os.path.expanduser(str(spec.get("folder") or "")))
        if not spec.get("folder") or not os.path.isdir(folder):
            raise ValueError("Choose the folder the job works in.")
        p = {"id": "", "cwd": folder, "chat": False, "home": folder == home_dir(), "folders": [], "model": ""}
    goal = " ".join(str(spec.get("goal", "")).split()) if "\n" not in str(spec.get("goal", "")) else str(spec.get("goal", "")).strip()
    if not goal:
        raise ValueError("Say what the job should achieve.")
    if p.get("chat") or p.get("home"):
        raise ValueError("A job needs a project folder to work in. Your whole home folder is too much to work on.")
    check = str(spec.get("check", "")).strip()
    kind = spec.get("check_kind") if spec.get("check_kind") in ("command", "words") else ("command" if re.match(r"^[\w./-]+( |$)", check) and check else "words")
    if not check:
        kind = "words"
    rounds = max(1, min(int(spec.get("rounds") or DEFAULT_ROUNDS), 100))
    seconds = max(0, min(int(spec.get("seconds") if spec.get("seconds") is not None else DEFAULT_SECONDS), 48 * 3600))
    copy = bool(spec.get("copy", True))
    jid = uuid.uuid4().hex[:12]
    origin = p["cwd"]
    cwd = origin
    watched = False
    if not copy:
        os.makedirs(_copy_root(jid), exist_ok=True)
        watched = workcopy.snapshot(origin, _copy_root(jid))      # lets Changes show what a live job did
        if not watched:
            shutil.rmtree(_copy_root(jid), ignore_errors=True)
    if copy:
        os.makedirs(_copy_root(jid), exist_ok=True)
        try:
            cwd = workcopy.make(origin, _copy_root(jid))
        except (ValueError, OSError) as e:
            shutil.rmtree(_copy_root(jid), ignore_errors=True)
            raise ValueError(str(e))
    s = _sessions.get(parent) if parent else None
    after = s.msg_count if s else 0
    extra = [dict(f, access="read") if copy else f for f in p.get("folders", [])]
    allow = [k for k in (folderstore.valid_key(x) for x in spec.get("allow", []) or []) if k]
    for k in allow:
        folderstore.allow_add(origin, k)
    check_in = spec.get("check_in") if spec.get("check_in") in CHECK_IN else ("round" if spec.get("review") else "stuck")
    source = spec.get("source") if spec.get("source") in ("chat", "jobs", "cli") else ("chat" if parent else "jobs")
    job = {"goal": goal, "check": check, "check_kind": kind, "rounds_max": rounds, "seconds_max": seconds,
           "review": check_in == "round", "check_in": check_in, "source": source, "line_at": time.time(), "copy": copy, "watched": watched, "origin": origin, "allow": allow, "state": "queued", "round": 0,
           "results": [], "notes": [], "after_msgs": after, "spent_before": 0, "created": time.time()}
    project = spec.get("project") if spec.get("project") and projects.get(spec.get("project")) else (p.get("project") or "")
    task = {"id": jid, "kind": "job", "parent": parent, "project": project, "title": _short(spec.get("title") or next((l for l in goal.splitlines() if l.strip() and not l.strip().endswith(":")), goal), 60), "cwd": cwd,
            "chat": False, "mode": "edits", "model": spec.get("model") or p.get("model", "") or _default_model(), "folders": extra,
            "created": time.time(), "updated": time.time(), "job": job}
    with _lock:
        _save_index(_load_index() + [task])
    if parent:
        _update_meta(parent, updated=time.time())
    _start_thread(jid)
    return task


def _default_model():
    """The model a job uses when nobody chose one: what is loaded now, else the first chat model."""
    try:
        models = chat_models()
    except Exception:
        return ""
    live = [m["id"] for m in models if m.get("live")]
    return live[0] if live else (models[0]["id"] if models else "")


def _start_thread(jid):
    c = Ctl()
    c.thread = threading.Thread(target=_job_main, args=(jid, c), daemon=True)
    _ctl[jid] = c
    c.thread.start()
    touch()


def recover():
    """Called once at startup: any job that was working when Shoggoth closed is now interrupted, and can be continued.
    A chat saved by an older Shoggoth as a plain chat (no tools, no folder) becomes a home-folder chat that asks first."""
    with _lock:
        tasks = _load_index()
        changed = False
        for t in tasks:
            if t.get("chat") and not _is_job(t):
                t.update(chat=False, home=True, cwd=home_dir(), mode="ask")
                changed = True
            j = t.get("job")
            if j and j["state"] in JOB_ACTIVE:
                j["state"] = "interrupted"
                j["spent_before"] = _spent(j)
                j["resumed_at"] = None
                j["wait_reason"] = ""
                j["stuck_msg"] = ""
                changed = True
        if changed:
            _save_index(tasks)


def _set_state(jid, state, **kw):
    j = (get_task(jid) or {}).get("job") or {}
    extra = dict(kw)
    now = time.time()
    if state == "working" and not j.get("resumed_at"):
        extra["resumed_at"] = now
    if state != "working" and j.get("resumed_at"):
        extra["spent_before"] = _spent(j)
        extra["resumed_at"] = None
    _update_job(jid, state=state, **extra)


def _claim(cwd, jid):
    with _lock:
        owner = _owner.get(cwd)
        if owner and owner != jid and owner in _ctl and _ctl[owner].thread.is_alive():
            return False
        _owner[cwd] = jid
        return True


def _release(cwd, jid):
    with _lock:
        if _owner.get(cwd) == jid:
            _owner.pop(cwd, None)


def _job_main(jid, c):
    t = get_task(jid)
    cwd = t["cwd"]
    live = not t["job"].get("copy")
    try:
        _job_loop(jid, c, live)
    except Exception as e:                                   # a bug or a crash must end the job visibly, never hang it
        if not _down["on"]:
            _finish(jid, "failed", "Something went wrong: %s" % e)
    finally:
        if live:
            _release(cwd, jid)
        stop(jid)
        _ctl.pop(jid, None)
        touch()


def _folder_busy(t):
    """A job in the folder itself waits while another live job holds that folder."""
    if t["job"].get("copy"):
        return False
    owner = _owner.get(t["cwd"])
    c = _ctl.get(owner) if owner else None
    return bool(owner and owner != t["id"] and c and c.thread and c.thread.is_alive())


def _take_turn(jid, live, cwd):
    """One job works at a time: they share the model. It is this job's turn when no other job is working and it is first in line
    (a job whose folder another job holds lets the next one go first). Its folder is claimed in the same step, so nothing can
    take it between the two."""
    with _lock:
        jobs = [t for t in _load_index() if _is_job(t)]
        for t in jobs:
            c = _ctl.get(t["id"])
            if t["id"] != jid and t["job"]["state"] == "working" and c and c.thread and c.thread.is_alive():
                return False
        line = sorted((t for t in jobs if t["job"]["state"] == "queued" and t["id"] in _ctl and not _folder_busy(t)),
                      key=lambda t: t["job"].get("line_at") or t["job"].get("created", 0))
        if line and line[0]["id"] != jid:
            return False
        if live and not _claim(cwd, jid):
            return False
        j = get_task(jid)["job"]
        _set_state(jid, "working", started=j.get("started") or time.time(), wait_reason="")
        return True


def _wait_turn(jid, c, live, cwd):
    """Wait in line (and, for a job in the folder itself, for the folder). False when it was stopped while waiting."""
    while True:
        if c.stop:
            return False
        if _take_turn(jid, live, cwd):
            return True
        if get_task(jid)["job"]["state"] != "queued":
            _set_state(jid, "queued")
        time.sleep(1)


def _job_loop(jid, c, live):
    t = get_task(jid)
    j = t["job"]
    cwd = t["cwd"]
    if not _wait_turn(jid, c, live, cwd):
        return _finish(jid, "stopped", "Stopped before it started.")
    if j["check_kind"] == "command" and not j["results"]:
        res = _run_check(jid, j["check"], cwd)
        base = dict(res, n=0, t1=time.time(), note="Before the job started")
        _update_job(jid, results=[base])
        if res["ok"]:
            return _finish(jid, "done", "The check already passes, so there was nothing to do.")
    while True:
        j = get_task(jid)["job"]
        if c.stop:
            return _finish(jid, "stopped", "Stopped by you.")
        if c.pause:
            c.cont.clear()
            _set_state(jid, "paused", wait_reason=j.get("wait_reason") or "pause")
            while not c.cont.wait(1):
                if c.stop:
                    break
            c.pause = False
            if c.stop:
                continue
            if c.fresh:
                c.fresh = False
                _fresh_start(jid)
            _update_job(jid, wait_reason="", stuck_msg="")
            _set_state(jid, "queued")             # back in line: another job may have used the model meanwhile
            if not _wait_turn(jid, c, live, cwd):
                continue
            continue
        n = j["round"] + 1
        if n > j["rounds_max"]:
            return _finish(jid, "stopped", "Reached the limit of %d rounds." % j["rounds_max"])
        if j["seconds_max"] and _spent(j) >= j["seconds_max"]:
            return _finish(jid, "stopped", "Reached the time limit.")
        outcome = _round(jid, c, n)
        if _down["on"]:
            return
        if outcome == "stop":
            return _finish(jid, "stopped", "Stopped by you.")
        if outcome == "pause":
            continue
        if outcome == "time":
            return _finish(jid, "stopped", "Reached the time limit.")
        if outcome == "died":
            if _down["on"]:
                return
            s = _sessions.get(jid)
            return _finish(jid, "failed", "The agent stopped unexpectedly. " + (getattr(s, "err", "") or "")[-300:])
        j = get_task(jid)["job"]
        last = j["results"][-1]
        if last.get("ok"):
            return _finish(jid, "done", last.get("done_reason") or "The check passes.")
        why = _stuck(j) if j.get("check_in", "stuck") != "never" else ""
        if why:
            # Two rounds without getting closer: ask the person before spending more. Start fresh clears the model's memory of
            # this job and hands it a short note on what was tried, which gets a small model out of a rut more often than more rounds.
            _update_job(jid, wait_reason="stuck", stuck_msg=why)
            c.pause = True
            continue
        if j.get("check_in") == "round" or (j.get("review") and "check_in" not in j):
            _update_job(jid, wait_reason="review")
            c.pause = True


def _round(jid, c, n):
    """Run one round: prompt Pi, wait for it to settle, then check. Returns settled | pause | stop | time | died."""
    j = get_task(jid)["job"]
    s = session(jid)
    ensure_loaded(get_task(jid).get("model", ""), s)
    before = s.settled_n
    s.last_text = ""
    notes = j.get("notes", [])
    if notes:
        _update_job(jid, notes=[])
    prompt = _round_prompt(j, n, notes)
    if j.get("fresh_pending"):
        _update_job(jid, fresh_pending=False)
    s.send({"type": "prompt", "message": prompt})
    t0 = time.time()
    while True:
        with s.cond:
            s.cond.wait(1.0)
        if s.settled_n > before:
            break
        if not s.alive():
            return "died"
        cur = get_task(jid)["job"]
        over = cur["seconds_max"] and _spent(cur) >= cur["seconds_max"]
        if c.stop or c.pause or over:
            s.send({"type": "abort"})
            for _ in range(40):
                with s.cond:
                    s.cond.wait(0.5)
                if s.settled_n > before or not s.alive():
                    break
            else:
                s.proc.kill()
            return "stop" if c.stop else "time" if over else "pause"
    text = s.last_text
    res = {"n": n, "t0": t0, "t1": time.time(), "ok": False, "metric": None, "summary": "", "tail": "", "note": _note(text)}
    j = get_task(jid)["job"]
    if j["check_kind"] == "command":
        s.mark("cmd")
        chk = _run_check(jid, j["check"], get_task(jid)["cwd"])
        s.mark(None)
        res.update(ok=chk["ok"], metric=chk["metric"], summary=chk["summary"], tail=chk["tail"])
        if chk["ok"]:
            res["done_reason"] = "The check passes."
    else:
        done = bool(re.search(r"^\s*STATUS:\s*DONE\b", text, re.I | re.M))
        res.update(ok=done, summary="The model says it is done." if done else "Not done yet.")
        if done:
            res["done_reason"] = "The model reports the goal is met."
    _update_job(jid, results=list(j["results"]) + [res], round=n, last_note=res["note"])
    return "settled"


STUCK_ROUNDS = 2


def _stuck(j):
    """Why the job looks stuck, or "". Only a command check can say: it is stuck when STUCK_ROUNDS rounds in a row (counted since the
    last fresh start) failed without getting closer than the result before them: the failure count did not fall, or, with no count
    to read, the check failed with exactly the same output."""
    if j.get("check_kind") != "command":
        return ""
    rs = j.get("results", [])[j.get("fresh_from", 0):]
    if len(rs) < STUCK_ROUNDS + 1:
        return ""
    ref, last = rs[-(STUCK_ROUNDS + 1)], rs[-STUCK_ROUNDS:]
    if any(r.get("ok") for r in last):
        return ""
    ms = [r.get("metric") for r in [ref] + last]
    if all(m is not None for m in ms):
        if ms[-1] < ms[0]:
            return ""
    elif not all(r.get("summary") == ref.get("summary") and r.get("tail") == ref.get("tail") for r in last):
        return ""
    return "%d rounds in a row did not get the check any closer. It still says: %s." % (STUCK_ROUNDS, last[-1].get("summary") or "it fails")


def _fresh_start(jid):
    """Start the job's model over with an empty history. The files keep every change made so far; only the conversation goes.
    The old transcript is moved aside (not deleted), so Pi starts a new session instead of continuing it."""
    stop(jid)
    sdir = os.path.join(store.data_dir(), "cowork", "sessions", jid)
    j = get_task(jid)["job"]
    n = int(j.get("fresh_count", 0)) + 1
    if os.path.isdir(sdir):
        keep = os.path.join(sdir, "before-fresh-start-%d" % n)
        for f in os.listdir(sdir):
            if f.endswith(".jsonl"):
                os.makedirs(keep, exist_ok=True)
                os.replace(os.path.join(sdir, f), os.path.join(keep, f))
    rs = j.get("results", [])[j.get("fresh_from", 0):]
    tried = [r for r in rs if r.get("n", 0) > 0 and r.get("note")]
    _update_job(jid, fresh_from=len(j.get("results", [])) - 1, fresh_count=n, fresh_pending=True,
                fresh_tried=["Round %d: %s" % (r["n"], r["note"]) for r in tried][-6:])


def _note(text):
    t = re.sub(r"^\s*STATUS:.*$", "", str(text or ""), flags=re.I | re.M).strip()
    first = re.split(r"(?<=[.!?])\s|\n", t, 1)[0] if t else ""
    return _short(first, 140)


def _round_prompt(j, n, notes):
    goal = j["goal"]
    check = j.get("check", "")
    lines = []
    if n == 1 or j.get("fresh_pending"):
        lines.append("Goal: " + goal)
        if j["check_kind"] == "command":
            base = (j.get("results") or [{}])[-1 if j.get("fresh_pending") else 0]
            lines.append("It is done when this command passes: " + check)
            if base.get("summary"):
                lines.append("Right now it gives: %s.%s" % (base["summary"], ("\n```\n%s\n```" % base["tail"]) if base.get("tail") else ""))
        elif check:
            lines.append("It is done when: " + check)
        if j.get("fresh_pending"):
            tried = j.get("fresh_tried") or []
            lines.append("This is a fresh start. An earlier attempt at this job got stuck: the check stopped improving. The files still "
                         "have its changes, so look at them before you change anything." +
                         (" What it tried, round by round:\n" + "\n".join("- " + x for x in tried) if tried else "") +
                         "\nThat approach did not work. Try a different one.")
        lines.append("Work on it now. Stop when you have made a round of progress and say in one sentence what you changed.")
    else:
        prev = j["results"][-1] if j.get("results") else {}
        lines.append("Round %d." % n)
        if prev.get("summary"):
            lines.append("After the last round the check says: %s.%s" % (prev["summary"], ("\n```\n%s\n```" % prev["tail"]) if prev.get("tail") and not prev.get("ok") else ""))
        lines.append("Keep working toward the goal: " + goal)
    if notes:
        lines.append("The user added a note while you worked: " + " ".join(notes))
    if j["check_kind"] != "command":
        lines.append("When the goal is fully met, end your message with a line that says exactly: STATUS: DONE")
    return "\n\n".join(lines)


_COUNT = re.compile(r"(\d+)\s+(failed|failing|failures?|errors?|problems?)\b", re.I)


def _run_check(jid, cmd, cwd):
    """Run the person's check command in the job's folder (the copy, when there is one)."""
    try:
        r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return {"ok": False, "metric": None, "summary": "The check took too long", "tail": ""}
    except OSError as e:
        return {"ok": False, "metric": None, "summary": "The check couldn't run: %s" % e, "tail": ""}
    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    lines = out.splitlines()
    metric = None
    found = _COUNT.findall("\n".join(lines[-25:]))
    if found:
        metric = sum(int(n) for n, _ in found)
    ok = r.returncode == 0
    if ok:
        metric = 0
    tail = "\n".join(lines[-14:])[-900:]
    summary = "It passes" if ok else ("%d failing" % metric if metric is not None else "It fails (exit %d)" % r.returncode)
    return {"ok": ok, "metric": metric, "summary": summary, "tail": "" if ok else tail}


def _finish(jid, state, reason):
    t = get_task(jid)
    if not t:
        return
    j = t["job"]
    _set_state(jid, state, finished=time.time(), stop_reason=reason, wait_reason="")
    parent = t.get("parent")
    if parent and get_task(parent):
        p = get_task(parent)
        where = ""
        if j.get("copy") and state == "done":
            where = " Its changes are in a copy of the folder and have not been applied yet."
        line = "The job \"%s\" %s after %d round%s: %s%s" % (t["title"], {"done": "finished", "stopped": "stopped", "failed": "failed"}[state],
                                                              j.get("round", 0), "" if j.get("round", 0) == 1 else "s", reason, where)
        _update_meta(parent, pending_notes=list(p.get("pending_notes") or []) + [line], updated=time.time())


def job_detail(jid):
    t = get_task(jid)
    if not _is_job(t):
        raise ValueError("no such job")
    parent = get_task(t.get("parent")) or {}
    d = _job_summary(t, parent.get("seen", 0))
    j = t["job"]
    s = _sessions.get(jid)
    tl = s.timeline() if s else _load_tl(jid)
    now = time.time()
    d.update(results=[{k: r.get(k) for k in ("n", "ok", "metric", "summary", "note", "t1")} for r in j.get("results", [])],
             timeline=[x for x in tl if x[1] > now - 3600], now=now, origin=j.get("origin", ""), cwd=t["cwd"],
             parent=t.get("parent", ""), mode=t.get("mode", "edits"), allow=j.get("allow", []), notes=j.get("notes", []),
             tail=(j.get("results") or [{}])[-1].get("tail", ""), fresh_tried=j.get("fresh_tried", []),
             parent_title=parent.get("title", ""), doing_now=_doing(jid))
    return d


def ctl_job(jid, action):
    t = get_task(jid)
    if not _is_job(t):
        raise ValueError("no such job")
    j = t["job"]
    c = _ctl.get(jid)
    alive = bool(c and c.thread and c.thread.is_alive())
    if action == "pause":
        if alive and j["state"] == "working":
            c.pause = True
            touch()
    elif action == "up":
        if j["state"] != "queued":
            raise ValueError("Only a job waiting in line can move up.")
        firsts = [k["job"].get("line_at") or 0 for k in _load_index() if _is_job(k) and k["job"]["state"] == "queued" and k["id"] != jid]
        _update_job(jid, line_at=min(firsts + [j.get("line_at") or time.time()]) - 1)
    elif action == "fresh":
        if not (alive and j["state"] == "paused"):
            raise ValueError("Only a paused job can start fresh.")
        _update_job(jid, wait_reason="")
        c.fresh = True
        c.pause = False
        c.cont.set()
    elif action in ("resume", "continue"):
        if alive and j["state"] == "paused":
            _update_job(jid, wait_reason="")
            c.pause = False
            c.cont.set()
        elif not alive and j["state"] == "interrupted":
            _update_job(jid, wait_reason="")
            _start_thread(jid)
    elif action == "stop":
        if alive:
            c.stop = True
            c.cont.set()
        elif j["state"] in ("interrupted", "paused", "queued"):
            _finish(jid, "stopped", "Stopped by you.")
    elif action == "remove":
        if alive:
            raise ValueError("Stop the job first.")
        delete(jid)
    else:
        raise ValueError("unknown action")
    touch()
    return {"ok": True}


def try_check(folder, cmd):
    """The Start a job form's Try the check now: run the check once in the folder and say what it gives, before any job exists."""
    folder = os.path.realpath(os.path.expanduser(str(folder or "")))
    if not os.path.isdir(folder):
        raise ValueError("Choose the folder first.")
    if not str(cmd or "").strip():
        raise ValueError("Type the command first.")
    return _run_check("", str(cmd).strip(), folder)


def chat_about(jid):
    """Chat about this job: a new chat in the job's folder that already knows its goal, rounds and outcome."""
    t = get_task(jid)
    if not _is_job(t):
        raise ValueError("no such job")
    j = t["job"]
    rounds = ["Round %d: %s %s" % (r["n"], r.get("note") or "", ("(check: %s)" % r["summary"]) if r.get("summary") else "")
              for r in j.get("results", []) if r.get("n", 0) > 0][-12:]
    where = "a copy of the folder (not applied yet)" if j.get("copy") and j.get("copy_state") not in ("applied", "discarded") else "the folder"
    note = ("This chat is about the background job \"%s\". Goal: %s. Check: %s. State: %s%s. Its changes are in %s. %s" % (
        t["title"], j["goal"], j.get("check") or "the model's own judgement", j["state"],
        (" (" + j["stop_reason"] + ")") if j.get("stop_reason") else "", where, " ".join(rounds))).strip()
    c = create(j.get("origin") or t["cwd"], model=t.get("model", ""))
    _update_meta(c["id"], title=_short("About: " + t["title"], 60), pending_notes=[note])
    return get_task(c["id"])


def job_changes(jid):
    t = get_task(jid)
    if _is_job(t) and t["job"].get("watched") and os.path.isdir(_copy_root(jid)):
        return {"mode": "live", "files": workcopy.changes(_copy_root(jid), t["job"]["origin"]), "state": "", "origin": t["job"]["origin"]}
    if not _is_job(t) or not t["job"].get("copy") or t["job"].get("copy_state") in ("applied", "discarded"):
        return {"mode": "none", "files": [], "state": (t or {}).get("job", {}).get("copy_state", "")}
    if not os.path.isdir(_copy_root(jid)):
        return {"mode": "none", "files": [], "state": "gone"}
    return {"mode": "copy", "files": workcopy.changes(_copy_root(jid)), "state": "", "origin": t["job"]["origin"]}


def job_diff(jid, rel):
    t = get_task(jid)
    if _is_job(t) and t["job"].get("watched"):
        return workcopy.diff(_copy_root(jid), rel, t["job"]["origin"])
    if not _is_job(t) or not t["job"].get("copy"):
        raise ValueError("no copy to compare")
    return workcopy.diff(_copy_root(jid), rel)


def job_apply(jid, only=None):
    t = get_task(jid)
    if not _is_job(t) or not t["job"].get("copy"):
        raise ValueError("This job has no copy to apply.")
    if t["job"]["state"] in JOB_ACTIVE:
        raise ValueError("Wait for the job to finish, or stop it, before applying its changes.")
    if t["job"].get("copy_state") in ("applied", "discarded"):
        raise ValueError("Its changes were already %s." % t["job"]["copy_state"])
    res = workcopy.apply(_copy_root(jid), t["job"]["origin"], set(only) if only else None)
    left = workcopy.changes(_copy_root(jid))
    if not left:
        _update_job(jid, copy_state="applied")
    return dict(res, remaining=len(left))


def job_discard(jid):
    t = get_task(jid)
    if not _is_job(t) or not t["job"].get("copy"):
        raise ValueError("This job has no copy.")
    if t["job"]["state"] in JOB_ACTIVE:
        raise ValueError("Stop the job first.")
    workcopy.remove(_copy_root(jid))
    _update_job(jid, copy_state="discarded")
    return {"ok": True}


def pending_questions():
    """Every question a chat or job is waiting on you to answer, across all of them: for the command line (cli.py `pending`)."""
    out = []
    for sid, s in list(_sessions.items()):
        if not s.alive():
            continue
        for qid, rec in list(s.pending.items()):
            try:
                info = json.loads(rec.get("title") or "")
            except ValueError:
                info = None
            t = s.task
            out.append({"task": sid, "kind": t.get("kind", "chat"), "task_title": t.get("title", ""), "parent": t.get("parent", ""),
                        "id": qid, "method": rec.get("method", ""), "title": rec.get("title", ""), "message": rec.get("message", ""),
                        "info": info if isinstance(info, dict) else None, "options": list(rec.get("options") or [])})
    return out
