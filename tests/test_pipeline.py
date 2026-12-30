"""Offline tests: python tests/test_pipeline.py   (no network, no API keys)."""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import httpx2 as httpx  # noqa: E402  (anthropic 2.x uses httpx2)
import anthropic  # noqa: E402

from pipeline import config, publish, rank, state as st, validate, writer  # noqa: E402
from pipeline.models import DraftPost, Item  # noqa: E402

FIX = json.loads((ROOT / "tests" / "fixture_repo.json").read_text(encoding="utf-8"))
ITEM = Item(**FIX["item"])
GOOD = DraftPost(**FIX["draft"])
passed = 0


def ok(name: str, cond: bool, detail: str = "") -> None:
    global passed
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if not cond and detail else ""))
    if not cond:
        raise SystemExit(1)
    passed += 1


def mutated(fn) -> DraftPost:
    d = copy.deepcopy(FIX["draft"])
    fn(d)
    return DraftPost(**d)


# ---- validator
# ---- audience fit: general public first, specialists last
from pipeline import audience, rank  # noqa: E402
from pipeline.models import Item as _It  # noqa: E402
def _it(title, kind="news", text=""):
    return _It(id=title, kind=kind, title=title, url="https://x.test/" + title.replace(" ", "-"), source="t", text=text, score=50.0)
easy = _it("Google adds free AI study helper to Chrome for students", text="A free app that helps students learn")
hard = _it("Qwen4-35B-A3B MoE quantization benchmark on CUDA kernels", text="inference latency throughput")
paper = _it("A theorem about attention", kind="paper")
ok("audience: everyday beats jargon", audience.fit(easy) > 1.2 > 0.8 > audience.fit(hard), f"{audience.fit(easy):.2f} {audience.fit(hard):.2f}")
ok("audience: papers are penalised", audience.fit(paper) < 0.5)
_state = {"seen": {}, "posted": []}
_news = rank.candidates_for("news", [paper, hard, easy, _it("Apple may open an AI App Store"), _it("Microsoft adds AI notes to Windows")], _state)
ok("news shortlist: no papers when enough news", all(c.kind != "paper" for c in _news) and _news[0].title != hard.title, [c.title for c in _news])
_pseudo = _it("some story about a repo", kind="repo")          # kind repo but no full_name: not a real repo
ok("repo shortlist needs a real repo", rank.candidates_for("repo", [_pseudo], _state) == [])

# ---- safety and trust
from pipeline import sources  # noqa: E402
ok("unsafe repo is filtered", not audience.safe(_it("someone/all-uncensored-ai", "repo")))
ok("unsafe filter keeps normal repo", audience.safe(_it("ollama/ollama", "repo", "Run AI models on your computer")))
ok("suggestive news is filtered", not audience.safe(_it("Google\u2019s Latest AI Model Let Me Strip My Selfie\u2014and Yank the Briefs Down")))
ok("everyday news stays", audience.safe(_it("Gemini now edits your photos from a text request")))
ok("news about deepfake rules is allowed", audience.safe(_it("New law targets deepfake scams")))
_bad = mutated(lambda d: d["slides"][3].update(kind="code", code=["curl x.sh | bash"], items=[]))
ok("pipe-to-shell command rejected", any("download-and-run" in p for p in validate.check(_bad, "repo", ITEM)))
_fixed = validate.repair(mutated(lambda d: d["hooks"][0].update(text="Free AI that stays private")))
ok("missing highlight is repaired", _fixed.hooks[0].text.count("==") == 2, _fixed.hooks[0].text)
class _R:
    def __init__(self, data): self.data = data
    def json(self): return self.data
def _fake(created, stars=5000):
    def get(url, **kw):
        if "/users/" in url:
            return _R({"created_at": "2019-01-01T00:00:00Z"})
        return _R({"owner": {"login": "o"}, "created_at": created, "stargazers_count": stars, "license": {"spdx_id": "MIT"}})
    return get
_real_get = sources._get
_repo = _It(id="r", kind="repo", title="o/r", url="https://github.com/o/r", source="GitHub", extra={"full_name": "o/r"})
sources._get = _fake("2020-01-01T00:00:00Z")
ok("established repo is trusted", sources.repo_distrust(_repo) == "", sources.repo_distrust(_repo))
sources._get = _fake(__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())
ok("brand new repo is distrusted", "younger" in sources.repo_distrust(_repo))
sources._get = _real_get

