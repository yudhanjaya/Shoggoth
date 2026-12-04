"""Web search: saved answers from the research sources (OpenAlex, arXiv, Crossref, PubMed, Wikipedia, Open Library, the Internet
Archive and DuckDuckGo's results page) are read into results with title, link, snippet, source and kind; the answers are merged,
a work another source already gave is dropped by DOI, and a source that refuses or drowns is left alone for a while; every source
failing at once is one sentence a person can act on. No request leaves the computer. Run: python3 -m unittest discover tests"""
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import websearch  # noqa: E402

with open(os.path.join(HERE, "fixtures", "ddg-results.html"), encoding="utf8") as f:
    DDG_PAGE = f.read()

RESEARCH = os.path.join(HERE, "fixtures", "research")

# A piece of the URL -> the saved answer file, so one fake can stand in for every host (PubMed's two calls share it).
_ROUTE_FILES = {
    "api.openalex.org": "openalex.json",
    "export.arxiv.org": "arxiv.xml",
    "esearch.fcgi": "pubmed-esearch.json",
    "esummary.fcgi": "pubmed-esummary.json",
    "api.crossref.org": "crossref.json",
    "en.wikipedia.org": "wikipedia.json",
    "openlibrary.org": "openlibrary.json",
    "archive.org": "archive.json",
}


def research_routes():
    return {piece: fixture(name) for piece, name in _ROUTE_FILES.items()}


def fixture(name):
    with open(os.path.join(RESEARCH, name), encoding="utf8") as f:
        return f.read()


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def serve(routes, seen=None):
    """Answer any request whose URL contains one of the route pieces with that piece's saved answer; an int answers with that HTTP
    status; a URL matching nothing raises URLError, like a computer that can't be reached."""
    def urlopen(req, timeout=None):
        if seen is not None:
            seen.append(req)
        for piece, answer in routes.items():
            if piece in req.full_url:
                if isinstance(answer, int):
                    raise urllib.error.HTTPError(req.full_url, answer, "no", {}, None)
                return Answer(answer.encode() if isinstance(answer, str) else answer)
        raise urllib.error.URLError("no route for " + req.full_url)
    return mock.patch.object(websearch.urllib.request, "urlopen", urlopen)


class DuckDuckGo(unittest.TestCase):
    def setUp(self):
        websearch._ddg["until"] = 0

    def test_results_from_the_saved_page(self):
        seen = []
        with serve({"duckduckgo": DDG_PAGE}, seen=seen):
            r = websearch._duckduckgo("  llama.cpp   router  ", 5, {})
        self.assertEqual(r, [
            {"title": "llama.cpp server — README", "url": "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
             "snippet": "The router mode serves several models & loads them on demand.", "source": "duckduckgo", "kind": "web",
             "year": "", "authors": "", "doi": "", "pdf": ""},
            {"title": "A plain link", "url": "https://example.org/plain-link", "snippet": "", "source": "duckduckgo", "kind": "web",
             "year": "", "authors": "", "doi": "", "pdf": ""}])
        self.assertEqual(len(seen), 1, "exactly one request per search, never a retry")
        self.assertIn(b"q=llama.cpp+router", seen[0].data, "the query is tidied before it is sent")







class Research(unittest.TestCase):
    def setUp(self):
        websearch._ddg["until"] = 0
        websearch._skips.clear()






    def test_one_source_failing_still_returns_the_rest(self):
        routes = research_routes() | {"duckduckgo": DDG_PAGE, "export.arxiv.org": 503}
        seen = []
        with serve(routes, seen=seen):
            r = websearch.search("large language model quantization", n=5)
        self.assertTrue(r)
        self.assertNotIn("arxiv", {x["source"] for x in r})
        self.assertTrue(any("export.arxiv.org" in req.full_url for req in seen))
        seen = []
        with serve(routes, seen=seen):
            r = websearch.search("large language model quantization", n=5)
        self.assertTrue(r)
        self.assertFalse(any("export.arxiv.org" in req.full_url for req in seen), "arXiv is left alone for a while after a 503")







    def test_no_keys_remain(self):
        self.assertEqual([k for k in websearch.__dict__ if "brave" in k or "tavily" in k], [])


if __name__ == "__main__":
    unittest.main()
