"""Scheduled Reels: a small queue in state.json (key "reel_queue") plus the daily gate and publisher.

Instagram's API cannot schedule a Reel, so we do it ourselves: each queue item has a `scheduled_at` time and the
"Scheduled Reels" workflow (fires twice an hour, all day) publishes the next due one.

    python src/reels_queue.py gate      # writes go=true|false to $GITHUB_OUTPUT (stdlib only); waits if a Reel is due soon
    python src/reels_queue.py night     # first part of the wait from the last Reel of the evening to the first of the morning, then `rest`
    python src/reels_queue.py rest      # first half of a long wait (a GitHub job may last only 6 hours), then `gate` takes over
    python src/reels_queue.py publish   # posts the due Reel (dry run unless POSTING_ENABLED=true)
    python src/reels_queue.py check     # asks Instagram to accept every waiting Reel (video, cover, AI label) but does NOT post any
    python src/reels_queue.py status    # prints the queue

Rules (decide() below):
  - an item is due once its scheduled_at (IST) has passed; items go in order
  - GitHub starts only a few of the cron runs, at odd times. A run that finds the next Reel due within MAX_NIGHT_MIN
    waits for that minute (in up to three jobs, `night`, `rest` and `gate`), and after each post the workflow starts a new waiting run, so Reels go out on time
  - a late Reel is not dropped: it goes out at the next daytime run and
    the ones behind it follow MIN_GAP_H apart. Only after MAX_LATE_H hours is it marked "missed" and skipped
  - never posted at night (between 23:30 and 08:30 IST)
  - at least MIN_GAP_H hours after the previous Reel, so a late run can't bunch two together
  - three failed attempts on an item -> it is marked failed and skipped (the workflow opens an issue)
  - spam brake: when Instagram answers a post with SPAM_CODE ("suspected to be spam"), nothing goes out for BRAKE_H hours
The Reel videos live on the orphan branch `reels-media` (<slug>.mp4 + <slug>.jpg) so Instagram can fetch them.
"""
from __future__ import annotations

import json
import os
import sys
import time as clock
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
NIGHT = time(23, 30)
MORNING = time(8, 30)
MAX_LATE_H = 48
MIN_GAP_H = 2
MAX_WAIT_MIN = 335                # a GitHub job may last 6 hours; the gate job stops at 350 minutes
MAX_REST_MIN = 480                # longest wait without the `night` job: `rest` sleeps until GATE_MIN before the Reel, `gate` does the end
GATE_MIN = 300
MAX_NIGHT_MIN = 780               # 21:00 to 09:00 is 12 hours: `night` sleeps until MAX_REST_MIN before the Reel, then `rest` takes over
MAX_ATTEMPTS = 3
SPAM_CODE = "2207051"             # Meta's error table: "the publishing action is suspected to be spam"
BRAKE_H = 24
MEDIA_BRANCH = "reels-media"
STATE_PATH = Path(__file__).resolve().parent.parent / "state" / "state.json"


def _ist(iso: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=IST)).astimezone(IST)


def brake_until(state: dict) -> datetime | None:
    """End of the pause after Instagram's last spam warning (Reel or carousel), or None if there never was one."""
    seen = [d for q in state.get("reel_queue") or [] if SPAM_CODE in str(q.get("last_error", "")) and (d := _ist(q.get("last_error_at", "")))]
    for p in [*(state.get("reel_queue") or []), *(state.get("posted") or [])]:
        if SPAM_CODE in str(p.get("publish_warning", "")) and (d := _ist(p.get("posted_at", ""))):
            seen.append(d)
    return max(seen) + timedelta(hours=BRAKE_H) if seen else None


