#!/usr/bin/env python3
"""The articles that the paper had, and the answer of the curation.

picked.py list: print the articles of the last 14 days, and evergreen ones of the last 90 days, newest
first, one "date | title | writer | URL" line each.
picked.py save [YYYY-MM-DD]: read Claude's answer on stdin. Write data/queue.txt, data/spares.txt and data/topics.tsv,
without articles that the paper had in the last 90 days, and posts and shared links
that I read (since that day) or rated. A place that only such an article had goes to data/missing.txt.
picked.py missing: print the places of data/missing.txt, for the second Claude call (curate.sh retry).
picked.py retry [YYYY-MM-DD]: read its answer on stdin. Its articles replace the picks that failed, in data/queue.txt.
The articles of today do not count in either, so a second run on the same day makes a full edition.

A pick counts from its fetch, so a pick that could not be fetched can come back.
"""
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, urlencode, urlsplit

import rules

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
TITLE_DAYS, URL_DAYS, PAPER_DAYS = 14, 90, 7
MAX_PICKS, MAX_SPARES = 12, 3  # includes Your reading
INTERESTS_PICKS, INTERESTS_SPARES = 5, 2  # in addition
TRACKING = re.compile(r"utm_|fbclid$|gclid$")
# Claude can add a list number or Markdown.
LINE = re.compile(r"""^[\s\d.)*`-]*(SPARE\b[\s\d.):*`-]*)?(https://[^\s<>()"]+)\s*(.*)$""")
# Web pages can inject text into the answer: no IP addresses, and no names without a dot, which are hosts of the
# home network. fetch.py refuses the names that resolve to a private address.
BAD_HOST = re.compile(r"^https://([^/]*@)?([0-9.]+|\[|[^/?#:.]*\.?)([:/?#]|$)", re.I)


class Stored(NamedTuple):
    saved: float
    title: str
    url: str
    in_paper: bool
    today: bool


