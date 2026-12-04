"""The search index: one SQLite file (cowork/search.db) with a full-text index (FTS5) over every chat and job, so searching
stays fast however many there are. Standard library only (sqlite3); no server, nothing leaves this computer.

Each chat or job has up to four rows: its title, its goal (jobs), its round notes (jobs), and everything said in it (the
person's and the model's words from Pi's transcripts, not thinking or tool output). The index keeps itself up to date: before
each search, refresh() compares every task's title, goal, round count and transcript file sizes and times with what it last
indexed, and re-reads only what changed. A deleted chat or job is dropped at once (forget) and on the next refresh anyway.

If this Python's SQLite has no FTS5, available() is False and projects.search falls back to reading the transcripts directly.
"""
import glob
import json
import os
import re
import sqlite3
import threading

import store

SCHEMA = 2                      # bump to rebuild every index on the next start
MAX_READ = 8 * 1024 * 1024      # of one transcript file
_lock = threading.RLock()
_ok = {}                        # db path -> FTS5 works there


def _path():
    return os.path.join(store.data_dir(), "cowork", "search.db")


def _connect():
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    db = sqlite3.connect(_path(), timeout=10)
    if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
        db.executescript("""
            DROP TABLE IF EXISTS docs; DROP TABLE IF EXISTS fts;
            CREATE TABLE docs (id TEXT PRIMARY KEY, sig TEXT NOT NULL);
            CREATE VIRTUAL TABLE fts USING fts5(id UNINDEXED, field UNINDEXED, text, tokenize = 'unicode61 remove_diacritics 2');
        """)
        db.execute("PRAGMA user_version = %d" % SCHEMA)
        db.commit()
    return db


def available():
    """Can this Python's SQLite do full-text search (FTS5)? Checked once per index file."""
    p = _path()
    if p not in _ok:
        try:
            with _lock:
                _connect().close()
            _ok[p] = True
        except sqlite3.Error:
            _ok[p] = False
    return _ok[p]


def _files(sid):
    return sorted(glob.glob(os.path.join(store.data_dir(), "cowork", "sessions", sid, "**", "*.jsonl"), recursive=True))


def texts(sid):
    """What was said in a chat or job: the person's and the model's words, not its thinking or tool output."""
    out = []
    for path in _files(sid):
        try:
            with open(path, encoding="utf8", errors="replace") as f:
                raw = f.read(MAX_READ)
        except OSError:
            continue
        for line in raw.splitlines():
            if '"message"' not in line:
                continue
            try:
                m = json.loads(line).get("message") or {}
            except ValueError:
                continue
            if m.get("role") not in ("user", "assistant"):
                continue
            c = m.get("content")
            parts = [c] if isinstance(c, str) else [x.get("text", "") for x in c or [] if isinstance(x, dict) and x.get("type") == "text"]
            for text in parts:
                text = re.sub(r"<shoggoth-note>.*?</shoggoth-note>", "", text or "", flags=re.S).strip()
                if text:
                    out.append(text)
    return out


def _sig(t):
    """Changes whenever anything searchable in the task changes."""
    j = t.get("job") or {}
    files = []
    for p in _files(t["id"]):
        try:
            st = os.stat(p)
            files.append("%s:%d:%d" % (os.path.basename(p), st.st_size, int(st.st_mtime)))
        except OSError:
            pass
    return json.dumps([t.get("title", ""), j.get("goal", ""), len(j.get("results", [])), files])


def _rows(t):
    j = t.get("job") or {}
    rows = [("title", t.get("title") or "")]
    if j:
        rows.append(("goal", j.get("goal", "")))
        rows.append(("round", "\n".join(r.get("note") or "" for r in j.get("results", []) if r.get("note"))))
    rows.append(("said", "\n\n".join(texts(t["id"]))))
    return [(f, x) for f, x in rows if x.strip()]


def refresh(tasks):
    """Bring the index up to date with the task list: index new and changed tasks, drop removed ones. Returns how many it
    (re)indexed."""
    n = 0
    with _lock:
        db = _connect()
        try:
            have = dict(db.execute("SELECT id, sig FROM docs"))
            live = set()
            for t in tasks:
                live.add(t["id"])
                sig = _sig(t)
                if have.get(t["id"]) == sig:
                    continue
                db.execute("DELETE FROM fts WHERE id = ?", (t["id"],))
                db.executemany("INSERT INTO fts (id, field, text) VALUES (?, ?, ?)", [(t["id"], f, x) for f, x in _rows(t)])
                db.execute("INSERT OR REPLACE INTO docs (id, sig) VALUES (?, ?)", (t["id"], sig))
                n += 1
            for gone in set(have) - live:
                db.execute("DELETE FROM fts WHERE id = ?", (gone,))
                db.execute("DELETE FROM docs WHERE id = ?", (gone,))
            db.commit()
        finally:
            db.close()
    return n


def forget(sid):
    """A chat or job was deleted: take it out of the index now."""
    if not available():
        return
    with _lock:
        db = _connect()
        try:
            db.execute("DELETE FROM fts WHERE id = ?", (sid,))
            db.execute("DELETE FROM docs WHERE id = ?", (sid,))
            db.commit()
        finally:
            db.close()


def _match(q):
    """Every word must appear; each word also matches longer words it starts (vat finds VAT and vat's; round finds rounding)."""
    words = re.findall(r"\w+", str(q or "").lower())
    return " AND ".join('"%s"*' % w for w in words), words


FIELD_ORDER = {"title": 0, "goal": 1, "round": 2, "said": 3}


def query(q):
    """{task id: field} for the tasks that have every word: the best field per task (title before goal before round notes
    before what was said). A task matches when all the words appear in one field, or spread over its fields (one in the
    title, one in what was said). No snippets here: those are made only for the hits that are shown (snippets())."""
    m, words = _match(q)
    if not words:
        return {}
    out = {}
    with _lock:
        db = _connect()
        try:
            for sid, field in db.execute("SELECT id, field FROM fts WHERE fts MATCH ?", (m,)):
                if sid not in out or FIELD_ORDER[field] < FIELD_ORDER[out[sid]]:
                    out[sid] = field
            if len(words) > 1:
                sets = [{r[0] for r in db.execute("SELECT DISTINCT id FROM fts WHERE fts MATCH ?", ('"%s"*' % w,))} for w in words]
                for sid in set.intersection(*sets) - set(out):
                    out[sid] = "said"
        except sqlite3.OperationalError:
            return {}
        finally:
            db.close()
    return out


def snippets(q, wanted):
    """{task id: a short piece of text around the words}, for the hits about to be shown. wanted: {task id: field}."""
    m, words = _match(q)
    if not words or not wanted:
        return {}
    ids = list(wanted)
    out = {}
    with _lock:
        db = _connect()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                # the full match first; then any single word, for a task whose words are spread over its fields
                for expr in (m, " OR ".join('"%s"*' % w for w in words)):
                    rows = db.execute("SELECT id, field, snippet(fts, 2, '', '', '…', 16) FROM fts WHERE fts MATCH ? AND id IN (%s)" % ",".join("?" * len(chunk)),
                                      [expr] + chunk).fetchall()
                    for sid, field, snip in rows:
                        if sid not in out and field == wanted.get(sid):
                            out[sid] = snip
        except sqlite3.OperationalError:
            pass
        finally:
            db.close()
    return out
