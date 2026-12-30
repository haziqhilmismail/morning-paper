#!/usr/bin/env python3
"""The posts that I liked or saved, from Instagram's "Download your information" export (HTML or JSON), or shared (shares.py).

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

import shares

EXPORTS = Path.home() / "paper-instagram"
DAYS, HALF_LIFE = 30, 14
KEEP_DAYS = 40  # longer than DAYS, for an export that came late
WEIGHT = {"liked": 1, "saved": 5, "shared": 10}  # 5: a save outweighs a new like for log2(5) * HALF_LIFE = 32.5 days, longer than DAYS
MAX_BYTES = 50_000_000  # of one page
PAGE = re.compile(r"(?:^|/)(liked|saved)_posts(?:_\d+)?\.(html|json)$")

# A full export also has messages and logins: copy only these pages. A "/" in {} would make rclone list the whole Drive.
COPY = [f"/meta-*/instagram-*/your_instagram_activity/{x}_posts*.{{html,json}}" for x in ("likes/liked", "saved/saved")]
EXPORT_FOLDER = re.compile(r"meta-[\w-]+")
ALLOWED_FOLDER = re.compile(r"instagram-[\w.-]+(/your_instagram_activity(/(likes|saved))?)?")
# The other files of an export of likes and saved posts. They go to the trash without a copy.
ALLOWED_FILE = re.compile(r"instagram-[\w.-]+/your_instagram_activity/(likes/liked_comments|saved/saved_(music|collections))\.(json|html)")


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
    posts, rows = [], json.loads(data)
    if isinstance(rows, dict) and "label_values" in rows:  # Meta writes a single post without the list around it
        rows = [rows]
    if not isinstance(rows, list):  # {} would look like a week without likes or saves
        raise ValueError("another layout")
    for row in rows:
        fields, groups = {}, {}
        for x in row["label_values"]:
            if "label" in x:
                fields.setdefault(x["label"], repair(x.get("href") or x["value"]))
            else:
                groups[x["title"]] = [(y["label"], repair(y["value"])) for part in x["dict"] for y in part["dict"]]
        hashtags = tuple(v for k, v in groups.get("Hashtags", ()) if k == "Name")
        posts.append(Post(fields["URL"], kind, datetime.fromtimestamp(row["timestamp"]), " ".join(fields.get("Caption", "").split()),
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
    # HTML without posts can be a new layout. An empty JSON list is a week without likes or saves.
    if not posts and form == "html":
        print("instagram: a page has no readable posts", file=sys.stderr)
    return posts


def read(path: Path) -> list[Post]:
    posts, forms = [], set()
    if m := PAGE.search(str(path)):
        with path.open("rb") as f:
            posts = read_page(m[1], m[2], f)
        forms.add(m[2])
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if m := PAGE.search(info.filename):
                    with z.open(info) as f:
                        posts += read_page(m[1], m[2], f)
                    forms.add(m[2])
    if not forms:  # for example, only liked comments: nothing to read, as with an unpacked one
        print("instagram: an export has no liked or saved posts", file=sys.stderr)
    if not posts and "html" in forms:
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


def rclone(*args: str) -> str:
    # .env is exported: an empty RCLONE_CONFIG means "no file", and other settings could hide files from a list.
    env = {k: v for k, v in os.environ.items() if not k.startswith("RCLONE_") or (k == "RCLONE_CONFIG" and v)}
    # stderr could name the account.
    return subprocess.run(["timeout", "-k", "10s", "3m", "rclone", *args], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, text=True).stdout


def finished(folder: dict, entries: list[dict], copies: Path, now: datetime) -> bool:
    """The export on Drive is complete, has only likes and saved posts, and its pages are here and readable."""
    newest = max(datetime.fromisoformat(e["ModTime"]) for e in [folder, *entries])
    files = [e for e in entries if not e["IsDir"]]
    pages = [e for e in files if PAGE.search(e["Path"])]
    if (not pages or now - newest < timedelta(hours=24)
            or not all(ALLOWED_FOLDER.fullmatch(e["Path"]) for e in entries if e["IsDir"])
            or not all(ALLOWED_FILE.fullmatch(e["Path"]) for e in files if e not in pages)):
        return False
    for page in pages:
        path = copies / page["Path"]
        if hashlib.md5(path.read_bytes()).hexdigest() != page["Hashes"]["md5"]:
            return False
        read(path)
    return True


def trash_finished(remote: str, now: datetime):
    if f"{remote.partition(':')[0]}: drive" not in [" ".join(x.split()) for x in rclone("listremotes", "--long").splitlines()]:
        raise ValueError("only Drive has a trash")
    folders = json.loads(rclone("lsjson", remote, "--dirs-only"))
    names, deadline = [f["Name"] for f in folders], time.monotonic() + 300
    for folder in folders:
        name = folder["Name"]
        copies = EXPORTS / "drive" / name
        # Drive allows two folders with one name.
        if not EXPORT_FOLDER.fullmatch(name) or names.count(name) > 1 or not copies.is_dir() or time.monotonic() > deadline:
            continue
        path = f"{remote.rstrip('/')}/{name}"
        try:
            entries = json.loads(rclone("lsjson", path, "-R", "--hash", "--drive-skip-gdocs=false", "--drive-skip-shortcuts=false"))
            if not finished(folder, entries, copies, now):
                continue
            # File by file: a thing that the list did not show keeps its folder. The pages go last, so a stop in between is safe.
            for e in sorted((e for e in entries if not e["IsDir"]), key=lambda e: bool(PAGE.search(e["Path"]))):
                rclone("deletefile", f"{path}/{e['Path']}", "--drive-use-trash=true")
            rclone("rmdirs", path, "--drive-use-trash=true")
        except Exception as e:
            print(f"instagram: kept an export on Drive, {type(e).__name__}", file=sys.stderr)


def fetch():
    """Copy the pages of new exports from Drive. A failure leaves what earlier runs copied."""
    remote, copies = os.environ.get("INSTAGRAM_DRIVE"), EXPORTS / "drive"
    if not remote:
        return
    try:
        EXPORTS.mkdir(mode=0o700, exist_ok=True)
        rclone("copy", remote, str(copies), *(x for pattern in COPY for x in ("--include", pattern)), "--max-age", f"{KEEP_DAYS}d")
        if os.environ.get("INSTAGRAM_DRIVE_DELETE") == "on":
            trash_finished(remote, datetime.now(timezone.utc))
    except Exception as e:
        print(f"instagram: Drive failed, {type(e).__name__}", file=sys.stderr)
    for path in copies.rglob("*"):
        try:
            if path.is_file() and time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                path.unlink()
        except OSError as e:
            print(f"instagram: kept an old copy, {type(e).__name__}", file=sys.stderr)


def recent(now: datetime) -> list[Post]:
    """Strongest first, each post once. Raises when it has no posts because of an unreadable export."""
    found = [Post(s["url"], "shared", s["date"], s["caption"], tuple(s["hashtags"]), s["owner"]) for s in shares.read()]
    errors = []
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
            key = shares.canonical(p.url) or p.url
            best, other = sorted((p, posts.get(key, p)), key=lambda x: x.score(now), reverse=True)
            posts[key] = best._replace(caption=best.caption or other.caption, hashtags=best.hashtags or other.hashtags,
                                       owner=best.owner or other.owner)
    if errors and not posts:
        raise errors[0]
    return sorted(posts.values(), key=lambda p: p.score(now), reverse=True)
