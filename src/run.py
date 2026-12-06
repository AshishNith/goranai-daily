"""GoRan AI Daily command line.

  python src/run.py generate [--format repo|tool|news|prompt_tips] [--offline]   write + render today's post (never posts)
  python src/run.py publish  [--dry-run]                                         post the pending carousel to Instagram
  python src/run.py insights                                                     refresh metrics + insights report
  python src/run.py token [--refresh-to FILE]                                    check the Instagram token

Posting is OFF until POSTING_ENABLED=true (a repository variable in GitHub Actions).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline import build, config, insights, prompt_topics, publish, rank, sources, state as st, validate, writer  # noqa: E402
from pipeline.models import DraftPost, Item  # noqa: E402

FALLBACK = {"news": ["tool", "repo"], "tool": ["news", "repo"], "repo": ["news", "tool"]}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "post"


# ------------------------------------------------------------------ generate
def pick_prompt_theme(s: dict) -> Item:
    used = {k for k in s["seen"] if k.startswith("theme:")}
    left = [t for t in prompt_topics.THEMES if f"theme:{t}" not in used] or prompt_topics.THEMES
    theme = left[len(s["posted"]) % len(left)]
    return Item(id=f"theme:{theme}", kind="news", title=theme, url="", source="GoRan AI Daily", text="")


def pick_item(client, s: dict, fmt: str, items: list[Item]) -> Item | None:
    """Walk the ranked shortlist until one has enough source text to teach from."""
    cands = rank.candidates_for(fmt, items, s)
    tried: set[str] = set()
    while cands:
        item = rank.llm_pick(client, fmt, [c for c in cands if c.id not in tried] or cands)
        tried.add(item.id)
        sources.hydrate(item)
        if len(item.text) >= 500:
            return item
        print(f"  skipping '{item.title}': only {len(item.text)} chars of source text")
        st.mark_seen(s, item.id)
        cands = [c for c in cands if c.id not in tried]
    return None


def snapshot_account(s: dict) -> None:
    """Best effort: record follower count for the dashboard (needs the IG token; silently skipped without it)."""
    token, ig_user = config.env("IG_ACCESS_TOKEN"), config.env("IG_USER_ID")
    if token and ig_user:
        try:
            st.snapshot_followers(s, publish.account_info(ig_user, token))
        except Exception as e:  # noqa: BLE001
            print(f"  follower snapshot skipped: {e}")


def cost_usd(u: dict) -> float:
    """Writer cost estimate at Sonnet 5.5 list prices ($2 / $10 per MTok); cached input is ignored (slightly high)."""
    return (u.get("input", 0) * 2 + u.get("output", 0) * 10) / 1e6


def generate(args) -> int:
    s = st.load()
    rec: dict = {"type": "generate", "at": st.now().isoformat(), "status": "started", "attempts": [],
                 "tokens": {"input": 0, "output": 0, "cache_read": 0}}
    try:
        code = _generate(args, s, rec)
    except BaseException as e:  # noqa: BLE001
        rec.update(status="error", error=f"{type(e).__name__}: {e}"[:300])
        st.log_run(s, rec)
        st.update_meta(s)
        st.save(s)
        raise
    if rec["status"] != "kept_pending":
        rec["cost_usd"] = round(cost_usd(rec["tokens"]), 4)
        st.log_run(s, rec)
    snapshot_account(s)
    st.update_meta(s)
    st.save(s)
    return code


def _generate(args, s: dict, rec: dict) -> int:
    if s["pending"] and not args.force:
        age_h = (st.now() - datetime.fromisoformat(s["pending"]["created_at"])).total_seconds() / 3600
        if age_h < 30:
            print(f"A post is already pending ({s['pending']['dir']}); publish will retry it.")
            rec["status"] = "kept_pending"
            return 0
        print(f"Dropping stale pending post {s['pending']['dir']} ({age_h:.0f}h old, never published).")
        s["pending"] = None
    fmt = args.format or config.SCHEDULE[st.now().weekday()]
    rec["format_requested"] = fmt
    client = None if args.offline else writer.make_client()

    item: Item | None = None
    if args.offline:
        fx = json.loads(Path(args.offline).read_text(encoding="utf-8"))
        item, fmt = Item(**fx["item"]), fx["format"]
    elif fmt == "prompt_tips":
        item = pick_prompt_theme(s)
    else:
        print("Collecting sources ...")
        items = sources.collect()
        rec["sources"] = dict(Counter(i.source for i in items))
        for f in [fmt] + FALLBACK[fmt]:
            rec["candidates"] = len(rank.candidates_for(f, items, s))
            item = pick_item(client, s, f, items)
            if item:
                fmt = f
                break
    if not item:
        print("No suitable item found today; skipping (nothing is posted).")
        rec["status"] = "skipped"
        rec["reason"] = "no suitable item"
        return 0
    rec.update(format=fmt, item={"title": item.title, "source": item.source, "url": item.url})
    print(f"Format: {fmt} | Item: {item.title} ({item.source})")

    design = st.choose_design(s, seed=st.now().strftime("%Y-%m-%d"))
    rec["design"] = design
    out_dir = config.POSTS_DIR / f"{st.now():%Y-%m-%d}-{slugify(item.title)}"
    if out_dir.exists():
        shutil.rmtree(out_dir)

    feedback, post = None, None
    for attempt in (1, 2):
        try:
            if args.offline:
                draft = DraftPost(**json.loads(Path(args.offline).read_text(encoding="utf-8"))["draft"])
            else:
                writer.LAST_USAGE.clear()
                draft = writer.write_post(client, fmt, item, feedback)
                for k_src, k_dst in (("input", "input"), ("output", "output"), ("cache_read", "cache_read")):
                    rec["tokens"][k_dst] += writer.LAST_USAGE.get(k_src, 0)
        except writer.Refused:
            print("Model declined this topic; skipping it.")
            st.mark_seen(s, item.id)
            rec.update(status="skipped", reason="model declined the topic")
            return 0
        problems = validate.check(draft, fmt, item)
        if not problems:
            post = validate.finalize(draft, fmt, item)
            post["id"] = out_dir.name
            overflow = build.build(post, design, out_dir)
            if not overflow:
                rec["attempts"].append([])
                break
            problems = [f"slide {n} text does not fit the layout: shorten its title/text/items" for n in overflow]
        print(f"  attempt {attempt} rejected:\n    " + "\n    ".join(problems))
        rec["attempts"].append(problems[:6])
        feedback = "\n".join(f"- {p}" for p in problems)
        post = None
    if post is None:
        print("Could not produce a post that passes the quality gates; skipping (nothing is posted).")
        s["failures"] += 1
        rec.update(status="rejected", reason="failed quality gates twice")
        return 1

    build.save_post_json(post, out_dir)
    thumb, preview = build.save_web_assets(out_dir, out_dir.name)
    s["pending"] = {"dir": out_dir.name, "status": "generated", "format": fmt, "design": design, "title": item.title,
                    "url": item.url, "source_name": item.source, "hook": validate.plain(post["slides"][0]["title"]),
                    "hook_style": post["hook_style"], "hook_score": post["hook_score"], "caption": post["caption"],
                    "slide_titles": [validate.plain(x.get("title", "")) for x in post["slides"]],
                    "thumb": thumb, "preview": preview, "created_at": st.now().isoformat()}
    st.mark_seen(s, item.id, *([rank._canon(item.url)] if item.url else []))
    s["failures"] = 0
    rec.update(status="generated", hook=s["pending"]["hook"], dir=out_dir.name)
    print(f"Generated {out_dir}  (design {design}, hook score {post['hook_score']}/5)")
    print(f"Hook: {s['pending']['hook']}")
    return 0


# ------------------------------------------------------------------ publish
def publish_cmd(args) -> int:
    s = st.load()
    p = s["pending"]
    if not p or p["status"] != "generated":
        print("Nothing pending to publish.")
        return 0
    repo = config.env("GITHUB_REPOSITORY")
    base = f"https://raw.githubusercontent.com/{repo}/{config.MEDIA_BRANCH}/posts/{p['dir']}"
    out_dir = config.POSTS_DIR / p["dir"]
    n = len(list(out_dir.glob("slide_*.jpg")))
    urls = [f"{base}/slide_{i:02d}.jpg" for i in range(1, n + 1)]
    caption = (out_dir / "caption.txt").read_text(encoding="utf-8")
    print(f"Post: {p['hook']}\nSlides: {n}\nFirst image URL: {urls[0]}\nCaption:\n{caption}\n")
    if args.dry_run or config.env("POSTING_ENABLED").lower() != "true":
        print("DRY RUN: not posting (set POSTING_ENABLED=true to post for real).")
        st.log_run(s, {"type": "publish", "status": "dry_run", "hook": p["hook"]})
        st.update_meta(s)
        st.save(s)
        return 0
    token, ig_user = config.env("IG_ACCESS_TOKEN"), config.env("IG_USER_ID")
    if not (token and ig_user and repo):
        raise SystemExit("IG_ACCESS_TOKEN, IG_USER_ID and GITHUB_REPOSITORY must be set.")
    q = publish.quota(ig_user, token)
    if q.get("quota_usage", 0) >= 45:
        raise SystemExit(f"Publishing quota nearly used: {q}")
    publish.wait_for_urls(urls)
    try:
        publish.publish_carousel(ig_user, token, urls, caption, p)
    finally:
        st.save(s)               # keep container ids so a rerun resumes instead of double-posting
    s["posted"].append({**{k: v for k, v in p.items() if k not in ("status", "carousel_id", "created_at")},
                        "posted_at": st.now().isoformat()})
    s["pending"] = None
    st.log_run(s, {"type": "publish", "status": "published", "hook": p["hook"], "permalink": p.get("permalink", "")})
    st.update_meta(s)
    st.save(s)
    print(f"Published: {p.get('permalink') or p['media_id']}")
    return 0


# ------------------------------------------------------------------ insights / token
def insights_cmd(args) -> int:
    s = st.load()
    token, ig_user = config.env("IG_ACCESS_TOKEN"), config.env("IG_USER_ID")
    account = None
    if token and ig_user:
        account = publish.account_info(ig_user, token)
        print(f"Updated metrics for {insights.refresh_metrics(s, token)} posts")
    if account:
        st.snapshot_followers(s, account)
    st.log_run(s, {"type": "insights", "status": "ok", "posts_updated": len([p for p in s["posted"] if p.get("metrics")])})
    st.update_meta(s)
    insights.write_report(s, account)
    st.save(s)
    print(insights.report(s, account))
    return 0


def token_cmd(args) -> int:
    token, ig_user = config.env("IG_ACCESS_TOKEN"), config.env("IG_USER_ID")
    if not (token and ig_user):
        raise SystemExit("IG_ACCESS_TOKEN and IG_USER_ID must be set.")
    info = publish.account_info(ig_user, token)       # raises IGError (code 190) if the token is dead
    print(f"Token OK for @{info.get('username')} ({info.get('followers_count')} followers)")
    if args.refresh_to:
        new = publish.refresh_ig_token(token)
        if new and new.get("access_token"):
            Path(args.refresh_to).write_text(new["access_token"], encoding="utf-8")
            print(f"Refreshed; new token valid for {new.get('expires_in', 0) // 86400} days (written to file, not printed).")
        else:
            print("Refresh not applicable (system-user tokens never expire).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--format", choices=list(config.FORMAT_LABEL))
    g.add_argument("--offline", help="JSON fixture with item/draft (no network, no API key; for tests)")
    g.add_argument("--force", action="store_true")
    g.set_defaults(fn=generate)
    pb = sub.add_parser("publish")
    pb.add_argument("--dry-run", action="store_true")
    pb.set_defaults(fn=publish_cmd)
    sub.add_parser("insights").set_defaults(fn=insights_cmd)
    t = sub.add_parser("token")
    t.add_argument("--refresh-to")
    t.set_defaults(fn=token_cmd)
    args = ap.parse_args()
    try:
        return args.fn(args)
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
