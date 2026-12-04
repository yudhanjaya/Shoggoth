"""Web search for the chat: sources that allow automated use without a key, asked in parallel.

Every search leaves the computer, so the chat asks the person before each one (see pi/shoggoth-gate.js) and Settings can switch it
off. The sources are OpenAlex, arXiv, Crossref, PubMed, Wikipedia, Open Library and the Internet Archive, with DuckDuckGo's
plain-HTML results page as one best-effort web source among them (free and keyless, but a page, not an API, so it is asked exactly
once per search and left alone for a while after a refusal). Each source is asked at most once per search; one that answers 429 or
5xx is skipped for a while; if nothing comes back at all, the failure is one sentence a person can act on.
"""
import concurrent.futures
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree

VERSION = "dev"    # server.py sets this to its own version (as it does for hf and lan), so the APIs see User-Agent: Shoggoth/<version>
UA_HOME = "https://github.com/yudhanjaya/Shoggoth"
DDG_URL = "https://html.duckduckgo.com/html/"
DDG_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"   # DuckDuckGo's results page refuses obvious bots
COOLDOWN = 15 * 60                 # seconds to leave a source alone after it refuses or drowns
MAX_SNIPPET = 500                  # a search shows the first 500 characters of a description, never the whole abstract
ATOM = "{http://www.w3.org/2005/Atom}"
_ddg = {"until": 0}
_skips = {}                        # source name -> a time before which it is not asked again
_RESULT = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|\Z)', re.S)
_SNIPPET = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)


class SearchError(RuntimeError):
    """A failure with a sentence a person can read; `code` is the HTTP status behind it, when there was one."""
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


def _text(fragment):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).split())


def _target(href):
    """DuckDuckGo wraps every link in a redirect (//duckduckgo.com/l/?uddg=<real url>); unwrap it."""
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    return q["uddg"][0] if "uddg" in q else href


def _ua():
    return "Shoggoth/%s (research search; %s)" % (VERSION, UA_HOME)


def _get(source, name):
    """The answer's bytes, or a SearchError with a sentence: the source's own status, or one about the connection."""
    if isinstance(source, str):
        source = urllib.request.Request(source, headers={"User-Agent": _ua()})
    try:
        with urllib.request.urlopen(source, timeout=12) as r:
            return r.read(2_000_000)
    except urllib.error.HTTPError as e:
        raise SearchError("%s answered %s. Try again in a little while." % (name, e.code), code=e.code)
    except (urllib.error.URLError, OSError) as e:
        raise SearchError("Couldn't reach %s (%s)." % (name, getattr(e, "reason", e)))


def _result(title, url, snippet, source, kind, year="", authors="", doi="", pdf=""):
    """One result in the shape every source returns, with "" for whatever that source doesn't know."""
    return {"title": _text(title), "url": url, "snippet": _text(snippet)[:MAX_SNIPPET], "source": source, "kind": kind,
            "year": str(year or ""), "authors": authors, "doi": _doi(doi), "pdf": pdf or ""}


def _doi(d):
    """A DOI as a link: the sources give either the bare number or the link."""
    d = (d or "").strip()
    return d if d.startswith("http") else ("https://doi.org/" + d if d else "")


def _openalex(query, n, cfg):
    params = {"search": query, "per-page": n,
              "select": "title,doi,publication_year,authorships,abstract_inverted_index,open_access,primary_location"}
    email = (cfg.get("email") or "").strip()
    if email:
        params["mailto"] = email          # OpenAlex gives searches sent with an email their own daily allowance
    data = json.loads(_get("https://api.openalex.org/works?" + urllib.parse.urlencode(params), "OpenAlex"))
    out = []
    for w in data.get("results") or []:
        oa = w.get("open_access") or {}
        loc = w.get("primary_location") or {}
        out.append(_result(w.get("title"), loc.get("landing_page_url") or w.get("doi"),
                           _inverted(w.get("abstract_inverted_index")), "openalex", "paper", year=w.get("publication_year"),
                           authors=", ".join(a["author"]["display_name"] for a in w.get("authorships") or [] if a.get("author")),
                           doi=w.get("doi"), pdf=(oa.get("oa_url") or "") if oa.get("is_oa") else ""))
    return out[:n]


def _inverted(inv):
    """OpenAlex ships an abstract as word -> positions; put the words back in their order."""
    if not inv:
        return ""
    words = {}
    for word, positions in inv.items():
        for p in positions:
            words[p] = word
    return " ".join(words[i] for i in sorted(words))


