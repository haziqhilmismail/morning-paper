"""python3 test_taste.py: the points of each article, from reading and ratings."""
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import ratings
import reading
import taste

NOW = datetime.fromisoformat("2026-11-30T09:00:00+00:00").timestamp()
ratings.time.time = lambda: NOW
os.environ["PAPER_DAY"] = "2026-11-30"
WORDS = 600  # 90 seconds is the least reading time
FEED = ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>{}</channel></rss>')
POST = "<item><title>{0}</title><link>https://f.com/{0}</link></item>"
POSTS = ("Few", "Quarter", "Most", "Idle", "Novel", "Flips", "Resized", "Short", "Great", "Bad", "Unread", "Both", "Same")


def site(visits=(), stats=True):
    """visits: title -> [(page, total pages, seconds)], in KOReader's statistics."""
    root = Path(tempfile.mkdtemp())
    for d in ("data/articles", "data/logs", "data/koreader", "data/pages", "www/feeds", "www/editions"):
        (root / d).mkdir(parents=True)
    (root / "www/feeds/1.xml").write_text(FEED.format("".join(map(POST.format, POSTS))))
    (root / "data/shared.tsv").write_text("2026-11-29\thttps://s.com/1\tShared\n2026-11-29\thttps://f.com/Both?r=6\tBoth\n"
                                          "2026-11-29\thttps://other.com/x\tSame\n")
    for n, title in enumerate(("Paper", "Jump", "Old phone", "Twin", "Twin")):
        (root / f"data/articles/{n}.json").write_text(json.dumps(
            {"url": f"https://p.com/{n}", "title": title, "html": "<p>" + "wxyz " * WORDS + "</p>", "day": "2026-11-29",
             "saved": datetime.fromtimestamp(NOW - 9 * 86400).astimezone().isoformat()}))
    if stats:
        db = sqlite3.connect(root / "data/koreader/statistics.sqlite3")
        db.execute("CREATE TABLE book (id, title, md5, authors)")
        db.execute("CREATE TABLE page_stat_data (id_book, page, start_time, duration, total_pages)")
        for i, (title, rows) in enumerate(dict(visits).items()):
            db.execute("INSERT INTO book VALUES (?, ?, ?, ?)", (i, title.rstrip("2"), title, "A. Writer" if title == "Novel" else "N/A"))
            db.executemany("INSERT INTO page_stat_data VALUES (?, ?, ?, ?, ?)", [(i, p, NOW - 60 + k, s, t) for k, (p, t, s) in enumerate(rows)])
        db.commit()
        db.close()
    return root


def log(root, ts=0, **q):
    with open(root / "data/logs/reading.log", "a") as f:
        f.write(json.dumps({"ts": NOW + ts, "request": {
            "method": "POST", "uri": "/read/log?" + urlencode(q), "headers": {"Sec-Fetch-Site": ["same-origin"]}}}) + "\n")


def rate(root, url, value, at):
    log(root, u=url, r=value, at=NOW + at)


def scores(root, since=0):
    with contextlib.redirect_stderr(io.StringIO()):
        return taste.rows(root, ratings.update(root), NOW, since)


def got(root):
    return {r["title"]: r["points"] for r in scores(root)}


pages = lambda *n, total=10, seconds=30: [(p, total, seconds) for p in n]
# The table of points.
for part, rating, want in ((None, None, 0), (0.1, None, 0), (0.25, None, 1), (0.79, None, 1), (0.8, None, 3), (1, None, 3),
                           (None, "bad", -3), (0, "good", 2), (0.1, "great", 4), (0.25, "bad", -3), (1, "bad", -3), (None, "good", 5), (0.25, "good", 3),
                           (1, "good", 5), (None, "great", 7), (0.25, "great", 5), (1, "great", 7)):
    assert sum(taste.points(part, rating, part is None and rating in ("good", "great"))) == want, (part, rating)

# The e-reader: the part of a post's own pages, with no score for idle time, flips or a real book with the same title.
VISITS = {"Few": pages(1), "Quarter": pages(1, 2, 3), "Most": pages(*range(1, 9)), "Idle": pages(1, 1, 1, 1, seconds=120),
          "Novel": pages(*range(1, 11)), "Flips": pages(*range(1, 11), seconds=9), "Short": pages(1, 1, total=1, seconds=120),
          "Resized": [(1, 4, 30), (2, 4, 30), *pages(6, 7, 8)], "Great": pages(*range(1, 6)), "Great2": pages(*range(6, 9)),
          "Shared": pages(*range(1, 10)), "Bad": pages(*range(1, 11)), "Same": pages(*range(1, 11)),
          "Both": pages(*range(1, 11)), "Unknown": pages(*range(1, 11))}
