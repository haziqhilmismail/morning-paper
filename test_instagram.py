"""python3 test_instagram.py: the export becomes labels, and no caption, name or private label gets out. All items are made up."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import instagram
import interests
import shares

NOW = datetime(2026, 12, 1, 12)
tmp = Path(tempfile.mkdtemp())
instagram.EXPORTS, shares.FOLDER = tmp / "exports", tmp / "shares"
interests.ROOT, interests.LABELS = tmp, tmp / "data" / "interests"


def cell(label, value):
    return f"<tr><td>{label}</td><td>{value}</td></tr>"


def row(n, caption="", days=1, tags=(), owner="some.owner"):
    date = NOW - timedelta(days=days)
    names = "".join(f"<div><div><div>{t}</div></div></div>" for t in tags)
    hashtags = f"<tr><td colspan=2><div><h2>Hashtags</h2><div><div>Name</div>{names}</div></div></td></tr>" if tags else ""
    return (f'<div><div><table><tr><td colspan=2>URL<div><a href="https://i.example/{n}/">x</a></div></td></tr>'
            f'{cell("Caption", caption) if caption else ""}{hashtags}<tr><td colspan=2><div><h2>Owner</h2><div><table><tr><td><table>'
            f'{cell("URL", "http://bio.example")}{cell("Name", "Some Owner")}{cell("Username", owner)}</table></td></tr></table></div></div></td></tr>'
            f"</table></div><div>{date:%b} {date.day}, {date:%Y} {date.hour % 12 or 12}:{date:%M} {date:%p}".replace("AM", "am").replace("PM", "pm") + "</div></div>")


def export(name, **pages):
    instagram.EXPORTS.mkdir(exist_ok=True)
    with zipfile.ZipFile(instagram.EXPORTS / name, "w") as z:
        for page, rows in pages.items():
            z.writestr(f"your_activity/{page}.html", f"<html><body><h1>Posts</h1><main>{''.join(rows)}</main></body></html>")


def recent(now=NOW):
    err = io.StringIO()
    with redirect_stderr(err):
        posts = instagram.recent(now)
    assert "secretword" not in err.getvalue()
    return posts, err.getvalue()


# No folder.
assert recent() == ([], "")

# Fields, missing fields, a caption that looks like a label, and entities.
export("a.zip", liked_posts=[row(1, "Tea &amp; tides<br>next line", tags=["tea", "tides"]), row(2, "Username", days=3), row(3), row(4, "old", days=31)],
       saved_posts=[row(5, "Harbors", days=2)], liked_comments=["<table></table>"])
posts, err = recent()
assert err == "" and [p.url[-2] for p in posts] == ["5", "1", "3", "2"], posts
by = {p.url[-2]: p for p in posts}
assert by["1"].caption == "Tea & tides next line" and by["1"].hashtags == ("tea", "tides") and by["1"].owner == "some.owner"
assert (by["2"].caption, by["2"].owner, by["3"].caption, by["3"].hashtags) == ("Username", "some.owner", "", ())
assert by["1"].date == datetime(2026, 11, 30, 12) and by["1"].kind == "liked" and by["5"].kind == "saved"

for name in ("Username", "Caption", "Name"):
    export("n.zip", saved_posts=[row(9, "Moss").replace("Some Owner", name)])
    assert [(p.caption, p.owner) for p in recent()[0] if p.url[-2] == "9"] == [("Moss", "some.owner")]
(instagram.EXPORTS / "n.zip").unlink()

# The score: a save is 5 likes, a share is 2 saves, and 14 days halve it.
at = instagram.Post("u", "liked", NOW - timedelta(days=14), "", (), "")
assert at.score(NOW) == 0.5 and at._replace(kind="saved").score(NOW) == 2.5 and at._replace(kind="shared").score(NOW) == 5
assert at._replace(date=NOW + timedelta(days=1)).score(NOW) == 1

# An overlapping export changes nothing, and a save of a liked post counts as a save, also when it has no owner.
export("b.zip", liked_posts=[row(1, "Tea &amp; tides<br>next line", tags=["tea", "tides"]), row(2, "Username", days=3)])
assert recent()[0] == posts
export("c.zip", saved_posts=[row(1, days=1, owner="")])
assert [p for p in recent()[0] if p.url[-2] == "1"] == [by["1"]._replace(kind="saved")]

# Neither likes nor saves: no posts, and no error that hides the posts of another export. An export with only likes counts.
with mock.patch.object(instagram, "EXPORTS", tmp / "no-posts"):
    export("a.zip", liked_comments=["<table></table>"])
    assert recent() == ([], "instagram: an export has no liked or saved posts\n")
    export("b.zip", liked_posts=[row(1, "A like")])
    assert [(p.kind, p.caption) for p in recent()[0]] == [("liked", "A like")]

# Bad exports are skipped, and they do not count as "no posts" when none is readable.
(instagram.EXPORTS / "d.zip").write_text("not a zip, secretword")
export("e.zip", saved_posts=["<p>another layout, secretword</p>"])
export("f.zip", other=["another export"])
assert len(recent()[0]) == 4 and recent()[1].count("skipped") == 2 and "no liked or saved posts" in recent()[1]
instagram.MAX_BYTES, most = 100, instagram.MAX_BYTES
try:
    recent()
    raise AssertionError("no readable export must raise")
except ValueError:
    instagram.MAX_BYTES = most
(instagram.EXPORTS / "e.zip").unlink()
export("f.zip", saved_posts=["<h1>Saved</h1>"], saved_posts_1=[row(8, "Moss")])
assert len(recent()[0]) == 5 and "a page has no readable posts" in recent()[1]
for name in "cdf":
    (instagram.EXPORTS / f"{name}.zip").unlink()

# An unpacked export, as Google Drive keeps it, counts the same as its zip.
before = recent()
for name in ("a.zip", "b.zip"):
    with zipfile.ZipFile(instagram.EXPORTS / name) as z:
        z.extractall(instagram.EXPORTS / "meta-export" / name)
assert recent() == before
packed = {p: p.read_bytes() for p in instagram.EXPORTS.glob("*.zip")}
for p in packed:
    p.unlink()
assert recent()[0] == before[0] and not any("comments" in p.name for p in instagram.exports())
for p in list(instagram.exports()):
    p.unlink()
for p, data in packed.items():
    p.write_bytes(data)

# JSON: the same post as in HTML counts once, and Meta's broken UTF-8 is repaired.
def broken(text):
    return text.encode().decode("latin-1")


def group(title, *values):
    return {"title": title, "dict": [{"title": "", "dict": [{"label": k, "value": v} for k, v in part]} for part in values]}


at = NOW - timedelta(days=1)
rows = [{"timestamp": int(at.timestamp()), "media": [], "label_values": [
            {"label": "URL", "value": "x", "href": "https://i.example/20/"}, {"label": "Caption", "value": broken("Pasar \u2019malam\u2019\nin J\u014dhor")},
            {"label": "Title", "value": "t"}, group("Hashtags", [("Name", broken("caf\u00e9"))], [("Name", "tea")]),
            group("Owner", [("URL", "http://bio.example"), ("Name", "Some Owner"), ("Username", "some.owner")]), group("Brand partner")]},
        {"timestamp": int(at.timestamp()), "label_values": [{"label": "URL", "value": "https://i.example/1/"}, group("Owner")]}]
folder = instagram.EXPORTS / "meta-json/likes"
folder.mkdir(parents=True)
(folder / "liked_posts.json").write_text(json.dumps(rows))
posts, err = recent()
assert err == "" and [p for p in posts if "/20/" in p.url] == [
    instagram.Post("https://i.example/20/", "liked", at, "Pasar \u2019malam\u2019 in J\u014dhor", ("caf\u00e9", "tea"), "some.owner")]
assert [p.caption for p in posts if p.url.endswith("e/1/")] == ["Tea & tides next line"]
# Meta writes a single post without the list around it.
(folder / "liked_posts.json").write_text(json.dumps(rows[0]))
assert recent()[1] == "" and [p for p in recent()[0] if "/20/" in p.url] == [p for p in posts if "/20/" in p.url]
assert instagram.repair("plain caf\u00e9") == "plain caf\u00e9" and instagram.repair("\u2019") == "\u2019"
for bad in ("{secretword", '{"other": []}', '[{"secretword": 1}]', "{}", '""'):
    (folder / "liked_posts.json").write_text(bad)
    assert len(recent()[0]) == 4 and "skipped" in recent()[1], bad
(folder / "liked_posts.json").write_text("[]")
assert len(recent()[0]) == 4 and recent()[1] == ""
(folder / "liked_posts.json").unlink()

# What a caption sends to the label call.
post = instagram.Post("https://i.example/1/", "saved", NOW, "", (), "some.owner")
line = lambda caption, *tags: interests.caption_line(post._replace(caption=caption, hashtags=tags), NOW)
assert line("The secret to tides", "tea") == "5.0 | The secret to tides | tea"
assert line("") == line("🔥") == line("012-345 6789") == "" and line("", "tea") == "5.0 |  | tea"
for text in ("with @a.friend_1 here", "with ＠a.friend_1 here", "with @ a.friend_1", "with @\u200ba.friend_1", "a.friend_1\u200b@b.co", "by SOME.owner", "https://x.example/a.friend_1", "mail a.friend_1@b.co"):
    assert "friend" not in line(text) and "owner" not in line(text).lower(), line(text)
assert "012" not in line("call 012-345 6789", "0123456789") and line("a | b").count("|") == 2 and len(line("word " * 900)) < 320

# The whole refresh, with Claude replaced. Each call must get only what it may see.
calls, answers = [], []


def ask(instructions, lines):
    calls.append((instructions, "\n".join(lines)))
    if isinstance(answers[0], Exception):
        raise answers.pop(0)
    return answers.pop(0)


def refresh(*replies, now=NOW):
    calls[:], answers[:] = [], list(replies)
    try:
        with redirect_stderr(io.StringIO()):
            return interests.refresh_instagram(now)
    except (ValueError, zipfile.BadZipFile):
        return False


interests.ask = ask
assert refresh("How tides shape harbors\nAcne treatment for teenagers", "1")
assert calls[0][0] == interests.CAPTION_INSTRUCTIONS and "Tea & tides" in calls[0][1] and "i.example" not in calls[0][1] and "wner" not in calls[0][1]
assert calls[1] == (interests.CHECK, "1. How tides shape harbors\n2. Acne treatment for teenagers")
assert interests.current("instagram") == ["How tides shape harbors"]
labels = interests.LABELS / "instagram.txt"

# The same posts: no call, and the labels stay fresh. New posts: new labels.
os.utime(labels, (time.time() - 8 * 86400,) * 2)
assert interests.current("instagram") == [] and refresh() and calls == [] and interests.current("instagram") == ["How tides shape harbors"]
export("g.zip", saved_posts=[row(7, "Kites")])
for replies in (["Kites and wind", "keep all of them"], ["Kites and wind", "0"], ["Kites and wind", ""], [""], [ValueError()], ["Kites and wind", "7"]):
    os.utime(labels, (1e9, 1e9))
    assert not refresh(*replies) and labels.read_text() == "How tides shape harbors\n" and interests.current("instagram") == [], replies
assert refresh("Kites and wind", "1") and interests.current("instagram") == ["Kites and wind"]

# Few posts: never more topics than posts with a text.
with mock.patch.object(instagram, "recent", lambda now: [post._replace(caption="Moss"), post, post._replace(caption="🔥")]):
    assert refresh("How moss grows\nWhy walls turn green", "1") and calls[1][1] == "1. How moss grows"
assert refresh("Kites and wind", "1")

# The sources stay apart.
interests.save("wsl", "Pianos and rooms")
assert (interests.current("chats"), interests.current("instagram"), interests.current("")) == (["Pianos and rooms"], ["Kites and wind"], [])
for new, old, name in [("", "", ""), ("", "on", "chats"), ("chats", "", "chats"), ("instagram", "on", "instagram"), ("off", "on", "")]:
    os.environ.update(INTERESTS=new, CHAT_INTERESTS=old)
    assert interests.source() == name, (new, old)
os.environ["INTERESTS"] = "chats,instagram"
try:
    interests.source()
    raise AssertionError("an unknown source must raise")
except ValueError:
    pass
interests.sys.stdin = io.StringIO("From another machine")
assert interests.main("save", "instagram") == 1 and interests.current("instagram") == ["Kites and wind"]
interests.sys.stdin = sys.__stdin__

# No readable zip keeps the labels for now. Posts that are too old, or no zips, remove them.
before = {p: p.read_bytes() for p in instagram.exports()}
for p in before:
    p.write_text("broken")
assert not refresh() and labels.exists()
for p, data in before.items():
    p.write_bytes(data)
assert not refresh(now=NOW + timedelta(days=40)) and not labels.exists() and calls == []

export("a.zip", saved_posts=[row(1, "Old tea", days=40)])
(instagram.EXPORTS / "b.zip").write_text("broken")
(instagram.EXPORTS / "g.zip").unlink()
interests.save("instagram", "Kites and wind")
assert not refresh() and labels.exists()  # the broken zip can be the new one
os.chmod(instagram.EXPORTS, 0)
try:
    instagram.exports()
    raise AssertionError("an unreadable folder must raise")
except PermissionError:
    os.chmod(instagram.EXPORTS, 0o700)

# The copy from Drive: only the pages, old copies go, my own files stay, and a failure is one line.
tools = tmp / "bin"
tools.mkdir()
(tools / "timeout").write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{tmp}/rclone-args"\nenv | grep ^RCLONE_ > "{tmp}/rclone-env"\n'
                               'echo secretword >&2\nexit $FAKE_RC\n')
(tools / "timeout").chmod(0o755)
path, os.environ["PATH"] = os.environ["PATH"], f"{tools}:{os.environ['PATH']}"
os.environ.update(INSTAGRAM_DRIVE="fake:", RCLONE_CONFIG="", RCLONE_EXCLUDE="x")
for name in ("drive/meta-1/x/saved_posts.html", "drive/meta-1/x/liked_posts.json.ab.partial", "drive/meta-2/x/liked_posts.html", "meta-3/saved_posts.html", "mine.zip"):
    (instagram.EXPORTS / name).parent.mkdir(parents=True, exist_ok=True)
    (instagram.EXPORTS / name).write_text("x")
    if "meta-2" not in name:
        os.utime(instagram.EXPORTS / name, (time.time() - 41 * 86400,) * 2)
(instagram.EXPORTS / "drive/meta-1/broken.json").symlink_to(tmp / "nothing")
for code, message in (("0", ""), ("1", "instagram: Drive failed, CalledProcessError\n")):
    os.environ["FAKE_RC"] = code
    with redirect_stderr(io.StringIO()) as err:
        instagram.fetch()
    assert err.getvalue() == message
assert "copy\nfake:\n" in (tmp / "rclone-args").read_text() and (tmp / "rclone-env").read_text() == ""
assert [x for x in (tmp / "rclone-args").read_text().splitlines() if x.startswith("/meta")] == instagram.COPY
assert len(instagram.COPY) == 2 and not any(instagram.re.search(r"\{[^}]*/", c) for c in instagram.COPY)
left = {str(p.relative_to(instagram.EXPORTS)) for p in instagram.EXPORTS.rglob("*") if p.is_file()}
assert {"drive/meta-2/x/liked_posts.html", "meta-3/saved_posts.html", "mine.zip"} <= left and not any("meta-1" in x for x in left)
os.environ["PATH"] = path
for name in ("RCLONE_CONFIG", "RCLONE_EXCLUDE", "INSTAGRAM_DRIVE"):
    del os.environ[name]

# The deletion on Drive. Each case changes one thing of an export that may go.
UTC = datetime(2026, 12, 3, tzinfo=timezone.utc)
activity = "instagram-me-2026-12-01-Ab1/your_instagram_activity"
page = instagram.EXPORTS / "drive/meta-2026-Dec-01" / activity / "saved/saved_posts.json"
liked = page.parents[1] / "likes/liked_posts.json"
for p in (page, liked):
    p.parent.mkdir(parents=True)
    p.write_text("[]")


def entry(path, folder=False, day="2026-12-01T09:00:00.123Z", md5=hashlib.md5(b"[]").hexdigest()):
    return {"Path": path, "Name": path.split("/")[-1], "IsDir": folder, "ModTime": day, "Hashes": {"md5": md5}}


def trashed(*changes, top=None, only=None, remotes="b2: b2\nfake:   drive\n", fails=""):
    drive = {e["Path"]: e for e in (*[entry(p, True) for p in (activity.split("/")[0], activity, f"{activity}/likes", f"{activity}/saved")],
                                    entry(f"{activity}/likes/liked_comments.json", md5="0"), entry(f"{activity}/likes/liked_posts.json"),
                                    entry(f"{activity}/saved/saved_posts.json"))}
    drive.update({e["Path"]: e for e in changes})
    calls = []

    def fake(command, *args):
        if command == "listremotes":
            return remotes
        if command == "lsjson":
            found = top or [entry("meta-2026-Dec-01", True)]
            return json.dumps(found if args[0] == "fake:" else list(drive.values()) if only is None else only)
        calls.append((command, *args))
        if fails and fails in args[0]:
            raise ValueError("secretword")

    with mock.patch.object(instagram, "rclone", fake), redirect_stderr(io.StringIO()) as err:
        instagram.trash_finished("fake:", UTC)
    assert "secretword" not in err.getvalue()
    return calls


base, trash = "fake:/meta-2026-Dec-01", "--drive-use-trash=true"
every = [*[("deletefile", f"{base}/{activity}/{x}.json", trash) for x in ("likes/liked_comments", "likes/liked_posts", "saved/saved_posts")],
         ("rmdirs", base, trash)]
assert trashed() == every and len(trashed(entry(f"{activity}/saved/saved_music.json"))) == len(every) + 1 and trashed(fails="comments") == every[:1]
new = "2026-12-02T09:00:00Z"
for case in (entry(f"{activity}/messages", True), entry(f"{activity}/messages/inbox.json"), entry("notes.txt"), entry("media", True),
             entry(f"{activity}/saved/saved_posts.json", md5="0"), entry(f"{activity}/saved/saved_posts_1.json"),
             entry(f"{activity}/likes/liked_posts.json", md5="0"), entry(f"{activity}/likes/liked_posts_1.json"),
             entry(f"{activity}/likes/liked_posts_part2.json"), entry(f"{activity}/saved/saved_other.json"), entry(f"{activity}/likes/photo.jpg"), entry(f"{activity}/likes/form"),
             entry(f"{activity}/likes/sub/x.json"), entry(activity, True, new), entry(f"{activity}/likes/liked_comments.json", day=new),
             entry("facebook-me", True), {**entry(f"{activity}/saved/saved_posts.json"), "Hashes": {}}):
    assert trashed(case) == [], case
# Only likes: it goes when its likes have a copy.
likes = [entry(activity.split("/")[0], True), entry(activity, True), entry(f"{activity}/likes", True), entry(f"{activity}/likes/liked_posts.json")]
assert trashed(only=likes) == [("deletefile", f"{base}/{activity}/likes/liked_posts.json", trash), ("rmdirs", base, trash)]
liked.unlink()
assert trashed(only=likes) == []
assert trashed(only=[]) == [] and trashed(top=[entry("meta-2026-Dec-01", True, new)]) == []
for name in ("Photos", "meta-", "meta-a/b", "meta-..", "Meta advisual", "", "meta-9"):
    (instagram.EXPORTS / "drive" / name).mkdir(parents=True, exist_ok=True) if name != "meta-9" else None
    assert trashed(top=[{**entry("x", True), "Name": name}]) == [], name
assert trashed(top=[entry("meta-2026-Dec-01", True)] * 2) == []
for remotes in ("fake: local\n", "b2: b2\n", ""):
    try:
        trashed(remotes=remotes)
        raise AssertionError("a remote without a trash must raise")
    except ValueError:
        pass
page.write_text("{broken")
assert trashed(entry(f"{activity}/saved/saved_posts.json", md5=hashlib.md5(b"{broken").hexdigest())) == []
page.unlink()
assert trashed() == []

# It runs only when it is on and the copy worked.
for on, fails, want in (("on", None, 1), ("", None, 0), ("yes", None, 0), ("on", ValueError("secretword"), 0)):
    with (mock.patch.dict(os.environ, INSTAGRAM_DRIVE="fake:", INSTAGRAM_DRIVE_DELETE=on), redirect_stderr(io.StringIO()) as err,
          mock.patch.object(instagram, "rclone", side_effect=fails), mock.patch.object(instagram, "trash_finished") as run):
        instagram.fetch()
    assert run.call_count == want and "secretword" not in err.getvalue()

# The command prints no text of an export.
home = tmp / "home"
(home / "paper-instagram").mkdir(parents=True)
(home / "paper-instagram/secretword.zip").write_text("secretword")
run = subprocess.run([sys.executable, interests.__file__, "refresh"], env={**os.environ, "HOME": str(home), "INTERESTS": "instagram"}, capture_output=True, text=True)
assert (run.returncode, run.stdout, run.stderr) == (1, "", "instagram: skipped an export, BadZipFile\ninterests: BadZipFile\n"), run
print("ok")
