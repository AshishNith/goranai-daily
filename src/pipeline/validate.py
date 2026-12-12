"""Quality gates. A draft that fails is sent back to the writer once with the problem list, then skipped."""
from __future__ import annotations

import re

import hooks

from . import config
from .models import DraftPost, DraftSlide, Item
from .writer import PLANS

BANNED = ["link in bio", "game-changer", "game changer", "revolutionary", "mind-blowing", "mind blowing", "unlock",
          "supercharge", "dive into", "delve", "in today's world", "the future of", "let's explore", "buckle up",
          "you won't believe", "this changes everything"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐⬆]")
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?\s?[kKmMbB]?\b\+?")
MARK = re.compile(r"\*\*|==")
PIPE_TO_SHELL = re.compile(r"\|\s*(?:sudo\s+)?(?:ba|z)?sh\b|\b(?:iex|Invoke-Expression)\b", re.I)


def plain(s: str) -> str:
    return MARK.sub("", s)


# ------------------------------------------------------------------ readability
def _syllables(w: str) -> int:
    w = re.sub(r"[^a-z]", "", w.lower())
    if not w:
        return 0
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def grade(text: str) -> float:
    sents = [s for s in re.split(r"(?<=[.?!])\s+|\n", text) if re.search(r"[A-Za-z]", s)]
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", text)
    if not sents or not words:
        return 0.0
    syl = sum(_syllables(w) for w in words)
    return 0.39 * (len(words) / len(sents)) + 11.8 * (syl / len(words)) - 15.59


def body_text(slides: list[DraftSlide]) -> str:
    parts: list[str] = []
    for s in slides:
        parts += [s.title, s.text, s.good, s.bad]
        parts += [f"{f.title}. {f.detail}" for f in s.items]
        if s.kind != "compare":          # before/after prompts are quoted text, not our prose
            parts += [s.before, s.after]
    return "\n".join(plain(p).rstrip(".") + "." for p in parts if p)


# ------------------------------------------------------------------ grounding
def _num_value(tok: str) -> float | None:
    t = tok.strip().lower().replace(",", "").rstrip("+")
    mult = 1.0
    if t and t[-1] in "kmb":
        mult = {"k": 1e3, "m": 1e6, "b": 1e9}[t[-1]]
        t = t[:-1].strip()
    try:
        return float(t) * mult
    except ValueError:
        return None


def ungrounded_numbers(claims: str, source: str) -> list[str]:
    src_vals = {v for tok in NUM.findall(source) if (v := _num_value(tok)) is not None}
    bad = []
    for tok in NUM.findall(claims):
        v = _num_value(tok)
        if v is None or (v <= 10 and float(v).is_integer()):
            continue
        if v in src_vals:
            continue
        if v >= 100 and any(abs(v - s) / s <= 0.06 for s in src_vals if s >= 100):
            continue
        bad.append(tok.strip())
    return sorted(set(bad))


# ------------------------------------------------------------------ repair
def repair(draft: DraftPost) -> DraftPost:
    """Fix slips that need no rewrite: a hook with no highlighted word gets its first number or longest word marked."""
    for h in draft.hooks:
        if h.text.count("==") != 2:
            bare = h.text.replace("==", "")
            m = re.search(r"\d[\d,.]*\+?", bare) or max(re.finditer(r"[A-Za-z']+", bare), key=lambda x: len(x[0]),
                                                        default=None)
            if m:
                h.text = f"{bare[:m.start()]}=={m[0]}=={bare[m.end():]}"
    return draft


# ------------------------------------------------------------------ checks
def _limit(problems: list[str], label: str, s: str, n: int) -> None:
    if len(plain(s)) > n:
        problems.append(f"{label} is {len(plain(s))} chars (max {n}): {plain(s)[:60]!r}")


