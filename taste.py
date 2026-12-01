#!/usr/bin/env python3
"""Taste scores: how much I liked each article, from how much of it I read and my rating.

rows() is the interface for a recommender, one row for each article with a rating or with reading that could be
measured. It is computed from the logs, KOReader's statistics and the ratings, so the same input gives the same rows.
Who chose the article (origin) does not change the points.

taste.py [YYYY-MM-DD]: print the MY TASTE block for curate.sh. Reading before that day does not count. The curation
opens web pages, so the block has no title and nothing that I did: only general subjects (subjects.py) and the limits.
taste.py rows: print the rows as JSON lines. taste.py origins: how much I read and rate of what each origin chose.
"""
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime
from math import inf
from pathlib import Path

import hidden
import ratings
import reading

ROOT = Path(__file__).resolve().parent
QUARTER, MOST = reading.QUARTER, hidden.NEARLY  # the part read that counts as about a quarter, and as most of it
READ_POINTS = ((MOST, 3), (QUARTER, 1))  # the first that fits, and 0 below
RATING_POINTS = {"bad": -3, "good": 2, "great": 4}
ASSUMED = READ_POINTS[0][1]  # for Good and Great when the reading could not be measured
AGAINST = {"bad": 1, "good": -1, "great": -2}  # what a rating counts for a limit on its writer or site
HALF_LIFE = 30  # days
DAYS = 90  # older reading and ratings have no effect on the paper
MIN_RATINGS = 5  # below this, ratings are weak hints
LIMIT, MAX_PER_SOURCE = 30, 5


def variant(k: str) -> str:
    """The key without Substack's share parameters: a feed post and the same post as a shared link differ in them."""
    return re.sub(r"(?<=[?&])(r|s|triedRedirect)=[^&]*&?", "", k).rstrip("&")


def points(part: float | None, rating: str | None, assumed: bool) -> tuple[int, int]:
    """For the reading and for the rating. part is None when nothing is known about the reading: then Good and Great
    count as mostly read, in the points of the rating because only the rating has a date. assumed is False when a
    source of reading failed: then the reading can be known and small."""
    rated = RATING_POINTS.get(rating, 0)
    if part is None:
        return 0, rated + ASSUMED * assumed
    return 0 if rating == "bad" else next((p for least, p in READ_POINTS if part >= least), 0), rated


def score(row: dict, now: float, days: float = inf) -> float:
    """Each part of the points fades from its own date, and counts for that many days."""
    parts = zip(points(row["part"], row["rating"], row["assumed"]), (row["read_at"], row["rated_at"]))
    return round(sum(n * 0.5 ** (max(0, now - at) / ratings.DAY / HALF_LIFE) for n, at in parts if n and now - at < days * ratings.DAY), 3)


def parts_read(root: Path, articles: dict, since: float) -> tuple[dict[str, list[tuple[float, float]]], bool]:
    """key(url) -> part read and reading.read_date, for each place where I read it, and True when no source failed. An article that cannot be told apart is not there."""
    found, ok = {}, True

    def get(what: str, f, *args):
        nonlocal ok
        result = hidden.attempt(what, f, *args, failed=None)
        ok = ok and result is not None
        return result or {}

    def add(k: str, part: float, at: float) -> None:
        found.setdefault(k, []).append((min(part, 1), at))

    get("new page maps", lambda: reading.map_editions(root / "data", root / "www") or True)
    keys = {}
    for k, a in articles.items():
        if ratings.origin(a) != "paper":
            keys.setdefault(reading.norm(a["title"]), []).append(k)
    for title, (part, at) in get("posts", reading.posts, root, since).items():
        if len(set(map(variant, keys.get(title, [])))) == 1:
            add(min(keys[title]), part, at)
    stored = get("stored articles", hidden.stored_articles, root)
    ok = ok and len(stored) == len(list(root.glob("data/articles/*.json")))  # one broken file hides the titles of all
    stored = hidden.readable(stored)
    key = lambda title: ratings.key(stored[title]["url"])
    for title, (percent, seconds, at) in get("phone reading", hidden.phone_visits, root, stored, since).items():
        add(key(title), min(percent / 100, seconds / stored[title]["need"]), at)
    for title, (part, at) in get("Kindle reading", hidden.kindle_read, root, stored, since).items():
        add(key(title), part, at)
    return found, ok


