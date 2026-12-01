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
                           (None, "bad", -3), (0.25, "bad", -3), (1, "bad", -3), (None, "good", 2), (0.25, "good", 3),
                           (1, "good", 5), (None, "great", 4), (0.25, "great", 5), (1, "great", 7)):
    assert taste.points(part, rating) == want, (part, rating)

# The e-reader: the part of a post's own pages, with no score for idle time, flips or a real book with the same title.
VISITS = {"Few": pages(1), "Quarter": pages(1, 2, 3), "Most": pages(*range(1, 9)), "Idle": pages(1, 1, 1, 1, seconds=120),
          "Novel": pages(*range(1, 11)), "Flips": pages(*range(1, 11), seconds=9), "Short": pages(1, 1, total=1, seconds=120),
          "Resized": [(1, 4, 30), (2, 4, 30), *pages(6, 7, 8)], "Great": pages(*range(1, 6)), "Great2": pages(*range(6, 9)),
          "Shared": pages(*range(1, 10)), "Bad": pages(*range(1, 11)), "Same": pages(*range(1, 11)),
          "Both": pages(*range(1, 11)), "Unknown": pages(*range(1, 11))}
root = site(VISITS)
WANT = {"Quarter": 1, "Most": 3, "Resized": 3, "Great": 3, "Shared": 3, "Bad": 3, "Both": 3}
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
assert got(root) == WANT | {"Great": 7, "Bad": -3, "Most": 5, "Unread": 2, "Both": -3}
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
assert [(r["title"], r["decayed"]) for r in rows] == [("C", 2), ("A", 1), ("D", 0.489), ("B", -1.5)]
assert taste.block(state, rows, NOW).splitlines() == [
    "3 ratings in the last 90 days: weak hints only", "+2.0 | C | c.com | S | rated Good | 0 days ago",
    "+1.0 | A | a.com | S | rated Great | 60 days ago", "-1.5 | B | b.com | S | rated Bad | 30 days ago"]
assert taste.origins(state, rows) == "shared: 0 articles, 0 read, 0 rated\nfeed: 4 articles, 0 read, 4 rated\npaper: 0 articles, 0 read, 0 rated"
assert taste.block(state, [], NOW) == ""
many = [{**rows[0], "source": s} for s in "x" * 9 + "".join(map(chr, range(200, 240)))]
assert len(taste.block(state, many, NOW).splitlines()) == 1 + 30
assert len(taste.block(state, many[:9], NOW).splitlines()) == 1 + 5

# Missing or broken input never stops the paper, and the other inputs still count.
assert got(site(stats=False)) == {}
root = site(VISITS)
rate(root, "https://f.com/Most", "great", -50)
(root / "data/koreader/statistics.sqlite3").write_text("x" * 5000)
(root / "data/pages/a.json").write_text("{")
(root / "data/articles/0.json").write_text("{")
log(root, t="Jump", s=500, p=100, b=100)
assert got(root) == {"Most": 4}
log(root, u="https://f.com/Most", r="great", at=datetime.now().timestamp(), ts=datetime.now().timestamp() - NOW)  # the next clock is real
here = Path(__file__).resolve().parent
for f in here.glob("*.py"):
    (root / f.name).write_text(f.read_text())
run = lambda *args: subprocess.run([sys.executable, "taste.py", *args], cwd=root, text=True, capture_output=True, check=True).stdout
assert run().splitlines()[1].startswith("+4.0 | Most | f.com | Feed | rated Great") and run() == run()
assert json.loads(run("rows"))["key"] == "f.com/Most?"
print("ok")