def _arxiv(query, n, cfg):
    # every word must match: arXiv reads "all:a b c" as all:a OR b OR c, which buries the papers that have all three
    words = [w for w in re.split(r"[^\w.+-]+", query) if w and w.upper() not in ("AND", "OR", "ANDNOT")]
    terms = " AND ".join("all:" + w for w in words) or "all:" + query
    page = _get("https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"search_query": terms, "max_results": n}), "arXiv")
    try:
        root = ElementTree.fromstring(page)
    except ElementTree.ParseError:
        return []
    out = []
    for e in root.findall(ATOM + "entry"):
        pdf = ""
        for link in e.findall(ATOM + "link"):
            if link.get("type") == "application/pdf":
                pdf = link.get("href") or ""
        year = (e.findtext(ATOM + "published") or "")[:4]
        out.append(_result(e.findtext(ATOM + "title"), e.findtext(ATOM + "id"), e.findtext(ATOM + "summary"),
                           "arxiv", "paper", year=year if year.isdigit() else "",
                           authors=", ".join(a.text or "" for a in e.findall(ATOM + "author/" + ATOM + "name")), pdf=pdf))
    return out[:n]


def _crossref(query, n, cfg):
    params = {"query": query, "rows": n, "select": "DOI,title,author,issued,container-title,abstract"}
    data = json.loads(_get("https://api.crossref.org/works?" + urllib.parse.urlencode(params), "Crossref"))
    out = []
    for it in (data.get("message") or {}).get("items") or []:
        issued = ((it.get("issued") or {}).get("date-parts") or [[None]])[0]
        out.append(_result((it.get("title") or [""])[0], _doi(it.get("DOI")), it.get("abstract"), "crossref", "paper",
                           year=issued[0] if issued else "",
                           authors=", ".join(" ".join(x for x in (a.get("given"), a.get("family")) if x) for a in it.get("author") or []),
                           doi=it.get("DOI")))
    return out[:n]


def _pubmed(query, n, cfg):
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    found = json.loads(_get(base + "esearch.fcgi?" + urllib.parse.urlencode({"db": "pubmed", "term": query, "retmode": "json", "retmax": n}), "PubMed"))
    ids = (found.get("esearchresult") or {}).get("idlist") or []
    if not ids:
        return []
    data = json.loads(_get(base + "esummary.fcgi?" + urllib.parse.urlencode({"db": "pubmed", "id": ",".join(ids), "retmode": "json"}), "PubMed"))
    docs = data.get("result") or {}
    out = []
    for pid in docs.get("uids") or ids:
        d = docs.get(pid) or {}
        doi = next((a.get("idvalue") for a in d.get("articleids") or [] if a.get("idtype") == "doi" and a.get("idvalue")), "")
        doi = doi or (d.get("elocationid") or "").split("doi:")[-1].strip()
        year = str(d.get("pubdate") or "")[:4]
        out.append(_result(d.get("title"), "https://pubmed.ncbi.nlm.nih.gov/%s/" % pid, d.get("fulljournalname"),
                           "pubmed", "paper", year=year if year.isdigit() else "", authors=", ".join(
                               a.get("name") or "" for a in d.get("authors") or []), doi=doi))
    return out[:n]


def _wikipedia(query, n, cfg):
    data = json.loads(_get("https://en.wikipedia.org/w/rest.php/v1/search/page?" + urllib.parse.urlencode({"q": query, "limit": n}), "Wikipedia"))
    return [_result(p.get("title"), "https://en.wikipedia.org/wiki/" + urllib.parse.quote(p.get("key") or ""), p.get("excerpt"),
                    "wikipedia", "background") for p in data.get("pages") or []][:n]


def _openlibrary(query, n, cfg):
    params = {"q": query, "limit": n, "fields": "key,title,author_name,first_publish_year"}
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params), "Open Library"))
    return [_result(d.get("title"), "https://openlibrary.org" + (d.get("key") or ""), "", "openlibrary", "book",
                    year=d.get("first_publish_year"), authors=", ".join(d.get("author_name") or []))
            for d in data.get("docs") or []][:n]


