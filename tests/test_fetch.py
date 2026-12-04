"""Offline tests for scripts/fetch.py (no network)."""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fetch  # noqa: E402

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test feed</title>
<item><title>Monetary Policy Report - October 2026</title><link>https://bank.example/mpr-2026-10</link>
<pubDate>Wed, 28 Oct 2026 14:00:00 GMT</pubDate></item>
<item><title>Tender notice 42</title><link>/tenders/42</link></item>
<item><title>  Spaced   title   here </title><link>https://bank.example/a#frag</link></item>
<item><title>x</title><link>https://bank.example/too-short</link></item>
<item><title>Bad scheme</title><link>javascript:alert(1)</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom test</title>
<entry><title>Atom entry one</title><link href="https://atom.example/one"/><updated>2026-11-02T10:00:00Z</updated></entry>
</feed>"""

PAGE = b"""<html><body>
<nav><a href="/insights/memos">Memos</a><a href="/about">About</a></nav>
<div class="card"><a href="/insights/memo/is-it-a-bubble"><img alt=""></a>
  <a href="/insights/memo/is-it-a-bubble">Is It a Bubble?</a></div>
<div class="card"><a href="https://www.example.com/insights/memo/ai-hurtles-ahead">AI Hurtles Ahead</a></div>
<a href="/insights/memo/ai-hurtles-ahead#top">AI Hurtles Ahead (again)</a>
<a href="/insights/memo/x">ab</a>
</body></html>"""

LETTERS = b"""<html><body><a href="2024ltr.pdf">2024</a><a href="2023ltr.pdf">2023</a><a href="index.html">Home</a></body></html>"""


class FakeHttp:
    def __init__(self, pages, robots_block=()):
        self.pages = pages
        self.robots_block = set(robots_block)
        self.calls = []

    def allowed(self, url):
        return url not in self.robots_block

    def get(self, url):
        self.calls.append(url)
        if url not in self.pages:
            return fetch.Response(404, b"", {}, url)
        content = self.pages[url]
        if isinstance(content, Exception):
            raise content
        return fetch.Response(200, content, {}, url)


def test_parse_rss_basic():
    items = fetch.parse_rss(RSS, "https://bank.example/feed.xml")
    urls = [i["url"] for i in items]
    assert "https://bank.example/mpr-2026-10" in urls
    assert "https://bank.example/tenders/42" in urls          # relative link resolved
    assert "https://bank.example/a" in urls                   # fragment stripped
    assert not any("too-short" in u for u in urls)            # 1-char title dropped
    assert not any(u.startswith("javascript") for u in urls)  # unsafe scheme dropped
    mpr = next(i for i in items if i["url"].endswith("mpr-2026-10"))
    assert mpr["published"].startswith("2026-10-28T14:00:00")
    spaced = next(i for i in items if i["url"].endswith("/a"))
    assert spaced["title"] == "Spaced title here"


def test_parse_atom():
    items = fetch.parse_rss(ATOM, "https://atom.example/feed")
    assert items == [{"title": "Atom entry one", "url": "https://atom.example/one", "published": "2026-11-02T10:00:00+00:00"}]


def test_parse_page_picks_best_title_and_dedupes():
    pat = r"^https://www\.example\.com/insights/memo/[^/?#]+/?$"
    items = fetch.parse_page(PAGE, "https://www.example.com/insights/memos", pat)
    assert [i["url"] for i in items] == [
        "https://www.example.com/insights/memo/is-it-a-bubble",
        "https://www.example.com/insights/memo/ai-hurtles-ahead",
    ]
    assert items[0]["title"] == "Is It a Bubble?"
    assert items[1]["title"] == "AI Hurtles Ahead (again)"  # longer, still sensible text wins


def test_parse_page_title_template():
    items = fetch.parse_page(LETTERS, "https://www.berkshirehathaway.com/letters/letters.html",
                             r"letters/\d{4}ltr\.pdf$", "Berkshire letter ({text})")
    assert [i["title"] for i in items] == ["Berkshire letter (2024)", "Berkshire letter (2023)"]


def test_filters():
    items = [{"title": "Monetary Policy Report", "url": "u1"}, {"title": "Tender", "url": "u2"},
             {"title": "FX Daily: x", "url": "u3"}]
    assert [i["url"] for i in fetch.apply_filters(items, "monetary|fx", None)] == ["u1", "u3"]
    assert [i["url"] for i in fetch.apply_filters(items, None, "fx daily")] == ["u1", "u2"]


def test_check_source_errors_do_not_raise():
    http = FakeHttp({"https://ok.example/feed": RSS, "https://boom.example/feed": ConnectionError("down")},
                    robots_block={"https://blocked.example/feed"})
    src = {"id": "s", "type": "rss", "urls": ["https://ok.example/feed", "https://boom.example/feed",
                                              "https://blocked.example/feed", "https://missing.example/feed"]}
    res = fetch.check_source(src, http)
    assert res.ok and res.items                      # partial success still counts
    assert "robots.txt" in res.error and "HTTP 404" in res.error and "ConnectionError" in res.error
    assert "https://blocked.example/feed" not in http.calls  # never requested


def test_merge_baseline_then_new():
    stamp1, stamp2 = "2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"
    found1 = {"s": [{"title": "Old A", "url": "https://x/a", "published": None}]}
    merged, counts = fetch.merge([], found1, {"s"}, stamp1)
    assert merged[0]["baseline"] is True and counts["s"] == 0
    found2 = {"s": [{"title": "Old A", "url": "https://x/a", "published": "2026-11-30T00:00:00+00:00"},
                    {"title": "New B", "url": "https://x/b", "published": None}]}
    merged2, counts2 = fetch.merge(merged, found2, set(), stamp2)
    by_url = {r["url"]: r for r in merged2}
    assert by_url["https://x/a"]["first_seen"] == stamp1          # first_seen preserved
    assert by_url["https://x/a"]["published"].startswith("2026-11-30")  # date filled in later
    assert by_url["https://x/b"]["baseline"] is False and counts2["s"] == 1
    # same URL, new title (e.g. TD's monthly page) counts as a new report
    found3 = {"s": [{"title": "New B (December)", "url": "https://x/b", "published": None}]}
    _, counts3 = fetch.merge(merged2, found3, set(), stamp2)
    assert counts3["s"] == 1


def test_feed_is_valid_xml_and_excludes_baseline():
    reports = [
        {"id": "1", "title": "Fresh & <new>", "url": "https://x/1?a=1&b=2", "source": "s", "published": None,
         "first_seen": "2026-12-02T00:00:00+00:00", "baseline": False},
        {"id": "2", "title": "Backlog", "url": "https://x/2", "source": "s", "published": None,
         "first_seen": "2026-12-01T00:00:00+00:00", "baseline": True},
    ]
    xml = fetch.build_feed(reports, {"s": {"institution": "Inst"}}, "https://me.github.io/tracker/")
    root = ET.fromstring(xml)
    titles = [t.text for t in root.iter("title")]
    assert "Fresh & <new>" in titles and "Backlog" not in titles


def test_run_end_to_end(tmp_path):
    cfg = tmp_path / "sources.yaml"
    cfg.write_text("""
