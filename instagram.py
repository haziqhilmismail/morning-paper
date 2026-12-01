#!/usr/bin/env python3
"""The posts that I liked or saved, from Instagram's "Download your information" export (HTML or JSON).

The exports stay in ~/paper-instagram, zipped or not: run.sh mounts data/ into the container that fetches web pages.
Strangers wrote the captions, so they go only to a Claude call that has no tools (interests.py).
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import IO, NamedTuple

EXPORTS = Path.home() / "paper-instagram"
DAYS, HALF_LIFE = 30, 14
KEEP_DAYS = 40  # of a copy from Drive: longer than DAYS, for an export that came late
# An export on Drive holds all that I asked Meta for, also messages and logins. Only these pages leave it.
ON_DRIVE = "/meta-*/instagram-*/your_instagram_activity/{likes/liked,saved/saved}_posts*.{html,json}"
WEIGHT = {"liked": 1, "saved": 3}
MAX_BYTES = 50_000_000  # of one page
PAGE = re.compile(r"(?:^|/)(liked|saved)_posts(?:_\d+)?\.(html|json)$")

# An export with anything else is never deleted.
EXPORT_FOLDER = re.compile(r"meta-[\w-]+")
LIKES_FOLDER = re.compile(r"|instagram-[\w.-]+(/your_instagram_activity(/(likes|saved))?)?")
LIKES_FILE = re.compile(r"instagram-[\w.-]+/your_instagram_activity/(likes|saved)/[\w-]+\.(json|html)")


class Post(NamedTuple):
    url: str
    kind: str
    date: datetime  # no time zone: an HTML export does not name one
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


def repair(text: str) -> str:
    """Meta writes each UTF-8 byte of a JSON string as a character of its own."""
    try:
        return text.encode("latin-1").decode()
    except UnicodeError:
        return text


def from_json(kind: str, data: bytes) -> list[Post]:
    posts = []
    for row in json.loads(data):
        fields, groups = {}, {}
        for x in row["label_values"]:
            if "label" in x:
                fields.setdefault(x["label"], x.get("href") or x["value"])
            else:
                groups[x["title"]] = [(y["label"], repair(y["value"])) for part in x["dict"] for y in part["dict"]]
        hashtags = tuple(v for k, v in groups.get("Hashtags", ()) if k == "Name")
        posts.append(Post(fields["URL"], kind, datetime.fromtimestamp(row["timestamp"]), " ".join(repair(fields.get("Caption", "")).split()),
                          hashtags, dict(groups.get("Owner", ())).get("Username", "")))
    return posts


def read_page(kind: str, form: str, f: IO[bytes]) -> list[Post]:
    data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("a page is too large")
    if form == "json":
        posts = from_json(kind, data)
    else:
        page = Page(kind)
        page.feed(data.decode())
        posts = page.posts
    # An empty JSON list is a week without likes or saves. An HTML page without posts can be a new layout.
    if not posts and form == "html":
        print("instagram: a page has no readable posts", file=sys.stderr)
    return posts


def read(path: Path) -> list[Post]:
    """The posts of a zip, or of one page of an unpacked export."""
    posts = []
    if m := PAGE.search(str(path)):
        with path.open("rb") as f:
            posts = read_page(m[1], m[2], f)
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if m := PAGE.search(info.filename):
                    with z.open(info) as f:
                        posts += read_page(m[1], m[2], f)
    if not posts and path.suffix != ".json":
        raise ValueError("no likes or saves")
    return posts


def exports() -> list[Path]:
    """An unreadable folder raises: it must not look like an empty one."""
    def fail(error: OSError):
        raise error

    if not EXPORTS.exists():
        return []
    files = [Path(folder, name) for folder, _, names in os.walk(EXPORTS, onerror=fail) for name in names]
    return sorted(p for p in files if p.suffix == ".zip" or PAGE.search(str(p)))


def rclone(*args: str) -> bytes:
    # stderr could name the account.
    return subprocess.run(["timeout", "5m", "rclone", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=True).stdout


def copied(name: str, entry: dict) -> bool:
    """The copy has the same bytes as the page on Drive, and it can be read."""
    path = EXPORTS / name / entry["Path"]
    if hashlib.md5(path.read_bytes()).hexdigest() != entry["Hashes"]["md5"]:
        return False
    read(path)
    return True


def done(name: str, entries: list[dict], now: datetime) -> bool:
    """The export on Drive is complete, has only likes and saves, and its pages are here."""
    pages = [e for e in entries if not e["IsDir"] and PAGE.search(e["Path"])]
    newest = max((datetime.fromisoformat(e["ModTime"]) for e in entries), default=now)
    return (bool(pages) and now - newest > timedelta(hours=24)
            and all((LIKES_FOLDER if e["IsDir"] else LIKES_FILE).fullmatch(e["Path"]) for e in entries)
            and all(copied(name, e) for e in pages))


def tidy(remote: str, now: datetime):
    """Move the exports that are done to the trash of Drive."""
    folders = json.loads(rclone("lsjson", remote, "--dirs-only"))
    names = [f["Name"] for f in folders]
    for folder in folders:
        name = folder["Name"]
        # Drive allows two folders with one name, and then the list and the deletion could differ.
        if not EXPORT_FOLDER.fullmatch(name) or names.count(name) > 1:
            continue
        path = f"{remote.rstrip('/')}/{name}"
        entries = json.loads(rclone("lsjson", path, "-R", "--fast-list", "--hash"))
        try:
            ready = done(name, [*entries, {**folder, "Path": ""}], now)
        except Exception:
            ready = False  # an unreadable copy: keep the original
        if ready:
            rclone("purge", path, "--drive-use-trash=true")


def fetch():
    """Copy the pages of new exports from Drive. A failure leaves what earlier runs copied."""
    remote = os.environ.get("INSTAGRAM_DRIVE")
    if not remote:
        return
    EXPORTS.mkdir(mode=0o700, exist_ok=True)
    try:
        rclone("copy", remote, str(EXPORTS), "--include", ON_DRIVE, "--max-age", f"{KEEP_DAYS}d")
        if os.environ.get("INSTAGRAM_DRIVE_DELETE") == "on":
            tidy(remote, datetime.now(timezone.utc))
    except Exception as e:
        print(f"instagram: Drive failed, {type(e).__name__}", file=sys.stderr)
    for path in EXPORTS.glob("meta-*/**/*.*"):
        if PAGE.search(str(path)) and time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
            path.unlink()


def recent(now: datetime) -> list[Post]:
    """Strongest first, each URL once. Raises when it has no posts because of an unreadable export."""
    found, errors = [], []
    for path in exports():
        try:
            found += read(path)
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
