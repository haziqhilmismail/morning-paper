#!/usr/bin/env python3
"""Taste scores: how much I liked each article, from how much of it I read and my rating.

rows() is the interface for a recommender, one row for each article with a rating or with reading that could be
measured. It is computed from the logs, KOReader's statistics and the ratings, so the same input gives the same rows.
Who chose the article (origin) does not change the points.

taste.py [YYYY-MM-DD]: print the MY TASTE block for curate.sh. Reading before that day does not count.
taste.py rows: print the rows as JSON lines. taste.py origins: how much I read and rate of what each origin chose.
"""
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import hidden
import ratings
import reading

ROOT = Path(__file__).resolve().parent
QUARTER, MOST = 0.2, hidden.NEARLY  # the part read that counts as about a quarter, and as most of it
READ_POINTS = ((MOST, 3), (QUARTER, 1))  # the first that fits, and 0 below
RATING_POINTS = {"bad": -3, "good": 2, "great": 4}
AGAINST = {"bad": 1, "good": -1, "great": -2}  # what a rating counts for a limit on its writer or site
HALF_LIFE = 30  # days
DAYS = 90  # older reading and ratings have no effect on the paper
MIN_RATINGS = 5  # below this, ratings are weak hints
LIMIT, MAX_PER_SOURCE = 30, 5


def variant(k: str) -> str:
    """The key without Substack's share parameters: a feed post and the same post as a shared link differ in them."""
    return re.sub(r"(?<=[?&])(r|s|triedRedirect)=[^&]*&?", "", k).rstrip("&")


def points(part: float | None, rating: str | None) -> int:
    """part is None when nothing is known about the reading."""
    read = next((p for least, p in READ_POINTS if (part or 0) >= least), 0)
    return RATING_POINTS["bad"] if rating == "bad" else read + RATING_POINTS.get(rating, 0)


def parts_read(root: Path, articles: dict, since: float) -> dict[str, tuple[float, float]]:
    """key(url) -> part read, last time. An article that cannot be told apart is not there."""
    found = {}

    def add(k: str, part: float, at: float) -> None:
        before = found.get(k, (0, 0))
        found[k] = max(before[0], min(part, 1)), max(before[1], at)

    keys = {}
    for k, a in articles.items():
        if ratings.origin(a) != "paper":
            keys.setdefault(reading.norm(a["title"]), []).append(k)
    for title, (part, at) in hidden.attempt("posts", reading.posts, root, since).items():
        if len(set(map(variant, keys.get(title, [])))) == 1:
            add(min(keys[title]), part, at)
    stored = hidden.readable(hidden.attempt("stored articles", hidden.stored_articles, root))
    key = lambda title: ratings.key(stored[title]["url"])
    for title, (percent, seconds, at) in hidden.attempt("phone reading", hidden.phone_visits, root, stored, since).items():
        add(key(title), min(percent / 100, seconds / stored[title]["need"]), at)
    for title, (part, at) in hidden.attempt("Kindle reading", hidden.kindle_read, root, stored, since).items():
        add(key(title), part, at)
    return found


def rows(root: Path, state: dict, now: float, since: float = 0) -> list[dict]:
    """Best first. state is the result of ratings.update(). part and rating are None when they are unknown."""
    articles = state["articles"]
    same = {}
    for k in articles:
        same.setdefault(variant(k), []).append(k)
    parts = parts_read(root, articles, since)
    found = []
    for keys in same.values():
        read = [parts[k] for k in keys if k in parts]
        rated = max(((r["at"], r["r"]) for k in keys if (r := state["ratings"].get(k))), default=(0, "none"))
        rating = rated[1] if rated[1] in ratings.RATED else None
        if not read and not rating:
            continue
        k = min(keys, key=lambda k: (ratings.ORIGINS.index(ratings.origin(articles[k])), k))
        a, part = articles[k], max((p for p, _ in read), default=None)
        # Reading that earns no points, or that Bad cancels, must not make an old rating new.
        when = [t for p, t in read if points(p, None) and rating != "bad"] + [rated[0]] * bool(rating)
        at = max(when or [t for _, t in read])
        n = points(part, rating)
        found.append({"key": k, "title": a["title"], "source": a["source"], "section": a["section"], "origin": ratings.origin(a),
                      "part": part if part is None else int(part * 100 + 1e-9) / 100, "rating": rating, "points": n,
                      "score": round(n * 0.5 ** (max(0, now - at) / ratings.DAY / HALF_LIFE), 3),
                      "date": f"{datetime.fromtimestamp(at).astimezone():%F}", "at": at, "rated_at": rated[0] if rating else None})
    return sorted(found, key=lambda r: (-r["score"], r["key"]))


