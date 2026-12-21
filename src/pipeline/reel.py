"""Turn the finished carousel into a 9:16 Reel: the slides swipe past on a blurred backdrop, with story-style
progress bars on top. No new writing, no new facts: it is the same checked slides, timed so they can be read.

Output (next to the slides):  reel.mp4 (1080x1920, H.264, 30 fps, silent AAC track)  and  reel_cover.jpg
Needs ffmpeg: the system one if present, else the static binary shipped by the `imageio-ffmpeg` package.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import config, narrate

W, H = 1080, 1920
FPS = 30
FADE = 0.4                      # seconds of swipe between slides
HOOK_SECONDS = 3.0
CTA_SECONDS = 3.8
MIN_SECONDS, MAX_SECONDS = 3.2, 6.0
VOICE_LEAD, VOICE_TAIL = 0.45, 0.5   # silence before a voice starts (swipe) and after it ends
WORD_SECONDS = 0.18             # reading time per word, on top of a 1.8 s base

FONTS = [r"C:\Windows\Fonts\segoeuib.ttf", "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
         "/usr/share/fonts/truetype/inter/Inter-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def ffmpeg_path() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def _font(size: int) -> ImageFont.ImageFont:
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _texts(slide: dict) -> list[str]:
    out = [slide.get(k, "") for k in ("title", "text", "sub", "good", "bad", "before", "after")]
    out += [f"{a} {b}" for a, b in slide.get("items", [])]
    out += slide.get("code", [])
    return out


def durations(slides: list[dict]) -> list[float]:
    """How long each slide stays on screen: enough to read it, not enough to be boring."""
    out = []
    for i, s in enumerate(slides):
        if i == 0:
            out.append(HOOK_SECONDS)
        elif s.get("kind") == "cta":
            out.append(CTA_SECONDS)
        else:
            words = len(re.findall(r"[\w'’-]+", " ".join(_texts(s))))
            out.append(round(min(MAX_SECONDS, max(MIN_SECONDS, 1.8 + WORD_SECONDS * words)), 2))
    return out


def _frame(slide_png: Path, idx: int, total: int) -> Image.Image:
    card = Image.open(slide_png).convert("RGB")
    card = card.resize((W, round(card.height * W / card.width)))
    bg = card.resize((round(card.width * H / card.height), H)) if card.height else card
    bg = bg.resize((max(W, bg.width), H)).crop((0, 0, W, H)).filter(ImageFilter.GaussianBlur(36))
    bg = ImageEnhance.Brightness(bg).enhance(0.55)
    frame = bg.copy()
    y = (H - card.height) // 2
    frame.paste(card, (0, y))
    bars = Image.new("RGBA", (W, H), (0, 0, 0, 0))               # translucent layer: RGB drawing ignores alpha
    bd = ImageDraw.Draw(bars)
    pad, gap, top = 60, 10, 72
    seg = (W - 2 * pad - gap * (total - 1)) / total
    for i in range(total):
        x0 = pad + i * (seg + gap)
        bd.rounded_rectangle((x0, top, x0 + seg, top + 8), 4, fill=(255, 255, 255, 255) if i <= idx else (255, 255, 255, 80))
    frame = Image.alpha_composite(frame.convert("RGBA"), bars).convert("RGB")
    d = ImageDraw.Draw(frame)
    f1, f2 = _font(46), _font(34)
    d.text((W / 2, H - 190), config.HANDLE, font=f1, fill="white", anchor="mm")
    d.text((W / 2, H - 130), "Save this  ·  Follow for one AI thing a day", font=f2, fill=(255, 255, 255), anchor="mm")
    return frame


def audio_seconds(exe: str, path: Path) -> float | None:
    """Length of an audio file, read from ffmpeg's own banner (the bundled binary has no ffprobe)."""
    r = subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def build_reel(post: dict, out_dir: Path) -> Path | None:
    """Create reel.mp4 + reel_cover.jpg in out_dir. Returns the mp4 path, or None if ffmpeg is unavailable.

    If voice/slide_NN.* files exist, each slide stays up until its voice has finished; slides without one stay silent."""
    exe = ffmpeg_path()
    if not exe:
        print("  reel skipped: ffmpeg not available")
        return None
    slides = post["slides"]
    total = len(slides)
    durs = durations(slides)
    voices: list[Path | None] = []
    for i in range(total):
        v = narrate.find_audio(out_dir, i + 1)
        n = audio_seconds(exe, v) if v else None
        if v and n:
            durs[i] = round(max(durs[i], n + VOICE_LEAD + VOICE_TAIL), 2)
            voices.append(v)
        else:
            voices.append(None)
    frames = []
    for i in range(total):
        fp = out_dir / f"reel_frame_{i + 1:02d}.png"
        _frame(out_dir / f"slide_{i + 1:02d}.png", i, total).save(fp)
        frames.append(fp)
    Image.open(frames[0]).convert("RGB").save(out_dir / "reel_cover.jpg", quality=90)

    cmd = [exe, "-y", "-loglevel", "error"]
    for i, fp in enumerate(frames):
        length = durs[i] + (FADE if i < total - 1 else 0)
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{length:.3f}", "-i", str(fp)]
    for i in range(total):                                    # one audio input per slide: its voice, or silence
        if voices[i]:
            cmd += ["-i", str(voices[i])]
        else:
            cmd += ["-f", "lavfi", "-t", f"{durs[i]:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    chain = [f"[{i}:v]format=yuv420p,setsar=1,fps={FPS}[v{i}]" for i in range(total)]
    last, elapsed = "v0", 0.0
    for i in range(1, total):
        elapsed += durs[i - 1]
        out = f"x{i}"
        chain.append(f"[{last}][v{i}]xfade=transition=slideleft:duration={FADE}:offset={elapsed:.3f}[{out}]")
        last = out
    lead = int(VOICE_LEAD * 1000)
    for i in range(total):                                    # each slide's audio is padded/cut to exactly its on-screen time
        chain.append(f"[{total + i}:a]aresample=44100,aformat=channel_layouts=stereo,"
                     f"adelay={lead}|{lead},apad,atrim=0:{durs[i]:.3f},asetpts=PTS-STARTPTS[a{i}]")
    chain.append("".join(f"[a{i}]" for i in range(total)) + f"concat=n={total}:v=0:a=1[aout]")
    mp4 = out_dir / "reel.mp4"
    cmd += ["-filter_complex", ";".join(chain), "-map", f"[{last}]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(mp4)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=300)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        print(f"  reel failed: {getattr(e, 'stderr', e)}"[:600])
        return None
    finally:
        for fp in frames:
            fp.unlink(missing_ok=True)
    print(f"  reel: {sum(durs):.1f}s, voice on {sum(1 for v in voices if v)}/{total} slides")
    return mp4 if mp4.exists() and mp4.stat().st_size > 10_000 else None
