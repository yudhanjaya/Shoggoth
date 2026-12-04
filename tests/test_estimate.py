"""The memory estimate: what the conversation costs per model shape and cache type. Run: python3 -m unittest discover tests"""
import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import gguf  # noqa: E402
import library  # noqa: E402
import modelmeta  # noqa: E402
import enginebase  # noqa: E402
import store  # noqa: E402

CTX = 32768


def attn_of(arch, **kv):
    return gguf._attention({"%s.%s" % (arch, k.replace("__", ".")): v for k, v in kv.items()}, arch)










class Provider:
    """Just enough of an engine for fit(): the rules live on enginebase.Base."""
    id = "x"
    need_gb = enginebase.Base.need_gb
    fit = enginebase.Base.fit


GB = 1e9
TEN_GB = {"best_gpu_gb": 10, "vram_gb": 10, "ram_gb": 64, "gpus": ["card"]}
SMALL_BOX = {"best_gpu_gb": 8, "vram_gb": 8, "ram_gb": 16, "gpus": ["card"]}


def dense(size_gb, top=131072):
    """A 24-layer model with 4 key/value heads of 128 per layer."""
    return {"size_bytes": int(size_gb * GB), "context": top, "attn": {"layers": 24, "kv_heads": 4, "dk": 128, "dv": 128}, "ids": {"x": "m"}}


def experts(size_gb, share=0.9, top=262144):
    e = dense(size_gb, top)
    e.update(experts=128, expert_share=share, attn={"layers": 40, "kv_heads": 2, "dk": 128, "dv": 128})
    return e


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        s = store.load()
        s["chat"] = {"ctx": "auto"}
        store.save(s)
        modelmeta.update("m", cache_type="q8_0")                # what a llama.cpp load uses; the stand-in engine has no preset

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pick(self, e, machine, preset_id=None):
        return library.pick_context(e, machine, Provider(), preset_id)


class AutoContext(Isolated):




    def test_nothing_fits_still_answers(self):
        self.assertEqual(self.pick(dense(30), SMALL_BOX)["ctx"], 16384)













