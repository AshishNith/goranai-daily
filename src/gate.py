"""Decide whether this scheduled run should post today. Standard library only, so it starts in seconds.

GitHub's cron starts a run 5 to 8 hours late and sometimes skips one. So the workflow fires twice an hour, all day,
and this gate lets exactly one of them through:

  - PAUSED since 30 Dec 2026: Instagram answered the last two carousels with a spam warning, they brought no followers,
    and the page now posts up to five Reels a day. Set PAUSED = False to bring them back
  - only on POST_DAYS (three carousels a week; the Reels bring the reach)
  - not before 20:30 IST (well clear of the 18:00 Reel), and not after 23:30 IST (never post at night for "today")
  - a run that comes up to MAX_WAIT_MIN early waits for 20:30, one run at a time. The post job then looks at the
    newest state again (ONE_A_DAY in src/run.py), so two runs can never post twice
  - "today" is the India date, so the weekday format (news / repo / tool / tips) matches what the audience sees
  - already posted today, or (in dry-run mode) already prepared today -> stop
  - three failed attempts today -> stop, the bot has already opened an issue
  - a half-finished live post (made, but not yet published) -> go, so it is retried

Manual runs (workflow_dispatch) skip the gate and always go, unless `scheduled` is ticked. A manual test run (GATE_CHECK=true) shows what the gate
would decide for a scheduled run.

Usage: python src/gate.py   (reads state/state.json; writes go=true|false to $GITHUB_OUTPUT)
"""
from __future__ import annotations

import json
import os
import sys
import time as clock
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
PAUSED = True                     # no scheduled carousels; a manual run still works
POST_DAYS = {0, 3, 6}             # Monday, Thursday, Sunday (India); same days as SCHEDULE in pipeline/config.py
WINDOW_START = time(20, 30)       # IST
WINDOW_END = time(23, 30)         # IST
MAX_FAILED_ATTEMPTS = 3
MAX_WAIT_MIN = 335                # a GitHub job may last 6 hours; the gate job stops at 350 minutes


def _ist(iso: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(IST)


def decide(state: dict, now: datetime, live: bool, manual: bool = False) -> tuple[bool, str]:
    if manual:
        return True, "manual run"
    if PAUSED:
        return False, "carousels are paused"
    t = now.astimezone(IST)
    today = t.date()
    if today.weekday() not in POST_DAYS:
        return False, f"no carousel on a {t:%A}"
    if t.time() < WINDOW_START:
        return False, f"too early ({t:%H:%M} IST, posting window opens {WINDOW_START:%H:%M})"
    if t.time() > WINDOW_END:
        return False, f"too late ({t:%H:%M} IST); today's window has closed"

    on_day = lambda iso: (d := _ist(iso)) is not None and d.date() == today  # noqa: E731
    if any(on_day(p.get("posted_at", "")) for p in state.get("posted", [])):
        return False, "already posted today"

    runs = [r for r in state.get("runs", []) if on_day(r.get("at", ""))]
    pending = state.get("pending")
    if live and pending and pending.get("status") == "generated":
        return True, "a generated post is waiting to be published"
    if not live and any(r.get("type") == "generate" and r.get("status") in ("generated", "skipped") for r in runs):
        return False, "dry run for today is already done"
    if live and any(r.get("type") == "generate" and r.get("status") == "skipped" for r in runs):
        return False, "today was skipped: no suitable topic"
    failed = sum(1 for r in runs if r.get("type") == "generate" and r.get("status") in ("rejected", "error"))
    if failed >= MAX_FAILED_ATTEMPTS:
        return False, f"{failed} failed attempts today; not retrying again"
    return True, f"no post yet for {today} ({t:%H:%M} IST)"


def wait_s(state: dict, now: datetime, live: bool) -> float:
    """Seconds until today's window opens, or 0 if it is open, too far away, or nothing would be posted then."""
    opens = datetime.combine(now.astimezone(IST).date(), WINDOW_START, IST)
    wait = (opens - now).total_seconds()
    return wait if 0 < wait <= MAX_WAIT_MIN * 60 and decide(state, opens, live)[0] else 0.0


def main() -> int:
    path = Path(__file__).resolve().parent.parent / "state" / "state.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    check = os.environ.get("GATE_CHECK") == "true"
    manual = os.environ.get("GITHUB_EVENT_NAME", "") == "workflow_dispatch" and not check and os.environ.get("GATE_SCHEDULED") != "true"
    live = os.environ.get("POSTING_ENABLED", "").strip().lower() == "true"
    now = datetime.now(timezone.utc)
    go, why = decide(state, now, live, manual)
    wait = 0.0 if go or check else wait_s(state, now, live)
    if wait and os.environ.get("OTHER_WAITING", "0") not in ("", "0"):
        why += "; an earlier run is already waiting"
    elif wait:
        print(f"gate: {why}; waiting for {WINDOW_START:%H:%M} IST", flush=True)
        clock.sleep(wait + 2)
        go, why = decide(state, datetime.now(timezone.utc), live)
    print(f"gate: {'GO' if go else 'STOP'} - {why}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"go={'true' if go else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