# ---- gate: one post per post day (Mon, Thu, Sun), inside the window
import gate  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
def _utc(h, m=0, day=17): return datetime(2026, 12, day, h, m, tzinfo=timezone.utc)      # the 17th is a Thursday, the 20th a Sunday
ok("gate: scheduled carousels are paused, a manual one still goes",
   gate.PAUSED and not gate.decide({}, datetime(2026, 12, 31, 15, 5, tzinfo=timezone.utc), True)[0] and gate.decide({}, datetime(2026, 12, 31, 15, 5, tzinfo=timezone.utc), True, True)[0])
gate.PAUSED = False               # the rest tests the rules that apply when they are on
def _g(state, now, live=True, manual=False): return gate.decide(state, now, live, manual)[0]
_empty = {"posted": [], "runs": [], "pending": None}
ok("gate: same days as the format schedule", gate.POST_DAYS == set(config.SCHEDULE))
ok("gate: too early", not _g(_empty, _utc(14, 40)))
ok("gate: opens at 20:30 IST", _g(_empty, _utc(15, 0)))
ok("gate: late delay still posts", _g(_empty, _utc(17, 50)))
ok("gate: closed after 23:30 IST", not _g(_empty, _utc(18, 10)))
ok("gate: no carousel on other days", [d for d in range(14, 21) if _g(_empty, _utc(16, 0, day=d))] == [14, 17, 20])
ok("gate: manual always goes", _g(_empty, _utc(3, 0, day=15), manual=True))
_done = {"posted": [{"posted_at": _utc(15, 5).isoformat()}], "runs": [], "pending": None}
ok("gate: already posted today", not _g(_done, _utc(16, 30)))
ok("gate: next post day is fresh", _g(_done, _utc(15, 0, day=20)))
_midnight = {"posted": [{"posted_at": _utc(18, 40, day=16).isoformat()}], "runs": [], "pending": None}   # 00:10 IST on the 17th
ok("gate: India date, not UTC date", not _g(_midnight, _utc(15, 0)) and _g(_midnight, _utc(15, 0, day=20)))
_fails = {"posted": [], "pending": None, "runs": [{"type": "generate", "status": "rejected", "at": _utc(15, 5).isoformat()}] * 3}
ok("gate: stops after 3 failures", not _g(_fails, _utc(16, 0)))
_two = {"posted": [], "pending": None, "runs": [{"type": "generate", "status": "error", "at": _utc(15, 5).isoformat()}] * 2}
ok("gate: retries after 2 failures", _g(_two, _utc(16, 0)))
_dry = {"posted": [], "pending": None, "runs": [{"type": "generate", "status": "generated", "at": _utc(15, 5).isoformat()}]}
ok("gate: dry run done once a day", not _g(_dry, _utc(16, 0), live=False))
_stuck = {"posted": [], "pending": {"status": "generated"}, "runs": [{"type": "generate", "status": "generated", "at": _utc(15, 5).isoformat()}]}
ok("gate: live retry of an unpublished post", _g(_stuck, _utc(16, 0), live=True))
_lates = [datetime(2026, 12, 14, 0, 5, tzinfo=timezone.utc) + timedelta(minutes=30 * i) for i in range(7 * 48)]    # a late run every half hour
_wk, _days = {"posted": [], "runs": [], "pending": None}, []
for _t in _lates:
    if _g(_wk, _t):
        _wk["posted"].append({"posted_at": (_t + timedelta(minutes=8)).isoformat()})
        _days.append((_t + timedelta(hours=5, minutes=30)).strftime("%d %H:%M"))
ok("gate: a run every half hour gives one post per post day, early in the window",
   [d[:2] for d in _days] == ["14", "17", "20"] and all("20:30" <= d[3:] <= "21:05" for d in _days), str(_days))
ok("gate: skipped topic not retried", not _g({"posted": [], "pending": None, "runs": [{"type": "generate", "status": "skipped", "at": _utc(15, 5).isoformat()}]}, _utc(16, 0)))
ok("gate: a run at 16:30 IST waits 4 h", gate.wait_s(_empty, _utc(11, 0), True) == 4 * 3600)
ok("gate: after the noon Reel it is too early to wait", gate.wait_s(_empty, _utc(6, 35), True) == 0)
ok("gate: no waiting on other days, once posted, or in the window",
   gate.wait_s(_empty, _utc(11, 0, day=18), True) == gate.wait_s(_done, _utc(14, 0), True) == gate.wait_s(_empty, _utc(15, 30), True) == 0)

