#!/usr/bin/env python3
"""Builds a throwaway Shoggoth profile for screenshots: settings with made-up keys, a home folder with sample projects (code with
real tests and real checks), chats with saved conversations, projects, and a stand-in llama.cpp build. Nothing here touches the
person's own profile. Usage: seed.py <root>   (run.sh calls it)"""
import json
import os
import stat
import sys
import time

ROOT = os.path.abspath(sys.argv[1])
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(ROOT, "home")
CFG = os.path.join(ROOT, "config")
DATA = os.path.join(ROOT, "data")
DEMO = os.path.join(ROOT, "demo")
NOW = time.time()


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


write(os.path.join(ROOT, ".shoggoth-demo"), "Made by packaging/dev/screenshots/seed.py. run.sh may delete this folder.\n")

# ---- sample projects in the home folder
P = lambda *a: os.path.join(HOME, "projects", *a)
write(P("receipts", "receipts.py"), '''def subtotal(items):
    """items is a list of (name, price, quantity)."""
    return sum(price for name, price, qty in items)


def total(items, tax_rate=0.08):
    return round(subtotal(items) * (1 + tax_rate), 2)
''')
write(P("receipts", "test_receipts.py"), '''import unittest
from receipts import subtotal, total

ITEMS = [("tea", 2.50, 2), ("bun", 3.00, 1)]


class Receipts(unittest.TestCase):
    def test_empty_receipt(self):
        self.assertEqual(total([]), 0)

    def test_single_item(self):
        self.assertEqual(subtotal([("tea", 2.50, 1)]), 2.50)

    def test_subtotal_counts_quantities(self):
        self.assertEqual(subtotal(ITEMS), 8.00)

    def test_total_adds_tax(self):
        self.assertEqual(total(ITEMS), 8.64)
''')
# a job's check that gets closer each round, as a real fix would (the stand-in model does not edit the files)
write(P("receipts", "check.py"), '''import hashlib, os, sys
# the count of runs lives outside the job's folder, so it never shows among the job's changes
c = os.path.join(os.environ.get("SHOGGOTH_DEMO_DIR", "/tmp"), "check-" + hashlib.sha1(os.getcwd().encode()).hexdigest()[:8])
n = int(open(c).read()) if os.path.exists(c) else 0
open(c, "w").write(str(n + 1))
left = [12, 9, 5, 3, 1, 0][min(n, 5)]
print("Ran 24 tests")
print("FAILED (failures=%d)" % left if left else "OK")
sys.exit(1 if left else 0)
''')
write(P("blog", "package.json"), '{"name": "blog", "scripts": {"build": "astro build"}}\n')
write(P("blog", "build.sh"), '''echo "building 41 pages"
echo "Error: Cannot find module 'date-fns/format' imported from src/lib/dates.js"
echo "    at src/pages/archive.astro:4:1"
echo "build failed (exit 1)"
exit 1
''')
write(P("blog", "src", "lib", "dates.js"), "import { format } from 'date-fns/format';\nexport const nice = d => format(d, 'd MMM yyyy');\n")
write(P("notes", "help", "getting-started.md"), "# Getting started\n\nInstall the app and open it.\n")
write(P("photos", "README.md"), "Holiday photos, to be renamed by date.\n")
os.makedirs(os.path.join(HOME, "Documents"), exist_ok=True)

# ---- settings: Shoggoth's own llama.cpp, nothing real in any key
settings = {"mode": "builtin", "setup_done": True, "client_only": False, "llamacpp": {"backend": "cuda13", "tag": "b9999", "device": "", "max_loaded": 1},
            "search": {"enabled": True, "provider": "duckduckgo"}, "chat": {"ctx": "auto"}, "servers": [],
            "library": {"root": os.path.join(HOME, "Models")},
            "gateway": {"enabled": True, "port": 13408, "api_key": "shoggoth-demo-key-for-screenshots-only", "lan": False},
            "builtin": {"port": 13407}}
write(os.path.join(CFG, "settings.json"), json.dumps(settings, indent=1))
os.makedirs(os.path.join(HOME, "Models"), exist_ok=True)


def gguf(path, arch, name, ctx, size_gb, file_type=15):
    """A real GGUF header and nothing else, as a sparse file: it reports its full size but takes no disk space."""
    import struct
    s_ = lambda x: struct.pack("<Q", len(x.encode())) + x.encode()
    kv = lambda k, t, v: s_(k) + struct.pack("<I", t) + v
    body = (kv("general.architecture", 8, s_(arch)) + kv("general.type", 8, s_("model")) + kv("general.name", 8, s_(name)) +
            kv("%s.context_length" % arch, 4, struct.pack("<I", ctx)) + kv("general.file_type", 4, struct.pack("<I", file_type)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, 5) + body)
        f.truncate(int(size_gb * 1e9))


M = lambda *a: os.path.join(HOME, "Models", *a)
# named by the recommended list's ids, so the page shows their titles (Gemma-4-12B-it (MTP), …)
gguf(M("Gemma-4-12B-it-MTP-GGUF.gguf"), "gemma3", "Gemma 4 12B It", 131072, 7.12)
gguf(M("mmproj-Gemma-4-12B-it-MTP-GGUF.gguf"), "clip", "Gemma 4 12B projector", 0, 0.18, 1)
gguf(M("LFM2.5-8B-A1B.gguf"), "lfm2moe", "LFM2.5 8B A1B", 128000, 5.32)
gguf(M("Qwen3.6-35B-A3B-MTP-GGUF.gguf"), "qwen3moe", "Qwen3.6 35B A3B", 262144, 22.66)

