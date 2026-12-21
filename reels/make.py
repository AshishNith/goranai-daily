"""Build the GoRan AI Daily Reels with HyperFrames.

    python reels/make.py                  # all reels
    python reels/make.py ask-first        # one reel
    python reels/make.py ask-first --no-render   # write the project only
    python reels/make.py ask-first --snap 0.5,3,6 # contact-sheet frames instead of a full render

Pipeline per Reel: Sarvam voice (made on the website) -> Parakeet word times -> beat-grid scene cuts
-> HyperFrames HTML (colour-plane scenes, chat-UI mockup, cursor, kinetic type, captions)
-> ffmpeg mix (voice + music ducked + SFX) -> render -> reels/out/<slug>.mp4
"""
from __future__ import annotations

import difflib
import html
import json
import math
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "src"))
from pipeline import reel as _reel  # noqa: E402  (only for ffmpeg_path)

FFMPEG = _reel.ffmpeg_path()
CLI = Path.home() / ".claude/skills/hyperframes/scripts/plugin-cli.mjs"
W, H = 1080, 1920
LIME, INK, PAPER = "#C6FF3D", "#0B0B0F", "#F4F2EC"
BPM = 120.0
BEAT = 60.0 / BPM          # 0.5 s: scene cuts land on this grid (the music is 120 BPM, first beat at 0.005 s)
VO0 = 0.18                 # voice starts this long after frame 0 (the hook is already on screen)
TAIL = 2.2                 # the closing card holds this long after the last word
ML, TW = 104, 872          # left margin and text width of the main column

GROUNDS = {
    "lime": dict(bg=LIME, ink=INK, acc=INK, accink=LIME),
    "ink": dict(bg=INK, ink="#FFFFFF", acc=LIME, accink=INK),
    "paper": dict(bg=PAPER, ink=INK, acc=INK, accink=LIME),
}
PREFER = {"hook": ["lime"], "text": ["ink", "paper"], "prompt": ["ink", "lime"], "list": ["lime", "paper", "ink"],
          "stat": ["lime", "ink"], "cta": ["lime", "ink"]}
TRANS = ["wipeUp", "iris", "wipeSide", "whip"]

CHAT = {  # illustrative replies for the mock chat window (generic, no invented facts or numbers)
    ("ask-first", 2): ["First, 3 questions:", "What's your goal?", "Who is it for?"],
    ("catch-ai-lies", 2): ["Least sure about:", "numbers and dates."],
    ("catch-ai-lies", 3): ["Sure. Open these:", "• Official page", "• Original source"],
    ("quiz-me", 2): ["Plants make food", "from sunlight.", "Quiz: what do they need?"],
    ("job-gaps", 2): ["Gaps I see:", "• Team leadership", "• Reporting tools"],
}

_ANTON = TTFont(str(ROOT / "assets-src/fonts/Anton-latin.woff2"))
_CM, _HM, _UPM = _ANTON.getBestCmap(), _ANTON["hmtx"], _ANTON["head"].unitsPerEm


def anton_em(text: str) -> float:
    """Width of text in Anton, in em (no kerning)."""
    tot = 0
    for ch in text:
        g = _CM.get(ord(ch))
        if g is None:
            raise ValueError(f"Anton has no glyph for {ch!r} in {text!r}")
        tot += _HM[g][0]
    return tot / _UPM


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def f3(x: float) -> str:
    return f"{x:.3f}"


# ------------------------------------------------------------------ word timing (Parakeet -> script tokens)
def align_words(slug: str, beats: list[dict]) -> list[dict]:
    asr = json.loads((ROOT / "build" / "tr" / f"{slug}.words.json").read_text(encoding="utf-8"))
    toks = []
    for bi, b in enumerate(beats):
        for w in b["say"].split():
            toks.append({"t": w, "beat": bi, "s": None, "e": None})
    sn, an = [norm(t["t"]) for t in toks], [norm(a["text"]) for a in asr]
    sm = difflib.SequenceMatcher(None, sn, an, autojunk=False)
    weight = lambda t: len(norm(t["t"])) + 2
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                toks[i1 + k]["s"], toks[i1 + k]["e"] = asr[j1 + k]["start"], asr[j1 + k]["end"]
        elif op == "replace":
            a, b = asr[j1]["start"], asr[j2 - 1]["end"]
            tw = sum(weight(toks[k]) for k in range(i1, i2))
            t = a
            for k in range(i1, i2):
                d = (b - a) * weight(toks[k]) / tw
                toks[k]["s"], toks[k]["e"] = t, t + d
                t += d
    i, n = 0, len(toks)
    while i < n:                                            # script words the ASR never heard: fill the gap
        if toks[i]["s"] is not None:
            i += 1
            continue
        j = i
        while j < n and toks[j]["s"] is None:
            j += 1
        a = toks[i - 1]["e"] if i > 0 else 0.0
        b = toks[j]["s"] if j < n else a + 0.3 * (j - i)
        tw = sum(weight(toks[k]) for k in range(i, j))
        t = a
        for k in range(i, j):
            d = (b - a) * weight(toks[k]) / tw
            toks[k]["s"], toks[k]["e"] = t, t + d
            t += d
        i = j
    for t in toks:
        t["s"], t["e"] = round(VO0 + t["s"], 3), round(VO0 + t["e"], 3)
    return toks


def boundaries(toks: list[dict], nbeats: int, total: float) -> list[float]:
    first = {}
    for t in toks:
        first.setdefault(t["beat"], t["s"])
    B = [0.0]
    for i in range(1, nbeats):
        f = first[i]
        cands = [k * BEAT for k in range(int(f / BEAT) + 2) if f - 0.38 <= k * BEAT <= f - 0.02]
        b = min(cands, key=lambda x: abs(x - (f - 0.14))) if cands else f - 0.14
        b = max(b, B[-1] + 1.2)
        B.append(round(b, 3))
    return B + [total]


