"""python3 test_hidden.py: an article that I rated or finished leaves the paper on the next day, and not before."""
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import hidden
import ratings
import reading

DAY1, DAY2, DAY3 = "2026-11-29", "2026-11-30", "2026-12-01"
NOW = datetime.fromisoformat("2026-11-30T09:00:00+00:00")
ratings.time.time = NOW.timestamp
WORDS, LINES = 600, 60  # 3 minutes, so 90 seconds is the least reading time
WEB = 'https://www.a.com/{}/?utm_source=x'


def site(names, day=DAY1):
    root = Path(tempfile.mkdtemp())
    for d in ("data/articles", "data/logs", "data/koreader", "data/pages", "www/feeds", "www/editions"):
        (root / d).mkdir(parents=True)
    html = f"<p>{'w' * 4 + ' '}{'wxyz ' * (WORDS - 1)}</p>"
    for n, name in enumerate(names):
        (root / f"data/articles/{n}.json").write_text(json.dumps(
            {"url": WEB.format(n), "title": name, "html": html, "saved": (NOW - timedelta(days=1)).isoformat(), "day": day}))
    edition(root, DAY1)
    return root


def edition(root, day, at=0):
    path = root / f"www/editions/morning-paper-{day}-no1.epub"
    path.touch()
    os.utime(path, (NOW.timestamp() + at,) * 2)


def log(root, sec="same-origin", ts=0, **q):
    with open(root / "data/logs/reading.log", "a") as f:
        f.write(json.dumps({"ts": NOW.timestamp() + ts, "request": {
            "method": "POST", "uri": "/read/log?" + urlencode(q), "headers": {"Sec-Fetch-Site": [sec]}}}) + "\n")


def hides(root, day=DAY2):
    os.environ["PAPER_DAY"] = day
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        hidden.update(root)
    assert "a.com" not in out.getvalue()
    return {int(u.split("/")[3]) for u in json.loads((root / "data/hidden.json").read_text())["urls"]}, out.getvalue().strip()


def rating(root, n, value, at):
    log(root, u=f"https://a.com/{n}", r=value, at=NOW.timestamp() + at)


# Ratings: a like and a dislike hide from the next day, "none" does not, and a rerun of the day hides nothing more.
root = site(["A", "B", "C", "D"])
rating(root, 0, "dislike", -50)
rating(root, 1, "like", -50)
rating(root, 2, "like", -50)
rating(root, 2, "none", -40)
(root / f"www/editions/morning-paper-{DAY1}-no1.epub").rename(root / "www/editions/morning-paper-2026-11-28-no1.epub")
assert hides(root, DAY1)[0] == set()  # the articles are of that day
assert hides(root) == ({0, 1}, "hidden: 0 read, 2 rated")
edition(root, DAY2)
rating(root, 3, "like", -30)
assert hides(root)[0] == {0, 1}
rating(root, 0, "none", -20)
assert hides(root)[0] == {0, 1}
assert hides(root, DAY3)[0] == {1, 3}
assert ratings.update(root)["ratings"]["a.com/1?"]["r"] == "like"  # MY RATINGS keeps it
# An article that no edition had, because its run failed, stays new.
root = site(["A"])
edition(root, DAY1, -2 * 86400)
rating(root, 0, "like", -50)
assert hides(root)[0] == set()

# Phone: the end of the text and enough time. A jump to the end, half an article or a link from another site is no reading.
root = site(["A “1”", "B", "C", "D", "C2", "Same", "Same", "Early"])
log(root, t="A “1”", s=100, p=20, b=60)
log(root, t="A “1”", s=110, p=40, b=100)
log(root, t="B", s=15, p=100, b=100)
log(root, t="C", s=500, p=40, b=70)
for _ in range(9):
    log(root, t="C2", s=60, p=100, b=100)  # idle
log(root, sec="cross-site", t="D", s=500, p=100, b=100)
log(root, t="D", s="x", p=100, b=100)
log(root, t="Same", s=500, p=100, b=100)
log(root, ts=-2 * 86400, t="Early", s=500, p=100, b=100)
assert hides(root) == ({0}, "hidden: 1 read, 0 rated")

# Kindle: 11 articles of 30 lines a page, each with 2.1 pages of text and 10 pages of other links, so 12.1 pages each.
PAGES = 2 + 11 * 12
BODY = LINES + hidden.HEADER_LINES
names = [f"N{n}" for n in range(11)]


def kindle(pages, titles=names, stats=True, first=()):
    """Titles hidden for {edition: [(page, seconds), ...]}."""
    root = site(titles)
    if not stats:
        return root
    db = sqlite3.connect(root / "data/koreader/statistics.sqlite3")
    db.execute("CREATE TABLE book (id, title, md5)")
    db.execute("CREATE TABLE page_stat_data (id_book, page, start_time, duration, total_pages)")
    for i, (md5, rows) in enumerate(pages.items()):
        (root / f"data/pages/{md5}.json").write_text(json.dumps([*first, *([t, 360] for t in names)]))
        db.execute("INSERT INTO book VALUES (?, 'Morning Paper', ?)", (i, md5))
        db.executemany("INSERT INTO page_stat_data VALUES (?, ?, ?, ?, ?)",
                       [(i, p, NOW.timestamp() - 60 + k, s, PAGES) for k, (p, s) in enumerate(rows)])
    db.commit()
    db.close()
    return root