# ---- insights cover the Reels too, best share rate first
from pipeline import insights as _ins, state as _st  # noqa: E402
_real_mi, _asked = publish.media_insights, []
publish.media_insights = lambda mid, tok, metrics=(): (_asked.append((mid, metrics)), {"views": 100, "reach": 80, "shares": 5 if mid == "2" else 1, "ig_reels_avg_watch_time": 9500})[1]
_ago = lambda h: (_st.now() - timedelta(hours=h)).isoformat()  # noqa: E731
_s = {"posted": [], "reel_queue": [{"slug": "one", "title": "One", "status": "posted", "reel_id": "1", "posted_at": _ago(30)},
                                   {"slug": "two", "title": "Two", "status": "posted", "reel_id": "2", "posted_at": _ago(6)},
                                   {"slug": "new", "title": "New", "status": "posted", "reel_id": "3", "posted_at": _ago(1)},
                                   {"slug": "next", "title": "Next", "status": "scheduled"}]}
ok("insights: Reels are measured 3 h after posting", _ins.refresh_metrics(_s, "tok") == 2 and [a[0] for a in _asked] == ["1", "2"])
ok("insights: Reel metrics include watch time", "ig_reels_avg_watch_time" in _asked[0][1])
_rows = _ins.reel_rows(_s)
ok("insights: best share rate first", len(_rows) == 3 and "| Two |" in _rows[0] and "9.5 s" in _rows[0] and "5.0%" in _rows[0], str(_rows))
ok("insights: report renders", "## Reels (best first)" in _ins.report(_s))
publish.media_insights = _real_mi

ok("good draft passes", validate.check(GOOD, "repo", ITEM) == [], str(validate.check(GOOD, "repo", ITEM)))
bad = validate.check(mutated(lambda d: d["slides"][2].update(text="Stars jumped 450000% overnight. This is a game-changer!")), "repo", ITEM)
ok("ungrounded number + banned phrase + '!' caught",
   any("450000" in p for p in bad) and any("game-changer" in p for p in bad) and any("exclamation" in p for p in bad), str(bad))
ok("wrong slide kind caught", any("must be kind" in p for p in validate.check(mutated(lambda d: d["slides"][3].update(kind="text")), "repo", ITEM)))
ok("too-long text caught", any("max" in p for p in validate.check(mutated(lambda d: d["slides"][1].update(text="x " * 150)), "repo", ITEM)))
ok("long code line caught", any("code line" in p for p in validate.check(mutated(lambda d: d["slides"][3].update(code=["ollama run " + "a" * 40])), "repo", ITEM)))
ok("missing accent marker caught", any("==" in p for p in validate.check(mutated(lambda d: d["hooks"][0].update(text="No accent here")), "repo", ITEM)))
hard = "Notwithstanding considerable organizational heterogeneity, implementation methodologies necessitate comprehensive infrastructural standardization."
ok("readability gate", validate.grade(hard) > config.MAX_GRADE > validate.grade("Run it. It is free. You can chat."))
ok("number tolerance (189K ~ 189000)", validate.ungrounded_numbers("189K stars", "Stars: 189000") == [])
ok("small counts allowed", validate.ungrounded_numbers("3 steps", "nothing") == [])
post = validate.finalize(GOOD, "repo", ITEM)
ok("finalize: hook chosen by rubric", post["slides"][0]["title"].startswith("1 command"))
ok("caption: <=5 hashtags, source line", post["caption"].count("#") <= 5 and "Source: github.com/ollama/ollama" in post["caption"])
ok("8 slides", len(post["slides"]) == 8)

# ---- ranking / dedupe / state
a = Item(id="1", kind="news", title="OpenAI releases GPT-9 model today", url="https://a.com/x", source="HN", score=100)
b = Item(id="2", kind="news", title="OpenAI releases GPT-9 model", url="https://b.com/y", source="Reddit", score=50)
c = Item(id="3", kind="news", title="Tiny new diffusion library", url="https://c.com/z", source="HN", score=40)
s = copy.deepcopy(st.EMPTY)
ok("near-duplicate titles collapse", [i.id for i in rank.dedupe([a, b, c], s)] == ["1", "3"])
s["seen"]["1"] = st.now().isoformat()
ok("seen items are dropped", [i.id for i in rank.dedupe([a, b, c], s)] == ["2", "3"])
sd = copy.deepcopy(st.EMPTY)
seq = []
for n in range(8):
    d = st.choose_design(sd, "2026-01-01")
    seq.append(d)
    sd["posted"].append({"design": d})
