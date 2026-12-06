"""Render the hand-written sample carousels (4 themes x 3 posts) for design review.

Usage:  python src/sample_carousels.py
Output: output/samples/<theme>/<carousel-id>/slide_XX.png + captions.md + hooks.md
"""
from __future__ import annotations

import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hooks  # noqa: E402
from renderer import (OUT, THEMES, find_browser, make_background, make_hero, render,  # noqa: E402
                      slide_html, strip_markup)

CAROUSELS = [
    {
        "id": "01_repo_ollama",
        "tag": "REPO OF THE DAY",
        "accent": "#22d3ee",
        "footer": "Open source · Free",
        "hashtags": "#AI #OpenSource #LocalAI #GitHub #AITools",
        "bg": "slate",
        "hero": {"capture": "bg_ollama.png", "box": (215, 150, 875, 545), "name": "ollama"},
        "slides": [
            {"kind": "hook", "title": hooks.best("01_repo_ollama"),
             "sub": "The GitHub repo that runs AI models locally."},
            {"kind": "text", "kicker": "THE PROBLEM", "title": "Cloud AI adds up",
             "text": "Monthly plans. Usage limits. Your prompts sent to **someone else's server**."},
            {"kind": "text", "kicker": "WHAT IT IS", "title": "Meet ==Ollama==",
             "text": "An open-source tool that **downloads and runs AI models on your own machine**. "
                     "Repo: **ollama/ollama**"},
            {"kind": "text", "kicker": "WHY IT MATTERS", "title": "Your AI, your machine",
             "text": "**Private** by default. Works **offline** once a model is downloaded. "
                     "**Free** to experiment with."},
            {"kind": "code", "kicker": "HOW TO USE IT", "title": "Run it in ==60 seconds==",
             "code": ["# install from ollama.com, then:", "ollama run llama3.2"],
             "text": "It downloads the model once, then chats in your terminal."},
            {"kind": "facts", "kicker": "VERIFY IT YOURSELF", "title": "Check the facts",
             "items": [("189K+ GitHub stars", "Shown on ollama.com"),
                       ("MIT-licensed open source", "Read the license in the repo"),
                       ("macOS, Windows and Linux", "Installers on ollama.com")]},
            {"kind": "proscons", "kicker": "THE CATCH", "title": "Worth it?",
             "good_h": "GOOD FOR", "good": "Privacy, offline use, coding help and experiments.",
             "bad_h": "KEEP IN MIND", "bad": "Needs decent RAM. Small local models trail the biggest cloud ones."},
            {"kind": "cta", "title": "Ollama: free, private AI on your own laptop.",
             "text": "Save this for your next weekend project. Follow for one AI repo like this every day.",
             "source": "github.com/ollama/ollama"},
        ],
    },
    {
        "id": "02_tool_gemini_notebook",
        "tag": "TOOL OF THE DAY",
        "accent": "#a78bfa",
        "footer": "From Google",
        "hashtags": "#AITools #Gemini #Google #Productivity #AI",
        "bg": "terracotta",
        "hero": {"capture": "bg_notebooklm.png", "box": (90, 465, 1080, 935), "name": "gemini_notebook"},
        "slides": [
            {"kind": "hook", "title": hooks.best("02_tool_gemini_notebook"),
             "sub": "Gemini Notebook, from Google."},
            {"kind": "text", "kicker": "THE PROBLEM", "title": "Too much to read",
             "text": "Textbooks. Reports. 80-page docs. You **skim**, forget it, and still feel behind."},
            {"kind": "text", "kicker": "WHAT IT IS", "title": "Meet ==Gemini Notebook==",
             "text": "Google's research and thinking partner, **grounded in the information you trust** "
                     "and built with Gemini models."},
            {"kind": "text", "kicker": "WHY IT MATTERS", "title": "Not a guess machine",
             "text": "A chatbot answers from everything it knows. This one is **grounded in your sources**, "
                     "so you can check its work against them."},
            {"kind": "steps", "kicker": "HOW TO USE IT", "title": "Three steps",
             "items": [("Add your sources", "Files, assignments, textbooks"),
                       ("Ask it questions", "Your research and thinking partner"),
                       ("Turn it into something else", "Audio, video, slides or mind maps")]},
            {"kind": "facts", "kicker": "FROM ITS OWN PAGE", "title": "What it turns your stuff into",
             "items": [("Slide decks", "From your files"),
                       ("Audio Overviews", "From your assignments"),
                       ("Video Overviews", "From your textbooks")]},
            {"kind": "proscons", "kicker": "THE CATCH", "title": "Before you rely on it",
             "good_h": "WHY IT'S GOOD", "good": "A thinking partner grounded in your own material.",
             "bad_h": "KEEP IN MIND", "bad": "Needs a Google sign-in. Check its answers against your sources."},
            {"kind": "cta", "title": "Gemini Notebook turns your reading pile into slides, audio and video.",
             "text": "Send this to someone buried in PDFs. Follow for new AI tools every day.",
             "source": "notebooklm.google.com"},
        ],
    },
    {
        "id": "03_prompt_tips",
        "tag": "PROMPT TIPS",
        "accent": "#a3e635",
        "footer": "Works with any AI",
        "hashtags": "#PromptEngineering #AI #ChatGPT #Claude #AITips",
        "bg": "olive",
        "hero": {"prompt": "You're a senior editor. Write a 120-word post for first-time founders about "
                          "[topic]. Match the example below. Ask me questions first."},
        "slides": [
            {"kind": "hook", "title": hooks.best("03_prompt_tips"),
             "sub": "Works with any AI."},
            {"kind": "text", "kicker": "THE PROBLEM", "title": "Why AI sounds generic",
             "text": "Vague prompt in, **vague answer out**. The AI fills the gaps with the average."},
            {"kind": "text", "kicker": "TRICK 1", "title": "Give it a role",
             "text": "Say **who it is** and **who it's talking to**. "
                     "\"You're a senior editor helping a first-time founder.\""},
            {"kind": "text", "kicker": "TRICK 2", "title": "Show an example",
             "text": "Paste one sample of the output you want. **Examples beat descriptions** every time."},
            {"kind": "text", "kicker": "TRICK 3", "title": "Let it ask first",
             "text": "End with: **\"Ask me any questions you need before you start.\"** "
                     "It fills the gaps instead of guessing."},
            {"kind": "steps", "kicker": "TRICKS 4 & 5", "title": "Constrain, then critique",
             "items": [("Set limits", "Length, format, tone, what to avoid"),
                       ("Ask for a self-review", "\"Critique your answer, then improve it.\"")]},
            {"kind": "compare", "kicker": "SEE THE DIFFERENCE", "title": "Same task, two prompts",
             "before": "Write me a post about my startup.",
             "after": "You're a senior editor. Write a 120-word post for first-time founders "
                      "about [topic]. Match the example below. Ask me questions first."},
            {"kind": "cta", "title": "Role, example, questions, limits, critique.",
             "text": "Save these and try one today. Which trick didn't you know? Tell me below.",
             "source": ""},
        ],
    },
]


