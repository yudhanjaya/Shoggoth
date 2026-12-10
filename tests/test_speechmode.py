"""Speech mode: the settings, the six languages, the setup steps, the speaking worker and its door.

No network and no real engine: downloads come from file:// URLs and the setup actions are mocked. Pocket TTS itself is
checked by hand (docs/TESTING.md). Shoggoth no longer listens; what the 5.0 betas downloaded to listen with must go.
"""
import hashlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))
import speechmode  # noqa: E402
import store  # noqa: E402



def wav(rate=16000, seconds=0.2, channels=1, value=0):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * channels * int(rate * seconds))
    return b.getvalue()


def wait_until(done, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if done():
            return True
        time.sleep(0.05)
    return False


class Profile(unittest.TestCase):
    """Every test gets its own data and config folders."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"SHOGGOTH_DATA_DIR": os.path.join(self.tmp.name, "data"),
                                                "SHOGGOTH_CONFIG_DIR": os.path.join(self.tmp.name, "cfg"), "LANG": "C"})
        self.env.start()
        speechmode._setup.update(steps=[], thread=None, cancel=None, error=None)

    def tearDown(self):
        t = speechmode._setup["thread"]
        if t:
            speechmode.cancel()
            t.join(5)
        speechmode.stop()
        self.env.stop()
        self.tmp.cleanup()

    def turn_on(self):
        store.update(lambda st: st.setdefault("speechmode", {}).update(enabled=True))


class Languages(Profile):

    def test_six_languages(self):
        self.assertEqual([l["code"] for l in speechmode.languages()], ["en", "fr", "de", "it", "es", "nl"])
        for code in ("pt", "pl", "auto", "ru", ""):
            self.assertFalse(speechmode.knows_lang(code), code)

    def test_every_language_has_a_voice_and_a_pocket_name(self):
        for code in speechmode.CODES:
            self.assertIn(speechmode.DEFAULT_VOICES[code], speechmode.VOICES)
            self.assertIn(code, speechmode.SAMPLE_TEXT)
        self.assertEqual(speechmode.POCKET_LANG["de"], "german")

    def test_the_locale_picks_the_start(self):
        with mock.patch.dict(os.environ, {"LANG": "fr_FR.UTF-8"}):
            self.assertEqual(speechmode.default_lang(), "fr")
        with mock.patch.dict(os.environ, {"LANG": "pt_BR.UTF-8", "LC_ALL": "", "LC_MESSAGES": ""}):
            self.assertEqual(speechmode.default_lang(), "en")

    def test_voices_for_the_page(self):
        v = speechmode.voices()
        self.assertEqual(len(v["voices"]), len(speechmode.VOICES))
        alba = next(x for x in v["voices"] if x["key"] == "alba")
        self.assertEqual((alba["name"], alba["made_for"]), ("Alba", "en"))
        self.assertEqual(next(x for x in v["voices"] if x["key"] == "bill_boerst")["name"], "Bill Boerst")


class Settings(Profile):

    def test_defaults(self):
        c = speechmode._cfg()
        self.assertEqual(c, {"out_lang": "en", "voice": "alba", "answers": "always", "speed": 1.0})

    def test_settings_from_when_shoggoth_listened_carry_over(self):
        # the language you spoke was the answer language unless another was picked; "read when I talk" can't happen now
        store.update(lambda st: st.setdefault("speechmode", {}).update(lang="de", talk="handsfree", answers="talk"))
        c = speechmode._cfg()
        self.assertEqual((c["out_lang"], c["voice"], c["answers"]), ("de", "juergen", "always"))
        self.assertNotIn("talk", c)
        store.update(lambda st: st["speechmode"].update(answers="never"))
        self.assertEqual(speechmode._cfg()["answers"], "never")

    def test_wrong_values_go_back_to_defaults(self):
        store.update(lambda st: st.setdefault("speechmode", {}).update(lang="pt", out_lang="ru", voice="lessac", speed=9))
        c = speechmode._cfg()
        self.assertEqual((c["out_lang"], c["voice"], c["speed"]), ("en", "alba", 1.0))

    def test_set_config_validates(self):
        for bad in ({"lang": "fr"}, {"out_lang": "pl"}, {"voice": "en_US-lessac-medium"}, {"talk": "handsfree"},
                    {"answers": "talk"}, {"answers": "sometimes"}, {"speed": 3}, {"speaker": 2}, {}):
            with self.assertRaises(speechmode.SpeechModeError, msg=bad) as c:
                speechmode.set_config(**bad)
            self.assertEqual(c.exception.status, 400)
        speechmode.set_config(out_lang="it", voice="marius", speed=1.5, answers="never")
        c = speechmode._cfg()
        self.assertEqual((c["out_lang"], c["voice"], c["speed"], c["answers"]), ("it", "marius", 1.5, "never"))

    def test_a_new_answer_language_downloads_when_speech_is_on(self):
        self.turn_on()
        ran = threading.Event()
        with mock.patch.object(speechmode, "pocket_ready", return_value=True), \
             mock.patch.object(speechmode, "lang_ready", return_value=False), \
             mock.patch.object(speechmode, "_action_lang", return_value=lambda cancel, step: ran.set()):
            speechmode.set_config(out_lang="es")
            self.assertTrue(ran.wait(5))
        self.assertEqual([s["id"] for s in speechmode._setup["steps"]], ["lang-es"])


class Download(Profile):

    def source(self, data):
        p = os.path.join(self.tmp.name, "src.bin")
        with open(p, "wb") as f:
            f.write(data)
        return "file://" + p

    def test_a_good_download_lands_and_ticks(self):
        data = b"pocket" * 1000
        dest = os.path.join(self.tmp.name, "out", "x.bin")
        seen = []
        speechmode._download(self.source(data), dest, len(data), hashlib.sha256(data).hexdigest(), tick=seen.append)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(seen[-1], len(data))
        self.assertFalse(os.path.exists(dest + ".part"))

    def test_a_wrong_checksum_or_size_deletes_the_part_and_says_so(self):
        data = b"parakeet" * 100
        dest = os.path.join(self.tmp.name, "out", "x.bin")
        with self.assertRaises(RuntimeError) as c:
            speechmode._download(self.source(data), dest, len(data), "0" * 64)
        self.assertIn("checksum", str(c.exception))
        with self.assertRaises(RuntimeError) as c:
            speechmode._download(self.source(data), dest, len(data) - 1, hashlib.sha256(data).hexdigest())
        self.assertIn("larger than expected", str(c.exception))
        self.assertFalse(os.path.exists(dest) or os.path.exists(dest + ".part"))


class Steps(Profile):

    def patched(self, ready, actions):
        ps = [mock.patch.object(speechmode, n, return_value=ready.get(n, False))
              for n in ("pocket_ready", "lang_ready")]
        ps += [mock.patch.object(speechmode, n, a) for n, a in actions.items()]
        return ps

    def run_with(self, ready, actions):
        ps = self.patched(ready, actions)
        for p in ps:
            p.start()
        try:
            self.assertTrue(speechmode.start_enable())
            self.assertTrue(wait_until(lambda: not speechmode.busy()))
        finally:
            for p in ps:
                p.stop()
        return speechmode.status()

    def test_steps_skip_what_is_already_there_and_turn_it_on(self):
        calls = []
        acts = {"_action_lang": lambda code: (lambda c, s: calls.append("lang-" + code))}
        st = self.run_with({"pocket_ready": True}, acts)
        self.assertEqual(calls, ["lang-en"])
        self.assertEqual([(s["id"], s["state"]) for s in st["steps"]], [("pocket", "done"), ("lang-en", "done")])
        self.assertTrue(speechmode.enabled())

    def test_a_failed_step_is_the_error_the_page_shows(self):
        def boom(c, s):
            raise RuntimeError("Hugging Face is down.")
        st = self.run_with({}, {"_action_pocket": boom})
        self.assertEqual(st["error"], "Hugging Face is down.")
        self.assertEqual([s["state"] for s in st["steps"]], ["failed", "waiting"])
        self.assertFalse(speechmode.enabled())

    def test_a_second_call_while_running_is_refused(self):
        gate = threading.Event()
        ps = self.patched({}, {"_action_pocket": lambda c, s: gate.wait(5)})
        for p in ps:
            p.start()
        try:
            self.assertTrue(speechmode.start_enable())
            self.assertFalse(speechmode.start_enable())
            gate.set()
            speechmode.cancel()
        finally:
            for p in ps:
                p.stop()

    def test_the_first_download_is_about_a_quarter_gigabyte(self):
        size = speechmode._download_size("en")
        self.assertTrue(230e6 < size < 240e6, size)

    def test_enable_with_a_language_sets_the_answer_language(self):
        with mock.patch.object(speechmode, "_run_steps", return_value=True):
            self.assertTrue(speechmode.start_enable(lang="nl"))
        self.assertEqual(speechmode._cfg()["out_lang"], "nl")

    def test_the_first_start_sets_up_once_and_never_after_turning_off(self):
        gate = threading.Event()
        ps = self.patched({}, {"_action_pocket": lambda c, s: gate.wait(5)})
        for p in ps:
            p.start()
        try:
            self.assertFalse(speechmode.status()["auto_tried"])
            self.assertTrue(speechmode.start_enable(auto=True))
            self.assertTrue(speechmode.status()["auto_tried"])
            speechmode.cancel()
            gate.set()
            self.assertTrue(wait_until(lambda: not speechmode.busy()))
            self.assertFalse(speechmode.start_enable(auto=True), "the first start ran twice")
            self.assertTrue(speechmode.start_enable(), "the Enable button is refused after the first start")
        finally:
            for p in ps:
                p.stop()

    def test_start_enable_refuses_unknown_choices(self):
        for kw in ({"lang": "pt"}, {"voice": "lessac"}):
            with self.assertRaises(speechmode.SpeechModeError):
                speechmode.start_enable(**kw)


class OldProcessor(Profile):
    """Issue #55: Pocket TTS's x86 build needs AVX2 and FMA. Without them it dies on its first word and says nothing."""
    SANDY = ("Intel(R) Xeon(R) CPU E5-2680 0 @ 2.70GHz", {"sse4_2", "avx", "popcnt", "aes"})
    HASWELL = ("Intel(R) Core(TM) i7-4770", set(speechmode.X86_V3) | {"sse4_2"})

    def on_x86(self, info):
        return [mock.patch.object(speechmode, "_arch", return_value="x86_64"), mock.patch.object(speechmode, "_cpuinfo", return_value=info)]

    def test_it_names_the_processor_and_what_it_lacks(self):
        with self.on_x86(self.SANDY)[0]:
            why = speechmode.cpu_problem(self.SANDY)
        self.assertIn("AVX2", why)
        self.assertIn("E5-2680", why)

    def test_a_newer_processor_or_an_unreadable_one_is_fine(self):
        with self.on_x86(self.HASWELL)[0]:
            self.assertEqual(speechmode.cpu_problem(self.HASWELL), "")
            self.assertEqual(speechmode.cpu_problem(("", None)), "")
        with mock.patch.object(speechmode, "_arch", return_value="aarch64"):
            self.assertEqual(speechmode.cpu_problem(self.SANDY), "")

    def test_nothing_is_downloaded_and_the_page_is_told(self):
        ps = self.on_x86(self.SANDY)
        for p in ps:
            p.start()
        try:
            with mock.patch.object(speechmode, "_run_steps") as run:
                self.assertFalse(speechmode.start_enable(auto=True))
                with self.assertRaises(speechmode.SpeechModeError) as e:
                    speechmode.start_enable()
                run.assert_not_called()
            self.assertEqual(e.exception.status, 400)
            self.assertIn("AVX2", speechmode.status()["unsupported"])
        finally:
            for p in ps:
                p.stop()

    def test_an_illegal_instruction_is_explained(self):
        fake = os.path.join(self.tmp.name, "pocket-tts")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nkill -ILL $$\n")
        os.chmod(fake, 0o755)
        ps = self.on_x86(self.SANDY) + [mock.patch.object(speechmode, "pocket_path", return_value=fake)]
        for p in ps:
            p.start()
        try:
            with self.assertRaises(RuntimeError) as e:
                speechmode._action_lang("en")(threading.Event(), {"bytes": 0, "total": 1})
            self.assertIn("AVX2", str(e.exception))
        finally:
            for p in ps:
                p.stop()


class Doors(Profile):

    def test_say_refuses_while_off(self):
        with self.assertRaises(speechmode.SpeechModeError) as c:
            speechmode.say("hello")
        self.assertEqual(c.exception.status, 403)

    def test_nothing_listens_any_more(self):
        for name in ("hear", "ui_transcribe", "ensure_hearing", "HEARING", "hearing_ready"):
            self.assertFalse(hasattr(speechmode, name), name)
        self.assertNotIn("talk", speechmode.status())
        self.assertNotIn("lang", speechmode.status())

    def test_what_the_betas_downloaded_to_listen_with_is_deleted(self):
        root = speechmode.root()
        for d in ("cactus/4.2.2", "whistle/88cb", "pocket-tts/v4.0.1"):
            os.makedirs(os.path.join(root, d))
            with open(os.path.join(root, d, "f"), "wb") as f:
                f.write(b"x")
        with open(os.path.join(root, "speechd.log"), "w") as f:
            f.write("old")
        speechmode.status()
        self.assertEqual(sorted(os.listdir(root)), ["pocket-tts"], "listening files stayed, or speaking files went")

    def test_say_sends_the_voice_and_fixes_the_header(self):
        self.turn_on()
        speechmode.set_config(out_lang="fr", voice="estelle")
        streamed = bytearray(wav(24000, 0.1))
        streamed[4:8] = b"\xff\xff\xff\xff"
        streamed[40:44] = b"\xff\xff\xff\xff"                       # Pocket TTS streams, so its sizes are placeholders
        with mock.patch.object(speechmode, "ensure_speaking") as ensure, \
             mock.patch.object(speechmode.SPEAKING, "call", return_value=bytes(streamed)) as call:
            out = speechmode.say("Bonjour.")
        ensure.assert_called_once_with("fr")
        body = call.call_args.args[2]
        self.assertIn(b'name="voice_url"\r\n\r\nestelle', body)
        self.assertIn(b'name="text"\r\n\r\nBonjour.', body)
        with wave.open(io.BytesIO(out)) as w:
            self.assertEqual(w.getnframes(), 2400)

    def test_fix_wav_refuses_what_is_not_a_wav(self):
        with self.assertRaises(speechmode.SpeechModeError):
            speechmode.fix_wav(b"<html>")

    def test_samples_are_made_once(self):
        self.turn_on()
        with mock.patch.object(speechmode, "say", return_value=wav(24000, 0.1)) as say:
            a = speechmode.sample("mary", "de")
            b = speechmode.sample("mary", "de")
        self.assertEqual(a, b)
        say.assert_called_once()
        self.assertIn("Mary", say.call_args.args[0])
        self.assertEqual(speechmode.ui_sample("nobody")[0], 400)


class RemoveAndDisk(Profile):

    def fake_lang(self, code):
        snap = os.path.join(speechmode.hf_home(), "hub", "models--kyutai--pocket-tts-without-voice-cloning", "snapshots", "abc",
                            "languages", speechmode.POCKET_LANG[code])
        blobs = os.path.join(speechmode.hf_home(), "hub", "models--kyutai--pocket-tts-without-voice-cloning", "blobs")
        os.makedirs(snap, exist_ok=True)
        os.makedirs(blobs, exist_ok=True)
        blob = os.path.join(blobs, code + "-model")
        with open(blob, "wb") as f:
            f.write(b"w" * 1000)
        os.symlink(blob, os.path.join(snap, "model.safetensors"))
        return blob

    def test_the_answer_language_stays_and_others_go(self):
        self.fake_lang("en")
        blob = self.fake_lang("de")
        self.assertTrue(speechmode.lang_ready("de"))
        rows = {r.get("lang"): r for r in speechmode.disk()}
        self.assertEqual((rows["en"]["removable"], rows["de"]["removable"], rows["de"]["bytes"]), (False, True, 1000))
        with self.assertRaises(speechmode.SpeechModeError) as c:
            speechmode.remove_lang("en")
        self.assertEqual(c.exception.status, 400)
        speechmode.remove_lang("de")
        self.assertFalse(speechmode.lang_ready("de") or os.path.exists(blob))
        with self.assertRaises(speechmode.SpeechModeError) as c:
            speechmode.remove_lang("de")
        self.assertEqual(c.exception.status, 404)


class Worker(Profile):

    def test_the_idle_watch_stops_the_worker_without_locking_up(self):
        w = speechmode._Worker("test worker")
        with mock.patch.object(speechmode, "IDLE_SECONDS", 0.3):
            w.ensure("k", lambda port: [sys.executable, "-c", "import time; time.sleep(60)"], dict(os.environ),
                     os.path.join(self.tmp.name, "w.log"), lambda: True, 5)
            self.assertTrue(w.running())
            self.assertTrue(wait_until(lambda: not w.running(), 5))

    def test_a_worker_that_dies_at_once_says_so(self):
        w = speechmode._Worker("test worker")
        log = os.path.join(self.tmp.name, "w.log")
        with self.assertRaises(speechmode.SpeechModeError) as c:
            w.ensure("k", lambda port: [sys.executable, "-c", "print('no engine here'); raise SystemExit(3)"], dict(os.environ),
                     log, lambda: False, 5)
        self.assertIn("no engine here", str(c.exception))

    def test_a_new_key_restarts_it(self):
        w = speechmode._Worker("test worker")
        argv = lambda port: [sys.executable, "-c", "import time; time.sleep(60)"]   # noqa: E731
        try:
            w.ensure("fr", argv, dict(os.environ), os.path.join(self.tmp.name, "w.log"), lambda: True, 5)
            first = w.proc
            w.ensure("fr", argv, dict(os.environ), os.path.join(self.tmp.name, "w.log"), lambda: True, 5)
            self.assertIs(w.proc, first)
            w.ensure("de", argv, dict(os.environ), os.path.join(self.tmp.name, "w.log"), lambda: True, 5)
            self.assertIsNot(w.proc, first)
            self.assertIsNotNone(first.poll())
        finally:
            w.stop()


if __name__ == "__main__":
    unittest.main()
