"""The tool for people who write an engine file. `Shoggoth.AppImage engines check <file>` says what is wrong, in the same words Shoggoth
itself would use, and what Shoggoth would do with it. `new <id>` makes a starting file, `list` shows what Shoggoth has loaded, `doctor`
asks the running engines the questions Shoggoth asks, `migrate` carries 5.0 beta files over. Nothing here starts a program. The only thing
it touches is a health check on the engine's own ports, on this computer."""
import json
import os
import re
import sys

import engines
import registry

TEMPLATE = os.path.join(engines.BUNDLED, "_template.yaml")
SHELL_WORDS = {"|", "||", "&&", ";", ">", ">>", "<", "2>&1", "&"}


def _lint(spec, fname, has_code):
    """[(level, text)] for an engine Shoggoth runs that already loads: things that work but are probably not what was meant."""
    out = []
    run = spec.get("run") or {}
    mode = run.get("mode", "managed")
    stem = os.path.splitext(os.path.basename(fname))[0]
    if stem != spec.get("id"):
        out.append(("info", "The file is called %r but the id is %r. That works; matching them makes it easier to find (and its .py must be %s.py)." % (stem, spec.get("id"), stem)))
    tier = str(spec.get("tier", ""))
    if not tier:
        out.append(("warn", "tier: not set. Say `small-medium` (the usual) or `large` (needs lots of RAM) so Shoggoth knows which models to send here."))
    elif tier not in ("small-medium", "large", "small", "medium"):
        out.append(("warn", "tier: %r isn't one Shoggoth knows. Use `small-medium` or `large`." % tier))
    if mode == "managed":
        start = run.get("start") or []
        if start and str(start[0]) != "{bin}":
            out.append(("warn", "run.start: the first word is usually {bin}, the program found through detect.binaries."))
        if start and "{port}" not in " ".join(map(str, start)) and not has_code:
            out.append(("warn", "run.start: never mentions {port}, so the engine may listen somewhere Shoggoth isn't looking."))
        if not (spec.get("detect") or {}).get("binaries"):
            out.append(("warn", "detect.binaries: not set, so Shoggoth can't tell whether the program is installed."))
        if not run.get("port_range"):
            out.append(("warn", "run.port_range: not set, so Shoggoth has no port to start it on."))
        if not (spec.get("memory") or {}).get("group"):
            out.append(("warn", "memory.group: not set. Without it Shoggoth won't free memory for this engine, or from it, when you switch models."))
        if (spec.get("memory") or {}).get("idle_stop_minutes") and not (spec.get("capabilities") or {}).get("activity") and not has_code:
            out.append(("info", "memory.idle_stop_minutes is set, but Shoggoth can't see whether the engine is working, so it will never stop it by the clock. Add capabilities.activity to allow that."))
    m = spec.get("models") or {}
    if not m.get("formats"):
        out.append(("warn", "models.formats: not set. Say what it can run, like [gguf]; otherwise it is offered every model."))
    elif not m.get("data_dir") and not has_code:
        out.append(("info", "models.data_dir: not set, so Shoggoth keeps nothing for this engine in the Models folder (fine if it finds its own models)."))
    for path, c in engines._commands(spec):  # noqa: SLF001
        if isinstance(c, list) and any(str(w) in SHELL_WORDS for w in c):
            out.append(("warn", "%s: has a word that is shell syntax. Commands run without a shell, so pipes, && and redirects don't work." % path))
    return out