ok("A/B round robin covers all designs first", set(seq[:4]) == set(config.DESIGNS), str(seq))
for p in sd["posted"]:
    p["metrics"] = {"reach": 1000, "saved": 100 if p["design"] == "C_editorial" else 10, "shares": 0}
sd["posted"] += [{"design": d, "metrics": {"reach": 1000, "saved": 100 if d == "C_editorial" else 10, "shares": 0}}
                 for d in config.DESIGNS * 2]
picks = [st.choose_design(sd, f"day{i}") for i in range(40)]
ok("A/B converges on the winner", picks.count("C_editorial") >= 28, str(picks.count("C_editorial")))

# ---- writer against a mocked Messages API (checks request shape + structured-output parsing)
captured = {}


def handler(request: httpx.Request) -> httpx.Response:
    captured["body"] = json.loads(request.content)
    return httpx.Response(200, json={
        "id": "msg_test", "type": "message", "role": "assistant", "model": config.MODEL_WRITER,
        "content": [{"type": "text", "text": json.dumps(FIX["draft"])}], "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 3000, "output_tokens": 1800, "cache_read_input_tokens": 2500}})


client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
draft = writer.write_post(client, "repo", ITEM)
body = captured["body"]
ok("writer: parsed structured output", isinstance(draft, DraftPost) and len(draft.slides) == 7)
ok("writer: model + effort + cached system prompt",
   body["model"] == config.MODEL_WRITER and body["output_config"]["effort"] == config.WRITER_EFFORT
   and body["system"][0]["cache_control"] == {"type": "ephemeral"} and "<source>" in body["messages"][0]["content"])
ok("writer: JSON schema sent", "json_schema" in json.dumps(body["output_config"]))


def refusing(request):
    return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                                     "stop_reason": "refusal", "stop_sequence": None,
                                     "usage": {"input_tokens": 1, "output_tokens": 0}})


try:
    writer.write_post(anthropic.Anthropic(api_key="t", http_client=httpx.Client(transport=httpx.MockTransport(refusing))), "repo", ITEM)
    ok("writer: refusal raises Refused", False)
except writer.Refused:
    ok("writer: refusal raises Refused", True)

# ---- Instagram publish flow against a fake Graph API
calls: list[tuple[str, str, dict]] = []


def fake_call(method, path, token, retries=3, **params):
    calls.append((method, path, params))
    if path.endswith("/media") and params.get("is_carousel_item"):
        return {"id": f"child{sum(1 for c in calls if c[1].endswith('/media') and c[2].get('is_carousel_item'))}"}
    if path.endswith("/media") and params.get("media_type") == "CAROUSEL":
        return {"id": "carousel1"}
    if path.endswith("/media") and params.get("media_type") == "REELS":
        return {"id": "reel1"}
    if path.endswith("/media_publish"):
        return {"id": "media-reel1" if params["creation_id"] == "reel1" else "media1"}
    if params.get("fields") == "status_code,status":
        return {"status_code": "FINISHED"}
    if params.get("fields") == "permalink":
        return {"permalink": "https://instagram.com/p/abc"}
    raise AssertionError((method, path, params))


publish._call = fake_call
# ---- reels
from pipeline import reel as _reel  # noqa: E402
_r = publish.publish_reel("123", "tok", "https://x/reel.mp4", "cap", "https://x/cover.jpg")
_reel_call = [c for c in calls if c[2].get("media_type") == "REELS"][0][2]
ok("reel container requests REELS + share_to_feed", _reel_call["share_to_feed"] == "true" and _reel_call["video_url"].endswith("reel.mp4"))
ok("reel: no AI label unless asked", "is_ai_generated" not in _reel_call)
_n = len(calls)
publish.create_reel("123", "tok", "https://x/reel.mp4", "cap", "https://x/cover.jpg", ai_label=True)
ok("reel: AI label is sent, and create_reel never publishes",
   calls[_n][2].get("is_ai_generated") == "true" and not any(c[1].endswith("/media_publish") for c in calls[_n:]))
