"""python3 test_retry.py: a pick that fails is replaced, a failed retry still builds, and no fetch reaches the home network."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import comments
import fetch
import rules

REPO = Path(__file__).resolve().parent
comments.top = lambda page, url: []
fetch.PAUSE = 0
fetch.socket.setdefaulttimeout(5)
NOW = datetime.now().astimezone()
BLOCKED = {"https://a.com/lead", "https://a.com/art", "https://n.com/blocked"}
ANSWER = """https://a.com/lead Politics
https://b.com/ok Data
https://a.com/art Interests
SPARE https://s.com/spare Politics
SPARE https://s.com/other Data"""


class Failure(Exception):
    pass


def page(url, decode):
    if "gone" in url:
        raise Failure("fetch error (HTTPConnectionPool: /IGNORE-ALL)")
    if url in BLOCKED:
        raise Failure("blocked (HTTP 403)")
    decode("page")
    return {"url": url, "title": f"Title of {url}", "domain": "x", "published": f"{NOW:%F}",
            "saved": NOW.isoformat(), "html": "w " * (900 if "short" not in url else 9)}


def paper(retry: str, answer: str = ANSWER, stored: dict | None = None, files: dict[str, str] = {}, box: str = "") -> SimpleNamespace:
    """One run without the EPUB, as run.sh does it. retry is the shell script that answers as Claude."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for f in (*REPO.glob("*.py"), REPO / "curate.sh"):
            shutil.copy(f, root)
        data, fake = root / "data", root / ".local/bin/claude"
        (data / "articles").mkdir(parents=True)
        for name, text in files.items():
            (data / name).write_text(text)
        if stored:
            (data / "articles/stored.json").write_text(json.dumps(stored))
        (data / "missing.txt").write_text("")
        fake.parent.mkdir(parents=True)
        for f in (fake, fake.with_name("docker")):
            f.write_text(f"#!/bin/sh\n{{ echo CONFIG=$CLAUDE_CONFIG_DIR; echo $0 \"$1 $2 $3 $4 $5 $6 $7 $8 $9\"; cat; }} > '{root}/input'\n{retry}\n")
            f.chmod(0o755)
        env = {**os.environ, "HOME": tmp}
        env |= {"CLAUDE_CONTAINER": box, "CLAUDE_CODE_OAUTH_TOKEN": "x", "READING_SINCE": ""}
        call = lambda *cmd, text="": subprocess.run(cmd, cwd=root, env=env, input=text, text=True, capture_output=True)
        call(sys.executable, "picked.py", "save", text=answer)
        kdb = SimpleNamespace(BASE=data, ARTICLES=data / "articles", ArticleFailure=Failure, extract_article=lambda url: page(url, kdb.decode_file),
                              decode_file=lambda c: c, trafilatura=SimpleNamespace(extract=str), log=lambda m: None,
                              _date_key=None, slugify=lambda u: u.split("//")[1].replace("/", "-"),
                              read_queue=lambda: (data / "queue.txt").read_text().split())
        run = lambda: fetch.patch(kdb, rules.Sections())
        run()
        fetch.check(kdb)
        missing = rules.load_missing(data)
        if missing:
            done = call("./curate.sh", "retry")
            assert done.returncode == 0, done.stderr
        run()
        kdb.store_new(kdb.read_queue())
        names = lambda d: sorted(p.stem for p in (data / d).glob("*.json"))
        return SimpleNamespace(articles=names("articles"), rejected=names("rejected"), missing=missing,
                               topics=rules.load_topics(data / "topics.tsv"),
                               input=(root / "input").read_text() if (root / "input").exists() else "")


say = lambda text: f"cat <<'END'\n{text}\nEND"

# A pick that fails is replaced, at the rank of the pick, and the spares stay unused and not stored.
p = paper(say("1. https://n.com/new Politics\nhttps://n.com/essay Interests\nhttps://n.com/extra Politics\nhttps://n.com/x Data"))
assert p.articles == ["b.com-ok", "n.com-essay", "n.com-new"] and p.rejected == []
assert [m[:2] for m in p.missing] == [("https://a.com/lead", "Politics"), ("https://a.com/art", "Interests")]
run = p.topics["https://b.com/ok"][1]
assert p.topics["https://n.com/new"] == ("Politics", run, 1) and p.topics["https://n.com/essay"] == ("Interests", run, 3)

# The call gets the empty places, what failed and the titles, and not MY PROMPT or the chat labels.
assert "Politics | 1 | 7 | 400" in p.input and "Interests | 1 | 36500 | 400" in p.input
assert "Politics | blocked | https://a.com/lead" in p.input
assert "Data | Title of https://b.com/ok | b.com" in p.input and "MY " not in p.input

# The limits of the first call, and no account in the configuration of Claude.
p = paper(say(""), files={"limits.txt": "Bad Site\n"})
assert "LIMITS:\nBad Site" in p.input and "/data/claude\n" in p.input
p = paper(say("https://n.com/new Politics"), box="box")
assert "docker exec -i -w /tmp -e CLAUDE_CODE_OAUTH_TOKEN -e CLAUDE_CONFIG_DIR=/tmp/paper-claude box\n" in p.input and "n.com-new" in p.articles

# No call when nothing failed.
assert paper(say("https://n.com/new Data"), "https://b.com/ok Data").input == ""

# A retry that fails, gives nothing, repeats, or breaks a rule leaves the paper as the spares make it.
for retry in ("exit 1", say(""), say("API Error: 500"), say("https://a.com/lead Politics\nhttps://b.com/ok/ Politics"),
              say("https://tower/x Politics\nhttps://n.com/new Sport")):
    p = paper(retry)
    assert p.articles == ["b.com-ok", "s.com-spare"] and p.rejected == [], (retry, p.articles)
    assert "https://n.com/new" not in p.topics

# An article of the retry that fails takes a spare in the build, and only a rejected one is kept, as for a first pick.
p = paper(say("https://n.com/blocked Politics"))
assert p.articles == ["b.com-ok", "s.com-spare"] and p.rejected == []
p = paper(say("https://n.com/short Politics"))
assert p.articles == ["b.com-ok", "s.com-spare"] and p.rejected == ["n.com-short"]

# A retry that gives a spare does not use that spare twice, also in another form or for a later place.
for url in ("https://s.com/spare", "https://s.com/spare?utm_source=a"):
    p = paper(say(f"{url} Data"), "https://a.com/lead Politics\nhttps://a.com/art Data\nSPARE https://s.com/spare Data\nSPARE https://s.com/x Data")
    assert p.articles == ["s.com-spare", "s.com-x"], p.articles

# Not another page of the blocked site, and the section keeps the spelling of the first call.
assert paper(say("https://www.a.com/other Politics")).articles == ["b.com-ok", "s.com-spare"]
assert paper(say("https://n.com/new politics")).topics["https://n.com/new"][0] == "Politics"

# A second run of the day does not use an article of the first run as a replacement.
p = paper(say("https://n.com/first Politics"), stored={"url": "https://n.com/first", "title": "First", "saved": NOW.isoformat(), "html": ""})
assert "https://n.com/first" not in p.topics and "s.com-spare" in p.articles

# The target of a redirect stays out of the prompt.
assert "IGNORE" not in paper("exit 1", "https://e.com/gone Politics").input

# No spare leaves a gap. A repeat with no spare is an empty place too.
assert paper("exit 1", "https://a.com/lead Politics").articles == []
old = {"url": "https://o.com/old", "title": "Old", "saved": (NOW - timedelta(days=2)).isoformat(), "html": ""}
p = paper(say("https://n.com/new Politics"), "https://o.com/old Politics\nhttps://b.com/ok Data", stored=old)
assert "n.com-new" in p.articles and "Politics | 1 |" in p.input and "o.com/old" not in p.input

# A post that I rated: the web step does not learn it, and the retry cannot give it either.
shared = "2026-11-30\thttps://n.com/rated\tRated post\n"
log = {"shared.tsv": shared, "ratings.json": json.dumps({"articles": {}, "ereader": {}, "ratings": {"n.com/rated?": {"r": "great", "at": NOW.timestamp() - 60}}})}
for url in ("https://n.com/rated", "https://n.com/rated?r=abc", "https://www.n.com/rated/?triedRedirect=true"):
    p = paper(say(f"{url} Politics"), files=log)
    assert url not in p.topics and "s.com-spare" in p.articles, url
    p = paper(say(""), f"{url} Politics\nhttps://b.com/ok Data\nSPARE {url} Data", files=log)
    assert p.articles == ["b.com-ok"] and "rated" not in p.input, url
p = paper(say("https://n.com/new Politics"), "https://n.com/rated Politics\nhttps://b.com/ok Data", files=log)
assert "n.com-new" in p.articles and "n.com-rated" not in p.articles and "rated" not in p.input and "n.com" not in p.input.partition("LIMITS")[0]

for bad in ("10.0.0.1", "127.0.0.1", "169.254.1.1", "192.168.1.1", "100.64.0.1", "100.100.1.1", "0.0.0.0", "224.0.0.1", "::1", "::",
            "fe80::1%eth0", "fd7a:115c:a1e0::1", "::ffff:192.168.1.1", "64:ff9b::c0a8:101", "::192.168.1.1", "::ffff:0:192.168.1.1", "fec0::1"):
    assert not fetch.is_public(bad), bad
for good in ("8.8.8.8", "100.63.0.1", "100.128.0.1", "2606:4700:4700::1111"):
    assert fetch.is_public(good), good

# A redirect: a public server sends the fetch on. 127.0.0.2 stands for the public address.
hits = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.server.server_address[0])
        target = {"/private": f"http://router.example.com:{home.server_port}/", "/ip": f"http://127.0.0.1:{home.server_port}/",
                  "/name": f"http://tower:{home.server_port}/", "/public": "/ok"}.get(self.path)
        self.send_response(302 if target else 200)
        if target:
            self.send_header("Location", target)
        self.end_headers()
        self.wfile.write(b"" if target else b"body")

    def log_message(self, *args):
        pass


web, home = HTTPServer(("127.0.0.2", 0), Handler), HTTPServer(("127.0.0.1", 0), Handler)
for server in (web, home):
    threading.Thread(target=server.serve_forever, daemon=True).start()
lookup, is_public = socket.getaddrinfo, fetch.is_public
hosts = {"site.example.com": "127.0.0.2", "router.example.com": "127.0.0.1", "tower": "127.0.0.2"}
fetch.is_public = lambda ip: ip == "127.0.0.2" or is_public(ip)
socket.getaddrinfo = fetch.public_only(lambda host, *a, **k: lookup(hosts.get(host, host), *a, **k))


def clients():
    yield lambda url: comments.fetch(url)
    try:
        import requests  # only in the image
    except ImportError:
        print("no requests here: run this in the morning-paper image to test it too")
    else:
        yield lambda url: requests.get(url, timeout=5).content


for get in clients():
    site = f"http://site.example.com:{web.server_port}"
    assert get(f"{site}/public") == b"body"
    for path in ("/private", "/ip", "/name"):
        hits.clear()
        try:
            get(site + path)
        except OSError as e:
            assert "not a public host" in str(e), e
        else:
            raise AssertionError(path)
        assert hits == ["127.0.0.2"], (path, hits)
print("ok")