root = site(VISITS)
WANT = {"Few": 0, "Idle": 0, "Quarter": 1, "Most": 3, "Resized": 3, "Great": 3, "Shared": 3, "Bad": 3, "Both": 3}
assert got(root) == WANT
assert scores(root) == scores(root)
assert {r["title"]: r["origin"] for r in scores(root) if r["title"] in ("Most", "Shared", "Both")} == {
    "Most": "feed", "Shared": "shared", "Both": "shared"}
assert scores(root, NOW) == []  # reading before this day does not count

# A rating adds to the reading, Bad cancels it, and a rating that is removed leaves the reading.
rate(root, "https://f.com/Great", "great", -50)
rate(root, "https://f.com/Bad", "dislike", -50)  # an old link
rate(root, "https://f.com/Most", "like", -50)
rate(root, "https://f.com/Unread", "good", -50)
rate(root, "https://f.com/Both", "bad", -50)  # the feed's post, read as the shared link
assert got(root) == WANT | {"Great": 7, "Bad": -3, "Most": 5, "Unread": 5, "Both": -3}
assert [(r["part"], taste.how(r)) for r in scores(root) if r["title"] == "Unread"] == [
    (None, "rated Good, reading unknown and counted as read")]
rate(root, "https://f.com/Bad", "none", -40)
rate(root, "https://f.com/Unread", "none", -40)
assert got(root) == WANT | {"Great": 7, "Most": 5, "Both": -3}

# The phone: the part that was shown, limited by the time without the idle minute of each visit.
root = site()
log(root, t="Paper", s=100, p=20, b=60)
log(root, t="Paper", s=110, p=40, b=100)
log(root, t="Jump", s=70, p=100, b=100)
log(root, t="Old phone", s=150, p=30)
log(root, t="Twin", s=500, p=100, b=100)  # two articles have this title
assert got(root) == {"Paper": 3, "Jump": 0, "Old phone": 1}
assert {r["part"] for r in scores(root)} == {1, 0.11, 0.3}

# A short visit is known reading, so a Good there does not assume more.
root = site()
log(root, t="Paper", s=50, p=6, b=6)
assert got(root) == {"Paper": 0}
rate(root, "https://p.com/0", "good", 0)
assert got(root) == {"Paper": 2}

# The paper on the e-reader: an article of an old edition that the page model can place, and nothing of a new one.
MAP = [["Paper", 360], ["Jump", 360], ["Old phone", 360]]
PAGES = [(1, 38, 9), (15, 38, 50), (16, 38, 50), (17, 38, 20)]
for page_map, rows, want in ((MAP, PAGES, {"Jump": 3}), ([["", 0], *MAP], PAGES, {}), (MAP, PAGES[:2], {}), (MAP, PAGES[1:], {}),
                             (MAP, [(1, 38, 9), (15, 38, 120), (15, 38, 120)], {})):  # one page left open
    root = site({"edition": rows})
    (root / "data/pages/edition.json").write_text(json.dumps(page_map))
    assert got(root) == want, (page_map, rows, got(root))

# The age halves the score in 30 days, and a clock that runs ahead does not raise it.
state = {"articles": {k: {"title": t, "source": s, "section": "S", "origin": "feed"} for k, t, s in (
    ("a?", "A", "a.com"), ("b?", "B", "b.com"), ("c?", "C", "c.com"), ("d?", "D", "d.com"))}, "ereader": {},
         "ratings": {"a?": {"r": "great", "at": NOW - 60 * 86400}, "b?": {"r": "bad", "at": NOW - 30 * 86400},
                     "c?": {"r": "good", "at": NOW + 9e6}, "d?": {"r": "great", "at": NOW - 91 * 86400}}}
rows = taste.rows(site(), state, NOW)
assert [(r["title"], r["score"]) for r in rows] == [("C", 5), ("A", 1.75), ("D", 0.855), ("B", -1.5)]
COUNTED = "reading unknown and counted as read"
assert taste.strongest(rows, NOW) == [(5, "C", f"rated Good, {COUNTED}"), (1.75, "A", f"rated Great, {COUNTED}"), (-1.5, "B", "rated Bad")]
assert taste.origins(state, rows) == "shared: 0 articles, 0 read, 0 rated\nfeed: 4 articles, 0 read, 4 rated\npaper: 0 articles, 0 read, 0 rated"
assert taste.block([], NOW, set()) == ""
many = [{**rows[0], "source": s} for s in "x" * 9 + "".join(map(chr, range(200, 240)))]
assert len(taste.strongest(many, NOW)) == 30 and len(taste.strongest(many[:9], NOW)) == 5


