"""python3 test_shares.py: a link to the bot becomes a post, and no link, name or description gets out. All items are made up."""
import html
import io
import json
import os
import stat
import tempfile
import time
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import bot
import instagram
import interests
import shares

tmp = Path(tempfile.mkdtemp())
instagram.EXPORTS, shares.FOLDER = tmp / "exports", tmp / "shares"
interests.ROOT, interests.LABELS = tmp, tmp / "data" / "interests"

# Each form of a link to one post.
for url in ("https://www.instagram.com/reel/Ab-1_c/?igsh=x%3D%3D&utm_source=qr", "http://instagram.com/reels/Ab-1_c", "https://m.instagram.com/p/Ab-1_c/#x",
            "https://WWW.Instagram.com/some.owner/reel/Ab-1_c/", "https://instagram.com/reel/Ab-1_c/!)”"):
    assert shares.canonical(url) == "https://www.instagram.com/p/Ab-1_c/", url
for url in ("https://www.tiktok.com/@some.owner/video/123?_r=1&_t=x", "https://tiktok.com/@some.owner/photo/123/", "https://m.tiktok.com/v/123.html"):
    assert shares.canonical(url) == "https://www.tiktok.com/@_/video/123", url
assert shares.canonical("https://vt.tiktok.com/ZSab1?x=1") == "https://vt.tiktok.com/ZSab1/"
assert shares.canonical("https://www.tiktok.com/t/ZTab1/") == "https://www.tiktok.com/t/ZTab1/"
for url in ("https://instagram.com.evil.example/reel/Ab/", "https://evilinstagram.com/reel/Ab/", "https://www.instagram.com@evil.example/reel/Ab/",
            "https://www.instagram.com:8080/reel/Ab/", "https://u@www.instagram.com/reel/Ab/", "https://xvm.tiktok.com/ZSab1", "ftp://www.instagram.com/reel/Ab/",
            "https://www.instagram.com/some.owner/", "https://www.instagram.com/share/reel/Ab/", "https://www.instagram.com/stories/a/1/", "https://www.instagram.com/stories/p/1/", "https://www.instagram.com/reels/audio/", "https://www.instagram.com/reels/audio/1/", "https://www.tiktok.com/@a/video/1a",
            "https://www.tiktok.com/@some.owner", "https://www.tiktok.com/@some.owner/video/abc", "https://vm.tiktok.com/", "https://www.instagram.com/reel/é/",
            "https://[x/reel/Ab/", "https://example.com/?u=https://www.instagram.com/reel/Ab/"):
    assert shares.canonical(url) == "", url

# Text that touches a link does not send a post to the feed.
for link, post in [("https://instagram.com/reel/Ab", "https://www.instagram.com/p/Ab/"), ("https://www.tiktok.com/@a.b/video/12", "https://www.tiktok.com/@_/video/12"),
                   ("https://vm.tiktok.com/Zab", "https://vm.tiktok.com/Zab/"), ("https://www.tiktok.com/t/Zab", "https://www.tiktok.com/t/Zab/")]:
    for tail in (("/wow", "/2", "//", "/https://instagram.com/reel/Cd/") if "instagram" in link else ()) + ("/:", "/]", ":", "]", "`", "/_", "/-", "/'s", "'s", "/🔥wow", "🔥", "/\u200b", "。", "|", "/&"):
        for text in (link + tail, f"({link}{tail})", f"({link}{tail}.)"):
            assert [shares.canonical(u) for u in bot.links({"text": text})] == [post], text

# Stubs for shares.get.
pages, asked = {}, []


def get(url):
    asked.append(url)
    page = pages.get(url, OSError("secretword"))
    if isinstance(page, Exception):
        raise page
    return page


def instagram_page(title, url="https://www.instagram.com/some.owner/reel/Ab/"):
    return f'<meta property="og:title" content="{html.escape(title)}" /><meta property="og:url" content="{url}" />'


def tiktok_page(text, code=0):
    item = {"itemInfo": {"itemStruct": {"desc": text, "author": {"uniqueId": "some.owner"}}}} if not code else {}
    data = {"__DEFAULT_SCOPE__": {"webapp.video-detail": {"statusCode": code, **item}}}
    return f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{json.dumps(data)}</script>'


def to(location):
    return urllib.error.HTTPError("u", 302, "Found", {"Location": location}, None)


