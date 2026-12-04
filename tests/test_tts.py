"""Read aloud: the text rules and the doors, with the speech worker mocked behind them.

tts.py is only the text rules and the two doors: the voices, the downloads and Pocket TTS's worker live in
speechmode.py.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))
import speechmode  # noqa: E402
import tts  # noqa: E402

WAV = b"RIFFxxxxWAVEdata"




class Doors(unittest.TestCase):
    """ui_speak and openai_speech call speechmode.say; a voice the page sends along goes with the text."""

    def test_the_ui_route_answers_a_wav(self):
        with mock.patch.object(speechmode, "say", return_value=WAV) as say:
            self.assertEqual(tts.ui_speak({"text": "Hello."}), (200, "audio/wav", WAV))
        say.assert_called_once_with("Hello.", None)


    def test_the_ui_route_maps_worker_errors_to_json(self):
        for err in (speechmode.SpeechModeError("Speech mode is turned off.", 403),
                    speechmode.SpeechModeError("The voice is busy.", 502)):
            with self.subTest(err.status):
                with mock.patch.object(speechmode, "say", side_effect=err):
                    status, ctype, body = tts.ui_speak({"text": "Hello."})
                self.assertEqual((status, ctype, body), (err.status, "application/json",
                                                        json.dumps({"error": str(err)}).encode()))


    def test_the_openai_shape(self):
        with mock.patch.object(speechmode, "say", return_value=WAV) as say:
            self.assertEqual(tts.openai_speech(json.dumps({"input": "Hello.", "model": "tts-1"}).encode()),
                             (200, "audio/wav", WAV))
        say.assert_called_once_with("Hello.", None)


    def test_the_openai_shape_refuses_other_formats(self):
        for fmt in ("mp3", "opus", "flac"):
            status, ctype, body = tts.openai_speech(json.dumps({"input": "Hello.", "response_format": fmt}).encode())
            self.assertEqual(status, 400)
            self.assertIn("WAV audio only", json.loads(body)["error"]["message"])
        self.assertEqual(tts.openai_speech(b"not json")[0], 400)
        self.assertEqual(tts.openai_speech(b"[]")[0], 400)

    def test_the_openai_shape_says_when_it_is_off(self):
        with mock.patch.object(speechmode, "enabled", return_value=False):
            status, ctype, body = tts.openai_speech(json.dumps({"input": "Hello."}).encode())
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"], {"message": "Speech mode is turned off.",
                                                     "type": "invalid_request_error"})



class Routes(unittest.TestCase):
    """The speak route over a real server. Its own settings folder, so nothing here reads or writes the profile
    of whoever runs the tests."""

    TOKEN = "t" * 32

    def setUp(self):
        import http.server
        import threading
        import server
        self.server = server
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"SHOGGOTH_TOKEN": self.TOKEN,
                                                "SHOGGOTH_CONFIG_DIR": os.path.join(self.tmp.name, "config"),
                                                "SHOGGOTH_DATA_DIR": os.path.join(self.tmp.name, "data")})
        self.env.start()
        self.on = mock.patch.object(speechmode, "enabled", return_value=True)
        self.on.start()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        speechmode.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.on.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _url(self, path):
        return "http://127.0.0.1:%d%s" % (self.httpd.server_address[1], path)

    def _post(self, path, payload):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self._url(path), data=json.dumps(payload).encode(),
                                     headers={"Authorization": "Bearer " + self.TOKEN, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type"), e.read()



    def test_the_speak_route_needs_the_secret(self):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self._url("/ui/speech/speak"), data=b'{"text": "x"}',
                                     headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as c:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(c.exception.code, 401)


class GatewayRoute(unittest.TestCase):
    """POST /v1/audio/speech on the gateway goes to tts.py, not to a chat engine. Its own data folder, so the request
    counter beside the real profile isn't touched."""

    def setUp(self):
        import gateway
        self.gateway = gateway
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"SHOGGOTH_DATA_DIR": os.path.join(self.tmp.name, "data"),
                                                "SHOGGOTH_CONFIG_DIR": os.path.join(self.tmp.name, "config")})
        self.env.start()
        self.saved = dict(gateway.CONFIG)
        gateway.CONFIG.update(key="k-tts", capture=False)
        self.srv = gateway._Server(("127.0.0.1", 0), gateway.GWHandler)
        import threading
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.gateway.CONFIG.clear()
        self.gateway.CONFIG.update(self.saved)
        self.env.stop()
        self.tmp.cleanup()


    def test_the_gateway_needs_the_key(self):
        import urllib.error
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d/v1/audio/speech" % self.srv.server_address[1],
                                     data=b'{"input": "x"}',
                                     headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as c:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(c.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
