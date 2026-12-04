"""Shoggoth opens in a window of its own: a browser's app mode, else a GTK window, else a browser tab.
Run: python3 -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import appwindow  # noqa: E402
import x11icon  # noqa: E402


class Order(unittest.TestCase):
    def run_show(self, started, chromium=("/usr/bin/chromium", False), env=None):
        """`started`: which kinds of window start ("app", "native"). Returns (how it opened, what was tried)."""
        tried = []

        def start(args):
            kind = "app" if args[0].endswith("chromium") else "native"
            tried.append(kind)
            return kind in started
        env = dict(env or {}, SHOGGOTH_BROWSER="")
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(appwindow, "find_chromium", return_value=chromium), \
                mock.patch.object(appwindow, "_start", side_effect=start), \
                mock.patch.object(appwindow.x11icon, "watch") as self.icon_watch, \
                mock.patch.object(appwindow.webbrowser, "open") as tab:
            if "SHOGGOTH_WINDOW" not in env:
                os.environ.pop("SHOGGOTH_WINDOW", None)
            how = appwindow.show("http://127.0.0.1:1/", "/nowhere")
        return how, tried, tab.called

    def test_the_app_window_comes_first(self):
        self.assertEqual(self.run_show({"app", "native"}), ("app", ["app"], False))





    def test_nothing_works_means_a_browser_tab(self):
        self.assertEqual(self.run_show(set()), ("browser", ["app", "native"], True))








if __name__ == "__main__":
    unittest.main()