real_get, shares.get = shares.get, get
REEL, CLIP, SHORT = "https://www.instagram.com/p/Ab/", "https://www.tiktok.com/@_/video/123", "https://vm.tiktok.com/ZSab1/"
pages[REEL] = instagram_page('Some "on Instagram" Owner on Instagram: "He said "tides" & more\n#tea #Böt"')
assert shares.describe(REEL) == {"url": REEL, "caption": 'He said "tides" & more\n#tea #Böt', "owner": "some.owner", "hashtags": ["tea", "Böt"]}
pages[REEL] = instagram_page("Some Owner on Instagram")
assert shares.describe(REEL)["caption"] == ""
pages[CLIP] = tiktok_page("Harbor </b> #tides")
assert shares.describe(CLIP) == {"url": CLIP, "caption": "Harbor </b> #tides", "owner": "some.owner", "hashtags": ["tides"]}
pages[CLIP] = tiktok_page("Half \ud83d")
assert shares.describe(CLIP)["caption"] == "Half ?"
pages[SHORT] = to("https://www.tiktok.com/@some.owner/video/123?_r=1")
pages["https://vm.tiktok.com/p/"] = to(CLIP)
assert shares.describe("https://vm.tiktok.com/p/")["url"] == CLIP
assert shares.describe(SHORT)["url"] == CLIP
for url, page in [(REEL, "<html>log in</html>"), (REEL, instagram_page("Instagram")), (REEL, to("https://www.instagram.com/accounts/login/")),
                  (REEL, instagram_page("A on Instagram", "https://www.instagram.com/p/Ab/")), (CLIP, tiktok_page("", 10204)), (CLIP, "Please wait..."),
                  (SHORT, to("https://www.tiktok.com/?_r=1")), (SHORT, to("https://evil.example/@a/video/123")), (SHORT, to(SHORT)), (SHORT, "page")]:
    asked[:], pages[url] = [], page
    try:
        shares.describe(url)
        raise SystemExit(f"must raise: {url} {page}")
    except Exception:
        assert not any("evil" in u or "login" in u for u in asked)

# A redirect goes nowhere, and a slow page stops.
assert shares.NoRedirect().redirect_request() is None


class Slow(io.BytesIO):
    def read1(self, size):
        clock[0] += 5
        return b"x"


clock, opener, monotonic = [0], shares.urllib.request.build_opener, time.monotonic
shares.urllib.request.build_opener = lambda *a: SimpleNamespace(open=lambda *a, **k: Slow())
time.monotonic = lambda: clock[0]
try:
    real_get(REEL)
    raise AssertionError("a slow page must raise")
except TimeoutError:
    time.monotonic, shares.urllib.request.build_opener = monotonic, opener

# The bot: posts go to the interests, other links go to the feed as before. It contacts neither site.
fed = []
bot.fetch = lambda url: "Title"
bot.add = lambda rows: fed.extend(rows) or []
bot.view = lambda: {"text": "FEED"}
asked[:] = []
assert not shares.TAKE_TIKTOK
for setting in (None, "", "off", "chats", "on", "instagram"):
    os.environ.pop("INTERESTS", None) if setting is None else os.environ.update(INTERESTS=setting)
    for url in (REEL, CLIP, SHORT, "https://www.tiktok.com/t/Zab/", "https://x.example/a"):
        fed.clear()
        taken = setting == "instagram" and url == REEL
        assert bot.handle({"text": url})["text"] == ("Added 1 post to your interests." if taken else "Added: Title\n\nFEED"), (setting, url)
        assert [r[1] for r in fed] == ([] if taken else [url]) and shares.FOLDER.exists() == (shares.file(REEL).exists()) == (setting == "instagram")
        assert asked == []
    fed.clear()
shares.TAKE_TIKTOK = True
assert bot.handle({"text": "look https://www.instagram.com/reel/Ab/?igsh=secretword. https://instagram.com/p/Ab/"}) == {"text": "Added 1 post to your interests."}
assert bot.handle({"text": f"{SHORT} https://x.example/a"})["text"] == "Added: Title\nAdded 1 post to your interests.\n\nFEED"
assert bot.handle({"text": "https://y.example/a"})["text"] == "Added: Title\n\nFEED"
assert [r[1] for r in fed] == ["https://x.example/a", "https://y.example/a"] and asked == [] and bot.handle({"text": "hi"})["text"] == bot.HELP
shares.FOLDER.chmod(0o755)
shares.add(REEL)
assert stat.S_IMODE(shares.FOLDER.stat().st_mode) == 0o700 and len(list(shares.FOLDER.iterdir())) == 2
assert "secretword" not in "".join(p.read_text() for p in shares.FOLDER.iterdir())


# The build: what fails waits for the next build, up to the limit.
def read(new_day=True):
    asked[:] = []
    for path in shares.FOLDER.glob("*.json") if new_day else []:
        if share := shares.load(path):
            path.write_text(json.dumps(share | {"tried": ""}))
    err, out = io.StringIO(), io.StringIO()
    with redirect_stderr(err), redirect_stdout(out):
        found = shares.read()
    assert out.getvalue() == "" and not any(x in err.getvalue() for x in ("secretword", "Ab", "http", "owner", "tiktok", "json")), err.getvalue()
    return found, err.getvalue()


pages.clear()
assert read() == ([], "shares: 2 without a description, tried 10 times at most\n") and set(asked) == {REEL, SHORT}
assert read(new_day=False) == ([], "") and asked == []
pages[REEL] = instagram_page('A on Instagram: "Tides by SOME.owner with @a.friend #tea"')
found, err = read()
assert [(s["url"], s["owner"]) for s in found] == [(REEL, "some.owner")] and "1 without" in err
assert len(read()[0]) == 1 and asked == [SHORT]
for _ in range(20):
    read()