def prepare_assets() -> None:
    for c in CAROUSELS:
        c["bg_path"] = str(make_background(c["bg"]))
        h = c["hero"]
        if "capture" in h:
            h["path"] = str(make_hero(h["capture"], h["box"], h["name"]))


def caption_for(c: dict) -> str:
    """Caption = copy of the last slide, plus source and hashtags."""
    last = c["slides"][-1]
    parts = [strip_markup(last["title"]), strip_markup(last["text"])]
    if last.get("source"):
        parts.append(f'Source: {last["source"]}')
    parts.append(c["hashtags"])
    return "\n\n".join(parts)


def main() -> None:
    browser = find_browser()
    prepare_assets()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    jobs = []
    caps = ["# Sample captions (caption = copy of the last slide + source + hashtags)\n"]
    for c in CAROUSELS:
        total = len(c["slides"])
        for tname, theme in THEMES.items():
            d = OUT / tname / c["id"]
            d.mkdir(parents=True, exist_ok=True)
            for i, s in enumerate(c["slides"], 1):
                hp = d / f"slide_{i:02d}.html"
                hp.write_text(slide_html(c, s, i, total, theme), encoding="utf-8")
                jobs.append((hp, d / f"slide_{i:02d}.png", browser))
        caps.append(f"## {c['id']}\n\n{caption_for(c)}\n\n---\n")
    (OUT / "captions.md").write_text("\n".join(caps), encoding="utf-8")
    (OUT / "hooks.md").write_text(hooks.report(), encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(render, jobs))
    print(f"Rendered {len(jobs)} slides to {OUT}")


if __name__ == "__main__":
    main()
