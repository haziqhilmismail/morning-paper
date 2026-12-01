"""The Instagram and TikTok posts that I sent to the Telegram bot.

bot.py stores the links, and instagram.py reads the description of each post at the next build, without a login.
One file for each post in ~/paper-shares, outside data/ for the same reason as ~/paper-instagram. The links and
descriptions are private, so no message or log has them.
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

FOLDER = Path.home() / "paper-shares"
TAKE_TIKTOK = False  # it sends a bot check page in place of the post. Off, its links go to the feed.
TRIES, KEEP_DAYS = 10, 40
MAX_SECONDS = 120  # of one build, for all posts together
MAX_BYTES = 3_000_000
POST = ("https://www.instagram.com/p/", "https://www.tiktok.com/@_/video/")
TAIL = r"(?:/(?:[^a-zA-Z0-9/].*)?|[^\w/-].*)?"  # text that touches a link must not make it a link for the feed
INSTAGRAM = re.compile(r"/(?:(?!(?:share|stories)/)[\w.]+/)?(?:reels?|p)/(?!audio(?:/|$))([\w-]{1,60})(?:[^\w-].*)?", re.A)
TIKTOK = re.compile(r"/(?:@[\w.-]*/(?:video|photo)|v)/(\d{1,30})" + TAIL, re.A)
SHORT = re.compile(r"/(\w{1,30})" + TAIL, re.A)
SITE = {f"{sub}{site}.com": site for site in ("instagram", "tiktok") for sub in ("", "www.", "m.")}


def canonical(url: str) -> str:
    """The same URL for each form of a link to one post, or "" when it is not such a link."""
    try:
        parts = urlsplit(url)
        host = parts.netloc.lower()
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    site, path = SITE.get(host), parts.path
    if site == "instagram" and (m := INSTAGRAM.fullmatch(path)):
        return f"{POST[0]}{m[1]}/"
    if site == "tiktok" and (m := TIKTOK.fullmatch(path)):
        return f"{POST[1]}{m[1]}"
    if site == "tiktok" and path.startswith("/t/") and (m := SHORT.fullmatch(path[2:])):
        return f"https://www.tiktok.com/t/{m[1]}/"
    if host in ("vm.tiktok.com", "vt.tiktok.com") and (m := SHORT.fullmatch(path)):
        return f"https://{host}/{m[1]}/"
    return ""


def accepted(url: str) -> str:
    """The canonical URL of a post that counts, or "" when the link belongs in the feed."""
    if os.environ.get("INTERESTS") != "instagram":
        return ""
    post = canonical(url)
    return post if TAKE_TIKTOK or post.startswith(POST[0]) else ""


def file(url: str) -> Path:
    return FOLDER / f"{hashlib.sha256(url.encode()).hexdigest()[:20]}.json"


def write(share: dict):
    path = file(share["shared"])
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(share))
    tmp.replace(path)


def load(path: Path) -> dict:
    """{} when there is no readable share."""
    try:
        share = json.loads(path.read_text())
        return share if isinstance(share, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def prune():
    for path in FOLDER.glob("*"):
        try:
            if time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                path.unlink()
        except OSError:  # for example, the bot and the build can do this at the same time
            pass


def add(url: str):
    """`url` is a canonical one. A second share of a post restarts its clock, and keeps its description."""
    try:
        FOLDER.mkdir(mode=0o700, exist_ok=True)
        FOLDER.chmod(0o700)
        prune()
        write({"shared": url, "url": url} | load(file(url)) | {"date": datetime.now().isoformat(timespec="seconds"), "tries": 0, "tried": ""})
    except OSError as e:  # its text has the path, and so the id of the post
        raise OSError(f"the share was not saved, {type(e).__name__}") from None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url: str) -> str:
    """A redirect raises: it can go to any site, or to a login page."""
    with urllib.request.build_opener(NoRedirect).open(url, timeout=10) as f:
        page, end = b"", time.monotonic() + 20  # the timeout above is for each read
        while len(page) < MAX_BYTES and (part := f.read1(65536)):
            page += part
            if time.monotonic() > end:
                raise TimeoutError
        return page.decode(errors="replace")


def target(url: str) -> str:
    """The post behind a short link."""
    try:
        get(url)
    except urllib.error.HTTPError as e:
        if post := canonical(e.headers.get("Location") or ""):
            return post
    raise ValueError("no post")


def describe(url: str) -> dict:
    """The description, hashtags and owner of a canonical URL. Raises when the page does not have them."""
    if not url.startswith(POST):
        url = target(url)
    page = get(url)
    if url.startswith(POST[0]):
        def meta(name):
            return html.unescape(re.search(rf'<meta property="og:{name}" content="([^"]*)"', page)[1])

        owner = re.fullmatch(r"https://www\.instagram\.com/([\w.]+)/(?:p|reel)/[\w-]+/", meta("url"), re.A)[1]
        # Without a description the title ends after "on Instagram".
        text = re.fullmatch(r'.*? on Instagram(?:: "(.*)")?', meta("title"), re.S)[1] or ""
    else:
        data = json.loads(re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', page, re.S)[1])
        post = data["__DEFAULT_SCOPE__"]["webapp.video-detail"]["itemInfo"]["itemStruct"]
        # JSON can have half of a surrogate pair, which no pipe takes.
        text, owner = (x.encode(errors="replace").decode() for x in (post["desc"], post["author"]["uniqueId"]))
        if not owner:
            raise ValueError("no owner")
    return {"url": url, "caption": text, "owner": owner, "hashtags": re.findall(r"#(\w+)", text)}


def read() -> list[dict]:
    """The shares that have a description. The others get one more try, once a day and up to TRIES times."""
    if not FOLDER.exists():
        return []
    found, failed, end, today = [], 0, time.monotonic() + MAX_SECONDS, f"{datetime.now():%F}"
    for path in [p for p in FOLDER.iterdir() if p.suffix == ".json"]:
        try:
            share = json.loads(path.read_text())
            if "caption" not in share:
                if share["tries"] >= TRIES or share["tried"] == today or time.monotonic() > end:
                    continue
                share |= {"tries": share["tries"] + 1, "tried": today}
                write(share)  # first, so that a build that stops here also counts
                try:
                    described = describe(share["url"])
                except Exception:  # a changed page can raise any type
                    failed += 1
                    continue
                share |= load(path) | described  # load: it can be shared again in the meantime
                write(share)
            share["date"] = datetime.fromisoformat(share["date"])
            found.append(share)
        except Exception as e:  # its text can have the id of the post
            print(f"shares: skipped one, {type(e).__name__}", file=sys.stderr)
    if failed:
        print(f"shares: {failed} without a description, tried {TRIES} times at most", file=sys.stderr)
    return found
