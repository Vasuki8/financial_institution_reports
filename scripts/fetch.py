#!/usr/bin/env python3
"""Check every source in config/sources.yaml and update the site's data files.

Writes:
  site/data/reports.json  every report seen so far (title, link, dates, source)
  site/data/status.json   health of each source on the last run
  site/feed.xml           RSS feed of the newest reports, for feed readers

Usage:
  python scripts/fetch.py                     # check all sources
  python scripts/fetch.py --only oaktree-memos --dry-run   # test one source, write nothing
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser
from xml.sax.saxutils import escape

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "config" / "sources.yaml"
DATA_DIR = ROOT / "site" / "data"
FEED_FILE = ROOT / "site" / "feed.xml"

USER_AGENT = os.environ.get(
    "TRACKER_USER_AGENT",
    "FinanceResearchTracker/1.0 (+personal research aggregator; links to original publishers)",
)
TIMEOUT = 25
MAX_ITEMS_DEFAULT = 40
MAX_REPORTS_KEPT = 5000
FEED_SIZE = 60
MIN_TITLE_LEN = 4
MAX_TITLE_LEN = 250


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- HTTP ----

@dataclass
class Response:
    status: int
    content: bytes
    headers: dict
    url: str


class Http:
    """Polite HTTP client: one session, retries, robots.txt, per-host spacing."""

    def __init__(self, delay: float = 1.0):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
        self.delay = delay
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self.robots_refused: dict[str, int] = {}  # site -> HTTP status when robots.txt itself was refused

    def _wait(self, host: str) -> None:
        last = self._last_hit.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.delay:
                time.sleep(self.delay - gap)
        self._last_hit[host] = time.monotonic()

    def allowed(self, url: str) -> bool:
        parts = urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp: RobotFileParser | None = RobotFileParser()
            try:
                self._wait(parts.netloc)
                r = self.session.get(base + "/robots.txt", timeout=TIMEOUT)
                # Same rules as Python's RobotFileParser.read(): 401/403 means "keep out",
                # any other error means there is no robots.txt.
                if r.status_code in (401, 403):
                    rp.disallow_all = True
                    self.robots_refused[parts.netloc] = r.status_code
                elif r.status_code >= 400:
                    rp = None
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def get(self, url: str) -> Response:
        host = urlparse(url).netloc
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                self._wait(host)
                r = self.session.get(url, timeout=TIMEOUT)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                return Response(r.status_code, r.content, dict(r.headers), r.url)
            except requests.RequestException as e:
                last_err = e
                time.sleep(3 * (attempt + 1))
        raise RuntimeError(f"request failed: {last_err}")


# ------------------------------------------------------------- Parsing ----

def clean_text(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def struct_to_iso(st) -> str | None:
    if not st:
        return None
    try:
        return datetime(*st[:6], tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def safe_http_url(url: str | None) -> str | None:
    if not url:
        return None
    url, _ = urldefrag(url.strip())
    return url if urlparse(url).scheme in ("http", "https") else None


def resolve(base: str, href: str | None) -> str | None:
    """Absolute http(s) URL for a link, or None. A malformed href (e.g. "http://[bad") must not sink the page."""
    try:
        return safe_http_url(urljoin(base, href or ""))
    except ValueError:
        return None


def parse_rss(content: bytes, base_url: str) -> list[dict]:
    # Wrap bytes in BytesIO so feedparser never treats them as a URL or path.
    d = feedparser.parse(io.BytesIO(content), response_headers={"content-location": base_url})
    items = []
    for e in d.entries:
        url = resolve(base_url, e.get("link"))
        title = clean_text(e.get("title"))
        if not url or len(title) < MIN_TITLE_LEN:
            continue
        published = struct_to_iso(e.get("published_parsed") or e.get("updated_parsed"))
        items.append({"title": title[:MAX_TITLE_LEN], "url": url, "published": published})
    return items


GENERIC_LINK_TEXT = re.compile(
    r"^(read( more| the report| the article| article| now| full report)?|learn more|view( all| more| report| details)?|"
    r"download( the)?( report| pdf)?|more|details|click here|explore|see more|full report|report)\W*$", re.I)


def better_title(text: str, url: str) -> str:
    """Swap link text that names nothing ("Read the report", the bare address, a "…" stub) for the address's last part."""
    slug = title_from_url(url)
    if not text:
        return text  # image-only links are dropped, not guessed at
    if GENERIC_LINK_TEXT.match(text) or text.rstrip("/") == url.rstrip("/"):
        return slug
    if re.search(r"(…|\.\.\.)$", text) and len(slug) > len(text.rstrip("….")) - 2:
        return slug
    return text


