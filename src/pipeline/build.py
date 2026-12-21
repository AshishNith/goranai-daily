"""Render a finalized post to slide images (PNG for review, JPEG for Instagram) + preview sheet."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import renderer  # noqa: E402


def build(post: dict, design: str, out_dir: Path) -> list[int]:
    """Render all slides. Returns the 1-based numbers of slides whose text overflows (empty = all fit)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    browser = renderer.find_browser()
    theme = renderer.THEMES[design]
    post["bg_path"] = str(renderer.make_background(post["bg"]))
    total = len(post["slides"])
    jobs = []
    for i, s in enumerate(post["slides"], 1):
        hp = out_dir / f"slide_{i:02d}.html"
        hp.write_text(renderer.slide_html(post, s, i, total, theme), encoding="utf-8")
        jobs.append((hp, out_dir / f"slide_{i:02d}.png", browser))
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(renderer.render, jobs))
        flags = list(ex.map(lambda j: renderer.has_overflow(j[0], browser), jobs))
    for _, png, _ in jobs:
        Image.open(png).convert("RGB").save(png.with_suffix(".jpg"), quality=92, subsampling=0)
    make_preview(out_dir, total)
    return [i for i, f in enumerate(flags, 1) if f]


def build_reel(post: dict, out_dir: Path) -> bool:
    """Best effort: a missing Reel must never stop the carousel."""
    try:
        from . import reel
        return reel.build_reel(post, out_dir) is not None
    except Exception as e:  # noqa: BLE001
        print(f"  reel failed: {e}")
        return False


def make_preview(out_dir: Path, total: int, w: int = 360, h: int = 450) -> None:
    cols = 4
    rows = (total + cols - 1) // cols
    sheet = Image.new("RGB", (w * cols, h * rows), "#222")
    for i in range(total):
        im = Image.open(out_dir / f"slide_{i + 1:02d}.png").convert("RGB").resize((w, h))
        sheet.paste(im, ((i % cols) * w, (i // cols) * h))
    sheet.save(out_dir / "preview.jpg", quality=85)


def save_post_json(post: dict, out_dir: Path) -> None:
    (out_dir / "post.json").write_text(json.dumps(post, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "caption.txt").write_text(post["caption"], encoding="utf-8")


def save_web_assets(out_dir: Path, name: str) -> tuple[str, str]:
    """Small cover + contact sheet committed to docs/ so the dashboard can show every post forever."""
    from . import config
    thumbs, previews = config.ROOT / "docs" / "thumbs", config.ROOT / "docs" / "previews"
    thumbs.mkdir(parents=True, exist_ok=True)
    previews.mkdir(parents=True, exist_ok=True)
    Image.open(out_dir / "slide_01.jpg").convert("RGB").resize((360, 450)).save(thumbs / f"{name}.jpg", quality=80)
    Image.open(out_dir / "preview.jpg").convert("RGB").resize((1040, 650)).save(previews / f"{name}.jpg", quality=78)
    return f"docs/thumbs/{name}.jpg", f"docs/previews/{name}.jpg"