# ------------------------------------------------------------------ HTML pieces
def fit_lines(lines: list[str], cap: int, width: float = TW, min_ratio: float = 0.0) -> list[int]:
    sizes = [int(min(cap, width / anton_em(ln))) for ln in lines]
    if min_ratio:
        top = max(sizes)
        sizes = [max(s, int(top * min_ratio)) for s in sizes]
        sizes = [min(s, int(width / anton_em(ln))) for s, ln in zip(sizes, lines)]
    if sum(sizes) > 680:                                   # keep the block clear of the captions
        k = 680 / sum(sizes)
        sizes = [int(x * k) for x in sizes]
    return sizes


def hl_split(line: str, hl: str) -> str:
    """HTML of one line with the first word matching the highlight wrapped in .hl (block + text)."""
    out, done = [], False
    for w in line.split(" "):
        if not done and hl and norm(w) == norm(hl.split(" ")[0]) and norm(w):
            out.append(f'<span class="wd hl"><i class="bk"></i><span class="tx">{esc(w)}</span></span>')
            done = True
        else:
            out.append(f'<span class="wd"><span class="tx">{esc(w)}</span></span>')
    return " ".join(out)


def word_time(toks: list[dict], beat: int, word: str, after: float = 0.0) -> float | None:
    for t in toks:
        if t["beat"] == beat and t["s"] >= after and norm(t["t"]) == norm(word):
            return t["s"]
    return None


class Scene:
    def __init__(self, i, st, en, card, ground, tr, toks, slug):
        self.i, self.st, self.en, self.card, self.g, self.tr = i, st, en, card, ground, tr
        self.toks = [t for t in toks if t["beat"] == i]
        self.slug = slug
        self.js: list[str] = []
        self.sfx: list[tuple[str, float, float]] = []
        self.inner = ""
        self.a = 0.0 if i == 0 else st + 0.14        # when this scene's content may start landing


def hl_reveal(sc: Scene, sel: str, tw: float, flip: bool = True) -> None:
    sc.js.append(f'tl.fromTo("{sel} .hl .bk",{{scaleX:0,transformOrigin:"0% 50%"}},{{scaleX:1,duration:.28,ease:"power4.out"}},{f3(tw - 0.05)});')
    if flip:
        sc.js.append(f'tl.to("{sel} .hl .tx",{{color:"{GROUNDS[sc.g]["accink"]}",duration:.05}},{f3(tw - 0.02)});')
    sc.sfx.append(("pop", tw - 0.03, 0.5))


def build_text(sc: Scene, variant: int) -> str:
    c, i, a = sc.card, sc.i, sc.a
    lines = c["lines"]
    sizes = fit_lines(lines, 250 if len(lines) < 3 else 200, min_ratio=0.62)
    tot = sum(sizes)
    top = max(300, int(660 - tot / 2))
    hl = c.get("hl", "")
    kind = "mask" if variant % 2 == 0 else "blur"
    style = "bar" if variant % 3 == 2 else "block"
    out = []
    if style == "bar":
        out.append(f"<style>#p{i} .bk{{top:auto;height:.15em;bottom:-.03em}}</style>")
    out.append(f'<div class="ct" id="ct{i}" style="left:{ML}px;top:{top}px;width:{TW}px">')
    for j, (ln, size) in enumerate(zip(lines, sizes)):
        out.append(f'<div class="mk"><div class="ln" id="l{i}_{j}" style="font-size:{size}px">{hl_split(ln, hl)}</div></div>')
    out.append("</div>")
    for j in range(len(lines)):
        if kind == "mask":
            sc.js.append(f'tl.fromTo("#l{i}_{j}",{{yPercent:112}},{{yPercent:0,duration:.5,ease:"expo.out"}},{f3(a + j * 0.1)});')
            sc.sfx.append(("tick", a + j * 0.1 + 0.04, 0.35))
        else:
            sc.js.append(f'tl.fromTo("#l{i}_{j} .wd",{{opacity:0,filter:"blur(10px)",y:26}},{{opacity:1,filter:"blur(0px)",y:0,duration:.34,ease:"power3.out",stagger:.075}},{f3(a + j * 0.16)});')
            sc.sfx.append(("tick", a + j * 0.16 + 0.04, 0.35))
    tw = word_time(sc.toks, i, hl.split(" ")[0]) if hl else None
    tw = max(tw if tw is not None else a + 0.6, a + 0.3)
    hl_reveal(sc, f"#p{i}", tw, flip=(style == "block"))
    return "".join(out)


def build_hook(sc: Scene) -> str:
    c, i, a = sc.card, sc.i, sc.a
    lines = c["lines"]
    sizes = fit_lines(lines, 360, min_ratio=0.5)
    top = max(290, int(650 - sum(sizes) / 2))
    hl = c.get("hl", "")
    out = [f'<div class="ct" id="ct{i}" style="left:{ML}px;top:{top}px;width:{TW}px">']
    for j, (ln, size) in enumerate(zip(lines, sizes)):
        out.append(f'<div class="mk"><div class="ln" id="l{i}_{j}" style="font-size:{size}px">{hl_split(ln, hl)}</div></div>')
    out.append("</div>")
    for j in range(len(lines)):
        sc.js.append(f'tl.fromTo("#l{i}_{j}",{{scale:1.55,opacity:0,filter:"blur(14px)",transformOrigin:"0% 60%"}},{{scale:1,opacity:1,filter:"blur(0px)",duration:.32,ease:"expo.out"}},{f3(a + j * 0.06)});')
    end = a + (len(lines) - 1) * 0.06 + 0.3
    sc.js.append(f'tl.to("#ct{i}",{{x:9,y:-5,duration:.033,ease:"power2.out"}},{f3(end)});')
    sc.js.append(f'tl.to("#ct{i}",{{x:-6,y:4,duration:.033,ease:"power2.out"}},{f3(end + .033)});')
    sc.js.append(f'tl.to("#ct{i}",{{x:0,y:0,duration:.05,ease:"power2.out"}},{f3(end + .066)});')
    sc.sfx.append(("thud", a + 0.08, 0.9))
    tw = word_time(sc.toks, i, hl.split(" ")[0]) if hl else None
    tw = max(tw if tw is not None else a + 1.0, end + 0.08)
    hl_reveal(sc, f"#p{i}", tw)
    return "".join(out)


