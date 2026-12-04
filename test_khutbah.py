"""python3 test_khutbah.py: on a Friday the JAIS khutbah is the only Islam article; on other days nothing changes."""
import json
import os
import tempfile
from datetime import date
from pathlib import Path

import khutbah

UP = "https://e-khutbah.jais.gov.my/wp-content/uploads/2026/12/"
FULL = UP + "04.12.2026-RUMI-RAJA-DITAATI-NEGERI-DIBERKATI.pdf"
ENGLISH = UP + "Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.pdf"
MEDIA = [{"mime_type": "application/pdf", "source_url": UP + "S-Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.pdf"},
         {"mime_type": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
          "source_url": UP + "Raja-Ditaati-Negeri-Diberkati-04.12.2026-english.ppsx"},
         {"mime_type": "application/pdf", "source_url": UP + "04.12.2026-JAWI-RAJA-DITAATI-NEGERI-DIBERKATI.pdf"},
         {"mime_type": "application/pdf", "source_url": UP + "27.11.2026-RUMI-WAKAF-HARTA-DITINGGALKAN.pdf"},
         {"mime_type": "application/pdf", "source_url": "https://evil.example/04.12.2026-RUMI-X.pdf"},
         {"mime_type": "application/pdf", "source_url": ENGLISH},
         {"mime_type": "application/pdf", "source_url": FULL}]
assert khutbah.find(MEDIA, date(2026, 12, 4)) == FULL  # Malay in Rumi script first
assert khutbah.find([m for m in MEDIA if m["source_url"] != FULL], date(2026, 12, 4)) == ENGLISH  # else English
assert khutbah.find(MEDIA, date(2026, 12, 11)) is None

HEAD = "Khutbah Jumaat  4 Disember 2026 M / 24 Jumadal Akhirah 1448H : “RAJA DITAATI”\n      Jabatan Agama Islam Selangor\n \n{}\n \n"
PAGES = ["0\nTarikh Dibaca: 4 Disember 2026 M\nTajuk: \n \n“RAJA DITAATI, NEGERI \nDIBERKATI” \n",
         HEAD.format(1) + "“RAJA DITAATI, NEGERI \nDIBERKATI” \n \nالحَمْدُ لِلَّهِ الْقَائِل 1\n \nMuslimin yang dirahmati Allah SWT, \n \n"
         "Saya menyeru agar kita \nbersama-sama  \n \n1 Al-Nisa’: 59. \n2 Ali-‘Imran: 102. \n",
         HEAD.format(2) + "meningkatkan ketaqwaan kepada Allah SWT dengan melaksanakan segala perintah.\n",
         # a page with no blank line between paragraphs
         HEAD.format(3) + "Hadirin Jumaat yang dikasihi,\nIslam menetapkan hak suami yang wajib dipelihara\n"
         "كُلُّكُمْ رَاعٍ\noleh isteri.\nKHUTBAH KEDUA\n1. Pengajaran pertama \nialah ini. \n2. Pengajaran kedua. \n"]
title, body = khutbah.to_html(PAGES)
assert title == "Raja Ditaati, Negeri Diberkati", title
assert body == ("<p>Muslimin yang dirahmati Allah SWT,</p>"
                "<p>Saya menyeru agar kita bersama-sama meningkatkan ketaqwaan kepada Allah SWT dengan melaksanakan segala perintah.</p>"
                "<p>Hadirin Jumaat yang dikasihi,</p><p>Islam menetapkan hak suami yang wajib dipelihara oleh isteri.</p>"
                "<p>KHUTBAH KEDUA</p><p>1. Pengajaran pertama ialah ini.</p><p>2. Pengajaran kedua.</p>"), body
assert khutbah.to_html(["Tajuk: “X”", "Saya menyeru\n1.\nPengajaran ini\n40 hari sebelum Ramadan 1448.\nKita taat\nSWT\nselalu."]) \
    == ("X", "<p>Saya menyeru</p><p>1. Pengajaran ini 40 hari sebelum Ramadan 1448.</p><p>Kita taat SWT selalu.</p>")

# The English layout, for the fallback
EN_HEAD = "Friday Sermon  4 December 2026 CE : “THE KING OBEYED”\n      Jabatan Agama Islam Selangor\n \n{}\n \n"
EN_PAGES = ["To Be Delivered On: 4 December 2026\nTitle: \n \n“THE KING OBEYED, THE LAND IS \nBLESSED” \n",
            EN_HEAD.format(1) + "“THE KING OBEYED, THE LAND IS \nBLESSED” \n \nالحَمْدُ لِلَّهِ الْقَائِل 1\n \nDear blessed Muslims, \n \n"
            "I call upon all of us \nto strive.  \n \n1 an-Nisaa’ 4:59. \n2 Aal ‘Imraan 3:102. \n",
            EN_HEAD.format(2) + "Whoever breaks the oath of loyalty to the ruler and leaves the \n",
            EN_HEAD.format(3) + "obedience meets Allah. \n \n1. The first lesson \nis this. \n2. The second lesson. \n"]
assert khutbah.to_html(EN_PAGES) == ("The King Obeyed, The Land Is Blessed", (
    "<p>Dear blessed Muslims,</p><p>I call upon all of us to strive.</p>"
    "<p>Whoever breaks the oath of loyalty to the ruler and leaves the obedience meets Allah.</p>"
    "<p>1. The first lesson is this.</p><p>2. The second lesson.</p>"))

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