def check(draft: DraftPost, fmt: str, item: Item) -> list[str]:
    p: list[str] = []
    if len(draft.hooks) != 5:
        p.append(f"need exactly 5 hooks, got {len(draft.hooks)}")
    for h in draft.hooks:
        if h.text.count("==") != 2:
            p.append(f"hook must wrap exactly one word in ==...==: {h.text!r}")
        _limit(p, "hook", h.text, config.MAX_HOOK_CHARS)
    if len(draft.hook_sub.split()) > 7:
        p.append("hook_sub must be 6 words or fewer")

    plan = PLANS[fmt]
    if len(draft.slides) != len(plan):
        return p + [f"need exactly {len(plan)} slides (2-8), got {len(draft.slides)}"]
    for i, (s, (want, _)) in enumerate(zip(draft.slides, plan), 2):
        ok = s.kind in ("code", "steps") if want == "code or steps" else s.kind == want
        if not ok:
            p.append(f"slide {i} must be kind '{want}', got '{s.kind}'")
            continue
        tag = f"slide {i} ({s.kind})"
        _limit(p, f"{tag} title", s.title, config.MAX_TITLE_CHARS if s.kind != "cta" else 72)
        _limit(p, f"{tag} text", s.text, config.MAX_TEXT_CHARS if s.kind != "cta" else 112)
        if s.kind != "cta" and not s.kicker.strip():
            p.append(f"{tag} needs a kicker")
        if not s.title.strip():
            p.append(f"{tag} needs a title")
        if s.kind in ("text", "cta") and not s.text.strip():
            p.append(f"{tag} needs text")
        if s.kind in ("steps", "facts"):
            want_n = (3, 3) if s.kind == "facts" else (2, 4)
            if not want_n[0] <= len(s.items) <= want_n[1]:
                p.append(f"{tag} needs {want_n[0]}-{want_n[1]} items, got {len(s.items)}")
            for f in s.items:
                _limit(p, f"{tag} item", f.title, config.MAX_ITEM_TITLE)
                _limit(p, f"{tag} detail", f.detail, config.MAX_ITEM_DETAIL)
        if s.kind == "code":
            if not 1 <= len(s.code) <= 3:
                p.append(f"{tag} needs 1-3 code lines")
            for line in s.code:
                if PIPE_TO_SHELL.search(line):
                    p.append(f"{tag} never show a download-and-run command; use a 'steps' slide instead")
                if len(line) > config.MAX_CODE_LINE:
                    p.append(f"{tag} code line too long ({len(line)} > {config.MAX_CODE_LINE}): {line!r}. "
                             "Do not shorten the command; use a 'steps' slide instead")
        if s.kind == "proscons":
            for lab in (s.good_h, s.good, s.bad_h, s.bad):
                if not lab.strip():
                    p.append(f"{tag} needs good_h, good, bad_h and bad")
                    break
            _limit(p, f"{tag} good", s.good, 125)
            _limit(p, f"{tag} bad", s.bad, 125)
        if s.kind == "compare":
            if not (s.before.strip() and s.after.strip()):
                p.append(f"{tag} needs before and after")
            _limit(p, f"{tag} before", s.before, 150)
            _limit(p, f"{tag} after", s.after, 160)

    allcopy = " ".join(plain(h.text) for h in draft.hooks) + "\n" + body_text(draft.slides) + " " + draft.hook_sub
    low = allcopy.lower()
    for b in BANNED:
        if b in low:
            p.append(f"banned phrase used: {b!r}")
    if "!" in allcopy:
        p.append("no exclamation marks")
    if EMOJI.search(allcopy):
        p.append("no emojis")
    g = grade(body_text(draft.slides))
    if g > config.MAX_GRADE:
        p.append(f"reading level too high (grade {g:.1f}, max {config.MAX_GRADE}): shorten sentences and use simpler words")
    for sent in re.split(r"(?<=[.?!])\s+", body_text(draft.slides)):
        if len(sent.split()) > config.MAX_SENTENCE_WORDS:
            p.append(f"sentence too long ({len(sent.split())} words): {sent[:70]!r}")

    if fmt != "prompt_tips":
        claims = " ".join(plain(h.text) for h in draft.hooks) + " " + body_text(draft.slides) + " " + draft.source_stat
        claims += " " + " ".join(c for s in draft.slides for c in s.code)
        bad = ungrounded_numbers(claims, item.text + " " + item.title)
        if bad:
            p.append(f"numbers not found in the source text (remove or fix): {', '.join(bad)}")
    else:
        if NUM.search(" ".join(plain(h.text) for h in draft.hooks)) is None:
            pass  # numbers like "5 tricks" are fine
    return p


# ------------------------------------------------------------------ finalize
def source_display(fmt: str, item: Item) -> str:
    if fmt == "prompt_tips":
        return ""
    u = re.sub(r"^https?://(www\.)?", "", item.url).rstrip("/")
    return u if len(u) <= 44 else u[:43] + "…"


def choose_hook(draft: DraftPost) -> tuple[str, str, int]:
    scored = [(hooks.score(h.text)[0], -i, h) for i, h in enumerate(draft.hooks)]
    best = max(scored)
    return best[2].text, best[2].style, best[0]


def hashtags(fmt: str, draft: DraftPost) -> str:
    tags: list[str] = []
    for t in draft.hashtags + config.FORMAT_HASHTAGS[fmt]:
        t = "#" + re.sub(r"[^A-Za-z0-9_]", "", t.lstrip("#"))
        if len(t) > 2 and t.lower() not in {x.lower() for x in tags}:
            tags.append(t)
    return " ".join(tags[:config.MAX_HASHTAGS])


def finalize(draft: DraftPost, fmt: str, item: Item) -> dict:
    """Turn a validated draft into the carousel dict the renderer and publisher use."""
    hook, style, hook_score = choose_hook(draft)
    slides: list[dict] = [{"kind": "hook", "title": hook, "sub": draft.hook_sub.strip().rstrip(".")}]
    for s in draft.slides:
        d: dict = {"kind": s.kind, "kicker": s.kicker.strip().upper(), "title": s.title.strip(), "text": s.text.strip()}
        if s.kind in ("steps", "facts"):
            d["items"] = [(f.title.strip(), f.detail.strip()) for f in s.items]
        if s.kind == "code":
            d["code"] = [l.rstrip() for l in s.code]
        if s.kind == "proscons":
            d.update(good_h=s.good_h.strip().upper(), good=s.good.strip(), bad_h=s.bad_h.strip().upper(), bad=s.bad.strip())
        if s.kind == "compare":
            d.update(before=s.before.strip(), after=s.after.strip())
        if s.kind == "cta":
            d["source"] = source_display(fmt, item)
        slides.append(d)
    last = slides[-1]
    caption = "\n\n".join(p for p in [plain(last["title"]), plain(last["text"]),
                                      f"Source: {last['source']}" if last.get("source") else "", hashtags(fmt, draft)] if p)
    hero: dict
    if fmt == "prompt_tips":
        cmp_ = next(s for s in draft.slides if s.kind == "compare")
        hero = {"prompt": cmp_.after[:150]}
    else:
        hero = {"source_card": {"site": item.source if fmt != "repo" else "GitHub", "title": item.title[:90],
                                "stat": draft.source_stat}}
    return {"id": "", "format": fmt, "tag": config.FORMAT_LABEL[fmt], "accent": config.FORMAT_ACCENT[fmt],
            "footer": item.source, "bg": config.FORMAT_BG[fmt], "hero": hero, "slides": slides,
            "hook_style": style, "hook_score": hook_score, "caption": caption,
            "source": {"title": item.title, "url": item.url, "source": item.source}}
