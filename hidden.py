#!/usr/bin/env python3
"""Write data/hidden.json: the URLs of earlier articles that I rated or finished, which frontpage.py leaves out.

run.sh calls this right before the build. Once an edition of today is out, the list of today stays, so no
article leaves the paper before the next day. Any problem hides less, and never stops the paper.
The stored articles stay, so the picks, the ratings and MY TASTE do not change.
"""
import json
import sys
from collections import Counter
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
PHONE_END = 95  # percent of the article
PHONE_IDLE = 60  # progress.js counts this many seconds after the last touch
HEADER_LINES = 3


def stored_articles(root: Path) -> list[dict]:
    """A title that two articles share is "": the reading statistics cannot tell them apart."""
    found, broken = [], False
    for path in root.glob("data/articles/*.json"):
        try:
            a = json.loads(path.read_text())
            found.append({"url": a["url"], "title": reading.norm(a["title"]), "today": rules.is_today(a),
                          "since": datetime.fromisoformat(a["saved"]).timestamp(),
                          "need": FAST * 60 * rules.words(a["html"]) / WORDS_PER_MIN,  # seconds
                          "lines": reading.lines_of(a["html"]) + HEADER_LINES})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            print(f"hidden: {path.name} is broken, so only ratings count", file=sys.stderr)  # it can share a title
            broken = True
    titles = Counter(a["title"] for a in found)
    return [a | {"title": a["title"] if titles[a["title"]] == 1 and not broken else ""}
            for a in found]


def earlier_articles(root: Path) -> list[dict]:
    """The articles of earlier days that an edition had."""
    last = max((p.stat().st_mtime for p in root.glob("www/editions/[!.]*.epub")), default=0)
    return [a for a in stored_articles(root) if not a["today"] and a["since"] <= last]


def readable(articles: list[dict]) -> dict[str, dict]:
    return {a["title"]: a for a in articles if a["title"] and a["need"]}


def rated_urls(root: Path, articles: list[dict]) -> set[str]:
    """Any rating means that I read it."""
    taps = ratings.update(root)["ratings"]
    return {a["url"] for a in articles if taps.get(key(a["url"]), {}).get("r") in ratings.RATED}


def phone_visits(root: Path, articles: dict[str, dict], since: float = 0) -> dict[str, tuple[int, int, float]]:
    """title -> percent of the text that the phone showed, seconds without the idle time, reading.read_date."""
    seconds, percent, times, last = Counter(), Counter(), {}, {}
    for ts, q in ratings.phone_log(root):
        try:
            title = reading.norm(q["t"][0])
            if ts < max(since, articles[title]["since"]):
                continue
            active = max(0, int(q["s"][0]) - PHONE_IDLE)
            seconds[title] += active
            # A page without b sent only p, the percent of the whole page. It is never above b.
            percent[title] = max(percent[title], int(q.get("b", q["p"])[0]))
            times.setdefault(title, []).extend([ts] * min(active, int(articles[title]["need"])))
            last[title] = max(last.get(title, 0), ts)
        except (KeyError, ValueError):
            continue
    return {t: (percent[t], seconds[t], reading.read_date(times[t] or [at], articles[t]["need"], 1)) for t, at in last.items()}


def phone_read(root: Path, articles: dict[str, dict]) -> set[str]:
    """Titles that the phone showed to the end of the text, for long enough."""
    return {t for t, (percent, seconds, _) in phone_visits(root, articles).items()
            if seconds and percent >= PHONE_END and seconds >= articles[t]["need"]}


def placed(total: int, page_map: list[list], articles: dict[str, dict]):
    """(title, lowest and highest page that can be its first, lines on a page) of each article that the
    page model can tell apart from its neighbours."""
    per_page = sum(n for _, n in page_map) / (total - reading.FRONT_PAGES)
    edge, tail = reading.edge_pages(total), inf  # tail: pages from the end of a text to the next article
    for i, (title, start, end) in enumerate(reading.spans(total, page_map)):
        a = articles.get(reading.norm(title))
        pages = a["lines"] / per_page if a else 0
        before, tail = tail, end - start - pages
        # A text on one page can be read at a glance or left open: no way to tell.
        if pages >= 2 and min(before, tail) + NEARLY * pages > 2 * edge:
            # Only the front pages come before the first article, and their number is known.
            yield reading.norm(title), start - (edge if i else 0), start + edge, per_page


