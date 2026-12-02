"""python3 test_same_day.py: a second run on one day can pick that day's articles again."""
import contextlib
import io
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import essays
import picked

os.environ["PAPER_DAY"] = "2026-11-30"  # the day that the run started; the clock can be past midnight
NOW = datetime(2026, 11, 30, 23, 58).astimezone()
ROOT = Path(tempfile.mkdtemp())
DATA = ROOT / "data"
for d in ("articles", "rejected"):
    (DATA / d).mkdir(parents=True)
for m in (picked, essays):
    m.ROOT, m.time.time = ROOT, lambda: NOW.timestamp() + 300
picked.DATA = DATA
OLD, TODAY, BAD = "https://www.a.com/old", "https://www.a.com/today/", "https://a.com/bad"
ESSAY, NIGHT = "https://a.com/essay", "https://a.com/night"
for n, (folder, url, saved, day) in enumerate([
        ("articles", OLD, NOW - timedelta(days=1), None), ("articles", TODAY, NOW, None), ("rejected", BAD, NOW, None),
        ("articles", ESSAY, NOW, None), ("articles", NIGHT, NOW + timedelta(minutes=4), "2026-11-30")]):
    saved = saved.astimezone(timezone.utc).isoformat()  # as upstream stores it
    (DATA / folder / f"{n}.json").write_text(json.dumps({"url": url, "title": url, "saved": saved} | ({"day": day} if day else {})))
(DATA / "writers.json").write_text(json.dumps({"a.com/old?": "a.com Old", "a.com/today?": "a.com Today"}))


def output(f):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        f()
    return out.getvalue()


with contextlib.redirect_stderr(io.StringIO()):
    picked.sys.argv = ["picked.py", "list"]
    listed = output(picked.main)
    assert OLD in listed and BAD in listed and TODAY not in listed, listed

    # A rerun that repeats everything works, and another form of the URL is not a second article.
    assert picked.save("https://a.com/today?utm_source=x Love") is True
    assert (DATA / "queue.txt").read_text().split() == [TODAY]
    assert (DATA / "topics.tsv").read_text().startswith(f"{TODAY}\tLove\t")
    assert picked.save(f"{OLD} Love\n{BAD} Love\nSPARE {TODAY} Love") is True
    assert (DATA / "queue.txt").read_text().split() == [TODAY, TODAY]
    assert picked.save(f"{OLD} Love\n{BAD} Love") is False

    # An article fetched past midnight belongs to the day that its run started.
    assert picked.save(f"{NIGHT} Love") is True

    # An evergreen article keeps its section, also as a spare: the age limit of a news section could drop it.
    with open(DATA / "topics.tsv", "a") as f:
        f.write(f"{ESSAY}\tLove\t1\t1\n{TODAY}\tNews\t1\t1\n")
    (ROOT / "sections.txt").write_text("90 400 Love\n90 400 Islam\n")
    topic = lambda url: picked.rules.load_topics(DATA / "topics.tsv")[url][0]
    picked.save(f"{TODAY} Data\nSPARE {ESSAY} Your reading")
    assert (topic(TODAY), topic(ESSAY)) == ("Data", "Love")
    picked.save(f"{ESSAY} Islam")
    assert topic(ESSAY) == "Islam"

    # A section that a rerun gets back counts in that section: the normal sections keep their MAX_PICKS.
    with open(DATA / "topics.tsv", "a") as f:
        f.write(f"{ESSAY}\tInterests\t1\t1\n")
    (DATA / "queue.txt").write_text("")
    picked.save("\n".join([f"{ESSAY} Data", *(f"https://n.com/{n} Data" for n in range(picked.MAX_PICKS)), *(f"https://i.com/{n} Interests" for n in range(picked.INTERESTS_PICKS))]))
    queue = (DATA / "queue.txt").read_text().split()
    assert [u.split("/")[2] for u in queue] == ["n.com"] * picked.MAX_PICKS + ["a.com"] + ["i.com"] * (picked.INTERESTS_PICKS - 1) and topic(ESSAY) == "Interests"

    # The writer of an article from today can come back, and stays known for tomorrow.
    (ROOT / "essays.txt").write_text("a https://a.com/feed\n")
    FEED = "<rss><channel>" + "".join(
        f"<item><title>{t}</title><link>https://b.com/{t}</link><pubDate>Mon, 30 Nov 2026 01:00:00 GMT</pubDate>"
        f'<c:creator xmlns:c="http://purl.org/dc/elements/1.1/">{w}</c:creator></item>'
        for t, w in (("by-old", "Old"), ("by-today", "Today"))) + "</channel></rss>"
    essays.host = lambda url: "a.com"
    essays.urllib.request.urlopen = lambda *a, **k: contextlib.closing(io.BytesIO(FEED.encode()))

    class Clock(datetime):
        now = classmethod(lambda cls, tz=None: NOW.astimezone(tz))

    essays.datetime = Clock
    shown = output(essays.main)
    assert "by-today" in shown and "by-old" not in shown, shown
    assert json.loads((DATA / "writers.json").read_text())["a.com/today?"] == "a.com Today"
    os.environ["PAPER_DAY"] = "2026-12-01"
    assert TODAY in output(picked.main) and "by-today" not in output(essays.main)
    assert picked.save(f"{TODAY} Love\n{NIGHT} Love") is False
print("ok")
