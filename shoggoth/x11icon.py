"""Shoggoth's icon on its windows under X11, where neither of its own windows gets a proper one by itself:
a Chromium app window carries only the page's 16 px favicon, and GTK 4 sets no window icon at all.

Plain Python (ctypes, zlib), so it runs in the AppImage's bundled Python as well as the system one. On Wayland, with no
X display, or when libX11 is missing, everything here quietly does nothing.
"""
import ctypes as C
import struct
import threading
import time
import zlib

WM_CLASS = "Shoggoth"
SIZES = (128, 64, 32, 16)                 # largest first: a window whose first icon is this big already has ours
_cache = {}


# ---------------------------------------------------------------- the picture
def read_png(path):
    """(width, height, RGBA bytes) of an 8-bit, non-interlaced RGB or RGBA PNG, which is what Shoggoth ships."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    i, ihdr, idat = 8, None, bytearray()
    while i < len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        i += 12 + n
    w, h, depth, ctype, _, _, interlace = ihdr
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError("unsupported PNG")
    bpp = 4 if ctype == 6 else 3
    raw, stride = zlib.decompress(bytes(idat)), w * bpp
    out, prev, p = bytearray(), bytearray(stride), 0
    for _ in range(h):
        ft, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if ft == 1:
                line[x] = (line[x] + a) & 255
            elif ft == 2:
                line[x] = (line[x] + b) & 255
            elif ft == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif ft == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += line if bpp == 4 else b"".join(bytes(line[k:k + 3]) + b"\xff" for k in range(0, stride, 3))
        prev = line
    return w, h, bytes(out)


def halve(w, h, px):
    """Half size, each pixel the alpha-weighted average of four, so edges don't go dark."""
    nw, nh, out = w // 2, h // 2, bytearray()
    for y in range(nh):
        for x in range(nw):
            r = g = b = a = 0
            for dy in (0, 1):
                for dx in (0, 1):
                    k = ((2 * y + dy) * w + 2 * x + dx) * 4
                    pa = px[k + 3]
                    r, g, b, a = r + px[k] * pa, g + px[k + 1] * pa, b + px[k + 2] * pa, a + pa
            out += bytes((r // a, g // a, b // a, a // 4)) if a else b"\0\0\0\0"
    return nw, nh, bytes(out)


def cardinals(path):
    """The icon in _NET_WM_ICON's form: width, height, then one ARGB value per pixel, for each size, largest first."""
    if path not in _cache:
        w, h, px = read_png(path)
        while w > SIZES[0]:
            w, h, px = halve(w, h, px)
        data = []
        while True:
            if w in SIZES:
                data += [w, h] + [(px[k + 3] << 24) | (px[k] << 16) | (px[k + 1] << 8) | px[k + 2] for k in range(0, len(px), 4)]
            if w <= SIZES[-1]:
                break
            w, h, px = halve(w, h, px)
        _cache[path] = data
    return _cache[path]


# ---------------------------------------------------------------- X11
_X = None
_on_error = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(lambda d, e: 0)   # a window that vanished mid-call is not fatal


def _xlib():
    global _X
    if _X is None:
        X = C.cdll.LoadLibrary("libX11.so.6")
        X.XOpenDisplay.restype = C.c_void_p
        X.XOpenDisplay.argtypes = [C.c_char_p]
        X.XInternAtom.restype = C.c_ulong
        X.XInternAtom.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
        X.XDefaultRootWindow.restype = C.c_ulong
        X.XDefaultRootWindow.argtypes = [C.c_void_p]
        X.XChangeProperty.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_ulong, C.c_int, C.c_int, C.c_void_p, C.c_int]
        X.XGetWindowProperty.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_long, C.c_long, C.c_int, C.c_ulong,
                                         C.POINTER(C.c_ulong), C.POINTER(C.c_int), C.POINTER(C.c_ulong),
                                         C.POINTER(C.c_ulong), C.POINTER(C.c_void_p)]
        X.XFree.argtypes = X.XFlush.argtypes = X.XCloseDisplay.argtypes = [C.c_void_p]
        X.XSetErrorHandler(_on_error)
        _X = X
    return _X


def _get(X, dpy, win, atom, length):
    """A window property as (bytes of 8-bit data | list of 32-bit values), or None."""
    t, f, n, left, p = C.c_ulong(), C.c_int(), C.c_ulong(), C.c_ulong(), C.c_void_p()
    if X.XGetWindowProperty(dpy, win, atom, 0, length, 0, 0, C.byref(t), C.byref(f), C.byref(n), C.byref(left), C.byref(p)) != 0 \
            or not p.value:
        return None
    try:
        if f.value == 8:
            return C.string_at(p, n.value)
        return list(C.cast(p, C.POINTER(C.c_ulong))[:n.value])        # format 32 arrives as C longs
    finally:
        X.XFree(p)


def set_icon(xid, data, display=None):
    """Put `data` (from cardinals) on window `xid`."""
    X = _xlib()
    dpy = X.XOpenDisplay(display.encode() if display else None)
    if not dpy:
        return False
    try:
        buf = (C.c_ulong * len(data))(*data)
        X.XChangeProperty(dpy, xid, X.XInternAtom(dpy, b"_NET_WM_ICON", 0), 6, 32, 0, buf, len(data))   # 6: CARDINAL, 0: replace
        X.XFlush(dpy)
        return True
    finally:
        X.XCloseDisplay(dpy)


def fix_windows(path):
    """Give every Shoggoth window that has no icon, or only a small one, the full set. Returns how many it changed,
    or None without an X display."""
    X = _xlib()
    dpy = X.XOpenDisplay(None)
    if not dpy:
        return None                                              # no X display: nothing to watch
    changed = 0
    try:
        atom = lambda name: X.XInternAtom(dpy, name, 0)          # noqa: E731
        icon_atom, class_atom = atom(b"_NET_WM_ICON"), atom(b"WM_CLASS")
        for win in _get(X, dpy, X.XDefaultRootWindow(dpy), atom(b"_NET_CLIENT_LIST"), 4096) or []:
            cls = _get(X, dpy, win, class_atom, 256)
            if not isinstance(cls, bytes) or cls.split(b"\0")[1:2] != [WM_CLASS.encode()]:
                continue
            first = _get(X, dpy, win, icon_atom, 1)
            if first and first[0] >= SIZES[1]:
                continue
            data = cardinals(path)
            buf = (C.c_ulong * len(data))(*data)
            X.XChangeProperty(dpy, win, icon_atom, 6, 32, 0, buf, len(data))
            changed += 1
        X.XFlush(dpy)
    finally:
        X.XCloseDisplay(dpy)
    return changed


_watching = threading.Lock()


def watch(path, every=2.0):
    """Keep Shoggoth's windows wearing the full icon (a reload brings the favicon back), for as long as Shoggoth runs."""
    if not path or not _watching.acquire(blocking=False):
        return

    def run():
        while True:
            try:
                if fix_windows(path) is None:
                    return
            except Exception:  # noqa: BLE001 - no X, no libX11, an odd PNG: no icon, and nothing else goes wrong
                return
            time.sleep(every)
    threading.Thread(target=run, name="x11icon", daemon=True).start()