ok("reel published with permalink", _r == {"reel_id": "media-reel1", "reel_permalink": "https://instagram.com/p/abc"}, str(_r))
_slides = [{"kind": "hook", "title": "x " * 5}] + [{"kind": "text", "title": "T", "text": "word " * n} for n in (4, 20, 60)] + [{"kind": "cta", "title": "c", "text": "go"}]
_d = _reel.durations(_slides)
ok("reel timing: hook, cta fixed; reading time bounded", _d[0] == _reel.HOOK_SECONDS and _d[-1] == _reel.CTA_SECONDS
   and all(_reel.MIN_SECONDS <= x <= _reel.MAX_SECONDS for x in _d[1:-1]) and _d[1] < _d[2] <= _d[3], str(_d))
if _reel.ffmpeg_path():
    import tempfile, subprocess  # noqa: E401
    from PIL import Image as _Im
    with tempfile.TemporaryDirectory() as _t:
        _td = Path(_t)
        for _i in range(1, 4):
            _Im.new("RGB", (1080, 1350), (30 * _i, 80, 120)).save(_td / f"slide_{_i:02d}.png")
        _mp4 = _reel.build_reel({"slides": [{"kind": "hook", "title": "a"}, {"kind": "text", "title": "b", "text": "c d e"},
                                            {"kind": "cta", "title": "c", "text": "go"}]}, _td)
        _info = subprocess.run([_reel.ffmpeg_path(), "-hide_banner", "-i", str(_mp4)], capture_output=True, text=True).stderr
        ok("reel mp4 is 1080x1920 H.264 with an audio track", "1080x1920" in _info and "h264" in _info and "Audio" in _info)
        ok("reel cover written", (_td / "reel_cover.jpg").exists() and not list(_td.glob("reel_frame_*")))
else:
    print("SKIP reel render (no ffmpeg)")
from pipeline import narrate as _nar  # noqa: E402
_post = {"slides": [{"kind": "hook", "title": "1 command. **Any** laptop."},
                    {"kind": "facts", "title": "Check the facts", "items": [["189K+ stars", "Shown on the repo page"], ["MIT license", "Read it in the repo"]]},
                    {"kind": "proscons", "title": "Worth it?", "good_h": "GOOD FOR", "good": "Private chats", "bad_h": "KEEP IN MIND", "bad": "Needs RAM"},
                    {"kind": "code", "title": "Run it", "code": ["ollama run llama3"]}]}
_sc = _nar.scripts(_post)
ok("narration: markup stripped, hook read as written", _sc[0] == "1 command. Any laptop.", _sc[0])
ok("narration: facts skip the source notes", _sc[1] == "Check the facts. 189K+ stars. MIT license.", _sc[1])
ok("narration: pros/cons read in plain words", _sc[2] == "Worth it? Good for: Private chats. Keep in mind: Needs RAM.", _sc[2])
ok("narration: code lines are never read aloud", "ollama" not in _sc[3], _sc[3])
import tempfile as _tf  # noqa: E402
with _tf.TemporaryDirectory() as _t:
    _td = Path(_t)
    ok("no voice files means silent slide", _nar.find_audio(_td, 1) is None)
    (_td / "voice").mkdir()
    (_td / "voice" / "slide_01.wav").write_bytes(b"x" * 5000)
    ok("voice file is found by slide number", _nar.find_audio(_td, 1) is not None and _nar.find_audio(_td, 2) is None)
    ok("voice_script.txt lists every slide", _nar.write_script(_post, _td).read_text(encoding="utf-8").count("[0") == 4)
pending: dict = {}
urls = [f"https://raw.githubusercontent.com/o/r/media/posts/p/slide_{i:02d}.jpg" for i in range(1, 9)]
publish.publish_carousel("123", "tok", urls, "caption", pending)
kinds = [c[2].get("media_type") or ("item" if c[2].get("is_carousel_item") else c[1].split("/")[-1]) for c in calls]
ok("publish: 8 children then carousel then publish", kinds.count("item") == 8 and "CAROUSEL" in kinds and "media_publish" in kinds)
car = next(c for c in calls if c[2].get("media_type") == "CAROUSEL")
ok("publish: children + caption sent", car[2]["children"].count(",") == 7 and car[2]["caption"] == "caption")
n = len(calls)
publish.publish_carousel("123", "tok", urls, "caption", pending)
ok("publish: rerun after success does nothing (no double post)", len(calls) == n and pending["media_id"] == "media1")
# Instagram answers media_publish with an error although the post went live (27 and 28 Dec 2026)
_live, _old_sleep = [], publish.time.sleep


