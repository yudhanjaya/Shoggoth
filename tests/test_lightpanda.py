"""Lightpanda: where it is found, how it is downloaded and updated, and how a page is read through it. Nothing here
touches the network: GitHub is faked with the saved release answer and the reader is a shell script that logs how it was
run. Run: python3 -W ignore -m unittest tests.test_lightpanda -v"""
import io
import contextlib
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import lightpanda  # noqa: E402

with open(os.path.join(HERE, "fixtures", "lightpanda-release.json"), encoding="utf8") as f:
    RELEASE = json.load(f)

FAKE = """#!/bin/sh
# A stand-in for Lightpanda: logs every run with its environment, then prints what the test needs.
if [ "$1" = "version" ]; then
  printf 'version TELEMETRY=%s COREDUMP=%s\\n' "$LIGHTPANDA_DISABLE_TELEMETRY" "$LIGHTPANDA_DISABLE_CORE_DUMP" >> "${FAKE_LOG:-/dev/null}"
  echo "${FAKE_VERSION:-1.2.3}"
  exit 0
fi
printf 'fetch TELEMETRY=%s COREDUMP=%s\\n' "$LIGHTPANDA_DISABLE_TELEMETRY" "$LIGHTPANDA_DISABLE_CORE_DUMP" >> "${FAKE_LOG:-/dev/null}"
case "$*" in
  *robots-blocked*)
    printf '\\n# Navigation failed\\n\\nReason: RobotsBlocked\\n'
    exit 1 ;;
  *sleep*)
    sleep "${FAKE_SLEEP:-30}" ;;
esac
if [ "$FAKE_BIG" = "1" ]; then
  head -c 100000 /dev/zero | tr '\\0' 'x'
fi
printf '# Fake Page\\n\\nTELEMETRY=%s COREDUMP=%s ARGS=%s\\n' "$LIGHTPANDA_DISABLE_TELEMETRY" "$LIGHTPANDA_DISABLE_CORE_DUMP" "$*"
"""

PDFTOTEXT = """#!/bin/sh
# A stand-in for pdftotext: ignores its input and prints text.
echo "Text from the PDF."
"""


class Resp(io.BytesIO):
    """A fake urllib answer: a body plus headers."""

    def __init__(self, body=b"", headers=None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def serve(api=RELEASE, payload=b"not really lightpanda", ctype="text/html"):
    """Fake the network: the GitHub API URL answers with `api`, every other URL with `payload`."""
    def urlopen(req, timeout=None):
        if "api.github.com" in req.full_url:
            return Resp(json.dumps(api).encode(), {"Content-Type": "application/json"})
        return Resp(payload, {"Content-Type": ctype, "Content-Length": str(len(payload))})
    return _both(mock.patch.object(lightpanda.urllib.request, "urlopen", urlopen),
                 mock.patch.object(lightpanda, "_open_public", urlopen))     # the opener that refuses redirects onto this computer


@contextlib.contextmanager
def _both(a, b):
    with a, b:
        yield


def release_for(payload):
    """The saved release answer with every digest pointing at `payload`, as GitHub would publish it."""
    api = json.loads(json.dumps(RELEASE))
    for a in api["assets"]:
        a["digest"] = "sha256:" + hashlib.sha256(payload).hexdigest()
    return api


def public_dns():
    """Every host resolves to a public address, so no test asks a real name server."""
    def getaddrinfo(host, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    return mock.patch.object(lightpanda.socket, "getaddrinfo", getaddrinfo)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_LIGHTPANDA", "PATH", "FAKE_LOG", "FAKE_VERSION", "FAKE_BIG", "FAKE_SLEEP")}
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        os.environ.pop("SHOGGOTH_LIGHTPANDA", None)
        os.environ.pop("FAKE_LOG", None)
        os.environ.pop("FAKE_BIG", None)
        self._path = os.environ["PATH"]
        self._on = list(lightpanda.on_installed)
        lightpanda.on_installed.clear()
        lightpanda.UPD.update(state="idle", bytes=0, total=0, version=None, error=None)
        lightpanda._rel = None
        lightpanda._vcache.clear()

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        lightpanda.on_installed[:] = self._on
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, name="lightpanda", version=None):
        """A fake reader binary, always called lightpanda, in its own folder; returns its path."""
        d = os.path.join(self.tmp, name + "-dir")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "lightpanda")
        with open(p, "w") as f:
            f.write(FAKE)
        os.chmod(p, 0o755)
        if version:
            os.environ["FAKE_VERSION"] = version
        return p

    def wait(self, secs=15):
        deadline = time.time() + secs
        while time.time() < deadline and lightpanda.UPD["state"] not in ("done", "error"):
            time.sleep(0.02)






class Install(Base):
    def test_install_checks_the_sha256(self):
        root = lightpanda.root()
        with serve(payload=b"tampered bytes"):
            self.assertTrue(lightpanda.start_install())
            self.wait()
        self.assertEqual(lightpanda.UPD["state"], "error")
        self.assertIn("checksum", lightpanda.UPD["error"].lower())
        self.assertEqual(os.listdir(root) if os.path.isdir(root) else [], [], "nothing left behind")






class Read(Base):
    def test_read_refuses_local_and_lan_addresses(self):
        fake = self.fake()
        log = os.path.join(self.tmp, "runs.log")
        os.environ["SHOGGOTH_LIGHTPANDA"] = fake
        os.environ["FAKE_LOG"] = log

        def getaddrinfo(host, *a, **k):
            canned = {"localhost": "127.0.0.1", "host.lan": "192.168.1.5"}
            ip = canned.get(host, host)
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            addr = (ip, 0, 0, 0) if fam is socket.AF_INET6 else (ip, 0)
            return [(fam, socket.SOCK_STREAM, 6, "", addr)]

        blocked = [  # (url, expected code)
            ("http://127.0.0.1:8080/", "local"), ("http://localhost/", "local"), ("http://192.168.1.5/", "local"),
            ("http://10.0.0.1/", "local"), ("http://169.254.169.254/", "local"), ("http://[::1]/", "local"),
            ("http://host.lan/", "local"), ("file:///etc/passwd", "refused"), ("ftp://example.org/x", "refused")]
        with mock.patch.object(lightpanda.socket, "getaddrinfo", getaddrinfo):
            for url, code in blocked:
                with self.assertRaises(lightpanda.ReadError) as e:
                    lightpanda.read(url)
                self.assertEqual(e.exception.code, code, url)
        self.assertFalse(os.path.exists(log), "the reader binary was never started")

    def test_read_refuses_carrier_grade_nat_and_redirects_home(self):
        os.environ["SHOGGOTH_LIGHTPANDA"] = self.fake()

        def getaddrinfo(host, *a, **k):
            ip = {"tail.example": "100.101.102.103", "evil.example": "93.184.216.34", "localhost": "127.0.0.1"}.get(host, host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

        with mock.patch.object(lightpanda.socket, "getaddrinfo", getaddrinfo):
            with self.assertRaises(lightpanda.ReadError) as e:
                lightpanda.read("http://tail.example/")
            self.assertEqual(e.exception.code, "local")
            h = lightpanda._PublicOnly()
            req = lightpanda.urllib.request.Request("http://evil.example/paper.pdf")
            with self.assertRaises(lightpanda.ReadError) as e:
                h.redirect_request(req, None, 302, "Found", {}, "http://localhost:8080/ui/token")
            self.assertEqual(e.exception.code, "local")
            self.assertIsNotNone(h.redirect_request(req, None, 302, "Found", {}, "http://evil.example/other.pdf"))











if __name__ == "__main__":
    unittest.main()