# ---- the stand-in llama.cpp build, where a downloaded one lives (a "bundled" one would make Shoggoth fetch a real GPU build)
exe = os.path.join(DATA, "llamacpp", "b9999", "cuda13", "llama-server")
os.makedirs(os.path.join(ROOT, "no-bundled-build"), exist_ok=True)
write(exe, '#!/bin/sh\nexec python3 "%s" "$@"\n' % os.path.join(HERE, "fake_llama_server.py"), 0o755)
os.chmod(os.path.join(HERE, "demo_pi.py"), os.stat(os.path.join(HERE, "demo_pi.py")).st_mode | stat.S_IXUSR)

# ---- projects, chats and their conversations
projects = [{"id": "pjreceipts", "name": "Receipts", "color": "lemon", "folder": P("receipts"), "created": NOW - 86400 * 30,
             "instructions": "A small Python app. Run the tests with python3 -m unittest. Money is in LKR, two decimals, rounded once at the end."},
            {"id": "pjblog", "name": "Blog", "color": "leaf", "folder": P("blog"), "created": NOW - 86400 * 60, "instructions": ""},
            {"id": "pjhome", "name": "Home admin", "color": "sky", "folder": "", "created": NOW - 86400 * 90, "instructions": ""},
            {"id": "pjthesis", "name": "Thesis", "color": "violet", "folder": "", "created": NOW - 86400 * 120, "instructions": ""}]
write(os.path.join(DATA, "cowork", "projects.json"), json.dumps({"projects": projects, "declined": []}, indent=1))


def say(role, text):
    return {"role": role, "content": [{"type": "text", "text": text}]}


CHATS = [
    ("c00000000001", "The tests in this folder fail", P("receipts"), "pjreceipts", 120, []),
    ("c00000000002", "Add VAT to the export", P("receipts"), "pjreceipts", 86400, [
        say("user", "Add a VAT column to the CSV export, after the subtotal. 15%."),
        say("assistant", "Done. `export.py` now writes a **VAT** column after the subtotal, at 15%, rounded once at the end like the tax code. Both export tests pass.")]),
    ("c00000000003", "Why is rounding off by a cent", P("receipts"), "pjreceipts", 86400 * 3, [
        say("user", "The total on receipt 1142 is 1,240.01 but the till says 1,240.00. Why?"),
        say("assistant", "The VAT line is rounded on its own and the total is rounded again, so parts of a cent add up. Round once, at the end.")]),
    ("c00000000004", "Astro build error on the archive page", P("blog"), "pjblog", 3600 * 5, [
        say("user", "The archive page fails to build: Cannot find module 'date-fns/format'."),
        say("assistant", "The copy of the site has no packages installed, so `date-fns` is missing. Run `npm install` first, then build again.")]),
    ("c00000000005", "Plan three days in Ella", HOME, "", 3600 * 26, [
        say("user", "Plan three easy days in Ella. I like walking, not hiking."),
        say("assistant", "**Day 1:** the train from Kandy, then Little Adam's Peak at sunset.\n**Day 2:** Nine Arches Bridge in the morning, a tea factory after lunch.\n**Day 3:** Ravana Falls, and a slow lunch before you leave.")]),
    ("c00000000006", "What is a GGUF file?", HOME, "", 86400 * 6, [
        say("user", "What is a GGUF file?"),
        say("assistant", "A single file that holds a model's weights and everything needed to run it: its vocabulary, its settings, and how it was quantised. llama.cpp reads it directly.")]),
    ("c00000000007", "Letter to the landlord about the boiler", HOME, "pjhome", 86400 * 12, [
        say("user", "Write a polite letter asking the landlord to fix the boiler this week."),
        say("assistant", "Dear Mr Perera,\n\nThe boiler has stopped heating water since Monday. Could someone look at it this week? I am at home most mornings.\n\nThank you,\nAna")]),
    ("c00000000008", "What is quantization?", HOME, "", 86400 * 40, [
        say("user", "What does quantization do to a model?"),
        say("assistant", "It stores each number with fewer bits, like rounding every number to fewer digits. The file gets smaller and faster to run, and the answers change a little.")]),
    ("c00000000009", "Chapter 3 outline", HOME, "pjthesis", 86400 * 20, [
        say("user", "Outline chapter 3: methods."), say("assistant", "1. Data and where it came from\n2. Cleaning\n3. The model\n4. How it was checked")]),
]
tasks = []
for cid, title, cwd, proj, ago, msgs in CHATS:
    tasks.append({"id": cid, "kind": "chat", "title": title, "cwd": cwd, "chat": False, "home": cwd == HOME, "mode": "ask",
                  "model": "Gemma-4-12B-it-MTP-GGUF", "folders": [], "created": NOW - ago - 600, "updated": NOW - ago, "seen": NOW, "project": proj})
    write(os.path.join(DEMO, "histories", cid + ".json"), json.dumps(msgs))
    lines = [json.dumps({"type": "session", "version": 3, "id": cid, "cwd": cwd})] + [json.dumps({"type": "message", "message": m}) for m in msgs]
    write(os.path.join(DATA, "cowork", "sessions", cid, "seed.jsonl"), "\n".join(lines) + "\n")
write(os.path.join(DATA, "cowork", "tasks.json"), json.dumps({"tasks": tasks}, indent=1))
print(json.dumps({"home": HOME, "config": CFG, "data": DATA, "demo": DEMO, "llamacpp": os.path.dirname(os.path.dirname(os.path.dirname(exe)))}))
