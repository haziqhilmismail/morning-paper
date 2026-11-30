#!/usr/bin/env python3
"""Write data/hidden.json: the URLs of earlier articles that I rated or finished, which frontpage.py leaves out.

run.sh calls this right before the build. A rerun on the same day hides nothing more, so no article
leaves the editions of a day before the next day. Any problem hides less, and never stops the paper.
The stored articles stay, so the picks, the ratings and MY READING do not change.
"""
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from math import inf
from pathlib import Path

import ratings
import reading
import rules
from picked import key

ROOT = Path(__file__).resolve().parent
WORDS_PER_MIN = 200  # as upstream's "(N min)"
FAST = 0.5  # reading at twice that speed is still reading; faster is a flip-through
NEARLY = 0.8  # the part of the article's lines that counts as finished on the Kindle
PHONE_END, OLD_PHONE_END = 95, 90  # percent of the article, and of the whole page for a log without "b"
HEADER_LINES = 3


def least_seconds(a: dict) -> float:
    return FAST * 60 * rules.words(a["html"]) / WORDS_PER_MIN


def earlier_articles(root: Path) -> list[dict]:
    found = []
    for path in root.glob("data/articles/*.json"):
        try:
            a = json.loads(path.read_text())
            a = {"url": a["url"], "html": a["html"], "title": reading.norm(a["title"]),
                 "since": datetime.fromisoformat(a["saved"]).timestamp(), "today": rules.is_today(a)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        found.append(a)
    titles = Counter(a["title"] for a in found)
    # The statistics hold only titles, so the reading of two articles with one title cannot be told apart.
    return [a | {"title": a["title"] if titles[a["title"]] == 1 else ""} for a in found if not a["today"]]


def phone_read(root: Path, articles: dict[str, dict]) -> set[str]:
    """Titles that the phone showed to the end of the text, for long enough. An idle page counts no seconds."""
    seconds, ended = Counter(), set()
    for ts, q in ratings.phone_log(root):
        try:
            title = reading.norm(q["t"][0])
            if ts < articles[title]["since"]:
                continue
            seconds[title] += int(q["s"][0])
            at_end = int(q["b"][0]) >= PHONE_END if "b" in q else int(q["p"][0]) >= OLD_PHONE_END
            if at_end:
                ended.add(title)
        except (KeyError, ValueError, TypeError):
            continue
    return {t for t in ended if seconds[t] >= least_seconds(articles[t])}


def kindle_read(root: Path, articles: dict[str, dict]) -> set[str]:
    """Titles with enough time on NEARLY all of their lines, summed over the editions.

    Each line holds at most the time it needs, so one page left open cannot stand in for the others. The page
    model can be off by an edge, so the text can start anywhere in start ± edge."""
    path = root / "data" / "koreader" / "statistics.sqlite3"
    if not path.exists():
        return set()
    body = {t: reading.lines_of(a["html"]) + HEADER_LINES for t, a in articles.items()}
    lines = {t: defaultdict(float) for t in articles}  # title -> line of the article -> seconds
    slack = Counter()
    maps = reading.page_maps(root / "data")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT b.md5, p.page, p.total_pages, p.duration, p.start_time FROM page_stat_data p"
                          " JOIN book b ON b.id = p.id_book").fetchall()
    finally:
        db.close()
    for md5, page, total, duration, started in rows:
        if md5 not in maps or total <= reading.FRONT_PAGES:
            continue
        per_page = sum(n for _, n in maps[md5]) / (total - reading.FRONT_PAGES)
        edge = reading.edge_pages(total)
        tail = inf  # pages from the end of the text before to this article
        for i, (title, start, end) in enumerate(reading.spans(total, maps[md5])):
            t = reading.norm(title)
            pages = body[t] / per_page if t in body else 0
            before, tail = tail, end - start - pages
            early = edge if i else 0  # only the front pages come before the first article
            # A text on one page can be read at a glance or left open: no way to tell.
            # Where the neighbours are too near, their reading could count as reading of this one.
            if (t not in body or pages < 2 or started < articles[t]["since"]
                    or min(before, tail) + NEARLY * pages <= 2 * edge):
                continue
            if start - early <= page <= start + pages + edge:
                slack[t] = max(slack[t], round(edge * per_page))
                first = round((page - start) * per_page)
                span = max(1, round(per_page))
                for line in range(first, first + span):
                    lines[t][line] += duration / span
    done = set()
    for t, seen in lines.items():
        n = body[t]
        need = least_seconds(articles[t]) / n
        if need and max((sum(min(seen.get(k, 0) / need, 1) for k in range(d, d + n))
                         for d in range(-slack[t], slack[t] + 1)), default=0) >= NEARLY * n:
            done.add(t)
    return done


def attempt(what: str, f, *args) -> set[str]:
    try:
        return f(*args)
    except Exception as e:  # the paper is more important than this filter
        print(f"hidden: no {what} ({type(e).__name__}: {e})", file=sys.stderr)
        return set()


def rated_urls(root: Path, articles: list[dict]) -> set[str]:
    """Liked or disliked: both mean that I read it."""
    taps = ratings.update(root)["ratings"]
    return {a["url"] for a in articles if taps.get(key(a["url"]), {}).get("r") in ("like", "dislike")}


def limit(root: Path) -> set[str] | None:
    """The URLs that a rerun can hide: those of the first run of the day. None when this is the first run."""
    try:
        before = json.loads((root / "data" / "hidden.json").read_text())
        if before["day"] == rules.today():
            return set(before["urls"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError):  # it can be a file of today
        return set()
    return set() if any(root.glob(f"www/editions/morning-paper-{rules.today()}-no*.epub")) else None


def update(root: Path = ROOT) -> None:
    out = root / "data" / "hidden.json"
    articles = earlier_articles(root)
    by_title = {a["title"]: a for a in articles if a["title"]}
    rated = attempt("ratings", rated_urls, root, articles)
    attempt("new page maps", reading.map_editions)
    titles = attempt("phone reading", phone_read, root, by_title) | attempt("Kindle reading", kindle_read, root, by_title)
    read = {by_title[t]["url"] for t in titles} - rated
    if (allowed := limit(root)) is not None:
        rated, read = rated & allowed, read & allowed
    tmp = out.with_name(".hidden.json")
    tmp.write_text(json.dumps({"day": rules.today(), "urls": sorted(rated | read)}))
    tmp.replace(out)
    print(f"hidden: {len(read)} read, {len(rated)} rated")


if __name__ == "__main__":
    update()