def title_from_url(url: str) -> str:
    slug = [s for s in urlparse(url).path.split("/") if s][-1] if urlparse(url).path.strip("/") else url
    slug = re.sub(r"\.(html?|aspx?|php|pdf)$", "", slug)
    words = re.sub(r"[-_]+", " ", slug).strip()
    return words[:1].upper() + words[1:]


def parse_page(content: bytes, base_url: str, link_pattern: str, title_template: str | None = None) -> list[dict]:
    soup = BeautifulSoup(content, "html.parser")
    pat = re.compile(link_pattern)
    best: dict[str, str] = {}
    order: list[str] = []
    page_url = urldefrag(base_url)[0].rstrip("/")
    for a in soup.find_all("a", href=True):
        if a["href"].strip().startswith("#"):
            continue  # "Skip to main content" and other in-page jumps
        url = resolve(base_url, a["href"])
        if not url or not pat.search(url) or url.rstrip("/") == page_url:
            continue
        # A card link often wraps a label, a heading and a blurb; the heading is the title.
        heading = a.find(["h1", "h2", "h3", "h4", "h5"])
        text = clean_text(heading.get_text(" ")) if heading else ""
        if len(text) < MIN_TITLE_LEN:
            text = clean_text(a.get_text(" ")) or clean_text(a.get("title")) or clean_text(a.get("aria-label"))
        if url not in best:
            order.append(url)
            best[url] = text
        else:
            # Several anchors can point at one report (image + headline): keep the most descriptive one.
            cur = best[url]
            if (len(text) <= MAX_TITLE_LEN and len(text) > len(cur)) or len(cur) > MAX_TITLE_LEN:
                best[url] = text
    items = []
    for url in order:
        text = best[url][:MAX_TITLE_LEN]
        if not title_template:
            text = better_title(text, url)
        title = title_template.format(text=text) if title_template else text
        if len(clean_text(text)) < (1 if title_template else MIN_TITLE_LEN):
            continue
        items.append({"title": title, "url": url, "published": None})
    return items


def apply_filters(items: list[dict], include: str | None, exclude: str | None) -> list[dict]:
    inc = re.compile(include, re.I) if include else None
    exc = re.compile(exclude, re.I) if exclude else None
    out = []
    for it in items:
        hay = f"{it['title']} {it['url']}"
        if inc and not inc.search(hay):
            continue
        if exc and exc.search(hay):
            continue
        out.append(it)
    return out


def in_scope(reports: list[dict], sources: list[dict]) -> list[dict]:
    """Keep only reports from sources that are switched on, and only those the source's current
    include/exclude filter would still keep. Tightening a filter or switching a source off thus
    also clears what it collected earlier (the history stays in git)."""
    by_id = {s["id"]: s for s in sources}
    return [r for r in reports
            if r["source"] in by_id and apply_filters([r], by_id[r["source"]].get("include"),
                                                      by_id[r["source"]].get("exclude"))]


def item_id(url: str, title: str) -> str:
    key = f"{url}|{clean_text(title).lower()}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------ One source ---

@dataclass
class SourceResult:
    ok: bool
    items: list[dict] = field(default_factory=list)
    error: str | None = None
    http_status: int | None = None
    filtered_out: int = 0  # items a fully working source returned that the include/exclude filter removed