# An old rating stays old after a short look, or after reading that Bad cancels.
for value, seen, want in (("great", pages(1, 2, total=100), 1), ("bad", pages(*range(1, 11)), -0.75), ("great", pages(1, 2, 3), 2)):
    root = site({"Most": seen})
    log(root, ts=-60 * 86400, u="https://f.com/Most", r=value, at=NOW - 60 * 86400)
    assert round(scores(root)[0]["score"], 2) == want
# A late rating does not make old reading new, and reading or a rating older than 90 days does not count for the paper.
for read_days, rated_days, all_, paper in ((60, 0, 4.75, 4.75), (0, 60, 4, 4), (120, 0, 4.19, 4), (0, 120, 3.25, 3), (120, 120, 0.44, None)):
    row = {"title": "T", "source": "s", "part": 0.9, "rating": "great", "assumed": False, "read_at": NOW - read_days * 86400, "rated_at": NOW - rated_days * 86400}
    assert round(taste.score(row, NOW), 2) == all_
    assert [n for n, *_ in taste.strongest([row], NOW)] == ([paper] if paper else [])
root = site()
log(root, ts=-8 * 86400, t="Paper", s=500, p=100, b=100)
rate(root, "https://p.com/0", "good", 0)
row, = scores(root)
assert (row["part"], row["points"], row["score"]) == (1, 5, round(2 + 3 * 0.5 ** (8 / 30), 3))
# The same on one device: only a quarter that is read again makes the reading new.
for later, want in ((1, 1.5), (3, 3)):
    root = site({"Most": pages(*range(1, 11))})
    db = sqlite3.connect(root / "data/koreader/statistics.sqlite3")
    db.execute("UPDATE page_stat_data SET start_time = start_time - ?", (30 * 86400 - 60,))
    db.executemany("INSERT INTO page_stat_data VALUES (0, ?, ?, 30, 10)", [(p, NOW - 1) for p in range(1, later + 1)])
    db.commit()
    db.close()
    assert round(scores(root)[0]["score"], 2) == want
row, = scores(site({"Most": [(1, 1200, 30)]}))
assert (row["part"], row["points"]) == (0, 0)  # one page of a long post is known and small
root = site()
for day, n, s in ((8, 1, 500), (0, 40, 5)):
    for _ in range(n):
        log(root, ts=-day * 86400, t="Paper", s=s, p=100, b=100)
assert round((NOW - scores(root)[0]["read_at"]) / 86400) == 8
for later, want in ((70, 8), (200, 0)):
    root = site()
    log(root, ts=-8 * 86400, t="Paper", s=500, p=100, b=100)
    log(root, ts=0, t="Paper", s=later, p=100, b=100)
    assert round((NOW - scores(root)[0]["read_at"]) / 86400) == want
# The Kindle's lines use the same date: 100 lines, 20 are a quarter, and less than that has its newest date.
assert [reading.read_date([1] * 80 + [8] + [9] * n, 100) for n in (10, 18, 19)] == [1, 1, 8] and reading.read_date([1, 9], 100) == 9
assert reading.read_date([1, 2, 3, 4] * 25 + [9] * 25, 125) == 4  # one page of a short post, left open
# A later short look on another device or at another URL does not make the reading new.
real, taste.parts_read = taste.parts_read, lambda *_: ({"f.com/Both?": [(0.9, NOW - 30 * 86400), (0.1, NOW)], "f.com/Both?r=6": [(0.1, NOW)]}, True)
assert [r["score"] for r in scores(site())] == [1.5]
taste.parts_read = real
# A paper copy with another title does not lose the reading of the post, also when the post left its feed.
LONG = "Long " * 40
root = site({"Most": pages(*range(1, 11)), LONG: pages(*range(1, 11)), "Links": pages(*range(1, 11))})
(root / "data/articles/9.json").write_text(json.dumps({"url": "https://f.com/Most", "title": "Most | Site", "html": "", "saved": "2026-11-29T00:00:00+00:00"}))
with open(root / "data/shared.tsv", "a") as f:
    f.write(f"2026-11-29\thttps://l.com/1\t{LONG}\n2026-11-29\thttps://w.com/?p=1\tLinks\n2026-11-29\thttps://w.com/?p=2\tLinks\n")
for k, value in ((1, "great"), (2, "bad")):  # two posts that differ only in the query are two articles
    rate(root, f"https://w.com/?p={k}", value, -50 + k)
