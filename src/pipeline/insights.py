"""Pull post metrics from Instagram and summarise which design / hook style earns the most saves + shares."""
from __future__ import annotations

from datetime import datetime, timedelta

from . import config, publish, state as st


def refresh_metrics(s: dict, token: str) -> int:
    n = 0
    cutoff = st.now() - timedelta(days=30)
    for p in s["posted"]:
        if not p.get("media_id"):
            continue
        posted = datetime.fromisoformat(p["posted_at"])
        if posted < cutoff or st.now() - posted < timedelta(hours=20):
            continue
        m = publish.media_insights(p["media_id"], token)
        err = m.pop("_error", None)
        if err:
            s.setdefault("meta", {})["insights_error"] = err
        if m:
            p["metrics"] = {**m, "fetched_at": st.now().isoformat()}
            n += 1
    return n


def report(s: dict, account: dict | None = None) -> str:
    lines = ["# GoRan AI Daily: insights", "", f"_Updated {st.now():%Y-%m-%d %H:%M} UTC_", ""]
    if account:
        lines += [f"Followers: **{account.get('followers_count', '?')}** · Posts: **{account.get('media_count', '?')}**", ""]
    lines += ["## Design leaderboard (save+share rate = (saves+shares)/reach)", "",
              "| Design | Posts | Measured | Save+share rate |", "|---|---|---|---|"]
    stats = st.design_stats(s)
    for d, v in sorted(stats.items(), key=lambda kv: -kv[1]["save_rate"]):
        lines.append(f"| {d} | {v['posts']} | {v['measured']} | {v['save_rate'] * 100:.2f}% |")
    by_style: dict[str, list[float]] = {}
    by_fmt: dict[str, list[float]] = {}
    for p in s["posted"]:
        m = p.get("metrics") or {}
        if m.get("reach"):
            rate = (m.get("saved", 0) + m.get("shares", 0)) / m["reach"]
            by_style.setdefault(p.get("hook_style", "?"), []).append(rate)
            by_fmt.setdefault(p.get("format", "?"), []).append(rate)
    for title, grp in (("Hook style", by_style), ("Format", by_fmt)):
        lines += ["", f"## {title}", "", f"| {title} | Posts | Save+share rate |", "|---|---|---|"]
        for k, v in sorted(grp.items(), key=lambda kv: -sum(kv[1]) / len(kv[1])):
            lines.append(f"| {k} | {len(v)} | {sum(v) / len(v) * 100:.2f}% |")
    lines += ["", "## Recent posts", "", "| Date | Format | Design | Hook | Reach | Saves | Shares | Likes |", "|---|---|---|---|---|---|---|---|"]
    for p in reversed(s["posted"][-20:]):
        m = p.get("metrics") or {}
        lines.append(f"| {p['posted_at'][:10]} | {p.get('format', '')} | {p.get('design', '')} | "
                     f"{p.get('hook', '').replace('|', '/')[:50]} | {m.get('reach', '-')} | {m.get('saved', '-')} | "
                     f"{m.get('shares', '-')} | {m.get('likes', '-')} |")
    return "\n".join(lines) + "\n"


def write_report(s: dict, account: dict | None = None) -> None:
    config.INSIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.INSIGHTS_PATH.write_text(report(s, account), encoding="utf-8")