class DisplayHeadroom(Isolated):
    """A computer with one graphics card usually drives the screen with it too: the fit rules and the automatic context always leave
    enginebase.DISPLAY_HEADROOM_GB of it free, even where 10% of the card would be less."""

    def card(self, gb, ram=16):
        return {"best_gpu_gb": gb, "vram_gb": gb, "ram_gb": ram, "gpus": ["card"]}

    def test_the_margin_is_800_mb(self):
        self.assertEqual(enginebase.DISPLAY_HEADROOM_GB, 0.8)

    def test_small_cards_keep_the_margin(self):
        for gb in (2, 4, 6, 8, 10, 24):
            with self.subTest(gb=gb):
                self.assertGreaterEqual(gb - enginebase.gpu_room(self.card(gb)), 0.8 - 1e-9)

    def test_the_margin_wins_over_ten_percent_on_a_small_card(self):
        self.assertAlmostEqual(enginebase.gpu_room(self.card(4)), 3.2)
        self.assertAlmostEqual(enginebase.gpu_room(self.card(8)), 7.2)        # 10% of 8 GB is the same 800 MB
        self.assertAlmostEqual(enginebase.gpu_room(self.card(24)), 21.6)      # on a big card 10% is more, and stays
        self.assertEqual(enginebase.gpu_room(self.card(0.5)), 0.0)

    def test_several_cards_keep_it_once(self):
        two = {"best_gpu_gb": 3, "vram_gb": 6, "ram_gb": 16, "gpus": ["a", "b"]}
        self.assertAlmostEqual(enginebase.gpu_room(two), 5.2)

    def test_fits_stops_short_of_the_margin(self):
        e = {"size_bytes": int(3.0 / 1.1 * GB), "ids": {"x": "m"}}             # needs 3.0 GB, 0.4 of it inside 10% of a 4 GB card
        self.assertEqual(Provider().fit(e, self.card(4))[0], "fits")
        e["size_bytes"] = int(3.4 / 1.1 * GB)                                   # 3.4 GB: under 90%, but leaves only 600 MB
        self.assertNotEqual(Provider().fit(e, self.card(4))[0], "fits")

    def test_tight_counts_the_margin_too(self):
        e = {"size_bytes": int(3.4 / 1.1 * GB), "ids": {"x": "m"}}
        self.assertEqual(Provider().fit(e, self.card(4, ram=0))[0], "no")      # 3.6 GB would have been "tight" without the margin
        self.assertEqual(Provider().fit(e, self.card(4, ram=2))[0], "tight")

    def test_automatic_context_on_an_8_gb_card_leaves_800_mb(self):
        for size in (2, 4, 5, 6):
            with self.subTest(size_gb=size):
                e = dense(size)
                r = self.pick(e, SMALL_BOX)
                need = Provider().need_gb(dict(e, kv_gb=r["kv_gb"]))
                self.assertLessEqual(need, 8 - 0.8, "picked %dk, which needs %.1f GB" % (r["ctx"] // 1024, need))

    def test_automatic_context_on_a_6_gb_card_is_held_back_by_the_margin(self):
        e = dense(4)                          # 4.4 GB of model; 32k of cache brings it to 5.3 GB, inside 90% of 6 GB but past the margin
        r = self.pick(e, self.card(6))
        self.assertLessEqual(Provider().need_gb(dict(e, kv_gb=r["kv_gb"])), 6 - 0.8)
        self.assertEqual(r["ctx"], 16384)



if __name__ == "__main__":
    unittest.main()


class HeadroomInPresets(Isolated):
    """"Leave N GB free" reaches llama.cpp: fit and fit-target in the model's presets section, for the next load."""

    def section(self, pid="m"):
        import llamacpp
        return llamacpp.read_presets().get(pid) or {}

    def test_the_setting_lands_in_the_model_s_section(self):
        modelmeta.update("m", headroom_gb=2)
        self.pick(dense(4), TEN_GB, preset_id="m")
        sec = self.section()
        self.assertEqual((sec.get("fit"), sec.get("fit-target")), ("on", "2048"))
        self.assertIn("ctx-size", sec, "the automatic context window went missing")

    def test_it_follows_changes_and_goes_at_none(self):
        modelmeta.update("m", headroom_gb=1.5)
        self.pick(dense(4), TEN_GB, preset_id="m")
        self.assertEqual(self.section().get("fit-target"), "1536")
        for off in (0, None):
            modelmeta.update("m", headroom_gb=1)
            self.pick(dense(4), TEN_GB, preset_id="m")
            modelmeta.update("m", headroom_gb=off)
            self.pick(dense(4), TEN_GB, preset_id="m")
            sec = self.section()
            self.assertNotIn("fit", sec, off)
            self.assertNotIn("fit-target", sec, off)
            self.assertIn("ctx-size", sec)

    def test_the_page_s_id_finds_the_llama_cpp_section(self):
        # the Models page saves the setting under the library's id; presets.ini is keyed by llama.cpp's
        e = dict(dense(4), id="lib-key")
        modelmeta.update("lib-key", headroom_gb=3)
        self.pick(e, TEN_GB, preset_id="m")
        self.assertEqual(self.section("m").get("fit-target"), "3072")
        self.assertEqual(self.section("lib-key"), {})

    def test_a_chosen_context_still_gets_the_headroom(self):
        s = store.load()
        s["chat"] = {"ctx": 16384}
        store.save(s)
        modelmeta.update("m", headroom_gb=2)
        self.pick(dense(4), TEN_GB, preset_id="m")
        self.assertEqual(self.section().get("fit-target"), "2048")

    def test_saving_reloads_a_running_router(self):
        from unittest import mock
        import llamacpp
        with mock.patch.object(library, "catalog") as cat, mock.patch.object(llamacpp, "running", return_value=True), \
             mock.patch.object(llamacpp, "reload") as reload:
            library.apply_headroom()
        cat.assert_called_once_with()
        reload.assert_called_once_with()
