"""Voice-over for the Reel. The voice is made on Sarvam's website (Text to Speech studio), not through their API.

This module only does two things: it writes the exact words to speak for each slide (voice_script.txt), and it finds the
audio files that were generated from them (voice/slide_01.wav ...). Whatever is missing stays silent, so a Reel without a
voice-over is still a complete Reel. The script is just the words already on the slide, so no new facts come in here.
"""
from __future__ import annotations

import re
from pathlib import Path

MARK = re.compile(r"\*\*|==|`")
EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".aac")


def _clean(s: str) -> str:
    s = MARK.sub("", s or "")
    s = re.sub(r"https?://\S+", "", s)
    s = s.replace("->", " to ").replace("→", " to ").replace("&", " and ").replace("#", "")
    return re.sub(r"\s+", " ", s).strip()


def _sentence(s: str) -> str:
    s = _clean(s)
    return s if not s or s[-1] in ".?!:" else s + "."


def script(slide: dict) -> str:
    """What gets read aloud for one slide. Code lines are skipped: nobody wants to hear a terminal command."""
    kind = slide.get("kind")
    parts = [_sentence(slide.get("title", ""))]
    if kind == "hook":
        pass                                                    # the hook is read as written
    elif kind in ("steps", "facts"):
        for n, (a, b) in enumerate(slide.get("items", []), 1):
            parts.append(_sentence(f"Step {n}. {a}. {b}" if kind == "steps" else a))   # facts: skip the "source" note
    elif kind == "proscons":
        parts += [_sentence(f"{slide.get('good_h', '').capitalize()}: {slide.get('good', '')}"),
                  _sentence(f"{slide.get('bad_h', '').capitalize()}: {slide.get('bad', '')}")]
    elif kind == "compare":
        parts += [_sentence("Weak prompt: " + slide.get("before", "")), _sentence("Better prompt: " + slide.get("after", ""))]
    else:
        parts.append(_sentence(slide.get("text", "")))
    return " ".join(p for p in parts if p)[:900]


def scripts(post: dict) -> list[str]:
    return [script(s) for s in post["slides"]]


def write_script(post: dict, out_dir: Path) -> Path:
    """voice_script.txt: one numbered block per slide, ready to paste into the Text to Speech studio."""
    p = out_dir / "voice_script.txt"
    p.write_text("\n\n".join(f"[{i:02d}]\n{t}" for i, t in enumerate(scripts(post), 1)) + "\n", encoding="utf-8")
    return p


def find_audio(out_dir: Path, idx: int) -> Path | None:
    """voice/slide_01.<ext> for slide number idx (1-based), if someone generated it."""
    for ext in EXTS:
        f = out_dir / "voice" / f"slide_{idx:02d}{ext}"
        if f.exists() and f.stat().st_size > 1000:
            return f
    return None