S = 3 + 12 * 5  # the first page of article 5
assert reading.lines_of(f"<p>{'wxyz ' * WORDS}</p>") == LINES and len(list(reading.spans(PAGES, [[t, 360] for t in names]))) == 11
# Each edition was opened on its front page.
read = lambda pages, **kw: hides(kindle({m: [(1, 9), *v] for m, v in pages.items()}, **kw))[0]
assert read({"a": [(S, 50), (S + 1, 50), (S + 2, 20)]}) == {5}
assert read({"a": [(S - 1, 50), (S, 50), (S + 1, 50)]}) == {5}  # the page model is off by a page
assert read({"a": [(2, 50), (3, 50), (4, 50), (5, 20)]}) == {0}
assert read({"a": [(1, 50), (2, 50), (3, 20)]}) == set()  # the front page
assert read({"a": [(S - 12, 50), (S - 11, 50), (S + 12, 9), (S - 1, 50), (S, 50)]}) == {4}  # back to the end of article 4
assert read({"a": [(9, 5), (S, 50), (S + 1, 50)]}) == set()  # not from the front page
assert read({"a": [(S - 3, 50), (S - 2, 50), (S - 1, 50), (S, 50)]}) == set()  # on from the article before
assert read({m: [(p, 8) for p in range(1, PAGES + 1)] for m in "abcdefg"}) == set()  # 7 flip-throughs
assert read({"a": [(p, 5) for p in range(1, PAGES + 1)]}) == set()  # a flip-through
assert read({"a": [(S, 5), (2, 50), (3, 50)]}) == set()  # the front page is not page 1 of the first article
assert [t for t, *_ in hidden.placed(PAGES, [[t, 360] for t in names], {"n5": {"lines": 59}, "n6": {"lines": 60}})] == ["n6"]
assert not list(hidden.placed(PAGES, [["N1", 60]] * 66, {"n1": {"lines": 60}}))  # too near to each other
assert read({"a": [(S, 120)] * 9}) == set()  # one page left open
assert read({"a": [(S, 120)] * 9 + [(S + 1, 4)]}) == set()
assert read({"a": [(S + 4, 60), (S + 5, 60), (S + 6, 60)]}) == set()  # the links after the article
assert read({"a": [(S, 50)], "b": [(S, 5), (S + 1, 50)]}) == {5}  # half in each of two editions
assert read({"a": [(S, 50)], "b": [(S, 50)]}) == set()  # the same half twice
assert read({"a": [(S, 50), (S + 1, 50), (S + 2, 20)]}, titles=["N5"] + names[1:]) == set()  # two articles with one title
assert read({"a": [(S, 50), (S + 1, 50), (S + 2, 20)]}, first=[["", 0]]) == set()  # an edition of adjacent articles

# The page map: an old edition has only its articles, a new one starts with the week list.
for old, week, want in ((True, 0, [["A", 4]]), (False, 2, [["", 8], ["A", 3]]), (False, 0, [["", 0], ["A", 3]]),
                        (True, 1, [["", 4], ["A", 4]])):  # the last: the heading is in the article's own text
    root = site([])
    (root / f"www/editions/morning-paper-{DAY1}-no1.epub").unlink()
    with zipfile.ZipFile(root / "www/editions/x.epub", "w") as z:
        z.writestr("EPUB/art_0.xhtml", "<h1>A</h1><p>x</p>" + reading.OLD_LIST * old)
        if week:
            z.writestr("EPUB/week.xhtml", '<table class="row">' * week)
    reading.map_editions(root / "data", root / "www")
    assert json.loads(next(root.glob("data/pages/*.json")).read_text()) == want

root = site(["Same", "Same"])
log(root, t="Same", s=500, p=100, b=100)
(root / "data/articles/0.json").write_text("{")
assert hides(root)[0] == set()

# Anything broken hides nothing for that part, and the other parts still count.
root = kindle({"a": [(1, 9), (S, 50), (S + 1, 50), (S + 2, 20)]})
rating(root, 1, "like", -50)
(root / "data/ratings.json").write_text("{")
assert hides(root)[0] == {1, 5}
(root / "data/koreader/statistics.sqlite3").write_text("x" * 5000)
(root / "data/pages/a.json").write_text("{")
assert hides(root, DAY3)[0] == {1}
(root / "data/hidden.json").write_text("[" * 200000)
assert hides(root, DAY3)[0] == {1}
(root / "data/ratings.json").write_text("[]")
assert hides(root, DAY3)[0] == set()
assert hides(kindle({}, stats=False))[0] == set()
print("ok")
