"""Projects: named places that hold related chats and jobs, like folders, so the sidebar stays short. And one search over every
chat and job (titles, goals and what was said), run on this computer over Shoggoth's own saved transcripts.

Search uses the SQLite full-text index in searchindex.py.

A project is {id, name, color, folder, instructions, created}. A chat or job says which project it is in with its "project" field
in the task index (agent.py); "" means loose. A project's folder is where new chats and jobs in it start; its instructions go to
every chat and job in it. Removing a project never deletes anything: its chats and jobs go back to loose. Standard library only.
"""
import json
import os
import re
import threading
import time
import uuid

import searchindex
import store

COLORS = ("lemon", "leaf", "sky", "clay", "violet", "ink")
OFFER_AT = 4                    # loose chats sharing one project folder before Shoggoth offers to gather them
MAX_INSTRUCTIONS = 4000
_lock = threading.RLock()


def _path():
    return os.path.join(store.data_dir(), "cowork", "projects.json")


def _load():
    try:
        with open(_path(), encoding="utf8") as f:
            d = json.load(f)
        return {"projects": list(d.get("projects", [])), "declined": list(d.get("declined", []))}
    except (OSError, ValueError):
        return {"projects": [], "declined": []}


def _save(d):
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, _path())


def _agent():
    import agent                # agent imports this module; this side imports it only when called
    return agent


def all_projects():
    return _load()["projects"]


def get(pid):
    return next((p for p in all_projects() if p["id"] == pid), None) if pid else None


def _clean_name(name):
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise ValueError("Give the project a name.")
    return name


def _clean_folder(folder):
    if not str(folder or "").strip():
        return ""
    p = os.path.realpath(os.path.expanduser(str(folder)))
    if not os.path.isdir(p):
        raise ValueError("The folder %s doesn't exist." % p)
    return p


def create(name, color="lemon", folder="", instructions="", bring=()):
    """A new project. bring: ids of chats and jobs to move into it straight away (the "Bring these in?" boxes)."""
    p = {"id": uuid.uuid4().hex[:10], "name": _clean_name(name), "color": color if color in COLORS else "lemon",
         "folder": _clean_folder(folder), "instructions": str(instructions or "")[:MAX_INSTRUCTIONS], "created": time.time()}
    with _lock:
        d = _load()
        if any(x["name"].lower() == p["name"].lower() for x in d["projects"]):
            raise ValueError("There is already a project called %s." % p["name"])
        d["projects"].append(p)
        _save(d)
    if bring:
        move(bring, p["id"])
    _agent().touch()
    return p


def update(pid, **kw):
    with _lock:
        d = _load()
        p = next((x for x in d["projects"] if x["id"] == pid), None)
        if not p:
            raise ValueError("No such project.")
        if "name" in kw:
            name = _clean_name(kw["name"])
            if any(x["id"] != pid and x["name"].lower() == name.lower() for x in d["projects"]):
                raise ValueError("There is already a project called %s." % name)
            p["name"] = name
        if "color" in kw and kw["color"] in COLORS:
            p["color"] = kw["color"]
        if "folder" in kw:
            p["folder"] = _clean_folder(kw["folder"])
        if "instructions" in kw:
            p["instructions"] = str(kw["instructions"] or "")[:MAX_INSTRUCTIONS]
        _save(d)
    a = _agent()
    if "instructions" in kw:
        for t in a._load_index():                # a running chat reads its instructions when it starts: start the idle ones again
            if t.get("project") == pid and not a._is_job(t):
                s = a._sessions.get(t["id"])
                if s and not s.running and not s.pending:
                    a.stop(t["id"])
    a.touch()
    return p


def remove(pid):
    """Delete the project. Its chats and jobs stay, and go back to loose. So does its folder: nothing on disk is touched."""
    a = _agent()
    with _lock:
        d = _load()
        d["projects"] = [x for x in d["projects"] if x["id"] != pid]
        _save(d)
        with a._lock:
            tasks = a._load_index()
            for t in tasks:
                if t.get("project") == pid:
                    t["project"] = ""
            a._save_index(tasks)
    a.touch()


def move(ids, pid):
    """Put chats and jobs into a project ("" takes them out of any). A chat brings its jobs along, so they stay together."""
    if pid and not get(pid):
        raise ValueError("No such project.")
    a = _agent()
    want = {str(i) for i in ids or []}
    with a._lock:
        tasks = a._load_index()
        chats = {t["id"] for t in tasks if t["id"] in want and not a._is_job(t)}
        n = 0
        for t in tasks:
            if t["id"] in want or (a._is_job(t) and t.get("parent") in chats):
                t["project"] = pid or ""
                n += 1
        a._save_index(tasks)
    a.touch()
    return n


