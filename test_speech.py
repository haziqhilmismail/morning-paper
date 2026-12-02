"""python3 test_speech.py: the reels get a transcript once, a block stops the run, and speech never breaks the topics."""
import io
import json
import os
import sys
import tempfile
import time
import types
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp())
os.environ.update(SPEECH_FOLDER=str(tmp / "speech"), INSTAGRAM_SPEECH="on")
import instagram  # noqa: E402
import interests  # noqa: E402
import speech  # noqa: E402

REEL, SHARED, PHOTO = "https://www.instagram.com/reel/AAA/", "https://www.instagram.com/p/BBB/", "https://www.instagram.com/p/CCC/"
TIKTOK = "https://www.tiktok.com/@_/video/123"

# yt-dlp and faster-whisper, replaced: `fail` names the URLs that fail, `downloads` counts the requests.
downloads, fail = [], set()


class DownloadError(Exception):
    pass


class YoutubeDL:
    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def download(self, urls):
        downloads.append(urls[0])
        if urls[0] in fail:
            raise DownloadError(fail_text)
        Path(self.options["outtmpl"].replace("%(ext)s", "m4a")).write_bytes(b"audio")


class Model:
    def __init__(self, *_, **__):
        pass

    def transcribe(self, path, **_):
        assert Path(path).exists()
        return iter([types.SimpleNamespace(text=" words  about tides"), types.SimpleNamespace(text=" x" * 3000)]), None


sys.modules["yt_dlp"] = types.SimpleNamespace(YoutubeDL=YoutubeDL, utils=types.SimpleNamespace(DownloadError=DownloadError))
sys.modules["faster_whisper"] = types.SimpleNamespace(WhisperModel=Model)
speech.PAUSE = 0
fail_text = "ERROR: rate-limit reached or login required"


def run():
    with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
        assert speech.run() == 0
    return out.getvalue() + err.getvalue()


# The queue: Instagram posts without a transcript, strongest first, in a private folder.
speech.queue([REEL, TIKTOK, SHARED])
assert speech.QUEUE.read_text() == f"{REEL}\n{SHARED}\n" and (speech.FOLDER.stat().st_mode & 0o777) == 0o700
assert run() == "speech: 2 transcribed, 0 failed\n" and downloads == [REEL, SHARED]
text = speech.transcripts([REEL, "https://instagram.com/reel/AAA/?igsh=x", SHARED, PHOTO])
assert list(text) == ["https://www.instagram.com/p/AAA/", SHARED] and text[SHARED].startswith("words about tides x x")
assert len(text[SHARED]) == speech.MAX_CHARS and not list(speech.FOLDER.glob("**/*.m4a"))

# Never twice: a new queue leaves out the done ones, and an old queue does not download them again.
speech.queue([REEL, SHARED, PHOTO])
assert speech.QUEUE.read_text() == f"{PHOTO}\n"
speech.QUEUE.write_text(f"{REEL}\n{SHARED}\n")
downloads[:] = []
assert run() == "speech: 0 transcribed, 0 failed\n" and downloads == []

# A photo post is done without speech. Two failures in a row stop the run for a day, and no message has the URL.
fail_text = "ERROR: [Instagram] CCC: There is no video in this post"
fail.add(PHOTO)
speech.QUEUE.write_text(f"{PHOTO}\n")
assert run() == "speech: 1 transcribed, 0 failed\n" and speech.transcripts([PHOTO]) == {PHOTO: ""}
fail_text = "ERROR: rate-limit reached or login required for https://www.instagram.com/reel/DDD/"
reels = [f"https://www.instagram.com/reel/R{n}/" for n in range(4)]
fail.update(reels)
speech.QUEUE.write_text("".join(f"{u}\n" for u in reels))
downloads[:] = []
log = run()
assert downloads == reels[:2] and "2 failed" in log and "stopped" in log and "instagram.com" not in log and speech.BLOCKED.exists()
assert run() == "speech: paused after a block\n"
os.utime(speech.BLOCKED, (time.time() - 25 * 3600,) * 2)
downloads[:] = []
assert "2 failed" in run() and downloads == reels[2:]  # the two that failed today wait for another day
assert json.loads(speech.file(reels[0]).read_text()) == {"tries": 1, "tried": f"{datetime.now():%F}"}

# A transcript older than 40 days goes at the next queue. Off, nothing runs.
os.utime(speech.file(REEL), (time.time() - 41 * 86400,) * 2)
speech.queue([REEL])
assert not speech.file(REEL).exists() and speech.QUEUE.read_text() == f"{REEL}\n"
os.environ["INSTAGRAM_SPEECH"] = ""
downloads[:] = []
assert run() == "" and downloads == []

# The label call gets the transcript, scrubbed and cut, after the caption. Off, the lines stay as before.
NOW = datetime(2026, 12, 1)
reel = instagram.Post(REEL, "liked", NOW, "Tides", (), "some.owner")
shared = instagram.Post(SHARED, "shared", NOW, "", (), "")
speech.file(SHARED).unlink()
speech.write(speech.file(REEL), {"text": "hi I am SOME.OWNER, ask @a.friend at https://x.example or 012-345 6789 about tides " + "word " * 300})
interests.LABELS = tmp / "labels"
calls = []


def ask(instructions, lines):
    calls.append("\n".join(lines))
    return "How tides shape harbors" if instructions == interests.CAPTION_INSTRUCTIONS else "1"


interests.ask = ask
with mock.patch.object(instagram, "fetch", lambda: None), mock.patch.object(instagram, "recent", lambda now: [reel, shared]):
    assert interests.refresh_instagram(NOW) and calls[0] == "1.0 | Tides | "  # a shared post without a text has no line
    os.environ["INSTAGRAM_SPEECH"] = "on"
    assert interests.refresh_instagram(NOW) and calls[2].startswith("1.0 | Tides |  | hi I am")
    for private in ("owner", "friend", "x.example", "345"):
        assert private not in calls[2].lower(), private
    assert len(calls[2]) < 540 and speech.QUEUE.read_text() == f"{SHARED}\n"
    # The same transcripts: no call. A new one: new labels.
    calls[:] = []
    assert interests.refresh_instagram(NOW) and calls == []
    speech.write(speech.file(SHARED), {"text": "a song about kites"})
    assert interests.refresh_instagram(NOW) and calls[0].endswith("\n10.0 |  |  | a song about kites")
    # A broken speech folder: the topics come from the descriptions.
    with mock.patch.object(speech, "queue", side_effect=PermissionError("/home/x/paper-speech")):
        calls[:] = []
        with redirect_stderr(io.StringIO()) as err:
            assert interests.refresh_instagram(NOW) and calls[0] == "1.0 | Tides | "
        assert err.getvalue() == "interests: no speech, PermissionError\n"
print("ok")