def key(url: str) -> str:
    """One key for the variants of a URL: www, tracking parameters, fragment and last slash."""
    try:
        u = urlsplit(url)
        query = urlencode([(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACKING.match(k)])
    except ValueError:
        return url
    return f"{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/')}?{query}"


def variant(k: str) -> str:
    """The key without Substack's share parameters: a feed post and the same post as a shared link differ in them."""
    return re.sub(r"(?<=[?&])(r|s|triedRedirect)=[^&]*&?", "", k).rstrip("&")


def stored(since: float) -> list[Stored]:
    """The articles stored or rejected since then, newest first."""
    found = []
    for path in (*DATA.glob("articles/*.json"), *DATA.glob("rejected/*.json")):
        try:
            a = json.loads(path.read_text())
            saved = datetime.fromisoformat(a["saved"]).timestamp()
            if saved >= since:
                found.append(Stored(saved, rules.one_line(a["title"]), a["url"], path.parent.name == "articles", rules.is_today(a)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(found, reverse=True)


def blocked(found: list[Stored]) -> list[Stored]:
    """Those that cannot be picked: all but the articles of today. One rejected today would fail again."""
    return [a for a in found if not (a.in_paper and a.today)]


def section(text: str) -> str:
    """The section of an answer line. An Interests line must not carry its topic to the front page."""
    topic = rules.clean_topic(text)
    return rules.INTERESTS if re.match(r"(my )?interests?\b", topic, re.I) else topic


def fill(picks, spares, repeats, most: int, most_spares: int):
    picks, spares, empty = picks[:most], spares[:most_spares], []
    for url, topic, is_spare in repeats:
        if is_spare or len(picks) + len(empty) >= most:
            continue
        if spare := rules.take_spare(spares, topic):
            picks.append(spare)
        else:
            empty.append((url, topic))
    return picks, spares, empty


def parse(answer: str, seen: set[str], resolve=list) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str], list[tuple[str, str]]]:
    """(picks, spares) as (URL, section), the repeats, and the repeats that no spare replaced, as (URL, section).
    resolve gives rows their final section. Interests has its own numbers and comes last, so it never leads the paper."""
    picks, spares, repeats, used = [], [], [], set()
    for line in answer.splitlines():
        m = LINE.match(line)
        if not m or BAD_HOST.match(m[2]):
            continue
        url, topic = re.sub(r"[.,;*`]+$", "", m[2]), section(m[3])
        if key(url) in used:
            continue
        used.add(key(url))
        if seen & {key(url), variant(key(url))}:
            repeats.append((url, topic, bool(m[1])))
        else:
            (spares if m[1] else picks).append((url, topic))
    rows, chosen = (resolve(picks), resolve(spares), repeats), []
    for interests, *most in ((False, MAX_PICKS, MAX_SPARES), (True, INTERESTS_PICKS, INTERESTS_SPARES)):
        chosen.append(fill(*([r for r in part if rules.is_interests(r[1]) == interests] for part in rows), *most))
    (picks, spares, empty), (more_picks, more_spares, more_empty) = chosen
    return picks + more_picks, spares + more_spares, [url for url, _, _ in repeats], empty + more_empty


def again(picks: list[tuple[str, str]], found: list[Stored]) -> list[tuple[str, str]]:
    """An article of today keeps its stored URL, so another form of the URL does not store it twice. It also
    keeps an evergreen section: in a news section the age limit could drop it from the paper."""
    urls = {key(a.url): a.url for a in found if a.in_paper and a.today}
    sections, topics = rules.Sections.load(ROOT / "sections.txt"), rules.load_topics(DATA / "topics.tsv")
    kept = []
    for url, topic in picks:
        if key(url) in urls:
            url = urls[key(url)]
            before = rules.topic_of(topics, url)
            if sections.of(before).evergreen and not sections.of(topic).evergreen:
                topic = before
        kept.append((url, topic))
    return kept


def had(since: str = "") -> set[str]:
    """Keys of the posts and shared links that I read or rated. The curation does not get them, so it cannot leave them out."""
    try:
        import taste  # it imports this file
        return {k for r in taste.load(since)[1] if r["points"] and r["origin"] != "paper" for k in (r["key"], variant(r["key"]))}
    except Exception as e:  # the message can quote a title
        print(f"no list of read posts: {type(e).__name__}", file=sys.stderr)
        return set()


def save(answer: str, read: set[str] = frozenset()) -> bool:
    found = stored(time.time() - URL_DAYS * 86400)
    today = {key(a.url) for a in found if a.in_paper and a.today}
    picks, spares, repeats, empty = parse(answer, {key(a.url) for a in blocked(found)} | read - today, lambda rows: again(rows, found))
    for url in repeats:
        print(f"already picked: {rules.one_line(url)}", file=sys.stderr)
    run = int(time.time())
    with open(DATA / "topics.tsv", "a") as f:
        f.writelines(f"{url}\t{topic}\t{run}\t{n}\n" for n, (url, topic) in enumerate(picks + spares, 1))
    with open(DATA / "queue.txt", "a") as f:
        f.writelines(f"{url}\n" for url, _ in picks)
    (DATA / "spares.txt").write_text("".join(f"{url}\n" for url, _ in spares))
    rules.save_missing(DATA, [(url, topic, "repeat") for url, topic in empty])
    return bool(picks)


def show_missing() -> None:
    """The input of the second Claude call. It has no text that the first call did not have or give."""
    missing, topics = rules.load_missing(DATA), rules.load_topics(DATA / "topics.tsv")
    sections = rules.Sections.load(ROOT / "sections.txt")
    print("EMPTY (section | articles | maximum age in days | minimum words):")
    for topic, n in Counter(topic for _, topic, _ in missing).items():
        s = sections.of(topic)
        print(f"{topic} | {n} | {s.max_age} | {s.min_words}")
    print("\nFAILED (section | why | URL):")
    for url, topic, why in missing:
        if why != "repeat":  # it can be a post that I read, and what I read stays out of the web step
            print(f"{topic} | {why} | {rules.one_line(url)}")
    print("\nIN THE PAPER (section | title | site):")
    for a in stored(time.time() - PAPER_DAYS * 86400):
        if a.in_paper:
            print(f"{rules.topic_of(topics, a.url)} | {a.title} | {urlsplit(a.url).netloc}")


def site(url: str) -> str:
    return key(url).split("/")[0].split("?")[0]


def retry(answer: str, read: set[str] = frozenset()) -> None:
    """Put the articles of the answer in the queue in place of the picks that failed. A pick without one stays, so the
    build fetches it again and then takes a spare, as without a second call."""
    missing, topics = rules.load_missing(DATA), rules.load_topics(DATA / "topics.tsv")
    queue, spares = rules.read_lines(DATA / "queue.txt"), rules.read_lines(DATA / "spares.txt")
    found = stored(time.time() - URL_DAYS * 86400)
    seen = {key(u) for u in (*(a.url for a in found), *queue, *spares, *(u for u, _, _ in missing))} | read
    avoid = {site(url) for url, _, why in missing if why == "blocked"}
    answers = [a for a in parse(answer, seen)[0] if site(a[0]) not in avoid]
    run = max((r for _, r, _ in topics.values()), default=0)
    rows = []
    for failed, topic, _ in missing:
        pick = next((p for p in answers if p[1].lower() == topic.lower()), None)
        if not pick:
            continue
        answers.remove(pick)
        # The run of the first call, or this article would lead the paper, and the rank of the pick it replaces.
        _, failed_run, rank = topics.get(failed, ("", 0, 0))
        rows.append((pick[0], topic, run, rank if failed_run == run else MAX_PICKS + INTERESTS_PICKS))
        queue = [u for u in queue if u != failed] + [pick[0]]
    with open(DATA / "topics.tsv", "a") as f:
        f.writelines("\t".join(map(str, row)) + "\n" for row in rows)
    (DATA / "queue.txt").write_text("".join(f"{u}\n" for u in queue))
    print(f"retry: {len(rows)} of {len(missing)} places", file=sys.stderr)


def main() -> int:
    if sys.argv[1] == "save":
        return 0 if save(sys.stdin.read(), had(*sys.argv[2:])) else 1
    if sys.argv[1] == "missing":
        return show_missing() or 0
    if sys.argv[1] == "retry":
        return retry(sys.stdin.read(), had(*sys.argv[2:])) or 0
    sections, topics = rules.Sections.load(ROOT / "sections.txt"), rules.load_topics(DATA / "topics.tsv")
    try:
        writers = json.loads((DATA / "writers.json").read_text())
    except (OSError, ValueError):
        writers = {}
    recent = time.time() - TITLE_DAYS * 86400
    for a in blocked(stored(time.time() - URL_DAYS * 86400)):
        if a.saved >= recent or sections.of(rules.topic_of(topics, a.url)).evergreen:
            print(f"{datetime.fromtimestamp(a.saved):%F} | {a.title} | {writers.get(key(a.url), '')} | {a.url}")
    return 0


if __name__ == "__main__":
    assert key("https://www.A.com/x/?utm_source=b&id=1#c") == key("https://a.com/x?id=1")
    assert key("https://a.com/x?1") != key("https://a.com/x?2")
    assert parse("x\n1. https://a.com/1 Love\nhttps://10.0.0.1/ Data\n**SPARE:** 2. https://b.com/2. - Your reading\nhttps://a.com/1/ X", set()) == (
        [("https://a.com/1", "Love")], [("https://b.com/2", "Your reading")], [], [])
    assert parse("https://a.com/1 Love\nSPARE https://b.com Data\nSPARE https://c.com Love", {"a.com/1?"}) == (
        [("https://c.com", "Love")], [("https://b.com", "Data")], ["https://a.com/1"], [])
    for host in ("tower", "tower.", "tower:8080", "u:p@tower", "localhost", "10.0.0.1", "[::1]", "tower?a.com", "tower#a.com"):
        assert BAD_HOST.match(f"https://{host}/x"), host
    for host in ("a.com", "a.com:8443", "www.a.com.", "u@a.com"):
        assert not BAD_HOST.match(f"https://{host}/x"), host
    sys.exit(main())
