#!/usr/bin/env python3
"""What is said in the reels that count for the Interests topics (INSTAGRAM_SPEECH=on in .env).

The build (interests.py) calls sync: it writes the reels without a transcript to queue.txt, and uses the transcripts
that exist. speech.sh runs this file from its own timer, in the paper-speech container: it downloads the audio of each
reel in the queue, without a login, transcribes it on this machine and deletes it. So the build never waits for it.
One file for each post in ~/paper-speech, outside data/ for the same reason as ~/paper-instagram: the links and
transcripts are private, so no message or log has them.
"""
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

FOLDER = Path(os.environ.get("SPEECH_FOLDER") or Path.home() / "paper-speech")
QUEUE = FOLDER / "queue.txt"
BLOCKED = FOLDER / "blocked"
KEEP_DAYS, TRIES = 40, 3
MAX_CHARS = 500  # of a transcript
MAX_SECONDS = 50 * 60  # of one run: the timer starts one each hour
PAUSE, BLOCK_PAUSE = 5, 24 * 3600
MAX_FAILS = 2  # new reels in a row: Instagram blocks, so stop


def file(url: str) -> Path:
    return FOLDER / f"{hashlib.sha256(url.encode()).hexdigest()[:20]}.json"


def load(path: Path) -> dict:
    """{} when there is no readable file."""
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write(path: Path, data: dict):
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)  # the container can write here, so not through a link that it made
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def sync(urls: list[str]) -> dict[str, str]:
    """Canonical URLs, strongest first. Queues those without a transcript and returns the others. "" is no speech."""
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    FOLDER.chmod(0o700)
    for path in FOLDER.iterdir():
        try:
            if time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                path.unlink()
        except OSError:
            pass
    said = {url: str(data["text"]) for url in urls if "text" in (data := load(file(url)))}
    tmp = QUEUE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    tmp.write_text("".join(f"{u}\n" for u in urls if u not in said))
    tmp.replace(QUEUE)
    return said


class Quiet:
    """yt-dlp would print the URL in its messages."""

    def debug(self, msg):
        pass

    info = warning = error = debug


def transcribe(url: str, model) -> str:
    """Audio only and no login. The audio is deleted at once. Raises when the download fails."""
    import yt_dlp

    with tempfile.TemporaryDirectory() as folder:
        options = {"format": "bestaudio", "outtmpl": f"{folder}/audio.%(ext)s", "quiet": True, "no_warnings": True,
                   "noprogress": True, "noplaylist": True, "max_filesize": 50_000_000, "cachedir": False, "logger": Quiet()}
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.download([url])
        except yt_dlp.utils.DownloadError as e:
            if "there is no video in this post" in str(e).lower():  # a photo post that was shared
                return ""
            raise
        audio = next(Path(folder).iterdir(), None)
        if audio is None:  # over max_filesize
            raise ValueError("no audio")
        # Stop at enough text, so a long video costs little more than a short one.
        segments, _ = model.transcribe(str(audio), vad_filter=True, beam_size=1)
        text = ""
        for segment in segments:
            text += segment.text
            if len(text) >= MAX_CHARS:
                break
        return " ".join(text.split())[:MAX_CHARS]


def run() -> int:
    if not QUEUE.exists():
        return 0
    if BLOCKED.exists() and time.time() - BLOCKED.stat().st_mtime < BLOCK_PAUSE:
        print("speech: paused after a block")
        return 0
    today = f"{datetime.now():%F}"
    end = time.monotonic() + MAX_SECONDS
    model, done, failed, fails = None, 0, 0, 0
    for url in QUEUE.read_text().split():
        path = file(url)
        data = load(path)
        tries = data.get("tries", 0)
        if "text" in data or tries >= TRIES or data.get("tried") == today:
            continue
        if time.monotonic() > end:
            break
        if model is None:
            from faster_whisper import WhisperModel
            model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
        elif done or failed:
            time.sleep(PAUSE)
        write(path, {"tries": tries + 1, "tried": today})  # first, so that a crash here also counts
        try:
            write(path, {"text": transcribe(url, model)})
            done, fails = done + 1, 0
        except Exception as e:  # its text can have the URL
            failed += 1
            print(f"speech: a reel failed, {type(e).__name__}", file=sys.stderr)
            # A reel that failed before can be gone or private: only new ones show a block.
            fails = fails + 1 if not tries else fails
            if fails >= MAX_FAILS:
                BLOCKED.touch()
                print("speech: stopped, Instagram can be blocking", file=sys.stderr)
                break
    print(f"speech: {done} transcribed, {failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(run())
