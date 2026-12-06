"""Dedupe, score and pick what to post about."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from . import config
from .models import Item, Pick

STOP = set("the a an of to in for and on with is are from how why what new this that your you at by as it its be "
           "ai show hn".split())


def _tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP and len(w) > 2}


def _canon(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url.lower()).split("#")[0].split("?")[0].rstrip("/")


def similar(a: Item, b: Item) -> bool:
    ta, tb = _tokens(a.title), _tokens(b.title)
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= 0.6


def dedupe(items: list[Item], state: dict) -> list[Item]:
    seen = state["seen"]
    posted_titles = [Item(id="", kind="news", title=p.get("title", ""), url=p.get("url", ""), source="") for p in state["posted"]]
    keep: list[Item] = []
    for it in sorted(items, key=lambda i: -i.score):
        if it.id in seen or _canon(it.url) in seen:
            continue
        if any(similar(it, p) for p in posted_titles):
            continue
        if any(_canon(it.url) == _canon(k.url) or similar(it, k) for k in keep):
            continue
        keep.append(it)
    return keep


def _age_hours(it: Item) -> float:
    try:
        dt = datetime.fromisoformat(it.published.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600)
    except ValueError:
        return 24.0


def heuristic_score(it: Item) -> float:
    """Engagement (log-scaled, per-source) with a recency decay."""
    return math.log1p(max(it.score, 0)) * (0.5 ** (_age_hours(it) / 48))


def candidates_for(fmt: str, items: list[Item], state: dict) -> list[Item]:
    kinds = {"repo": {"repo"}, "tool": {"tool"}, "news": {"news", "paper"}}[fmt]
    pool = [i for i in dedupe(items, state) if i.kind in kinds]
    if fmt == "tool" and len(pool) < 3:                      # few launches today: allow repos/news that ship a product
        pool += [i for i in dedupe(items, state) if i.kind == "repo"][:3]
    return sorted(pool, key=heuristic_score, reverse=True)[:config.MAX_CANDIDATES_FOR_LLM]


RANK_SYSTEM = """You pick the single best topic for an Instagram carousel page about AI for curious beginners.
Prefer: concrete and useful (something the reader can try today), verifiable, new this week, free or open source.
Avoid: pure funding/valuation news, rumors, politics, anything where the source text is too thin to teach from,
and anything a 12-year-old could not follow after one slide of explanation. Return the index of the best candidate."""


def llm_pick(client, fmt: str, cands: list[Item]) -> Item:
    """Haiku chooses among the shortlist. On any failure fall back to the heuristic leader."""
    if len(cands) == 1 or client is None:
        return cands[0]
    listing = "\n".join(f"[{i}] ({c.source}) {c.title} :: {c.text[:300]!r}" for i, c in enumerate(cands))
    try:
        r = client.messages.parse(
            model=config.MODEL_RANKER, max_tokens=300, system=RANK_SYSTEM,
            messages=[{"role": "user", "content": f"Format: {fmt}\n\nCandidates:\n{listing}"}],
            output_format=Pick)
        idx = r.parsed_output.index if r.parsed_output else 0
        return cands[idx] if 0 <= idx < len(cands) else cands[0]
    except Exception as e:  # noqa: BLE001
        print(f"  ranker failed, using heuristic leader: {e}")
        return cands[0]
