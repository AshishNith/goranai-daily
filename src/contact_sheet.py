"""Contact sheets for review: one 4x2 sheet per theme/carousel, plus an A-vs-B comparison per carousel."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "output" / "samples"
W, H = 450, 562
FONT = r"C:\Windows\Fonts\segoeuib.ttf"


def label_font(size=34):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def sheet(files, cols=4, w=W, h=H):
    rows = (len(files) + cols - 1) // cols
    s = Image.new("RGB", (w * cols, h * rows), "#222")
    for i, f in enumerate(files):
        s.paste(Image.open(f).convert("RGB").resize((w, h)), ((i % cols) * w, (i // cols) * h))
    return s


themes = sorted(p for p in OUT.iterdir() if p.is_dir())
carousels = sorted(p.name for p in themes[0].iterdir() if p.is_dir())

for t in themes:
    for cid in carousels:
        sheet(sorted((t / cid).glob("slide_*.png"))).save(OUT / f"{t.name}__{cid}_sheet.png")

# A vs B comparison: slides 1, 2, 5, 8 on top (A) and bottom (B)
pick = [1, 2, 5, 8]
bar = 56
for cid in carousels:
    img = Image.new("RGB", (W * 4, (H + bar) * len(themes)), "#111")
    d = ImageDraw.Draw(img)
    for r, t in enumerate(themes):
        y = r * (H + bar)
        d.text((16, y + 8), t.name.replace("_", " - "), fill="#fff", font=label_font())
        for c, n in enumerate(pick):
            im = Image.open(t / cid / f"slide_{n:02d}.png").convert("RGB").resize((W, H))
            img.paste(im, (c * W, y + bar))
    img.save(OUT / f"compare__{cid}.png")
    print("compare", cid)
