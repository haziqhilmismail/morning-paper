#!/usr/bin/env python3
"""My Bad, Good and Great ratings, from the phone reader and the KOReader plugin. taste.py makes the scores.

The phone sends each tap to the paper-web log (reader/progress.js), and the plugin uploads
data/koreader/ratings.json. Only URLs that this server published count, and the newest tap wins.
data/ratings.json keeps the result, so a rotated log or a reset e-reader loses no rating.
"""
import fcntl
import gzip
import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from picked import key
from rules import one_line

ROOT = Path(__file__).resolve().parent
DAY = 86400
DAYS = 90  # a rating older than this has no effect
MIN_RATINGS = 5  # below this, ratings are weak hints
KEEP_ARTICLES = 180 * DAY  # an e-reader can be offline for a long time before it sends a rating
MAX_FILE = 5_000_000
# The e-reader's links, the old editions on it and cached phone pages say like and dislike.
VALUES = {"like": "good", "dislike": "bad"} | {v: v for v in ("bad", "good", "great", "none")}
RATED = ("bad", "good", "great")
AGAINST = {"bad": 1, "good": -1, "great": -2}  # what a rating counts for a limit on its writer or site
ORIGINS = ("shared", "feed", "paper")  # who chose the article: the first that had it in this order


def field(text: str) -> str:
    """Text from the web as one field of a "a | b" line."""
    return one_line(text).replace("|", "/")


