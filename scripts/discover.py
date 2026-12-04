#!/usr/bin/env python3
"""Look for trackable feeds and report listings on publishers' pages.

For each start page it:
  * follows <link rel="alternate"> feed tags and links that mention RSS/feed,
  * tries common feed addresses on the same site (/feed/, /rss.xml, ...),
  * reads each candidate feed and reports how many items it has and how recent,
  * groups the page's own links by path (e.g. /insights/...) so a link_pattern can be written.

Writes nothing to the site. Results are printed, one JSON object per line prefixed "DISCOVER\t".

Usage:
  python scripts/discover.py --url https://www.example.com/research
  python scripts/discover.py --targets config/discover_targets.json   # [{"institution": ..., "urls": [...]}, ...]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch  # noqa: E402

COMMON_FEEDS = ["/feed/", "/rss/", "/rss.xml", "/feed.xml", "/index.xml", "/atom.xml"]
FEED_HINT = re.compile(r"(rss|/feed|atom|\.xml$)", re.I)
MAX_FEEDS = 10


def base_host(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def get(http: fetch.Http, url: str):
    """One polite attempt (no retries) so a slow site does not hold up the run."""
    if not http.allowed(url):
        return None, "robots.txt disallows"
    try:
        http._wait(urlparse(url).netloc)
        r = http.session.get(url, timeout=20)
        return fetch.Response(r.status_code, r.content, dict(r.headers), r.url), None
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}"


def describe_feed(http: fetch.Http, url: str) -> dict | None:
    r, err = get(http, url)
    if err or r is None or r.status >= 400:
        return None
    items = fetch.parse_rss(r.content, r.url)
    if not items:
        return None
    dates = sorted([i["published"] for i in items if i.get("published")], reverse=True)
    return {"feed": r.url, "items": len(items), "newest": dates[0][:10] if dates else None,
            "dated": len(dates), "sample": [i["title"][:90] for i in items[:4]]}


def clusters(r: fetch.Response) -> list[dict]:
    soup = BeautifulSoup(r.content, "html.parser")
    host = base_host(urlparse(r.url).netloc)
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    seen = set()
    for a in soup.find_all("a", href=True):
        u = fetch.resolve(r.url, a["href"])
        if not u or u in seen:
            continue
        seen.add(u)
        p = urlparse(u)
        if base_host(p.netloc) != host:
            continue
        segs = [s for s in p.path.split("/") if s]
        if len(segs) < 2:
            continue
        key = f"{p.netloc}/" + "/".join(segs[:2] if len(segs) > 2 else segs[:1]) + "/"
        groups[key].append((fetch.clean_text(a.get_text(" "))[:90], u))
    out = []
    for key, links in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(links) < 3:
            continue
        best = sorted(links, key=lambda t: -len(t[0]))[:3]
        out.append({"prefix": key, "links": len(links), "sample": [{"title": t, "url": u} for t, u in best]})
        if len(out) >= 6:
            break
    return out


def discover(institution: str, urls: list[str]) -> dict:
    http = fetch.Http(delay=0.5)
    result = {"institution": institution, "pages": [], "feeds": []}
    candidates: list[str] = []
    for start in urls:
        r, err = get(http, start)
        page = {"url": start}
        if err or r is None:
            page["error"] = err or "no response"
            result["pages"].append(page)
            continue
        ctype = (r.headers.get("Content-Type") or "").split(";")[0]
        page.update({"status": r.status, "final": r.url, "bytes": len(r.content), "type": ctype})
        if r.status < 400:
            if fetch.parse_rss(r.content, r.url):
                candidates.insert(0, r.url)  # the start URL is itself a feed
            else:
                soup = BeautifulSoup(r.content, "html.parser")
                for link in soup.find_all("link", href=True):
                    if "rss" in (link.get("type") or "") or "atom" in (link.get("type") or ""):
                        u = fetch.resolve(r.url, link["href"])
                        if u:
                            candidates.append(u)
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    text = fetch.clean_text(a.get_text(" ")).lower()
                    if FEED_HINT.search(href) or text in ("rss", "rss feed", "feed", "subscribe via rss"):
                        u = fetch.resolve(r.url, href)
                        if u and not u.endswith((".pdf", ".xlsx", ".xls", ".csv")):
                            candidates.append(u)
                page["clusters"] = clusters(r)
            p = urlparse(r.url)
            candidates += [f"{p.scheme}://{p.netloc}{c}" for c in COMMON_FEEDS]
        result["pages"].append(page)
    seen = set()
    for c in candidates:
        if c in seen or len(seen) >= MAX_FEEDS:
            continue
        seen.add(c)
        info = describe_feed(http, c)
        if info and info["feed"] not in {f["feed"] for f in result["feeds"]}:
            result["feeds"].append(info)
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", help="one start page")
    ap.add_argument("--targets", help="JSON file: list of {institution, urls}")
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args(argv)
    if args.url:
        targets = [{"institution": args.url, "urls": [args.url]}]
    elif args.targets:
        targets = json.loads(Path(args.targets).read_text(encoding="utf-8"))
    else:
        ap.error("give --url or --targets")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(discover, t["institution"], t["urls"]): t for t in targets}
        for f in as_completed(futs):
            try:
                res = f.result()
            except Exception as e:  # noqa: BLE001
                res = {"institution": futs[f]["institution"], "error": repr(e)}
            print("DISCOVER\t" + json.dumps(res, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