def check_source(src: dict, http: Http) -> SourceResult:
    items: list[dict] = []
    errors: list[str] = []
    hints: list[str] = []
    status = None
    for url in src["urls"]:
        try:
            if not http.allowed(url):
                refused = getattr(http, "robots_refused", {}).get(urlparse(url).netloc)
                errors.append(f"the site refused to serve its robots.txt (HTTP {refused}), which counts as "
                              f"'keep out' - usually a temporary block on GitHub's servers" if refused
                              else f"robots.txt disallows {url}")
                continue
            r = http.get(url)
            status = r.status
            if r.status >= 400:
                errors.append(f"HTTP {r.status} from {url}")
                continue
            if src["type"] == "rss":
                got = parse_rss(r.content, r.url)
            else:
                got = parse_page(r.content, r.url, src["link_pattern"], src.get("title_template"))
            if not got:
                hints.append(diagnose(src, r))
            items.extend(got)
        except Exception as e:  # keep going: one bad source must not stop the run
            errors.append(f"{type(e).__name__}: {e} ({url})")
    if src.get("title_from") == "url":
        for it in items:  # for cards whose title and blurb run together in one link
            it["title"] = title_from_url(it["url"])
    if src.get("title_clean"):
        cleaner = re.compile(src["title_clean"])
        for it in items:
            it["title"] = clean_text(cleaner.sub(" ", it["title"])) or it["title"]
            if src["type"] == "page" and not src.get("title_template"):
                it["title"] = better_title(it["title"], it["url"])
    before = len(items)
    items = apply_filters(items, src.get("include"), src.get("exclude"))
    if before and not items:
        hints.append(f"{before} item(s) found, none matched the include/exclude filter")
    # Identity of a report: feeds keep stable URLs, so the URL alone (an edited title is not a
    # new report). Listing pages sometimes reuse one URL per series (e.g. TD's monthly
    # "ca-employment" page), so there URL + title.
    for it in items:
        it["key"] = item_id(it["url"], it["title"] if src["type"] == "page" else "")
    # de-duplicate within the source, keep order
    seen, uniq = set(), []
    for it in items:
        k = it["key"]
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    uniq = uniq[: int(src.get("max_items", MAX_ITEMS_DEFAULT))]
    ok = not errors or bool(uniq)
    message = "; ".join(errors + ([] if uniq else hints)) or None
    return SourceResult(ok=ok, items=uniq, error=message, http_status=status,
                        filtered_out=0 if errors else before - len(items))


def diagnose(src: dict, r: Response) -> str:
    """Explain an empty result, so a broken source can be fixed from the Source health page."""
    ctype = (r.headers.get("Content-Type") or r.headers.get("content-type") or "?").split(";")[0]
    if src["type"] == "rss":
        start = clean_text(r.content[:120].decode("utf-8", "replace"))
        return f"{r.url} returned {ctype} that is not a readable feed (starts: {start[:80]!r}) – possibly a bot-check page"
    soup = BeautifulSoup(r.content, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        u = resolve(r.url, a["href"])
        if u and u not in links:
            links.append(u)
    sample = sorted(links, key=lambda u: -len(urlparse(u).path))[:3]
    return (f"{r.url} ({ctype}, {len(r.content):,} bytes): none of its {len(links)} links matched link_pattern"
            + (f"; longest links: {', '.join(sample)}" if sample else " – the list is probably loaded by JavaScript"))


# --------------------------------------------------------------- Merge ----

def merge(existing: list[dict], found: dict[str, list[dict]], first_run: set[str], stamp: str) -> tuple[list[dict], dict[str, int]]:
    """Add newly found items; keep first_seen for ones already known.

    Items from a source's very first successful run are marked baseline=True,
    so the site and feed do not present a backlog as 'new'.
    """
    by_id = {r["id"]: r for r in existing}
    new_counts: dict[str, int] = {}
    for sid, items in found.items():
        n = 0
        for it in items:
            rid = it.get("key") or item_id(it["url"], it["title"])
            if rid in by_id:
                rec = by_id[rid]
                if not rec.get("published") and it.get("published"):
                    rec["published"] = it["published"]
                continue
            by_id[rid] = {
                "id": rid,
                "title": it["title"],
                "url": it["url"],
                "source": sid,
                "published": it.get("published"),
                "first_seen": stamp,
                "baseline": sid in first_run,
            }
            if sid not in first_run:
                n += 1
        new_counts[sid] = n
    merged = sorted(by_id.values(), key=sort_key, reverse=True)
    return merged[:MAX_REPORTS_KEPT], new_counts


def sort_key(r: dict) -> str:
    if r.get("published"):
        return r["published"]
    if r.get("baseline"):
        return ""  # undated backlog sorts last
    return r["first_seen"]


# ---------------------------------------------------------------- Feed ----

def build_feed(reports: list[dict], sources: dict[str, dict], site_url: str) -> str:
    fresh = [r for r in reports if not r.get("baseline")]
    fresh.sort(key=lambda r: r["first_seen"], reverse=True)
    fresh = fresh[:FEED_SIZE]
    link = site_url or "https://github.com/"
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "<channel>",
        "<title>Finance Research Tracker – new reports</title>",
        f"<link>{escape(link)}</link>",
        "<description>New reports from central banks, banks and fund houses. Links go to the original publishers.</description>",
    ]
    if site_url:
        out.append(f'<atom:link href="{escape(site_url.rstrip("/") + "/feed.xml")}" rel="self" type="application/rss+xml"/>')
    for r in fresh:
        src = sources.get(r["source"], {})
        when = datetime.fromisoformat(r.get("published") or r["first_seen"])
        out += [
            "<item>",
            f"<title>{escape(r['title'])}</title>",
            f"<link>{escape(r['url'])}</link>",
            f"<guid isPermaLink=\"false\">{r['id']}</guid>",
            f"<pubDate>{format_datetime(when)}</pubDate>",
            f"<category>{escape(src.get('institution', ''))}</category>",
            "</item>",
        ]
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)