def decline(folder):
    """Not now, for the offer to gather a folder's chats into a project. Remembered for that folder."""
    with _lock:
        d = _load()
        f = os.path.realpath(os.path.expanduser(str(folder or "")))
        if f not in d["declined"]:
            d["declined"].append(f)
        _save(d)
    _agent().touch()


def summary(tasks):
    """Each project with how many chats and jobs it holds and when it was last used, for the sidebar and the browser."""
    a = _agent()
    out = []
    for p in all_projects():
        mine = [t for t in tasks if t.get("project") == p["id"]]
        out.append(dict(p, chats=sum(1 for t in mine if not a._is_job(t)), jobs=sum(1 for t in mine if a._is_job(t)),
                        used=max([t.get("updated", 0) for t in mine] + [p.get("created", 0)])))
    return sorted(out, key=lambda p: p["used"], reverse=True)


def offers(tasks):
    """Folders where OFFER_AT or more loose chats work, that no project has yet and the person has not said Not now to."""
    a = _agent()
    d = _load()
    have = {p.get("folder") for p in d["projects"] if p.get("folder")}
    count = {}
    for t in tasks:
        if a._is_job(t) or t.get("project") or t.get("home") or t.get("chat") or not t.get("cwd"):
            continue
        count[t["cwd"]] = count.get(t["cwd"], 0) + 1
    return [{"folder": f, "count": n, "name": os.path.basename(f.rstrip("/")) or f}
            for f, n in sorted(count.items(), key=lambda x: -x[1]) if n >= OFFER_AT and f not in have and f not in d["declined"]]


# ---------------------------------------------------------------- search
def _snippet(text, words, width=70):
    low = text.lower()
    i = min([low.find(w) for w in words if low.find(w) >= 0] or [0])
    a, b = max(0, i - width), min(len(text), i + width)
    s = " ".join(text[a:b].split())
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def _scan(tasks, words):
    """No full-text index (an SQLite without FTS5): read titles, goals and transcripts directly. Slower, same answers."""
    out = {}
    for t in tasks:
        j = t.get("job") or {}
        hay = [("title", t.get("title") or "")] + ([("goal", j.get("goal", "")), ("round", "\n".join(r.get("note") or "" for r in j.get("results", [])))] if j else [])
        for field, text in hay:
            if text and all(w in text.lower() for w in words):
                out[t["id"]] = (field, "" if field == "title" else _snippet(text, words))
                break
        else:
            said = searchindex.texts(t["id"])
            joined = "\n".join(said).lower()
            if said and all(w in joined for w in words):
                out[t["id"]] = ("said", _snippet(next((x for x in said if words[0] in x.lower()), said[0]), words))
    return out


def search(q, kind="all", project=None, limit=80):
    """Chats and jobs whose title, goal, round notes or transcript has every word of q (a word also matches longer words it
    starts). kind: all | chats | jobs | need. project: an id, "" for loose only, or None for everywhere. Each hit says where it
    matched and shows a short piece of text around the words. Uses the SQLite index (searchindex.py) when it can."""
    a = _agent()
    words = re.findall(r"\w+", str(q or "").lower())
    if not words:
        return []
    tasks = a._load_index()
    indexed = searchindex.available()
    if indexed:
        searchindex.refresh(tasks)
        found = {sid: (field, None) for sid, field in searchindex.query(q).items()}
    else:
        found = _scan(tasks, words)
    rows = {t["id"]: t for t in a.list_tasks()}
    jobs = {j["id"]: j for j in a.all_jobs()}
    hits = []
    for t in tasks:
        if t["id"] not in found:
            continue
        job = a._is_job(t)
        if (kind == "chats" and job) or (kind == "jobs" and not job):
            continue
        if project is not None and (t.get("project") or "") != project:
            continue
        row = jobs.get(t["id"]) if job else rows.get(t["id"])
        if kind == "need" and not (row and row.get("need")):
            continue
        where, snip = found[t["id"]]
        hits.append({"id": t["id"], "kind": "job" if job else "chat", "title": t.get("title") or "", "project": t.get("project") or "",
                     "parent": t.get("parent", ""), "where": where, "snippet": "" if where == "title" or snip is None else " ".join(snip.split()),
                     "updated": t.get("updated", 0), "state": (row or {}).get("state", ""), "need": (row or {}).get("need", 0),
                     "cwd": (t.get("job") or {}).get("origin") or t.get("cwd", "")})
    hits.sort(key=lambda h: (h["where"] != "title", -h["updated"]))
    hits = hits[:limit]
    if indexed:                                               # snippets only for what is shown
        snips = searchindex.snippets(q, {h["id"]: h["where"] for h in hits if h["where"] != "title"})
        for h in hits:
            if h["where"] != "title":
                h["snippet"] = " ".join((snips.get(h["id"]) or "").split())
    return hits