def check(fname):
    """Everything Shoggoth would say about an engine file: {file, id, name, runs, ok, items:[{level, text}], consent}. levels: error, warn,
    info, ok."""
    fname = os.path.abspath(os.path.expanduser(fname))
    items = []
    rep = {"file": fname, "id": None, "name": None, "runs": False, "ok": False, "items": items, "consent": None}
    if os.path.isdir(fname):
        items.append({"level": "error", "text": "%s is a folder. An engine is one file, like engines.d/my-engine.yaml." % fname})
        return rep
    if not os.path.isfile(fname):
        items.append({"level": "error", "text": "There is no file at %s." % fname})
        return rep
    defs, probs = engines.read_file(fname, os.path.basename(fname))
    for p in probs:
        items.append({"level": "error", "text": "%s%s" % ("line %d: " % p["line"] if p.get("line") else "", p["error"])})
    if probs or not defs:
        return rep
    d = defs[0]
    rep.update(id=d["id"], name=d["name"], runs=d["runs"])
    n = len(defs)
    items.append({"level": "ok", "text": "It reads, and every setting has the right shape (%s)." % (
        "id %s, \"%s\"" % (d["id"], d["name"]) if n == 1 else "%d engines: %s" % (n, ", ".join(x["id"] for x in defs)))})
    if not d["runs"]:
        found = d["match"] or d["cwd"] or d["identify"] or d["ports"]
        items.append({"level": "info", "text": "It describes an engine and runs nothing. %s" % (
            "The scan can recognise it running." if found else "It has no `detect:` section, so the scan can't recognise it; it is offered in Connect a server.")})
        rep["ok"] = True
        return rep
    probe = registry.Registry(bundled="", user="")
    e = probe.load_file(fname)
    if e is None:
        for x in probe.errors:
            items.append({"level": "error", "text": x["error"]})
        return rep
    if e.code:
        items.append({"level": "ok", "text": "%s loads and defines Engine." % os.path.basename(e.code)})
    for lv, text in _lint(e.spec, fname, bool(e.code)):
        items.append({"level": lv, "text": text})
    if e.id in engines.SHOGGOTH_RUNS and os.path.dirname(fname) != engines.BUNDLED:
        items.append({"level": "error", "text": "The id %r is the engine Shoggoth runs itself. Change id: in this file." % e.id})
    # what is on this computer: never starts anything
    try:
        det = e.detect()
        if det.get("bin"):
            items.append({"level": "info", "text": "Found its program at %s." % det["bin"]})
        elif (e.spec.get("run") or {}).get("mode", "managed") == "managed":
            items.append({"level": "info", "text": "Its program isn't on this computer (detect.binaries found nothing). Shoggoth would show the engine as not installed."})
        for r in det.get("running") or []:
            items.append({"level": "info", "text": "Something answering its health check is running on port %s." % r["port"]})
            try:
                ms = e.models()
                if ms:
                    items.append({"level": "info", "text": "It lists these models: %s." % ", ".join(m["id"] for m in ms[:6])})
            except Exception as ex:  # noqa: BLE001
                items.append({"level": "warn", "text": "It answered, but its model list couldn't be read: %s" % ex})
    except Exception as ex:  # noqa: BLE001
        items.append({"level": "warn", "text": "Looking for it on this computer failed: %s" % ex})
    c = probe.consent(e)
    rep["consent"] = c
    if c:
        items.append({"level": "info", "text": "Before it runs, Shoggoth will ask the person to allow it to: %s." % "; ".join(c["will"])})
        for cmd in c["commands"]:
            items.append({"level": "info", "text": "  %s: %s" % (cmd["where"], " ".join(map(str, cmd["command"])))})
    if os.path.dirname(fname) == engines.BUNDLED and e.id not in engines.SHOGGOTH_RUNS and not os.path.basename(fname).startswith("_"):
        items.append({"level": "info", "text": "Shoggoth ships this as a recipe: it runs only from your own copy (engines new %s --from %s)." % (e.id, e.id)})
    rep["ok"] = not any(i["level"] == "error" for i in items)
    return rep


MARK = {"ok": "✓", "info": "·", "warn": "!", "error": "✗"}


def render(rep):
    lines = ["Checking %s" % rep["file"]]
    lines += ["  %s %s" % (MARK[i["level"]], i["text"]) for i in rep["items"]]
    errs = sum(i["level"] == "error" for i in rep["items"])
    warns = sum(i["level"] == "warn" for i in rep["items"])
    if errs:
        lines.append("Shoggoth would not load this engine: %d problem%s to fix.%s" % (errs, "" if errs == 1 else "s", " %d thing%s to look at." % (warns, "" if warns == 1 else "s") if warns else ""))
    elif warns:
        lines.append("Shoggoth will load this engine. %d thing%s worth a look." % (warns, "" if warns == 1 else "s"))
    else:
        lines.append("Shoggoth will load this engine.")
    return "\n".join(lines)


def examples():
    """The shipped engines that carry a `run:` recipe you can start from."""
    out = []
    for f in engines._files(engines.BUNDLED):  # noqa: SLF001
        defs, _p = engines.read_file(f)
        out += [d["id"] for d in defs if d["runs"] and d["id"] not in engines.SHOGGOTH_RUNS]
    return sorted(out)


