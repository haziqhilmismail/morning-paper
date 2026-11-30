"""The top reader comments of an article: the Substack API, or the comment markup of a WordPress page.

A page without one of these sources gets no comments. Comments are text from strangers: they are kept as plain
text in their own "comments" key, apart from the article's "html", so no length or paywall test and no prompt
reads them.
"""
import html
import json
import time
import urllib.request
from itertools import islice
from urllib.parse import urlsplit

TOP = 3  # comments in each article
MAX_CHARS, MAX_NAME = 600, 60
TIMEOUT, MAX_BYTES = 10, 5_000_000


def plain(text: str, limit: int) -> str:
    """One line of printable text: a control character would make the EPUB page invalid."""
    text = " ".join("".join(c if c.isprintable() else " " for c in text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def fetch(url: str, max_bytes: int = MAX_BYTES, user_agent: str = "morning-paper") -> bytes:
    body, end = b"", time.monotonic() + TIMEOUT  # urlopen's timeout is for each read: a slow server could take hours
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": user_agent}), timeout=TIMEOUT) as r:
        while chunk := r.read1(65536):
            body += chunk
            if len(body) > max_bytes or time.monotonic() > end:
                raise TimeoutError("the answer is too long or too slow")
    return body


def fetch_json(url: str):
    return json.loads(fetch(url))


def substack(doc, url: str) -> list[tuple[str, str]]:
    """(author, text) of each comment, most liked first. Replies are in "children", which this skips."""
    # Every Substack page, also on its own domain, has its post as JSON in this script element.
    preloads = doc.xpath('//script[@id="preloads-json"]/text()')
    post = json.loads(preloads[0]).get("post") if preloads else None
    if not post or not post.get("comment_count"):
        return []
    found = fetch_json(f"https://{urlsplit(url).netloc}/api/v1/post/{int(post['id'])}/comments?sort=best_first")["comments"]
    live = [c for c in found if not (c.get("deleted") or c.get("suppressed"))]
    return [(c.get("name"), c.get("body")) for c in sorted(live, key=lambda c: -(c.get("reaction_count") or 0))]


# comment_class() of WordPress writes "comment" and "depth-1". A theme with <dl> puts the author in the <dt>.
AUTHOR = {"fn", "comment_author", "wp-block-comment-author-name"}
NOT_TEXT = {"children", "reply", "comment-meta", "comment-author", "comment-awaiting-moderation", "comment-respond"}


def classes(e) -> set[str]:
    return set(e.get("class", "").split())


def paragraphs(e):
    """The text of each paragraph of one comment, without its replies and its reply form."""
    for child in e.iterchildren("*"):
        names = classes(child)
        if child.tag == "form" or names & NOT_TEXT or any(n.startswith("depth-") for n in names):
            continue
        if child.tag == "p":
            yield child.text_content()
        else:
            yield from paragraphs(child)


def wordpress(doc):
    """(author, text) of each comment, in page order."""
    for item in doc.iter("*"):
        names = classes(item)
        if item.tag == "dt" or not {"comment", "depth-1"} <= names or names & {"pingback", "trackback"}:
            continue
        head = item.xpath("preceding-sibling::dt[1]")[0] if item.tag == "dd" else item
        author = next((e.text_content() for e in head.iter("*") if classes(e) & AUTHOR), "")
        yield author, " ".join(paragraphs(item))


def top(page: str, url: str) -> list[dict]:
    """The comments to print. A failure gives none: it must not stop the article."""
    try:
        import lxml.html  # only in the image: bot.py runs on the host and imports fetch.py, which imports this file

        # The page is decoded already: its own charset must not count again.
        doc = lxml.html.fromstring(page.encode(errors="replace"), parser=lxml.html.HTMLParser(encoding="utf-8"))
        found = substack(doc, url)
        if not found:
            lxml.etree.strip_elements(doc, "script", "style", with_tail=False)
            for e in doc.iter("br"):
                e.tail = f" {e.tail or ''}"
            found = wordpress(doc)
        items = ({"author": plain(a, MAX_NAME), "text": plain(t, MAX_CHARS)} for a, t in found)
        return list(islice((c for c in items if c["text"]), TOP))
    except Exception as e:
        print(f"no comments ({type(e).__name__}: {e}): {url}")
        return []


def block(comments: list[dict]) -> str:
    """The "Reader comments" part of the page, after the article and before the rating links."""
    if not comments:
        return ""
    items = "".join(
        '<div class="comment" style="margin:1em 0; padding-left:0.8em; border-left:2px solid">'
        f'<p style="margin:0; text-indent:0; page-break-after:avoid"><b>{html.escape(c["author"] or "Reader")}</b></p>'
        f'<p style="margin:0.2em 0 0; text-indent:0">{html.escape(c["text"])}</p></div>' for c in comments)
    return f"<hr/><h2>Reader comments</h2>{items}"


if __name__ == "__main__":
    page = """<body><p>Article</p><ol>
      <li class="comment even depth-1"><div class="comment-body"><cite class="fn">Ann</cite><p class="comment-meta">May 1</p>
        <p>Café<br/>two <a href="javascript:x">link</a><img src="x"/><script>js</script></p><p>&lt;script&gt;</p><p class="reply">Reply</p></div>
        <ol class="children"><li class="comment depth-2"><cite class="fn">Bob</cite><p>A reply</p></li></ol></li>
      <li class="comment depth-1"><p class="reply">Reply</p></li>
      <li class="pingback depth-1"><p>Pingback</p></li>
      <li class="comment depth-1"><p>""" + "long " * 500 + """</p></li></ol>
      <dl><dt class="comment depth-1"><span class="comment_author">Cy</span></dt><dd class="comment depth-1"><p>Third</p>
      <dl class="children"><dt class="comment depth-2"></dt><dd class="comment depth-2"><p>Reply</p></dd></dl></dd>
      <dt class="comment depth-1"></dt><dd class="comment depth-1"><p>Fourth</p></dd></dl></body>"""
    got = top(page, "https://a.com/x")
    assert got[0] == {"author": "Ann", "text": "Café two link <script>"} and got[2] == {"author": "Cy", "text": "Third"}
    assert len(got) == 3 and got[1]["author"] == "" and 590 < len(got[1]["text"]) <= MAX_CHARS + 2
    charset = '<meta charset="windows-1252"><body><li class="comment depth-1"><p>it’s</p></li></body>'
    assert top(charset, "https://a.com")[0]["text"] == "it’s"
    reply = '<li class="comment depth-1"><div><p>Top</p></div>{}</li>'
    for nested in ('<ol><li class="comment depth-2"><p>Reply</p></li></ol>', '<div class="comment-respond"><p>Email</p></div>',
                   '<div class="comment depth-2"><div><p>Reply</p></div></div>'):
        assert top(reply.format(nested), "https://a.com") == [{"author": "", "text": "Top"}]
    assert top("<p>Article</p><section class='comments'><p>Newsletter</p></section>", "https://a.com") == []
    out = block([{"author": "<b>", "text": "</div><script>"}])
    assert "<script>" not in out and "&lt;b&gt;" in out and block([]) == ""
    assert plain("a\x0bb\u202ec\nd", 9) == "a b c d"

    post = '<script id="preloads-json" type="application/json">{"post": {"id": 7, "comment_count": 2}}</script><p>x</p>'
    likes = [("Few", 1), ("Most", 9), ("Gone", 99), ("Some", 5), ("Also", 4)]
    asked = []
    fetch_json = lambda url: asked.append(url) or {"comments": [
        {"name": n, "body": n, "reaction_count": k, "deleted": n == "Gone", "children": [{"body": "reply"}]} for n, k in likes]}
    assert [c["author"] for c in top(post, "https://s.substack.com/p/x?a=1")] == ["Most", "Some", "Also"]
    assert asked == ["https://s.substack.com/api/v1/post/7/comments?sort=best_first"]

    def fetch_json(url):
        raise TimeoutError

    assert top(post, "https://s.substack.com/p/x") == []
