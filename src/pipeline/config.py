"""Central settings. Everything tunable lives here; secrets come only from environment variables."""
from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
STATE_PATH = ROOT / "state" / "state.json"
INSIGHTS_PATH = ROOT / "state" / "insights.md"
POSTS_DIR = ROOT / "output" / "posts"
ASSETS_DIR = ROOT / "assets"

BRAND = "GORAN AI DAILY"
HANDLE = "@goranai.daily"
USER_AGENT = "goranai-daily-bot/1.0 (+https://instagram.com/goranai.daily)"

# --- models (verified IDs: Haiku 5.5 ranks, Sonnet 5.5 writes) ---
MODEL_RANKER = os.environ.get("MODEL_RANKER", "claude-haiku-5-5")
MODEL_WRITER = os.environ.get("MODEL_WRITER", "claude-sonnet-5-5")
WRITER_EFFORT = os.environ.get("WRITER_EFFORT", "medium")

# --- India time: the audience's day decides the weekday format ---
IST = timezone(timedelta(hours=5, minutes=30))

# --- what to post, by weekday (Mon=0, India time). One carousel a day. ---
# Carousels go out on these India weekdays only (0 = Monday); Reels carry the reach. Keep in step with POST_DAYS in src/gate.py.
SCHEDULE = {0: "news", 3: "prompt_tips", 6: "tool"}
FORMAT_LABEL = {"repo": "REPO OF THE DAY", "tool": "TOOL OF THE DAY", "news": "AI NEWS", "prompt_tips": "PROMPT TIPS"}
FORMAT_ACCENT = {"repo": "#22d3ee", "tool": "#a78bfa", "news": "#fbbf24", "prompt_tips": "#a3e635"}
FORMAT_BG = {"repo": "slate", "tool": "terracotta", "news": "slate", "prompt_tips": "olive"}
FORMAT_HASHTAGS = {
    "repo": ["#AI", "#OpenSource", "#GitHub", "#AITools"],
    "tool": ["#AITools", "#AI", "#Productivity", "#Tech"],
    "news": ["#AI", "#AINews", "#Tech", "#ArtificialIntelligence"],
    "prompt_tips": ["#PromptEngineering", "#AI", "#AITips", "#ChatGPT"],
}

# --- design A/B rotation ---
DESIGNS = ["D_photo", "C_editorial", "B_neutral", "A_neon"]
DEFAULT_DESIGN = os.environ.get("DEFAULT_DESIGN", "")  # force one design (e.g. D_photo) and skip A/B
EXPLORE_RATE = 0.2  # share of posts that try a non-leading design once every design has data

# --- collection / ranking ---
LOOKBACK_HOURS = 60
MAX_CANDIDATES_FOR_LLM = 8
SOURCE_TEXT_CHARS = 7000
DEDUPE_DAYS = 60
USE_SOURCE_IMAGE = False  # reserved: og:image heroes are off by default (copyright); we render a source card

# --- validation limits (chars) ---
MAX_HOOK_CHARS = 68
MAX_TITLE_CHARS = 56
MAX_TEXT_CHARS = 200
MAX_ITEM_TITLE = 46
MAX_ITEM_DETAIL = 58
MAX_CODE_LINE = 32
MAX_GRADE = 8.5       # Flesch-Kincaid grade ceiling (target: ~6th grade)
MAX_SENTENCE_WORDS = 20
MAX_HASHTAGS = 5

# --- Instagram ---
IG_GRAPH_BASE = os.environ.get("IG_GRAPH_BASE", "https://graph.facebook.com/v23.0")
IG_REFRESH_BASE = "https://graph.instagram.com"
MEDIA_BRANCH = "media"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).replace(chr(0xFEFF), "").strip()
