"""Hooking up an engine by hand: the Test button's chats and tool probes, saving the connection, and the definition that makes the
scan recognise it next time. Fake servers only. Run from the repository root: python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import custom  # noqa: E402
import engines  # noqa: E402
import connections  # noqa: E402
import store  # noqa: E402

REPLY = {"choices": [{"message": {"role": "assistant", "content": "ready"}}]}
TOOL_CALL = {"choices": [{"message": {"role": "assistant", "content": None,
                                      "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "shoggoth_time", "arguments": "{}"}}]}}]}
ANTHROPIC = {"content": [{"type": "text", "text": "ready"}], "role": "assistant"}
ANTHROPIC_TOOL = {"content": [{"type": "tool_use", "id": "t1", "name": "shoggoth_time", "input": {}}], "role": "assistant"}
RESPONSES = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "ready"}]}], "output_text": "ready"}
RESPONSES_TOOL = {"output": [{"type": "function_call", "name": "shoggoth_time", "arguments": "{}"}]}
GEMINI = {"candidates": [{"content": {"parts": [{"text": "ready"}]}}]}
GEMINI_TOOL = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "shoggoth_time", "args": {}}}]}}]}
OLLAMA = {"message": {"role": "assistant", "content": "ready"}}
OLLAMA_TOOL = {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "shoggoth_time", "arguments": {}}}]}}


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)


def fake(replies, models=("m1",), status=200, tools_status=200):
    """A server that answers /v1/models and every chat path with `replies` (first reply for a chat, the tool one when tools are offered)."""
    class H(BaseHTTPRequestHandler):
        seen = []

        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/").endswith("/models") or self.path == "/api/tags":
                if status >= 400:
                    return self._send(status, {"error": {"message": "no"}})
                if self.path == "/api/tags":
                    return self._send(200, {"models": [{"name": m} for m in models]})
                return self._send(200, {"data": [{"id": m} for m in models]})
            return self._send(404, {})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            H.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
            offers = bool(body.get("tools") or body.get("tool_choice"))
            if offers and tools_status != 200:
                return self._send(tools_status, {"error": {"message": "tools are not supported"}})
            table = dict(replies)
            key = "tools" if offers else "chat"
            out = table.get(key, {})
            return self._send(out.get("status", 200), out.get("body", {}))
    H.seen = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1], (lambda: (srv.shutdown(), srv.server_close())), H


class Probing(Env):
    def test_an_openai_server_that_chats_and_calls_tools(self):
        url, stop, _ = fake({"chat": {"body": REPLY}, "tools": {"body": TOOL_CALL}})
        try:
            r = custom.probe(url)
        finally:
            stop()
        self.assertTrue(r["ok"])
        self.assertEqual((r["chat"], r["tools"]), (True, True))
        self.assertIn("Chat works", r["message"])
        self.assertIn("Tool calls work", r["message"])












class Saving(Env):

    def test_the_key_never_leaves_the_server(self):
        url, stop, _ = fake({})
        try:
            r = custom.save(url, key="sk-abcd1234efgh5678", name="With a key")
        finally:
            stop()
        self.assertNotIn("sk-abcd1234efgh5678", json.dumps(r))
        self.assertNotIn("sk-abcd1234efgh5678", json.dumps(connections.public()))
        self.assertEqual(connections.public()[0]["key_hint"], "5678")


    def test_the_definition_goes_through_the_validator_and_carries_no_command(self):
        url, stop, _ = fake({})
        try:
            r = custom.save(url, name="Mine", remember=True)
        finally:
            stop()
        path = os.path.join(engines.user_dir(), r["file"] + ".yaml")
        text = open(path, encoding="utf8").read()
        for word in ("start:", "command", "run:", "install:"):
            self.assertNotIn(word, text)
        d = engines.by_id(r["file"])                       # it loads back as an engine Shoggoth knows by name, at that address
        self.assertEqual((d["url"], d["runs"]), (connections.normalise(url), False))








if __name__ == "__main__":
    unittest.main()
