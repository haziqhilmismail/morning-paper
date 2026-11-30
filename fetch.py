"""Fetch the picks for frontpage.py: each pick that fails is replaced by a spare in the same build."""
import json
import time
from datetime import date, datetime, timedelta
from functools import partial

import comments
import rules

PAUSE, RETRY_PAUSE = 5, 30  # seconds. Substack answers 429 to a burst from one address.
# trafilatura.extract includes reader comments by default, and takes the newest ones on malaysiakini.com as article text.
NO_COMMENTS = {"include_comments": False, "prune_xpath": '//*[contains(@class, "latest-comment__")]'}


def problem(a: dict, section: rules.Section) -> str:
    """Why the article cannot go in the paper, or "" when it can."""
    n = rules.words(a["html"])
    if n < section.min_words:
        return f"short ({n} words)"
    if rules.gated(a["html"]):
        return "paywall text"
    if a["published"][:10] < (date.today() - timedelta(days=section.max_age)).isoformat():
        return f"too old ({a['published'][:10]})"
    return ""


def patch(kdb, sections: rules.Sections) -> set[str]:
    """Replace upstream's fetch loop and age test. The fetch fills the returned set with the used URLs
    (picks, and spares that replaced one) that were already stored."""
    topics = rules.load_topics(kdb.BASE / "topics.tsv")
    section_of = lambda url: sections.of(rules.topic_of(topics, url))
    upstream_decode, upstream_date = kdb.decode_file, kdb._date_key

    class Paywall(kdb.ArticleFailure):
        pass

    again = set()
    last = {}  # the page that upstream's extract_article fetched, which it does not return

    def decode(content):
        page = last["page"] = upstream_decode(content)
        if rules.locked(page):
            raise Paywall("paywall flag")
        return page

    def extract(url):
        try:
            return kdb.extract_article(url)
        except kdb.ArticleFailure as e:
            if "429" not in str(e):
                raise
            time.sleep(RETRY_PAUSE)
            return kdb.extract_article(url)

    def store(urls):
        spares = [(u, rules.topic_of(topics, u)) for u in rules.read_lines(kdb.BASE / "spares.txt")]
        pinned = set(rules.read_lines(kdb.BASE / "pinned.txt"))
        rejected = kdb.BASE / "rejected"
        rejected.mkdir(exist_ok=True)
        kdb.ARTICLES.mkdir(parents=True, exist_ok=True)
        added, failed, todo = 0, [], list(urls)
        while todo:
            url = todo.pop(0)
            name = f"{kdb.slugify(url)}.json"
            kept = (kdb.ARTICLES / name).exists()
            # A rejected article is kept, so picked.py does not offer it again.
            a = {"url": url, "title": url, "saved": datetime.now().astimezone().isoformat(), "html": ""}
            folder = None  # not stored, so the pick can come back
            try:
                a = json.loads((kdb.ARTICLES / name).read_text()) if kept else extract(url)
                why = "" if url in pinned else problem(a, section_of(url))
                if not why and kept:
                    again.add(url)
                    kdb.log(f"already stored: {a['title']} ({a['domain']})")
                    continue
                if not kept:
                    folder = rejected if why else kdb.ARTICLES
                if not why:
                    a["comments"] = comments.top(last["page"], url)
            except Paywall as e:
                why, folder = str(e), rejected
            except kdb.ArticleFailure as e:
                why = str(e)
            except Exception as e:  # one bad page must not stop the paper
                why = f"extract error ({type(e).__name__})"
            if folder:
                (folder / name).write_text(json.dumps(a))
            if not why:
                added += 1
                kdb.log(f"stored: {a['title']} ({a['domain']}), {len(a['comments'])} comments")
            else:
                failed.append((url, why))
                spare = rules.take_spare(spares, section_of(url).name)
                kdb.log(f"{why}: {url}" + (f" -> spare {spare[0]}" if spare else " (no spare left)"))
                if spare:
                    todo.append(spare[0])
            if todo:
                time.sleep(PAUSE)
        return added, failed

    kdb.trafilatura.extract = partial(kdb.trafilatura.extract, **NO_COMMENTS)
    kdb.decode_file = decode
    kdb.store_new = store
    # The date that upstream's 7-day filter compares. An evergreen article counts from its arrival.
    kdb._date_key = lambda a: (datetime.fromisoformat(a["saved"]).astimezone().date().isoformat()
                               if section_of(a["url"]).evergreen else upstream_date(a))
    return again


