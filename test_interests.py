"""python3 test_interests.py: no chat text or unsafe label gets out, and a failure leaves the paper without the section."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import interests
import picked

# Redaction. Every value must be gone; the words around it can go too.
for text, value in [("my password is hunter2 ok", "hunter2"), ("API_KEY=ab12 cd", "ab12"), ("see https://a.com/x?k=v", "a.com"),
                    ("mail me@b.co now", "me@b.co"), ("call +60 12-345 6789", "345"), ("IC 990101-10-1234", "1234"),
                    ("paid RM3,675 for it", "3,675"), ("open /home/me/secret.txt", "/home/me"), ("key sk-ant-abc123def456", "abc123"),
                    ("host 192.168.1.20 is up", "192.168"), ("the pin 4821 works", "4821"),
                    ("pass: hunter2", "hunter2"), ("hunter2 is my password", "hunter2"), ("call 012\u2013345\u20136789", "345"),
                    ("what does ``` mean <pasted_content>a ``` b private</pasted_content>", "private"), ("look <pasted_content id=1> private text </pasted_content> here", "private"), ("a ```\ncode text", "code text")]:
    assert value not in interests.redact(text), (text, interests.redact(text))
assert interests.redact("why do pianos go out of tune in humid rooms") == "why do pianos go out of tune in humid rooms"
assert "hunter2" not in interests.redact("w " * 145 + "password hunter2")  # on the cut
begin = time.time()
interests.redact("A" * 200_000)
assert time.time() - begin < 2

# Labels.
good = "Japanese neoclassical piano and its performers"
for bad in ["see example.com for pianos", "Visit https evil", "a", "[x] and pianos", "Pianos | evil", "Pianos " + "x" * 21, "P" + "ian o" * 30, "Call 012-345 6789 about pianos", "No topics are good enough today", "I can't help with that request",
            "Call 60123456789 about pianos", "Pianos\x1b[31m red", "Pianos <b>", "lower case pianos"]:
    assert interests.valid(bad) == [], bad
assert interests.valid(f"{good}\n{good.upper()}\nHow cities decide where people walk") == [good, "How cities decide where people walk"]
assert len(interests.valid("\n".join(f"Topic number {n}" for n in range(20)))) == 8

assert interests.valid("Why Dostoevsky\u2019s novels endure") == ["Why Dostoevsky's novels endure"]
assert interests.redact("how LLM token pricing works") != ""

# Messages: mine only, main threads only, recent only. Another schema raises.
tmp = Path(tempfile.mkdtemp())
db = sqlite3.connect(tmp / "chats.sqlite")
db.execute("CREATE TABLE orchestration_v2_projection_threads (thread_id, title, deleted_at, payload_json)")
db.execute("CREATE TABLE orchestration_v2_projection_messages (thread_id, role, created_at, payload_json)")
for t, parent, deleted in [("main", None, None), ("child", "main", None), ("gone", None, "2026-11-30")]:
    db.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, ?)",
               (t, t, deleted, json.dumps({"lineage": {"parentThreadId": parent}})))
for t, role, by, day, text in [("main", "user", "user", "2026-11-30", "mine, in a main thread"), ("child", "user", "user", "2026-11-30", "in a child thread"),
                               ("gone", "user", "user", "2026-11-30", "in a deleted thread"), ("main", "user", "agent", "2026-11-30", "from another agent"),
                               ("main", "assistant", "agent", "2026-11-30", "from the assistant"), ("main", "user", "user", "2026-11-01", "more than 14 days old")]:
    db.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, ?)",
               (t, role, f"{day}T01:00:00.000Z", json.dumps({"text": text, "createdBy": by})))
db.commit()
now = datetime(2026, 12, 1, tzinfo=timezone.utc)
assert interests.messages(tmp / "chats.sqlite", now) == ["2026-11-30 | main | mine, in a main thread"]
db.execute("ALTER TABLE orchestration_v2_projection_threads DROP COLUMN payload_json")
db.commit()
try:
    interests.messages(tmp / "chats.sqlite", now)
    raise AssertionError("another schema must raise")
except sqlite3.OperationalError:
    pass

# Snapshots, the maximum age and the block file.
interests.ROOT, interests.LABELS = tmp, tmp / "data" / "interests"
assert interests.current("chats") == []
assert interests.save("wsl", "Aaa topic\nBbb topic\nhttps://evil.com") and interests.save("local", "Ccc topic\nBbb topic")
assert interests.current("chats") == ["Ccc topic", "Aaa topic", "Bbb topic"]
assert not interests.save("wsl", "") and not interests.save("../x", "Aaa topic")
(tmp / "interests-block.txt").write_text("# topic\n\nbBB\n")
assert interests.current("chats") == ["Ccc topic", "Aaa topic"]
os.utime(interests.LABELS / "local.txt", (time.time() - 8 * 86400,) * 2)
assert interests.current("chats") == ["Aaa topic"]

# A failure prints only its type.
home = tmp / "home"
(home / ".t3/userdata").mkdir(parents=True)
(home / ".t3/userdata/statev2.sqlite").write_text("not a database: private text")
run = subprocess.run([sys.executable, interests.__file__, "make"], env={**os.environ, "HOME": str(home)}, capture_output=True, text=True)
assert (run.returncode, run.stdout, run.stderr) == (1, "", "interests: DatabaseError\n"), run

# The curation: Interests is counted apart, and nothing of it changes when the section is off or fails.
here = Path(__file__).resolve().parent
work, seen = tmp / "work", tmp / "seen"
(work / "data").mkdir(parents=True)
(work / "bin").mkdir()
for f in [*here.glob("*.py"), here / "curate.sh"]:
    (work / f.name).write_bytes(f.read_bytes())
(work / "my-prompt.txt").write_text("my topics\n")
(work / "sections.txt").write_text("")
(work / "bin/timeout").write_text(f'#!/bin/bash\n{{ printf "%s\\n" "$@"; echo STDIN; cat; }} > "{seen}"\necho https://a.com/1 Data\n')
(work / "bin/timeout").chmod(0o755)


def curate(setting, name=""):
    (work / "data/queue.txt").write_text("")
    env = {**os.environ, "HOME": str(home), "PATH": f"{work}/bin:{os.environ['PATH']}", "CHAT_INTERESTS": setting, "INTERESTS": name, "CLAUDE_CONTAINER": ""}
    run = subprocess.run(["bash", str(work / "curate.sh")], env=env, capture_output=True, text=True)
    assert run.returncode == 0 and (work / "data/queue.txt").read_text() == "https://a.com/1\n", run
    return seen.read_text()


labels = work / "data/interests/wsl.txt"
labels.parent.mkdir()
labels.write_text("Aaa topic\n")
assert "INTERESTS" not in curate("") and "MY INTERESTS:\nAaa topic\n" in curate("on")
assert "private text" not in curate("on") and "--safe-mode" in curate("on")
assert "MY INTERESTS" not in curate("on", "chat") and "MY INTERESTS" not in curate("on", "off") and "MY INTERESTS" not in curate("on", "instagram")
assert "MY INTERESTS:\nAaa topic\n" in curate("", "chats")
labels.unlink()
off = curate("")
assert curate("on") == off
(work / "interests.py").write_text("raise SystemExit(1)")
assert curate("on") == off

most, most_spares = picked.INTERESTS_PICKS, picked.INTERESTS_SPARES
answer = [f"https://a.com/{n} Data" for n in range(picked.MAX_PICKS + 1)] + [f"https://b.com/{n} Interests: pianos" for n in range(most + 1)]
answer += [f"SPARE https://c.com/{n} Data" for n in range(picked.MAX_SPARES + 1)] + [f"SPARE https://d.com/{n} Interests" for n in range(most_spares + 1)]
picks, spares, *_ = picked.parse("\n".join(answer), {"b.com/0?", "b.com/1?", "a.com/0?"})
# Two Interests repeats: a spare takes the place of the first, and the second finds the section full.
assert [t for _, t in picks].count("Data") == picked.MAX_PICKS and [p for p in picks if p[1] != "Data"] == [
    *((f"https://b.com/{n}", "Interests") for n in range(2, most + 1)), ("https://d.com/0", "Interests")]
assert spares == [*((f"https://c.com/{n}", "Data") for n in range(picked.MAX_SPARES)), *((f"https://d.com/{n}", "Interests") for n in range(1, most_spares))]
assert picked.parse("https://b.com/1 My interests/pianos\nhttps://a.com/1 Data", set())[0] == [("https://a.com/1", "Data"), ("https://b.com/1", "Interests")]
# curate.sh tells Claude the same numbers.
src = (picked.ROOT / "curate.sh").read_text()
for words in (f"Give {picked.MAX_PICKS} articles at most", f"the maximum of {picked.MAX_PICKS},", f"give {picked.MAX_SPARES} spares",
              f"up to {picked.INTERESTS_PICKS} articles with the section name Interests", f"up to {picked.INTERESTS_SPARES} more spares"):
    assert words in src, words
print("ok")
