"""Who may use Shoggoth's own page. The browser Shoggoth opens is let in once; everything else on this computer that can reach the port is not.

The web page can change settings, start engines and run commands in a folder, so "it is on 127.0.0.1" is not enough: another user on the
same machine, or any program, can reach it. Shoggoth keeps a secret in its config folder (readable only by you). The window Shoggoth opens
carries a one-time code in its address; the server swaps it for a session cookie (HttpOnly, SameSite=Strict, kept for a year so a bookmark
keeps working) and every request after that must carry the cookie. The cookie holds a random session id, never the secret itself, so a
stolen cookie cannot be used as the secret. A script can send the secret as `Authorization: Bearer <secret>` instead.
The agent's web search and page reading get a separate, weaker key (search_token) that is good for nothing but the few /ui routes the agent calls (SEARCH_TOKEN_ROUTES in server.py).
Set SHOGGOTH_AUTH=off to switch this off (tests, a machine only you use and trust). Standard library only.
"""
import hmac
import http.cookies
import json
import os
import secrets
import threading
import time

import store

CODE_SECONDS = 120
_codes = {}
YEAR = 31536000
MAX_SESSIONS = 20
_lock = threading.Lock()
_sessions = None          # session id -> expiry time; loaded from the file on first use
_search_key = secrets.token_urlsafe(32)      # new every start and only in memory: the agent's shell may read it, so it opens one door only


def enabled():
    return os.environ.get("SHOGGOTH_AUTH", "").lower() not in ("off", "0", "false", "no")


def _path():
    return os.path.join(store.config_dir(), "ui-token")


def token():
    """The secret, made on first use and kept (mode 600) so a restart or a second launch still works."""
    env = os.environ.get("SHOGGOTH_TOKEN")
    if env:
        return env
    with _lock:
        try:
            with open(_path()) as f:
                t = f.read().strip()
            if len(t) >= 20:
                return t
        except OSError:
            pass
        t = secrets.token_urlsafe(32)
        os.makedirs(store.config_dir(), mode=0o700, exist_ok=True)
        fd = os.open(_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(t)
        return t


def cookie_name(port):
    return "shoggoth_ui_%d" % int(port)           # cookies ignore the port, so two Shoggoths on one computer must not share a name


def new_code():
    """A single-use code for the address of the window Shoggoth opens. It is worth nothing after one use or two minutes."""
    now = time.time()
    code = secrets.token_urlsafe(18)
    with _lock:
        for k in [k for k, t in _codes.items() if t < now]:
            del _codes[k]
        _codes[code] = now + CODE_SECONDS
    return code


def redeem(code):
    with _lock:
        t = _codes.pop(str(code or ""), 0)
    return t > time.time()


def search_token():
    """The key the agent gets for web search. It is accepted by search_allowed() and nowhere else."""
    return _search_key


def _bearer(authorization):
    auth = str(authorization or "")
    return auth[7:].strip() if auth.lower().startswith("bearer ") else None


def search_allowed(authorization):
    """Is this the agent's search key? Only the agent's own routes ask (SEARCH_TOKEN_ROUTES in server.py); allowed() never accepts it."""
    got = _bearer(authorization)
    return enabled() and got is not None and hmac.compare_digest(got, _search_key)


def _sessions_path():
    return os.path.join(store.config_dir(), "ui-sessions")


def _load_sessions():
    global _sessions
    if _sessions is None:
        try:
            with open(_sessions_path()) as f:
                _sessions = {str(k): float(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            _sessions = {}
    return _sessions


def _save_sessions():
    os.makedirs(store.config_dir(), mode=0o700, exist_ok=True)
    fd = os.open(_sessions_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(_sessions, f)


def new_session():
    """A random id for the cookie. At most MAX_SESSIONS are kept (the oldest go first) and each ends after a year."""
    now = time.time()
    sid = secrets.token_urlsafe(32)
    with _lock:
        s = _load_sessions()
        for k in [k for k, t in s.items() if t < now]:
            del s[k]
        s[sid] = now + YEAR
        for k in sorted(s, key=s.get)[:-MAX_SESSIONS]:
            del s[k]
        try:
            _save_sessions()
        except OSError:
            pass                 # still works until the next restart
    return sid


def _session_ok(sid):
    with _lock:
        t = _load_sessions().get(sid, 0)
    return t > time.time()


def allowed(port, cookie_header, authorization):
    """Does this request carry the secret as a bearer token, or a session cookie we gave out?"""
    if not enabled():
        return True
    got = _bearer(authorization)
    if got is not None and hmac.compare_digest(got, token()):
        return True
    try:
        jar = http.cookies.SimpleCookie(cookie_header or "")
    except http.cookies.CookieError:
        return False
    c = jar.get(cookie_name(port))
    return bool(c) and (_session_ok(c.value) or hmac.compare_digest(c.value, token()))   # the second is the old cookie: see old_cookie()


def old_cookie(port, cookie_header):
    """True when the cookie is the secret itself, as versions before this one set. The server swaps it for a session cookie."""
    try:
        c = http.cookies.SimpleCookie(cookie_header or "").get(cookie_name(port))
    except http.cookies.CookieError:
        return False
    return bool(c) and hmac.compare_digest(c.value, token())


def set_cookie(port):
    return "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d" % (cookie_name(port), new_session(), YEAR)


LOCKED_PAGE = b"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Shoggoth</title><body style="font:16px/1.5 system-ui,sans-serif;max-width:34em;margin:12vh auto;padding:0 20px;color:#333">
<h1 style="font-weight:600">Shoggoth is running</h1>
<p>This browser hasn't been let in yet. To keep other programs and people on this computer from using it, Shoggoth only opens for the window it starts itself.</p>
<p><b>Start Shoggoth again</b> (open the app, or run the AppImage again). It opens a window that is let in. This address works in that browser afterwards.</p>
</body>"""
