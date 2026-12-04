#!/usr/bin/env python3
"""A stand-in for llama.cpp's llama-server in router mode, for screenshots only. Shoggoth starts it like the real thing
(packaging/dev/screenshots/run.sh installs it as a build). It answers what Shoggoth asks a router: --version, --list-devices,
/health, /models, /v1/models (with the API key), /models/load and /models/unload, /metrics and /slots. It never runs a model:
the stand-in Pi (demo_pi.py) does the talking."""
import http.server
import json
import subprocess
import sys
import time

CTX = "131072"


def arg(name, default=""):
    a = sys.argv
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default


def _models():
    """Like the real router: one model per .gguf in --models-dir (Shoggoth's view of the library), the first Gemma loaded."""
    import os
    d = arg("--models-dir")
    names = sorted(f[:-5] for f in (os.listdir(d) if d and os.path.isdir(d) else []) if f.endswith(".gguf") and not f.startswith("mmproj"))
    return names or ["Gemma-4-12B-it-MTP-GGUF"]


MODELS = []
LOADED = set()


if "--version" in sys.argv:
    print("version: 9999 (build b9999, commit screenshot)")
    sys.exit(0)
if "--list-devices" in sys.argv:
    print("Available devices:")
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        for i, line in enumerate(l for l in out.splitlines() if l.strip()):
            name, total, free = [x.strip() for x in line.split(",")]
            print("  CUDA%d: %s (%s MiB, %s MiB free)" % (i, name, total, free))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    sys.exit(0)

PORT = int(arg("--port", "13399"))
KEY = ""
try:
    with open(arg("--api-key-file")) as f:
        KEY = f.read().strip()
except OSError:
    pass


def entry(mid):
    on = mid in LOADED
    return {"id": mid, "object": "model", "path": "/models/%s.gguf" % mid,
            "status": {"value": "loaded" if on else "unloaded", "args": ["--ctx-size", CTX] if on else [], "failed": False},
            "architecture": {"input_modalities": ["text", "image"] if "Gemma" in mid else ["text"]}}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def authed(self):
        return not KEY or self.headers.get("Authorization", "") == "Bearer " + KEY

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/health", "/v1/health"):
            return self.send(200, {"status": "ok"})
        if not self.authed():
            return self.send(401, {"error": {"message": "Invalid API Key"}})
        if p in ("/models", "/v1/models"):
            if not MODELS:
                MODELS.extend(_models())
                LOADED.add(next((m for m in MODELS if "gemma" in m.lower()), MODELS[0]))
            return self.send(200, {"object": "list", "data": [entry(m) for m in MODELS]})
        if p == "/metrics":
            return self.send(200, b"llamacpp:prompt_tokens_total 18432\nllamacpp:tokens_predicted_total 6120\n", "text/plain")
        if p == "/slots":
            return self.send(200, [{"id": 0, "is_processing": False}])
        return self.send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.authed():
            return self.send(401, {"error": {"message": "Invalid API Key"}})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        p = self.path.split("?")[0]
        if p == "/models/load":
            LOADED.clear()
            LOADED.add(body.get("model", ""))
            return self.send(200, {"success": True})
        if p == "/models/unload":
            LOADED.discard(body.get("model", ""))
            return self.send(200, {"success": True})
        if p in ("/v1/chat/completions", "/chat/completions") and body.get("stream"):
            # a slow stream, so the Server page has a request in flight to show
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            mid = body.get("model", MODELS[0])
            try:
                for i in range(int(body.get("demo_tokens") or 40)):
                    chunk = {"id": "x", "object": "chat.completion.chunk", "model": mid,
                             "choices": [{"index": 0, "delta": {"content": "word "}, "finish_reason": None}]}
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.flush()
                    time.sleep(0.25)
                end = {"id": "x", "object": "chat.completion.chunk", "model": mid, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 412, "completion_tokens": 40, "total_tokens": 452}}
                self.wfile.write(b"data: " + json.dumps(end).encode() + b"\n\ndata: [DONE]\n\n")
            except OSError:
                pass
            return
        if p in ("/v1/chat/completions", "/chat/completions"):
            return self.send(200, {"id": "x", "object": "chat.completion", "model": body.get("model", MODELS[0]),
                                   "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Hello from the stand-in."}}],
                                   "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}})
        return self.send(404, {"error": {"message": "not found"}})


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
