"""python3 test_speech.py: the reels get a transcript once, a block stops the run, and speech never breaks the topics."""
import io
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

A, B, PHOTO = (f"https://www.instagram.com/p/{x}/" for x in ("AAA", "BBB", "CCC"))
BLOCK = "ERROR: rate-limit reached or login required for https://www.instagram.com/p/AAA/"

# yt-dlp and faster-whisper, replaced: `fail` maps a URL to its error, `downloads` lists the requests.
downloads, fail = [], {}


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
            raise DownloadError(fail[urls[0]])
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


def run(*urls):
    if urls:
        speech.QUEUE.write_text("".join(f"{u}\n" for u in urls))
    downloads[:] = []
    with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
        assert speech.run() == 0
    return out.getvalue() + err.getvalue()


# The queue: the posts without a transcript, strongest first, in a private folder. Each is transcribed once.
assert speech.sync([A, B]) == {} and speech.QUEUE.read_text() == f"{A}\n{B}\n"
assert (speech.FOLDER.stat().st_mode & 0o777) == 0o700
assert run() == "speech: 2 transcribed, 0 failed\n" and downloads == [A, B]
said = speech.sync([A, B, PHOTO])
assert list(said) == [A, B] and said[A].startswith("words about tides x x") and len(said[A]) == speech.MAX_CHARS
assert speech.QUEUE.read_text() == f"{PHOTO}\n" and not list(speech.FOLDER.glob("**/*.m4a"))
assert run(A, B) == "speech: 0 transcribed, 0 failed\n" and downloads == []

# A photo post is done without speech. No message has a URL.
fail[PHOTO] = "ERROR: [Instagram] CCC: There is no video in this post"
assert run(PHOTO) == "speech: 1 transcribed, 0 failed\n" and speech.sync([PHOTO]) == {PHOTO: ""}

# Two new reels that fail in a row stop the run for a day. Older failures, gone or private reels, do not.
reels = [f"https://www.instagram.com/p/R{n}/" for n in range(6)]
fail.update(dict.fromkeys(reels, BLOCK))
log = run(*reels[:4])
assert downloads == reels[:2] and "2 failed" in log and "stopped" in log and "instagram.com" not in log
assert run() == "speech: paused after a block\n"
os.utime(speech.BLOCKED, (time.time() - 25 * 3600,) * 2)
assert "2 failed" in run() and downloads == reels[2:4]  # the two that failed today wait for another day
os.utime(speech.BLOCKED, (time.time() - 25 * 3600,) * 2)
del fail[reels[5]]
with mock.patch.object(speech, "datetime", mock.Mock(now=lambda: datetime(2099, 1, 1))):
    log = run(*reels)
assert downloads == reels and "1 transcribed, 5 failed" in log and "stopped" not in log

# A file older than 40 days goes at the next sync.
os.utime(speech.file(A), (time.time() - 41 * 86400,) * 2)
assert speech.sync([A]) == {} and not speech.file(A).exists()

# The label call gets the transcript, scrubbed and cut, after the caption. Off, the lines stay as before.
NOW = datetime(2026, 12, 1)
reel = instagram.Post("https://www.instagram.com/reel/AAA/?igsh=x", "liked", NOW, "Tides", (), "some.owner")
shared = instagram.Post(B, "shared", NOW, "", (), "")
liked_photo = instagram.Post(PHOTO, "liked", NOW, "Kites", (), "")
speech.file(B).unlink()
speech.write(speech.file(A), {"text": "hi I am SOME.OWNER, ask @a.friend at https://x.example or 012-345 6789 about tides " + "word " * 300})
interests.LABELS = tmp / "labels"
calls = []


def ask(instructions, lines):
    calls.append("\n".join(lines))
    return "How tides shape harbors" if instructions == interests.CAPTION_INSTRUCTIONS else "1"


interests.ask = ask
posts = [reel, shared, liked_photo]
with mock.patch.object(instagram, "fetch", lambda: None), mock.patch.object(instagram, "recent", lambda now: posts):
    os.environ["INSTAGRAM_SPEECH"] = ""
    assert interests.refresh_instagram(NOW) and calls[0] == "1.0 | Tides | \n1.0 | Kites | "  # a shared post without a text has no line
    os.environ["INSTAGRAM_SPEECH"] = "on"
    assert interests.refresh_instagram(NOW) and calls[2].startswith("1.0 | Tides |  | speech: hi I am")
    for private in ("owner", "friend", "x.example", "345"):
        assert private not in calls[2].lower(), private
    assert len(calls[2].splitlines()[0]) < 540 and speech.QUEUE.read_text() == f"{B}\n"  # a liked /p/ post is a photo
    # The same transcripts, or a reel without speech: no call. A new transcript: new labels.
    calls[:] = []
    assert interests.refresh_instagram(NOW) and calls == []
    speech.write(speech.file(B), {"text": ""})
    assert interests.refresh_instagram(NOW) and calls == []
    speech.write(speech.file(B), {"text": "a song about kites"})
    assert interests.refresh_instagram(NOW) and "\n10.0 |  |  | speech: a song about kites\n" in f"{calls[0]}\n"
    # A broken speech folder: the topics come from the descriptions.
    with mock.patch.object(speech, "sync", side_effect=PermissionError("/home/x/paper-speech")):
        calls[:] = []
        with redirect_stderr(io.StringIO()) as err:
            assert interests.refresh_instagram(NOW) and calls[0] == "1.0 | Tides | \n1.0 | Kites | "
        assert err.getvalue() == "interests: no speech, PermissionError\n"
print("ok")