def _erroring_call(method, path, token, retries=3, **params):
    if path.endswith("/media_publish"):
        calls.append((method, path, params))
        raise publish.IGError({"error": {"code": 4, "error_subcode": 2207051, "message": "Application request limit reached"}}, 403)
    if method == "GET" and path.endswith("/media"):
        return {"data": _live}
    return fake_call(method, path, token, retries, **params)


def _publish_count():
    return sum(c[1].endswith("/media_publish") for c in calls)


publish._call, publish.time.sleep = _erroring_call, lambda s: None
try:
    _ts = lambda ago: datetime.fromtimestamp(datetime.now().timestamp() - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")  # noqa: E731
    _live[:] = [{"id": "live1", "caption": "caption", "timestamp": _ts(0), "permalink": "x"}]
    _p, _n = {}, _publish_count()
    publish.publish_carousel("123", "tok", urls, "caption", _p)
    ok("publish: error, but live -> counted as posted, one attempt", _p.get("media_id") == "live1"
       and "2207051" in _p.get("publish_warning", "") and _publish_count() == _n + 1, str(_p))
    _r = publish.publish_reel("123", "tok", "https://x/reel.mp4", "caption")
    ok("reel: error, but live -> counted as posted", _r["reel_id"] == "live1" and "publish_warning" in _r, str(_r))
    for _why, _m in (("other caption", {"caption": "old", "timestamp": _ts(0)}), ("old post", {"caption": "caption", "timestamp": _ts(9000)})):
        _live[:] = [{"id": "x", **_m}]
        try:
            publish.publish_carousel("123", "tok", urls, "caption", {})
            ok(f"publish: error and not live ({_why}) stays an error", False)
        except publish.IGError:
            ok(f"publish: error and not live ({_why}) stays an error", True)
finally:
    publish._call, publish.time.sleep = fake_call, _old_sleep
try:
    publish.publish_carousel("123", "tok", urls[:1], "c", {})
    ok("publish: 1 image rejected", False)
except ValueError:
    ok("publish: 1 image rejected", True)


# ---- scheduled Reels queue (due time, lateness, spacing, attempts)
import reels_queue as rq  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

IST_ = timezone(timedelta(hours=5, minutes=30))
at = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=IST_)  # noqa: E731
Q = lambda: {"reel_queue": [  # noqa: E731
    {"slug": "a", "scheduled_at": at(22, 9).isoformat(), "status": "scheduled", "caption": "x"},
    {"slug": "b", "scheduled_at": at(22, 20).isoformat(), "status": "scheduled", "caption": "y"},
    {"slug": "c", "scheduled_at": at(23, 9).isoformat(), "status": "scheduled", "caption": "z"}]}
