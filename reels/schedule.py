"""Prepare the Reels for posting and put them in the schedule.

    python reels/schedule.py finalize [slug ...]      # re-encode reels/out/*.mp4 -> reels/final/ (smaller, Instagram-friendly)
    python reels/schedule.py add specs-batch-2.json   # add a batch whose items carry their own scheduled_at (posted ones are never touched)
    python reels/schedule.py move <slug> 2026-12-29T20:00  # give one unposted Reel a new time (IST)
    python reels/schedule.py drop <slug> [slug ...]   # keep these unposted Reels off the page (move brings one back)
    python reels/schedule.py queue --start 2026-12-22 [--force] # write the queue into state/state.json (12:00 and 18:00 IST, two a day)
    python reels/schedule.py push-media               # force-push reels/final/* to the orphan branch `reels-media`

Nothing here posts anything; posting is done by .github/workflows/reels.yml via src/reels_queue.py.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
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


COVER_AT = {x["slug"]: x.get("cover_at", 0.9) for f in sorted(ROOT.glob("specs*.json"))
            for x in json.loads(f.read_text(encoding="utf-8"))}     # which second of the video is the cover


def finalize(slugs: list[str]) -> None:
    (ROOT / "final").mkdir(exist_ok=True)
    for slug in slugs or ORDER:
        src = ROOT / "out" / f"{slug}.mp4"
        if not src.exists():
            print(f"missing {src}")
            continue
        dst = ROOT / "final" / f"{slug}.mp4"
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(src), "-c:v", "libx264", "-preset", "slow", "-crf", "22",
                        "-maxrate", "6M", "-bufsize", "12M", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "160k",
                        "-movflags", "+faststart", str(dst)], check=True)
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", str(COVER_AT.get(slug, 0.9)), "-i", str(dst), "-frames:v", "1", "-q:v", "2",
                        str(ROOT / "final" / f"{slug}.jpg")], check=True)
        print(f"{slug}: {src.stat().st_size / 1e6:.1f} MB -> {dst.stat().st_size / 1e6:.1f} MB")


SLOTS = [(12, 0), (18, 0)]         # IST: one at noon, one in the evening


def queue(start: str, force: bool = False) -> None:
    """Write the schedule. With force, unposted items are re-timed (posted ones are never touched)."""
    s = json.loads(STATE.read_text(encoding="utf-8"))
    q = s.setdefault("reel_queue", [])
    specs = {x["slug"]: x for x in SPECS}
    keep = [x for x in q if x["status"] in ("posted", "dropped")]
    todo = [x for x in q if x["status"] not in ("posted", "dropped") and x["slug"] in ORDER]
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


def _save_sorted(s: dict) -> None:
    s["reel_queue"].sort(key=lambda x: datetime.fromisoformat(x["scheduled_at"]))     # the poster walks the queue in order
    STATE.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for x in s["reel_queue"]:
        print(x["scheduled_at"][:16], x["status"], x["slug"])


def add(spec_file: str) -> None:
    s = json.loads(STATE.read_text(encoding="utf-8"))
    q = s.setdefault("reel_queue", [])
    have = {x["slug"]: x for x in q}
    for x in json.loads((ROOT / spec_file).read_text(encoding="utf-8")):
        item = {k: x[k] for k in ("slug", "title", "caption", "scheduled_at")} | {"ai_label": True}
        if x["slug"] not in have:
            q.append(item | {"status": "scheduled", "attempts": 0})
        elif have[x["slug"]]["status"] != "posted":
            have[x["slug"]].update(item)
    _save_sorted(s)


def move(slug: str, when: str) -> None:
    s = json.loads(STATE.read_text(encoding="utf-8"))
    x = next(x for x in s["reel_queue"] if x["slug"] == slug)
    if x["status"] == "posted":
        raise SystemExit(f"{slug} is already posted")
    x.update(scheduled_at=datetime.fromisoformat(when).replace(tzinfo=IST).isoformat(), status="scheduled", attempts=0)
    _save_sorted(s)


def drop(slugs: list[str]) -> None:
    s = json.loads(STATE.read_text(encoding="utf-8"))
    items = {x["slug"]: x for x in s["reel_queue"]}
    for slug in slugs:
        if items[slug]["status"] == "posted":
            raise SystemExit(f"{slug} is already posted")
        items[slug]["status"] = "dropped"
    _save_sorted(s)


def push_media() -> None:
    remote = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=True, cwd=ROOT).stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for f in (ROOT / "final").glob("*"):
            if f.suffix in (".mp4", ".jpg"):
                shutil.copy(f, d / f.name)
        def run(*a: str, tries: int = 1) -> None:
            for n in range(tries):
                r = subprocess.run(["git", *a], cwd=d, capture_output=True, text=True)
                if r.returncode == 0:
                    return
                print(f"git {a[0]} failed ({n + 1}/{tries}): {r.stderr.strip()[-400:]}", flush=True)
                time.sleep(15 if n + 1 < tries else 0)
            raise SystemExit(1)

        run("init", "-q", "-b", "reels-media")
        run("config", "user.name", "goranai-daily-bot")
        run("config", "user.email", "bot@users.noreply.github.com")
        run("add", "-A")
        run("commit", "-q", "-m", "Reels media")
        run("-c", "http.postBuffer=524288000", "push", "-q", "-f", remote, "reels-media:reels-media", tries=3)
    print("pushed reels-media")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "finalize":
        finalize(sys.argv[2:])
    elif cmd == "add":
        add(sys.argv[2])
    elif cmd == "move":
        move(sys.argv[2], sys.argv[3])
    elif cmd == "drop":
        drop(sys.argv[2:])
    elif cmd == "queue":
        queue(sys.argv[sys.argv.index("--start") + 1] if "--start" in sys.argv else "2026-12-22", "--force" in sys.argv)
    elif cmd == "push-media":
        push_media()
    else:
        print(__doc__)