def rows(root: Path, state: dict, now: float, since: float = 0) -> list[dict]:
    """Best first. state is the result of ratings.update(). part and rating are None when they are unknown."""
    articles = state["articles"]
    same = {}
    for k in articles:
        same.setdefault(variant(k), []).append(k)
    parts, ok = parts_read(root, articles, since)
    found = []
    for keys in same.values():
        read = [x for k in keys for x in parts.get(k, [])]
        rated = max(((r["at"], r["r"]) for k in keys if (r := state["ratings"].get(k))), default=(0, "none"))
        rating = rated[1] if rated[1] in ratings.RATED else None
        if not read and not rating:
            continue
        k = min(keys, key=lambda k: (ratings.ORIGINS.index(ratings.origin(articles[k])), k))
        a, part = articles[k], max((p for p, _ in read), default=None)
        part = part if part is None else int(part * 100 + 1e-9) / 100
        # A later short look must not make earlier reading new.
        read_at = max([t for p, t in read if p >= QUARTER] or [t for _, t in read], default=None)
        rated_at = rated[0] if rating else None
        assumed = ok and part is None and rating in ("good", "great")
        n = points(part, rating, assumed)
        at = max((t for p, t in zip(n, (read_at, rated_at)) if p), default=read_at)
        row = {"key": k, "title": a["title"], "source": a["source"], "section": a["section"], "origin": ratings.origin(a),
               "part": part, "rating": rating, "points": sum(n),
               "date": f"{datetime.fromtimestamp(at).astimezone():%F}", "at": at, "read_at": read_at, "rated_at": rated_at,
               "assumed": assumed}
        found.append(row | {"score": score(row, now)})
    return sorted(found, key=lambda r: (-r["score"], r["key"]))


def how(row: dict) -> str:
    if row["assumed"]:
        return f"rated {row['rating'].title()}, reading unknown and counted as read"
    read = "" if row["part"] is None else "read most" if row["part"] >= MOST else "read part" if row["part"] >= QUARTER else "opened"
    return ", ".join(filter(None, [read, f"rated {row['rating'].title()}" if row["rating"] else ""]))


def limits(scores: list[dict], now: float, public: set[str]) -> tuple[bool, list[str]]:
    """Are the ratings enough to use, and a limit for each writer or site that got repeated Bad ratings. A name that
    only my shared links have stays out of the curation."""
    rated = [r for r in scores if r["rating"] and now - r["rated_at"] < DAYS * ratings.DAY]
    net, names = Counter(), {}
    for r in rated:
        net[r["source"].lower()] += AGAINST[r["rating"]]
        names[r["source"].lower()] = r["source"]
    strong, lines = len(rated) >= MIN_RATINGS, []
    for s, n in net.most_common():
        if s not in public:
            continue
        if n >= 4:
            lines.append(f"LIMIT 0 | {names[s]}")
        elif n >= 2 and strong:
            lines.append(f"LIMIT 1 | {names[s]}")
    return strong, lines


def public_names(state: dict) -> set[str]:
    return {a["source"].lower() for a in state["articles"].values() if ratings.public(a)}


def strongest(scores: list[dict], now: float) -> list[tuple[float, str, str]]:
    """(score, title, what I did) of the rows that count for the paper: the most liked, then the most disliked."""
    import subjects  # not for rows() and the limits: they must work without it
    recent = [(n, r) for r in scores if (n := score(r, now, DAYS)) and subjects.safe(r["title"])]
    recent.sort(key=lambda x: -x[0])
    found = []
    for some in ([x for x in recent if x[0] > 0], [x for x in reversed(recent) if x[0] < 0]):
        per_source = Counter()
        for n, r in some:
            s = r["source"].lower()
            if per_source.total() < LIMIT and per_source[s] < MAX_PER_SOURCE:
                per_source[s] += 1
                found.append((n, r["title"], how(r)))
    return found


def block(scores: list[dict], now: float, public: set[str]) -> str:
    """The text for the curation. Without subjects the limits still count."""
    strong, lines = limits(scores, now, public)
    try:
        import subjects
        liked, less = subjects.find(strongest(scores, now), not strong)
    except Exception as e:  # the message of an exception can quote a title
        print(f"no taste subjects: {type(e).__name__}", file=sys.stderr)
        liked = less = []
    return "\n".join(["VARIETY"] * strong + lines + [f"MORE | {x}" for x in liked] + [f"LESS | {x}" for x in less])


def origins(state: dict, scores: list[dict]) -> str:
    """Does the paper choose as well as I do? The number of articles counts what was offered and is still known."""
    all_, read, rated = (Counter(o) for o in (
        map(ratings.origin, state["articles"].values()),
        (r["origin"] for r in scores if (r["part"] or 0) >= QUARTER), (r["origin"] for r in scores if r["rating"])))
    return "\n".join(f"{o}: {all_[o]} articles, {read[o]} read, {rated[o]} rated" for o in ratings.ORIGINS)


def load(since: str = "") -> tuple[dict, list[dict]]:
    state = ratings.update(ROOT)
    return state, rows(ROOT, state, time.time(), datetime.fromisoformat(since).timestamp() if since else 0)


def main(*args: str) -> None:
    """rows and origins have all reading: the day is only for the paper."""
    command = args[0] if args else ""
    state, scores = load(command if command[:1].isdigit() else "")
    if command == "rows":
        for r in scores:
            print(json.dumps(r))
    else:
        print(origins(state, scores) if command == "origins" else block(scores, time.time(), public_names(state)))


if __name__ == "__main__":
    main(*sys.argv[1:])
