#!/usr/bin/env python3
"""The articles stored in the last 14 days, for curate.sh.

picked.py list: print them, one "title | URL" line each, newest first.
picked.py drop: copy stdin to stdout without the lines whose URL is stored.

A pick counts from its fetch, so a pick that could not be fetched can come back.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

DATA = Path(__file__).resolve().parent / "data"
DAYS = 14
TRACKING = re.compile(r"utm_|fbclid$|gclid$")


def key(url: str) -> str:
    """One key for the variants of a URL: www, tracking parameters, fragment and last slash."""
    try:
        u = urlsplit(url)
        query = urlencode([(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACKING.match(k)])
    except ValueError:
        return url
    return f"{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/')}?{query}"


def one_line(title: str) -> str:
    """Titles are text from the web: one line, no control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in title).split())[:150]


def stored(since: float) -> list[tuple[float, str, str]]:
    """(time, title, URL) of each article stored since then, newest first."""
    found = []
    for path in (*DATA.glob("articles/*.json"), *DATA.glob("rejected/*.json")):
        try:
            a = json.loads(path.read_text())
            saved = datetime.fromisoformat(a["saved"]).timestamp()
            if saved >= since:
                found.append((saved, one_line(a["title"]), a["url"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(found, reverse=True)


def is_repeat(line: str, seen: set[str]) -> bool:
    m = re.search(r'https://[^\s<>()"]+', line)
    return bool(m) and key(m[0].rstrip(".,;*")) in seen


if __name__ == "__main__":
    assert key("https://www.A.com/x/?utm_source=b&id=1#c") == key("https://a.com/x?id=1")
    assert key("https://a.com/x?1") != key("https://a.com/x?2")
    assert is_repeat("1. https://www.a.com/1/ Ideas", {"a.com/1?"}) and not is_repeat("https://a.com/3 Ideas", {"a.com/1?"})
    assert one_line("One\nMY PROMPT:\x1b") == "One MY PROMPT:"
    found = stored(time.time() - DAYS * 86400)
    if sys.argv[1] == "list":
        for _, title, url in found:
            print(f"{title} | {url}")
    else:
        seen = {key(url) for _, _, url in found}
        for line in sys.stdin:
            if is_repeat(line, seen):
                print(f"already picked: {line.strip()}", file=sys.stderr)
            else:
                print(line, end="")
