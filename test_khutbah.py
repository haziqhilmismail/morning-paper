"""python3 test_khutbah.py: on a Friday the JAIS khutbah is the only Islam article; on other days nothing changes."""
import json
import os
import tempfile
from datetime import date
from pathlib import Path

import khutbah

UP = "https://e-khutbah.jais.gov.my/wp-content/uploads/2026/12/"
FULL = UP + "Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.pdf"
MEDIA = [{"mime_type": "application/pdf", "source_url": UP + "S-Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.pdf"},
         {"mime_type": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
          "source_url": UP + "Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.ppsx"},
         {"mime_type": "application/pdf", "source_url": UP + "04.12.2026-JAWI-RAJA-DITAATI-NEGERI-DIBERKATI.pdf"},
         {"mime_type": "application/pdf", "source_url": UP + "Waqf-Harta-Ditinggalkan-27.11.2026-english.pdf"},
         {"mime_type": "application/pdf", "source_url": "https://evil.example/04.12.2026-english.pdf"},
         {"mime_type": "application/pdf", "source_url": FULL}]
assert khutbah.find(MEDIA, date(2026, 12, 4)) == FULL
assert khutbah.find(MEDIA, date(2026, 12, 11)) is None

HEAD = "Friday Sermon  4 December 2026 CE : “THE KING OBEYED”\n      Jabatan Agama Islam Selangor\n \n{}\n \n"
PAGES = ["To Be Delivered On: 4 December 2026\nTitle: \n \n“THE KING OBEYED, THE LAND IS \nBLESSED” \n",
         HEAD.format(1) + "“THE KING OBEYED, THE LAND IS \nBLESSED” \n \nالحَمْدُ لِلَّهِ الْقَائِل 1\n \nDear blessed Muslims, \n \n"
         "I call upon all of us \nto strive.  \n \n1 an-Nisaa’ 4:59. \n2 Aal ‘Imraan 3:102. \n",
         HEAD.format(2) + "Whoever breaks loyalty, \n",
         HEAD.format(3) + "obedience meets Allah. \n \n1. The first lesson \nis this. \n2. The second lesson. \n"]
title, body = khutbah.to_html(PAGES)
assert title == "The King Obeyed, The Land Is Blessed", title
assert body == ("<p>Dear blessed Muslims,</p><p>I call upon all of us to strive.</p>"
                "<p>Whoever breaks loyalty, obedience meets Allah.</p><p>1. The first lesson is this.</p>"
                "<p>2. The second lesson.</p>"), body

data = Path(tempfile.mkdtemp())
CLAUDE = "https://a.com/islam"
(data / "topics.tsv").write_text(f"https://a.com/data\tData\t5\t1\n{CLAUDE}\tIslam\t5\t2\nhttps://a.com/spare\tIslam\t5\t3\n")
(data / "spares.txt").write_text("https://a.com/spare\n")
khutbah.MIN_WORDS = 20


def fetch(url):
    if url.startswith(khutbah.MEDIA.split("?")[0]):
        assert "search=04.12.2026" in url, url
        return json.dumps(MEDIA).encode()
    assert url == FULL, url
    return b"pdf"


def run(day, fetch=fetch):
    os.environ["PAPER_DAY"] = day
    (data / "queue.txt").write_text(f"https://a.com/data\n{CLAUDE}\n")
    (data / "missing.txt").write_text(f"https://a.com/old\tIslam\trepeat\nhttps://a.com/gone\tData\tblocked\n")
    assert khutbah.main(data, fetch, lambda pdf: PAGES) == 0
    return (data / "queue.txt").read_text().split()


assert run("2026-12-03") == ["https://a.com/data", CLAUDE]  # Thursday: Claude's picks stay
assert not (data / "articles").exists()

assert run("2026-12-04") == ["https://a.com/data", FULL]  # Friday: the khutbah replaces the Islam pick
assert (data / "spares.txt").read_text() == ""
assert (data / "missing.txt").read_text() == "https://a.com/gone\tData\tblocked\n"  # no retry call for Islam
[stored] = (data / "articles").iterdir()
a = json.loads(stored.read_text())
assert (a["url"], a["title"], a["published"], a["day"], a["html"]) == (FULL, title, "2026-12-04", "2026-12-04", body)
assert khutbah.rules.load_topics(data / "topics.tsv")[FULL][:2] == ("Islam", 5)
assert json.loads((data / "writers.json").read_text())[khutbah.picked.key(FULL)] == "JAIS"

assert run("2026-12-04") == ["https://a.com/data", FULL]  # a second run on the same day keeps one stored copy
assert len(list((data / "articles").iterdir())) == 1


def down(url):
    raise OSError("site down")


assert run("2026-12-04", down) == ["https://a.com/data", FULL]  # JAIS down on the second run: the stored one stays new

stored.unlink()
assert run("2026-12-04", down) == ["https://a.com/data"]  # not found: no Islam article, and no failure
khutbah.MIN_WORDS = 1000
assert run("2026-12-04") == ["https://a.com/data"]  # too little text (a scan): not stored
assert not any((data / "articles").iterdir())
print("ok")