def how(row: dict) -> str:
    read = "" if row["part"] is None else "read most" if row["part"] >= MOST else "read part" if row["part"] >= QUARTER else "opened"
    return ", ".join(filter(None, [read, f"rated {row['rating'].title()}" if row["rating"] else ""]))


def limits(scores: list[dict], now: float) -> list[str]:
    """How many ratings there are, then a limit for each writer or site that got repeated Bad ratings."""
    rated = [r for r in scores if r["rating"] and now - r["rated_at"] < DAYS * ratings.DAY]
    net, names = Counter(), {}
    for r in rated:
        net[r["source"].lower()] += AGAINST[r["rating"]]
        names[r["source"].lower()] = r["source"]
    strong = len(rated) >= MIN_RATINGS
    lines = [f"{len(rated)} ratings in the last {DAYS} days: " + ("enough to use" if strong else "weak hints only")]
    for s, n in net.most_common():
        if n >= 4:
            lines.append(f"LIMIT 0 | {names[s]}")
        elif n >= 2 and strong:
            lines.append(f"LIMIT 1 | {names[s]}")
    return lines


def block(scores: list[dict], now: float) -> str:
    """The limits and the scores for curate.sh. The titles are text from the web, as one field of a line."""
    scores = [r for r in scores if r["points"] and now - r["at"] < DAYS * ratings.DAY]
    if not scores:
        return ""
    lines = limits(scores, now)
    liked = [r for r in scores if r["points"] > 0]
    for some in (liked, [r for r in reversed(scores) if r["points"] < 0]):
        per_source = Counter()
        for r in some:
            s = r["source"].lower()
            if per_source.total() < LIMIT and per_source[s] < MAX_PER_SOURCE:
                per_source[s] += 1
                lines.append(f"{r['score']:+.1f} | {r['title']} | {r['source']} | {r['section']} | {how(r)} | "
                             f"{int(max(0, now - r['at']) / ratings.DAY)} days ago")
    return "\n".join(lines)


def origins(state: dict, scores: list[dict]) -> str:
    """Does the paper choose as well as I do? The number of articles counts what was offered and is still known."""
    all_, read, rated = (Counter(o) for o in (
        map(ratings.origin, state["articles"].values()),
        (r["origin"] for r in scores if (r["part"] or 0) >= QUARTER), (r["origin"] for r in scores if r["rating"])))
    return "\n".join(f"{o}: {all_[o]} articles, {read[o]} read, {rated[o]} rated" for o in ratings.ORIGINS)


def main(*args: str) -> None:
    """rows and origins have all reading: the day is only for the paper."""
    now, state = time.time(), ratings.update(ROOT)
    hidden.attempt("new page maps", reading.map_editions, ROOT / "data", ROOT / "www")
    command = args[0] if args else ""
    scores = rows(ROOT, state, now, datetime.fromisoformat(command).timestamp() if command[:1].isdigit() else 0)
    if command == "rows":
        for r in scores:
            print(json.dumps(r))
    else:
        print(origins(state, scores) if command == "origins" else block(scores, now))


if __name__ == "__main__":
    main(*sys.argv[1:])