for feed in (None, FEED.format("")):
    if feed:
        (root / "www/feeds/1.xml").write_text(feed)
    assert sorted((r["title"][:5], r["points"], r["origin"]) for r in scores(root)) == [
        ("Links", -3, "shared"), ("Links", 7, "shared"), ("Long ", 3, "shared"), ("Most", 3, "feed")]
# The part never rounds up over a limit.
row = scores(site({"Most": [(p, 200, 30) for p in range(1, 160)]}))[0]
assert (row["part"], row["points"], taste.how(row)) == (0.79, 1, "read part")


def limited(*rows):
    """The limits for (rating, source, days ago) rows."""
    at = lambda d: NOW - d * 86400
    return taste.limits([{"rating": v, "source": s, "rated_at": at(d)} for v, s, d in rows], NOW, {"x.com", "y.com"})


bad, good, great = ("bad", "x.com", 1), ("good", "y.com", 1), ("great", "X.com", 1)
assert limited(bad, bad, bad) == (False, [])
assert limited(*[good] * 5, (None, "x.com", 1)) == (True, [])
assert limited(*[("bad", "private.com", 1)] * 5) == (True, [])
assert limited(*[bad] * 2, *[good] * 3)[1] == ["LIMIT 1 | x.com"]
assert limited(*[bad] * 2, ("good", "X.com", 1), *[good] * 3)[1] == []
assert limited(*[bad] * 3, great, *[good] * 3)[1] == []
assert limited(*[bad] * 4)[1] == limited(*[bad] * 4, *[good] * 3)[1] == ["LIMIT 0 | x.com"]
assert limited(*[bad] * 5, great)[1] == ["LIMIT 1 | X.com"]
assert limited(*[("bad", "x.com", 91)] * 4, *[good] * 5)[1] == []
# One article with two URLs is one rating.
root = site()
for url in ("https://f.com/Both", "https://f.com/Both?r=6", "https://f.com/Great", "https://f.com/Most", "https://f.com/Few"):
    rate(root, url, "bad" if "Both" in url else "good", -50)
assert taste.limits(scores(root), NOW, set()) == (False, []) and sum(r["rating"] is not None for r in scores(root)) == 4
# A name is public when the paper or a feed has it, also when I shared the same article.
for url in ("https://f.com/Both", "https://s.com/1", "https://p.com/0"):
    with open(root / "data/shared.tsv", "a") as f:
        f.write(f"2026-11-29\t{url}\tX\n")
assert taste.public_names(ratings.update(root)) == {"f.com", "p.com"}
links = {"source": "s.com", "title": "X", "section": "Shared link", "origin": "shared"}
assert ratings.combine(ratings.combine(links, {**links, "origin": "paper"}), links)["public"] and not ratings.combine(None, links)["public"]
assert taste.public_names({"articles": {"k": ratings.combine(None, links)}}) == set()
(root / "www/feeds/1.xml").write_text(FEED.format(""))
assert taste.public_names(ratings.update(root)) == {"f.com", "p.com"}

# Missing or broken input never stops the paper, and the other inputs still count.
assert got(site(stats=False)) == {}
root = site(VISITS)
rate(root, "https://f.com/Most", "great", -50)
(root / "data/koreader/statistics.sqlite3").write_text("x" * 5000)
(root / "data/pages/a.json").write_text("{")
(root / "data/articles/0.json").write_text("{")
log(root, t="Jump", s=500, p=100, b=100)
assert got(root) == {"Most": 4}  # a source failed, so nothing is assumed
assert [(r["part"], r["assumed"], taste.how(r)) for r in scores(root)] == [(None, False, "rated Great")]
for path, text in (("data/koreader/statistics.sqlite3", "x" * 5000), ("data/articles/0.json", "{"), ("data/articles/0.json", "[]"), ("www/editions/a.epub", "x")):
    broken = site()
    log(broken, u="https://f.com/Most", r="great", at=NOW)
    assert got(broken) == {"Most": 7}
    (broken / path).write_text(text)
    assert got(broken) == {"Most": 4}, path
log(root, u="https://f.com/Most", r="great", at=datetime.now().timestamp(), ts=datetime.now().timestamp() - NOW)  # the next clock is real
here = Path(__file__).resolve().parent
for f in here.glob("*.py"):
    (root / f.name).write_text(f.read_text())
run = lambda *args: subprocess.run([sys.executable, "taste.py", *args], cwd=root, env={**os.environ, "PATH": ""}, text=True, capture_output=True, check=True).stdout
assert run().strip() == ""  # Claude is not there: no subjects, and no title
assert json.loads(run("rows"))["key"] == "f.com/Most?"
print("ok")