assert asked == [] and len(found) == 1
shares.add(SHORT)
pages.update({SHORT: to("https://www.tiktok.com/@some.owner/video/123"), CLIP: tiktok_page("Kites")})
assert {s["url"] for s in read()[0]} == {REEL, CLIP} and asked == [SHORT, CLIP]
# A second share keeps the description, also one that comes while the build reads the page.
shares.add(SHORT)
assert {s["url"] for s in read()[0]} == {REEL, CLIP} and asked == []
shares.file(CLIP).write_text(json.dumps({"shared": CLIP, "url": CLIP, "date": "2020-01-01T00:00:00", "tries": 9, "tried": ""}))
shares.get = lambda url: shares.add(url) or get(url)
assert {s["date"].year for s in read()[0]} == {datetime.now().year} and json.loads(shares.file(CLIP).read_text())["tries"] == 0
shares.get = get

# A try counts also when the build stops in it, and a folder that takes no file gets no request.
shares.file(CLIP).unlink()
shares.add(CLIP)


def stop(url):
    raise KeyboardInterrupt


shares.get = stop
try:
    read()
    raise AssertionError("must stop")
except KeyboardInterrupt:
    assert shares.load(shares.file(CLIP))["tries"] == 1
shares.get, write, shares.write = get, shares.write, lambda share: exec("raise OSError('secretword')")
assert read()[1] == "shares: skipped one, OSError\n" and asked == []
shares.write = write
shares.file(CLIP).unlink()
(shares.FOLDER / "bad.json").write_text('secretword, "Ab"')
assert len(read()[0]) == 2 and read()[1] == "shares: skipped one, JSONDecodeError\n"

# A share is the strongest signal. The same post in an export, or behind another link, counts once.
shares.add(CLIP)
now = datetime.now()
export = instagram.Post("https://www.instagram.com/reel/Ab/", "saved", now, "Other text", (), "some.owner")
instagram.exports, instagram.read = lambda: [tmp], lambda path: [export, export._replace(url="https://www.instagram.com/reel/Cd/")]
with redirect_stderr(io.StringIO()):
    posts = instagram.recent(now)
assert sorted((p.url, p.kind) for p in posts) == [(REEL, "shared"), ("https://www.instagram.com/reel/Cd/", "saved"), (CLIP, "shared")]
assert posts[-1].kind == "saved"
line = interests.caption_line(next(p for p in posts if p.url == REEL), now)
assert line == "10.0 | Tides by with #tea | tea", line

# Shares alone make topics, without an export, and a share older than 30 days does not count.
instagram.exports = lambda: []
sent, replies = [], ["How tides shape harbors", "1"]
interests.ask = lambda instructions, lines: sent.append("\n".join(lines)) or replies.pop(0)
with redirect_stderr(io.StringIO()):
    assert interests.refresh_instagram(now) and interests.current("instagram") == ["How tides shape harbors"]
    assert not any(x in "".join(sent) for x in ("http", "owner", "friend", "123")) and "Kites" in sent[0]
    assert interests.refresh_instagram(now) and len(sent) == 2
    assert instagram.recent(now + timedelta(days=31)) == []
    # A second share of a post changes the order, so it makes topics again.
    share = shares.load(shares.file(REEL))
    shares.write(share | {"date": (now - timedelta(days=20)).isoformat()})
    replies[:] = ["Kites and wind", "1"] * 2
    assert interests.refresh_instagram(now) and len(sent) == 4
    shares.add(REEL)
    assert interests.refresh_instagram(now) and len(sent) == 6 and interests.refresh_instagram(now) and len(sent) == 6

# A file goes away after 40 days. An error has no path: it goes to Telegram and the log.
for path in shares.FOLDER.iterdir():
    os.utime(path, (time.time() - 41 * 86400,) * 2)
os.environ["INTERESTS"] = "off"
assert interests.main("refresh") == 0 and read() == ([], "") and list(shares.FOLDER.iterdir()) == []
os.environ["INTERESTS"] = "instagram"
folder, shares.FOLDER = shares.FOLDER, tmp / "file"
shares.FOLDER.touch()
try:
    shares.add(REEL)
    raise AssertionError("a share that is not saved must raise")
except OSError as e:
    assert str(e) == "the share was not saved, FileExistsError"
fed.clear()
assert bot.handle({"text": f"{REEL} https://x.example/a"})["text"] == "Added: Title\nError: the share was not saved, FileExistsError\n\nFEED" and len(fed) == 1
shares.FOLDER = folder
os.chmod(folder, 0)
try:
    shares.read()
    raise AssertionError("an unreadable folder must raise")
except PermissionError:
    os.chmod(shares.FOLDER, 0o700)
print("ok")
