"""The model library: reading GGUF headers, sorting models into tiers, routing them to an engine, and per-engine views.

Everything here is built from synthetic files and YAML-only engines, so it doesn't depend on what is installed on the computer.
Run from the repository root:  python3 -m unittest discover tests
"""
import os
import shutil
import struct
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import gguf  # noqa: E402
import library  # noqa: E402
import modelscan  # noqa: E402
import registry  # noqa: E402

GB = 10 ** 9


def write_gguf(path, arch="gemma3", name="Test Model", file_type=15, ctx=8192, size=None, kind="model", tokens=2000, shape=None):
    """A minimal real GGUF header: general keys, the context length, a tokenizer array, and file_type AFTER the tokenizer, as Strata's files do."""
    def s(x):
        b = x.encode()
        return struct.pack("<Q", len(b)) + b

    def kv(key, t, val):
        return s(key) + struct.pack("<I", t) + val
    body = (kv("general.architecture", 8, s(arch)) + kv("general.type", 8, s(kind)) + kv("general.name", 8, s(name)) +
            kv("%s.context_length" % arch, 4, struct.pack("<I", ctx)) +
            b"".join(kv("%s.%s" % (arch, k), 4, struct.pack("<I", v)) for k, v in (shape or {}).items()) +
            kv("tokenizer.ggml.tokens", 9, struct.pack("<I", 8) + struct.pack("<Q", tokens) + b"".join(s("tok%d" % i) for i in range(tokens))) +
            kv("general.file_type", 4, struct.pack("<I", file_type)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, 6 + len(shape or {})) + body)
        if size:
            f.truncate(size)                                   # a sparse file: the size without the disk space


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "HF_HUB_CACHE")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        os.environ["HF_HUB_CACHE"] = os.path.join(self.tmp, "nohf")
        library._index.update(loaded=False, d={})
        self.lib = os.path.join(self.tmp, "lib")
        library.set_root(self.lib)
        self.user = os.path.join(self.tmp, "engines.d")
        os.makedirs(self.user)
        self.add("fast", """
            id: fast
            name: Fast engine
            api_version: 1
            tier: small-medium
            run: {mode: external}
            endpoint: {base_url: "http://127.0.0.1:1/v1"}
            models: {formats: [gguf], excluded_architectures: [qwen4exp], data_dir: "{library}/fastmodels", view: true}
            """)
        self.add("big", """
            id: big
            name: Big engine
            api_version: 1
            tier: large
            run: {mode: external}
            endpoint: {base_url: "http://127.0.0.1:2/v1"}
            models: {formats: [gguf], architectures: [qwen4exp], data_dir: "{library}/strata"}
            """)
        self.reg = registry.Registry(bundled=os.path.join(self.tmp, "none"), user=self.user).load()
        self.assertEqual(self.reg.errors, [])
        self.machine = {"ram_gb": 64, "vram_gb": 24, "best_gpu_gb": 24, "gpus": ["RTX"], "free_disk_gb": 500}

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, name, text):
        with open(os.path.join(self.user, name + ".yaml"), "w") as f:
            f.write(textwrap.dedent(text))

    def cat(self):
        return library.catalog(self.reg, self.machine)

    def by_stem(self):
        return {m["stem"]: m for m in self.cat()}


class Headers(Env):
    def test_reads_everything_even_after_a_long_tokenizer(self):
        p = os.path.join(self.tmp, "m.gguf")
        write_gguf(p, arch="qwen4exp", name="Big One", file_type=26, ctx=262144, tokens=50000)
        h = gguf.read_header(p)
        self.assertEqual((h["architecture"], h["quant"], h["context"], h["name"]), ("qwen4exp", "IQ3_S", 262144, "Big One"))

    def test_not_a_gguf(self):
        p = os.path.join(self.tmp, "x.gguf")
        with open(p, "wb") as f:
            f.write(b"not a model")
        self.assertIsNone(gguf.read_header(p))








