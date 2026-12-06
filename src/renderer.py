"""HTML -> PNG slide renderer (headless Edge/Chrome). Shared by the sample script and the pipeline.

Themes: A_neon, B_neutral, C_editorial, D_photo (see THEMES). Slide kinds: hook, text, steps, code,
facts, proscons, compare, cta.
"""
from __future__ import annotations

import html
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "samples"
ASSETS = ROOT / "assets"
BRAND = "GORAN AI DAILY"   # page name
HANDLE = "@goranai.daily"

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]
SERIF = "'Bodoni MT','Didot','Playfair Display','Liberation Serif','Times New Roman',Times,serif"

CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1080px;height:1350px;overflow:hidden}
body{font-family:'Segoe UI Variable Display','Segoe UI','Inter','Liberation Sans',Arial,sans-serif;color:#f4f6fb;
  background:#0a0c12;position:relative}
.bg{position:absolute;inset:0;
  background:
   radial-gradient(900px 700px at 105% -5%, color-mix(in srgb,var(--a) 38%,transparent), transparent 60%),
   radial-gradient(800px 700px at -10% 108%, color-mix(in srgb,var(--a) 20%,transparent), transparent 60%),
   #0a0c12}
.grid{position:absolute;inset:0;opacity:.07;
  background-image:linear-gradient(#fff 1px,transparent 1px),linear-gradient(90deg,#fff 1px,transparent 1px);
  background-size:54px 54px}
.wrap{position:absolute;inset:0;padding:70px 76px;display:flex;flex-direction:column}
.top{display:flex;justify-content:space-between;align-items:center;font-size:30px;letter-spacing:.14em;
  font-weight:700;color:#aeb6c8}
.brand{display:flex;align-items:center;gap:14px;color:#f4f6fb}
.dot{width:18px;height:18px;border-radius:50%;background:var(--a);box-shadow:0 0 22px var(--a)}
.count{font-variant-numeric:tabular-nums}
.main{flex:1;display:flex;flex-direction:column;justify-content:center}
.tag{align-self:flex-start;padding:12px 26px;border:2px solid var(--a);color:var(--a);border-radius:999px;
  font-size:28px;font-weight:700;letter-spacing:.16em;margin-bottom:44px}
.kicker{font-size:30px;font-weight:800;letter-spacing:.18em;color:var(--a);margin-bottom:26px}
h1{font-size:118px;line-height:1.02;font-weight:800;letter-spacing:-.02em}
h1 em{font-style:normal;color:var(--a)}
h2{font-size:86px;line-height:1.05;font-weight:800;letter-spacing:-.015em;margin-bottom:46px}
h2 em{font-style:normal;color:var(--a)}
p{font-size:60px;line-height:1.36;color:#d6dbe8;font-weight:500}
p b{color:#fff;font-weight:700}
.sub{font-size:46px;color:#aeb6c8;margin-top:40px;line-height:1.35}
.steps{display:flex;flex-direction:column;gap:40px}
.step{display:flex;gap:30px;align-items:flex-start}
.num{flex:none;width:76px;height:76px;border-radius:50%;background:var(--a);color:#0a0c12;
  font-size:42px;font-weight:800;display:flex;align-items:center;justify-content:center}
.step div.t{font-size:54px;line-height:1.26;font-weight:600;color:#eef1f8}
.step div.t small{display:block;font-size:42px;color:#aeb6c8;font-weight:500;margin-top:6px}
.code{background:#05070b;border:2px solid #232a3a;border-radius:26px;padding:44px 48px;
  font-family:Consolas,'Cascadia Mono',monospace;font-size:46px;line-height:1.55;color:#e8ecf5;margin:10px 0 40px}
.code .c{color:#6b7488}.code .k{color:var(--a)}
.cols{display:flex;flex-direction:column;gap:30px}
.box{border-radius:28px;padding:38px 44px;border:2px solid #2a3144;background:rgba(255,255,255,.03)}
.box h3{font-size:34px;letter-spacing:.14em;margin-bottom:16px;font-weight:800}
.box.good h3{color:var(--a)}.box.bad h3{color:#ff8a65}
.box p{font-size:42px;line-height:1.36}
.box p.q{font-size:40px;font-style:italic}
.facts{display:flex;flex-direction:column;gap:36px}
.fact{display:flex;gap:30px;align-items:center;padding:34px 40px;border-radius:28px;border:2px solid #2a3144;
  background:rgba(255,255,255,.03)}
.check{flex:none;width:68px;height:68px;border-radius:50%;background:var(--a);color:#0a0c12;font-size:44px;
  font-weight:900;display:flex;align-items:center;justify-content:center}
.fact div{font-size:48px;line-height:1.25;font-weight:600;color:#eef1f8}
.fact small{display:block;font-size:36px;color:#aeb6c8;font-weight:500;margin-top:4px}
.fact .check{color:#0a0c12}
.bottom{display:flex;justify-content:space-between;align-items:center;font-size:30px;color:#8e97ab;
  letter-spacing:.06em;font-weight:600}
.swipe{color:var(--a);font-weight:800;letter-spacing:.14em}
.cta h2{font-size:90px}
.btns{display:flex;gap:22px;margin-top:28px;flex-wrap:wrap}
.btn{padding:22px 40px;border-radius:999px;font-size:40px;font-weight:700;border:2px solid var(--a);color:var(--a)}
.btn.fill{background:var(--a);color:#0a0c12}
.src{margin-top:46px;font-size:34px;color:#8e97ab;font-family:Consolas,monospace}
"""

NEUTRAL_CSS = """
body.neutral{background:#f3eee4;color:#14110f}
.neutral .bg{background:#f3eee4}
.neutral .grid{display:none}
.neutral .top,.neutral .bottom,.neutral .sub,.neutral .src,.neutral .step div.t small,.neutral .fact small{color:#6b645a}
.neutral .brand,.neutral h1,.neutral h2,.neutral .step div.t,.neutral .fact div{color:#14110f}
.neutral .dot{box-shadow:none;border-radius:4px}
.neutral p{color:#2b2723}
.neutral p b{color:#000}
.neutral .num,.neutral .check,.neutral .btn.fill,.neutral .fact .check{color:#fff}
.neutral .box,.neutral .fact{background:#fffdf8;border-color:#ddd5c6}
.neutral .box.bad h3{color:#6b645a}
.neutral .code{background:#14110f;border-color:#14110f;color:#f3eee4}
.neutral .code .c{color:#9a9283}
.neutral .rule{width:130px;height:12px;background:var(--a);margin-bottom:52px}
.neutral h1.big{font-size:146px;line-height:1.0;letter-spacing:-.025em}
"""

EDITORIAL_CSS = f"""
body.editorial{{background:#faf8f4}}
.editorial .bg{{background:#faf8f4}}
.editorial h1,.editorial h2{{font-family:{SERIF};font-weight:400;letter-spacing:-.03em}}
.editorial h1.big{{font-size:164px;line-height:.98;letter-spacing:-.035em}}
.editorial h2{{font-size:92px;line-height:1.02}}
.editorial h1 em,.editorial h2 em{{font-style:italic;color:var(--a)}}
.editorial .rule{{display:none}}
.editorial .kicker{{color:#14110f;letter-spacing:.2em}}
.editorial .saveline{{margin-top:64px;font-size:34px;font-weight:700;letter-spacing:.16em;color:#14110f}}
.editorial .arrow{{position:relative;margin-top:34px;width:210px;height:2px;background:#14110f}}
.editorial .arrow:after{{content:"";position:absolute;right:0;top:-8px;width:16px;height:16px;
  border-top:2px solid #14110f;border-right:2px solid #14110f;transform:rotate(45deg);transform-origin:center}}
.editorial .num,.editorial .check,.editorial .btn.fill{{background:#14110f}}
.editorial .btn{{border-color:#14110f;color:#14110f}}.editorial .btn.fill{{color:#faf8f4}}
"""

PHOTO_CSS = f"""
.photohook .photo{{position:absolute;inset:0;background-size:cover;background-position:center}}
.neutral.photohook .top,.neutral.photohook .brand{{color:#fff}}
.neutral.photohook .dot{{background:#fff}}
.photohook .main{{justify-content:flex-start;align-items:center;padding-top:34px}}
.photohook h1.boxed{{font-family:{SERIF};font-weight:400;font-size:92px;line-height:1.6;text-align:center;
  letter-spacing:-.02em;color:#14110f;max-width:930px}}
.photohook h1.boxed span{{background:#fff;color:#14110f;padding:.04em .3em;
  -webkit-box-decoration-break:clone;box-decoration-break:clone}}
.photohook h1.boxed em{{font-style:italic;color:#8a3328}}
.photohook .teaser{{margin-top:30px;background:#fff;color:#14110f;font-family:{SERIF};font-size:42px;
  padding:8px 26px}}
.photohook .hero{{margin-top:62px;width:860px;border-radius:30px;overflow:hidden;background:#fff;
  box-shadow:0 44px 90px rgba(0,0,0,.45);transform:rotate(-2deg)}}
.photohook .hero img{{width:100%;display:block}}
.photohook .hero.card{{padding:46px 52px 40px}}
.photohook .sc-site{{font-size:32px;letter-spacing:.16em;font-weight:800;color:#8a3328;text-transform:uppercase}}
.photohook .sc-title{{font-family:{SERIF};font-size:54px;line-height:1.14;color:#14110f;margin-top:18px}}
.photohook .sc-stat{{margin-top:26px;font-size:38px;font-weight:700;color:#4a443b}}
.photohook .chat{{font-size:46px;line-height:1.38;color:#1c1a17;font-weight:500}}
.photohook .chat i{{display:inline-block;width:4px;height:48px;background:#8a3328;margin-left:6px;vertical-align:-8px}}
.photohook .chatbar{{margin-top:34px;display:flex;justify-content:space-between;align-items:center;
  border:2px solid #e4ded2;border-radius:999px;padding:16px 20px 16px 32px;font-size:36px;color:#9a9283}}
.photohook .chatbar b{{width:64px;height:64px;border-radius:50%;background:#14110f;color:#fff;font-size:38px;
  display:flex;align-items:center;justify-content:center}}
"""

THEMES = {
    "A_neon": {"class": "neon", "accent": None, "hook_only": False, "save_line": False, "photo": False},
    "B_neutral": {"class": "neutral", "accent": "#c8372d", "hook_only": True, "save_line": False, "photo": False},
    "C_editorial": {"class": "neutral editorial", "accent": "#8a3328", "hook_only": True, "save_line": True,
                    "photo": False},
    "D_photo": {"class": "neutral editorial photohook", "accent": "#8a3328", "hook_only": True,
                "save_line": True, "photo": True},
}

# Textured "photo-style" backgrounds (stand-ins for a stock photo): base colour + blurred colour blobs.
BACKGROUNDS = {
    "slate": ("#2f3e55", [(900, 220, 430, "#6385b0"), (140, 1160, 560, "#18202e")]),
    "terracotta": ("#a9553f", [(880, 240, 430, "#e08c6c"), (140, 1160, 560, "#5e281c")]),
    "olive": ("#46533a", [(880, 260, 420, "#93a46b"), (140, 1160, 560, "#252d1d")]),
}


def make_background(name: str) -> Path:
    ASSETS.mkdir(parents=True, exist_ok=True)
    path = ASSETS / f"bg_{name}_tex.png"
    base, blobs = BACKGROUNDS[name]
    im = Image.new("RGB", (1080, 1350), base)
    d = ImageDraw.Draw(im)
    for x, y, r, col in blobs:
        d.ellipse((x - r, y - r, x + r, y + r), fill=col)
    im = im.filter(ImageFilter.GaussianBlur(170))
    grain = Image.effect_noise((1080, 1350), 26).convert("RGB")
    Image.blend(im, grain, 0.07).save(path)
    return path


def make_hero(src: str, box: tuple[int, int, int, int], name: str) -> Path:
    """Crop a region of a captured page to use as the product card."""
    path = ASSETS / f"hero_{name}.png"
    Image.open(ASSETS / src).convert("RGB").crop(box).save(path)
    return path


def esc(s: str) -> str:
    """Escape text but keep tiny inline markup: **bold** -> <b>, ==accent== -> <em>."""
    s = html.escape(s)
    out, bold, acc = [], False, False
    i = 0
    while i < len(s):
        if s.startswith("**", i):
            out.append("</b>" if bold else "<b>")
            bold = not bold
            i += 2
        elif s.startswith("==", i):
            out.append("</em>" if acc else "<em>")
            acc = not acc
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def strip_markup(s: str) -> str:
    return s.replace("**", "").replace("==", "")


def hero_html(c: dict) -> str:
    hero = c["hero"]
    if hero.get("source_card"):
        sc = hero["source_card"]
        stat = f'<div class="sc-stat">{html.escape(sc["stat"])}</div>' if sc.get("stat") else ""
        return (f'<div class="hero card"><div class="sc-site">{html.escape(sc["site"])}</div>'
                f'<div class="sc-title">{html.escape(sc["title"])}</div>{stat}</div>')
    if hero.get("prompt"):
        return (f'<div class="hero card"><div class="chat">{html.escape(hero["prompt"])}<i></i></div>'
                f'<div class="chatbar"><span>Message your AI&hellip;</span><b>&uarr;</b></div></div>')
    return f'<div class="hero"><img src="{Path(hero["path"]).as_uri()}"></div>'


def slide_html(c: dict, s: dict, idx: int, total: int, theme: dict) -> str:
    kind = s["kind"]
    kicker = f'<div class="kicker">{esc(s["kicker"])}</div>' if s.get("kicker") else ""
    hook_only = kind == "hook" and theme["hook_only"]
    photo = kind == "hook" and theme.get("photo")
    photo_layer = ""
    body_class = theme["class"] if not (theme.get("photo") and not photo) else theme["class"].replace(" photohook", "")
    if photo:
        photo_layer = f'<div class="photo" style="background-image:url(\'{Path(c["bg_path"]).as_uri()}\')"></div>'
        body = (f'<h1 class="boxed"><span>{esc(s["title"])}</span></h1>'
                f'<div class="teaser">({esc(s["sub"].rstrip("."))} &rarr;)</div>{hero_html(c)}')
    elif hook_only:
        # Slide 1 = the hook and nothing else: no tag, no subtitle, no footer label.
        body = f'<div class="rule"></div><h1 class="big">{esc(s["title"])}</h1>'
        if theme.get("save_line"):
            body += '<div class="saveline">[SAVE THIS FOR LATER]</div><div class="arrow"></div>'
    elif kind == "hook":
        body = (f'<div class="tag">{esc(c["tag"])}</div><h1>{esc(s["title"])}</h1>'
                f'<div class="sub">{esc(s["sub"])}</div>')
    elif kind == "text":
        body = f'{kicker}<h2>{esc(s["title"])}</h2><p>{esc(s["text"])}</p>'
    elif kind == "steps":
        items = "".join(
            f'<div class="step"><div class="num">{n}</div><div class="t">{esc(t)}'
            + (f'<small>{esc(sm)}</small>' if sm else "") + "</div></div>"
            for n, (t, sm) in enumerate(s["items"], 1))
        body = f'{kicker}<h2>{esc(s["title"])}</h2><div class="steps">{items}</div>'
    elif kind == "code":
        lines = "<br>".join(
            f'<span class="c">{html.escape(l)}</span>' if l.startswith("#")
            else f'<span class="k">$</span> {html.escape(l)}' for l in s["code"])
        body = (f'{kicker}<h2>{esc(s["title"])}</h2><div class="code">{lines}</div>'
                f'<p>{esc(s["text"])}</p>')
    elif kind == "facts":
        items = "".join(
            f'<div class="fact"><div class="check">&#10003;</div><div>{esc(t)}'
            + (f'<small>{esc(sm)}</small>' if sm else "") + "</div></div>"
            for t, sm in s["items"])
        body = f'{kicker}<h2>{esc(s["title"])}</h2><div class="facts">{items}</div>'
    elif kind == "proscons":
        body = (f'{kicker}<h2>{esc(s["title"])}</h2><div class="cols">'
                f'<div class="box good"><h3>{esc(s["good_h"])}</h3><p>{esc(s["good"])}</p></div>'
                f'<div class="box bad"><h3>{esc(s["bad_h"])}</h3><p>{esc(s["bad"])}</p></div></div>')
    elif kind == "compare":
        body = (f'{kicker}<h2>{esc(s["title"])}</h2><div class="cols">'
                f'<div class="box bad"><h3>BEFORE</h3><p class="q">{esc(s["before"])}</p></div>'
                f'<div class="box good"><h3>AFTER</h3><p class="q">{esc(s["after"])}</p></div></div>')
    elif kind == "cta":
        src = f'<div class="src">Source: {html.escape(s["source"])}</div>' if s.get("source") else ""
        body = (f'<div class="cta"><h2>{esc(s["title"])}</h2><p>{esc(s["text"])}</p>'
                f'<div class="btns"><div class="btn fill">SAVE</div><div class="btn">FOLLOW {HANDLE}</div></div>'
                f'{src}</div>')
    else:
        raise ValueError(kind)

    swipe = '<span class="swipe">SWIPE &rarr;</span>' if idx < total else f"<span>{HANDLE}</span>"
    if hook_only and theme.get("save_line"):
        swipe = ""   # the arrow under the hook already says "swipe"
    accent = theme["accent"] or c["accent"]
    footer = "" if hook_only else html.escape(c["footer"])
    bottom = "" if photo else f'<div class="bottom"><span>{footer}</span>{swipe}</div>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}{NEUTRAL_CSS}{EDITORIAL_CSS}{PHOTO_CSS}</style></head>
<body class="{body_class}" style="--a:{accent}"><div class="bg"></div><div class="grid"></div>{photo_layer}
<div class="wrap">
  <div class="top"><div class="brand"><span class="dot"></span>{BRAND}</div>
  <div class="count">{idx:02d} / {total:02d}</div></div>
  <div class="main">{body}</div>
  {bottom}
</div>
<script>window.addEventListener('load',function(){{var m=document.querySelector('.main');document.body.dataset.overflow=(m&&m.scrollHeight>m.clientHeight+2)?'1':'0';}});</script></body></html>"""




def find_browser() -> str:
    env = os.environ.get("CHROME_BIN")
    if env and Path(env).exists():
        return env
    for b in BROWSERS:
        if Path(b).exists():
            return b
    for name in ("google-chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    sys.exit("No Edge/Chrome found for rendering. Set CHROME_BIN.")


def render(job: tuple[Path, Path, str]) -> None:
    html_path, png_path, browser = job
    subprocess.run([
        browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
        "--virtual-time-budget=3000",
        "--force-device-scale-factor=1", "--window-size=1080,1350",
        f"--screenshot={png_path}", html_path.as_uri(),
    ], check=True, capture_output=True, timeout=60)




def has_overflow(html_path: Path, browser: str) -> bool:
    """True if the slide's content is taller than its box (text would be clipped)."""
    r = subprocess.run([browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--virtual-time-budget=3000",
                        "--dump-dom", html_path.as_uri()], capture_output=True, text=True, timeout=60)
    return 'data-overflow="1"' in r.stdout
