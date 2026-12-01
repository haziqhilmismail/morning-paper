#!/usr/bin/env python3
"""The rules that the feeds, the curation and the build share: the sections, the paywall checks and the spares."""
import html
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

NEWS_DAYS = 7
INTERESTS = "Interests"
ANY_AGE = 36500


def one_line(title: str) -> str:
    """Titles are text from the web: one line, no control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in title).split())[:150]


def today() -> str:
    """The day that the run started. run.sh sets PAPER_DAY, so a run past midnight keeps its day."""
    return os.environ.get("PAPER_DAY") or f"{datetime.now():%F}"


def is_today(a: dict) -> bool:
    """A stored article of a run that started today. Articles without "day" count from their fetch."""
    return (a.get("day") or f"{datetime.fromisoformat(a['saved']).astimezone():%F}") == today()


def clean_topic(name: str) -> str:
    return " ".join(re.sub(r"[^\w &'/-]", " ", name).split()).strip(" -/")[:30].strip()


def is_interests(topic: str) -> bool:
    return topic.lower() == INTERESTS.lower()


def read_lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def feed_urls(path: Path) -> list[str]:
    """The URL of each "name url" line."""
    return [ln.split()[1] for ln in read_lines(path) if len(ln.split()) > 1 and not ln.startswith("#")]


class Section(NamedTuple):
    name: str
    max_age: int = NEWS_DAYS  # days between publication and the paper
    min_words: int = 400

    @property
    def evergreen(self) -> bool:
        return self.max_age > NEWS_DAYS


class Sections(dict):
    """Lower-case name -> Section. A name that is not in the file gets the default limits."""

    @classmethod
    def load(cls, path: Path) -> "Sections":
        """sections.txt: one "max age in days, minimum words, name" line for each section."""
        found = cls()
        for line in read_lines(path):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                age, n, name = line.split(None, 2)
                found[clean_topic(name).lower()] = Section(clean_topic(name), int(age), int(n))
            except ValueError:
                print(f"sections.txt: ignored the line {line!r}", file=sys.stderr)
        return found

    def of(self, topic: str) -> Section:
        # Not in load(): essays.py takes the largest age of the file for all essays.
        default = Section(INTERESTS, ANY_AGE) if is_interests(topic) else Section(topic)
        return self.get(clean_topic(topic).lower()) or default


def words(markup: str) -> int:
    return len(re.sub(r"<[^>]+>", " ", markup).split())


# A publisher's own paywall inside a post that its platform calls free. "Paid members" alone also
# matches full posts that advertise a membership.
GATE = re.compile(r"join to keep reading|log in and continue reading", re.I)
LOCKED = re.compile(r'"isAccessibleForFree"\s*:\s*"?false', re.I)
SUBSTACK_PREVIEW = re.compile(r"Read more\s*</a>\s*</p>\s*$")


def gated(markup: str) -> bool:
    text = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(markup)))
    return bool(GATE.search(" ".join(text.split())))


def locked(page: str) -> bool:
    """The page says that it is not free (schema.org). The text can still be a long preview."""
    return bool(LOCKED.search(page))


def paid_post(content: str) -> bool:
    """content:encoded of a feed item."""
    return gated(content) or bool(SUBSTACK_PREVIEW.search(content.strip()))


def take_spare(spares: list[tuple[str, str]], topic: str) -> tuple[str, str] | None:
    """Remove and return the (URL, section) that replaces a failed pick: the same section first.
    Interests and the other sections never take from each other."""
    pool = [s for s in spares if is_interests(s[1]) == is_interests(topic)]
    if not pool:
        return None
    same = [s for s in pool if s[1].lower() == topic.lower()]
    spare = (same or pool)[0]
    spares.remove(spare)
    return spare


def load_topics(path: Path) -> dict[str, tuple[str, int, int]]:
    """url -> (topic, curation run, rank in that run). A URL picked again keeps its newest line."""
    topics = {}
    for line in read_lines(path):
        try:
            url, topic, run, rank = line.split("\t")
            topics[url] = (clean_topic(topic), int(run), int(rank))
        except ValueError:
            continue
    return topics


def topic_of(topics: dict[str, tuple[str, int, int]], url: str) -> str:
    return topics.get(url, ("", 0, 0))[0]


# data/missing.txt: the places of this run without an article, as (URL that failed, section, why).
def load_missing(data: Path) -> list[tuple[str, str, str]]:
    return [tuple(line.split("\t")) for line in read_lines(data / "missing.txt")]


def save_missing(data: Path, rows: list[tuple[str, str, str]]) -> None:
    (data / "missing.txt").write_text("".join(f"{url}\t{topic}\t{why}\n" for url, topic, why in rows))


if __name__ == "__main__":
    assert gated("<p>This post is for members. <b>Join</b>&nbsp;to keep reading.</p>")
    assert not gated("<p>Sign up for a paid membership to watch the interview.</p>")
    assert locked('{"isAccessibleForFree":false}') and not locked('{"isAccessibleForFree": true}')
    assert paid_post('<p>x</p><p><a href="https://a.com/p">Read more </a></p>') and not paid_post("<p>Read more</p><p>x</p>")
    left = [("https://a.com", "Data"), ("https://b.com", "Love")]
    assert take_spare(left, "love") == ("https://b.com", "Love") and take_spare(left, "Islam")[1] == "Data"
    assert take_spare(left, "Data") is None
    left = [("https://a.com", "Interests"), ("https://b.com", "Data")]
    assert take_spare(left, "interests")[0] == "https://a.com" and take_spare(left, "Interests") is None and len(left) == 1
    left = [("https://a.com", "Interests")]
    assert take_spare(left, "Data") is None and len(left) == 1
    assert clean_topic(" - Work (remote)") == clean_topic("Work (remote)") == "Work remote"
    assert one_line("One\nMY PROMPT:\x1b") == "One MY PROMPT:"
    assert Sections().of("X") == Section("X", 7, 400) and Sections().of("interests").evergreen
