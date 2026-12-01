#!/usr/bin/env python3
"""The posts that I liked or saved, from Instagram's "Download your information" export (HTML).

The zips stay in ~/paper-instagram: run.sh mounts data/ into the container that fetches web pages. Strangers wrote
the captions, so they go only to a Claude call that has no tools (interests.py).
"""
import re
import sys
import zipfile
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple

EXPORTS = Path.home() / "paper-instagram"
DAYS, HALF_LIFE = 30, 14
WEIGHT = {"liked": 1, "saved": 3}
MAX_BYTES = 50_000_000  # of one page in a zip
PAGE = re.compile(r"(?:^|/)(liked|saved)_posts(?:_\d+)?\.html$")


class Post(NamedTuple):
    url: str
    kind: str
    date: datetime  # no time zone: the export does not name one
    caption: str
    hashtags: tuple[str, ...]
    owner: str

    def score(self, now: datetime) -> float:
        age = max((now - self.date) / timedelta(days=1), 0)
        return WEIGHT[self.kind] * 0.5 ** (age / HALF_LIFE)


class Page(HTMLParser):
    """Each post is an outer table, then a div with the date. Class names are not used: Meta generates them."""

    def __init__(self, kind: str):
        super().__init__()
        self.kind, self.posts = kind, []
        self.depth, self.text, self.heading, self.label = 0, "", "", None
        self.fields, self.hashtags = {}, []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if not self.depth:
                self.fields, self.hashtags, self.heading = {}, [], ""
            self.depth += 1
        elif tag == "tr":
            self.label = None
        elif tag == "a" and self.depth == 1:
            self.fields.setdefault("url", dict(attrs).get("href") or "")
        elif tag == "br":
            self.text += " "
        if tag in ("td", "h2", "div"):
            self.text = ""

    def handle_data(self, data):
        self.text += data

    def handle_endtag(self, tag):
        text = " ".join(self.text.split())
        if tag == "table":
            self.depth -= 1
        elif tag == "h2" and self.depth:
            self.heading = text
        elif tag == "td":
            # By position in the row: a caption or a name can be the word "Username".
            if self.label is None:
                self.label = text
            else:
                self.fields.setdefault((self.heading, self.label), text)
        elif tag == "div" and self.depth == 1 and self.heading == "Hashtags":
            if text and text != "Name":
                self.hashtags.append(text)
        elif tag == "div" and not self.depth and self.fields.get("url"):
            self.close_post(text)
        if tag in ("td", "h2", "div", "table"):
            self.text = ""

    def close_post(self, text: str):
        try:
            date = datetime.strptime(text, "%b %d, %Y %I:%M %p")
        except ValueError:
            return
        caption, owner = self.fields.get(("", "Caption"), ""), self.fields.get(("Owner", "Username"), "")
        self.posts.append(Post(self.fields["url"], self.kind, date, caption, tuple(self.hashtags), owner))
        self.fields = {}


def read_zip(path: Path) -> list[Post]:
    posts = []
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if not (m := PAGE.search(info.filename)):
                continue
            with z.open(info) as f:
                data = f.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("a page is too large")
            page = Page(m[1])
            page.feed(data.decode())
            if not page.posts:
                print("instagram: a page has no readable posts", file=sys.stderr)
            posts += page.posts
    if not posts:
        raise ValueError("no likes or saves in HTML")
    return posts


def zips() -> list[Path]:
    """An unreadable folder raises: it must not look like an empty one."""
    try:
        return sorted(p for p in EXPORTS.iterdir() if p.suffix == ".zip")
    except FileNotFoundError:
        return []


def recent(now: datetime) -> list[Post]:
    """Strongest first, each URL once. Raises when it has no posts because of an unreadable export."""
    found, errors = [], []
    for path in zips():
        try:
            found += read_zip(path)
        except Exception as e:  # its text can quote the export
            errors.append(e)
            print(f"instagram: skipped an export, {type(e).__name__}", file=sys.stderr)
    posts = {}
    # A date in the future comes from a wrong clock: the zone of the export can be up to a day away.
    for p in found:
        if now - timedelta(days=DAYS) <= p.date <= now + timedelta(days=2):
            best, other = sorted((p, posts.get(p.url, p)), key=lambda x: x.score(now), reverse=True)
            posts[p.url] = best._replace(caption=best.caption or other.caption, hashtags=best.hashtags or other.hashtags,
                                         owner=best.owner or other.owner)
    if errors and not posts:
        raise errors[0]
    return sorted(posts.values(), key=lambda p: p.score(now), reverse=True)