def build_list(sc: Scene) -> str:
    c, i = sc.card, sc.i
    items = c["items"]
    n = len(items)
    parsed = []
    for it in items:
        m = re.match(r"^(\d)\s+(.*)$", it)
        if m:
            parsed.append((m.group(1), m.group(2).upper(), m.group(2).split()[-1]))
        else:
            caps = [w for w in it.split() if w.isupper()]
            parsed.append((None, it.upper(), caps[-1] if caps else it.split()[-1]))
    rh = 214
    top = max(300, int(650 - n * rh / 2))
    size = min(int((TW - 190) / max(anton_em(p[1]) for p in parsed)), 128)
    accink = GROUNDS[sc.g]["accink"]
    out = [f'<div class="ct" id="ct{i}" style="left:{ML}px;top:{top}px;width:{TW}px">']
    times, prev = [], sc.a
    for j, (num, label, key) in enumerate(parsed):
        t = word_time(sc.toks, i, key, prev - 0.01)
        if t is None:
            t = sc.a + 0.15 + j * (sc.en - sc.a - 1.0) / n
        t = max(t - 0.18, prev + 0.35) if j else min(max(t - 0.18, sc.a), sc.a + 0.3)   # row 1 never leaves the scene empty
        prev = t
        times.append(t)
        badge = (f'<span class="nm">{num}</span>' if num else
                 f'<svg class="ck" viewBox="0 0 40 40" width="96" height="96"><path id="ck{i}_{j}" d="M7 21 L16 30 L33 10" fill="none" stroke="{accink}" stroke-width="6.5" stroke-linecap="square" pathLength="100" stroke-dasharray="100" stroke-dashoffset="100"/></svg>')
        out.append(f'<div class="row" id="r{i}_{j}" style="height:{rh}px"><div class="rule" id="ru{i}_{j}"></div>'
                   f'<div class="bd" id="bd{i}_{j}">{badge}</div>'
                   f'<div class="mk" style="flex:1"><div class="ln" id="l{i}_{j}" style="font-size:{size}px">{hl_split(label, key)}</div></div></div>')
    out.append("</div>")
    for j in range(n):
        t = times[j]
        sc.js.append(f'tl.fromTo("#ru{i}_{j}",{{scaleX:0,transformOrigin:"0% 50%"}},{{scaleX:1,duration:.4,ease:"expo.out"}},{f3(t)});')
        sc.js.append(f'tl.fromTo("#bd{i}_{j}",{{scale:.2,opacity:0,transformOrigin:"50% 50%"}},{{scale:1,opacity:1,duration:.34,ease:"back.out(1.5)"}},{f3(t + .05)});')
        sc.js.append(f'tl.fromTo("#l{i}_{j}",{{yPercent:112}},{{yPercent:0,duration:.46,ease:"expo.out"}},{f3(t + .1)});')
        sc.js.append(f'tl.fromTo("#r{i}_{j} .hl .bk",{{scaleX:0,transformOrigin:"0% 50%"}},{{scaleX:1,duration:.26,ease:"power4.out"}},{f3(t + .32)});')
        sc.js.append(f'tl.to("#r{i}_{j} .hl .tx",{{color:"{accink}",duration:.05}},{f3(t + .31)});')
        if not parsed[j][0]:
            sc.js.append(f'tl.fromTo("#ck{i}_{j}",{{strokeDashoffset:100}},{{strokeDashoffset:0,duration:.28,ease:"power2.out"}},{f3(t + .22)});')
        sc.sfx.append(("pop", t + 0.08, 0.55))
    return "".join(out)


def build_stat(sc: Scene) -> str:
    c, i, a = sc.card, sc.i, sc.a
    big = c["big"]
    m = re.match(r"^(\d+)(.*)$", big)
    num, suf = int(m.group(1)), m.group(2)
    size = int(min(430, TW / anton_em(big)))
    acc = GROUNDS[sc.g]["acc"]
    out = (f'<div class="ct" id="ct{i}" style="left:{ML}px;top:360px;width:{TW}px">'
           f'<div class="mk"><div class="ln" id="tg{i}" style="font-size:96px">{esc(c["tag"].upper())}</div></div>'
           f'<div class="ln" id="bn{i}" style="font-size:{size}px;line-height:.98;margin-top:10px">0{esc(suf)}</div>'
           f'<div class="mk"><div class="ln" id="lb{i}" style="font-size:104px">{hl_split(c["small"].upper(), c["small"].split()[-1])}</div></div>'
           f'<svg id="st{i}" viewBox="-50 -50 100 100" width="150" height="150" style="position:absolute;right:0;top:-10px"><path d="M0,-44 L12.9,-15.5 L43.6,-13.6 L19.7,6.4 L27.1,36.6 L0,20 L-27.1,36.6 L-19.7,6.4 L-43.6,-13.6 L-12.9,-15.5 Z" fill="{acc}"/></svg></div>')
    sc.js.append(f'tl.fromTo("#tg{i}",{{yPercent:112}},{{yPercent:0,duration:.45,ease:"expo.out"}},{f3(a)});')
    sc.js.append(f'tl.fromTo("#bn{i}",{{opacity:0,y:60}},{{opacity:1,y:0,duration:.3,ease:"expo.out"}},{f3(a + .12)});')
    sc.js.append(f'(function(){{var o={{v:0}},el=document.getElementById("bn{i}");tl.to(o,{{v:{num},duration:1.25,ease:"power3.out",onUpdate:function(){{el.textContent=Math.round(o.v)+"{suf}";}}}},{f3(a + .2)});}})();')
    sc.js.append(f'tl.fromTo("#st{i}",{{scale:0,rotation:-90,transformOrigin:"50% 50%"}},{{scale:1,rotation:0,duration:.5,ease:"back.out(1.6)"}},{f3(a + .3)});')
    sc.js.append(f'tl.fromTo("#lb{i}",{{yPercent:112}},{{yPercent:0,duration:.45,ease:"expo.out"}},{f3(a + .95)});')
    hl_reveal(sc, f"#lb{i}", a + 1.45)
    sc.sfx += [("pop", a + 0.32, 0.6), ("tick", a + 0.2, 0.4)]
    return out