def _archive(query, n, cfg):
    params = {"q": query, "rows": n, "output": "json", "fl[]": ["identifier", "title", "creator", "year", "description"]}
    data = json.loads(_get("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params), "the Internet Archive"))

    def one(v):                        # the archive gives a field as a string or a list of strings
        return v[0] if isinstance(v, list) and v else (v or "")

    out = []
    for d in (data.get("response") or {}).get("docs") or []:
        creator = d.get("creator")
        out.append(_result(one(d.get("title")), "https://archive.org/details/" + str(one(d.get("identifier"))),
                           one(d.get("description")), "archive", "book", year=one(d.get("year")),
                           authors=", ".join(creator) if isinstance(creator, list) else (creator or "")))
    return out[:n]


def _duckduckgo(query, n, cfg):
    query = " ".join(str(query or "").split())[:300]
    left = _ddg["until"] - time.time()
    if left > 0:
        raise SearchError("DuckDuckGo is refusing searches from this computer, so Shoggoth is leaving it alone for another %d minutes." % (left // 60 + 1))
    req = urllib.request.Request(DDG_URL, data=urllib.parse.urlencode({"q": query}).encode(),
                                 headers={"User-Agent": DDG_UA, "Accept-Language": "en", "Content-Type": "application/x-www-form-urlencoded"})
    try:
        page = _get(req, "DuckDuckGo").decode("utf8", "replace")
    except SearchError as e:
        if e.code in (202, 403, 429):                # a refusal, not a breakdown: DuckDuckGo allows no retries
            _ddg["until"] = time.time() + COOLDOWN
            raise SearchError("DuckDuckGo refused the search.", code=e.code)
        raise
    out = []
    for href, title, rest in _RESULT.findall(page):
        url = _target(href)
        if not url.startswith("http") or "duckduckgo.com/y.js" in url:      # skip ads
            continue
        m = _SNIPPET.search(rest)
        out.append(_result(title, url, m.group(1) if m else "", "duckduckgo", "web"))
    if out:
        return out[:n]
    if re.search(r"anomaly|challenge|captcha|unusual traffic", page, re.I):
        _ddg["until"] = time.time() + COOLDOWN
        raise SearchError("DuckDuckGo asked for a human check, so it refused the search.")
    return []


SOURCES = {
    "openalex": ("paper", _openalex),
    "arxiv": ("paper", _arxiv),
    "crossref": ("paper", _crossref),
    "pubmed": ("paper", _pubmed),
    "wikipedia": ("background", _wikipedia),
    "openlibrary": ("book", _openlibrary),
    "archive": ("book", _archive),
    "duckduckgo": ("web", _duckduckgo),
}
KIND_ORDER = ("paper", "background", "book", "web")
KIND_GROUPS = {"papers": "paper", "background": "background", "books": "book", "web": "web"}


def _merged(lists, n):
    """Put the sources' answers together: each source's first result before its second, papers first, then background, books and
    web; a work another source already gave (same DOI) is dropped; n results per kind, 3*n in all."""
    seen, out = set(), []
    for kind in KIND_ORDER:
        ranked = [lists[name] for name, (k, _) in SOURCES.items() if k == kind and lists.get(name)]
        kept = 0
        for rank in range(max((len(l) for l in ranked), default=0)):
            for l in ranked:
                if kept >= n or rank >= len(l):
                    continue
                r = l[rank]
                doi = (r.get("doi") or "").lower()
                if doi and doi in seen:
                    continue
                if doi:
                    seen.add(doi)
                out.append(r)
                kept += 1
    return out[:3 * n]


def search(query, n=8, cfg=None, kinds=("all",)):
    """[{title, url, snippet, source, kind, year, authors, doi, pdf}, ...]: every source asked once, in parallel, and the answers
    merged. `cfg` holds the settings ({"enabled", "email"}; anything else in it is ignored). Raises SearchError with a sentence a
    person can read."""
    cfg = cfg or {}
    query = " ".join(str(query or "").split())[:300]
    if not query:
        raise SearchError("There was nothing to search for.")
    n = max(1, min(int(n or 8), 10))
    if isinstance(kinds, str):
        kinds = (kinds,)
    wanted = {KIND_GROUPS[k] for k in kinds if k in KIND_GROUPS} or set(KIND_ORDER)
    now = time.time()
    todo = [(name, fn) for name, (kind, fn) in SOURCES.items() if kind in wanted and _skips.get(name, 0) <= now]
    lists, failed = {}, []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo) or 1) as pool:
        futures = {pool.submit(fn, query, n, cfg): name for name, fn in todo}
        try:
            for fut in concurrent.futures.as_completed(futures, timeout=30):
                name = futures[fut]
                try:
                    lists[name] = fut.result()
                except SearchError as e:
                    failed.append(name)
                    if e.code == 429 or 500 <= e.code <= 599:      # refused or drowning: leave this source alone for a while
                        _skips[name] = time.time() + COOLDOWN
                except Exception:
                    failed.append(name)      # one source with a broken answer must not sink the whole search
        except concurrent.futures.TimeoutError:
            pass                             # each request has its own 12 s timeout; the straggler is dropped
    out = _merged(lists, n)
    if not out:
        if failed and not lists:             # nobody answered at all; sources that answered with nothing mean no results
            raise SearchError("Couldn't reach any search source. Check your internet connection.")
        raise SearchError("No results for that search.")
    return out
