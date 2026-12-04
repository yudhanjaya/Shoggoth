"""Per-model API formats for hosted services: the `formats` rules, what Pi's models.json gets, and how the Server page reads each format's stream.

Run from the repository root:  python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))
sys.path.insert(0, HERE)

import agent  # noqa: E402
import engines  # noqa: E402
import gateway  # noqa: E402
import online_services  # noqa: E402


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        online_services.install()

    def tearDown(self):
        os.environ.pop("SHOGGOTH_DATA_DIR", None) if self._old is None else os.environ.__setitem__("SHOGGOTH_DATA_DIR", self._old)
        shutil.rmtree(self.tmp, ignore_errors=True)





    def test_every_bundled_hosted_rule_is_a_known_api(self):
        for d in engines.definitions():
            for f in d.get("formats") or []:
                self.assertIn(f["api"], engines.APIS)






def new_tap(stream=True):
    rec = {"state": "waiting", "stream": stream, "t_think": None, "t_write": None, "think_chars": 0, "out_chars": 0, "tokens_in": None,
           "tokens_out": None, "think": "", "answer": "", "tps": None, "pps": None, "error": "", "status": None, "t_end": None}
    return gateway.Tap(rec, True), rec


def sse(*events):
    return b"".join(("event: x\n" if isinstance(e, dict) and "type" in e else "") .encode() + b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)


class Classifier(unittest.TestCase):
    def test_anthropic_stream_thinking_then_writing(self):
        tap, r = new_tap()
        tap.feed(sse({"type": "message_start", "message": {"usage": {"input_tokens": 11, "output_tokens": 1}}},
                     {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
                     {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Let me see. "}}))
        self.assertEqual((r["state"], r["think"]), ("thinking", "Let me see. "))
        tap.feed(sse({"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "abc"}},
                     {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hello"}},
                     {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 7}}))
        tap.finish(200)
        self.assertEqual((r["state"], r["answer"], r["think"]), ("done", "Hello", "Let me see. "))
        self.assertEqual((r["tokens_in"], r["tokens_out"]), (11, 7))








if __name__ == "__main__":
    unittest.main()
