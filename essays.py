#!/usr/bin/env python3
"""Print new essays from the writers in essays.txt, one "title | writer | date | URL" line each, for curate.sh.

Left out: paid posts, videos, articles that the paper had, sites that feeds.txt already sends to
KOReader, and writers who were in the paper in the last 7 days. The articles of today do not count. The writer comes from the feed, because
Aeon has many writers on one site and a blog feed often names none.
"""
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import picked
import rules

ROOT = Path(__file__).resolve().parent
PER_FEED = 6
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
CREATOR = "{http://purl.org/dc/elements/1.1/}creator"


def when(text: str) -> datetime:
    try:
        d = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        d = datetime.fromisoformat(text)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def host(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def parse(feed: bytes) -> list[dict]:
    found = []
    for item in ET.fromstring(feed).iter("item"):
        try:
            link = item.findtext("link").strip()
            found.append({"title": rules.one_line(item.findtext("title")), "date": when(item.findtext("pubDate").strip()),
                          "url": re.sub(r"\?utm_.*$", "", link),
                          "writer": f"{host(link)} {rules.one_line(item.findtext(CREATOR) or '')}".strip(),
                          "paid": rules.paid_post(item.findtext(CONTENT) or "")})
        except (AttributeError, TypeError, ValueError):
            continue
    return found


def choose(items: list[dict], now: datetime, days: int, seen: set[str], resting: set[str], skip_hosts: set[str]) -> list[dict]:
    ok = [i for i in items if i["url"].startswith("https://") and 0 <= (now - i["date"]).days <= days
          and not i["paid"] and "/videos/" not in i["url"] and host(i["url"]) not in skip_hosts
          and picked.key(i["url"]) not in seen and i["writer"] not in resting]
    return sorted(ok, key=lambda i: i["date"], reverse=True)[:PER_FEED]


def main() -> None:
    sections = rules.Sections.load(ROOT / "sections.txt")
    days = max([s.max_age for s in sections.values()], default=rules.NEWS_DAYS)
    feeds = rules.feed_urls(ROOT / "essays.txt")
    skip_hosts = {host(u) for u in rules.feed_urls(ROOT / "feeds.txt")}
    lists, fetched = [], []
    for n, url in enumerate(feeds):
        if n:
            time.sleep(2)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (morning-paper)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                lists.append(parse(r.read()))
            if not lists[-1]:
                print(f"essay feed {url}: no items (only RSS works, not Atom)", file=sys.stderr)
            fetched += lists[-1]
        except Exception as e:
            print(f"essay feed {url}: {e}", file=sys.stderr)
    cache = ROOT / "data" / "writers.json"
    try:
        writers = json.loads(cache.read_text())
    except (OSError, ValueError):
        writers = {}
    stored = picked.stored(time.time() - picked.URL_DAYS * 86400)
    known = {picked.key(a.url) for a in stored}
    writers = {k: w for k, w in writers.items() if k in known} | {picked.key(i["url"]): i["writer"] for i in fetched}
    cache.write_text(json.dumps(writers))
    blocked = picked.blocked(stored)
    seen = {picked.key(a.url) for a in blocked}
    week = time.time() - 7 * 86400
    resting = {writers[k] for a in blocked if a.in_paper and a.saved >= week and (k := picked.key(a.url)) in writers}
    for items in lists:
        for i in choose(items, datetime.now(timezone.utc), days, seen, resting, skip_hosts):
            print(f"{i['title']} | {i['writer']} | {i['date']:%F} | {i['url']}")


if __name__ == "__main__":
    item = ("<item><title>{0}</title><link>https://www.a.com/{0}?utm_source=x</link>"
            "<pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate></item>")
    items = parse(("<rss><channel>" + "".join(item.format(t) for t in ("one", "two", "videos/three")) + "</channel></rss>").encode())
    assert [i["url"] for i in items][:2] == ["https://www.a.com/one", "https://www.a.com/two"]
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    titles = lambda *a: [i["title"] for i in choose(items, now, *a)]
    assert titles(90, {"a.com/one?"}, set(), set()) == ["two"]
    assert titles(7, set(), set(), set()) == titles(90, set(), {"a.com"}, set()) == titles(90, set(), set(), {"a.com"}) == []
    main()
