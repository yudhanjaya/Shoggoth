"""Speech mode: one switch that turns on reading answers aloud with Kyutai's Pocket TTS.

Everything the Speech page and the speaker button need is here: the settings, the one-off setup, the voice list and
the samples the page plays, the worker process, and the door other modules speak through.

Pocket TTS speaks six languages, and that is all Shoggoth offers: English, French, German, Italian, Spanish and Dutch.

  speaking  Pocket TTS's own program (Kyutai's Rust build, 9 MB, no Python and no PyTorch), run as `pocket-tts serve`
            on 127.0.0.1 for one language at a time. Its weights come from kyutai/pocket-tts-without-voice-cloning,
            which needs no Hugging Face account, at the revisions the program pins, into Shoggoth's own folder.

Shoggoth doesn't listen. Voice input (Cactus Whistle in the 5.0 betas) was taken out before 5.0: it heard too much
that wasn't speech. Its files are deleted from speech mode's folder the next time the Speech page asks for its status.

The Pocket TTS tarball is pinned by the sha256 values below. Nothing is fetched before someone turns speech mode on,
and nothing native runs in this process.
"""
import glob
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

import hf
import llamacpp
import store

IDLE_SECONDS = 300

# The six languages, with Pocket TTS's name for each and the built-in voice Kyutai made for it.
LANGS = [
    ("en", "English", "English", "english", "alba"),
    ("fr", "French", "Français", "french", "estelle"),
    ("de", "German", "Deutsch", "german", "juergen"),
    ("it", "Italian", "Italiano", "italian", "giovanni"),
    ("es", "Spanish", "Español", "spanish", "lola"),
    ("nl", "Dutch", "Nederlands", "dutch", "daan"),
]
CODES = [c for c, *_ in LANGS]
POCKET_LANG = {c: p for c, _, _, p, _ in LANGS}
DEFAULT_VOICES = {c: v for c, _, _, _, v in LANGS}
# Pocket TTS's built-in voices: every one of them speaks every language (each language has its own copy of each).
VOICES = ["alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles", "cosette", "daan", "eponine", "estelle",
          "eve", "fantine", "george", "giovanni", "jane", "javert", "jean", "juergen", "lola", "marius", "mary",
          "michael", "paul", "peter_yearsley", "rafael", "stuart_bell", "vera"]
SAMPLE_TEXT = {"en": "Hello, I'm {}. This is how I sound.", "fr": "Bonjour, je m'appelle {}. Voici ma voix.",
               "de": "Hallo, ich bin {}. So klinge ich.", "it": "Ciao, sono {}. Questa è la mia voce.",
               "es": "Hola, soy {}. Así suena mi voz.", "nl": "Hallo, ik ben {}. Zo klink ik."}

POCKET_RELEASE = "v4.0.1"
POCKET_BUILD = "3.3.0"
POCKET_ASSETS = {      # the tarball for each kind of computer: (bytes, sha256), from the release's SHA256SUMS
    "x86_64": (8641335, "9abff0aa138a804e44052952d8c3bdaae247fb267ca8f4b83fe178897d1a0559"),
    "aarch64": (8172287, "2b9a727bffd86ea6d73370d675cbd91a7db118f11b7f5a60343c2d5da12b187a"),
}
POCKET_REPO = "kyutai/pocket-tts-without-voice-cloning"
LANG_BYTES = 226 * 1000 * 1000        # one language's model, tokenizer and first voice, about what Pocket TTS fetches

# What the 5.0 betas downloaded to listen with, under root(): deleted by forget_listening().
OLD_LISTENING = ("cactus", "whistle", "gigaam", "sherpa-onnx", "parakeet", "speechd.log")

class SpeechModeError(Exception):
    """str(e) is plain English, fit to show the user. `status` is the HTTP status a route should answer with."""
    def __init__(self, message, status=500):
        Exception.__init__(self, message)
        self.status = status


# ---------------------------------------------------------------- where things live
def root():
    return os.path.join(store.data_dir(), "speech")


def pocket_path():
    return os.path.join(root(), "pocket-tts", POCKET_RELEASE, "pocket-tts")


def hf_home():
    """Pocket TTS keeps its weights here, in Hugging Face's cache layout, apart from the person's own cache."""
    return os.path.join(root(), "hf")


def samples_dir():
    return os.path.join(root(), "samples")