def edition_lines(visits: list[tuple], total: int, page_map: list[list], articles: dict[str, dict]):
    """(title, {line that was on screen for long enough: last time}) from the visits of one edition in one layout.

    A link from the front page lands on the article's first page. The page model can be off by an edge, so the
    lowest landing inside that range is the first page. Without one nothing counts: after a jump from another
    page, the pages can be the end of the article before. The same holds for a visit that is too short for its page."""
    landings = [p for (p, _, _), (before, _, _) in zip(visits, [(inf, 0, 0), *visits])
                if before <= reading.FRONT_PAGES and p > before + 1]
    for title, low, high, per_page in placed(total, page_map, articles):
        first = low if low == reading.FRONT_PAGES + 1 else min((p for p in landings if low <= p <= high), default=None)
        if first is None:
            continue
        a, span = articles[title], max(1, round(per_page))
        yield title, {round((page - first) * per_page) + n: at for page, seconds, at in visits
                      if at >= a["since"] and seconds >= span * a["need"] / a["lines"]
                      for n in range(span)}


def kindle_read(root: Path, articles: dict[str, dict], since: float = 0) -> dict[str, tuple[float, float]]:
    """title -> part of its lines read and reading.read_date, with NEARLY all lines read in all editions together.
    One page is not enough, because it can be left open.

    Only editions with a list of links after each article count, which is where the page model can tell two
    articles apart. Without it they are 3 to 20 pages long and adjacent, and the model can be 1.1% of all pages
    off (measured, 4.5 of 419), so only a few of them could count. There only a rating or the phone hides one."""
    maps = reading.page_maps(root / "data")
    layouts = {}
    for md5, total, *visit in reading.page_visits(root, "b.md5, p.total_pages, p.page, p.duration, p.start_time"):
        if visit[-1] >= since and md5 in maps and maps[md5][0][0] and total > reading.FRONT_PAGES:
            layouts.setdefault((md5, total), []).append(tuple(visit))
    seen = {}
    for (md5, total), visits in layouts.items():
        for title, lines in edition_lines(visits, total, maps[md5], articles):
            before = seen.setdefault(title, {})
            before.update((n, max(at, before.get(n, 0))) for n, at in lines.items() if n in range(articles[title]["lines"]))
    return {t: (len(lines) / articles[t]["lines"], reading.read_date(lines.values(), articles[t]["lines"])) for t, lines in seen.items()
            if len(set(lines.values())) > 1 and len(lines) >= NEARLY * articles[t]["lines"]}


def attempt(what: str, f, *args, failed={}):
    try:
        return f(*args)
    except Exception as e:  # the paper is more important than this filter
        print(f"no {what} ({type(e).__name__}: {e})", file=sys.stderr)
        return failed


def update(root: Path = ROOT) -> None:
    if any(root.glob(f"www/editions/morning-paper-{rules.today()}-no*.epub")):
        print("hidden: the list of today stays")
        return
    articles = earlier_articles(root)
    by_title = readable(articles)
    rated = set(attempt("ratings", rated_urls, root, articles))
    attempt("new page maps", reading.map_editions, root / "data", root / "www")
    titles = {*attempt("phone reading", phone_read, root, by_title), *attempt("Kindle reading", kindle_read, root, by_title)}
    read = {by_title[t]["url"] for t in titles} - rated
    tmp = root / "data" / ".hidden.json"
    tmp.write_text(json.dumps({"day": rules.today(), "urls": sorted(rated | read)}))
    tmp.replace(root / "data" / "hidden.json")
    print(f"hidden: {len(read)} read, {len(rated)} rated")


if __name__ == "__main__":
    update()
