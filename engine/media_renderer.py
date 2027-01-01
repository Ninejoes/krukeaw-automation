"""KruKeaw Comic Polka-Dot Math Whiteboard Photo Card (1080x1350) & 30fps Reel (1080x1920) renderer."""
from __future__ import annotations

import asyncio
import base64
import logging
import math
import os
import re
import subprocess
import time
import wave
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_tts
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

from engine.content_writer import KruKeawPost

logger = logging.getLogger(__name__)
VOICE_NAME = "th-TH-PremwadeeNeural"  # Female fallback ONLY (never switch to male voice)
GEMINI_TTS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_TTS_VOICE = "Aoede"  # Warm, expressive, human-like female teacher voice
_LEADING_VOWELS = frozenset("เแโใไ")

# Smart 32-pose selection pool matching KruKeaw_PNG_32_Poses.zip
_HOOK_POSES = ("01_greeting.png", "04_thinking.png", "16_surprised.png", "18_announcement.png")
_STEP_POSES = ("07_teaching.png", "02_presenting.png", "03_idea.png", "12_math_problem.png")
_WIN_POSES = ("06_thumbs_up.png", "13_trophy.png", "14_excited.png", "05_happy.png")
_CTA_POSES = ("10_tablet.png", "09_laptop.png", "19_thanks.png", "20_encouragement.png")


def _pick_pose_for_text(text: str, idx: int, total: int = 4) -> str:
    t = text or ""
    if any(k in t for k in ("วงกลม", "เรขา", "สามเหลี่ยม", "มุม", "องศา", "พื้นที่", "360")):
        return "21_geometry.png"
    if any(k in t for k in ("เศษส่วน", "ทศนิยม", "ส่วน")):
        return "23_fraction.png"
    if any(k in t for k in ("กราฟ", "สถิติ", "ข้อมูล", "แผนภูมิ")):
        return "22_chart.png"
    if any(k in t for k in ("ใบงาน", "ข้อสอบ", "o-net", "O-NET", "แบบฝึก")):
        return "11_checklist.png"
    if any(k in t for k in ("เกม", "เว็บ", "krukeaw", "แท็บเล็ต", "ออนไลน์", "ฟรี")):
        return _CTA_POSES[idx % 2]  # tablet or laptop
    if any(k in t for k in ("คูณ", "หาร", "บวก", "ลบ", "สูตรคูณ", "คิดเลข")):
        return "24_calculator.png" if idx == 1 else "12_math_problem.png"
    if idx == 0:
        return _HOOK_POSES[hash(t) % len(_HOOK_POSES)]
    if idx >= total - 1:
        return _CTA_POSES[hash(t) % len(_CTA_POSES)]
    if idx == total - 2:
        return _WIN_POSES[hash(t) % len(_WIN_POSES)]
    return _STEP_POSES[idx % len(_STEP_POSES)]


def _clean_text(text: str) -> str:
    t = (text or "").replace("【", "[").replace("】", "]").replace("「", '"').replace("」", '"')
    return re.sub(r"\s+", " ", t).strip()


def _load_mascot(name: str) -> Image.Image | None:
    p = Path(__file__).resolve().parent.parent / "assets" / "mascot" / name
    if p.exists():
        return Image.open(p).convert("RGBA")
    return None


def _paste_contain(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int], align_bottom: bool = True) -> None:
    x0, y0, x1, y1 = box
    mw, mh = max(1, x1 - x0), max(1, y1 - y0)
    im = img.copy()
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    scale = min(mw / max(1, im.width), mh / max(1, im.height))
    nw, nh = max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    px = x0 + (mw - im.width) // 2
    py = (y1 - im.height) if align_bottom else (y0 + (mh - im.height) // 2)
    canvas.alpha_composite(im, (px, py))


def _thai_tokens(text: str) -> list[str]:
    """Tokenize Thai text into whole words using pythainlp (with safe space-preserving fallback)."""
    raw = _clean_text(text)
    if not raw:
        return []
    try:
        from pythainlp.tokenize import word_tokenize
        return [tok for tok in word_tokenize(raw, engine="newmm", keep_whitespace=True) if tok]
    except Exception:
        return re.findall(r"\s+|\S+", raw)


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_w: int, max_lines: int = 3) -> list[str]:
    """Wrap Thai text cleanly at REAL dictionary word boundaries (never breaks ท่อง/เดิม/คณิต/เลย!)."""
    tokens = _thai_tokens(text)
    if not tokens:
        return []
    lines: list[str] = []
    cur = ""
    for i, tok in enumerate(tokens):
        cand = cur + tok
        if not cur.strip() or font.getlength(cand.strip()) <= max_w:
            cur = cand
            continue
        lines.append(cur.strip())
        cur = tok.lstrip()
        if len(lines) >= max_lines - 1:
            rem = (cur + "".join(tokens[i + 1 :])).strip()
            if font.getlength(rem) <= max_w:
                lines.append(rem)
            else:
                # Truncate cleanly at word boundary with ellipsis
                kept: list[str] = []
                for rtok in _thai_tokens(rem):
                    if kept and font.getlength("".join(kept).strip() + rtok.rstrip() + "…") > max_w:
                        break
                    kept.append(rtok)
                lines.append(("".join(kept).strip() or rem[:8]) + "…")
            return lines[:max_lines]
    if cur.strip():
        lines.append(cur.strip())
    return lines[:max_lines]