def decide(state: dict, now: datetime) -> tuple[dict | None, str]:
    """Returns (the queue item to post now, or None, and the reason). May mark stale items "missed"/"failed"."""
    t = now.astimezone(IST)
    queue = state.get("reel_queue") or []
    last = max((d for q in queue if q.get("status") == "posted" and (d := _ist(q.get("posted_at", "")))), default=None)
    for q in queue:
        if q.get("status") != "scheduled":
            continue
        due = _ist(q.get("scheduled_at", ""))
        if due is None:
            return None, f"{q.get('slug')}: bad scheduled_at"
        if due > t:
            return None, f"next Reel '{q['slug']}' is scheduled for {due:%Y-%m-%d %H:%M} IST"
        if q.get("attempts", 0) >= MAX_ATTEMPTS:
            q["status"] = "failed"
            continue
        if t - due > timedelta(hours=MAX_LATE_H):
            q["status"] = "missed"
            continue
        if t.time() > NIGHT or t.time() < MORNING:
            return None, f"night ({t:%H:%M} IST), '{q['slug']}' waits for the morning"
        if (hold := brake_until(state)) and t < hold:
            return None, f"Instagram sent a spam warning, nothing is posted until {hold:%Y-%m-%d %H:%M} IST"
        if last and t - last < timedelta(hours=MIN_GAP_H):
            return None, f"last Reel was posted {last:%H:%M} IST, waiting for the {MIN_GAP_H} h gap"
        return q, f"'{q['slug']}' is due"
    return None, "no Reels scheduled"


def ready_at(state: dict) -> datetime | None:
    """When the next waiting Reel may go out: its time, or MIN_GAP_H after the last one. None if there is none, or at night."""
    queue = state.get("reel_queue") or []
    due = next((_ist(q.get("scheduled_at", "")) for q in queue if q.get("status") == "scheduled"), None)
    if due is None:
        return None
    gaps = [d + timedelta(hours=MIN_GAP_H) for q in queue if q.get("status") == "posted" and (d := _ist(q.get("posted_at", "")))]
    when = max([due, *gaps, *([hold] if (hold := brake_until(state)) else [])])
    return when if MORNING <= when.time() <= NIGHT else None


def _load() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}


def _save(s: dict) -> None:
    STATE_PATH.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _wait_s(state: dict, now: datetime) -> float:
    """Seconds until the next Reel may go out; 0 if one is due now or there is nothing to wait for."""
    when = ready_at(state)
    return max(0.0, (when - now).total_seconds()) if when and decide(state, now)[0] is None else 0.0


def _sleep_until(left_min: int, over_min: int, up_to_min: int) -> int:
    """Sleep until left_min before the next Reel, if it is between over_min and up_to_min away and no earlier run is waiting."""
    wait = 0.0 if os.environ.get("REEL_MODE") in ("post", "check") else _wait_s(_load(), datetime.now(timezone.utc))
    if over_min * 60 < wait <= up_to_min * 60 and os.environ.get("OTHER_WAITING", "0") in ("", "0"):
        print(f"next Reel is {wait / 3600:.1f} h away; resting until {left_min / 60:.1f} h before it", flush=True)
        clock.sleep(wait - left_min * 60)
    else:
        print("no need to rest")
    return 0


def night_cmd() -> int:
    return _sleep_until(MAX_REST_MIN - 5, MAX_REST_MIN, MAX_NIGHT_MIN)      # 5 minutes early, so `rest` surely takes over


def rest_cmd() -> int:
    return _sleep_until(GATE_MIN, MAX_WAIT_MIN, MAX_REST_MIN)


def gate_cmd() -> int:
    state, now = _load(), datetime.now(timezone.utc)
    item, why = decide(state, now)
    if os.environ.get("REEL_MODE") in ("post", "check"):       # a manual run does not look at the clock
        go = any(q.get("status") == "scheduled" for q in state.get("reel_queue", []))
    else:
        wait = _wait_s(state, now)
        if 0 < wait <= MAX_WAIT_MIN * 60:
            if os.environ.get("OTHER_WAITING", "0") not in ("", "0"):
                why += "; an earlier run is already waiting for it"
            else:
                print(f"{why}; waiting until {(now + timedelta(seconds=wait)).astimezone(IST):%H:%M} IST", flush=True)
                clock.sleep(wait + 2)
                item, why = decide(state, datetime.now(timezone.utc))
        go = item is not None
    print(f"go={str(go).lower()}  ({why})")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"go={str(go).lower()}\n")
    return 0