def pocket_log_path():
    return os.path.join(root(), "pocket-tts.log")


def _arch():
    kind = platform.machine().lower()
    return "aarch64" if kind in ("aarch64", "arm64") else "x86_64" if kind in ("x86_64", "amd64") else kind


# What Pocket TTS's x86 build needs. Its matrix code (xn_gemm) ships only an x86-64-v3 path and calls it without checking, so a
# processor without these dies with an illegal instruction the first time it speaks, and prints nothing (issue #55).
X86_V3 = ("avx", "avx2", "bmi1", "bmi2", "f16c", "fma", "abm", "movbe")


def _cpuinfo():
    """(model name, set of feature flags) from /proc/cpuinfo, or ("", None) when it can't be read."""
    try:
        with open("/proc/cpuinfo") as f:
            text = f.read()
    except OSError:
        return "", None
    name, flags = "", None
    for line in text.splitlines():
        k, _, v = line.partition(":")
        k = k.strip()
        if k == "model name" and not name:
            name = " ".join(v.split())
        elif k == "flags" and flags is None:
            flags = set(v.split())
    return name, flags


def cpu_problem(info=None):
    """A sentence saying why Pocket TTS can't run on this processor, or "" when it can (or Shoggoth can't tell)."""
    if _arch() != "x86_64":
        return ""
    name, flags = info if info is not None else _cpuinfo()
    if flags is None:
        return ""
    missing = [f for f in X86_V3 if f not in flags]
    if not missing:
        return ""
    return ("Speech can't run on this computer. Pocket TTS needs a processor with AVX2 and FMA. Intel added them in 2013 "
            "(Haswell, and Xeon E5 v3), and AMD in 2015. %s doesn't have them."
            % (name or "This computer's processor"))


# ---------------------------------------------------------------- settings
def _settings():
    s = store.load().get("speechmode")
    return s if isinstance(s, dict) else {}


def default_lang():
    """The language speech mode starts in: the computer's locale when it is one of the six, English otherwise."""
    for var in ("LANG", "LC_ALL", "LC_MESSAGES"):
        code = str(os.environ.get(var) or "")[:2].lower()
        if code in CODES:
            return code
    return "en"


def _cfg():
    """The speech settings with every missing or wrong key back at its default."""
    s = _settings()
    # "lang" was the language you spoke, while Shoggoth listened; answers were read in it unless out_lang said otherwise
    old = s.get("lang") if s.get("lang") in CODES else default_lang()
    out_lang = s.get("out_lang") if s.get("out_lang") in CODES else old
    voice = s.get("voice") if s.get("voice") in VOICES else DEFAULT_VOICES[out_lang]
    answers = s.get("answers") if s.get("answers") in ("always", "never") else "always"   # "talk" went with listening
    try:
        speed = float(s.get("speed"))
    except (TypeError, ValueError):
        speed = 1.0
    if not 0.5 <= speed <= 2.0:
        speed = 1.0
    return {"out_lang": out_lang, "voice": voice, "answers": answers, "speed": speed}


def enabled():
    """Speech mode is off until someone turns it on: nothing is downloaded or started before then."""
    return bool(_settings().get("enabled"))


def knows_lang(code):
    return code in CODES


def _check_lang(code):
    if not knows_lang(code):
        raise SpeechModeError("Speech mode doesn't do %s. It speaks English, French, German, Italian, "
                              "Spanish and Dutch." % (code or "that language"), 400)


def languages():
    return [{"code": c, "english": en, "native": nat} for c, en, nat, _, _ in LANGS]


def language_entry(code):
    for row in languages():
        if row["code"] == code:
            return dict(row)
    return {"code": code, "english": code, "native": ""}


def nice_name(name):
    """bill_boerst -> Bill Boerst."""
    return " ".join(w[:1].upper() + w[1:] for w in str(name or "").replace("_", " ").split())


def _check_voice(key):
    if key not in VOICES:
        raise SpeechModeError("Pocket TTS doesn't have a voice called %s." % (key or "that"), 400)
    return key


def voice_ready(key):
    """Every built-in voice comes with the language: true for any voice Pocket TTS has."""
    return key in VOICES


def voices(lang=None):
    """For GET /ui/speechmode/voices: the voices and the languages the chips come from."""
    return {"voices": [{"key": v, "name": nice_name(v), "made_for": next((c for c, d in DEFAULT_VOICES.items() if d == v), "")}
                       for v in VOICES],
            "languages": languages()}