def cursor_svg(cid: str) -> str:
    return (f'<svg id="{cid}" class="cur" width="58" height="82" viewBox="0 0 28 41"><path d="M1.5 1.5 L1.5 31 L9 24.5 L14.5 37.5 L20 35 L14.6 22.4 L25 22 Z" '
            f'fill="#0B0B0F" stroke="#FFFFFF" stroke-width="2.2" stroke-linejoin="round"/></svg>')


def build_chat(sc: Scene) -> str:
    c, i = sc.card, sc.i
    text = c["text"]
    reply = CHAT.get((sc.slug, i), ["Sure. Here you go."])
    en, a = sc.en, sc.a
    D = en - a
    cx, cy, cw, chh = 90, 290, 900, 740
    top_in = a + 0.28
    Td = min(1.1, max(0.55, 0.27 * D))
    t_send = top_in + Td + 0.24
    nW = sum(len(r.split()) for r in reply)
    t_rep = t_send + 0.78
    sp = max(0.04, min(0.075, (en - t_rep - 0.55) / max(nW, 1)))
    spans = "".join(f'<span class="ch">{esc(ch)}</span>' for ch in text)
    rep_lines = []
    for r in reply:
        ws = " ".join('<span class="rw">' + esc(w) + "</span>" for w in r.split())
        rep_lines.append('<div class="rl">' + ws + "</div>")
    rep_html = "".join(rep_lines)
    out = (f'<div class="chat" id="chat{i}" style="left:{cx}px;top:{cy}px;width:{cw}px;height:{chh}px">'
           f'<div class="chd"><div class="av"><svg viewBox="-12 -12 24 24" width="40" height="40"><path d="M0,-10 L2.6,-2.6 L10,0 L2.6,2.6 L0,10 L-2.6,2.6 L-10,0 L-2.6,-2.6 Z" fill="{LIME}"/></svg></div>'
           f'<div class="nmx"><b>AI Assistant</b><span><i class="dot"></i>Online</span></div></div>'
           f'<div class="msgs">'
           f'<div class="bub user" id="ub{i}">{esc(text)}</div>'
           f'<div class="bub ai dots" id="db{i}"><i></i><i></i><i></i></div>'
           f'<div class="bub ai" id="ab{i}">{rep_html}</div></div>'
           f'<div class="comp" id="cp{i}"><div class="typed" id="ty{i}">{spans}<b class="caret" id="cr{i}"></b></div>'
           f'<div class="send" id="sd{i}"><svg viewBox="0 0 24 24" width="40" height="40"><path d="M12 19 V6 M6 11.5 L12 5.5 L18 11.5" fill="none" stroke="#0B0B0F" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg></div></div>'
           f'</div>{cursor_svg(f"cu{i}")}')
    js = sc.js
    js.append(f'tl.fromTo("#chat{i}",{{y:220,opacity:0,scale:.94,transformOrigin:"50% 100%"}},{{y:0,opacity:1,scale:1,duration:.55,ease:"expo.out"}},{f3(a)});')
    js.append(f'tl.fromTo("#sd{i}",{{backgroundColor:"#D8D8D0"}},{{backgroundColor:"{LIME}",duration:.2}},{f3(top_in)});')
    js.append(f'tl.set("#ub{i},#db{i},#ab{i}",{{opacity:0}},0);')
    js.append(f'(function(){{var cs=document.querySelectorAll("#ty{i} .ch");var t0={f3(top_in)},t1={f3(top_in + Td)};'
              f'cs.forEach(function(el,k){{tl.set(el,{{opacity:1}},t0+(t1-t0)*k/cs.length);}});}})();')
    js.append(f'tl.set("#cr{i}",{{opacity:0}},{f3(t_send)});')
    for k in range(int(Td / 0.11)):
        sc.sfx.append(("tick", top_in + k * 0.11, 0.28))
    sx, sy = cx + cw - 30 - 12 - 40, cy + chh - 28 - 12 - 40
    js.append(f'tl.fromTo("#cu{i}",{{x:1180,y:1380,opacity:1}},{{x:{sx},y:{sy},duration:{f3(max(.4, t_send - top_in - 0.1))},ease:"power3.out"}},{f3(top_in + 0.06)});')
    js.append(f'tl.to("#cu{i}",{{scale:.8,duration:.06,transformOrigin:"0% 0%"}},{f3(t_send - .03)});')
    js.append(f'tl.to("#cu{i}",{{scale:1,duration:.12,ease:"power2.out"}},{f3(t_send + .03)});')
    js.append(f'tl.to("#sd{i}",{{scale:.88,duration:.06}},{f3(t_send - .03)});')
    js.append(f'tl.to("#sd{i}",{{scale:1,duration:.14,ease:"power2.out"}},{f3(t_send + .03)});')
    sc.sfx += [("tap", t_send - 0.03, 0.8), ("ding", t_send + 0.06, 0.45)]
    js.append(f'tl.to("#cu{i}",{{x:{sx + 120},y:{sy + 140},opacity:0,duration:.35,ease:"power2.in"}},{f3(t_send + .3)});')
    js.append(f'tl.set("#ty{i}",{{opacity:0}},{f3(t_send + .02)});')
    js.append(f'tl.to("#cp{i}",{{height:104,duration:.35,ease:"power3.inOut"}},{f3(t_send + .05)});')
    js.append(f'tl.fromTo("#ub{i}",{{opacity:0,scale:.8,y:90,transformOrigin:"100% 100%"}},{{opacity:1,scale:1,y:0,duration:.4,ease:"expo.out",immediateRender:false}},{f3(t_send + .06)});')
    js.append(f'tl.fromTo("#db{i}",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.25,ease:"power3.out",immediateRender:false}},{f3(t_send + .42)});')
    js.append(f'tl.fromTo("#db{i} i",{{y:0}},{{y:-10,duration:.18,ease:"sine.inOut",yoyo:true,repeat:3,stagger:.1,immediateRender:false}},{f3(t_send + .46)});')
    js.append(f'tl.to("#db{i}",{{opacity:0,duration:.1}},{f3(t_rep - .08)});')
    js.append(f'tl.set("#db{i}",{{display:"none"}},{f3(t_rep - .03)});')
    js.append(f'tl.fromTo("#ab{i}",{{opacity:0,scale:.9,y:30,transformOrigin:"0% 0%"}},{{opacity:1,scale:1,y:0,duration:.3,ease:"expo.out",immediateRender:false}},{f3(t_rep - .04)});')
    js.append(f'tl.fromTo("#ab{i} .rw",{{opacity:0,y:8}},{{opacity:1,y:0,duration:.14,ease:"power2.out",stagger:{sp:.3f},immediateRender:false}},{f3(t_rep)});')
    for k in range(0, nW, 3):
        sc.sfx.append(("tick", t_rep + k * sp, 0.22))
    return out


