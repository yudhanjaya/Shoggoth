"""The model library: one list of every model on this computer, whichever engine runs it.

Shoggoth reads each model file's own header (gguf.py), asks every engine whether it can run the file and how much room it needs,
sorts the model into a tier (Small, Medium, Large) and picks the engine that serves it. Where files live is one folder the
person chooses (the Models folder); downloads go in its llamacpp/ subfolder, and Shoggoth keeps small per-engine "views" (folders of
links) so an engine is only ever shown files it can run. Nothing is copied or moved. Standard library only.
"""
import json
import math
import os
import re
import shutil
import time

import gguf
import hardware
import modelmeta
import modelscan
import enginebase
import recs
import registry
import store

TIERS = ("small", "medium", "large")
TIER_LABEL = {"small": "Small", "medium": "Medium", "large": "Large"}
SMALL_GB, MEDIUM_GB = 10, 24             # graphics memory a model needs: under 10 is Small, up to 24 Medium, beyond that Large
SUBDIRS = ("llamacpp",)      # read under the person's Models folder
_index = {"loaded": False, "d": {}}


# ---------------------------------------------------------------- where the library lives
def root():
    return (store.load().get("library") or {}).get("root", "") or ""


def places():
    """Disks a person could keep models on, most free space first: [{path, folder, free_gb, total_gb, suggested}]; `folder` is the
    Models folder Shoggoth would create there.

    A place is a real, writable disk or the home folder. The suggestion is the one with the most room."""
    skip_fs = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "squashfs", "overlay", "efivarfs", "securityfs", "debugfs",
               "tracefs", "pstore", "bpf", "configfs", "fusectl", "mqueue", "hugetlbfs", "autofs", "binfmt_misc", "ramfs", "fuse.portal", "nsfs"}
    skip_prefix = ("/boot", "/snap", "/var/lib", "/sys", "/proc", "/dev", "/run", "/usr", "/etc", "/opt")
    found = {}
    try:
        with open("/proc/mounts") as f:
            mounts = [l.split() for l in f]
    except OSError:
        mounts = []
    home = os.path.expanduser("~")
    for m in mounts:
        if len(m) < 3 or m[2] in skip_fs or m[2].startswith("fuse.gvfs"):
            continue
        mp = m[1].replace("\\040", " ")
        if mp != "/" and mp.startswith(skip_prefix) or not os.path.isdir(mp):
            continue
        base = home if mp == "/" else mp                       # the system disk: offer the home folder, not /
        if not os.access(base, os.W_OK):
            continue
        try:
            u = shutil.disk_usage(mp)
        except OSError:
            continue
        key = os.path.realpath(base)
        if key not in found or u.free > found[key]["free"]:
            found[key] = {"path": base, "free": u.free, "total": u.total}
    rows = sorted(found.values(), key=lambda r: -r["free"])
    return [{"path": r["path"], "folder": os.path.join(r["path"], "Models"), "free_gb": round(r["free"] / 1e9, 1), "total_gb": round(r["total"] / 1e9, 1),
             "suggested": i == 0 and r["free"] > 20e9} for i, r in enumerate(rows)]


def views_base():
    """Where the per-engine views (folders of links) live: Shoggoth's own data folder, so the Models folder holds only models and the
    links work whatever kind of disk the models are on."""
    return os.path.join(store.data_dir(), "views")


def set_root(path):
    """Make `path` the library root: create it (and its engine folders), prove it is writable, remember it."""
    raw = str(path or "").strip()
    if not raw:
        raise ValueError("Choose a folder for your models.")
    path = os.path.abspath(os.path.expanduser(raw))
    if path == "/":
        raise ValueError("Choose a folder for your models, not the whole disk.")
    try:
        os.makedirs(os.path.join(path, SUBDIRS[0]), exist_ok=True)
        probe = os.path.join(path, ".shoggoth-write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        raise ValueError("Shoggoth can't write to that folder (%s). Choose another." % (e.strerror or e))
    s = store.load()
    s.setdefault("library", {})["root"] = path
    store.save(s)
    registry.reload()                                         # engines read the library folder through their context
    return path


# ---------------------------------------------------------------- reading files
INDEX_VERSION = 3          # 3: headers also carry the expert count and, for expert models, how many bytes the experts take


def _index_path():
    return os.path.join(store.data_dir(), "library-index.json")


def _header(path):
    """The header of one file, remembered by size and modified time so a rescan of a big library is instant."""
    if not _index["loaded"]:
        try:
            with open(_index_path()) as f:
                _index["d"] = json.load(f)
        except (OSError, ValueError):
            _index["d"] = {}
        _index["loaded"] = True
    rp = os.path.realpath(path)
    try:
        st = os.stat(rp)
    except OSError:
        return None
    hit = _index["d"].get(rp)
    if hit and hit.get("size") == st.st_size and hit.get("mtime") == int(st.st_mtime) and hit.get("v") == INDEX_VERSION:
        return hit.get("h")
    h = gguf.read_header(rp)
    if h and h.get("experts"):
        h["exps_bytes"], h["tensor_bytes"] = gguf.expert_bytes(rp)
    _index["d"][rp] = {"size": st.st_size, "mtime": int(st.st_mtime), "h": h, "v": INDEX_VERSION}
    return h


def _save_index():
    try:
        os.makedirs(os.path.dirname(_index_path()), exist_ok=True)
        tmp = _index_path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_index["d"], f)
        os.replace(tmp, _index_path())
    except OSError:
        pass


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _pretty(stem, header):
    name = (header or {}).get("name") or ""
    base = name if name and len(name) > 3 else re.sub(r"[-_]+", " ", stem)
    return re.sub(r"\s+", " ", base).strip()