class Catalog(Env):
    def test_routing_and_tiers(self):
        write_gguf(os.path.join(self.lib, "fastmodels", "small", "Small-Q4.gguf"), size=4 * GB)
        write_gguf(os.path.join(self.lib, "fastmodels", "mid", "Mid-Q4.gguf"), size=18 * GB)
        write_gguf(os.path.join(self.lib, "fastmodels", "huge", "Huge-Q4.gguf"), size=40 * GB)             # plain format, but very large
        write_gguf(os.path.join(self.lib, "strata", "Flash-IQ3_S-00001-of-00002.gguf"), arch="qwen4exp", file_type=26, size=1 * GB)
        write_gguf(os.path.join(self.lib, "strata", "Flash-IQ3_S-00002-of-00002.gguf"), arch="qwen4exp", file_type=26, size=1 * GB)
        c = self.by_stem()
        self.assertEqual((c["Small-Q4"]["tier"], c["Small-Q4"]["engine"]), ("small", "fast"))
        self.assertEqual((c["Mid-Q4"]["tier"], c["Mid-Q4"]["engine"]), ("medium", "fast"))
        # a plain model that is Large by size still goes to the engine that can run it
        self.assertEqual((c["Huge-Q4"]["tier"], c["Huge-Q4"]["engine"]), ("large", "fast"))
        flash = c["Flash-IQ3_S"]
        self.assertEqual((flash["tier"], flash["engine"], flash["architecture"], flash["quant"]), ("large", "big", "qwen4exp", "IQ3_S"))
        self.assertEqual(len(flash["files"]), 2)
        self.assertTrue(flash["complete"])
        self.assertEqual(flash["engines"]["fast"]["ok"], False)         # the fast engine is told it can't run it








    def test_the_same_file_in_two_places_is_one_model(self):
        write_gguf(os.path.join(self.lib, "fastmodels", "a", "Same-Q4.gguf"), size=3 * GB)
        os.makedirs(os.path.join(self.lib, "strata", "b"))
        os.symlink(os.path.join(self.lib, "fastmodels", "a", "Same-Q4.gguf"), os.path.join(self.lib, "strata", "b", "Same-Q4.gguf"))
        self.assertEqual(len([m for m in self.cat() if m["stem"] == "Same-Q4"]), 1)







class Views(Env):
    def setUp(self):
        super().setUp()
        write_gguf(os.path.join(self.lib, "fastmodels", "own", "Own-Q4.gguf"), size=2 * GB)              # the engine keeps this itself
        self.elsewhere = os.path.join(self.tmp, "other-disk")
        write_gguf(os.path.join(self.elsewhere, "Extra-Q4.gguf"), size=2 * GB)
        write_gguf(os.path.join(self.lib, "strata", "Flash-00001-of-00001.gguf"), arch="qwen4exp")
        s = __import__("store").load()
        s.setdefault("models", {})["imports"] = [{"kind": "folder", "path": self.elsewhere, "label": "Other disk"}]
        __import__("store").save(s)


    def test_its_own_stale_links_go_but_real_files_and_other_links_stay(self):
        views = library.sync_views(self.cat(), self.reg)
        v = views["fast"]
        os.remove(os.path.join(self.elsewhere, "Extra-Q4.gguf"))                    # the file it linked has gone from the library
        os.symlink("/nonexistent", os.path.join(v, "Migrated.gguf"))                # a link migrate5 made: not the view's to remove
        real = os.path.join(v, "MINE.txt")
        with open(real, "w") as f:
            f.write("keep me")
        library._index.update(loaded=False, d={})
        library.sync_views(self.cat(), self.reg)
        self.assertFalse(os.path.lexists(os.path.join(v, "Extra-Q4.gguf")))
        self.assertTrue(os.path.islink(os.path.join(v, "Migrated.gguf")))
        self.assertTrue(os.path.isfile(real))


class SpeechModelsAreNotChat(unittest.TestCase):
    """Speech models in the Hugging Face cache (canary, moonshine_streaming, a TTS on llama's architecture) are never offered for chat."""

    def test_roles(self):
        for arch, stem in [("canary", "canary-180m-flash-Q8_0"), ("moonshine_streaming", "moonshine-streaming-medium-Q8_0"),
                           ("parakeet", "nemotron-3.5-asr-streaming-0.6b-Q8_0"), ("llama", "OuteTTS-1.0-0.6B-Q8_0"), ("llama", "orpheus-3b-tts-Q4_K_M")]:
            self.assertEqual(gguf.role_of(arch, stem), "speech", stem)
        for arch, stem in [("gemma3", "gemma-3-270m-it-UD-IQ2_M"), ("qwen3", "Qwen3-4B-Instruct-2507-Q4_K_M"), ("llama", "Llama-3.2-3B-Instruct")]:
            self.assertEqual(gguf.role_of(arch, stem), "chat", stem)


if __name__ == "__main__":
    unittest.main()