def build_cta(sc: Scene) -> str:
    c, i, a = sc.card, sc.i, sc.a
    lines = c["lines"]
    sizes = fit_lines(lines, 210, min_ratio=0.62)
    top = 290
    hl = c.get("hl", "")
    out = [f'<div class="ct" id="ct{i}" style="left:{ML}px;top:{top}px;width:{TW}px">']
    for j, (ln, size) in enumerate(zip(lines, sizes)):
        out.append(f'<div class="mk"><div class="ln" id="l{i}_{j}" style="font-size:{size}px">{hl_split(ln, hl)}</div></div>')
    out.append("</div>")
    py = top + sum(sizes) + 50
    out.append(f'<div class="prof" id="pf{i}" style="left:{ML}px;top:{py}px;width:{TW}px">'
               f'<img class="pic" src="assets/profile_pic.png" width="190" height="190">'
               f'<div class="hn"><div class="ln" style="font-size:92px">@GORANAI.DAILY</div><div class="sub">AI news, tools and tips. Daily.</div></div></div>')
    by = py + 190 + 34
    out.append(f'<div class="fbtn" id="fb{i}" style="left:{ML}px;top:{by}px;width:{TW}px;height:112px">'
               f'<span class="f1 ln" style="font-size:78px">FOLLOW</span><span class="f2 ln" style="font-size:78px">FOLLOWING</span></div>')
    out.append(cursor_svg(f"cu{i}"))
    for j in range(len(lines)):
        sc.js.append(f'tl.fromTo("#l{i}_{j}",{{yPercent:112}},{{yPercent:0,duration:.5,ease:"expo.out"}},{f3(a + j * 0.1)});')
        sc.sfx.append(("tick", a + j * 0.1 + 0.05, 0.35))
    tw = word_time(sc.toks, i, hl.split(" ")[0]) if hl else None
    tw = max(tw if tw is not None else a + 0.5, a + 0.3)
    hl_reveal(sc, f"#p{i}", tw)
    tp = a + 0.75
    sc.js.append(f'tl.fromTo("#pf{i}",{{opacity:0,y:60}},{{opacity:1,y:0,duration:.5,ease:"expo.out"}},{f3(tp)});')
    sc.js.append(f'tl.fromTo("#fb{i}",{{opacity:0,y:60}},{{opacity:1,y:0,duration:.5,ease:"expo.out"}},{f3(tp + .12)});')
    sc.sfx += [("pop", tp + .05, 0.5)]
    tcl = max(tp + 1.0, sc.en - 2.3)
    bx, byc = ML + TW - 170, by + 40
    sc.js.append(f'tl.fromTo("#cu{i}",{{x:1180,y:1420,opacity:1}},{{x:{bx},y:{byc},duration:.55,ease:"power3.out"}},{f3(tcl - .6)});')
    sc.js.append(f'tl.to("#cu{i}",{{scale:.8,duration:.06,transformOrigin:"0% 0%"}},{f3(tcl - .03)});')
    sc.js.append(f'tl.to("#cu{i}",{{scale:1,duration:.12,ease:"power2.out"}},{f3(tcl + .03)});')
    sc.js.append(f'tl.to("#fb{i}",{{scale:.97,duration:.06,transformOrigin:"50% 50%"}},{f3(tcl - .03)});')
    sc.js.append(f'tl.to("#fb{i}",{{scale:1,duration:.14,ease:"power2.out"}},{f3(tcl + .03)});')
    sc.js.append(f'tl.to("#fb{i}",{{backgroundColor:"#FFFFFF",duration:.12}},{f3(tcl)});')
    sc.js.append(f'tl.to("#fb{i} .f1",{{opacity:0,duration:.08}},{f3(tcl)});')
    sc.js.append(f'tl.fromTo("#fb{i} .f2",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.25,ease:"expo.out"}},{f3(tcl + .02)});')
    sc.js.append(f'tl.to("#cu{i}",{{y:{byc + 160},x:{bx + 80},opacity:0,duration:.4,ease:"power2.in"}},{f3(tcl + .45)});')
    sc.sfx += [("tap", tcl - 0.03, 0.8), ("ding", tcl + 0.04, 0.5)]
    return "".join(out)


