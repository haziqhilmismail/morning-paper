"""The "This week" chapter: every article of the edition in one list, with a small grayscale photo.

Titles, descriptions and photos come from the web. The text is escaped, and each photo is downloaded with limits
on time, bytes and pixels and stored in DATA/thumbs as a new JPEG, so a run fetches only the photos it does not have.
"""
import hashlib
import html
import io
import multiprocessing
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from PIL import Image, ImageOps

from comments import fetch, plain

FILE, TITLE, EARLIER = "week.xhtml", "This week", "Earlier this week"
BOX, WIDTH = (300, 200), 7  # px, and the same width in em: about 300 px at the Kindle's font size
MIN_WIDTH = 150  # smaller images are icons
MAX_PIXELS, MAX_BYTES = 25_000_000, 5_000_000
WORKERS, DEADLINE = 8, 60  # seconds for all photos together
MAX_TITLE, MAX_DEK = 120, 100
FORMATS = ("JPEG", "PNG", "WEBP", "GIF")
DECODING = threading.Lock()  # one decoded photo in memory at a time: the container has 1 GB

# No color, so a dark theme works. em sizes keep a row's share of the page the same at every font size (reading.py).
CSS = """
.week h1, .week h2, .week p { margin: 0; text-indent: 0; text-align: left; }
.week h1 { font-size: 1.5em; border-bottom: 2px solid; }
.week h2 { font-size: 0.9em; margin: 0.5em 0 0.2em; page-break-after: avoid; }
.week table { display: table; width: 100%; margin: 0; border-collapse: collapse; page-break-inside: avoid; font-size: 1em; }
.week td { padding: 0.4em 0; vertical-align: top; border-bottom: 1px solid; }
.week td.pic { width: 7em; padding-right: 0.7em; }
.week td.pic img { display: block; }
.week a { text-decoration: none; }
.week p.title { font-size: 0.85em; line-height: 1.2; font-weight: bold; }
.week p.dek { font-size: 0.7em; line-height: 1.25; }
.week p.meta { font-size: 0.62em; line-height: 1.3; font-style: italic; }
"""


def gray(im: Image.Image, box: tuple[int, int]) -> Image.Image:
    """Grayscale on white, scaled down to fit inside box with its own aspect ratio: no crop, no upscale."""
    if im.mode not in ("RGB", "RGBA", "L", "LA"):
        im = im.convert("RGBA")
    im.thumbnail(box, Image.LANCZOS)
    rgba = im.convert("RGBA")
    flat = Image.new("RGB", im.size, "white")
    flat.paste(rgba, mask=rgba)
    return ImageOps.grayscale(flat)


def thumbnail(data: bytes) -> bytes:
    """A small JPEG, or nothing for an icon or a huge image. The size is checked before the pixels are decoded."""
    im = Image.open(io.BytesIO(data), formats=FORMATS)
    if im.width < MIN_WIDTH or im.width * im.height > MAX_PIXELS:
        return b""
    im.draft("RGB", BOX)
    out = io.BytesIO()
    gray(im, BOX).save(out, "JPEG", quality=70)
    return out.getvalue()


def store(url: str, path: Path, user_agent: str) -> None:
    """Keep the photo of url in path. An unusable image gives an empty file: the next run does not fetch it again."""
    try:
        data = fetch(url, MAX_BYTES, user_agent)
    except Exception as e:  # the next run tries again
        print(f"this week: no photo ({type(e).__name__}): {url[:80]}")
        return
    with DECODING:
        path.write_bytes(b"")  # stays when this image takes so long to decode that photos() stops the process
        try:
            small = thumbnail(data)
        except Exception as e:
            print(f"this week: unusable photo ({type(e).__name__}): {url[:80]}")
            small = b""
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(small)
    tmp.replace(path)


def photos(urls: set[str], folder: Path, user_agent: str) -> dict[str, Path]:
    """url -> thumbnail, for each photo that is here after at most DEADLINE seconds. Other thumbnails are deleted."""
    folder.mkdir(exist_ok=True)
    paths = {u: folder / f"{hashlib.sha1(u.encode(errors="replace")).hexdigest()}.jpg" for u in urls if u.startswith(("https://", "http://"))}
    for old in set(folder.iterdir()) - set(paths.values()):
        old.unlink(missing_ok=True)
    todo = [(u, p) for u, p in paths.items() if not p.exists()]

    def work():
        with ThreadPoolExecutor(WORKERS) as pool:
            for u, p in todo:
                pool.submit(store, u, p, user_agent)

    # A process, because a thread with a slow server or a hostile image cannot be stopped.
    child = multiprocessing.get_context("fork").Process(target=work)
    child.start()
    child.join(DEADLINE)
    child.kill()
    child.join()
    return {u: p for u, p in paths.items() if p.exists() and p.stat().st_size}