# ----------------------------------------------------------------- Main ---

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load_sources(path: Path = SOURCES_FILE) -> list[dict]:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = cfg["sources"]
    ids = set()
    for s in sources:
        for key in ("id", "name", "institution", "type", "urls"):
            if key not in s:
                raise ValueError(f"source {s.get('id', '?')} is missing '{key}'")
        if not isinstance(s["id"], str):
            raise ValueError(f"source id {s['id']!r} must be text – quote it in the YAML (e.g. id: 'on')")
        if s["id"] in ids:
            raise ValueError(f"duplicate source id {s['id']}")
        ids.add(s["id"])
        if s["type"] not in ("rss", "page"):
            raise ValueError(f"source {s['id']}: type must be rss or page")
        if s["type"] == "page" and not s.get("link_pattern"):
            raise ValueError(f"source {s['id']}: page sources need link_pattern")
        for key in ("link_pattern", "include", "exclude", "title_clean"):
            if s.get(key):
                re.compile(s[key])
        if isinstance(s["urls"], str):
            s["urls"] = [s["urls"]]
    return sources


def run(only: Iterable[str] | None = None, dry_run: bool = False, http: Http | None = None,
        data_dir: Path = DATA_DIR, feed_file: Path = FEED_FILE, sources_file: Path = SOURCES_FILE,
        log: Callable[[str], None] = print) -> int:
    all_sources = load_sources(sources_file)
    # enabled: false keeps a source in the file without checking it (--only still can, for testing)
    sources = [s for s in all_sources if s.get("enabled", True) is not False]
    if only:
        wanted = set(only)
        unknown = wanted - {s["id"] for s in all_sources}
        if unknown:
            log(f"unknown source id(s): {', '.join(sorted(unknown))}")
            return 2
        sources = [s for s in all_sources if s["id"] in wanted]
    http = http or Http()
    stamp = now_iso()
    reports = load_json(data_dir / "reports.json", {"reports": []})["reports"]
    status = load_json(data_dir / "status.json", {"sources": {}})
    prev = status.get("sources", {})

    found: dict[str, list[dict]] = {}
    first_run: set[str] = set()
    for src in sources:
        res = check_source(src, http)
        p = prev.get(src["id"], {})
        # A source is "seeded" once we have seen its current backlog. Items found on the
        # seeding run are marked baseline so a backlog is not announced as new.
        # Filtered RSS feeds can legitimately return nothing, so a clean fetch seeds them;
        # a page watcher seeds only when it finds links (an empty page usually means breakage).
        seeds_now = res.ok and (bool(res.items) or src["type"] == "rss")
        if res.ok and res.items:
            found[src["id"]] = res.items
            if not p.get("seeded"):
                first_run.add(src["id"])
        if not res.ok:
            state, message = "error", res.error
        elif not res.items and res.filtered_out:
            # The source answered fine; this run's items just weren't the kind this source keeps.
            state = "ok"
            message = f"Working. None of its latest {res.filtered_out} items matched the filter this run."
        elif not res.items:
            state = "empty"
            message = ("No matching items this run. Normal for filtered or infrequent feeds; "
                       "if it persists for a page source, its link_pattern may need updating.")
            if res.error:
                message = f"{res.error}. {message}"
        else:
            state, message = "ok", res.error  # res.error here = a partial failure on one of several URLs
        prev[src["id"]] = {
            "name": src["name"],
            "institution": src["institution"],
            "type": src["type"],
            "urls": src["urls"],
            "verified": str(src.get("verified")) if src.get("verified") else None,
            "note": src.get("note"),
            "state": state,
            "seeded": bool(p.get("seeded") or seeds_now),
            "last_attempt": stamp,
            "last_success": stamp if res.ok else p.get("last_success"),
            "last_items": stamp if res.items else p.get("last_items"),
            "items_found": len(res.items),
            "new_items": 0,
            "message": message,
            "http_status": res.http_status,
        }
        flag = {"ok": "OK  ", "empty": "EMPTY", "error": "ERR "}[state]
        log(f"[{flag}] {src['id']:<22} {len(res.items):>3} items  {message or ''}")
        if dry_run:
            for it in res.items[:10]:
                log(f"       - {it['title'][:90]}  <{it['url']}>  {it.get('published') or ''}")

    merged, new_counts = merge(reports, found, first_run, stamp)
    for sid, n in new_counts.items():
        prev[sid]["new_items"] = n
    total_new = sum(new_counts.values())
    if not only:  # a test run of a few sources must not drop everyone else's reports
        before = len(merged)
        merged = in_scope(merged, sources)
        if before != len(merged):
            log(f"Removed {before - len(merged)} report(s) from switched-off sources or no longer matching a filter.")
    log(f"\n{total_new} new report(s); {len(merged)} kept in total.")
    if dry_run:
        log("Dry run: nothing written.")
        return 0

    # keep status for sources removed from the config out of the file
    all_ids = {s["id"] for s in all_sources if s.get("enabled", True) is not False}
    status = {"generated": stamp, "sources": {k: v for k, v in prev.items() if k in all_ids}}
    src_meta = {s["id"]: {"name": s["name"], "institution": s["institution"]} for s in all_sources}
    write_json(data_dir / "reports.json", {"generated": stamp, "sources": src_meta, "reports": merged})
    write_json(data_dir / "status.json", status)
    feed_file.write_text(build_feed(merged, src_meta, os.environ.get("SITE_URL", "")), encoding="utf-8")
    return 0


