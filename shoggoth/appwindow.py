"""Shoggoth's own window: the page in a window of its own instead of a browser tab.

In order of preference:
  1. app   - a Chromium-family browser (Chrome, Chromium, Brave, Edge, Vivaldi) in app mode: no tabs, no address bar,
             its own profile under the data folder so it gets its own taskbar entry and stays apart from your browsing.
  2. native - a small GTK window with WebKit (webview.py), run with the system Python, which has the GTK bindings that
             the AppImage's bundled Python doesn't.
  3. browser - a tab in the default browser, as Shoggoth always did.

SHOGGOTH_WINDOW=app|native|browser picks one (it still falls back if that one can't start); SHOGGOTH_BROWSER=<command>
names the Chromium-family browser to use.
"""
import os
import shutil
import subprocess
import sys
import time
import webbrowser

import x11icon

HERE = os.path.dirname(os.path.abspath(__file__))
WM_CLASS = "Shoggoth"            # matches StartupWMClass in shoggoth.desktop, so the taskbar shows Shoggoth's icon
CHROMIUMS = ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser", "brave-browser", "brave",
             "microsoft-edge-stable", "microsoft-edge", "vivaldi-stable", "vivaldi")
FLATPAKS = ("com.google.Chrome", "org.chromium.Chromium", "com.brave.Browser", "com.microsoft.Edge", "com.vivaldi.Vivaldi")
FLATPAK_BINS = ("/var/lib/flatpak/exports/bin", os.path.expanduser("~/.local/share/flatpak/exports/bin"))
SETTLE = 2.0                     # a window that can't start exits within this long; one that is still running has started


def _sandboxed(path):
    """A snap or a Flatpak can't use a profile folder under a hidden folder like ~/.local/share, so those get the browser's own profile."""
    real = os.path.realpath(path)
    if "/snap/" in real or "/flatpak/" in real:
        return True
    try:                         # Ubuntu's /usr/bin/chromium-browser is a script that starts the snap
        with open(real, "rb") as f:
            head = f.read(4096)
        return head.startswith(b"#!") and b"snap" in head
    except OSError:
        return False


def find_chromium():
    """The Chromium-family browser to open the window with: (command, sandboxed), or None."""
    named = os.environ.get("SHOGGOTH_BROWSER")
    if named:
        p = shutil.which(named)
        return (p, _sandboxed(p)) if p else None
    for name in CHROMIUMS:
        p = shutil.which(name)
        if p:
            return p, _sandboxed(p)
    for d in FLATPAK_BINS:
        for app in FLATPAKS:
            p = os.path.join(d, app)
            if os.access(p, os.X_OK):
                return p, True
    return None


def chromium_args(cmd, sandboxed, url, profile):
    args = [cmd, "--app=" + url, "--no-first-run", "--no-default-browser-check"]
    if not sandboxed:
        if not os.path.isdir(profile):
            args.append("--window-size=1280,860")     # first time only: after that the browser remembers the size
        args += ["--user-data-dir=" + profile, "--class=" + WM_CLASS]
    return args


def system_python():
    """A Python outside the AppImage, for the GTK window (python3 on PATH, not the bundled one)."""
    mine = os.path.realpath(sys.executable)
    for p in (shutil.which("python3"), "/usr/bin/python3"):
        if p and os.path.realpath(p) != mine and os.access(p, os.X_OK):
            return p
    return sys.executable        # running from source: this Python may have the GTK bindings itself


def icon_path():
    """shoggoth.png: at the root of the AppImage, or in packaging/ when running from source."""
    return next((p for p in (os.path.join(HERE, "shoggoth.png"), os.path.join(HERE, "..", "packaging", "shoggoth.png"),
                             os.path.join(os.environ.get("APPDIR", ""), "shoggoth.png")) if os.path.isfile(p)), "")


def native_args(url):
    return [system_python(), "-I", os.path.join(HERE, "webview.py"), url, icon_path()]


def _env():
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    return e


def _start(args):
    """Start a window and give it a moment: True when it is running, or handed the window to a browser already open."""
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=_env(), start_new_session=True)       # it outlives a closed terminal, and Shoggoth's Ctrl+C
    except OSError:
        return False
    end = time.time() + SETTLE
    while time.time() < end:
        rc = p.poll()
        if rc is not None:
            return rc == 0       # 0: an open browser with this profile took the window over
        time.sleep(0.1)
    return True


def show(url, profile):
    """Show Shoggoth at `url`. Returns how: "app", "native" or "browser"."""
    want = os.environ.get("SHOGGOTH_WINDOW", "auto").lower()
    order = {"app": ("app", "native"), "native": ("native", "app"), "browser": ()}.get(want, ("app", "native"))
    for how in order:
        if how == "app":
            c = find_chromium()
            if c and _start(chromium_args(c[0], c[1], url, profile)):
                if not c[1]:                     # our own profile and window class: give the window the full icon
                    x11icon.watch(icon_path())
                return "app"
        elif how == "native" and _start(native_args(url)):
            return "native"
    webbrowser.open(url)
    return "browser"
