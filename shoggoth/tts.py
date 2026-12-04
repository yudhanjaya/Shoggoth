"""Read aloud (text to speech), with Kyutai's Pocket TTS.

Pocket TTS is its own program, set up and run by speechmode.py when speech mode is on. This module is the text side:
what it should read (one line, no control characters, not endless) and the two doors other apps and the page read
through.
"""
import json
import re

import speechmode

MAX_TEXT = 20000


class TtsError(Exception):
    """str(e) is plain English, fit to show the user. `status` is the HTTP status a route should answer with."""
    def __init__(self, message, status=500):
        Exception.__init__(self, message)
        self.status = status


def enabled():
    """Read aloud is part of speech mode now: off until someone turns that on."""
    return speechmode.enabled()


def clean_text(text):
    """What Pocket TTS should read: one line, no control characters, and not more than MAX_TEXT characters."""
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        raise TtsError("There's nothing to read aloud.", 400)
    if len(t) > MAX_TEXT:
        raise TtsError("That's too long to read aloud in one go.", 413)
    return t


# ---------------------------------------------------------------- handlers for the routes
def ui_speak(body):
    """For POST /ui/speech/speak: {text, voice}. Returns (status, content_type, bytes); the WAV is the body."""
    try:                                   # speechmode.say answers 403 itself while speech mode is off
        return 200, "audio/wav", speechmode.say(body.get("text"), str(body.get("voice") or "") or None)
    except (TtsError, speechmode.SpeechModeError) as e:
        return e.status, "application/json", json.dumps({"error": str(e)}).encode()


def openai_speech(body, headers=None):
    """For POST /v1/audio/speech, shaped like OpenAI's. body: the raw request bytes. Returns (status, content_type, bytes).
    `model` is ignored and only WAV is made, which is what Pocket TTS writes. A `voice` that names one of Pocket TTS's
    voices (alba, marius) is used; OpenAI's own names (alloy, nova) read with the voice Shoggoth is set to."""
    def err(status, msg, kind="invalid_request_error"):
        return status, "application/json", json.dumps({"error": {"message": msg, "type": kind}}).encode()

    try:
        data = json.loads(body or b"{}")
    except ValueError:
        return err(400, "That request isn't JSON.")
    if not isinstance(data, dict):
        return err(400, "That request isn't JSON.")
    fmt = str(data.get("response_format") or "wav")
    if fmt != "wav":
        return err(400, "Shoggoth makes WAV audio only; ask for response_format wav.")
    try:
        key = str(data.get("voice") or "")
        return 200, "audio/wav", speechmode.say(data.get("input"), key if speechmode.voice_ready(key) else None)
    except (TtsError, speechmode.SpeechModeError) as e:
        return err(e.status, str(e), "invalid_request_error" if e.status < 500 else "server_error")