sources:
- id: bank
  name: Bank
  institution: Bank of Canada
  type: rss
  urls: [https://bank.example/feed.xml]
  include: 'Monetary Policy'
- id: memos
  name: Memos
  institution: Oaktree Capital Management
  type: page
  urls: [https://www.example.com/insights/memos]
  link_pattern: '^https://www\\.example\\.com/insights/memo/[^/?#]+/?$'
- id: broken
  name: Broken
  institution: GMO
  type: page
  urls: [https://gone.example/]
  link_pattern: 'x'
""", encoding="utf-8")
    http = FakeHttp({"https://bank.example/feed.xml": RSS, "https://www.example.com/insights/memos": PAGE})
    data, feed = tmp_path / "data", tmp_path / "feed.xml"
    logs = []
    assert fetch.run(http=http, data_dir=data, feed_file=feed, sources_file=cfg, log=logs.append) == 0
    reports = json.loads((data / "reports.json").read_text())["reports"]
    status = json.loads((data / "status.json").read_text())["sources"]
    assert {r["source"] for r in reports} == {"bank", "memos"}
    assert all(r["baseline"] for r in reports)               # first run = backlog
    assert status["bank"]["state"] == "ok" and status["broken"]["state"] == "error"
    assert status["memos"]["seeded"] and not status["broken"]["seeded"]
    # second run with one new memo -> exactly one new, non-baseline report
    http.pages["https://www.example.com/insights/memos"] = PAGE + b'<a href="/insights/memo/brand-new">Brand New Memo</a>'
    fetch.run(http=http, data_dir=data, feed_file=feed, sources_file=cfg, log=logs.append)
    reports = json.loads((data / "reports.json").read_text())["reports"]
    new = [r for r in reports if not r["baseline"]]
    assert [r["title"] for r in new] == ["Brand New Memo"]
    assert "Brand New Memo" in feed.read_text()


def test_real_config_is_valid():
    sources = fetch.load_sources()
    directory = json.loads((Path(fetch.ROOT) / "site" / "data" / "directory.json").read_text())
    names = {d["institution"] for d in directory["institutions"]}
    missing = [s["id"] for s in sources if s["institution"] not in names]
    assert not missing, f"sources whose institution is not in directory.json: {missing}"


@pytest.mark.parametrize("bad", ["type: ftp", "link_pattern: '('"])
def test_bad_config_rejected(tmp_path, bad):
    base = {"type: ftp": "- id: a\n  name: A\n  institution: X\n  type: ftp\n  urls: [u]\n",
            "link_pattern: '('": "- id: a\n  name: A\n  institution: X\n  type: page\n  urls: [u]\n  link_pattern: '('\n"}[bad]
    p = tmp_path / "s.yaml"
    p.write_text("sources:\n" + base, encoding="utf-8")
    with pytest.raises(Exception):
        fetch.load_sources(p)


def test_robots_rules(monkeypatch):
    class R:
        def __init__(self, code, text=""):
            self.status_code, self.text = code, text
    answers = {
        "https://a.example/robots.txt": R(200, "User-agent: *\nDisallow: /private/\n"),
        "https://b.example/robots.txt": R(404),
        "https://c.example/robots.txt": R(403),
    }
    http = fetch.Http(delay=0)
    monkeypatch.setattr(http.session, "get", lambda url, timeout: answers[url])
    assert http.allowed("https://a.example/public/feed.xml")
    assert not http.allowed("https://a.example/private/x")
    assert http.allowed("https://b.example/anything")      # no robots.txt
    assert not http.allowed("https://c.example/anything")  # robots.txt forbidden -> stay out
    assert http.robots_refused == {"c.example": 403}
    res = fetch.check_source({"id": "c", "type": "rss", "urls": ["https://c.example/feed"]}, http)
    assert "refused to serve its robots.txt (HTTP 403)" in res.error


def test_rss_title_edit_is_not_a_new_report():
    http = FakeHttp({"https://f.example/rss": RSS})
    src = {"id": "f", "type": "rss", "urls": ["https://f.example/rss"]}
    first = fetch.check_source(src, http).items
    merged, _ = fetch.merge([], {"f": first}, {"f"}, "2026-12-01T00:00:00+00:00")
    http.pages["https://f.example/rss"] = RSS.replace(b"Tender notice 42", b"Tender notice 42 (corrected)")
    second = fetch.check_source(src, http).items
    _, counts = fetch.merge(merged, {"f": second}, set(), "2026-12-02T00:00:00+00:00")
    assert counts["f"] == 0


def test_empty_results_are_explained():
    http = FakeHttp({"https://p.example/list": b"<html><a href='/a/b/c/deep-link'>Deep</a><a href='/x'>X</a></html>",
                     "https://f.example/rss": b"<html><body>Checking your browser</body></html>"})
    page = fetch.check_source({"id": "p", "type": "page", "urls": ["https://p.example/list"], "link_pattern": "nomatch"}, http)
    assert page.ok and not page.items and "none of its 2 links matched" in page.error and "deep-link" in page.error
    feed = fetch.check_source({"id": "f", "type": "rss", "urls": ["https://f.example/rss"]}, http)
    assert "not a readable feed" in feed.error and "Checking your browser" in feed.error
    filt = fetch.check_source({"id": "g", "type": "rss", "urls": ["https://p.example/rss"], "include": "zzz"},
                              FakeHttp({"https://p.example/rss": RSS}))
    assert "none matched the include/exclude filter" in filt.error and filt.filtered_out == 3


def test_filtered_out_feed_counts_as_working(tmp_path):
    cfg = tmp_path / "s.yaml"
    cfg.write_text("""
sources:
- id: alpha
  name: Alpha
  institution: GMO
  type: rss
  urls: [https://on.example/rss]
  include: zzz
""", encoding="utf-8")
    fetch.run(http=FakeHttp({"https://on.example/rss": RSS}), data_dir=tmp_path / "d", feed_file=tmp_path / "f.xml",
              sources_file=cfg, log=lambda m: None)
    st = json.loads((tmp_path / "d" / "status.json").read_text())
    entry = st["sources"]["alpha"] if isinstance(st.get("sources"), dict) else st["alpha"]
    assert entry["state"] == "ok" and "matched the filter" in entry["message"]


def test_disabled_sources_are_skipped(tmp_path):
    cfg = tmp_path / "s.yaml"
    cfg.write_text("""
sources:
- id: alpha
  name: Alpha
  institution: GMO
  type: rss
  urls: [https://on.example/rss]
- id: beta
  name: Beta
  institution: GMO
  type: rss
  urls: [https://off.example/rss]
  enabled: false
""", encoding="utf-8")
    http = FakeHttp({"https://on.example/rss": RSS})
    fetch.run(http=http, data_dir=tmp_path / "d", feed_file=tmp_path / "f.xml", sources_file=cfg, log=lambda m: None)
    assert http.calls == ["https://on.example/rss"]
    status = json.loads((tmp_path / "d" / "status.json").read_text())["sources"]
    assert list(status) == ["alpha"]


def test_probe_reports_feed_and_page():
    out = []
    http = FakeHttp({"https://f.example/rss": RSS, "https://p.example/": PAGE})
    fetch.probe("https://f.example/rss", log=out.append, http=http)
    assert any("Readable as a feed" in l for l in out)
    out.clear()
    fetch.probe("https://p.example/", r"/insights/memo/", log=out.append, http=http)
    assert any("links match the pattern" in l for l in out) and any("Is It a Bubble?" in l for l in out)


def test_title_clean():
    page = b'<a href="/r/one">Research \xe2\x80\xa2 December 04, 2026 Charts of the Week</a>'
    src = {"id": "g", "type": "page", "urls": ["https://g.example/"], "link_pattern": "/r/",
           "title_clean": r"^Research • \w+ \d{1,2}, \d{4}"}
    res = fetch.check_source(src, FakeHttp({"https://g.example/": page}))
    assert res.items[0]["title"] == "Charts of the Week"


def test_generic_link_text_uses_url():
    page = b'<a href="/article/canadian-housing-anatomy-of-a-correction/">Read the report</a>'
    items = fetch.parse_page(page, "https://c.example/", r"/article/")
    assert items[0]["title"] == "Canadian housing anatomy of a correction"


def test_card_heading_is_title_and_stubs_fall_back_to_url():
    page = b"""
    <a href="/insights/tokenization-2030"><span>Sustainability</span><h3>Tokenization 2030</h3><p>The tokenization of assets</p></a>
    <a href="/insights/ceo-succession-practices-2026">CEO Succession Practices in \xe2\x80\xa6</a>
    <a href="https://c.example/insights/bare-link-title">https://c.example/insights/bare-link-title</a>
    """
    items = fetch.parse_page(page, "https://c.example/", r"/insights/")
    assert [i["title"] for i in items] == ["Tokenization 2030", "Ceo succession practices 2026", "Bare link title"]


def test_in_page_links_and_title_from_url():
    page = (b'<a href="#main">Skip to main content</a><a href="/research/library">Research library home</a>'
            b'<a href="/research/library/gold-outlook-2027">Gold Outlook 2027 What lies ahead for gold next year</a>'
            b'<a href="/research/library/empty-icon"><img src="x.png"></a>')
    items = fetch.parse_page(page, "https://g.example/research/library", r"/research/library")
    assert [i["url"] for i in items] == ["https://g.example/research/library/gold-outlook-2027"]
    http = FakeHttp({"https://g.example/research/library": page})
    res = fetch.check_source({"id": "g", "type": "page", "urls": ["https://g.example/research/library"],
                              "link_pattern": "/research/library/", "title_from": "url"}, http)
    assert [i["title"] for i in res.items] == ["Gold outlook 2027"]


def test_malformed_href_does_not_sink_page():
    page = b'<a href="http://[bad/x">Broken</a><a href="/research/global-outlook-2027">Global Outlook 2027</a>'
    items = fetch.parse_page(page, "https://k.example/research", r"/research/")
    assert [i["title"] for i in items] == ["Global Outlook 2027"]


def test_switched_off_or_filtered_out_reports_are_removed(tmp_path):
    data = tmp_path / "d"
    data.mkdir()
    old = [
        {"id": "1", "source": "alpha", "title": "Keep: Financial Stability Report", "url": "https://a.example/fsr"},
        {"id": "2", "source": "alpha", "title": "Certificate of authorisation", "url": "https://a.example/coa"},
        {"id": "3", "source": "beta", "title": "Daily chart", "url": "https://b.example/daily"},
        {"id": "4", "source": "gone", "title": "Source removed from config", "url": "https://g.example/x"},
    ]
    for r in old:
        r.update(first_seen="2026-11-01T00:00:00Z", baseline=True)
    (data / "reports.json").write_text(json.dumps({"reports": old}), encoding="utf-8")
    cfg = tmp_path / "s.yaml"
    cfg.write_text("""
sources:
- id: alpha
  name: Alpha
  institution: GMO
  type: rss
  urls: [https://on.example/rss]
  include: Financial Stability
- id: beta
  name: Beta
  institution: GMO
  type: rss
  urls: [https://off.example/rss]
  enabled: false
""", encoding="utf-8")
    http = FakeHttp({"https://on.example/rss": RSS})
    fetch.run(http=http, data_dir=data, feed_file=tmp_path / "f.xml", sources_file=cfg, log=lambda m: None)
    kept = json.loads((data / "reports.json").read_text())["reports"]
    assert [r["url"] for r in kept] == ["https://a.example/fsr"]
    # a test run of one source leaves the others alone
    (data / "reports.json").write_text(json.dumps({"reports": old}), encoding="utf-8")
    fetch.run(only=["alpha"], http=http, data_dir=data, feed_file=tmp_path / "f.xml", sources_file=cfg, log=lambda m: None)
    assert len(json.loads((data / "reports.json").read_text())["reports"]) == 4
