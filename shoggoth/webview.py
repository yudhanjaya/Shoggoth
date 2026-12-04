"""Shoggoth in a GTK window with WebKit, for computers without a Chromium-family browser.

Run by appwindow.py with the system Python (it has the GTK bindings): webview.py <url> [icon]. Uses WebKitGTK 4.1 or 4.0
with GTK 3, or else WebKitGTK 6.0 with GTK 4 (newer GNOME systems may only have that one). SHOGGOTH_WEBKIT=6 tries 6.0
first. Exits with 3 when none of them is there, so Shoggoth falls back to a browser tab.
"""
import os
import sys

NO_WINDOW = 3


def load():
    """(Gtk, WebKit, GTK major version) for the first WebKitGTK that is installed. GTK 3 and 4 can't share a process,
    so the choice is made once, before anything is imported."""
    try:
        import gi
    except ImportError:
        sys.exit(NO_WINDOW)
    tries = [("4.1", 3), ("4.0", 3), ("6.0", 4)]
    if os.environ.get("SHOGGOTH_WEBKIT") == "6":
        tries = tries[2:] + tries[:2]
    for webkit, gtk in tries:
        try:
            gi.require_version("WebKit" if webkit == "6.0" else "WebKit2", webkit)
            gi.require_version("Gtk", "%d.0" % gtk)
        except ValueError:
            continue
        try:
            from gi.repository import Gtk
            if webkit == "6.0":
                from gi.repository import WebKit
            else:
                from gi.repository import WebKit2 as WebKit
            return Gtk, WebKit, gtk
        except ImportError:
            sys.exit(NO_WINDOW)     # a version was chosen and failed to load: gi can't take another one in this process
    sys.exit(NO_WINDOW)


def downloads_folder(GLib, suggested):
    folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~")
    base, ext = os.path.splitext(os.path.basename(suggested or "") or "download")
    path, n = os.path.join(folder, base + ext), 1
    while os.path.exists(path):
        path, n = os.path.join(folder, "%s (%d)%s" % (base, n, ext)), n + 1
    return path


def x11_icon(win, icon):
    """GTK 4 never sets an X11 window icon (the taskbar is meant to find it through the desktop file, which a bare AppImage
    hasn't installed), so set it ourselves, as GTK 3 does. Nothing happens on Wayland, which has no window icons."""
    try:
        import gi
        gi.require_version("GdkX11", "4.0")
        from gi.repository import GdkX11
        surface = win.get_surface()
        if isinstance(surface, GdkX11.X11Surface):
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I leaves this folder off the path
            import x11icon
            x11icon.set_icon(surface.get_xid(), x11icon.cardinals(icon), surface.get_display().get_name())
    except Exception:  # noqa: BLE001 - an icon is never worth stopping the window over
        pass


def main(url, icon=""):
    Gtk, WebKit, gtk = load()
    from gi.repository import Gdk, Gio, GLib

    # Before GTK starts: the window class, matching StartupWMClass in shoggoth.desktop. GTK 4 makes both halves of it from the
    # program name; GTK 3 takes the class separately.
    GLib.set_prgname("Shoggoth" if gtk == 4 else "shoggoth")
    GLib.set_application_name("Shoggoth")
    if gtk == 3:
        Gdk.set_program_class("Shoggoth")
        ok = Gtk.init_check(sys.argv[:1])[0]
    else:
        ok = Gtk.init_check()
    if not ok:                                  # no display
        sys.exit(NO_WINDOW)
    origin = url.split("/")[0] + "//" + url.split("/")[2]
    loop = GLib.MainLoop()

    win = Gtk.Window(title="Shoggoth")
    win.set_default_size(1280, 860)
    view = WebKit.WebView()
    view.get_settings().set_enable_developer_extras(True)
    if icon and os.path.isfile(icon):
        if gtk == 3:
            win.set_icon_from_file(icon)
        else:                                   # GTK 4 takes icons by name only: let it find shoggoth.png next to the given one
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.dirname(icon))
            win.set_icon_name(os.path.splitext(os.path.basename(icon))[0])

    PD = WebKit.PolicyDecisionType

    def decide(_view, decision, kind):
        """Links to other sites open in the default browser; Shoggoth's own pages stay here."""
        if kind in (PD.NAVIGATION_ACTION, PD.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri.startswith(("http://", "https://")) and not uri.startswith(origin):
                try:
                    Gio.AppInfo.launch_default_for_uri(uri, None)
                except GLib.Error:
                    pass
                decision.ignore()
                return True
            if kind == PD.NEW_WINDOW_ACTION:
                view.load_uri(uri)
                decision.ignore()
                return True
        if kind == PD.RESPONSE and not decision.is_mime_type_supported():
            decision.download()
            return True
        return False

    def download_started(_source, download):
        def destination(d, suggested):
            path = downloads_folder(GLib, suggested)
            d.set_destination(path if gtk == 4 else GLib.filename_to_uri(path, None))   # 6.0 takes a path, 4.x a URI
            return True
        download.connect("decide-destination", destination)

    view.connect("decide-policy", decide)
    (view.get_network_session() if gtk == 4 else view.get_context()).connect("download-started", download_started)

    def closing(*_):
        """Unload the page before going, so it tells Shoggoth the window closed (WebKit drops it without `pagehide` otherwise)."""
        if getattr(closing, "done", False):
            return True
        closing.done = True
        win.set_visible(False)
        view.connect("load-changed", lambda _v, ev: ev == WebKit.LoadEvent.FINISHED and loop.quit())
        view.load_uri("about:blank")
        GLib.timeout_add(1500, loop.quit)       # never hang around if the page doesn't go quietly
        return True

    view.connect("close", closing)
    if gtk == 3:
        win.add(view)
        win.connect("delete-event", closing)
        win.show_all()
    else:
        win.set_child(view)
        win.connect("close-request", closing)
        win.present()
        if icon and os.path.isfile(icon):
            x11_icon(win, icon)
    view.load_uri(url)
    loop.run()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