def day(published: str) -> str:
    try:
        return f"{date.fromisoformat(published[:10]):%-d %b}"
    except (ValueError, TypeError):
        return ""


def picture(src: str, data: bytes) -> str:
    """Inside 7em x 4.7em, so every row has about the same height. KOReader has no max-height for images."""
    return f'<img src="{src}" alt="" style="width:{Image.open(io.BytesIO(data)).width / BOX[0] * WIDTH:.2f}em"/>'


def row(s: dict, pic: str | None) -> str:
    e = html.escape
    meta = " · ".join(e(plain(x, 60)) for x in (s["topic"], s["domain"], day(s.get("published")), f"{s['minutes']} min") if x)
    pic = f'<td class="pic"><a href="{s["href"]}">{pic}</a></td>' if pic else ""
    dek = plain(s["dek"], MAX_DEK)
    return (f'<table class="row"><tr>{pic}<td><p class="title"><a href="{s["href"]}">{e(plain(s["title"], MAX_TITLE))}</a></p>'
            + (f'<p class="dek"><a href="{s["href"]}">{e(dek)}</a></p>' if dek else "") + f'<p class="meta">{meta}</p></td></tr></table>')


def chapter(kdb, book, new: list[dict], earlier: list[dict]):
    """The chapter, with its photos and style added to the book. Each story is an article with its
    href, minutes, topic and dek."""
    found = photos({s["image"] for s in new + earlier if s.get("image")}, kdb.BASE / "thumbs", kdb.ARTICLE_USER_AGENT)
    src = {u: f"images/week_{p.name}" for u, p in found.items()}
    pics = {}
    for u, p in found.items():
        try:
            pics[u] = picture(src[u], p.read_bytes())
        except OSError:  # a damaged file: fetch it again in the next run
            p.unlink()
    body = "".join(f'<h2 id="{anchor}">{head}</h2>' + "".join(row(s, pics.get(s.get("image"))) for s in stories)
                   for anchor, head, stories in (("new", "New today", new), ("earlier", EARLIER, earlier)) if stories)
    page = kdb.epub.EpubHtml(title=TITLE, file_name=FILE, lang="en")
    page.content = f'<html><head></head><body><div class="week"><h1>{TITLE}</h1>{body}</div></body></html>'
    page.add_link(href="style/week.css", rel="stylesheet", type="text/css")
    items = [kdb.epub.EpubItem(uid=f"week_{p.stem}", file_name=src[u], media_type="image/jpeg", content=p.read_bytes())
             for u, p in found.items() if u in pics]
    items.append(kdb.epub.EpubItem(uid="week_css", file_name="style/week.css", media_type="text/css", content=CSS))
    for item in [*items, page]:
        book.add_item(item)
    kdb.log(f"this week: {len(new) + len(earlier)} rows, {len(pics)} photos")
    return page


if __name__ == "__main__":  # docker run --rm -v "$PWD:/repo:ro" morning-paper python /repo/week.py
    import tempfile

    def sample(size, mode="RGB", kind="PNG"):
        out = io.BytesIO()
        Image.new(mode, size).save(out, kind)
        return out.getvalue()

    small = Image.open(io.BytesIO(thumbnail(sample((1200, 675), "RGBA"))))
    assert (small.size, small.mode, small.format) == ((300, 169), "L", "JPEG")
    assert thumbnail(sample((100, 100))) == b"" and thumbnail(sample((6000, 5000), "1")) == b""
    s = {"href": "art_0.xhtml", "title": "<script>\x0b", "dek": "a & b", "topic": "", "domain": "a.com", "published": "x", "minutes": 5}
    assert "&lt;script&gt;" in row(s, None) and "a &amp; b" in row(s, None) and "<img" not in row(s, None) and "\x0b" not in row(s, None)
    assert row(s, None).count('class="row"') == 1  # reading.map_editions counts these
    assert '>a.com · 5 min<' in row(s, None) and "· 3 Nov ·" in row({**s, "published": "2026-11-03"}, "images/a.jpg")
    pages = {"https://a/ok": sample((300, 200)), "https://a/html": b"<html>", "https://a/svg": b"<svg/>", "https://a/icon": sample((9, 9))}
    for size, width in (((1200, 675), "7.00em"), ((800, 1200), "3.10em")):
        assert f"width:{width}" in picture("x", thumbnail(sample(size)))

    def fetch(url, *_):
        while "slow" in url:
            pass
        return pages[url]  # a KeyError for a URL that fails

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "thumbs"
        urls = {*pages, "https://a/slow", "https://a/down", "file:///etc/passwd"}
        DEADLINE = 3
        assert list(photos(urls, folder, "")) == ["https://a/ok"] and len(list(folder.iterdir())) == 4
        (folder / "x.tmp").touch()
        pages.clear()  # the next run fetches only what it does not have
        assert list(photos(urls, folder, "")) == ["https://a/ok"]
        assert photos(set(), folder, "") == {} and not list(folder.iterdir())