def ghost_word(sc: Scene) -> str:
    c = sc.card
    w = c.get("hl") or (c.get("lines") or c.get("items") or [c.get("text") or c.get("tag") or "AI"])[-1]
    w = (re.sub(r"[^A-Za-z0-9' ]", "", str(w)).split() or ["AI"])[-1].upper()
    size = int(min(720, 1000 / max(anton_em(w), 1)))
    return f'<div class="ghost" data-layout-ignore id="gh{sc.i}" style="font-size:{size}px">{esc(w)}</div>'


# ------------------------------------------------------------------ whole composition
CSS = """
*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1080px;height:1920px;overflow:hidden;background:#0B0B0F}
#root{position:relative;width:1080px;height:1920px;overflow:hidden;font-family:'Inter',sans-serif}
.sc{position:absolute;inset:0}
.pl{position:absolute;inset:0;overflow:hidden;color:var(--ink)}
.g-lime{background:#C6FF3D;--ink:#0B0B0F}.g-ink{background:#0B0B0F;--ink:#FFFFFF}.g-paper{background:#F4F2EC;--ink:#0B0B0F}
.ghost{position:absolute;left:-30px;top:1230px;font-family:'Anton',sans-serif;line-height:.9;white-space:nowrap;color:var(--ink);opacity:.1;text-transform:uppercase}
.ct{position:absolute}
.mk{overflow:hidden;padding:.08em .25em .06em .02em;margin:-.08em -.25em -.06em -.02em}
.ln{font-family:'Anton',sans-serif;text-transform:uppercase;line-height:1;white-space:nowrap;color:var(--ink);letter-spacing:.004em}
.wd{display:inline-block;position:relative}
.hl{z-index:0}.hl .bk{position:absolute;left:-.1em;right:-.1em;top:.02em;bottom:-.02em;z-index:-1;background:var(--accbg)}
.tx{position:relative}
.row{position:relative;display:flex;align-items:center;gap:34px}
.rule{position:absolute;left:0;right:0;top:0;height:6px;background:var(--ink)}
.bd{flex:none;width:150px;height:150px;background:var(--accbg);display:flex;align-items:center;justify-content:center}
.nm{font-family:'Anton',sans-serif;font-size:120px;line-height:1;color:var(--accink)}
.cur{position:absolute;left:0;top:0;z-index:60;opacity:0;filter:drop-shadow(0 6px 8px rgba(0,0,0,.35))}
.chat{position:absolute;background:#fff;border-radius:56px;box-shadow:0 36px 70px rgba(0,0,0,.30);overflow:hidden;color:#0B0B0F}
.chd{position:absolute;left:0;right:0;top:0;height:128px;border-bottom:3px solid #EEEEE8;display:flex;align-items:center;gap:22px;padding:0 40px}
.av{width:72px;height:72px;border-radius:50%;background:#0B0B0F;display:flex;align-items:center;justify-content:center}
.nmx b{display:block;font-size:36px;font-weight:800}.nmx span{display:flex;align-items:center;gap:10px;font-size:26px;font-weight:600;color:#7A7A72}
.dot{display:block;width:14px;height:14px;border-radius:50%;background:#34C759}
.msgs{position:absolute;left:34px;right:34px;top:150px;display:flex;flex-direction:column;gap:22px}
.bub{max-width:700px;font-size:41px;font-weight:600;line-height:1.26;padding:26px 34px}
.bub.user{align-self:flex-end;background:#0B0B0F;color:#fff;border-radius:40px 40px 10px 40px}
.bub.ai{align-self:flex-start;background:#EFEFE9;color:#0B0B0F;border-radius:40px 40px 40px 10px}
.bub.dots{display:flex;gap:12px;padding:30px 36px;overflow:hidden}
.bub.dots i{display:block;width:18px;height:18px;border-radius:50%;background:#8A8A82}
.rl{white-space:nowrap}.rw{display:inline-block;margin-right:.28em}
.comp{position:absolute;left:30px;right:30px;bottom:28px;height:262px;background:#F1F1EB;border-radius:48px;overflow:hidden}
.typed{position:absolute;left:38px;right:130px;top:34px;font-size:44px;font-weight:600;line-height:1.28;color:#0B0B0F}
.ch{opacity:0}.caret{display:inline-block;width:5px;height:1.05em;background:#0B0B0F;vertical-align:-.15em;margin-left:3px}
.send{position:absolute;right:12px;bottom:12px;width:80px;height:80px;border-radius:50%;background:#D8D8D0;display:flex;align-items:center;justify-content:center}
.prof{position:absolute;display:flex;align-items:center;gap:34px}
.pic{border-radius:50%;object-fit:cover;border:8px solid var(--ink)}
.hn .sub{font-family:'Inter',sans-serif;font-weight:700;font-size:34px;margin-top:10px;color:var(--ink);opacity:.8}
.fbtn{position:absolute;background:#0B0B0F;display:flex;align-items:center;justify-content:center;overflow:hidden}
.fbtn .ln{position:absolute;color:#C6FF3D}
.fbtn .f2{opacity:0;color:#0B0B0F}
.g-ink .fbtn{background:#C6FF3D}.g-ink .fbtn .ln{color:#0B0B0F}
#cap{position:absolute;left:90px;top:1030px;width:900px;height:220px;z-index:100}
.grp{position:absolute;left:0;right:0;bottom:0;display:flex;justify-content:center;gap:0 30px;white-space:nowrap}
.w{display:inline-block;font-family:'Anton',sans-serif;font-size:100px;line-height:1.05;text-transform:uppercase;color:#fff;-webkit-text-stroke:10px #0B0B0F;paint-order:stroke fill}
#grain{position:absolute;inset:0;z-index:200;background:url(assets/grain.png) 0 0/1080px 1920px;opacity:.5;pointer-events:none}
"""

