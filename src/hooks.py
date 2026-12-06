"""Hook candidates + a rubric scorer.

In production, Claude generates ~5 hook variants per post (one specific/numeric,
one controversial, one no-hype ...) and a cheap second call (or this rule-based
linter) picks the best. Here the candidates are hand-written examples of what that
step would produce, scored by the rule-based linter so you can see the selection logic.

Rubric (max 5):
  +2  specific fact: contains a number or a number word (1, 5, one, zero ...)
  +1  no hype words (insane, game-changer, secret, mind-blowing ...)
  +1  short: 10 words or fewer
  +1  payoff for the reader: you / your / any / own / free / zero / without / no / better
Markup: ==word== marks the accent-coloured word on the slide.
"""
from __future__ import annotations

import re

HYPE = {"insane", "game-changer", "game-changing", "secret", "mind-blowing", "revolutionary",
        "unbelievable", "crazy", "shocking", "everything", "viral", "hack"}
NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
PAYOFF = {"you", "your", "you're", "any", "own", "free", "zero", "without", "no", "better"}

CANDIDATES: dict[str, list[str]] = {
    "01_repo_ollama": [
        "1 command. Any laptop. ==Zero== AI bills.",
        "You're paying for AI you could run ==free==.",
        "Run ==AI== on your own laptop. For free.",
        "This insane repo will change everything",
        "The GitHub repo that puts an AI ==offline==.",
    ],
    "02_tool_gemini_notebook": [
        "Turn 1 PDF into ==audio==, video or slides.",
        "Reading PDFs is the slow way to learn.",
        "Turn any ==PDF== into audio you can play.",
        "This AI tool is mind-blowing",
        "The AI that stays ==grounded== in your sources.",
    ],
    "03_prompt_tips": [
        "5 prompt tricks. 0 tools. ==Better== answers.",
        "Your prompt is why AI sounds ==generic==.",
        "5 prompt tricks that make ==any AI== better.",
        "Prompt like a pro with this secret hack",
        "Most people ask AI wrong. Here's the fix.",
    ],
}


def plain(s: str) -> str:
    return s.replace("==", "")


def score(hook: str) -> tuple[int, dict[str, int]]:
    text = plain(hook)
    words = re.findall(r"[\w'\-]+", text.lower())
    parts = {
        "specific": 2 if (re.search(r"\d", text) or NUMBER_WORDS & set(words)) else 0,
        "no_hype": 0 if HYPE & set(words) else 1,
        "short": 1 if len(words) <= 10 else 0,
        "payoff": 1 if PAYOFF & set(words) else 0,
    }
    return sum(parts.values()), parts


def best(carousel_id: str) -> str:
    cands = CANDIDATES[carousel_id]
    # max() returns the first highest-scoring candidate on ties
    return max(cands, key=lambda h: score(h)[0])


def report() -> str:
    lines = ["# Hook candidates and scores", "",
             "Rubric: +2 specific number/fact, +1 no hype words, +1 <=10 words, +1 reader payoff (max 5).",
             "The highest score is used on slide 1. Ties go to the first candidate.", ""]
    for cid, cands in CANDIDATES.items():
        win = best(cid)
        lines += [f"## {cid}", "", "| Score | Hook | Result |", "|---|---|---|"]
        for h in sorted(cands, key=lambda h: -score(h)[0]):
            s, p = score(h)
            mark = "**chosen**" if h == win else ("rejected: hype word" if p["no_hype"] == 0 else "")
            lines.append(f"| {s}/5 | {plain(h)} | {mark} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    print(report())
