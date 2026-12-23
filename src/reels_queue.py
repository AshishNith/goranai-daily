"""Scheduled Reels: a small queue in state.json (key "reel_queue") plus the daily gate and publisher.

Instagram's API cannot schedule a Reel, so we do it ourselves: each queue item has a `scheduled_at` time and the
"Scheduled Reels" workflow (fires twice an hour, all day) publishes the next due one.

    python src/reels_queue.py gate      # writes go=true|false to $GITHUB_OUTPUT (stdlib only, starts in seconds)
    python src/reels_queue.py publish   # posts the due Reel (dry run unless POSTING_ENABLED=true)
    python src/reels_queue.py check     # asks Instagram to accept every waiting Reel (video, cover, AI label) but does NOT post any
    python src/reels_queue.py status    # prints the queue

Rules (decide() below):
  - an item is due once its scheduled_at (IST) has passed; items go in order
  - GitHub cron starts 5 to 8 hours late, so a late Reel is not dropped: it goes out at the next daytime run and
    the ones behind it follow MIN_GAP_H apart. Only after MAX_LATE_H hours is it marked "missed" and skipped
  - never posted at night (between 23:30 and 08:30 IST)
  - at least MIN_GAP_H hours after the previous Reel, so a late run can't bunch two together
  - three failed attempts on an item -> it is marked failed and skipped (the workflow opens an issue)
The Reel videos live on the orphan branch `reels-media` (<slug>.mp4 + <slug>.jpg) so Instagram can fetch them.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
NIGHT = time(23, 30)
MORNING = time(8, 30)
MAX_LATE_H = 48
MIN_GAP_H = 6
MAX_ATTEMPTS = 3
MEDIA_BRANCH = "reels-media"
STATE_PATH = Path(__file__).resolve().parent.parent / "state" / "state.json"


def _ist(iso: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=IST)).astimezone(IST)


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
        if last and t - last < timedelta(hours=MIN_GAP_H):
            return None, f"last Reel was posted {last:%H:%M} IST, waiting for the {MIN_GAP_H} h gap"
        return q, f"'{q['slug']}' is due"
    return None, "no Reels scheduled"


def _load() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}


def _save(s: dict) -> None:
    STATE_PATH.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def gate_cmd() -> int:
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    item, why = decide(_load(), datetime.now(timezone.utc))
    go = item is not None or (manual and any(q.get("status") == "scheduled" for q in _load().get("reel_queue", [])))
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
    if item is None and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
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
        item["last_error"] = str(e)[:300]
        if item["attempts"] >= MAX_ATTEMPTS:
            item["status"] = "failed"
        _save(s)
        print(f"ERROR: {e}")
        return 1
    item.update(info, status="posted", posted_at=now.isoformat())
    item.pop("last_error", None)
    _save(s)
    print(f"Reel published: {info.get('reel_permalink') or info.get('reel_id')}")
    return 0


def check_cmd() -> int:
    """Everything except the last step: Instagram fetches and accepts each waiting Reel, nothing appears on the page."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    from pipeline import config, publish  # noqa: PLC0415

    def one(q: dict) -> bool:
        base = f"https://raw.githubusercontent.com/{config.env('GITHUB_REPOSITORY')}/{MEDIA_BRANCH}/{q['slug']}"
        label = q.get("ai_label", True)
        try:
            publish.wait_for_urls([f"{base}.mp4"], video=True)
            publish.wait_for_urls([f"{base}.jpg"])
            publish.create_reel(config.env("IG_USER_ID"), config.env("IG_ACCESS_TOKEN"), f"{base}.mp4", q["caption"],
                                f"{base}.jpg", ai_label=label)
        except Exception as e:  # noqa: BLE001
            print(f"CHECK FAILED: {q['slug']}: {str(e)[:300]}")
            return False
        print(f"CHECK OK: Instagram accepted '{q['slug']}' (AI label: {label})")
        return True

    todo = [q for q in _load().get("reel_queue", []) if q.get("status") == "scheduled"]
    with ThreadPoolExecutor(3) as pool:
        good = sum(pool.map(one, todo))
    print(f"{good} of {len(todo)} waiting Reels accepted. Nothing was posted.")
    return 0 if good == len(todo) else 1


def status_cmd() -> int:
    for q in _load().get("reel_queue", []):
        print(f"{q.get('scheduled_at', '?')[:16]}  {q.get('status', '?'):9} {q.get('slug')}  attempts={q.get('attempts', 0)}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    raise SystemExit({"gate": gate_cmd, "publish": publish_cmd, "check": check_cmd, "status": status_cmd}[cmd]())
