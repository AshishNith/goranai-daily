"""Write docs/demo_state.json: realistic sample data for previewing the dashboard (open index.html?demo)."""
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
rng = random.Random(7)
now = datetime.now(timezone.utc).replace(hour=13, minute=2, second=0, microsecond=0)
SCHEDULE = {0: "news", 1: "repo", 2: "tool", 3: "prompt_tips", 4: "news", 5: "repo", 6: "tool"}
DESIGNS = ["D_photo", "C_editorial", "B_neutral", "A_neon"]
EDGE = {"D_photo": 1.15, "C_editorial": 1.45, "B_neutral": 0.9, "A_neon": 0.75}
HOOK_STYLE = {"specific": 1.25, "plain": 1.0, "contrarian": 1.1}
SAMPLES = {
    "repo": [("1 command. Any laptop. ==Zero== AI bills.", "ollama/ollama", "GitHub"), ("The repo that turns docs into ==answers==.", "acme/docs-qa", "GitHub"),
             ("12K stars in a week: an ==offline== notetaker.", "demo/offline-notes", "GitHub"), ("Build an AI agent in ==40 lines==.", "demo/tiny-agent", "GitHub")],
    "tool": [("Turn 1 PDF into ==audio==, video or slides.", "Gemini Notebook", "Product Hunt"), ("This free tool ==edits== video by chatting.", "ClipChat", "Product Hunt"),
             ("Meeting notes in ==10 seconds==, no sign-up.", "QuickNotes AI", "Hacker News")],
    "news": [("A smaller model just ==beat== a giant one.", "Open model tops coding benchmark", "Hacker News"), ("Google ships ==free== AI study tools.", "Google AI study mode", "Google AI"),
             ("New rules for ==AI labels== start next year.", "AI labelling law explained", "Hacker News")],
    "prompt_tips": [("5 prompt tricks. 0 tools. ==Better== answers.", "writing emails you actually send", "GoRan AI Daily"), ("Your prompt is why AI sounds ==generic==.", "studying for an exam", "GoRan AI Daily")],
}
posted, runs, followers = [], [], []
fol = 0
for back in range(23, 0, -1):
    day = now - timedelta(days=back)
    fmt = SCHEDULE[day.weekday()]
    design = DESIGNS[(23 - back) % 4] if back > 12 else rng.choices(DESIGNS, [1, 5, 1, 1])[0]
    hook, title, src = rng.choice(SAMPLES[fmt])
    style = rng.choice(list(HOOK_STYLE))
    base = 300 + (23 - back) * 55
    reach = int(base * EDGE[design] * rng.uniform(.7, 1.5) * (1.3 if fmt == "tool" else 1))
    saved = int(reach * 0.025 * EDGE[design] * HOOK_STYLE[style] * rng.uniform(.6, 1.5))
    shares = int(reach * 0.008 * rng.uniform(.5, 1.6))
    d = f"{day:%Y-%m-%d}-{title.lower().replace('/', '-').replace(' ', '-')[:30]}"
    fresh = back <= 1
    posted.append({"dir": d, "format": fmt, "design": design, "title": title, "url": "https://example.com/" + d, "source_name": src,
                   "hook": hook.replace("==", ""), "hook_style": style, "hook_score": rng.choice([4, 5, 5]),
                   "caption": f"{title}: one-line takeaway.\n\nSave this for later.\n\nSource: example.com\n\n#AI #AITools #Tech",
                   "slide_titles": ["Hook", "The problem", "What it is", "Why it matters", "How to use it", "Verify it yourself", "The catch", "Recap"],
                   "posted_at": day.isoformat(), "media_id": str(10 ** 16 + back), "permalink": "https://www.instagram.com/p/demo%d/" % back,
                   "metrics": {} if fresh else {"reach": reach, "saved": saved, "shares": shares, "likes": int(reach * .07), "comments": rng.randint(0, 9),
                                                "views": int(reach * 1.6), "fetched_at": (now - timedelta(hours=back)).isoformat()}})
    bad = rng.random() < .25
    runs.append({"type": "generate", "at": day.isoformat(), "status": "generated", "format": fmt, "design": design, "item": {"title": title, "source": src, "url": ""},
                 "sources": {"Hacker News": rng.randint(18, 30), "GitHub": rng.randint(50, 70), "HF Papers": 25, "Product Hunt": rng.randint(4, 8)},
                 "candidates": 8, "attempts": [["slide 3 text is 214 chars (max 200)", "numbers not found in the source text: 4,500"], []] if bad else [[]],
                 "tokens": {"input": 3100, "output": rng.randint(900, 1600), "cache_read": 0}, "cost_usd": round(rng.uniform(.02, .035) * (1.7 if bad else 1), 4), "hook": hook.replace("==", "")})
    runs.append({"type": "publish", "at": (day + timedelta(minutes=2)).isoformat(), "status": "published", "hook": hook.replace("==", ""), "permalink": "https://www.instagram.com/p/demo%d/" % back})
    if back % 7 == 0:
        runs.append({"type": "insights", "at": (day + timedelta(hours=-7)).isoformat(), "status": "ok", "posts_updated": 7})
    fol += int(rng.uniform(4, 22) + (23 - back) * .6)
    followers.append({"date": f"{day:%Y-%m-%d}", "followers": fol, "media": 23 - back + 1})
runs[-3]["status"], runs[-3]["error"] = "error", "IGError: Publishing quota nearly used (demo)"
pending = {"dir": f"{now:%Y-%m-%d}-open-model-tops-coding", "format": SCHEDULE[now.weekday()], "design": "C_editorial", "title": "Open model tops coding benchmark",
           "url": "https://example.com/open-model", "source_name": "Hacker News", "hook": "A smaller model just beat a giant one.", "hook_style": "specific", "hook_score": 5,
           "caption": "A smaller open model beat a much bigger one on a coding test.\n\nSave this to try it later.\n\nSource: example.com/open-model\n\n#AI #AINews #Tech",
           "slide_titles": ["Hook", "What happened", "Why it matters", "What changes", "What to do", "Verify it", "The catch", "Recap"], "created_at": now.isoformat()}
state = {"posted": posted, "pending": pending, "seen": {}, "failures": 0, "runs": runs, "followers": followers,
         "meta": {"posting_enabled": True, "models": {"ranker": "claude-haiku-5-5", "writer": "claude-sonnet-5-5", "effort": "medium"}, "schedule": {str(k): v for k, v in SCHEDULE.items()},
                  "post_time_utc": "13:00", "designs": DESIGNS, "default_design": None, "limits": {"max_grade": 8.5, "max_sentence_words": 20, "max_hashtags": 5, "dedupe_days": 60},
                  "handle": "@goranai.daily", "updated_at": now.isoformat()},
         "gh_demo": {"error": None, "issues": [],
                     "workflows": [{"name": n, "runs": [{"id": i, "status": st, "at": (now - timedelta(days=i * k)).isoformat(), "event": ev, "url": "https://github.com", "secs": s}
                                                       for i, (st, ev, s) in enumerate(rs)]} for n, k, rs in [
                         ("Daily post", 1, [("success", "schedule", 74), ("success", "schedule", 71), ("failure", "schedule", 33), ("success", "workflow_dispatch", 80)]),
                         ("Weekly insights", 7, [("success", "schedule", 22), ("success", "schedule", 19)]), ("Token check", 7, [("success", "schedule", 12), ("success", "schedule", 11)])]]}}
(ROOT / "docs" / "demo_state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")
print("wrote docs/demo_state.json", len(posted), "posts")