FONTS = "@font-face{font-family:'Anton';src:url(assets/fonts/Anton-latin.woff2) format('woff2');font-weight:400}"


def build_html(spec: dict, toks: list[dict], total: float) -> tuple[str, list[tuple[str, float, float]], list[float]]:
    beats = spec["beats"]
    slug = spec["slug"]
    B = boundaries(toks, len(beats), total)
    grounds, prev = [], None
    for b in beats:
        opts = [g for g in PREFER[b["card"]["type"]] if g != prev] or PREFER[b["card"]["type"]]
        grounds.append(opts[0])
        prev = opts[0]
    scenes: list[Scene] = []
    ti = 0
    for i, b in enumerate(beats):
        sc = Scene(i, B[i], B[i + 1], b["card"], grounds[i], TRANS[(i - 1) % len(TRANS)] if i else "", toks, slug)
        typ = b["card"]["type"]
        if typ == "hook":
            sc.inner = build_hook(sc)
        elif typ == "text":
            sc.inner = build_text(sc, ti)
            ti += 1
        elif typ == "list":
            sc.inner = build_list(sc)
        elif typ == "stat":
            sc.inner = build_stat(sc)
        elif typ == "prompt":
            sc.inner = build_chat(sc)
        else:
            sc.inner = build_cta(sc)
        scenes.append(sc)
    parts, tl, sfx = [], [], []
    for sc in scenes:
        g = GROUNDS[sc.g]
        life_end = (sc.en + 0.6) if sc.i < len(scenes) - 1 else total
        vis_start = max(0.0, sc.st - 0.02)
        style = f'--accbg:{g["acc"]};--accink:{g["accink"]};'
        parts.append(f'<div class="clip sc" id="s{sc.i}" data-start="{f3(vis_start)}" data-duration="{f3(life_end - vis_start)}" data-track-index="{sc.i + 1}" style="z-index:{10 + sc.i}">'
                     f'<div class="pl g-{sc.g}" id="p{sc.i}" style="{style}">{ghost_word(sc)}{sc.inner}</div></div>')
        tl += sc.js
        sfx += sc.sfx
        tl.append(f'tl.fromTo("#gh{sc.i}",{{x:0}},{{x:-150,duration:{f3(life_end - sc.st)},ease:"none"}},{f3(sc.st)});')
        if sc.i > 0:                                   # transition into this scene
            t0, d = sc.st, 0.42
            p, q = f"#p{sc.i}", f"#p{sc.i - 1}"
            if sc.tr == "wipeUp":
                tl.append(f'tl.fromTo("{p}",{{clipPath:"inset(100% 0% 0% 0%)"}},{{clipPath:"inset(0% 0% 0% 0%)",duration:{d},ease:"power3.inOut"}},{f3(t0)});')
                tl.append(f'tl.fromTo("{q}",{{y:0}},{{y:-110,duration:{d},ease:"power2.in"}},{f3(t0)});')
            elif sc.tr == "wipeSide":
                tl.append(f'tl.fromTo("{p}",{{clipPath:"inset(0% 0% 0% 100%)"}},{{clipPath:"inset(0% 0% 0% 0%)",duration:{d},ease:"power3.inOut"}},{f3(t0)});')
                tl.append(f'tl.fromTo("{q}",{{x:0}},{{x:-160,duration:{d},ease:"power2.in"}},{f3(t0)});')
            elif sc.tr == "iris":
                cx, cy = (910, 650) if scenes[sc.i - 1].card["type"] == "prompt" else (540, 700)
                tl.append(f'tl.fromTo("{p}",{{clipPath:"circle(0px at {cx}px {cy}px)"}},{{clipPath:"circle(2200px at {cx}px {cy}px)",duration:.55,ease:"power2.inOut"}},{f3(t0)});')
            else:  # whip
                tl.append(f'tl.fromTo("{p}",{{x:1080,filter:"blur(26px)"}},{{x:0,filter:"blur(0px)",duration:.4,ease:"power4.out"}},{f3(t0)});')
                tl.append(f'tl.fromTo("{q}",{{x:0,filter:"blur(0px)"}},{{x:-320,filter:"blur(18px)",duration:.4,ease:"power3.in"}},{f3(t0)});')
            sfx.append(("whoosh", t0 - 0.05, 0.55))
    groups, cur = [], []                               # captions: groups of up to 3 words
    for w in toks:
        lab = re.sub(r"[.,:;!?]+$", "", w["t"]).upper()
        item = {**w, "label": lab}
        if cur:
            chars = sum(len(x["label"]) + 1 for x in cur) + len(lab)
            if len(cur) >= 3 or chars > 19 or re.search(r"[.,?:;!]$", cur[-1]["t"]):
                groups.append(cur)
                cur = []
        cur.append(item)
    if cur:
        groups.append(cur)
    cap = []
    for gi, g in enumerate(groups):
        gs = max(0.0, g[0]["s"] - 0.04)
        last_g = gi + 1 == len(groups)
        if last_g:
            ge = min(total, g[-1]["e"] + 1.2)
        else:
            nxt = groups[gi + 1][0]["s"] - 0.03
            ge = max(min(nxt, g[-1]["e"] + 0.32), g[-1]["e"] + 0.05)
            ge = max(min(ge, nxt), gs + 0.12)          # never overlap the next group
        spans = "".join(f'<span class="w" id="g{gi}w{k}">{esc(x["label"])}</span>' for k, x in enumerate(g))
        cap.append(f'<div class="clip grp" id="g{gi}" data-start="{f3(gs)}" data-duration="{f3(ge - gs)}" data-track-index="40">{spans}</div>')
        tl.append(f'tl.fromTo("#g{gi}",{{y:26,opacity:0}},{{y:0,opacity:1,duration:.12,ease:"power3.out"}},{f3(gs)});')
        for k, x in enumerate(g):
            tl.append(f'tl.fromTo("#g{gi}w{k}",{{scale:1,color:"#ffffff"}},{{scale:1.08,color:"{LIME}",duration:.07,ease:"power2.out",immediateRender:false}},{f3(x["s"])});')
            tl.append(f'tl.to("#g{gi}w{k}",{{scale:1,color:"#ffffff",duration:.09,ease:"power2.in"}},{f3(max(x["e"] - 0.06, x["s"] + 0.08))});')
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width={W}, height={H}">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
<style>{FONTS}{CSS}</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{f3(total)}" data-width="{W}" data-height="{H}">
{"".join(parts)}
<div id="cap">{"".join(cap)}</div>
<div id="grain"></div>
<audio id="mix" src="assets/mix.wav" class="clip" data-start="0" data-duration="{f3(total)}" data-track-index="90" data-volume="1"></audio>
</div>
<script>
const tl = gsap.timeline({{ paused: true }});
{chr(10).join(tl)}
window.__timelines["main"] = tl;
tl.seek(0);
</script></body></html>"""
    return doc, sfx, B


# ------------------------------------------------------------------ audio mix
def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p)) as w:
        n, ch = w.getnframes(), w.getnchannels()
        a = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32) / 32768.0
    return a.reshape(-1, ch).mean(axis=1) if ch > 1 else a


def make_mix(wav: Path, total: float, sfx: list[tuple[str, float, float]], out: Path, proj: Path) -> None:
    sr = 44100
    track = np.zeros(int((total + 1) * sr), dtype=np.float32)
    cache: dict[str, np.ndarray] = {}
    for name, t, vol in sfx:
        if name not in cache:
            cache[name] = read_wav(ROOT / "sfx" / f"{name}.wav")
        s = cache[name]
        k = int(max(t, 0) * sr)
        seg = s[: max(0, len(track) - k)]
        track[k:k + len(seg)] += seg * vol * 0.55
    sfx_wav = proj / "assets" / "sfx_track.wav"
    with wave.open(str(sfx_wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.clip(track, -1, 1) * 32767).astype("<i2").tobytes())
    d = int(VO0 * 1000)
    fc = (f"[0:a]aresample={sr},aformat=channel_layouts=stereo,adelay={d}|{d},apad=whole_dur={total}[v];"
          f"[1:a]aresample={sr},aformat=channel_layouts=stereo,atrim=0:{total},afade=t=in:d=0.5,afade=t=out:st={total - 1.4}:d=1.4,volume=0.9[m];"
          f"[v]asplit[v1][v2];[m][v2]sidechaincompress=threshold=0.025:ratio=9:attack=12:release=380[md];"
          f"[2:a]aresample={sr},aformat=channel_layouts=stereo[s];"
          f"[v1][md][s]amix=inputs=3:normalize=0:duration=longest,atrim=0:{total},alimiter=limit=0.93[o]")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(wav), "-i", str(ROOT / "assets-src" / "bgm.wav"), "-i", str(sfx_wav),
                    "-filter_complex", fc, "-map", "[o]", "-ar", str(sr), "-ac", "2", str(out)], check=True)


# ------------------------------------------------------------------ run
def cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(CLI), *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def make(spec: dict, render: bool = True, snap: str = "") -> Path | None:
    slug = spec["slug"]
    wav = ROOT / "voice" / f"{slug}.wav"
    proj = ROOT / "build" / slug
    shutil.copytree(ROOT / "build" / "probe", proj, ignore=shutil.ignore_patterns("index.html", "*.mp4", "snapshots"), dirs_exist_ok=True)
    (proj / "assets" / "fonts").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "assets-src/fonts/Anton-latin.woff2", proj / "assets/fonts/Anton-latin.woff2")
    shutil.copy(ROOT / "assets-src/grain.png", proj / "assets/grain.png")
    shutil.copy("C:/Socials/profile/profile_pic.png", proj / "assets/profile_pic.png")
    toks = align_words(slug, spec["beats"])
    last = max(t["e"] for t in toks)
    total = math.ceil((last + TAIL) / BEAT) * BEAT
    doc, sfx, B = build_html(spec, toks, total)
    (proj / "index.html").write_text(doc, encoding="utf-8")
    make_mix(wav, total, sfx, proj / "assets" / "mix.wav", proj)
    (ROOT / "build" / f"{slug}.timing.json").write_text(json.dumps({"B": B, "total": total, "words": toks}, indent=1), encoding="utf-8")
    print(f"{slug}: {total:.1f}s, scenes at {[round(b, 2) for b in B[:-1]]}, {len(sfx)} sfx")
    if snap:
        r = cli(["snapshot", "--at", snap], proj)
        print(r.stdout[-700:], r.stderr[-400:])
        return None
    if not render:
        return None
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    mp4 = out / f"{slug}.mp4"
    r = cli(["render", "--output", str(mp4)], proj)
    if r.returncode != 0 or not mp4.exists():
        print(r.stdout[-1500:], r.stderr[-800:])
        return None
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", "0.9", "-i", str(mp4), "-frames:v", "1", "-q:v", "2", str(out / f"{slug}.jpg")])
    return mp4


if __name__ == "__main__":
    specs = json.loads((ROOT / "specs.json").read_text(encoding="utf-8"))
    args = sys.argv[1:]
    snap = ""
    if "--snap" in args:
        k = args.index("--snap")
        snap = args[k + 1]
        del args[k:k + 2]
    only = {a for a in args if not a.startswith("-")}
    for s in specs:
        if not only or s["slug"] in only:
            make(s, render="--no-render" not in args, snap=snap)
