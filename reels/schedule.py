"""Prepare the Reels for posting and put them in the schedule.

    python reels/schedule.py finalize                 # re-encode reels/out/*.mp4 -> reels/final/ (smaller, Instagram-friendly)
    python reels/schedule.py queue --start 2026-12-22 [--force] # write the queue into state/state.json (09:00 and 20:00 IST, two a day)
    python reels/schedule.py push-media               # force-push reels/final/* to the orphan branch `reels-media`

Nothing here posts anything; posting is done by .github/workflows/reels.yml via src/reels_queue.py.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "src"))
from pipeline import reel as _reel  # noqa: E402
from reels_queue import IST  # noqa: E402

FFMPEG = _reel.ffmpeg_path()
STATE = ROOT.parent / "state" / "state.json"
SPECS = json.loads((ROOT / "specs.json").read_text(encoding="utf-8"))
ORDER = ["ask-first", "ollama-free", "catch-ai-lies", "quiz-me", "job-gaps"]


def finalize() -> None:
    (ROOT / "final").mkdir(exist_ok=True)
    for slug in ORDER:
        src = ROOT / "out" / f"{slug}.mp4"
        if not src.exists():
            print(f"missing {src}")
            continue
        dst = ROOT / "final" / f"{slug}.mp4"
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(src), "-c:v", "libx264", "-preset", "slow", "-crf", "22",
                        "-maxrate", "6M", "-bufsize", "12M", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "160k",
                        "-movflags", "+faststart", str(dst)], check=True)
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", "0.9", "-i", str(dst), "-frames:v", "1", "-q:v", "2",
                        str(ROOT / "final" / f"{slug}.jpg")], check=True)
        print(f"{slug}: {src.stat().st_size / 1e6:.1f} MB -> {dst.stat().st_size / 1e6:.1f} MB")


SLOTS = [(9, 0), (20, 0)]          # IST: one in the morning, one in the evening


def queue(start: str, force: bool = False) -> None:
    """Write the schedule. With force, unposted items are re-timed (posted ones are never touched)."""
    s = json.loads(STATE.read_text(encoding="utf-8"))
    q = s.setdefault("reel_queue", [])
    specs = {x["slug"]: x for x in SPECS}
    keep = [x for x in q if x["status"] == "posted"]
    todo = [x for x in q if x["status"] != "posted" and x["slug"] in ORDER]
    have = {x["slug"] for x in q}
    if not force:
        keep, todo = q, []
    new = [specs_item for specs_item in ORDER if specs_item not in have or any(t["slug"] == specs_item for t in todo)]
    day = datetime.fromisoformat(start).replace(tzinfo=IST)
    out = list(keep)
    for n, slug in enumerate(new):
        d = day + timedelta(days=n // len(SLOTS))
        h, m = SLOTS[n % len(SLOTS)]
        out.append({"slug": slug, "title": specs[slug]["title"], "caption": specs[slug]["caption"],
                    "scheduled_at": d.replace(hour=h, minute=m).isoformat(), "status": "scheduled", "attempts": 0})
    s["reel_queue"] = out
    STATE.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for x in out:
        print(x["scheduled_at"][:16], x["status"], x["slug"])


def push_media() -> None:
    remote = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=True, cwd=ROOT).stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for f in (ROOT / "final").glob("*"):
            if f.suffix in (".mp4", ".jpg"):
                shutil.copy(f, d / f.name)
        run = lambda *a: subprocess.run(["git", *a], cwd=d, check=True, capture_output=True, text=True)  # noqa: E731
        run("init", "-q", "-b", "reels-media")
        run("config", "user.name", "goranai-daily-bot")
        run("config", "user.email", "bot@users.noreply.github.com")
        run("add", "-A")
        run("commit", "-q", "-m", "Reels media")
        run("push", "-q", "-f", remote, "reels-media:reels-media")
    print("pushed reels-media")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "finalize":
        finalize()
    elif cmd == "queue":
        queue(sys.argv[sys.argv.index("--start") + 1] if "--start" in sys.argv else "2026-12-22", "--force" in sys.argv)
    elif cmd == "push-media":
        push_media()
    else:
        print(__doc__)