# ---------------------------------------------------------------- downloads
def _download(url, dest, size, digest, tick=None, cancel=None):
    """Fetch `url` to `dest` through `dest`.part, checking every byte against the sha256 `digest` as it arrives. A
    mismatch or a cancelled download throws the .part away and says so in plain words. tick(bytes so far)."""
    h = hashlib.sha256()
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Shoggoth/" + hf.VERSION})
    have = 0
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as out:
            while True:
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("Download cancelled.")
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                have += len(chunk)
                if size and have > size:
                    raise RuntimeError("The download was larger than expected, so it was thrown away. Try again.")
                out.write(chunk)
                h.update(chunk)
                if tick:
                    tick(have)
        if size and have != size:
            raise RuntimeError("The download was cut off. Try again.")
        if h.hexdigest() != digest:
            raise RuntimeError("%s didn't match its checksum, so it was thrown away. Try again." % os.path.basename(dest))
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    os.replace(part, dest)


def _tick(step, base=0):
    def tick(n):
        step["bytes"] = base + n
    return tick


# ---------------------------------------------------------------- what is ready
def pocket_ready():
    p = pocket_path()
    return os.path.isfile(p) and os.access(p, os.X_OK)


def _lang_files(code):
    """The snapshot links of a language's model and tokenizer in Pocket TTS's cache."""
    base = os.path.join(hf_home(), "hub", "models--" + POCKET_REPO.replace("/", "--"), "snapshots", "*", "languages",
                        POCKET_LANG.get(code, "?"))
    return glob.glob(os.path.join(base, "model.safetensors")) + glob.glob(os.path.join(base, "tokenizer.*"))


def lang_ready(code):
    """True when the language's model is in the cache (the tokenizer comes with it)."""
    return any(p.endswith("model.safetensors") and os.path.exists(p) for p in _lang_files(code))


def _dir_bytes(path):
    total = 0
    for d, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(d, name))
            except OSError:
                pass
    return total


