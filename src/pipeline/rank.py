"""Dedupe, score and pick what to post about."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from . import audience, config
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
        if it.id in seen or _canon(it.url) in seen or not audience.safe(it):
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
    """Engagement (log-scaled, per-source) with a recency decay. Repos are judged on standing, not on creation date."""
    decay = 1.0 if it.kind == "repo" else 0.5 ** (_age_hours(it) / 48)
    return math.log1p(max(it.score, 0)) * decay * audience.fit(it)


LAUNCH = re.compile(r"\b(launch\w*|introduc\w*|rolls? out|rolling out|adds?|now (?:lets|has|can)|unveils?|releases?|"
                    r"announces?|new feature|gets? a|is testing|tests?)\b", re.I)


FIRST_PARTY = {"Google AI", "Hugging Face Blog"}        # company blogs mostly announce usable things


def candidates_for(fmt: str, items: list[Item], state: dict) -> list[Item]:
    fresh = dedupe(items, state)
    if fmt == "repo":
        pool = [i for i in fresh if audience.is_real_repo(i)]
    elif fmt == "tool":
        # launches from Product Hunt / Show HN, plus consumer news that is really "X now does Y" product launches
        pool = [i for i in fresh if i.kind == "tool" or (i.kind == "news" and (LAUNCH.search(i.title) or i.source in FIRST_PARTY))]
        pool = [i for i in pool if audience.fit(i) >= 0.8]    # no benchmarks, model-size drops or dev plumbing
        if len(pool) < 3:                                    # still thin: allow real repos that ship a usable product
            pool += [i for i in fresh if audience.is_real_repo(i) and audience.fit(i) >= 0.8][:3]
    else:                                                    # news: papers only if the day is otherwise empty
        pool = [i for i in fresh if i.kind == "news"]
        if len(pool) < 3:
            pool += [i for i in fresh if i.kind == "paper"]
    return sorted(pool, key=heuristic_score, reverse=True)[:config.MAX_CANDIDATES_FOR_LLM]


RANK_SYSTEM = """You pick the single best topic for an Instagram carousel page about AI. The audience is the GENERAL
PUBLIC: students, office workers, parents, small-business owners. They are not engineers.
Choose the topic that is simple to explain, useful or surprising in everyday life, and still has real substance.
Prefer: something the reader can try today for free, a clear before/after, a well-known product (ChatGPT, Gemini,
Claude, Google, Apple, Microsoft...), a clear "what this means for you", verifiable facts, new this week.
Avoid: research papers, benchmarks, model-size or version-number news, developer infrastructure (SDKs, frameworks,
kernels, inference engines), funding or valuation news, rumors, politics, and anything that needs more than one
plain sentence of background. Also avoid candidates whose source text is too thin to teach from.
If every candidate is technical, pick the one that can be explained most simply. Return the index of the best one."""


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
