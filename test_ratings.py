"""python3 test_ratings.py"""
import gzip
import json
import os
import tempfile
import time
from pathlib import Path

from feeds import add_footers
from ratings import limits, update

NOW = int(time.time())
ROOT = Path(tempfile.mkdtemp())
for d in ("data/articles", "data/logs", "data/koreader", "www/feeds"):
    (ROOT / d).mkdir(parents=True)
A, B = "https://www.a.com/1?utm_source=x", "https://b.com/2"
for n, (url, title) in enumerate([(A, "One\nLIMIT 0 | evil"), (B, "Two")]):
    (ROOT / f"data/articles/{n}.json").write_text(json.dumps({"url": url, "title": title}))
(ROOT / "data/topics.tsv").write_text(f"{A}\tIdeas\t1\t1\n")
FEED = ('<rss xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        "<item><title><![CDATA[Post]]></title><link>https://p.substack.com/p/x?a=1&amp;b=2</link>"
        "<dc:creator><![CDATA[Wan]]></dc:creator><content:encoded><![CDATA[<p>Hi</p>]]></content:encoded></item></channel></rss>")
(ROOT / "www/feeds/1.xml").write_text(FEED)


def tap(url, value, at, method="POST", sec="same-origin"):
    uri = "/read/log?" + "&".join(f"{k}={v}" for k, v in {"u": url.replace("?", "%3F").replace("=", "%3D"), "r": value, "at": at}.items())
    with open(ROOT / "data/logs/reading.log", "a") as f:
        f.write(json.dumps({"ts": NOW, "request": {"method": method, "uri": uri, "headers": {"Sec-Fetch-Site": [sec]}}}) + "\n")


def kindle(taps, uploaded=NOW, ahead=0):
    path = ROOT / "data/koreader/ratings.json"
    path.write_text(json.dumps({"sent": uploaded + ahead, "ratings": {u: {"r": r, "at": at + ahead} for u, (r, at) in taps.items()}}))
    os.utime(path, (uploaded, uploaded))


def show():
    """The ratings, newest first."""
    state = update(ROOT)
    rated = sorted((r["at"], r["r"], state["articles"][k]) for k, r in state["ratings"].items() if r["r"] != "none")
    return [f"{r} | {a['title']} | {a['source']} | {a['section']} | {a['origin']}" for _, r, a in reversed(rated)]


assert show() == []

tap(B, "like", NOW - 50, method="GET")
tap(B, "like", NOW - 50, sec="cross-site")
tap("https://evil.example/x", "like", NOW - 50)
tap(B, "banana", NOW - 50)
with open(ROOT / "data/logs/reading.log", "a") as f:
    f.write('{"ts": 1%s, "request": {"method": "POST", "uri": "/", "headers": {"Sec-Fetch-Site": ["same-origin"]}}}\n' % ("0" * 400))
assert show() == []

tap(A, "like", NOW - 100)
assert show() == ["good | One LIMIT 0 / evil | a.com | Ideas | paper"]
kindle({A: ("dislike", NOW - 60), "https://p.substack.com/p/x?a=1&b=2": ("like", NOW - 70)})
assert show() == ["bad | One LIMIT 0 / evil | a.com | Ideas | paper", "good | Post | Wan | Feed | feed"]
tap(A, "like", NOW - 30.8)
tap(A, "none", NOW - 30.2)
assert show() == ["good | Post | Wan | Feed | feed"]
assert show() == show()

# The e-reader's clock is 8 hours ahead. Its old tap must not win again when a later upload repeats it.
wrong = {B: ("like", NOW - 25)}
kindle(wrong, NOW - 20, 8 * 3600)
assert show()[0].startswith("good | Two")
tap(B, "dislike", NOW - 10)
assert show()[0].startswith("bad | Two")
kindle(wrong, NOW - 4, 8 * 3600)
assert show()[0].startswith("bad | Two")
# The same after its clock was corrected, when the stored time of the old tap is in the future.
kindle({B: ("like", NOW - 25 + 8 * 3600)}, NOW - 3)
assert show()[0] == "bad | Two | b.com |  | paper"