def probe(url: str, pattern: str | None = None, log: Callable[[str], None] = print, http: Http | None = None) -> int:
    """Fetch one URL and show what the tracker would see. Writes nothing."""
    http = http or Http()
    log(f"robots.txt allows: {http.allowed(url)}")
    r = http.get(url)
    ctype = (r.headers.get("Content-Type") or r.headers.get("content-type") or "?")
    log(f"HTTP {r.status}  {ctype}  {len(r.content):,} bytes  final URL: {r.url}")
    log("starts: " + repr(clean_text(r.content[:300].decode('utf-8', 'replace'))))
    items = parse_rss(r.content, r.url)
    if items:
        log(f"\nReadable as a feed – {len(items)} items:")
        for it in items[:15]:
            log(f"  - {it['title'][:100]}  <{it['url']}>  {it.get('published') or ''}")
        return 0
    soup = BeautifulSoup(r.content, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        u = resolve(r.url, a["href"])
        if u and u not in [l[0] for l in links]:
            links.append((u, clean_text(a.get_text(" "))[:80]))
    if pattern:
        got = parse_page(r.content, r.url, pattern)
        log(f"\nNot a feed. {len(got)} of {len(links)} links match the pattern:")
        for it in got[:20]:
            log(f"  - {it['title'][:100]}  <{it['url']}>")
    else:
        log(f"\nNot a feed. {len(links)} links on the page; the 25 with the longest paths:")
        for u, t in sorted(links, key=lambda x: -len(urlparse(x[0]).path))[:25]:
            log(f"  - {t}  <{u}>")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", metavar="ID", help="check only these source ids")
    ap.add_argument("--dry-run", action="store_true", help="print what would be found; write nothing")
    ap.add_argument("--probe", metavar="URL", help="show what the tracker sees at one URL (writes nothing)")
    ap.add_argument("--pattern", metavar="REGEX", help="with --probe: list the links matching this link_pattern")
    args = ap.parse_args(argv)
    if args.probe:
        return probe(args.probe, args.pattern)
    return run(only=args.only, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