if __name__ == "__main__":
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    class Failure(Exception):
        pass

    def ago(days):
        return (date.today() - timedelta(days=days)).isoformat()

    def page(url):
        if "blocked" in url or ("busy" in url and not calls.count(url)):
            calls.append(url)
            raise Failure("blocked (HTTP 403)" if "blocked" in url else "blocked (HTTP 429)")
        kdb.decode_file('"isAccessibleForFree":false' if "locked" in url else "page")
        return {"url": url, "title": url, "domain": "x", "published": ago(40 if "old" in url else 1),
                "saved": datetime.now().astimezone().isoformat(), "html": kdb.trafilatura.extract(url)}

    def text(url, include_comments=True, prune_xpath=None):
        return "w " * (300 if "short" in url else 900) + "reply " * (900 * (include_comments or not prune_xpath))

    PAUSE = RETRY_PAUSE = 0
    comments.top = lambda page, url: [(page, url)]
    calls, sections = [], rules.Sections(love=rules.Section("Love", 90, 400), news=rules.Section("News", 7, 200))
    rows = [("ok", "Data"), ("blocked", "News"), ("locked", "Love"), ("old", "Data"), ("busy", "Data"), ("old-love", "Love"),
            ("short-news", "News"), ("short", "Data"), ("spare-data", "Data"), ("spare-news", "News")]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        kdb = SimpleNamespace(BASE=base, ARTICLES=base / "articles", ArticleFailure=Failure, extract_article=page,
                              decode_file=lambda c: c, trafilatura=SimpleNamespace(extract=text), log=lambda m: None, _date_key=lambda a: a["published"])
        kdb.slugify = lambda url: url.rsplit("/", 1)[1]
        (base / "topics.tsv").write_text("".join(f"https://x/{u}\t{t}\t1\t1\n" for u, t in rows))
        (base / "spares.txt").write_text("https://x/spare-data\nhttps://x/spare-news\n")
        again = patch(kdb, sections)
        kdb.store_new([f"https://x/{u}" for u, _ in rows[:8]])
        names = lambda d: sorted(p.stem for p in (base / d).iterdir())
        assert names("articles") == ["busy", "ok", "old-love", "short-news", "spare-data", "spare-news"]
        assert names("rejected") == ["locked", "old", "short"]  # not "blocked", which can come back
        stored = [json.loads(p.read_text()) for p in base.glob("*/*.json")]
        assert not any("reply" in a["html"] for a in stored)
        assert all(a.get("comments") == ([["page", a["url"]]] if (base / f"articles/{kdb.slugify(a['url'])}.json").exists() else None) for a in stored)
        assert again == set()
        # Already stored: "ok" and the spare are used again. "old-love" is too old for its new section.
        with open(base / "topics.tsv", "a") as f:
            f.write("https://x/old-love\tNews\t2\t1\n")
        (base / "spares.txt").write_text("https://x/spare-data\nhttps://x/short-news\n")
        again, before = patch(kdb, sections), names("articles")
        assert kdb.store_new(["https://x/ok", "https://x/blocked", "https://x/old-love"])[0] == 0
        assert again == {"https://x/ok", "https://x/spare-data", "https://x/short-news"} and names("articles") == before
        (base / "topics.tsv").write_text("https://x/old-love\tLove\t1\t1\n")
        patch(kdb, sections)
        old = {"url": "https://x/old-love", "saved": datetime.now().astimezone().isoformat(), "published": ago(40)}
        assert kdb._date_key(old) == ago(0) and kdb._date_key({**old, "url": "https://x/old"}) == ago(40)
