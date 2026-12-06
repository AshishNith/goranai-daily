"""Data shapes. `Draft*` models are what Claude returns (flat on purpose, for structured output)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Format = Literal["repo", "tool", "news", "prompt_tips"]
SlideKind = Literal["text", "steps", "code", "facts", "proscons", "compare", "cta"]


class Item(BaseModel):
    """One thing we could post about, as collected from a source."""
    id: str
    kind: Literal["repo", "tool", "news", "paper"]
    title: str
    url: str
    source: str                       # "Hacker News", "GitHub", ...
    text: str = ""                    # source text the writer is allowed to use
    published: str = ""
    score: float = 0.0                # engagement score, comparable only within a source
    extra: dict = Field(default_factory=dict)


class Fact(BaseModel):
    title: str
    detail: str = ""


class DraftSlide(BaseModel):
    kind: SlideKind
    kicker: str = ""
    title: str = ""
    text: str = ""
    items: list[Fact] = Field(default_factory=list)
    code: list[str] = Field(default_factory=list)
    good_h: str = ""
    good: str = ""
    bad_h: str = ""
    bad: str = ""
    before: str = ""
    after: str = ""


class HookOption(BaseModel):
    text: str                                         # wrap ONE accent word as ==word==
    style: Literal["specific", "contrarian", "plain"]


class DraftPost(BaseModel):
    hooks: list[HookOption]                           # exactly 5
    hook_sub: str                                     # teaser under the hook, <= 6 words
    slides: list[DraftSlide]                          # slides 2..8 (7 slides)
    source_stat: str = ""                             # one verified stat for the source card, or ""
    hashtags: list[str]


class Pick(BaseModel):
    index: int
    reason: str