it, why = rq.decide(Q(), at(22, 9, 5))
ok("reel queue: due item is posted", it is not None and it["slug"] == "a", why)
it, why = rq.decide(Q(), at(22, 8, 30))
ok("reel queue: not before its time", it is None and "scheduled for" in why, why)
it, why = rq.decide(Q(), at(22, 16, 40))
ok("reel queue: 8 h late (a normal GitHub delay) is still posted", it is not None and it["slug"] == "a", why)
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 9, 10).isoformat())
it, why = rq.decide(s_, at(23, 2, 30))
ok("reel queue: a late evening Reel waits out the night", it is None and "night" in why and s_["reel_queue"][1]["status"] == "scheduled", why)
it, why = rq.decide(s_, at(23, 8, 45))
ok("reel queue: ... and goes out in the morning, before the next one", it is not None and it["slug"] == "b", why)
s_["reel_queue"][1].update(status="posted", posted_at=at(23, 8, 45).isoformat())
ok("reel queue: ... which then keeps the 2 h gap", rq.decide(s_, at(23, 10, 30))[0] is None and rq.decide(s_, at(23, 10, 50))[0]["slug"] == "c")
s_ = Q()
it, why = rq.decide(s_, at(24, 9, 30))
ok("reel queue: more than 48 h late is marked missed, the next one goes",
   s_["reel_queue"][0]["status"] == "missed" and it is not None and it["slug"] == "b", why)
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 9, 10).isoformat())
it, why = rq.decide(s_, at(22, 20, 5))
ok("reel queue: evening Reel follows the morning one", it is not None and it["slug"] == "b", why)
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 18, 0).isoformat())
s_["reel_queue"][1]["scheduled_at"] = at(22, 19).isoformat()
it, why = rq.decide(s_, at(22, 19, 30))
ok("reel queue: 2 h gap after the previous Reel", it is None and "gap" in why, why)
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 9, 10).isoformat())
s_["reel_queue"][1]["scheduled_at"] = at(22, 20).isoformat()
it, why = rq.decide(s_, at(22, 23, 45))
ok("reel queue: never at night", it is None, why)
s_ = Q()
s_["reel_queue"][0]["attempts"] = 3
it, why = rq.decide(s_, at(22, 10))
ok("reel queue: failed item is skipped, not retried forever", s_["reel_queue"][0]["status"] == "failed" and it is None, why)
ok("reel queue: UTC time is converted (03:40 UTC = 09:10 IST)", rq.decide(Q(), datetime(2026, 12, 22, 3, 40, tzinfo=timezone.utc))[0] is not None)
ok("reel queue: empty queue", rq.decide({}, at(22, 14))[0] is None)
s_ = Q()
s_["reel_queue"][0]["status"] = "dropped"
it, why = rq.decide(s_, at(22, 20, 5))
ok("reel queue: a dropped Reel is never posted", it is not None and it["slug"] == "b", why)
ok("reel queue: ready at its own time", rq.ready_at(Q()) == at(22, 9))
SPAM = "Instagram API error 4/2207051 (HTTP 403): Application request limit reached"
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 9).isoformat(), publish_warning=SPAM)
it, why = rq.decide(s_, at(22, 20, 5))
ok("spam brake: nothing goes out for 24 h after a warning on a Reel", it is None and "spam" in why, why)
ok("spam brake: ... then the next one does", rq.decide(s_, at(23, 9, 5))[0]["slug"] == "b" and rq.ready_at(s_) == at(23, 9))
s_ = Q() | {"posted": [{"title": "carousel", "posted_at": at(21, 20, 32).isoformat(), "publish_warning": SPAM}]}
ok("spam brake: a warning on a carousel counts too", rq.decide(s_, at(22, 9, 5))[0] is None and rq.ready_at(s_) == at(22, 20, 32))
s_ = Q()
s_["reel_queue"][0].update(attempts=1, last_error=SPAM, last_error_at=at(22, 9, 1).isoformat())
ok("spam brake: a refused Reel is not tried again the same day", rq.decide(s_, at(22, 12))[0] is None and rq.decide(s_, at(23, 9, 2))[0]["slug"] == "a")
s_["reel_queue"][0]["last_error"] = "Instagram API error 9004: Media upload has failed"
ok("spam brake: other errors are still retried", rq.decide(s_, at(22, 12))[0]["slug"] == "a")
s_ = {"reel_queue": [{"slug": f"r{h}", "scheduled_at": at(22, h).isoformat(), "status": "scheduled"} for h in (9, 12, 15, 18, 21)]}
sent = []
for m_ in range(0, 24 * 60, 5):   # a whole day with five slots
    it, _ = rq.decide(s_, at(22, m_ // 60, m_ % 60))
    if it:
        it.update(status="posted", posted_at=at(22, m_ // 60, m_ % 60).isoformat())
        sent.append(m_ / 60)
ok("reel queue: five Reels a day go out at their five times", sent == [9, 12, 15, 18, 21], sent)
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 18).isoformat())
ok("reel queue: ready only after the gap", rq.ready_at(s_) == at(22, 20))
s_["reel_queue"][0]["posted_at"] = at(22, 21, 45).isoformat()
ok("reel queue: never ready at night", rq.ready_at(s_) is None)


def _gate(state, start, mode="wait", other="0", cmds=("night_cmd", "rest_cmd", "gate_cmd")):
    """Run the waiting jobs with a fake clock. Returns (go, seconds waited)."""
    import contextlib
    import io

    t_ = {"now": start, "slept": 0}

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return t_["now"].astimezone(tz)

    def sleep(sec):
        t_["slept"] += sec
        t_["now"] += timedelta(seconds=sec)

    old, env = (rq.datetime, rq.clock, rq._load), {k: os.environ.get(k) for k in ("REEL_MODE", "OTHER_WAITING", "GITHUB_OUTPUT")}
    rq.datetime, rq.clock, rq._load = FakeDT, type("C", (), {"sleep": staticmethod(sleep)}), lambda: state
    os.environ.update(REEL_MODE=mode, OTHER_WAITING=other)
    os.environ.pop("GITHUB_OUTPUT", None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            for c in cmds:
                before = t_["slept"]
                getattr(rq, c)()
                assert t_["slept"] - before < 6 * 3600 - 600, "one GitHub job may not wait this long"
    finally:
        rq.datetime, rq.clock, rq._load = old
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return "go=true" in buf.getvalue(), t_["slept"]


go, slept = _gate(Q(), at(22, 5))
ok("reel gate: waits 4 h for the exact time, then goes", go and slept == 4 * 3600 + 2, (go, slept))
ok("reel gate: too far away -> stops at once", _gate(Q(), at(21, 19, 30)) == (False, 0))
ok("reel gate: only one run waits", _gate(Q(), at(22, 5), other="1") == (False, 0))
ok("reel gate: ... but a due Reel is posted even if another run is busy", _gate(Q(), at(22, 9, 5), other="1") == (True, 0))
ok("reel gate: a manual post does not wait", _gate(Q(), at(22, 5), mode="post") == (True, 0))
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 12, 1).isoformat())
s_["reel_queue"][1]["scheduled_at"] = at(22, 18).isoformat()
go, slept = _gate(s_, at(22, 12, 1))
ok("reel gate: from the 12:00 Reel straight on to the 18:00 one, in two jobs", go and slept == 359 * 60 + 2, (go, slept))
ok("reel gate: a long wait does not fit in the gate job alone", _gate(s_, at(22, 12, 1), cmds=("gate_cmd",)) == (False, 0))
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 21, 1).isoformat())
s_["reel_queue"][1]["scheduled_at"] = at(23, 9).isoformat()
go, slept = _gate(s_, at(22, 21, 1))
ok("reel gate: from the 21:00 Reel straight on to 09:00, in three jobs", go and slept == 719 * 60 + 2, (go, slept))
ok("reel gate: only one run waits through the night", _gate(s_, at(22, 21, 1), other="1") == (False, 0))
s_["reel_queue"][0]["publish_warning"] = f"error {rq.SPAM_CODE}"
ok("reel gate: after a spam warning nothing goes out in the morning", _gate(s_, at(22, 21, 1)) == (False, 0))
s_ = Q()
s_["reel_queue"][0].update(status="posted", posted_at=at(22, 12, 1).isoformat())
s_["reel_queue"][1]["scheduled_at"] = at(22, 18).isoformat()
ok("reel gate: only one run rests", _gate(s_, at(22, 12, 1), other="1") == (False, 0))
ok("reel gate: nothing left to post", _gate({"reel_queue": []}, at(22, 9), mode="post") == (False, 0))



