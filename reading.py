"""What the e-reader's statistics say about reading. KOReader stores no file path, so:
- A feed post or a shared link is a book of its own, known by its title.
- A paper edition is known by its KOReader file hash. Each edition gets a page map in data/pages/, because
  the server deletes old editions and KOReader stores only (page, total pages).
"""
import hashlib
import html
import json
import re
import sqlite3
import zipfile
from pathlib import Path

from rules import one_line

PAGE_SECONDS = 15  # a shorter visit is a flip. On 13 real posts, 10 and 15 agreed on which were read in full, and 20 lost 3 of 10
CELLS = 1000
QUARTER = 0.2  # the part read that counts as about a quarter
# The page model: an article's length is its number of lines of text. Measured against KOReader's own layout
# of 3 editions at font sizes 16 to 32. ponytail: a page near an article's edge counts for no article, and
# an exact map would need KOReader on the server.
LINE_CHARS, FRONT_PAGES, EDGE = 50, 2, 0.005
HEADING = 1.6  # lines of text as high as one line of a heading
# The page map of an edition without upstream's list of other articles after each article starts with an entry
# without a title: week.xhtml, the pages between the front page and the articles. Its rows grow with the font too.
# Measured in KOReader: 3.8 to 4.4 lines for a row at font sizes 16 to 24, and 5.4 at 32.
ROW_LINES, OLD_LIST = 4, "<h2>More in this edition</h2>"


def norm(title: str) -> str:
    return " ".join(re.sub(r"\W+", " ", html.unescape(title)).lower().split())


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
    body = re.sub(r"(?s)<pre.*?</pre>", lambda m: m[0].replace("\n", "<br/>"), body)
    total, parts = 0, re.split(r"(</p>|<br ?/?>|</h\d>|</li>|</blockquote>|</tr>|</pre>|</div>)", body)
    for text, end in zip(parts[::2], [*parts[1::2], ""]):
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()
        n = -(-len(text) // LINE_CHARS) or end.startswith("<br")
        total += n * (HEADING if end.startswith("</h") else 1)
    return round(total)


def map_editions(data: Path, www: Path) -> None:
    (data / "pages").mkdir(exist_ok=True)
    for epub in www.glob("editions/[!.]*.epub"):
        out = data / "pages" / f"{partial_md5(epub)}.json"
        if out.exists():
            continue
        with zipfile.ZipFile(epub) as z:
            names = sorted((n for n in z.namelist() if re.search(r"art_\d+\.xhtml$", n)),
                           key=lambda n: int(re.search(r"art_(\d+)", n)[1]))
            pages = [z.read(n).decode() for n in names]
            rows = sum(z.read(n).count(b'class="row"') for n in z.namelist() if n.endswith("/week.xhtml"))
        title = lambda p: html.unescape(re.sub(r"<[^>]+>", "", (re.search(r"(?s)<h1>(.*?)</h1>", p) or ["", ""])[1]))
        tmp = out.with_suffix(".tmp")
        # An article of a new edition can have that heading in its own text.
        week = [] if not rows and all(OLD_LIST in p for p in pages) else [["", ROW_LINES * rows]]
        tmp.write_text(json.dumps(week + [[title(p) or "Untitled", lines_of(p)] for p in pages]))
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


def page_maps(data: Path) -> dict[str, list]:
    return {p.stem: json.loads(p.read_text()) for p in data.glob("pages/*.json")}


def page_visits(root: Path, columns: str) -> list[tuple]:
    """The rows of KOReader's statistics, oldest first."""
    path = root / "data" / "koreader" / "statistics.sqlite3"
    if not path.exists():
        return []
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return db.execute(f"SELECT {columns} FROM page_stat_data p JOIN book b ON b.id = p.id_book ORDER BY p.start_time").fetchall()
    finally:
        db.close()


def read_date(times, size: float, visits: int = 2) -> float:
    """When the newest quarter of the article was read, so that a short later look does not make old reading new.
    times: the last time of each unit of the article (line, cell or second). size: the number of units.
    One page can be more than a quarter and left open, so the quarter needs that many different visits."""
    newest = sorted(times, reverse=True)
    latest = sorted(set(newest), reverse=True)[:visits][-1]
    for n, at in enumerate(newest, 1):
        if n >= QUARTER * size and at <= latest:
            return at
    return newest[0]


def posts(root: Path, since: float = 0) -> dict[str, tuple[float, float]]:
    """norm(title) -> (part read, read_date) of each KOReader book without an author, from its own pages.

    A feed post or a shared link is one book, so its page numbers give the part directly. Another font size
    gives another number of pages, so the pages become cells. The same post can also be two books."""
    cells, pages = {}, {}
    for title, author, page, total, seconds, at in page_visits(root, "b.title, b.authors, p.page, p.total_pages, p.duration, p.start_time"):
        # News Downloader writes no author. A real book has one, so a novel with the title of a post does not count.
        if author not in (None, "", "N/A") or seconds < PAGE_SECONDS or at < since or not 1 <= page <= total:
            continue
        title = norm(one_line(title or ""))  # as ratings.py stores it
        cells.setdefault(title, {}).update(dict.fromkeys(range((page - 1) * CELLS // total, max((page - 1) * CELLS // total + 1, page * CELLS // total)), at))
        pages.setdefault(title, set()).add((page, total))
    # One page can be left open, or be all of a short post. One page of a long post is a known small part.
    return {t: (len(c) / CELLS, read_date(c.values(), CELLS)) for t, c in cells.items() if len({p for p, _ in pages[t]}) > 1 or len(c) / CELLS < QUARTER}


if __name__ == "__main__":
    assert norm("A Title &amp; “More” ") == norm("A title & More")
    assert lines_of("<h2>T</h2><p>" + "x" * 51 + "</p><pre>a\n\nb</pre>") == 7