# ---------------------------------------------------------------- the setup steps
def _action_pocket(cancel, step):
    """Pocket TTS's program: the release tarball, checked against its sha256, unpacked beside nothing else."""
    arch = _arch()
    if arch not in POCKET_ASSETS:
        raise SpeechModeError("Pocket TTS has no build for this kind of computer (%s)." % (arch or "unknown"), 400)
    size, sha = POCKET_ASSETS[arch]
    name = "pocket-tts-%s-%s-unknown-linux-gnu.tar.gz" % (POCKET_BUILD, arch)
    url = "https://github.com/kyutai-labs/pocket-tts/releases/download/%s/%s" % (POCKET_RELEASE, name)
    os.makedirs(root(), exist_ok=True)
    work = tempfile.mkdtemp(prefix=".pocket-", dir=root())
    try:
        tgz = os.path.join(work, name)
        _download(url, tgz, size, sha, tick=_tick(step), cancel=cancel)
        out = os.path.join(work, "x")
        os.makedirs(out)
        llamacpp._safe_extract(tgz, out)                 # pocket-tts-<build>-<triple>/pocket-tts; the top folder goes
        exe = os.path.join(out, "pocket-tts")
        if not os.path.isfile(exe):
            raise RuntimeError("Pocket TTS didn't unpack properly. Try again.")
        os.chmod(exe, 0o755)
        os.makedirs(os.path.dirname(pocket_path()), exist_ok=True)
        os.replace(exe, pocket_path())
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _pocket_env():
    """Pocket TTS's environment: its own cache, and no Hugging Face token, so it uses the open repository."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "HUGGING"))}
    env.update(HF_HOME=hf_home(), HF_HUB_DISABLE_IMPLICIT_TOKEN="1", HF_HUB_DISABLE_TELEMETRY="1")
    return env


def _action_lang(code):
    def action(cancel, step):
        """A language for Pocket TTS: it fetches its own pinned weights the first time it speaks, so it is asked to say
        one word, and the cache folder is watched for the progress bar."""
        if not pocket_ready():
            raise RuntimeError("Pocket TTS isn't installed yet.")
        os.makedirs(hf_home(), exist_ok=True)
        before = _dir_bytes(hf_home())
        work = tempfile.mkdtemp(prefix=".pocket-lang-", dir=root())
        log = open(pocket_log_path(), "ab")
        try:
            proc = subprocess.Popen([pocket_path(), "generate", "--quiet", "--language", POCKET_LANG[code],
                                     "--voice", DEFAULT_VOICES[code], "--text", "Ok.",
                                     "--output-path", os.path.join(work, "ok.wav")],
                                    env=_pocket_env(), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    start_new_session=True)
            while proc.poll() is None:
                if cancel.is_set():
                    proc.kill()
                    proc.wait(5)
                    raise RuntimeError("Download cancelled.")
                step["bytes"] = min(max(0, _dir_bytes(hf_home()) - before), step["total"])
                time.sleep(0.5)
            if proc.returncode == -signal.SIGILL:
                raise RuntimeError(cpu_problem() or "Pocket TTS stopped with an illegal instruction. This computer's processor "
                                   "lacks something Pocket TTS needs, such as AVX2 or FMA.")
            if proc.returncode != 0 or not lang_ready(code):
                raise RuntimeError("Pocket TTS couldn't fetch the %s voice model. %s"
                                   % (language_entry(code)["english"], _log_tail(pocket_log_path())))
        finally:
            log.close()
            shutil.rmtree(work, ignore_errors=True)
    return action


def _step(step_id, label, total, satisfied, action):
    return ({"id": step_id, "label": label, "state": "done" if satisfied else "waiting",
             "bytes": total if satisfied else 0, "total": total, "error": None},
            None if satisfied else action)


def _lang_step(code):
    return _step("lang-" + code, "Voice model: %s" % language_entry(code)["english"], LANG_BYTES, lang_ready(code),
                 _action_lang(code))


def _plan_steps(out_lang):
    """The steps of one setup, in order, with the ones already satisfied marked done."""
    pairs = [_step("pocket", "Speaking program (Pocket TTS)", POCKET_ASSETS.get(_arch(), (9_000_000,))[0], pocket_ready(), _action_pocket),
             _lang_step(out_lang)]
    return [s for s, _ in pairs], [a for _, a in pairs]


_setup = {"steps": [], "thread": None, "cancel": None, "error": None}
_setup_lock = threading.Lock()


def _work(steps, actions, enable_when_done):
    """Run the steps in order. A failed step stops the run and is the one the page offers to try again; a cancelled
    one goes back to waiting. When they all finish, speech mode is on."""
    cancel = _setup["cancel"]
    for step, action in zip(steps, actions):
        if cancel.is_set():
            break
        if action is None:
            continue
        step.update(state="running", bytes=0, error=None)
        try:
            action(cancel, step)
            step.update(state="done", bytes=step["total"])
        except Exception as e:  # noqa: BLE001 - the page shows the sentence from the step
            if cancel.is_set():
                step.update(state="waiting", bytes=0)
            else:
                step.update(state="failed", error=str(e) or e.__class__.__name__)
                _setup["error"] = step["error"]
            break
    if not cancel.is_set() and all(s["state"] == "done" for s in steps) and enable_when_done:
        store.update(lambda st: st.setdefault("speechmode", {}).update(enabled=True))


def _run_steps(steps, actions, enable_when_done):
    """Start the steps in their own thread. False when a setup is already running."""
    with _setup_lock:
        if busy():
            return False
        _setup["steps"], _setup["error"] = steps, None
        _setup["cancel"] = threading.Event()
        _setup["thread"] = threading.Thread(target=_work, args=(steps, actions, enable_when_done), daemon=True)
        _setup["thread"].start()
    return True


def auto_tried():
    """True once the first-start setup has been started: it runs once, so turning speech off later sticks."""
    return bool(_settings().get("auto_tried"))


def start_enable(lang=None, voice=None, auto=False):
    # `lang` is the language answers are read in
    """Begin the one-off setup in the background. Steps already satisfied are skipped; when they are all done, speech
    mode is on. False when a setup is already running; SpeechModeError for a language or voice Shoggoth doesn't know.
    `auto` is the page's first start: it sets speech up only if that was never tried, and never after someone turned
    it off."""
    if busy():
        return False
    if auto:
        if auto_tried() or enabled():
            return False
        store.update(lambda st: st.setdefault("speechmode", {}).update(auto_tried=True))
    why = cpu_problem()
    if why:                                  # nothing is downloaded for a program that can't run here
        if auto:
            return False
        raise SpeechModeError(why, 400)
    if lang is not None:
        _check_lang(str(lang))
    if voice is not None:
        _check_voice(str(voice))
    want = {}
    if lang is not None:
        want["out_lang"] = str(lang)
    if voice is not None:
        want["voice"] = str(voice)
    if want:
        store.update(lambda st: st.setdefault("speechmode", {}).update(want))
    steps, actions = _plan_steps(_cfg()["out_lang"])
    return _run_steps(steps, actions, True)


def cancel():
    """Stop the setup in progress: what finished stays finished, the rest waits."""
    ev = _setup["cancel"]
    if ev:
        ev.set()


def busy():
    return bool(_setup["thread"] and _setup["thread"].is_alive())


def disable():
    """Turn speech mode off: the setup stops, the workers stop, every file that was downloaded stays."""
    cancel()
    store.update(lambda st: st.setdefault("speechmode", {}).update(enabled=False))
    stop()


def set_config(**kw):
    """Change the speech settings, validating each one: {out_lang, voice, answers, speed}. An answer
    language whose model isn't here yet starts a download step. Raises SpeechModeError on a bad one."""
    for k in kw:
        if k not in ("out_lang", "voice", "answers", "speed"):
            raise SpeechModeError("That isn't a speech setting.", 400)
    want = {}
    if "out_lang" in kw:
        _check_lang(str(kw["out_lang"]))
        want["out_lang"] = str(kw["out_lang"])
    if "voice" in kw:
        want["voice"] = _check_voice(str(kw["voice"]))
    if "answers" in kw:
        if kw["answers"] not in ("always", "never"):
            raise SpeechModeError("Answers are read either always or never.", 400)
        want["answers"] = kw["answers"]
    if "speed" in kw:
        try:
            v = float(kw["speed"])
        except (TypeError, ValueError):
            v = 0.0
        if not 0.5 <= v <= 2.0:
            raise SpeechModeError("Speed must be a number between 0.5 and 2.", 400)
        want["speed"] = v
    if not want:
        raise SpeechModeError("Nothing to change.", 400)
    store.update(lambda st: st.setdefault("speechmode", {}).update(want))
    code = want.get("out_lang")
    if code and enabled() and pocket_ready() and not lang_ready(code):
        s, a = _lang_step(code)
        _run_steps([s], [a], False)       # a download that can't start now waits for speech mode to be turned on