def publish_cmd() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from pipeline import config, publish  # noqa: PLC0415  (needs requests; the gate must not)

    s = _load()
    now = datetime.now(timezone.utc)
    item, why = decide(s, now)
    if item is None and os.environ.get("REEL_MODE") == "post":
        item = next((q for q in s.get("reel_queue", []) if q.get("status") == "scheduled"), None)
        why = "manual run: posting the next scheduled Reel"
    print(why)
    if item is None:
        _save(s)
        return 0
    live = config.env("POSTING_ENABLED").lower() == "true"
    repo = config.env("GITHUB_REPOSITORY")
    base = f"https://raw.githubusercontent.com/{repo}/{MEDIA_BRANCH}/{item['slug']}"
    if not live:
        print(f"DRY RUN: would post {base}.mp4 (set POSTING_ENABLED=true to post for real).")
        return 0
    token, ig_user = config.env("IG_ACCESS_TOKEN"), config.env("IG_USER_ID")
    if not (token and ig_user and repo):
        raise SystemExit("IG_ACCESS_TOKEN, IG_USER_ID and GITHUB_REPOSITORY must be set.")
    item["attempts"] = item.get("attempts", 0) + 1
    _save(s)                                   # count the attempt even if the run dies half way
    try:
        publish.wait_for_urls([f"{base}.mp4"], video=True)
        info = publish.publish_reel(ig_user, token, f"{base}.mp4", item["caption"], f"{base}.jpg",
                                    ai_label=item.get("ai_label", True))
    except Exception as e:  # noqa: BLE001
        item["last_error"], item["last_error_at"] = str(e)[:300], now.isoformat()
        if item["attempts"] >= MAX_ATTEMPTS:
            item["status"] = "failed"
        _save(s)
        print(f"ERROR: {e}")
        return 1
    item.update(info, status="posted", posted_at=now.isoformat())
    item.pop("last_error", None)
    item.pop("last_error_at", None)
    _save(s)
    print(f"Reel published: {info.get('reel_permalink') or info.get('reel_id')}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("posted=true\n")
    return 0


def _fingerprint(q: dict, video_url: str) -> str:
    """Changes when the caption or the video file changes, so only new or changed Reels are checked again."""
    import zlib  # noqa: PLC0415

    import requests  # noqa: PLC0415

    size = requests.head(video_url, timeout=15, allow_redirects=True).headers.get("content-length", "?")
    return f"{zlib.crc32(q['caption'].encode())}-{size}"


def check_cmd() -> int:
    """Everything except the last step: Instagram fetches and accepts each waiting Reel, nothing appears on the page.
    Each Reel is checked once ("accepted" in the queue), and the check stops at Meta's request limit (error 4):
    three full checks in one evening used it up on 30 December 2026."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from pipeline import config, publish  # noqa: PLC0415

    state = _load()
    todo = [q for q in state.get("reel_queue", []) if q.get("status") == "scheduled"]
    good = 0
    for q in todo:
        base = f"https://raw.githubusercontent.com/{config.env('GITHUB_REPOSITORY')}/{MEDIA_BRANCH}/{q['slug']}"
        label = q.get("ai_label", True)
        try:
            publish.wait_for_urls([f"{base}.mp4"], video=True)
            mark = _fingerprint(q, f"{base}.mp4")
            if q.get("accepted") == mark:
                print(f"CHECK OK: '{q['slug']}' was accepted earlier")
                good += 1
                continue
            publish.wait_for_urls([f"{base}.jpg"])
            publish.create_reel(config.env("IG_USER_ID"), config.env("IG_ACCESS_TOKEN"), f"{base}.mp4", q["caption"],
                                f"{base}.jpg", ai_label=label)
        except Exception as e:  # noqa: BLE001
            print(f"CHECK FAILED: {q['slug']}: {str(e)[:300]}")
            if getattr(e, "code", None) == 4:
                print("Meta's request limit is reached: stopping. Try again in an hour; the Reels themselves may be fine.")
                break
            continue
        q["accepted"] = mark
        good += 1
        print(f"CHECK OK: Instagram accepted '{q['slug']}' (AI label: {label})")
    _save(state)
    print(f"{good} of {len(todo)} waiting Reels accepted. Nothing was posted.")
    return 0 if good == len(todo) else 1


def status_cmd() -> int:
    for q in _load().get("reel_queue", []):
        print(f"{q.get('scheduled_at', '?')[:16]}  {q.get('status', '?'):9} {q.get('slug')}  attempts={q.get('attempts', 0)}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    raise SystemExit({"night": night_cmd, "rest": rest_cmd, "gate": gate_cmd, "publish": publish_cmd, "check": check_cmd, "status": status_cmd}[cmd]())
