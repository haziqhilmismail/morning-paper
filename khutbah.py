#!/usr/bin/env python3
"""On a Friday, store the Selangor Friday khutbah (JAIS) in Malay as the Islam article, and drop any other Islam pick.

run.sh runs it in the morning-paper image after the curation. The khutbah page needs a login, but the WordPress media
API lists the PDFs without one. If the Malay PDF is missing, the English one is used; if neither is found, the edition has
no Islam article.
"""
import hashlib
import html
import io
import json
import re
import ssl
import string
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import picked
import rules

SECTION, WRITER, HOST = "Islam", "JAIS", "e-khutbah.jais.gov.my"
MIN_WORDS = 200
MEDIA = f"https://{HOST}/wp-json/wp/v2/media?search={{}}&per_page=50&_fields=source_url,mime_type"
# The server sends the wrong intermediate certificate. This is the one that signed its certificate (from the AIA URL
# http://secure.globalsign.com/cacert/gsgccr46ovtlsca2025.crt), so the chain still goes to a trusted root.
INTERMEDIATE = Path(__file__).with_name("jais-intermediate.pem")
HEADER = re.compile(r"^((Friday Sermon|Khutbah Jumaat)\b.*|Jabatan Agama Islam Selangor|\.?\d+)$")  # ".1": a verse number
FOOTNOTES = re.compile(r"^(\d+ [A-Za-z][^.\d]{0,39}(\d+:|:\s?)\d+\.\s*)+$")  # "1 an-Nisaa’ 4:59." or "1 Al-Nisa’: 59."
# Some PDFs have no blank line between paragraphs, so a paragraph also ends after a sentence, a short salutation
# ("Hadirin Jumaat yang dikasihi Allah SWT,") or a line in capitals (a heading, not a lone "SWT").
PARA_END = re.compile(r"([.!?:][”’\")]*|^.{1,50},|^[^a-z]{6,})$")
NUMBERED = re.compile(r"\d+\.(\s|$)")  # "1. Umat Islam", or "1." alone on its line
ARABIC = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


def find(media: list[dict], day: date) -> str | None:
    """The full Malay PDF in Rumi (Latin) script for that Friday, else the full English one. "S-" files are the short
    versions, and "JAWI" ones are in Arabic script."""
    stamp = f"{day:%d.%m.%Y}"
    pdfs = [(url.rsplit("/", 1)[-1].lower(), url) for m in media if m.get("mime_type") == "application/pdf"
            and urlsplit(url := m.get("source_url", "")).hostname == HOST]
    for kind in ("-rumi-", "english"):
        for name, url in pdfs:
            if stamp in name and kind in name and not name.startswith("s-"):
                return url
    return None


def skip(line: str) -> bool:
    """A page header, a footnote, or a line that is mostly Arabic."""
    arabic = len(ARABIC.findall(line))
    return bool(HEADER.match(line) or FOOTNOTES.match(line) or (arabic and arabic * 2 >= len(re.findall(r"[A-Za-z]", line))))


def to_html(pages: list[str]) -> tuple[str, str]:
    """(title, html) from the text of each page. The first page is the cover; Arabic text, page headers and
    footnotes stay out."""
    cover, *body = pages
    m = re.search(r"(?:Title|Tajuk):\s*“(.+?)”", cover, re.S)
    title = string.capwords(" ".join(m[1].split())) if m else "Friday khutbah"
    # Each page is stripped, so a sentence goes on across a page break.
    text = "\n".join("\n".join(ln for ln in page.splitlines() if not skip(ln.strip())).strip() for page in body)
    out = ""
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or NUMBERED.match(ln):
            out += "\n\n"
        out += ln + ("\n\n" if PARA_END.search(ln) and not NUMBERED.fullmatch(ln) else " ")
    paras = [" ".join(p.split()) for p in out.split("\n\n") if p.strip()]
    while paras and paras[0].isupper() and paras[0].strip("“”.,: ") in title.upper():  # the title, on 1 or 2 lines
        paras.pop(0)
    return title, "".join(f"<p>{html.escape(p)}</p>" for p in paras)


def get(url: str) -> bytes:
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata=INTERMEDIATE.read_text())
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (morning-paper)"})
    with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
        return r.read(30_000_000)


def pdf_pages(data: bytes) -> list[str]:
    import pypdf
    return [p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(data)).pages]


def stored_today(data: Path) -> str | None:
    """The URL of a khutbah that a run of today already stored, so a second run needs no network."""
    for path in (data / "articles").glob("*.json"):
        try:
            a = json.loads(path.read_text())
            if a.get("domain") == HOST and rules.is_today(a):
                return a["url"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def store(url: str, title: str, body: str, day: date, data: Path) -> None:
    # The name of upstream's slugify(url), so fetch.py finds it "already stored" and does not fetch the PDF itself.
    path = data / "articles" / f"{hashlib.sha1(url.encode()).hexdigest()[:16]}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"url": url, "title": title, "domain": HOST, "published": day.isoformat(), "image": None,
                                "saved": datetime.now().astimezone().isoformat(), "html": body, "comments": [], "day": rules.today()}))


def enqueue(url: str, data: Path) -> None:
    """Queued on each run, so the build counts it as new. It sorts after the picks of the newest curation."""
    topics = rules.load_topics(data / "topics.tsv")
    run = max((r for _, r, _ in topics.values()), default=0)
    with open(data / "topics.tsv", "a") as f:
        f.write(f"{url}\t{SECTION}\t{run}\t{picked.MAX_PICKS + picked.INTERESTS_PICKS}\n")
    with open(data / "queue.txt", "a") as f:
        f.write(f"{url}\n")
    writers = data / "writers.json"
    try:
        known = json.loads(writers.read_text())
    except (OSError, ValueError):
        known = {}
    writers.write_text(json.dumps(known | {picked.key(url): WRITER}))


def drop_islam_picks(data: Path) -> int:
    """On a Friday the khutbah is the Islam article, so Claude's Islam picks and spares leave the queue, and an empty
    Islam place does not go to the retry call."""
    topics = rules.load_topics(data / "topics.tsv")
    islam = lambda topic: topic.lower() == SECTION.lower()
    gone = 0
    for name in ("queue.txt", "spares.txt"):
        urls = rules.read_lines(data / name)
        kept = [u for u in urls if not islam(rules.topic_of(topics, u))]
        gone += len(urls) - len(kept)
        (data / name).write_text("".join(f"{u}\n" for u in kept))
    rules.save_missing(data, [row for row in rules.load_missing(data) if not islam(row[1])])
    return gone


def main(data: Path = picked.DATA, fetch=get, pages=pdf_pages) -> int:
    day = date.fromisoformat(rules.today())
    if day.weekday() != 4:
        return 0
    print(f"khutbah: {drop_islam_picks(data)} other Islam pick(s) dropped")
    url = stored_today(data)
    if not url:
        try:
            url = find(json.loads(fetch(MEDIA.format(quote(f"{day:%d.%m.%Y}")))), day)
            if not url:
                print("khutbah: no PDF for today yet")
                return 0
            title, body = to_html(pages(fetch(url)))
        except Exception as e:  # the site can be down; the paper comes out without it
            print(f"khutbah: not fetched ({type(e).__name__})")
            return 0
        if rules.words(body) < MIN_WORDS:  # a scan or a new layout: better no article than an empty one
            print(f"khutbah: only {rules.words(body)} words of text, not stored")
            return 0
        store(url, title, body, day, data)
        print(f"khutbah: stored, {rules.words(body)} words")
    enqueue(url, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