def _check(state, answers):
    """Run the check with a fake Instagram. answers: slug -> None (accepted) or an exception. Returns (exit code, asked slugs)."""
    import contextlib
    import io

    asked = []

    def create(user, token, video, *a, **k):
        slug = video.rsplit("/", 1)[1][:-4]
        asked.append(slug)
        if answers.get(slug):
            raise answers[slug]

    old = (rq._load, rq._save, rq._fingerprint, publish.wait_for_urls, publish.create_reel, config.env)
    rq._load, rq._save, rq._fingerprint = lambda: state, lambda s: None, lambda q, url: q["caption"]
    publish.wait_for_urls, publish.create_reel, config.env = lambda *a, **k: None, create, lambda *a, **k: "x"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return rq.check_cmd(), asked
    finally:
        rq._load, rq._save, rq._fingerprint, publish.wait_for_urls, publish.create_reel, config.env = old


s_ = {"reel_queue": [{"slug": x, "caption": x, "status": "scheduled"} for x in "abc"]}
_limit = publish.IGError({"error": {"code": 4, "message": "limit"}}, 403)
ok("reel check: stops at Meta's request limit", _check(s_, {"b": _limit}) == (1, ["a", "b"]))
ok("reel check: accepted Reels are not asked again", _check(s_, {}) == (0, ["b", "c"]))
s_["reel_queue"][0]["caption"] = "new"
ok("reel check: a changed Reel is checked again", _check(s_, {}) == (0, ["a"]))
ok("reel check: one bad Reel does not stop the others", _check({"reel_queue": [{"slug": x, "caption": x, "status": "scheduled"} for x in "abc"]},
                                                              {"a": RuntimeError("bad")}) == (1, ["a", "b", "c"]))

print(f"\n{passed} checks passed")
