#!/usr/bin/env python3
"""Print what I read in the last 30 days, one "title | source | minutes" line each, for curate.sh.

Only feed posts and paper articles count, never books. KOReader's statistics hold no file path, so:
- A feed post is a title that was in one of the feeds. data/feed_titles.txt keeps every title seen.
- A paper edition is known by its KOReader file hash. Each edition gets a page map in data/pages/, because
  the server deletes old editions and KOReader stores only (page, total pages).
Usage: reading.py [YYYY-MM-DD], the first day that counts.
"""
import hashlib
import html
import json
import re
import sqlite3
import sys
import time
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from rules import one_line, read_lines

ROOT = Path(__file__).resolve().parent
DATA, WWW = ROOT / "data", ROOT / "www"
DAYS, LIMIT, MIN_SECONDS = 30, 15, 60
# The page model: an article's length is its number of lines of text. Measured against KOReader's own layout
# of 3 editions at font sizes 16 to 32. ponytail: a page near an article's edge counts for no article, and
# an exact map would need KOReader on the server.
LINE_CHARS, FRONT_PAGES, EDGE = 50, 2, 0.005


def norm(title: str) -> str:
    return " ".join(re.sub(r"\W+", " ", html.unescape(title)).lower().split())


def feed_titles() -> set[str]:
    """Every title that the feeds and the Telegram links had, kept across runs."""
    path = DATA / "feed_titles.txt"
    known = set(read_lines(path))
    found = set(known)
    for feed in WWW.glob("feeds/*.xml"):
        if feed.name != "paper.xml":
            for t in re.findall(r"<item>.*?<title>(.*?)</title>", feed.read_text(), re.S):
                found.add(norm(re.sub(r"<!\[CDATA\[|\]\]>", "", t)))
    for links in (DATA / "shared.tsv", DATA / "archive.tsv"):
        for line in read_lines(links):
            if len(cells := line.split("\t")) > 2:
                found.add(norm(cells[2]))
    found.discard("")
    if found != known:
        path.write_text("\n".join(sorted(found)) + "\n")
    return found


def partial_md5(path: Path) -> str:
    """KOReader's util.partialMD5: 1 KB samples at 0, 1 KB, 4 KB, 16 KB and so on."""
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for at in [0] + [1024 << (2 * i) for i in range(11)]:
            f.seek(at)
            if not (sample := f.read(1024)):
                break
            digest.update(sample)
    return digest.hexdigest()


def lines_of(page: str) -> int:
    body = re.sub(r"(?s)<head>.*?</head>", "", page)
    texts = (re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", p)).strip()
             for p in re.split(r"</p>|<br ?/?>|</h\d>|</li>|</blockquote>", body))
    return sum(-(-len(t) // LINE_CHARS) for t in texts)


def map_editions(data: Path = DATA, www: Path = WWW) -> None:
    (data / "pages").mkdir(exist_ok=True)
    for epub in www.glob("editions/[!.]*.epub"):
        out = data / "pages" / f"{partial_md5(epub)}.json"
        if out.exists():
            continue
        with zipfile.ZipFile(epub) as z:
            names = sorted((n for n in z.namelist() if re.search(r"art_\d+\.xhtml$", n)),
                           key=lambda n: int(re.search(r"art_(\d+)", n)[1]))
            pages = [z.read(n).decode() for n in names]
        title = lambda p: html.unescape(re.sub(r"<[^>]+>", "", (re.search(r"(?s)<h1>(.*?)</h1>", p) or ["", ""])[1]))
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps([[title(p), lines_of(p)] for p in pages]))
        tmp.replace(out)


def edge_pages(total: int) -> float:
    return max(1, EDGE * total)


def spans(total: int, articles: list[list]):
    """(title, first page, end page) of each article."""
    all_lines = sum(n for _, n in articles)
    start = FRONT_PAGES + 1
    for title, n in articles:
        end = start + n / all_lines * (total - FRONT_PAGES)
        yield title, start, end
        start = end


def article_at(page: int, total: int, articles: list[list]) -> str | None:
    """The title of the article on this page, or None near an edge or on the front page."""
    edge = edge_pages(total)
    for title, start, end in spans(total, articles):
        if start + edge <= page < end - edge:
            return title
    return None


def page_maps(data: Path) -> dict[str, list]:
    return {p.stem: json.loads(p.read_text()) for p in data.glob("pages/*.json")}


def kindle(since: float, feeds: set[str]) -> tuple[dict, dict]:
    """Seconds by title: (feed posts, paper articles)."""
    posts, paper = defaultdict(int), defaultdict(int)
    path = DATA / "koreader" / "statistics.sqlite3"
    if not path.exists():
        return posts, paper
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    maps = page_maps(DATA)
    try:
        for title, md5, page, total, seconds in db.execute(
                "SELECT b.title, b.md5, p.page, p.total_pages, p.duration FROM page_stat_data p"
                " JOIN book b ON b.id = p.id_book WHERE p.start_time > ?", (since,)):
            if md5 in maps:
                if article := article_at(page, total, maps[md5]):
                    paper[one_line(article)] += seconds
            elif norm(title or "") in feeds:
                posts[one_line(title)] += seconds
    finally:
        db.close()
    return posts, paper


def phone(since: float) -> dict:
    """Seconds by title from the phone reader's session log (progress.js), past the first screens."""
    seconds, progress = defaultdict(int), defaultdict(int)
    for path in DATA.glob("logs/reading*.log"):
        for line in path.read_text().splitlines():
            try:
                entry = json.loads(line)
                q = {k: v[0] for k, v in parse_qs(urlsplit(entry["request"]["uri"]).query).items()}
                if entry["ts"] >= since and "r" not in q:  # r is a like or dislike, not a session
                    title = one_line(q["t"])
                    seconds[title] += int(q.get("s", 0))
                    progress[title] = max(progress[title], int(q.get("p", 0)))
            except (ValueError, KeyError, TypeError):
                continue
    return {t: s for t, s in seconds.items() if progress[t] > 10}


def main() -> None:
    since = max(time.time() - DAYS * 86400, datetime.fromisoformat(sys.argv[1]).timestamp() if sys.argv[1:] else 0)
    posts, paper = defaultdict(int), defaultdict(int)
    try:
        map_editions()
        posts, paper = kindle(since, feed_titles())
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as e:
        print(f"Kindle reading: {e}", file=sys.stderr)  # the phone's reading still counts
    for title, s in phone(since).items():
        paper[title] += s
    for source, read in (("feed post", posts), ("Morning Paper article", paper)):
        for title, s in sorted(read.items(), key=lambda r: -r[1])[:LIMIT]:
            if s >= MIN_SECONDS:
                print(f"{title} | {source} | {s // 60}")


if __name__ == "__main__":
    assert norm("A Title &amp; “More” ") == norm("A title & More")
    sample = [["A", 100], ["B", 100], ["C", 2]]
    assert article_at(1, 204, sample) is None and article_at(50, 204, sample) == "A" and article_at(150, 204, sample) == "B"
    assert article_at(103, 204, sample) is None and all(article_at(p, 204, sample) != "C" for p in range(1, 205))
    main()
