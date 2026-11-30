#!/usr/bin/env python3
"""Copy feed N in feeds.txt to www/feeds/N.xml (slots 1-6) without paid posts.

KOReader's feed_config.lua lists the fixed slot URLs, so feeds.txt can change without a new
file on the reader. News Downloader names each folder from the feed's own title, not the URL.

rules.py tells which posts are paid. The feed is
edited as text, not re-serialized, so KOReader still finds its literal content:encoded tag.
"""
import html
import re
import sys
import urllib.request
from pathlib import Path

import rules
from footer import footer

ITEM = re.compile(r"<item>.*?</item>", re.S)
CONTENT = re.compile(r"<content:encoded>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</content:encoded>", re.S)
LINK = re.compile(r"<link>(?:<!\[CDATA\[)?\s*(https?://[^<\]\s]+)")
SLOTS = 6
# News Downloader rejects a feed with no items, so empty slots share one fixed placeholder
# item; it saves one file, once, in an "Empty feed slots" folder.
EMPTY = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
         '<title>Empty feed slots</title><link>https://github.com/haziqhilmismail/morning-paper</link>'
         '<description>No feed in this slot</description><item><title>No feed in this slot</title>'
         '<link>https://github.com/haziqhilmismail/morning-paper</link><pubDate>Sat, 01 Jan 2000 00:00:00 GMT</pubDate>'
         '<description>Add a feed to feeds.txt on the server.</description></item></channel></rss>')


def is_paid(item: str) -> bool:
    content = CONTENT.search(item)
    return bool(content) and rules.paid_post(content[1])


def strip_paid(feed: str) -> tuple[str, int]:
    kept = ITEM.sub(lambda m: "" if is_paid(m[0]) else m[0], feed)
    return kept, len(ITEM.findall(feed)) - len(ITEM.findall(kept))


def add_footers(feed: str) -> str:
    """Put the like and dislike links at the end of each post."""
    def add(m: re.Match) -> str:
        link = LINK.search(m[0])
        end = "]]></content:encoded>"
        return m[0].replace(end, footer(html.unescape(link[1])) + end) if link else m[0]
    return ITEM.sub(add, feed)


def main(root: Path) -> int:
    out = root / "www" / "feeds"
    out.mkdir(exist_ok=True)
    failed = 0
    feeds = [ln.split() for ln in (root / "feeds.txt").read_text().splitlines()
             if ln.strip() and not ln.startswith("#")]
    for name, _ in feeds[SLOTS:]:
        print(f"feed {name}: skipped, only {SLOTS} slots (add one to koreader/feed_config.lua)")
    for slot in range(1, SLOTS + 1):
        if slot > len(feeds):
            (out / f"{slot}.xml").write_text(EMPTY, encoding="utf-8")
            continue
        name, url = feeds[slot - 1]
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "morning-paper"})
            with urllib.request.urlopen(req, timeout=30) as r:
                feed = r.read().decode("utf-8")
        except Exception as e:
            print(f"feed {name}: {e}")
            failed += 1
            continue
        kept, dropped = strip_paid(feed)
        tmp = out / f".{slot}.xml"
        tmp.write_text(add_footers(kept), encoding="utf-8")
        tmp.replace(out / f"{slot}.xml")
        print(f"feed {name} (slot {slot}): dropped {dropped} paid post(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    item = "<item><content:encoded><![CDATA[<p>{}</p>]]></content:encoded></item>"
    assert strip_paid(item.format("Join to keep reading.") + item.format("Free")) == (item.format("Free"), 1)
    sys.exit(main(Path(__file__).resolve().parent))