def _fit_and_wrap_headline(
    text: str,
    font_path: Path,
    max_w: int,
    start_size: int = 60,
    min_size: int = 38,
    max_lines: int = 3,
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Auto-scale headline font downward until it wraps cleanly with zero awkward orphan lines."""
    clean = _clean_text(text)
    sz = start_size
    while sz >= min_size:
        font = ImageFont.truetype(str(font_path.resolve()), sz)
        lines = _wrap_text(clean, font, max_w, max_lines=max_lines)
        fits_all = all(font.getlength(ln) <= max_w for ln in lines)
        no_ellipsis = not (lines and lines[-1].endswith("…"))
        no_tiny_orphan = len(lines) <= 1 or len(lines[-1].strip()) >= 5
        if fits_all and no_ellipsis and no_tiny_orphan:
            return font, lines
        sz -= 4
    font = ImageFont.truetype(str(font_path.resolve()), min_size)
    return font, _wrap_text(clean, font, max_w, max_lines=max_lines)


def _draw_starburst(d: ImageDraw.ImageDraw, cx: int, cy: int, outer_r: int, inner_r: int, points: int, fill: tuple[int, int, int, int]) -> None:
    pts = []
    for i in range(points * 2):
        ang = math.pi * i / points - math.pi / 2
        r = outer_r if i % 2 == 0 else inner_r
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d.polygon(pts, fill=fill, outline=(24, 24, 27, 255), width=5)


KRUKEAW_SLOT_PALETTES: dict[str, dict[str, object]] = {
    "07:00": {  # คิดเลขเร็วตอนเช้า — Classic Polka Circle (Mascot Bottom-Center)
        "bg": (255, 245, 238, 255),
        "dots": (246, 214, 200, 175),
        "tape": (255, 56, 56, 255),
        "accent": (239, 68, 68, 255),
        "hl_box": (255, 244, 200, 255),
        "pill": (28, 28, 32, 255),
        "sym": (195, 178, 168, 130),
        "stars": ((59, 130, 246, 255), (239, 68, 68, 255), (34, 197, 94, 255), (250, 204, 21, 255)),
        "label": "คิดเลขเร็วเช้า",
        "layout": "classic_center",
    },
    "09:30": {  # สูตรลัด 1 หน้า — Split Flashcard (Card LEFT, Big Mascot RIGHT)
        "bg": (238, 251, 247, 255),
        "dots": (191, 236, 224, 185),
        "tape": (13, 148, 136, 255),
        "accent": (15, 118, 110, 255),
        "hl_box": (204, 251, 241, 255),
        "pill": (17, 94, 89, 255),
        "sym": (124, 181, 170, 135),
        "stars": ((20, 184, 166, 255), (250, 204, 21, 255), (59, 130, 246, 255), (249, 115, 22, 255)),
        "label": "สูตรลัด 1 หน้า",
        "layout": "split_flashcard",
    },
    "12:00": {  # แนะนำเกมคณิตฟรี — Arcade Split (Card LEFT, Mascot Peeking RIGHT)
        "bg": (239, 246, 255, 255),
        "dots": (199, 221, 252, 185),
        "tape": (37, 99, 235, 255),
        "accent": (29, 78, 216, 255),
        "hl_box": (219, 234, 254, 255),
        "pill": (30, 58, 138, 255),
        "sym": (147, 175, 219, 135),
        "stars": ((37, 99, 235, 255), (250, 204, 21, 255), (34, 197, 94, 255), (244, 63, 94, 255)),
        "label": "เกมคณิตฟรี",
        "layout": "arcade_split",
    },
    "15:30": {  # แจกไอเดียใบงานฟรี — Clipboard Poster (Wide Top Board + Clip, Mascot Bottom-Left)
        "bg": (255, 251, 235, 255),
        "dots": (252, 227, 164, 185),
        "tape": (234, 88, 12, 255),
        "accent": (194, 65, 12, 255),
        "hl_box": (254, 243, 199, 255),
        "pill": (124, 45, 18, 255),
        "sym": (212, 180, 120, 135),
        "stars": ((234, 88, 12, 255), (59, 130, 246, 255), (16, 185, 129, 255), (250, 204, 21, 255)),
        "label": "ใบงาน PDF ฟรี",
        "layout": "clipboard_poster",
    },
    "18:00": {  # ทบทวน 3 นาทีหลังเลิกเรียน — Mascot-On-Top Ruled Notebook Board
        "bg": (245, 243, 255, 255),
        "dots": (221, 214, 254, 185),
        "tape": (124, 58, 237, 255),
        "accent": (109, 40, 217, 255),
        "hl_box": (237, 233, 254, 255),
        "pill": (76, 29, 149, 255),
        "sym": (167, 152, 212, 135),
        "stars": ((124, 58, 237, 255), (244, 63, 94, 255), (250, 204, 21, 255), (14, 165, 233, 255)),
        "label": "ทบทวน 3 นาที",
        "layout": "top_mascot_board",
    },
    "20:00": {  # ควิซ IQ ก่อนนอน — Speech-Bubble Challenge (Bubble Top-Right, Mascot Bottom-Left)
        "bg": (255, 241, 245, 255),
        "dots": (251, 207, 232, 185),
        "tape": (219, 39, 119, 255),
        "accent": (190, 24, 93, 255),
        "hl_box": (252, 231, 243, 255),
        "pill": (131, 24, 67, 255),
        "sym": (212, 158, 184, 135),
        "stars": ((219, 39, 119, 255), (250, 204, 21, 255), (139, 92, 246, 255), (34, 197, 94, 255)),
        "label": "ควิซ IQ ก่อนนอน",
        "layout": "speech_bubble_quiz",
    },
}


def resolve_krukeaw_palette(slot_time: str | None = None, now_bkk: datetime | None = None) -> dict[str, object]:
    st = (slot_time or os.environ.get("KRUKEAW_SLOT_TIME", "")).strip()
    if st in KRUKEAW_SLOT_PALETTES:
        return KRUKEAW_SLOT_PALETTES[st]
    now = now_bkk or datetime.now(ZoneInfo("Asia/Bangkok"))
    mins = now.hour * 60 + now.minute
    if mins < 8 * 60 + 30:
        return KRUKEAW_SLOT_PALETTES["07:00"]
    if mins < 11 * 60:
        return KRUKEAW_SLOT_PALETTES["09:30"]
    if mins < 14 * 60:
        return KRUKEAW_SLOT_PALETTES["12:00"]
    if mins < 17 * 60:
        return KRUKEAW_SLOT_PALETTES["15:30"]
    if mins < 19 * 60 + 15:
        return KRUKEAW_SLOT_PALETTES["18:00"]
    return KRUKEAW_SLOT_PALETTES["20:00"]


def _draw_polka_bg(w: int, h: int, fonts_dir: Path, palette: dict[str, object] | None = None) -> Image.Image:
    """Signature comic polka-dot paper backdrop themed per KruKeaw time slot."""
    pal = palette or KRUKEAW_SLOT_PALETTES["07:00"]
    bg = Image.new("RGBA", (w, h), pal["bg"])  # type: ignore[arg-type]
    d = ImageDraw.Draw(bg)
    step_x, step_y, rad = 96, 96, 10
    for row, y in enumerate(range(36, h, step_y)):
        off = 48 if row % 2 else 0
        for x in range(28 + off, w, step_x):
            d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=pal["dots"])  # type: ignore[arg-type]

    # Faint playful math symbols scattered in margins
    f_sym = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 52)
    sym_pos = [("+", 56, 360), ("÷", w - 102, 420), ("%", 44, 790), ("-", w - 92, 860), ("=", 58, 1180), ("×", w - 105, 1210)]
    for s, sx, sy in sym_pos:
        if sy < h - 80:
            d.text((sx, sy), s, font=f_sym, fill=pal["sym"])  # type: ignore[arg-type]

    s0, s1, s2, s3 = pal["stars"]  # type: ignore[misc]
    _draw_starburst(d, 78, 225, 36, 16, 8, s0)
    _draw_starburst(d, w - 78, 225, 38, 17, 8, s1)
    if h > 1400:
        _draw_starburst(d, 80, 1165, 34, 15, 8, s2)
        _draw_starburst(d, w - 82, 1185, 38, 17, 8, s3)
    else:
        _draw_starburst(d, 80, 960, 32, 14, 8, s2)
        _draw_starburst(d, w - 80, 960, 34, 15, 8, s3)
    return bg


def _draw_red_tape_banner(
    canvas: Image.Image,
    cx: int,
    cy: int,
    text: str,
    font_path: Path,
    font_size: int = 58,
    max_w: int = 840,
    angle: float = 2.0,
    fill_color: tuple[int, int, int, int] = (255, 56, 56, 255),
) -> None:
    """Signature jagged washi-tape banner tilted slightly with thick black outline."""
    clean = _clean_text(text)
    sz = font_size
    font = ImageFont.truetype(str(font_path.resolve()), sz)
    while sz > 28 and font.getlength(clean) + 110 > max_w:
        sz -= 2
        font = ImageFont.truetype(str(font_path.resolve()), sz)

    tw = int(math.ceil(font.getlength(clean)))
    bbox = font.getbbox(clean)
    th = max(sz, bbox[3] - bbox[1])
    bw = min(max_w, tw + 112)
    bh = th + 50
    pad = 36
    strip = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strip)

    x0, y0, x1, y1 = pad, pad, pad + bw, pad + bh
    j = 14
    poly = [
        (x0, y0), (x1, y0),
        (x1 - j, y0 + bh * 0.25), (x1, y0 + bh * 0.50), (x1 - j, y0 + bh * 0.75), (x1, y1),
        (x0, y1),
        (x0 + j, y0 + bh * 0.75), (x0, y0 + bh * 0.50), (x0 + j, y0 + bh * 0.25),
    ]
    shadow_poly = [(px + 6, py + 7) for px, py in poly]
    sd.polygon(shadow_poly, fill=(24, 24, 27, 255))
    sd.polygon(poly, fill=fill_color, outline=(24, 24, 27, 255), width=6)

    tx = pad + (bw - tw) // 2
    ty = pad + (bh - (bbox[3] - bbox[1])) // 2 - bbox[1]
    sd.text((tx, ty), clean, font=font, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(24, 24, 27, 220))
    rot = strip.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(rot, (cx - rot.width // 2, cy - rot.height // 2))


def _draw_black_sticker_pill(
    canvas: Image.Image,
    cx: int,
    cy: int,
    text: str,
    font_path: Path,
    font_size: int = 44,
    max_w: int = 920,
    angle: float = 2.0,
    fill_color: tuple[int, int, int, int] = (28, 28, 32, 255),
) -> None:
    """Signature tilted matte comic subtitle pill with crisp white border & shadow."""
    clean = _clean_text(text)
    if not clean:
        return
    sz = font_size
    font = ImageFont.truetype(str(font_path.resolve()), sz)
    while sz > 24 and font.getlength(clean) + 74 > max_w:
        sz -= 2
        font = ImageFont.truetype(str(font_path.resolve()), sz)

    tw = int(math.ceil(font.getlength(clean)))
    bbox = font.getbbox(clean)
    th = max(sz, bbox[3] - bbox[1])
    pw = min(max_w, tw + 74)
    ph = th + 34
    pad = 28
    sticker = Image.new("RGBA", (pw + pad * 2, ph + pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sticker)
    x0, y0, x1, y1 = pad, pad, pad + pw, pad + ph
    sd.rounded_rectangle([x0 + 5, y0 + 6, x1 + 5, y1 + 6], radius=24, fill=(24, 24, 27, 130))
    sd.rounded_rectangle([x0, y0, x1, y1], radius=24, fill=fill_color, outline=(255, 255, 255, 255), width=5)
    tx = pad + (pw - tw) // 2
    ty = pad + (ph - (bbox[3] - bbox[1])) // 2 - bbox[1]
    sd.text((tx, ty), clean, font=font, fill=(255, 255, 255, 255))
    rot = sticker.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(rot, (cx - rot.width // 2, cy - rot.height // 2))


def _draw_mascot_circle_badge(canvas: Image.Image, cx: int, cy: int, radius: int, pose_name: str) -> None:
    """White circle badge with thick black comic border holding KruKaew headshot/bust (NO real humans!)."""
    d = ImageDraw.Draw(canvas)
    d.ellipse([cx - radius + 7, cy - radius + 8, cx + radius + 7, cy + radius + 8], fill=(24, 24, 27, 160))
    d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(255, 255, 255, 255), outline=(24, 24, 27, 255), width=10)
    mascot = _load_mascot(pose_name)
    if mascot is not None:
        inner = int(radius * 1.62)
        im = mascot.copy()
        im.thumbnail((inner, inner), Image.Resampling.LANCZOS)
        # Circularly clip inside inner circle so mascot peeks cleanly inside
        d_sz = radius * 2
        layer = Image.new("RGBA", (d_sz, d_sz), (0, 0, 0, 0))
        layer.alpha_composite(im, (radius - im.width // 2, d_sz - im.height - 6))
        mask = Image.new("L", (d_sz, d_sz), 0)
        ImageDraw.Draw(mask).ellipse([10, 10, d_sz - 11, d_sz - 11], fill=255)
        canvas.alpha_composite(Image.composite(layer, Image.new("RGBA", (d_sz, d_sz), (0, 0, 0, 0)), mask), (cx - radius, cy - radius))
    # Crisp outer rim re-stroke on top
    ImageDraw.Draw(canvas).ellipse([cx - radius, cy - radius, cx + radius, cy + radius], outline=(24, 24, 27, 255), width=10)


def _split_subtitle_chunks(spoken_script: str) -> list[str]:
    clean = _clean_text(spoken_script)
    if len(clean) <= 44 or " " not in clean:
        return [clean] if clean else [""]
    words = clean.split(" ")
    chunks, cur = [], ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if len(cand) <= 34 or not cur:
            cur = cand
        else:
            chunks.append(cur)
            cur = w
    if cur:
        chunks.append(cur)
    return chunks[:3]


def render_krukeaw_photo_card(*, post: KruKeawPost, fonts_dir: Path, output_path: Path, slot_time: str | None = None) -> Path:
    w, h = 1080, 1350
    pal = resolve_krukeaw_palette(slot_time)
    layout = str(pal.get("layout", "clipboard_poster"))
    tape_col = pal["tape"]  # type: ignore[assignment]
    accent_col = pal["accent"]  # type: ignore[assignment]
    hl_box_col = pal["hl_box"]  # type: ignore[assignment]
    pill_col = pal["pill"]  # type: ignore[assignment]
    canvas = _draw_polka_bg(w, h, fonts_dir, palette=pal)
    font_b = fonts_dir / "Kanit-Bold.ttf"
    f_head = ImageFont.truetype(str(font_b.resolve()), 44)
    f_bul = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 29)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 24)
    today = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d/%m/%Y")
    teach = _load_mascot(_pick_pose_for_text(f"{post.title} {post.category}", 1, total=4))

    if layout == "split_flashcard":
        # 09:30 Layout A: Tall Notebook Card on LEFT + Big Standing KruKaew Mascot on RIGHT!
        _draw_red_tape_banner(canvas, 365, 118, post.category, font_b, font_size=42, max_w=600, angle=-2.5, fill_color=tape_col)  # type: ignore[arg-type]
        d = ImageDraw.Draw(canvas)
        x0, y0, x1, y1 = 52, 220, 680, 1110
        d.rounded_rectangle([x0 + 10, y0 + 12, x1 + 10, y1 + 12], radius=38, fill=(24, 24, 27, 255))
        d.rounded_rectangle([x0, y0, x1, y1], radius=38, fill=(255, 255, 255, 255), outline=(24, 24, 27, 255), width=8)
        # Notebook ruled horizontal lines
        for ry in range(y0 + 250, y1 - 30, 68):
            d.line([(x0 + 36, ry), (x1 - 36, ry)], fill=(226, 232, 240, 200), width=2)
        ty = y0 + 46
        hf, hlines = _fit_and_wrap_headline(post.title, font_b, x1 - x0 - 76, start_size=40, min_size=30, max_lines=3)
        for line in hlines:
            d.text((x0 + 42, ty), line, font=hf, fill=(24, 24, 27, 255))
            ty += int(hf.size * 1.28)
        d.line([(x0 + 42, ty + 14), (x1 - 42, ty + 14)], fill=accent_col, width=6)  # type: ignore[arg-type]
        by = ty + 48
        for idx, b in enumerate(post.bullets[:3]):
            d.rounded_rectangle([x0 + 40, by + 4, x0 + 96, by + 56], radius=14, fill=tape_col, outline=(24, 24, 27, 255), width=4)  # type: ignore[arg-type]
            d.text((x0 + 54, by + 12), f"{idx + 1:02d}", font=f_meta, fill=(255, 255, 255, 255))
            for bl in _wrap_text(b, f_bul, x1 - x0 - 155, max_lines=3):
                if by + 40 < y1 - 24:
                    d.text((x0 + 114, by + 4), bl, font=f_bul, fill=(28, 32, 42, 255))
                    by += 42
            by += 36
        # Mascot stands BIG on the RIGHT!
        if teach is not None:
            _paste_contain(canvas, teach, (665, 360, 1055, 1020))
        _draw_black_sticker_pill(canvas, 855, 1085, "krukeaw.online", font_b, font_size=32, max_w=360, angle=3.0, fill_color=pill_col)  # type: ignore[arg-type]
        d = ImageDraw.Draw(canvas)
        foot = f"ลิงก์ฟรีอยู่ในคอมเมนต์แรกค่ะ • {today}"
        d.text((540 - f_meta.getlength(foot) / 2, 1210), foot, font=f_meta, fill=(55, 55, 65, 255))

    elif layout == "clipboard_poster":
        # 15:30 Layout B: Horizontal Clipboard Poster with Clip Tab + Mascot Bottom-Left!
        _draw_red_tape_banner(canvas, w // 2, 105, post.category, font_b, font_size=46, max_w=760, angle=1.5, fill_color=tape_col)  # type: ignore[arg-type]
        d = ImageDraw.Draw(canvas)
        x0, y0, x1, y1 = 68, 232, w - 68, 910
        d.rounded_rectangle([x0 + 10, y0 + 11, x1 + 10, y1 + 11], radius=40, fill=(24, 24, 27, 255))
        d.rounded_rectangle([x0, y0, x1, y1], radius=40, fill=(255, 255, 255, 255), outline=(24, 24, 27, 255), width=8)
        # Signature top clipboard metal clip!
        d.rounded_rectangle([w // 2 - 120, y0 - 30, w // 2 + 120, y0 + 34], radius=18, fill=tape_col, outline=(24, 24, 27, 255), width=6)  # type: ignore[arg-type]
        d.ellipse([w // 2 - 16, y0 - 14, w // 2 + 16, y0 + 18], fill=(255, 255, 255, 255), outline=(24, 24, 27, 255), width=4)

        ty = y0 + 62
        for line in _wrap_text(post.title, f_head, x1 - x0 - 96, max_lines=2):
            d.text(((w - f_head.getlength(line)) / 2, ty), line, font=f_head, fill=(24, 24, 27, 255))
            ty += 58
        by = ty + 32
        for idx, b in enumerate(post.bullets[:3]):
            d.rounded_rectangle([x0 + 46, by, x1 - 46, by + 112], radius=22, fill=hl_box_col, outline=(24, 24, 27, 255), width=4)  # type: ignore[arg-type]
            d.ellipse([x0 + 70, by + 30, x0 + 116, by + 76], fill=tape_col, outline=(24, 24, 27, 255), width=4)  # type: ignore[arg-type]
            d.text((x0 + 84, by + 36), str(idx + 1), font=f_meta, fill=(255, 255, 255, 255))
            ly = by + 16
            for bl in _wrap_text(b, f_bul, x1 - x0 - 205, max_lines=2):
                d.text((x0 + 138, ly), bl, font=f_bul, fill=(28, 32, 42, 255))
                ly += 40
            by += 130
        if teach is not None:
            _paste_contain(canvas, teach, (90, 925, 455, 1300))
        _draw_black_sticker_pill(canvas, 735, 1085, "krukeaw.online", font_b, font_size=38, max_w=420, angle=-2.5, fill_color=pill_col)  # type: ignore[arg-type]
        d = ImageDraw.Draw(canvas)
        foot = f"ลิงก์ฟรีอยู่ในคอมเมนต์แรกค่ะ • {today}"
        d.text((735 - f_meta.getlength(foot) / 2, 1152), foot, font=f_meta, fill=(55, 55, 65, 255))

    else:
        # Clean Centered Card fallback
        _draw_red_tape_banner(canvas, w // 2, 118, post.category, font_b, font_size=46, max_w=760, angle=2.0, fill_color=tape_col)  # type: ignore[arg-type]
        d = ImageDraw.Draw(canvas)
        x0, y0, x1, y1 = 68, 222, w - 68, 930
        d.rounded_rectangle([x0 + 10, y0 + 11, x1 + 10, y1 + 11], radius=40, fill=(24, 24, 27, 255))
        d.rounded_rectangle([x0, y0, x1, y1], radius=40, fill=(255, 255, 255, 255), outline=(24, 24, 27, 255), width=8)
        ty = y0 + 48
        for line in _wrap_text(post.title, f_head, x1 - x0 - 96, max_lines=3):
            d.text(((w - f_head.getlength(line)) / 2, ty), line, font=f_head, fill=(24, 24, 27, 255))
            ty += 60
        d.line([(x0 + 64, ty + 16), (x1 - 64, ty + 16)], fill=accent_col, width=5)  # type: ignore[arg-type]
        by = ty + 48
        for idx, b in enumerate(post.bullets[:3]):
            d.ellipse([x0 + 48, by + 6, x0 + 90, by + 48], fill=tape_col, outline=(24, 24, 27, 255), width=4)  # type: ignore[arg-type]
            d.text((x0 + 61, by + 9), str(idx + 1), font=f_meta, fill=(255, 255, 255, 255))
            for bl in _wrap_text(b, f_bul, x1 - x0 - 165, max_lines=3):
                if by + 42 < y1 - 24:
                    d.text((x0 + 110, by + 2), bl, font=f_bul, fill=(28, 32, 42, 255))
                    by += 44
            by += 28
        if teach is not None:
            _paste_contain(canvas, teach, (w // 2 - 190, 935, w // 2 + 190, 1300))
        _draw_black_sticker_pill(canvas, w // 2, 1085, "krukeaw.online", font_b, font_size=36, max_w=420, angle=-2.0, fill_color=pill_col)  # type: ignore[arg-type]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, "PNG", optimize=True)
    return output_path


_GEMINI_TTS_CIRCUIT_OPEN = False


def reset_gemini_tts_circuit() -> None:
    """Reset per-run Gemini TTS HTTP 429 circuit breaker (used by tests)."""
    global _GEMINI_TTS_CIRCUIT_OPEN
    _GEMINI_TTS_CIRCUIT_OPEN = False


def _synthesize_gemini_tts_female(text: str, out_raw: Path, api_key: str) -> bool:
    """Natural human-like Thai female teacher voice via Gemini 3.8 Flash TTS (Aoede)."""
    global _GEMINI_TTS_CIRCUIT_OPEN
    if _GEMINI_TTS_CIRCUIT_OPEN:
        return False
    model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip()
    voice = os.environ.get("GEMINI_TTS_VOICE", GEMINI_TTS_VOICE).strip() or GEMINI_TTS_VOICE
    style = (
        "A cheerful, warm, friendly young adult Thai female math teacher (ครูแก้ว); "
        "natural human-like intonation, smiling expressive tone, clear Thai pronunciation, "
        "easy-to-follow pace like a favorite teacher speaking directly to students and parents."
    )
    body = {
        "model": model,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": _clean_text(text),
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    for attempt in range(3):
        try:
            resp = requests.post(
                GEMINI_TTS_ENDPOINT,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=body,
                timeout=(15, 90),
            )
            if resp.ok:
                payload = resp.json()
                encoded = (payload.get("output_audio") or {}).get("data")
                if not encoded:
                    for step in reversed(payload.get("steps") or []):
                        if step.get("type") != "model_output":
                            continue
                        for part in step.get("content") or []:
                            if part.get("type") == "audio" and part.get("data"):
                                encoded = part["data"]
                                break
                        if encoded:
                            break
                if encoded:
                    raw_bytes = base64.b64decode(encoded)
                    if len(raw_bytes) > 8_000:
                        out_raw.write_bytes(raw_bytes)
                        time.sleep(1.5)
                        return True
            if resp.status_code == 429 or "requests per day" in resp.text or "per_day" in resp.text:
                _GEMINI_TTS_CIRCUIT_OPEN = True
                logger.warning("Gemini TTS HTTP %s quota limit — circuit breaker OPEN; switching remaining beats directly to female Edge-TTS.", resp.status_code)
                return False
            if resp.status_code in (500, 502, 503, 504) and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            logger.warning("Gemini TTS HTTP %s: %s", resp.status_code, resp.text[:160])
            return False
        except Exception as exc:
            logger.warning("Gemini TTS error (try %d): %s", attempt + 1, exc)
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
    return False


def synthesize_thai_voice(text: str, out_wav: Path) -> float:
    """Synthesize warm Thai female voice: Gemini 3.8 Flash TTS (Aoede) first, female Edge-TTS fallback."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        raw_audio = out_wav.with_suffix(".gemini_audio")
        if _synthesize_gemini_tts_female(text, raw_audio, api_key):
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(raw_audio), "-ar", "44100", "-ac", "2", str(out_wav)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                raw_audio.unlink(missing_ok=True)
                with wave.open(str(out_wav), "rb") as wf:
                    return wf.getnframes() / float(wf.getframerate() or 44100)
            except Exception as exc:
                logger.warning("Gemini TTS ffmpeg convert failed (%s); falling back to female Edge-TTS.", exc)
                raw_audio.unlink(missing_ok=True)

    mp3_path = out_wav.with_suffix(".mp3")
    clean_speech = _clean_text(text)
    last_exc: Exception | None = None
    # Note: omit non-default pitch on Edge-TTS v7+ (th-TH-PremwadeeNeural can close with 1006 on custom pitch).
    for attempt, wait_s in enumerate((0.0, 3.0, 6.0, 12.0, 18.0), start=1):
        if wait_s:
            time.sleep(wait_s)
        try:
            mp3_path.unlink(missing_ok=True)
            speech_txt = clean_speech if attempt < 4 else clean_speech.replace("!", "").replace("?", "")

            async def _run() -> None:
                await edge_tts.Communicate(speech_txt, VOICE_NAME, rate="+0%").save(str(mp3_path))

            asyncio.run(asyncio.wait_for(_run(), timeout=25))
            if mp3_path.exists() and mp3_path.stat().st_size > 200:
                last_exc = None
                break
        except Exception as exc:
            last_exc = exc
            logger.warning("Edge-TTS female attempt %d/5 failed: %s", attempt, exc)
    if last_exc is not None and not (mp3_path.exists() and mp3_path.stat().st_size > 200):
        raise last_exc
    subprocess.run(["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "44100", "-ac", "2", str(out_wav)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mp3_path.unlink(missing_ok=True)
    with wave.open(str(out_wav), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 44100)


def _extract_env(wav_path: Path, n_frames: int, fps: int) -> np.ndarray:
    with wave.open(str(wav_path), "rb") as wf:
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        if wf.getnchannels() > 1:
            pcm = pcm[:: wf.getnchannels()]
        sr = wf.getframerate() or 44100
    step = max(1, sr // fps)
    env = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = np.abs(pcm[i * step : (i + 1) * step])
        if seg.size:
            env[i] = min(1.0, float(seg.mean()) / 7500.0)
    return env




def _editorial_lines(canvas, text, font_path, x, y, width, height, size, color, center=False):
    from PIL import ImageDraw, ImageFont
    import unicodedata
    draw = ImageDraw.Draw(canvas)
    text = ' '.join((text or '').split())
    for px in range(size, 23, -2):
        font = ImageFont.truetype(str(font_path), px)
        # Prefer complete phrases before splitting an unspaced Thai line.
        if px > (40 if size >= 60 else 34) and any(font.getlength(word) > width - 10 for word in text.split()):
            continue
        lines, part = [], ''
        for char in text:
            if font.getlength(part + char) > width - 10 and not unicodedata.category(char).startswith('M'):
                cut = part.rfind(' ')
                if cut < len(part) * .55:
                    cut = len(part)
                lines.append(part[:cut].strip())
                part = part[cut:].strip()
            part += char
        lines.append(part.strip())
        step = int(px * 1.48)
        if len(lines) > 1 and len(lines[-1]) < 5 and px > 36:
            continue
        if step * len(lines) <= height:
            break
    cap = max(1, height // step)
    if len(lines) > cap:
        lines = lines[:cap]
        lines[-1] = lines[-1][:-3] + '…'
    for j, line in enumerate(lines):
        left = x + (width - font.getlength(line)) / 2 if center else x
        top = y + (height - step * len(lines)) / 2 + j * step
        box = font.getbbox(line)
        draw.text((left, top + (step - box[3] - box[1]) / 2), line, font=font, fill=color)

_KRUKEAW_THEMES = (
    # (name, bg, dot, header_bg, sticker_fill, accent, ink, board_bg)
    ("sunny_polka", "#fff2a8", "#f3d56b", "#d93c34", "#ffffff", "#d93c34", "#1b2e44", "#1e4b3c"),
    ("sky_quiz", "#d8f0ff", "#b2daf5", "#2476c7", "#fffdf2", "#e85d2a", "#172d47", "#1a3f54"),
    ("mint_chalk", "#dcf7ec", "#b3e5d0", "#1f8f6e", "#ffffff", "#e0533c", "#15322e", "#1d4a3a"),
    ("peach_notebook", "#ffe7d6", "#f5c7a9", "#e05a2b", "#fffef8", "#1f6fb2", "#2e2018", "#2d3f38"),
    ("lavender_fun", "#ece4ff", "#d4c3f7", "#6f42c1", "#ffffff", "#e85d2a", "#261b47", "#233a47"),
    ("coral_party", "#ffe2e2", "#f5baba", "#c93b52", "#fffef6", "#1d6f8a", "#2f1b24", "#1e473b"),
)


def _draw_krukeaw_badge(canvas: Image.Image, font_path: Path, x: int = 54, y: int = 54) -> None:
    d = ImageDraw.Draw(canvas)
    f_b = ImageFont.truetype(str(font_path), 40)
    text = "krukeaw.online"
    tw = int(f_b.getlength(text))
    d.rounded_rectangle((x, y, x + tw + 46, y + 68), radius=24, fill="#ffffff", outline="#1b2e44", width=4)
    d.text((x + 23, y + 8), text, font=f_b, fill="#1b2e44")
    # Playful red double underline matching reference sticker style
    d.line((x + 23, y + 57, x + tw + 21, y + 53), fill="#d93c34", width=4)
    d.line((x + 29, y + 63, x + tw + 15, y + 59), fill="#d93c34", width=3)


def _pick_beat_pose(text: str, layout: int, seed: int) -> str:
    """Pick 4 DISTINCT clean teacher poses across beats (never repeat the same sprite on all 4 scenes!)."""
    t = text or ""
    if layout == 0:
        # Beat 0 (Stage Hook): greeting / lightbulb idea / announcement
        pool = ("03_idea.png", "01_greeting.png", "18_announcement.png", "16_surprised.png")
        return pool[seed % len(pool)]
    if layout == 1:
        # Beat 1 (Countdown "คิดในใจก่อน"): thinking / magnifying search
        pool = ("04_thinking.png", "17_search.png")
        return pool[seed % len(pool)]
    if layout == 2:
        # Beat 2 (Chalkboard teaching): topic-matched prop pose
        if any(k in t for k in ("วงกลม", "เรขา", "สามเหลี่ยม", "มุม", "องศา", "พื้นที่", "360")):
            return "21_geometry.png"
        if any(k in t for k in ("เศษส่วน", "ทศนิยม")):
            return "23_fraction.png"
        if any(k in t for k in ("กราฟ", "สถิติ", "ข้อมูล", "แผนภูมิ")):
            return "22_chart.png"
        if any(k in t for k in ("คูณ", "หาร", "บวก", "ลบ", "สูตรคูณ", "คิดเลข")):
            return "24_calculator.png"
        return ("07_teaching.png", "12_math_problem.png")[seed % 2]
    # Beat 3 (Starburst Answer Reveal): trophy / happy / thumbs up
    pool = ("13_trophy.png", "05_happy.png", "06_thumbs_up.png")
    return pool[seed % len(pool)]


def _draw_math_sticker(d: ImageDraw.ImageDraw, cx: int, cy: int, symbol: str, font_path: Path, fill: str, ink: str) -> None:
    """Draws a bold comic floating badge prop (%, ฿, ÷, IQ) matching the puzzle topic."""
    f_sym = ImageFont.truetype(str(font_path), 58)
    d.ellipse((cx - 56 + 6, cy - 56 + 8, cx + 56 + 6, cy + 56 + 8), fill=ink)
    d.ellipse((cx - 56, cy - 56, cx + 56, cy + 56), fill=fill, outline=ink, width=7)
    tw = f_sym.getlength(symbol)
    d.text((cx - tw / 2, cy - 38), symbol, font=f_sym, fill="#ffffff")


def _pick_puzzle_symbol(text: str) -> str:
    t = (text or "").lower()
    if "%" in t or "ลด" in t or "เปอร์เซ็นต์" in t:
        return "%"
    if "บาท" in t or "บ." in t or "ซื้อ" in t or "แถม" in t:
        return "฿"
    if "หาร" in t or "÷" in t or "แบ่ง" in t:
        return "÷"
    if "คูณ" in t or "×" in t:
        return "×"
    if "iq" in t or "ปริศนา" in t:
        return "IQ"
    return "?"


def _motion_scene(post, idx, fonts_dir, env, fps, w, h):
    from PIL import Image, ImageDraw, ImageOps
    import hashlib, math
    beat = post.beats[idx]
    font = fonts_dir / 'Kanit-Bold.ttf'
    digest = int(hashlib.sha256(f"{post.title}|{idx}".encode("utf-8")).hexdigest()[:8], 16)
    theme_idx = (digest + datetime.now(ZoneInfo("Asia/Bangkok")).toordinal()) % len(_KRUKEAW_THEMES)
    _, bg, dot, hdr_bg, sticker, accent, ink, board_bg = _KRUKEAW_THEMES[theme_idx]
    total_beats = max(1, len(post.beats))
    # Rotate layout rhythm: 0=stage hook + stamp, 1=ANIMATED 3-2-1 countdown, 2=chalkboard trick, 3=confetti starburst reveal
    layout = idx % 4
    n = len(env)
    title = beat.headline or post.title
    bullet = (beat.bullet or '').strip()
    if bullet == title.strip():
        bullet = ''

    def label(*args):
        _editorial_lines(base, args[0], font, *args[1:])

    base = Image.new('RGB', (1080, 1920), bg)
    d = ImageDraw.Draw(base)
    # Cheerful polka-dot background
    for py in range(44, 1920, 88):
        offset = 44 if (py // 88) % 2 else 0
        for px in range(44 + offset, 1080, 88):
            d.ellipse((px - 10, py - 10, px + 10, py + 10), fill=dot)

    body = _load_mascot(_pick_beat_pose(title + bullet, layout, digest))
    if body is not None:
        body = body.crop(body.getbbox()) if body.getbbox() else body

    puzzle_sym = _pick_puzzle_symbol(f"{post.title} {title}")
    mascot_pos = (0, 0)
    mascot_size = (420, 460)
    if layout == 0:
        # Beat 0: Stage arch + bunting + "90% ตอบผิด!" comic sticker + puzzle symbol props + speech bubble
        d.arc((90, 160, 990, 980), start=180, end=360, fill=hdr_bg, width=30)
        d.arc((122, 192, 958, 948), start=180, end=360, fill="#ffffff", width=8)
        for k in range(5):
            fx = 185 + k * 145
            d.polygon([(fx, 148), (fx + 105, 148), (fx + 52, 224)], fill=hdr_bg if k % 2 == 0 else "#ffd43b", outline=ink)
        # Floating topic props on left & right of stage
        _draw_math_sticker(d, 168, 520, puzzle_sym, font, hdr_bg, ink)
        _draw_math_sticker(d, 912, 500, "?", font, "#f59e0b", ink)
        # Punchy hook badge ribbon overlapping top-right of speech bubble
        d.rounded_rectangle((68 + 8, 790 + 10, 1012 + 8, 1186 + 10), radius=54, fill=ink)
        d.rounded_rectangle((68, 790, 1012, 1186), radius=54, fill=sticker, outline=ink, width=9)
        hook_tag = (beat.tag or "90% ตอบผิด!").strip()[:16]
        f_ht = ImageFont.truetype(str(font), 38)
        htw = int(f_ht.getlength(hook_tag)) + 56
        d.rounded_rectangle((540 - htw // 2, 742, 540 + htw // 2, 816), radius=34, fill="#d93c34", outline=ink, width=7)
        d.text((540 - f_ht.getlength(hook_tag) / 2, 750), hook_tag, font=f_ht, fill="#ffffff")
        label(title, 102, 834, 876, 210, 70, ink, True)
        if bullet:
            d.rounded_rectangle((148, 1058, 932, 1152), radius=34, fill=hdr_bg, outline=ink, width=5)
            label(bullet, 180, 1066, 720, 80, 40, "#ffffff", True)
        mascot_size = (440, 470)
        mascot_pos = (320, 298)
    elif layout == 1:
        # Beat 1: LIVE ANIMATED 3 -> 2 -> 1 countdown dial (drawn per-frame below!)
        d.rounded_rectangle((124 + 6, 178 + 8, 956 + 6, 316 + 8), radius=64, fill=ink)
        d.rounded_rectangle((124, 178, 956, 316), radius=64, fill="#ffd43b", outline=ink, width=9)
        label("คิดในใจก่อน!", 156, 188, 768, 116, 62, ink, True)
        d.rounded_rectangle((68 + 7, 882 + 8, 608 + 7, 1188 + 8), radius=42, fill=ink)
        d.rounded_rectangle((68, 882, 608, 1188), radius=42, fill=sticker, outline=ink, width=8)
        label(title, 96, 908, 484, 178, 52, ink, True)
        if bullet:
            label(bullet, 96, 1088, 484, 84, 36, accent, True)
        mascot_size = (375, 405)
        mascot_pos = (645, 796)
    elif layout == 2:
        # Beat 2: Wooden-framed dark green chalkboard + yellow "ทริคคิดไว!" ribbon + chalk/eraser tray
        d.rounded_rectangle((66 + 8, 198 + 10, 1014 + 8, 916 + 10), radius=34, fill=ink)
        d.rounded_rectangle((66, 198, 1014, 916), radius=34, fill="#8b5a2b", outline=ink, width=9)
        d.rounded_rectangle((96, 228, 984, 886), radius=20, fill=board_bg)
        # Yellow chalk trick badge centered on top frame
        d.rounded_rectangle((330, 162, 750, 236), radius=34, fill="#ffd43b", outline=ink, width=7)
        label("ทริคคิดไว!", 350, 168, 380, 62, 38, ink, True)
        label(title, 130, 290, 820, 240, 80, "#fffbe6", True)
        # Golden chalk downward arrow between equation & punchline
        d.polygon([(526, 542), (554, 542), (554, 594), (576, 594), (540, 634), (504, 594), (526, 594)], fill="#ffd43b")
        if bullet:
            label(bullet, 130, 648, 820, 190, 56, "#ffd43b", True)
        else:
            label("คิดทีละขั้น ตามครูแก้ว!", 130, 648, 820, 130, 48, "#ffd43b", True)
        # Chalk tray props
        d.rounded_rectangle((650, 884, 750, 912), radius=6, fill="#f4b942", outline=ink, width=4)
        d.rounded_rectangle((770, 892, 860, 910), radius=5, fill="#ffffff", outline=ink, width=2)
        mascot_size = (380, 400)
        mascot_pos = (630, 816)
        d.rounded_rectangle((68 + 6, 962 + 8, 588 + 6, 1188 + 8), radius=38, fill=ink)
        d.rounded_rectangle((68, 962, 588, 1188), radius=38, fill=sticker, outline=ink, width=8)
        label("เข้าใจทันที!", 96, 986, 464, 178, 52, ink, True)
    else:
        # Beat 3: Double starburst answer reveal + trophy mascot + verification pill + animated confetti below!
        _draw_starburst(d, 540, 355, 442, 326, 16, (217, 60, 52, 255))
        _draw_starburst(d, 540, 355, 405, 298, 16, (255, 220, 52, 255))
        label(title, 200, 224, 680, 260, 68, hdr_bg, True)
        d.rounded_rectangle((68 + 8, 992 + 10, 1012 + 8, 1190 + 10), radius=46, fill=ink)
        d.rounded_rectangle((68, 992, 1012, 1190), radius=46, fill=sticker, outline=ink, width=9)
        d.rounded_rectangle((310, 948, 770, 1024), radius=34, fill="#ffd43b", outline=ink, width=7)
        label("ตรวจคำตอบ", 336, 954, 408, 64, 38, ink, True)
        check_line = (bullet or beat.spoken_script or title).strip()
        for prefix in ("ตรวจคำตอบ:", "ตรวจคำตอบ :", "ตรวจคำตอบ "):
            if check_line.startswith(prefix):
                check_line = check_line[len(prefix):].strip()
        label(check_line, 104, 1042, 872, 128, 48, ink, True)
        mascot_size = (335, 350)
        mascot_pos = (372, 588)

    if body is not None:
        body = ImageOps.contain(body, mascot_size, Image.Resampling.LANCZOS)

    # Always draw top-left domain badge ON TOP so starburst/props never overlap krukeaw.online!
    _draw_krukeaw_badge(base, font, 54, 52)

    # Subtitle backdrop bar for high legibility
    d.rounded_rectangle((66, 1272, 934, 1516), radius=32, fill=sticker, outline=ink, width=6)

    chunks = _split_subtitle_chunks(beat.spoken_script) or ['']
    weights = [max(1, len(c)) for c in chunks]
    ends = np.cumsum(weights) * n / sum(weights)
    f_cd = ImageFont.truetype(str(font), 188)
    last = -1
    confetti_cols = ("#ff595e", "#ffca3a", "#8ac926", "#1982c4", "#6a4c93")
    for frame in range(n):
        t = frame / fps
        prog = frame / float(max(1, n - 1))
        part = min(len(chunks) - 1, int(np.searchsorted(ends, frame, side='right')))
        if part != last:
            layer = base.copy()
            _editorial_lines(layer, chunks[part], font, 96, 1292, 804, 206, 46, ink, True)
            last = part
        out = layer.copy()
        pen = ImageDraw.Draw(out)

        # Live animated 3 -> 2 -> 1 countdown dial on Beat 1!
        if layout == 1:
            cx, cy, r = 540, 610, 228
            pen.ellipse((cx - r + 8, cy - r + 10, cx + r + 8, cy + r + 10), fill=ink)
            pen.ellipse((cx - r, cy - r, cx + r, cy + r), fill="#1d68b8", outline=ink, width=10)
            pen.ellipse((cx - r + 24, cy - r + 24, cx + r - 24, cy + r - 24), fill="#4ba3f7", outline="#ffffff", width=6)
            # Sweeping golden countdown arc shrinking from 360 -> 0 deg
            sweep_end = -90 + max(4, int(360 * (1.0 - prog)))
            pen.arc((cx - r + 12, cy - r + 12, cx + r - 12, cy + r - 12), start=-90, end=sweep_end, fill="#ffd43b", width=18)
            for deg in range(0, 360, 30):
                ang = math.radians(deg)
                x1, y1 = cx + int((r - 40) * math.cos(ang)), cy + int((r - 40) * math.sin(ang))
                x2, y2 = cx + int((r - 60) * math.cos(ang)), cy + int((r - 60) * math.sin(ang))
                pen.line((x1, y1, x2, y2), fill="#ffffff", width=6)
            digit = "3" if prog < 0.34 else ("2" if prog < 0.67 else "1")
            local_p = (prog % 0.335) / 0.335
            dy_pop = int(-14 * math.sin(min(1.0, local_p * 3.5) * math.pi))
            dw = f_cd.getlength(digit)
            pen.text((cx - dw / 2 + 5, cy - 118 + dy_pop + 6), digit, font=f_cd, fill=ink)
            pen.text((cx - dw / 2, cy - 118 + dy_pop), digit, font=f_cd, fill="#ffffff")
            # Animated thought bubble dots ("." -> ".." -> "...")
            pen.ellipse((620, 720, 742, 796), fill="#ffffff", outline=ink, width=5)
            pen.ellipse((644, 792, 668, 816), fill="#ffffff", outline=ink, width=4)
            n_dots = 1 + int(t * 2.5) % 3
            for di, bx in enumerate((656, 682, 708)):
                if di < n_dots:
                    pen.ellipse((bx - 7, 751, bx + 7, 765), fill=ink)

        # Animated falling celebration confetti on Beat 3 (Answer Reveal)!
        if layout == 3:
            for ci in range(18):
                cx_p = (ci * 67 + int(38 * math.sin(t * 2.8 + ci))) % 1020 + 30
                cy_p = int((ci * 97 + t * (190 + (ci % 4) * 45)) % 920)
                col_c = confetti_cols[ci % len(confetti_cols)]
                pen.polygon([
                    (cx_p, cy_p),
                    (cx_p + 18, cy_p + 8),
                    (cx_p + 10, cy_p + 24),
                    (cx_p - 8, cy_p + 16),
                ], fill=col_c, outline=ink)

        if body is not None:
            bob = int(10 * math.sin(t * 3.2))
            out.paste(body, (mascot_pos[0], mascot_pos[1] + bob), body)
        for k in range(total_beats):
            px = 100 + k * int(794 / total_beats)
            pw = max(16, int(794 / total_beats) - 14)
            pen.rounded_rectangle((px, 1546, px + pw, 1560), 7, fill=accent if k <= idx else '#d2c8b0')
        if (w, h) != out.size:
            wide = Image.new('RGB', (w, h), bg)
            small = ImageOps.contain(out, (w, h))
            wide.paste(small, ((w - small.width) // 2, (h - small.height) // 2))
            out = wide
        yield out.tobytes()

def render_krukeaw_reel(*, post: KruKeawPost, fonts_dir: Path, work_dir: Path, output_path: Path, slot_time: str | None = None) -> tuple[Path, float]:
    w, h, fps, fade_frames = 1080, 1920, 30, 8
    pal = resolve_krukeaw_palette(slot_time)
    tape_col = pal["tape"]  # type: ignore[assignment]
    accent_col = pal["accent"]  # type: ignore[assignment]
    hl_box_col = pal["hl_box"]  # type: ignore[assignment]
    pill_col = pal["pill"]  # type: ignore[assignment]
    font_b = fonts_dir / "Kanit-Bold.ttf"
    f_head = ImageFont.truetype(str(font_b.resolve()), 62)
    f_sub = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 40)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 25)
    today_str = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d/%m/%Y")

    beat_specs, aligned_wavs = [], []
    for idx, beat in enumerate(post.beats):
        wav = work_dir / f"beat_{idx:02d}.wav"
        dur = synthesize_thai_voice(beat.spoken_script, wav)
        n_f = max(fps, int(round((dur + (1.25 if idx == 0 else 0.20 if idx < len(post.beats) - 1 else 0.60)) * fps)))
        env = _extract_env(wav, n_f, fps)
        pad_wav = work_dir / f"beat_aligned_{idx:02d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-af", f"apad=whole_dur={n_f / fps:.4f}", "-ar", "44100", "-ac", "2", str(pad_wav)], check=True)
        aligned_wavs.append(pad_wav)
        beat_specs.append({'env': env})

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in aligned_wavs), encoding="utf-8")
    narration_wav = work_dir / "narration.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(narration_wav)], check=True)
    with wave.open(str(narration_wav), "rb") as wf:
        total_dur = wf.getnframes() / float(wf.getframerate() or 44100)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-i", str(narration_wav),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(output_path),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    try:
        for idx, spec in enumerate(beat_specs):
            for pixels in _motion_scene(post, idx, fonts_dir, spec['env'], fps, w, h):
                proc.stdin.write(pixels)
        proc.stdin.close()
    finally:
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg encoding failed for KruKeaw comic reel")
    return output_path, round(total_dur, 1)