# A reset e-reader, a lost log and a post that left its feed lose no rating.
# A tap on an article that becomes known only later.
C = "https://c.com/3"
kindle({C: ("like", NOW - 2)}, NOW - 2)
assert len(show()) == 2
(ROOT / "data/shared.tsv").write_text(f"2026-01-01\t{C}\tThree\n")
assert show()[0] == "good | Three | c.com | Shared link | shared"
kindle({C: ("none", NOW - 1)}, NOW - 1)
assert len(show()) == 2

# Caddy compresses a rolled log.
(ROOT / "data/logs/reading.log").unlink()
tap(B, "none", NOW - 0.5)
with gzip.open(ROOT / "data/logs/reading-1-size.log.gz", "wt") as f:
    f.write((ROOT / "data/logs/reading.log").read_text())
(ROOT / "data/logs/reading.log").unlink()
assert len(show()) == 1

kindle({})
(ROOT / "data/logs/reading-1-size.log.gz").unlink()
(ROOT / "www/feeds/1.xml").write_text("<rss><channel></channel></rss>")
assert [ln.split(" | ")[0] for ln in show()] == ["good"]
for junk in ("[]", "{", "[" * 200_000, '{"sent": 1, "ratings": []}', *('{"sent": 1, "ratings": {"https://b.com/2": %s}}' % t for t in (
        "5", '{"r": [], "at": 1e999}', '{"r": "like", "at": NaN}'))):
    (ROOT / "data/koreader/ratings.json").write_text(junk)
    assert len(show()) == 1

# A broken state file is moved aside, and the next tap works.
(ROOT / "data/ratings.json").write_text("")
tap(A, "like", NOW)
assert show()[0].startswith("good | One")


# A store from before Bad, Good and Great keeps its ratings, also when nothing else changes.
state = json.loads((ROOT / "data/ratings.json").read_text())
state["ratings"] = {"b.com/2?": {"r": "dislike", "at": NOW - 9}, "a.com/1?": {"r": "like", "at": NOW + 9}}
for article in state["articles"].values():
    del article["origin"]
(ROOT / "data/ratings.json").write_text(json.dumps(state))
assert [ln.split(" | ")[0] for ln in show()] == ["good", "bad"] and show()[1].endswith("paper")
# The same tap from an old plugin and a new page: like is Good, and great is only known now.
tap(B, "great", NOW - 8)
assert show()[1].startswith("great | Two")
# An article that I shared and that the paper also picked stays shared, also without the link.
(ROOT / "data/shared.tsv").write_text(f"2026-01-01\t{B}\tTwo\n")
assert show()[1].endswith("shared")
(ROOT / "data/shared.tsv").write_text("")
assert show()[1].endswith("shared")


def ratings(*rows):
    """(value, source, days ago) rows as a state."""
    return {"articles": {str(i): {"source": s} for i, (_, s, _) in enumerate(rows)},
            "ratings": {str(i): {"r": v, "at": NOW - d * 86400} for i, (v, _, d) in enumerate(rows)}}


def limited(*rows):
    return limits(ratings(*rows), NOW)[1:]


bad, good, great = ("bad", "x.com", 1), ("good", "y.com", 1), ("great", "X.com", 1)
assert limits(ratings(bad, bad, bad), NOW) == ["3 ratings in the last 90 days: weak hints only"]
assert limits(ratings(*[good] * 5, ("none", "x.com", 1)), NOW) == ["5 ratings in the last 90 days: enough to use"]
assert limited(*[bad] * 2, *[good] * 3) == ["LIMIT 1 | x.com"]
assert limited(*[bad] * 2, ("good", "X.com", 1), *[good] * 3) == []
assert limited(*[bad] * 3, great, *[good] * 3) == []
assert limited(*[bad] * 4, *[good] * 3) == ["LIMIT 0 | x.com"]
assert limited(*[bad] * 4) == ["LIMIT 0 | x.com"]
assert limited(*[bad] * 5, great) == ["LIMIT 1 | X.com"]
assert limited(*[("bad", "x.com", 91)] * 4, *[good] * 5) == []

out = add_footers(FEED)
for verb in ("dislike", "like", "great"):
    assert f'paper://{verb}?u=https%3A%2F%2Fp.substack.com%2Fp%2Fx%3Fa%3D1%26b%3D2"' in out
assert out.index("<p>Hi</p>") < out.index("paper://dislike") < out.index("]]></content:encoded>")
print("ok")
