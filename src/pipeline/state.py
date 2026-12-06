"""state.json: what we posted, what we have seen, design stats. Committed to the repo by the workflow."""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

from . import config

EMPTY = {"posted": [], "seen": {}, "pending": None, "failures": 0}


def now() -> datetime:
    return datetime.now(timezone.utc)


def load() -> dict:
    if config.STATE_PATH.exists():
        s = json.loads(config.STATE_PATH.read_text(encoding="utf-8"))
        for k, v in EMPTY.items():
            s.setdefault(k, json.loads(json.dumps(v)))
        return s
    return json.loads(json.dumps(EMPTY))


def save(s: dict) -> None:
    cutoff = (now() - timedelta(days=config.DEDUPE_DAYS)).isoformat()
    s["seen"] = {k: v for k, v in s["seen"].items() if v >= cutoff}
    config.STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.STATE_PATH.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def mark_seen(s: dict, *keys: str) -> None:
    for k in keys:
        s["seen"][k] = now().isoformat()


def design_stats(s: dict) -> dict[str, dict]:
    """Per design: number of posts and mean save-rate (saves / reach) over posts that have insights."""
    stats = {d: {"posts": 0, "measured": 0, "save_rate": 0.0} for d in config.DESIGNS}
    for p in s["posted"]:
        d = p.get("design")
        if d not in stats:
            continue
        stats[d]["posts"] += 1
        m = p.get("metrics") or {}
        if m.get("reach"):
            stats[d]["measured"] += 1
            stats[d]["save_rate"] += (m.get("saved", 0) + m.get("shares", 0)) / m["reach"]
    for st in stats.values():
        if st["measured"]:
            st["save_rate"] /= st["measured"]
    return stats


def choose_design(s: dict, seed: str) -> str:
    """Round-robin until every design has 3 measured posts, then mostly the leader, sometimes explore."""
    if config.DEFAULT_DESIGN in config.DESIGNS:
        return config.DEFAULT_DESIGN
    stats = design_stats(s)
    needy = [d for d in config.DESIGNS if stats[d]["posts"] < 3]
    if needy:
        return min(needy, key=lambda d: (stats[d]["posts"], config.DESIGNS.index(d)))
    rng = random.Random(seed)
    measured = [d for d in config.DESIGNS if stats[d]["measured"] >= 3]
    if measured and rng.random() > config.EXPLORE_RATE:
        return max(measured, key=lambda d: stats[d]["save_rate"])
    return min(config.DESIGNS, key=lambda d: stats[d]["posts"])