def site(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def published(root: Path) -> dict[str, dict]:
    """key(url) -> title, source (writer or site), section and origin of each article on this server now."""
    found = {}

    def add(url: str, title: str, source: str, section: str, origin: str) -> None:
        try:
            host = site(url)
        except ValueError:
            return
        k = key(url)
        found[k] = {"title": field(title), "source": field(source or host)[:60], "section": field(section),
                    "origin": min(origin, found.get(k, {}).get("origin", origin), key=ORIGINS.index)}

    for feed in (root / "www" / "feeds").glob("[0-9]*.xml"):
        try:
            for item in ET.parse(feed).iter("item"):
                add(item.findtext("link", "").strip(), item.findtext("title", ""),
                    item.findtext("{http://purl.org/dc/elements/1.1/}creator", ""), "Feed", "feed")
        except (ET.ParseError, OSError):
            continue
    for name in ("shared.tsv", "archive.tsv"):
        path = root / "data" / name
        for row in path.read_text().splitlines() if path.exists() else []:
            cols = row.split("\t")
            if len(cols) > 1:
                add(cols[1], cols[-1], "", "Shared link", "shared")
    topics = {}
    path = root / "data" / "topics.tsv"
    for row in path.read_text().splitlines() if path.exists() else []:
        cols = row.split("\t")
        if len(cols) > 1:
            topics[cols[0]] = cols[1]
    for path in (*root.glob("data/articles/*.json"), *root.glob("data/rejected/*.json")):
        try:
            a = json.loads(path.read_text())
            add(a["url"], a["title"], "", topics.get(a["url"], ""), "paper")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def phone_log(root: Path):
    """(time, query) of each request in the log. Only a POST from the reader's own pages counts:
    a link, a prefetch or another site can reach /read/log too."""
    for path in root.glob("data/logs/reading*.log*"):  # Caddy compresses the logs that it rolls
        with (gzip.open if path.suffix == ".gz" else open)(path, "rt", errors="replace") as log:
            lines = log.readlines()
        for line in lines:
            try:
                entry = json.loads(line)
                req = entry["request"]
                if req["method"] != "POST" or req["headers"].get("Sec-Fetch-Site") != ["same-origin"]:
                    continue
                at, q = float(entry["ts"]), parse_qs(urlsplit(req["uri"]).query)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                continue
            yield at, q


def phone_taps(root: Path):
    """(url, value, time) of each tap in the log."""
    for ts, q in phone_log(root):
        try:
            # A clock that runs ahead must not win over every later tap.
            yield q["u"][0], q["r"][0], min(float(q["at"][0]), ts)
        except (ValueError, KeyError):
            continue


def ereader_taps(root: Path, seen: dict):
    """(url, value, time) of each tap that is not in seen, and add it there. Each upload holds every rating,
    so an old tap must not get a new time when the e-reader's clock is wrong."""
    path = root / "data" / "koreader" / "ratings.json"
    try:
        stat = path.stat()
        if stat.st_size > MAX_FILE:
            return
        upload = json.loads(path.read_text())
        skew = stat.st_mtime - float(upload["sent"])
        items = upload["ratings"].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return
    for url, tap in items:
        try:
            value, at = tap["r"], float(tap["at"])
            if seen.get(url) != [value, at]:
                seen[url] = [value, at]
                yield url, value, min(at + skew, stat.st_mtime)
        except (ValueError, KeyError, TypeError):
            continue


def merge(ratings: dict, taps, articles: dict) -> None:
    for url, value, at in taps:
        k = key(url)
        if isinstance(value, str) and value in VALUES and k in articles and at > ratings.get(k, {"at": 0})["at"]:
            ratings[k] = {"r": VALUES[value], "at": at}


def origin(article: dict) -> str:
    """Articles that were stored before the origin was, have only their section."""
    return article.get("origin") or {"Feed": "feed", "Shared link": "shared"}.get(article["section"], "paper")


def load(path: Path) -> dict:
    empty = {"articles": {}, "ratings": {}, "ereader": {}}
    if not path.exists():
        return empty
    try:
        return json.loads(path.read_text())
    except ValueError:  # the logs and the e-reader's file still have the newest taps
        path.replace(path.with_suffix(".bad"))
        print(f"{path} was broken: moved to {path.with_suffix('.bad')}", file=sys.stderr)
        return empty


def update(root: Path = ROOT) -> dict:
    """Read the published articles and the new taps into data/ratings.json. A second run changes nothing."""
    path = root / "data" / "ratings.json"
    with path.with_name(".ratings.lock").open("w") as lock:  # the bot and the morning run both write
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load(path)
        now = time.time()
        articles = {k: a for k, a in state["articles"].items() if now - a["seen"] < KEEP_ARTICLES}
        for k, a in published(root).items():
            first = min(a["origin"], origin(articles.get(k, a)), key=ORIGINS.index)
            articles[k] = {**a, "origin": first, "seen": now}
        for r in state["ratings"].values():
            r["r"] = VALUES[r["r"]]
        merge(state["ratings"], phone_taps(root), articles)
        merge(state["ratings"], ereader_taps(root, state["ereader"]), articles)
        state = {"articles": articles, "ratings": {k: r for k, r in state["ratings"].items() if k in articles},
                 # A tap on an article that is not known yet is not seen, so the next run reads it again.
                 "ereader": {u: t for u, t in state["ereader"].items() if key(u) in articles}}
        tmp = path.with_name(".ratings.json")
        with tmp.open("w") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    return state


def limits(state: dict, now: float) -> list[str]:
    """How many ratings there are, then a limit for each writer or site that got repeated Bad ratings."""
    rated = [(r["r"], state["articles"][k]["source"]) for k, r in state["ratings"].items()
             if r["r"] in RATED and now - r["at"] < DAYS * DAY]
    net, names = Counter(), {}
    for value, source in rated:
        net[source.lower()] += AGAINST[value]
        names[source.lower()] = source
    strong = len(rated) >= MIN_RATINGS
    lines = [f"{len(rated)} ratings in the last {DAYS} days: " + ("enough to use" if strong else "weak hints only")]
    for s, n in net.most_common():
        if n >= 4:
            lines.append(f"LIMIT 0 | {names[s]}")
        elif n >= 2 and strong:
            lines.append(f"LIMIT 1 | {names[s]}")
    return lines