def new(eid, where=None, example=None):
    """Make <your engines.d>/<eid>.yaml from the template, or from a shipped engine (`example`). Returns the new file."""
    if not engines.ID_RE.match(eid):
        raise ValueError("The id must be 2 to 48 lowercase letters, digits, - or _, starting with a letter.")
    if eid in engines.SHOGGOTH_RUNS:
        raise ValueError("%s is the engine Shoggoth runs itself. Choose another id." % eid)
    root = where or engines.user_dir()
    dest = os.path.join(root, eid + ".yaml")
    if os.path.exists(dest):
        raise ValueError("%s already exists." % dest)
    if example:
        src = next((f for f in engines._files(engines.BUNDLED) if any(d["id"] == example for d in engines.read_file(f)[0])), None)  # noqa: SLF001
        if not src:
            raise ValueError("There is no shipped engine called %r. Ones with a recipe to start from: %s." % (example, ", ".join(examples()) or "none"))
    else:
        src = TEMPLATE
    with open(src) as f:
        text = f.read()
    if not example:
        text = re.sub(r"(?m)^id: my-engine\b", "id: " + eid, text, count=1)
        text = re.sub(r"(?m)^name: My engine\b", "name: " + eid.replace("-", " ").replace("_", " ").capitalize(), text, count=1)
    else:
        text = re.sub(r"(?m)^id: .*$", "id: " + eid, text, count=1)
    os.makedirs(root, exist_ok=True)
    with open(dest, "w") as f:
        f.write(text)
    return dest


USAGE = ("usage: engines check <file> [--json] | engines new <id> [--from <engine>] | engines list | engines doctor | engines migrate")


def main(argv):
    """`engines check <file>... [--json]`, `engines new <id> [--from <engine>]`, `engines list`, `engines doctor`, `engines migrate`.
    Returns the exit code."""
    if not argv:
        print(USAGE)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "check" and [a for a in rest if not a.startswith("--")]:
        reps = [check(f) for f in rest if not f.startswith("--")]
        print(json.dumps(reps[0] if len(reps) == 1 else reps, indent=2) if "--json" in rest else "\n\n".join(render(r) for r in reps))
        return 0 if all(r["ok"] for r in reps) else 1
    if cmd == "new" and rest and not rest[0].startswith("--"):
        try:
            f = new(rest[0], example=rest[rest.index("--from") + 1] if "--from" in rest and rest.index("--from") + 1 < len(rest) else None)
        except ValueError as e:
            print(e)
            return 1
        print("Made %s\nEdit it, run `engines check %s`, then open Advanced > Engines in Shoggoth and press Reload." % (f, f))
        return 0
    if cmd == "migrate":
        done = engines.migrate_user()
        for what, where in done:
            print("%s %s" % (what, where))
        print("Nothing to carry over." if not done else "Done. Shoggoth asks again before it runs an engine you added.")
        return 0
    engines.migrate_user()
    if cmd == "doctor":
        bad = 0
        r = registry.Registry().load()
        for e in r.all():
            try:
                res = e.selftest()
            except Exception as ex:  # noqa: BLE001
                res = [{"name": "asking it", "ok": False, "detail": str(ex)}]
            print("%s%s" % (e.name, "" if res else "  (not installed or not running: nothing to ask)"))
            for x in res:
                print("  %s %s%s" % (MARK["ok"] if x["ok"] else MARK["error"], x["name"], (": " + x["detail"]) if x["detail"] else ""))
                bad += 0 if x["ok"] else 1
        print("Everything answers the way Shoggoth reads it." if not bad else "%d thing%s no longer answer%s the way Shoggoth reads %s." % (bad, "" if bad == 1 else "s", "s" if bad == 1 else "", "it" if bad == 1 else "them"))
        return 1 if bad else 0
    if cmd == "list":
        r = registry.Registry().load()
        for e in r.all():
            how = "connected" if not e.file else "built in" if e.trusted else ("added by you" + ("" if e.approved else " (waiting for your OK)"))
            print("%-14s %-24s %s" % (e.id, e.name, how))
        known = [d for d in engines.definitions() if d["id"] not in r.engines]
        if known:
            print("\nKnown by name (found by the scan, or connected by address): %s" % ", ".join(d["id"] for d in known))
        for p in r.errors:
            print("not loaded: %s%s\n    %s" % (p["file"], " line %d" % p["line"] if p.get("line") else "", p["error"]))
        return 0
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