def _entries_in(folder, label, owner):
    """Model entries (one per file set) for the GGUF files under `folder`."""
    files = modelscan._gguf_files(folder)
    by_dir, projectors = {}, {}
    for path, size in files:
        if modelscan._is_projector(path):
            projectors.setdefault(os.path.dirname(path), []).append(path)
            continue
        stem, i, n = gguf.shard_of(path)
        by_dir.setdefault((os.path.dirname(path), stem), {"n": n, "shards": {}})["shards"][i] = (path, size)
    out = []
    # a projector may live in the model's folder or one level up (some engines keep one beside their model folders)
    for (d, stem), g in by_dir.items():
        shards = [g["shards"][i] for i in sorted(g["shards"])]
        first = shards[0][0]
        h = _header(first)
        if h is None:
            continue
        exps = tensors = 0
        if h.get("experts"):                                  # a mixture of experts: how much of the file is expert weights (all shards)
            for path, _ in shards:
                e_b, t_b = (h.get("exps_bytes") or 0, h.get("tensor_bytes") or 0) if path == first else gguf.expert_bytes(path)
                exps, tensors = exps + e_b, tensors + t_b
        near = projectors.get(d) or projectors.get(os.path.dirname(d)) or []
        role = gguf.role_of(h.get("architecture", ""), stem, d)
        if role != "chat":
            continue
        out.append({"stem": stem, "files": [p for p, _ in shards], "size_bytes": sum(s for _, s in shards), "complete": len(shards) == g["n"],
                    "format": "gguf", "architecture": h.get("architecture", ""), "quant": h.get("quant", ""), "context": h.get("context", 0),
                    "size_label": h.get("size_label", ""), "title": recs.title_for(stem) or _pretty(stem, h), "vision": bool(near), "mmproj": near[0] if near else "",
                    "mtp": "mtp" in stem.lower(), "experts": h.get("experts", 0), "expert_share": round(exps / tensors, 3) if tensors else 0.0, "folder": d, "source": label, "owner": owner,
                    "attn": dict(h.get("attn") or {}, arch=h.get("architecture", ""))})
    return out


# ---------------------------------------------------------------- the catalog
def sources(reg=None):
    """[(folder, label, owner engine id or None)] the catalog reads: each engine's own folders, the library root's, and folders
    the person has brought in (Settings > models). Nothing else is scanned: Shoggoth does not go through Downloads uninvited."""
    reg = reg or registry.default()
    out, seen = [], set()

    def add(path, label, owner):
        rp = os.path.realpath(path)
        if os.path.isdir(rp) and rp not in seen:
            seen.add(rp)
            out.append((rp, label, owner))
    for p in reg.all():
        try:
            for path, label in p.model_folders():
                add(path, label, p.id)
        except Exception:  # noqa: BLE001
            continue
    r = root()
    if r:
        for sub in SUBDIRS:
            add(os.path.join(r, sub), "Shoggoth library", None)
    add(os.path.join(store.data_dir(), "models"), "Shoggoth library", None)   # where downloads go before there is a Models folder
    m = store.load().get("models") or {}
    for imp in m.get("imports") or []:
        if imp.get("kind") == "folder":
            add(imp.get("path", ""), imp.get("label") or "Your folder", None)
    if r:                                                      # models Shoggoth itself downloaded before there was a library folder stay in the library
        add(modelscan.hf_cache_dir(), "Hugging Face cache", None)
        if m.get("storage") == "custom" and m.get("custom_dir"):
            add(m["custom_dir"], "Your earlier models folder", None)
    return out


def _tier(size_gb, only_large):
    """By the size of the model itself: a 22 GB model is Medium even though it needs a little more than that to run."""
    if only_large or size_gb > MEDIUM_GB:
        return "large"
    return "small" if size_gb < SMALL_GB else "medium"


