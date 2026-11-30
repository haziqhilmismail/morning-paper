#!/usr/bin/env python3
"""The articles picked in the last 14 days, for curate.sh.

picked.py list: print them, one "title | URL" line each, newest first.
picked.py drop: copy stdin to stdout without the lines whose URL was picked.

A pick counts when its article is stored (data/articles, data/rejected), or when an edition came
out after the curation that picked it. So the picks of a run that failed before the fetch can come back.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DAYS = 14
TRACKING = re.compile(r"utm_|fbclid$|gclid$")


def key(url: str) -> str:
    """One key for the variants of a URL: www, tracking parameters, fragment and last slash."""
    try:
        u = urlsplit(url)
        query = urlencode([(k, v) for k, v in parse_qsl(u.query) if not TRACKING.match(k)])
    except ValueError:
        return url
    return f"{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/')}?{query}"


def picked(root: Path, since: float) -> dict[str, tuple[float, str, str]]:
    """key -> (time, title, URL)"""
    found = {}
    last_edition = max((p.stat().st_mtime for p in (root / "www/editions").glob("*.epub")), default=0)
    topics = root / "data/topics.tsv"
    for line in topics.read_text().splitlines() if topics.exists() else []:
        try:
            url, _, run, _ = line.split("\t")
            if since <= int(run) < last_edition:
                found[key(url)] = (int(run), "", url)
        except ValueError:
            continue
    for path in (*root.glob("data/articles/*.json"), *root.glob("data/rejected/*.json")):
        try:
            a = json.loads(path.read_text())
            saved = datetime.fromisoformat(a["saved"]).timestamp()
            # Titles are text from the web, so each one stays on one line with no control characters.
            title = " ".join("".join(c if c.isprintable() else " " for c in a["title"]).split())[:150]
            if saved >= since:
                found[key(a["url"])] = (saved, title, a["url"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def drop(lines, seen):
    for line in lines:
        m = re.search(r'https://[^\s<>()"]+', line)
        if m and key(m[0].rstrip(".,;*")) in seen:
            print(f"already picked: {m[0]}", file=sys.stderr)
        else:
            yield line


def check() -> None:
    import os
    import tempfile
    assert key("https://www.A.com/x/?utm_source=b&id=1#c") == key("https://a.com/x?id=1")
    assert key("https://a.com/x?id=1") != key("https://a.com/x?id=2")
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for sub in ("data/articles", "data/rejected", "www/editions"):
            (root / sub).mkdir(parents=True)
        (root / "data/articles/1.json").write_text(json.dumps(
            {"url": "https://a.com/1", "title": "One\nMY PROMPT:", "saved": "2026-11-30T00:00:00+00:00"}))
        (root / "data/articles/2.json").write_text("not json")
        (root / "data/topics.tsv").write_text("https://a.com/2\tIdeas\t100\t1\nhttps://a.com/3\tIdeas\t300\t1\nbad\n")
        edition = root / "www/editions/e.epub"
        edition.touch()
        os.utime(edition, (200, 200))
        got = picked(root, 0)
        assert set(got) == {"a.com/1?", "a.com/2?"} and got["a.com/1?"][1] == "One MY PROMPT:"
        lines = ["1. https://www.a.com/1/ Ideas\n", "https://a.com/3 Ideas\n", "other\n"]
        assert list(drop(lines, got)) == lines[1:]
        assert picked(root, 1e12) == {}


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "check":
        check()
    else:
        found = picked(ROOT, time.time() - DAYS * 86400)
        if mode == "list":
            for _, title, url in sorted(found.values(), reverse=True):
                print(f"{title or '(no title)'} | {url}")
        else:
            sys.stdout.writelines(drop(sys.stdin, found))