# ---------------------------------------------------------------- the worker processes
def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _log_tail(path, n=4):
    try:
        with open(path, errors="replace") as f:
            lines = [l.strip() for l in f.read().splitlines() if l.strip()]
        return " ".join(lines[-n:])[-300:]
    except OSError:
        return ""


class _Worker:
    """One process Shoggoth starts on demand on a free 127.0.0.1 port and stops after IDLE_SECONDS without use."""

    def __init__(self, name):
        self.name = name
        self.proc, self.port, self.token, self.key = None, None, None, None
        self.last, self.busy, self.watch = 0.0, 0, None
        self.lock = threading.RLock()          # re-entrant: the idle watch holds it while it calls stop()
        self.start_lock = threading.Lock()     # one start at a time, so two requests never start two workers

    def running(self):
        p = self.proc
        return bool(p and p.poll() is None)

    def stop(self):
        with self.lock:
            p, self.proc, self.token, self.key = self.proc, None, None, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5)

    def _idle_watch(self):
        while True:
            time.sleep(min(5, max(0.05, IDLE_SECONDS / 10.0)))
            with self.lock:
                if not self.running():
                    return
                if time.time() - self.last >= IDLE_SECONDS and not self.busy:
                    self.stop()
                    return

    def ensure(self, key, argv, env, log, healthy, ready_timeout):
        """Start the process for `key` unless it is already up for that key, and wait until healthy() says yes."""
        with self.start_lock:
            with self.lock:
                if self.running() and self.key == key:
                    self.last = time.time()
                    return
            self.stop()
            os.makedirs(root(), exist_ok=True)
            out = open(log, "ab")
            try:
                proc = subprocess.Popen(argv(self.port_now()), env=env, stdout=out, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                raise SpeechModeError("The %s won't start: %s" % (self.name, e), 500)
            finally:
                out.close()
            with self.lock:
                self.proc, self.key, self.last = proc, key, time.time()
            deadline = time.time() + ready_timeout
            while True:
                if proc.poll() is not None:
                    self.proc = None
                    raise SpeechModeError("The %s stopped right after starting. %s" % (self.name, _log_tail(log)), 500)
                verdict = healthy()
                if verdict is True:
                    break
                if isinstance(verdict, str):
                    self.stop()
                    raise SpeechModeError(verdict, 503)
                if time.time() > deadline:
                    self.stop()
                    raise SpeechModeError("The %s didn't become ready in time." % self.name, 504)
                time.sleep(0.2)
            with self.lock:
                if not self.watch or not self.watch.is_alive():
                    self.watch = threading.Thread(target=self._idle_watch, daemon=True)
                    self.watch.start()

    def port_now(self):
        self.port = _free_port()
        return self.port

    def call(self, method, path, data=None, headers=None, timeout=300):
        """One request to the process. Plain-English JSON errors become SpeechModeError with their status."""
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        with self.lock:
            self.busy += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                msg = str(json.loads(e.read() or b"{}").get("error") or "")
            except (OSError, ValueError, AttributeError):
                msg = ""
            raise SpeechModeError(msg or "The %s refused that request (%s)." % (self.name, e.code),
                                  e.code if e.code < 500 else 502)
        except (urllib.error.URLError, OSError):
            raise SpeechModeError("The %s stopped answering." % self.name, 502)
        finally:
            with self.lock:
                self.busy -= 1
                self.last = time.time()


SPEAKING = _Worker("speaking program")


def running():
    return SPEAKING.running()


def stop():
    """Stop the speaking program. The files stay, and the next say starts it again."""
    SPEAKING.stop()


def _get_json(port, path, headers=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            data = json.loads(r.read() or b"null")
            return data if isinstance(data, dict) else None
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError):
        return None


def ensure_speaking(code, ready_timeout=120):
    if not pocket_ready():
        raise SpeechModeError("Speech mode is still setting up.", 503)
    if not lang_ready(code):
        raise SpeechModeError("The %s voice model isn't downloaded yet." % language_entry(code)["english"], 409)

    def healthy():
        d = _get_json(SPEAKING.port, "/health")
        return bool(d and d.get("status") == "healthy")
    SPEAKING.ensure(code, lambda port: [pocket_path(), "serve", "--host", "127.0.0.1", "--port", str(port),
                                        "--language", POCKET_LANG[code], "--default-voice", DEFAULT_VOICES[code]],
                    _pocket_env(), pocket_log_path(), healthy, ready_timeout)


# ---------------------------------------------------------------- speaking
def _multipart(fields):
    b = "shoggoth" + store.new_key()[:16]
    parts = [('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n' % (b, k)).encode() + v.encode("utf-8") + b"\r\n"
             for k, v in fields.items()]
    return b"".join(parts) + ("--%s--\r\n" % b).encode(), "multipart/form-data; boundary=" + b


def fix_wav(raw):
    """Pocket TTS streams its WAV, so the sizes in the header are placeholders. Set them to what arrived, so every
    player knows how long the clip is."""
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise SpeechModeError("The speaking program sent something that isn't a WAV file.", 502)
    out = bytearray(raw)
    at = 12
    while at + 8 <= len(out):
        cid, size = bytes(out[at:at + 4]), int.from_bytes(out[at + 4:at + 8], "little")
        if cid == b"data":
            n = len(out) - at - 8
            out[at + 4:at + 8] = n.to_bytes(4, "little")
            break
        at += 8 + size + (size & 1)
    out[4:8] = (len(out) - 8).to_bytes(4, "little")
    return bytes(out)


def say(text, voice=None, lang=None):
    """Text in, WAV bytes out, through Pocket TTS in the answer language. Raises SpeechModeError."""
    import tts         # here, not at the top: tts imports this module for its doors
    if not enabled():
        raise SpeechModeError("Speech mode is turned off.", 403)
    text = tts.clean_text(text)
    c = _cfg()
    key = _check_voice(voice or c["voice"])
    code = lang or c["out_lang"]
    _check_lang(code)
    ensure_speaking(code)
    body, ctype = _multipart({"text": text, "voice_url": key})
    return fix_wav(SPEAKING.call("POST", "/tts", body, {"Content-Type": ctype}))


def sample(key, lang=None):
    """A voice saying hello in the answer language, made once by Pocket TTS and kept. Raises SpeechModeError."""
    _check_voice(key)
    code = lang or _cfg()["out_lang"]
    _check_lang(code)
    cache = os.path.join(samples_dir(), "%s-%s.wav" % (code, key))
    if os.path.isfile(cache) and os.path.getsize(cache) > 44:
        with open(cache, "rb") as f:
            return f.read()
    wav = say(SAMPLE_TEXT[code].format(nice_name(key)), key, code)
    os.makedirs(samples_dir(), exist_ok=True)
    tmp = cache + ".part"
    with open(tmp, "wb") as f:
        f.write(wav)
    os.replace(tmp, cache)
    return wav


def ui_sample(key):
    """For GET /ui/speechmode/sample: (status, content_type, bytes), the WAV the page plays."""
    try:
        return 200, "audio/wav", sample(key)
    except SpeechModeError as e:
        return e.status, "application/json", json.dumps({"error": str(e)}).encode()


# ---------------------------------------------------------------- disk
def _lang_bytes(code):
    total, seen = 0, set()
    for p in _lang_files(code):
        real = os.path.realpath(p)
        if real not in seen and os.path.isfile(real):
            seen.add(real)
            total += os.path.getsize(real)
    return total


def disk():
    """What speech mode keeps on this computer, for the Speech page's On this computer card. Only a language that
    isn't the answer language may be removed."""
    out = []
    for what, path in (("Speaking program (Pocket TTS)", os.path.join(root(), "pocket-tts")),):
        b = _dir_bytes(path)
        if b:
            out.append({"what": what, "bytes": b, "removable": False})
    in_use = _cfg()["out_lang"]
    for code in CODES:
        if lang_ready(code):
            out.append({"what": "Voice model: %s" % language_entry(code)["english"], "bytes": _lang_bytes(code),
                        "removable": code != in_use, "lang": code})
    return out


def remove_lang(code):
    """Delete a language's voice model (and its samples). The answer language stays. Raises SpeechModeError."""
    _check_lang(code)
    if code == _cfg()["out_lang"]:
        raise SpeechModeError("%s is the language answers are read in, so it stays." % language_entry(code)["english"], 400)
    files = _lang_files(code)
    if not files:
        raise SpeechModeError("The %s voice model isn't downloaded." % language_entry(code)["english"], 404)
    if SPEAKING.key == code:
        SPEAKING.stop()
    for p in files:
        real = os.path.realpath(p)
        for path in {p, real}:
            try:
                os.remove(path)
            except OSError:
                pass
    for path in glob.glob(os.path.join(hf_home(), "hub", "models--" + POCKET_REPO.replace("/", "--"), "snapshots", "*",
                                       "languages", POCKET_LANG[code])):
        shutil.rmtree(path, ignore_errors=True)       # the voices' embeddings for that language go too
    for path in glob.glob(os.path.join(samples_dir(), code + "-*.wav")):
        os.remove(path)


# ---------------------------------------------------------------- status
def _download_size(out_lang):
    """The bytes still to fetch before speech mode can be turned on: about a quarter of a gigabyte on a fresh
    computer, nearly all of it the voice model."""
    total = 0
    if not pocket_ready():
        total += POCKET_ASSETS.get(_arch(), (0,))[0]
    if not lang_ready(out_lang):
        total += LANG_BYTES
    return total


def forget_listening():
    """Delete what the 5.0 betas downloaded to listen with. Nothing uses it any more."""
    for name in OLD_LISTENING:
        path = os.path.join(root(), name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def status():
    """The whole Speech page in one answer, polled while a setup runs."""
    forget_listening()
    c = _cfg()
    ready = enabled() and pocket_ready() and lang_ready(c["out_lang"])
    return {"enabled": enabled(), "ready": ready,
            "out_lang": c["out_lang"], "out_language": language_entry(c["out_lang"]),
            "voice": c["voice"], "voice_name": nice_name(c["voice"]),
            "answers": c["answers"], "speed": c["speed"],
            "steps": [dict(s) for s in _setup["steps"]], "busy": busy(), "error": _setup["error"],
            "download_size": _download_size(c["out_lang"]), "running": running(), "auto_tried": auto_tried(),
            "runs_on": "Runs on the processor", "disk": disk(), "unsupported": cpu_problem()}