def catalog(reg=None, machine=None, refresh=False):
    """Every model, with who can run it, what it needs, its tier, the engine chosen to serve it and whether it fits here.

    [{id, title, files, size_bytes, architecture, quant, context, vision, mtp, folder, source, tier, engine, engines, need_gb, fit, why, ids}]"""
    reg = reg or registry.default()
    machine = machine or hardware.machine()
    found, seen_real = {}, set()
    for folder, label, owner in sources(reg):
        for e in _entries_in(folder, label, owner):
            key = os.path.realpath(e["files"][0])
            if key in seen_real:
                continue
            seen_real.add(key)
            base = _slug("%s-%s" % (e["stem"], e["size_bytes"]))
            found[base] = e
    _save_index()
    have_ids = {(pid, mid) for e in found.values() for pid, mid in
                [(p.id, p.model_id(e)) for p in reg.all() if (p.can_run(e)[0])] if mid}
    for p in reg.all():
        try:
            listed = p.library_models()
        except Exception:  # noqa: BLE001
            listed = []
        for e in listed:
            if (p.id, e["ids"].get(p.id)) in have_ids:
                continue                                          # the same model, already read from its files
            found[_slug("%s-%s-%s" % (p.id, e["stem"], e["size_bytes"]))] = e
    big = [p for p in reg.all() if "large" in p.tier_hint()]
    rest = [p for p in reg.all() if "large" not in p.tier_hint()]
    out = []
    for key, e in found.items():
        listed_by = e.get("listed_by")
        cap = {p.id: ((True, "") if p.id == listed_by else p.can_run(e) if not listed_by else (False, "%s can't use a model it manages itself." % p.name)) for p in reg.all()}
        runnable = [p for p in reg.all() if cap[p.id][0]]
        if not runnable:
            e = dict(e, tier="", engine=None, engines={k: {"ok": ok, "reason": r} for k, (ok, r) in cap.items()}, need_gb=None, fit="no",
                     why="No engine here can run this kind of model (%s)." % (e["architecture"] or "unknown"), ids={})
            e["id"] = key
            e["ref"], e["engine_name"] = "", ""
            out.append(e)
            continue
        only_large = all(p in big for p in runnable)
        tier = _tier(e["size_bytes"] / 1e9, only_large)
        # a Large model goes to the big-model engine when one can run it; everything else goes to the fast engine
        chosen = next((p for p in runnable if p.prefers(e)), None)          # an engine that asked for this kind of model gets it
        chosen = chosen or (next((p for p in big if cap[p.id][0]), None) if tier == "large" else None)
        chosen = chosen or next((p for p in rest if cap[p.id][0]), None) or runnable[0]
        ids = dict(e["ids"]) if e.get("listed_by") else {p.id: p.model_id(e) for p in runnable}
        e = dict(e, ids=ids, **pick_context(dict(e, ids=ids), machine, chosen, ids.get(chosen.id) if chosen.id == "llamacpp" else None))      # the window it will be loaded with, and what that costs
        fit, why = chosen.fit(e, machine)
        names = [e.get("title"), e.get("stem"), e.get("id")] + list((ids or {}).values())
        out.append(dict(e, id=key, title=recs.title_for(*names) or e.get("title") or e.get("stem") or "", tier=tier, engine=chosen.id, need_gb=chosen.need_gb(e), fit=fit, why=why,
                        engines={k: {"ok": ok, "reason": r} for k, (ok, r) in cap.items()}, ids=ids,
                        ref=chosen.ref(ids[chosen.id]) if ids.get(chosen.id) else "", engine_name=chosen.name))
    order = {t: i for i, t in enumerate(TIERS)}
    out.sort(key=lambda m: (order.get(m["tier"], 9), (m["need_gb"] or 0), m["title"].lower()))
    return out


# ---------------------------------------------------------------- the context window, and where the experts go
CTX_STEPS = (16384, 32768, 65536, 131072)        # what "auto" picks from, besides the model's own maximum


def _meta_for(e, key):
    for mid in [e.get("id")] + list((e.get("ids") or {}).values()):
        v = mid and modelmeta.get(mid).get(key)
        if v:
            return v
    return None


def record_measured(model_id, gb, ctx=None):
    """Remember how much memory a load of this model really took (model, conversation and working buffers, in GB) at this context.
    The estimate for the same model at the same context then uses it (enginebase need_gb). Call it after a load, with the sum of the
    buffer sizes llama-server reports or the memory the process holds."""
    if not model_id or not gb or gb <= 0:
        return
    modelmeta.update(model_id, measured_gb=round(float(gb), 2), measured_ctx=int(ctx) if ctx else None)


def _price(e, machine, chosen, ctx, moe, cache=None):
    """The entry as it would be at this context with `moe` layers' experts on the processor: (entry, fit, why)."""
    ent = dict(e, kv_ctx=ctx, kv_gb=gguf.kv_cache_gb(e.get("attn"), ctx, cache_type=cache or _cache_type(e)), n_cpu_moe=moe or 0)
    ent.pop("measured_gb", None)
    m = _meta_for(e, "measured_gb")
    if m and int(_meta_for(e, "measured_ctx") or 0) == ctx:               # a real measurement is only good for the context it was taken at
        ent["measured_gb"] = m
    fit, why = chosen.fit(ent, machine)
    return ent, fit, why


def _moe_layers_for(e, machine, ctx, cache=None):
    """How many layers' experts must sit on the processor for the rest to fit in graphics memory, or None when even all of them isn't enough."""
    layers = (e.get("attn") or {}).get("layers") or 0
    share = e.get("expert_share") or 0.0
    if not layers or not share:
        return None
    size = e.get("size_bytes", 0) / 1e9 * 1.1
    over = size + gguf.kv_cache_gb(e.get("attn"), ctx, cache_type=cache or _cache_type(e)) - enginebase.gpu_room(machine)
    if over > size * share:
        return None
    return max(1, min(layers, math.ceil(layers * over / (size * share))))


def _number(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return 0


def pick_context(e, machine, chosen, preset_id=None):
    """The context window and expert placement for one model: {ctx, ctx_auto, ctx_why, kv_ctx, kv_gb, n_cpu_moe, moe_auto}.

    The person's choice wins: a number in Settings (chat.ctx), or a ctx-size they put in the model's preset. Otherwise ("auto") the
    largest of 16k, 32k, 64k, 128k and the model's own maximum that fits in the memory here. A mixture-of-experts model that fits no
    window on the graphics card alone but does with its experts in RAM gets n-cpu-moe. With `preset_id`, the choice is stored in that
    model's section of the llama.cpp presets file."""
    import llamacpp
    top = e.get("context") or 0
    cfg = (store.load().get("chat") or {}).get("ctx")
    saved = {}
    if preset_id:
        _store_headroom(preset_id, _meta_for(e, "headroom_gb") or 0)
        try:
            saved = llamacpp.read_presets().get(preset_id) or {}
        except Exception:  # noqa: BLE001
            saved = {}
    cache = _cache_type(e) or str(saved.get("cache-type-k") or "")
    if not cache and preset_id:                                                      # what a llama.cpp load uses unless told otherwise
        cache = llamacpp.DEFAULTS["cache-type-k"]
    last_ctx, last_moe = _number(_meta_for(e, "auto_ctx")), _number(_meta_for(e, "auto_moe"))
    own_ctx = _number(saved.get("ctx-size"))
    own_ctx = own_ctx if own_ctx and own_ctx != last_ctx else 0                     # a size Shoggoth didn't write is the person's
    own_moe = _number(saved.get("n-cpu-moe"))
    own_moe = own_moe if own_moe and own_moe != last_moe else 0
    fixed = _number(cfg) or own_ctx
    if fixed:
        ctx = min(fixed, top) if top else fixed
        ent, fit, why = _price(e, machine, chosen, ctx, _number(saved.get("n-cpu-moe")), cache)
        return {"ctx": ctx, "ctx_auto": False, "ctx_why": "", "kv_ctx": ctx, "kv_gb": ent["kv_gb"], "n_cpu_moe": ent["n_cpu_moe"], "moe_auto": False,
                **({"measured_gb": ent["measured_gb"]} if "measured_gb" in ent else {})}
    steps = sorted({c for c in CTX_STEPS if c <= top} | {top}) if top else list(CTX_STEPS)
    passes = [(own_moe, False)] if own_moe else [(0, False)] + ([(None, True)] if e.get("experts") else [])     # None: work out how many layers
    choice = None
    for moe, auto_moe in passes:
        for ctx in reversed(steps):
            n = _moe_layers_for(e, machine, ctx, cache) if moe is None else moe
            if n is None:
                continue
            ent, fit, why = _price(e, machine, chosen, ctx, n, cache)
            if fit in ("fits", "partial"):
                choice = (ctx, n, auto_moe, ent)
                break
        if choice:
            break
    room = "%d GB of %s" % (round(machine.get("vram_gb") or machine.get("ram_gb") or 0), "graphics memory" if machine.get("vram_gb") else "RAM")
    if choice:
        ctx, n, auto_moe, ent = choice
        if auto_moe:
            why = "Set to %dk. The experts of %d layers stay in RAM so the rest fits in %s." % (ctx // 1024, n, room)
        elif ctx == steps[-1] and top:
            why = "Set to %dk, the most this model supports." % (ctx // 1024)
        else:
            why = "Set to %dk, the most that fits in %s." % (ctx // 1024, room)
    else:
        ctx = steps[0]
        n, auto_moe = own_moe, False
        ent, fit, _ = _price(e, machine, chosen, ctx, n, cache)
        why = "Nothing larger fits in %s, so %dk." % (room, ctx // 1024)
    if preset_id:
        _store_auto(preset_id, ctx, n if auto_moe else 0, bool(own_moe))
    return {"ctx": ctx, "ctx_auto": True, "ctx_why": why, "kv_ctx": ctx, "kv_gb": ent["kv_gb"], "n_cpu_moe": ent["n_cpu_moe"], "moe_auto": auto_moe,
            **({"measured_gb": ent["measured_gb"]} if "measured_gb" in ent else {})}


def _store_auto(preset_id, ctx, moe, own_moe):
    """Put the automatic choice in the model's presets section (only when it changed), and remember what was written, so a later value
    that differs can be told from the person's."""
    try:
        import llamacpp
        presets = llamacpp.read_presets()
        sec = dict(presets.get(preset_id) or {})
        before = dict(sec)
        sec["ctx-size"] = str(ctx)
        if moe:
            sec["n-cpu-moe"] = str(moe)
        elif not own_moe:
            sec.pop("n-cpu-moe", None)
        if sec != before:
            presets = {k: v for k, v in presets.items() if k != "*"}
            presets[preset_id] = sec
            llamacpp.write_presets(presets, llamacpp.DEFAULTS)
        modelmeta.update(preset_id, auto_ctx=ctx, auto_moe=moe or None)
    except Exception:  # noqa: BLE001
        pass


HEADROOM_KEYS = ("fit", "fit-target")


def _store_headroom(preset_id, gb):
    """The model's "leave N GB free" setting (Models > the model's card), as llama.cpp's own fitting in its presets section:
    `fit = on` and `fit-target = <N GB in MiB>`, the margin llama.cpp keeps free on every card when it places layers. Without the
    setting (or at 0) both keys go, and llama.cpp keeps its own margin of 1 GiB a card. llama.cpp fits only what isn't set, so a
    pinned n-gpu-layers (say, a tuned one) still wins. Writes only when something changed; True when it did."""
    try:
        import llamacpp
        presets = llamacpp.read_presets()
        sec = dict(presets.get(preset_id) or {})
        before = dict(sec)
        if gb and float(gb) > 0:
            sec["fit"], sec["fit-target"] = "on", str(int(round(float(gb) * 1024)))
        else:
            for k in HEADROOM_KEYS:
                sec.pop(k, None)
        if sec == before:
            return False
        presets = {k: v for k, v in presets.items() if k != "*"}
        presets[preset_id] = sec
        llamacpp.write_presets(presets, llamacpp.DEFAULTS)
        return True
    except Exception:  # noqa: BLE001
        return False


def apply_headroom():
    """After someone changed a model's headroom: write every model's setting into the presets (catalog() does it, model by model,
    through pick_context), and have a running llama.cpp read them again. It takes effect the next time the model loads."""
    catalog()
    import llamacpp
    try:
        if llamacpp.running():
            llamacpp.reload()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- per-engine views
VIEW_MANIFEST = ".shoggoth-links.json"


def _view_made(view):
    try:
        with open(os.path.join(view, VIEW_MANIFEST)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _view_drop(path):
    """Remove one thing sync_views made: a link, or a folder of links (never a real file)."""
    if os.path.islink(path):
        os.remove(path)
    elif os.path.isdir(path):
        for n in os.listdir(path):
            if os.path.islink(os.path.join(path, n)):
                os.remove(os.path.join(path, n))
        try:
            os.rmdir(path)
        except OSError:
            pass


def _view_has(path, want):
    if isinstance(want, str):
        return os.path.islink(path) and os.readlink(path) == want
    return os.path.isdir(path) and not os.path.islink(path) and all(
        os.path.islink(os.path.join(path, n)) and os.readlink(os.path.join(path, n)) == t for n, t in want.items()) and \
        sorted(n for n in os.listdir(path)) == sorted(want)


def sync_views(entries=None, reg=None):
    """Keep <Shoggoth data folder>/views/<engine>/ holding links to exactly the files that engine should be shown: those routed to it that it doesn't
    already keep itself. A single file is linked as <stem>.gguf; a split model or one with a vision projector gets a folder <stem>/ of links
    (that is how llama.cpp's router reads them). Only what this function made (listed in the folder's .shoggoth-links.json) is ever changed or
    removed, so links other parts of Shoggoth put there stay, and a file one of them already shows is not shown twice. Only links
    are ever created or removed, never real files. Returns {engine: view folder}."""
    reg = reg or registry.default()
    entries = entries if entries is not None else catalog(reg)
    out = {}
    for p in reg.all():
        if not (p.spec.get("models") or {}).get("view"):
            continue
        view = os.path.join(views_base(), p.id)
        os.makedirs(view, exist_ok=True)
        made = _view_made(view)
        own = [os.path.realpath(path) for path, _ in p.model_folders()]
        want = {}
        for e in entries:
            if e.get("engine") != p.id or not e.get("complete", True) or not e.get("files"):
                continue
            if any(os.path.realpath(f).startswith(o + os.sep) for f in e["files"] for o in own):
                continue                                       # the engine keeps this one itself
            if len(e["files"]) == 1 and not e.get("mmproj"):
                want[e["stem"] + ".gguf"] = os.path.realpath(e["files"][0])
            else:
                want[e["stem"]] = {os.path.basename(f): os.path.realpath(f) for f in e["files"] + ([e["mmproj"]] if e.get("mmproj") else [])}
        shown = set()                                          # files a link Shoggoth didn't make here already shows
        for name in os.listdir(view):
            if name in made or name.startswith("."):
                continue
            path = os.path.join(view, name)
            for f in ([os.path.join(path, n) for n in os.listdir(path)] if os.path.isdir(path) else [path]):
                shown.add(os.path.realpath(f))
        for name in list(made):
            if name not in want or not _view_has(os.path.join(view, name), want[name]):
                _view_drop(os.path.join(view, name))
                made.pop(name, None)
        for name, target in want.items():
            path = os.path.join(view, name)
            targets = [target] if isinstance(target, str) else list(target.values())
            if name in made or os.path.lexists(path) or any(t in shown for t in targets):
                continue                                       # already there, or something else of that name is
            if isinstance(target, str):
                os.symlink(target, path)
            else:
                os.makedirs(path)
                for n, t in target.items():
                    os.symlink(t, os.path.join(path, n))
            made[name] = True
        with open(os.path.join(view, VIEW_MANIFEST + ".tmp"), "w") as f:
            json.dump(made, f)
        os.replace(os.path.join(view, VIEW_MANIFEST + ".tmp"), os.path.join(view, VIEW_MANIFEST))
        out[p.id] = view
    return out


def _nearest_existing(path):
    p = os.path.abspath(path or "/")
    while p != "/" and not os.path.isdir(p):
        p = os.path.dirname(p)
    return p


def models_disk():
    """Where the next download goes and how much room is there: {where, free_gb, missing}. `missing` is true when a library folder was chosen
    but can't be found now (a disk that isn't connected)."""
    r = root()
    where = r or os.path.join(store.data_dir(), "models")       # the disk downloads.dest_dir() is on
    here = _nearest_existing(where)
    return {"where": where, "free_gb": round(shutil.disk_usage(here).free / 1e9, 1), "missing": bool(r) and not os.path.isdir(r)}


def reload_engine():
    """After the library changed: refresh the view and have the llama.cpp router read its folder again. Returns (ok, message)."""
    if root() and not os.path.isdir(root()):
        return False, "The models folder %s can't be found (is its disk connected?)." % root()
    registry.reload()
    sync_views()
    import llamacpp
    if llamacpp.running() and not llamacpp.reload():
        return False, "llama.cpp didn't read its models folder again. Restart Shoggoth to see the new models."
    return True, ""


def recommend_fits(entries, reg=None, machine=None, cat=None):
    """Fill in what the server knows about each recommended model: fit, why, need_gb, ctx, ctx_why.

    A model that is in the library uses the catalog's own figures: its file's shape and the context it will load with. One that
    isn't downloaded yet is priced from the size models.yaml gives. With nothing known about this computer, no fit is added, so the
    page shows the card without a badge rather than guessing."""
    reg = reg or registry.default()
    machine = machine or hardware.machine()
    if not (machine.get("best_gpu_gb") or machine.get("vram_gb") or machine.get("ram_gb")):
        return [dict(e) for e in entries]
    by_name = {}
    for e in (catalog(reg, machine) if cat is None else cat):
        for name in [e.get("id"), e.get("stem"), e.get("title"), e.get("ref")] + list((e.get("ids") or {}).values()):
            if name:
                by_name.setdefault(str(name), e)
    out = []
    for it in entries:
        it = dict(it)
        e = next((by_name[str(n)] for n in [it.get("id")] + list(it.get("also") or []) if str(n) in by_name), None)
        if e and e.get("engine"):                    # an engine here can run the file that is on disk
            for k in ("fit", "why", "need_gb", "ctx", "ctx_why"):
                if e.get(k) is not None:
                    it[k] = e[k]
        else:
            chosen = reg.get("llamacpp") or next(iter(reg.all()), None)
            size = float(it.get("size_gb") or 0)
            if chosen and size:
                fake = {"size_bytes": size * 1e9, "stem": it.get("id", ""), "title": it.get("title", ""), "context": 0}
                fit, why = chosen.fit(fake, machine)
                it.update(need_gb=chosen.need_gb(fake), fit=fit, why=why)
        out.append(it)
    return out


def summary():
    """What the Library page and the first-run screen need."""
    r = root()
    cat = catalog()
    return {"root": r, "chosen": bool(r), "places": places(), "machine": hardware.machine(),
            "tiers": [{"id": t, "label": TIER_LABEL[t]} for t in TIERS], "models": cat,
            "bytes": sum(m["size_bytes"] for m in cat),
            "disk": {"free_gb": round(shutil.disk_usage(r).free / 1e9, 1)} if r and os.path.isdir(r) else None,
            "missing": bool(r) and not os.path.isdir(r)}


# ---------------------------------------------------------------- what the model picker shows
def _start_hint(seconds):
    if seconds <= 0:
        return "Ready now"
    if seconds < 45:
        return "Ready in seconds"
    return "About %d minute%s to start" % (round(seconds / 60), "" if round(seconds / 60) == 1 else "s")


_pk = {"t": 0, "v": None}

# ---------------------------------------------------------------- the creature each model grows into
QUANT_RE = re.compile(r"[-_.](?:UD[-_])?(?:I?Q\d[A-Z0-9_]*|F16|BF16|F32|MXFP4[A-Z0-9_]*)$", re.I)
SIZE_RE = re.compile(r"(?<![a-z0-9])(?:(\d+)x)?(\d+(?:\.\d+)?)([bm])(?![a-z])", re.I)
BITS = {"2": 2.7, "3": 3.6, "4": 4.6, "5": 5.5, "6": 6.6, "8": 8.5}
COMMON_B = (0.5, 1, 2, 3, 4, 7, 8, 9, 12, 14, 20, 24, 27, 30, 32, 35, 70, 80, 120, 235)


def fnv(s):
    """The page's hashStr (32-bit FNV-1a), so the server and the page agree on a creature."""
    h = 2166136261
    for ch in s:
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return h


def lineage(e, fallback):
    """The model family, so Q4 and Q8 of one model grow the same body: the Hugging Face repo name, else the file name, with the
    quant and "GGUF" taken off, lowercased."""
    m = re.search(r"models--[^/\\]+?--([^/\\]+)", str(e.get("folder") or ""))
    base = m.group(1) if m else str(e.get("stem") or str(e.get("title") or "").split(",")[0] or fallback or "")
    base = re.sub(r"[-_.]?gguf$", "", base, flags=re.I)
    for _ in range(2):
        base = QUANT_RE.sub("", base)
    return base.lower() or str(fallback).lower()


def quant_of(e, fallback):
    q = str(e.get("quant") or "")
    for text in ("" if q else e.get("stem"), "" if q else fallback):
        m = re.search(r"(?:^|[-_.])(I?Q\d[A-Z0-9_]*|F16|BF16|F32)(?:$|[-_.])", str(text or ""), re.I)
        if m:
            q = m.group(1)
            break
    return q.upper() or "Q4_K_M"


def params_of(e, title, size_gb, quant):
    """Billions of parameters: from a size label or the name (35B, 0.6B, 270M, 8x7B), else estimated from the file size and quant."""
    for text in (e.get("size_label"), title, e.get("stem")):
        m = SIZE_RE.search(str(text or ""))
        if m and m.group(1) and int(m.group(1)) > 16:      # labels like 512x56B count experts, not a size worth multiplying
            continue
        if m:
            n = float(m.group(2)) * (int(m.group(1)) if m.group(1) else 1)
            return round(n / 1000 if m.group(3).lower() == "m" else n, 2)
    d = re.search(r"\d", quant)
    est = (size_gb or 4) * 8 / BITS.get(d.group(0) if d else "4", 4.6)
    return min(COMMON_B, key=lambda b: abs(b - est))


def creatures(lineages):
    """{lineage: (form, tone)} for these families. A new family gets the form and tone its name hashes to, or the next ones
    no other family here has; once given, a family keeps them, so deleting one model never changes another's creature."""
    have = (store.load().get("creatures") or {})
    new = [l for l in lineages if l not in have]
    if new:
        def add(s):
            cur = s.setdefault("creatures", {})
            for l in new:
                if l in cur:
                    continue
                forms = {v[0] for v in cur.values()}
                tones = {v[1] for v in cur.values()}
                f, t = fnv(l) % 9, fnv(l + "|tone") % 5
                for _ in range(9):
                    if f not in forms or len(forms) >= 9:
                        break
                    f = (f + 1) % 9
                for _ in range(5):
                    if t not in tones or len(tones) >= 5:
                        break
                    t = (t + 1) % 5
                cur[l] = [f, t]
        have = store.update(add).get("creatures") or {}
    return {l: tuple(have.get(l, (fnv(l) % 9, fnv(l + "|tone") % 5))) for l in lineages}


def _cache_type(e):
    """The key/value cache type saved for this model (a llama.cpp name like q8_0), or "" for the default."""
    for mid in [e.get("id")] + list((e.get("ids") or {}).values()):
        t = mid and modelmeta.get(mid).get("cache_type")
        if t:
            return str(t)
    return ""


def picker(max_age=8):
    """The models a person can pick for a chat, from every engine, with what helps them choose:

    [{id, title, tier, tier_label, fit, why, size_gb, need_gb, live, start_s, start, engine, engine_name, source, source_name, vision, tools,
    reasoning, ctx, ctx_fixed, quant, params, lineage, form, tone}]: the last five draw the model's creature.
    `source` is the id of what serves it (llama.cpp, a connected server, a hosted service), `source_name` its plain name.
    Engine names are carried for a discreet line; the interface never leads with them."""
    import router
    if max_age and _pk["v"] is not None and time.time() - _pk["t"] < max_age:
        return _pk["v"]
    reg = registry.default()
    machine = hardware.machine()
    by = {}
    for e in catalog(reg, machine):
        for pid, mid in (e.get("ids") or {}).items():
            if mid:
                by[(pid, mid)] = e
    out = []
    for m in router.chat_models():
        e = by.get((m["engine"], m["pi_model"])) or {}
        p = reg.get(m["engine"])
        start = 0 if m["live"] else (p.memory().get("start_estimate_s") or 0)
        out.append({"id": m["id"], "title": recs.title_for(m["id"], m["pi_model"]) or e.get("title") or m.get("title") or m["pi_model"], "tier": e.get("tier") or "", "tier_label": TIER_LABEL.get(e.get("tier"), "Other"),
                    "fit": e.get("fit") or "fits", "why": e.get("why") or "", "size_gb": round(e.get("size_bytes", 0) / 1e9, 1), "need_gb": e.get("need_gb"),
                    "live": bool(m["live"]), "start_s": start, "start": _start_hint(start), "engine": m["engine"], "engine_name": p.name if p else m["engine"],
                    "source": m["engine"], "source_name": p.name if p else m["engine"],
                    "vision": bool(m.get("vision")), "tools": bool(m.get("tools")), "reasoning": bool(m.get("reasoning")), "ctx": m.get("ctx") or 0,
                    "ctx_from": m.get("ctx_from") or "", "ctx_fixed": router.fixed_ctx(m["id"])})
        q = quant_of(e, m["pi_model"])
        out[-1].update(quant=q, lineage=lineage(e, m["pi_model"]), params=params_of(e, out[-1]["title"], out[-1]["size_gb"] or out[-1]["need_gb"], q))
    shapes = creatures(sorted({x["lineage"] for x in out}))
    for x in out:
        x["form"], x["tone"] = shapes[x["lineage"]]
    order = {t: i for i, t in enumerate(TIERS)}
    out.sort(key=lambda x: (order.get(x["tier"], 9), x["need_gb"] or x["size_gb"] or 0, x["title"].lower()))
    res = {"models": out, "machine": machine, "tiers": [{"id": t, "label": TIER_LABEL[t]} for t in TIERS]}
    _pk.update(t=time.time(), v=res)
    return res


_files = {"t": 0, "v": None}


def _file_map():
    """{real path or file name: catalog entry} for every model file in the library, kept for half a minute."""
    if _files["v"] is not None and time.time() - _files["t"] < 30:
        return _files["v"]
    out = {}
    try:
        for e in catalog(registry.default(), hardware.machine()):
            for f in e.get("files") or []:
                out[os.path.realpath(f)] = e
                out.setdefault(os.path.basename(f), e)
    except Exception as e:                      # the cards are still listed, by engine; try again next time
        print("Couldn't read the library to name the models on each card: %s" % e, flush=True)
        return out
    _files.update(t=time.time(), v=out)
    return out


def _cmdline(pid):
    """A process's arguments, or [] when they can't be read."""
    try:
        with open("/proc/%d/cmdline" % int(pid or 0), "rb") as f:
            return [a.decode("utf8", "replace") for a in f.read().split(b"\0") if a]
    except (OSError, ValueError, TypeError):
        return []


def _live_on(engine):
    """When a process's model file isn't in the library yet (an engine's own list not read yet), the one model that engine
    says is loaded, as {title, ids}; None when it has none or several."""
    try:
        import router
        live = [m for m in router.chat_models() if m.get("live") and m.get("engine") == engine]
        if len(live) != 1:
            return None
        mid = live[0]["id"]
        title = next((x["title"] for x in (picker().get("models") or []) if x["id"] == mid or x["id"].endswith("/" + mid) or mid.endswith("/" + x["id"])), mid)
        return {"title": title, "ids": {engine: live[0]["id"]}}
    except Exception:
        return None


def models_on_cards(gpus):
    """Adds `models` to each card: [{model, id, engine, mem_mb}], the library models whose engines hold memory there. A process's
    command line names its model file (llama-server's -m ...); one that names none is listed by engine."""
    fmap = None
    for g in gpus:
        seen = {}
        for p in g.get("procs") or []:
            if str(p.get("name") or "").startswith("["):              # nvidia-smi's "[no data]": nothing to name
                continue
            args = _cmdline(p.get("pid"))
            if fmap is None:
                fmap = _file_map()
            e = next((fmap.get(os.path.realpath(a)) or fmap.get(os.path.basename(a)) for a in args if a.lower().endswith(".gguf")
                      and (fmap.get(os.path.realpath(a)) or fmap.get(os.path.basename(a)))), None)
            name = str(p.get("name") or "")
            engine = "llamacpp" if re.search(r"llama-server|sd-server|whisper|lemond|stable-diffusion|ggml-rpc", name, re.I) else name.lower()
            if not e:
                e = _live_on(engine)
            key = (e or {}).get("title") or engine
            cur = seen.setdefault(key, {"model": (e or {}).get("title"), "id": next(iter(((e or {}).get("ids") or {}).values()), None),
                                        "engine": engine, "mem_mb": 0})
            cur["mem_mb"] += p.get("mem_mb") or 0
        g["models"] = sorted(seen.values(), key=lambda x: -x["mem_mb"])
    return gpus
