"""KruKeaw Bright Classroom Photo Card (1080x1350) & Shake-Free 30fps Math Reel (1080x1920) renderer."""
from __future__ import annotations

import asyncio
import math
import re
import subprocess
import time
import wave
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from engine.content_writer import KruKeawPost

VOICE_NAME = "th-TH-PremwadeeNeural"
_LEADING_VOWELS = frozenset("เแโใไ")
MASCOT_POSES = (
    "04_smile_bust.png",
    "02_teaching.png",
    "01_formal.png",
    "03_casual.png",
)


def _load_mascot(name: str) -> Image.Image | None:
    p = Path(__file__).resolve().parent.parent / "assets" / "mascot" / name
    if p.exists():
        return Image.open(p).convert("RGBA")
    return None


def _paste_contain(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    mw, mh = max(1, x1 - x0), max(1, y1 - y0)
    im = img.copy()
    im.thumbnail((mw, mh), Image.Resampling.LANCZOS)
    canvas.alpha_composite(im, (x0 + (mw - im.width) // 2, y1 - im.height))


def _clean_text(text: str) -> str:
    t = (text or "").replace("【", "[").replace("】", "]").replace("「", '"').replace("」", '"')
    return re.sub(r"\s+", " ", t).strip()


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_w: int, max_lines: int = 3) -> list[str]:
    raw = _clean_text(text)
    if not raw:
        return []
    lines: list[str] = []
    cur = ""
    i = 0
    while i < len(raw):
        ch = raw[i]
        if font.getlength(cur + ch) <= max_w:
            cur += ch
            i += 1
            continue
        sp = cur.rfind(" ")
        if sp > len(cur) // 2:
            lines.append(cur[:sp].strip())
            cur = cur[sp + 1 :] + ch
        else:
            back = 0
            while back < min(2, len(cur) - 1) and cur[-1 - back] in _LEADING_VOWELS:
                back += 1
            if back:
                split_at = len(cur) - back
                lines.append(cur[:split_at].strip())
                cur = cur[split_at:] + ch
            else:
                lines.append(cur.strip())
                cur = ch
        i += 1
        if len(lines) >= max_lines - 1:
            rem = (cur + raw[i:]).strip()
            while rem and font.getlength(rem + "…") > max_w and len(rem) > 6:
                rem = rem[:-1]
            lines.append((rem + "…") if font.getlength(cur + raw[i:]) > max_w else rem)
            return lines[:max_lines]
    if cur.strip():
        lines.append(cur.strip())
    return lines[:max_lines]


def _draw_classroom_bg(w: int, h: int, theme_idx: int = 0) -> Image.Image:
    """Clean sky-blue & soft graph-paper education backdrop matching KruKeaw brand identity."""
    palettes = (
        ((232, 245, 255), (206, 232, 254), (165, 210, 250)),
        ((236, 253, 245), (209, 250, 229), (167, 243, 208)),
        ((254, 249, 235), (254, 240, 199), (253, 224, 152)),
        ((238, 242, 255), (218, 228, 254), (186, 206, 252)),
    )
    c_top, c_bot, grid_col = palettes[theme_idx % len(palettes)]
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    t = np.linspace(0.0, 1.0, h)[:, None]
    for ch in range(3):
        arr[:, :, ch] = (c_top[ch] + (c_bot[ch] - c_top[ch]) * t).astype(np.uint8)
    arr[:, :, 3] = 255
    bg = Image.fromarray(arr, "RGBA")
    d = ImageDraw.Draw(bg)
    step = 60
    gc = (*grid_col, 85)
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=gc, width=1)
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=gc, width=1)

    # Subtle bright glow behind focal center
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w // 2 - 420, int(h * 0.16), w // 2 + 420, int(h * 0.62)], fill=(255, 255, 255, 130))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=85))
    return Image.alpha_composite(bg, glow)


def _draw_math_doodles(canvas: Image.Image, font_path: Path, idx: int) -> None:
    d = ImageDraw.Draw(canvas)
    f_d = ImageFont.truetype(str(font_path.resolve()), 56)
    symbols = [("+", 960, 105), ("×", 965, 1100), ("=", 58, 1125)]
    if idx % 2 == 1:
        symbols = [("?", 955, 105), ("%", 955, 1100), ("÷", 58, 1125)]
    for txt, x, y in symbols:
        d.text((x, y), txt, font=f_d, fill=(29, 99, 214, 34))


def render_krukeaw_photo_card(*, post: KruKeawPost, fonts_dir: Path, output_path: Path) -> Path:
    w, h = 1080, 1350
    canvas = _draw_classroom_bg(w, h, 0)
    font_b = fonts_dir / "Kanit-Bold.ttf"
    f_bold = ImageFont.truetype(str(font_b.resolve()), 46)
    f_tag = ImageFont.truetype(str(font_b.resolve()), 27)
    f_sum = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 29)
    f_bul = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 27)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 24)
    _draw_math_doodles(canvas, font_b, 0)
    d = ImageDraw.Draw(canvas)

    # Top blue category pill + Thai date
    cat = _clean_text(post.category)
    pw = int(f_tag.getlength(cat)) + 48
    d.rounded_rectangle([56, 54, 56 + pw, 110], radius=28, fill=(22, 92, 212, 245))
    d.text((80, 62), cat, font=f_tag, fill=(255, 255, 255, 255))

    today = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d/%m/%Y")
    top_r = f"ครูแก้ว • {today}"
    d.text((w - 56 - f_meta.getlength(top_r), 66), top_r, font=f_meta, fill=(22, 92, 212, 255))

    y = 148
    for line in _wrap_text(post.title, f_bold, w - 112, max_lines=3):
        d.text((56, y), line, font=f_bold, fill=(15, 35, 76, 255), stroke_width=6, stroke_fill=(255, 255, 255, 255))
        y += 64

    y += 12
    for line in _wrap_text(post.summary, f_sum, w - 112, max_lines=2):
        d.text((56, y), line, font=f_sum, fill=(38, 60, 96, 255))
        y += 40

    # White notebook card with blue left accent bar
    ctop = max(y + 34, 430)
    cbot = 1090
    d.rounded_rectangle([56, ctop, w - 56, cbot], radius=32, fill=(255, 255, 255, 245), outline=(22, 92, 212, 160), width=4)
    d.rounded_rectangle([56, ctop, 78, cbot], radius=12, fill=(22, 92, 212, 255))

    f_bul_lg = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 30)
    by = ctop + 56
    for b in post.bullets[:3]:
        d.rounded_rectangle([106, by + 8, 134, by + 36], radius=14, fill=(245, 158, 11, 255))
        for bl in _wrap_text(b, f_bul_lg, w - 420, max_lines=3):
            if by + 44 < cbot - 28:
                d.text((152, by), bl, font=f_bul_lg, fill=(20, 32, 60, 255))
                by += 46
        by += 44

    # Cute KruKaew chibi teacher mascot pointing at the math tips
    mascot = _load_mascot("02_teaching.png")
    if mascot is not None:
        _paste_contain(canvas, mascot, (w - 325, ctop + 80, w - 34, 1168))
        d = ImageDraw.Draw(canvas)

    # Footer CTA bar
    d.rounded_rectangle([56, 1185, w - 56, 1280], radius=26, fill=(22, 92, 212, 245))
    cta_txt = "krukeaw.online • ลิงก์เกมและใบงานฟรีอยู่ในคอมเมนต์แรกนะคะ"
    d.text(((w - f_meta.getlength(cta_txt)) / 2, 1216), cta_txt, font=f_meta, fill=(255, 255, 255, 255))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, "PNG", optimize=True)
    return output_path


def synthesize_thai_voice(text: str, out_wav: Path) -> float:
    mp3_path = out_wav.with_suffix(".mp3")
    last_exc: Exception | None = None
    for attempt in range(1, 5):
        voice = VOICE_NAME if attempt <= 3 else "th-TH-NiwatNeural"
        try:
            async def _run() -> None:
                await edge_tts.Communicate(_clean_text(text), voice, rate="+2%").save(str(mp3_path))

            asyncio.run(asyncio.wait_for(_run(), timeout=15))
            if mp3_path.exists() and mp3_path.stat().st_size > 0:
                last_exc = None
                break
        except Exception as exc:
            last_exc = exc
            time.sleep(1.5 * attempt)
    if last_exc is not None and not (mp3_path.exists() and mp3_path.stat().st_size > 0):
        raise last_exc
    subprocess.run(["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "44100", "-ac", "2", str(out_wav)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mp3_path.unlink(missing_ok=True)
    with wave.open(str(out_wav), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 44100)


def _waveform_strip(level: float, frame_idx: int, width: int = 240, height: int = 38) -> np.ndarray:
    im = Image.new("RGB", (width, height), (22, 92, 212))
    d = ImageDraw.Draw(im)
    n_bars, gap = 14, 6
    bw = (width - (n_bars - 1) * gap) // n_bars
    cy = height // 2
    for b in range(n_bars):
        hf = min(1.0, max(0.18, level * (0.55 + 0.45 * math.sin(frame_idx * 0.25 + b * 0.65)) * 1.15))
        bh = max(6, int(hf * (height - 10)))
        x0 = b * (bw + gap)
        d.rounded_rectangle([x0, cy - bh // 2, x0 + bw, cy + bh // 2], radius=bw // 2, fill=(253, 224, 71))
    return np.asarray(im, dtype=np.uint8)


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


def render_krukeaw_reel(*, post: KruKeawPost, fonts_dir: Path, work_dir: Path, output_path: Path) -> tuple[Path, float]:
    w, h, fps, fade_frames = 1080, 1920, 30, 9
    font_b = fonts_dir / "Kanit-Bold.ttf"
    f_brand = ImageFont.truetype(str(font_b.resolve()), 34)
    f_tag = ImageFont.truetype(str(font_b.resolve()), 28)
    f_head = ImageFont.truetype(str(font_b.resolve()), 58)
    f_sub = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 36)
    f_cap = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 34)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 24)
    today_str = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d/%m/%Y")

    beat_arrays, beat_envs, aligned_wavs = [], [], []
    for idx, beat in enumerate(post.beats):
        wav = work_dir / f"beat_{idx:02d}.wav"
        dur = synthesize_thai_voice(beat.spoken_script, wav)
        n_f = max(fps, int(round((dur + (0.12 if idx < len(post.beats) - 1 else 0.35)) * fps)))
        beat_envs.append(_extract_env(wav, n_f, fps))
        pad_wav = work_dir / f"beat_aligned_{idx:02d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-af", f"apad=whole_dur={n_f / fps:.4f}", "-ar", "44100", "-ac", "2", str(pad_wav)], check=True)
        aligned_wavs.append(pad_wav)

        canvas = _draw_classroom_bg(w, h, idx)
        _draw_math_doodles(canvas, font_b, idx)
        d = ImageDraw.Draw(canvas)

        # Top header bar
        d.rounded_rectangle([68, 76, 360, 140], radius=32, fill=(22, 92, 212, 245))
        d.text((100, 86), "ครูแก้ว คณิต", font=f_brand, fill=(255, 255, 255, 255))
        step_lbl = f"{today_str} • {idx + 1}/{len(post.beats)}"
        d.text((w - 68 - f_meta.getlength(step_lbl), 96), step_lbl, font=f_meta, fill=(22, 92, 212, 255))

        # Tag pill
        tw = int(f_tag.getlength(_clean_text(beat.tag))) + 52
        d.rounded_rectangle([(w - tw) // 2, 230, (w + tw) // 2, 288], radius=29, fill=(245, 158, 11, 248))
        d.text(((w - f_tag.getlength(_clean_text(beat.tag))) / 2, 240), _clean_text(beat.tag), font=f_tag, fill=(255, 255, 255, 255))

        # Focal white whiteboard card (Khidhaikhum + Math Speed style)
        d.rounded_rectangle([68, 340, w - 68, 1020], radius=44, fill=(255, 255, 255, 248), outline=(22, 92, 212, 190), width=6)
        # Corner number pill
        d.rounded_rectangle([104, 376, 200, 434], radius=24, fill=(22, 92, 212, 245))
        d.text((130, 384), f"0{idx + 1}", font=f_brand, fill=(255, 255, 255, 255))

        hy = 470
        for hl in _wrap_text(beat.headline or post.title, f_head, 830, max_lines=3):
            d.text(((w - f_head.getlength(hl)) / 2, hy), hl, font=f_head, fill=(15, 35, 76, 255))
            hy += 80

        if beat.bullet:
            by = max(hy + 38, 720)
            d.rounded_rectangle([118, by - 20, w - 118, by + 135], radius=26, fill=(235, 245, 255, 255), outline=(147, 197, 253, 255), width=3)
            for bl in _wrap_text(beat.bullet, f_sub, 770, max_lines=2):
                d.text(((w - f_sub.getlength(bl)) / 2, by + 6), bl, font=f_sub, fill=(22, 92, 212, 255))
                by += 50

        # KruKaew chibi mascot presenter on bottom-left/center-right above subtitle bar
        mascot = _load_mascot(MASCOT_POSES[idx % len(MASCOT_POSES)])
        if mascot is not None:
            _paste_contain(canvas, mascot, (w - 375, 920, w - 70, 1280))
            d = ImageDraw.Draw(canvas)
        # Speech callout pill beside mascot
        callout = "มาคิดไปด้วยกันค่ะ!" if idx == 0 else ("ทริคจำง่ายมาก~" if idx == 1 else ("เก่งมากเลยค่ะ!" if idx == 2 else "ฝึกฟรีที่เว็บครูแก้วนะคะ"))
        cw = int(f_tag.getlength(callout)) + 52
        d.rounded_rectangle([88, 1110, 88 + cw, 1178], radius=34, fill=(255, 255, 255, 245), outline=(245, 158, 11, 245), width=4)
        d.text((114, 1122), callout, font=f_tag, fill=(15, 35, 76, 255))

        # Bottom narration subtitle bar (above FB Reel safe zone)
        d.rounded_rectangle([68, 1280, w - 68, 1530], radius=32, fill=(15, 35, 76, 238))
        cy = 1326
        for sline in _wrap_text(beat.spoken_script, f_cap, 860, max_lines=3):
            d.text(((w - f_cap.getlength(sline)) / 2, cy), sline, font=f_cap, fill=(255, 255, 255, 255))
            cy += 50

        foot = "krukeaw.online • ลิงก์เกมและใบงานฟรีในคอมเมนต์แรก"
        d.text(((w - f_meta.getlength(foot)) / 2, 1575), foot, font=f_meta, fill=(22, 92, 212, 255))
        beat_arrays.append(np.asarray(canvas.convert("RGB"), dtype=np.uint8))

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
    total_frames = sum(len(e) for e in beat_envs)
    gf = 0
    wx0, wy0, ww, wh = 390, 89, 240, 38
    try:
        for b_idx, (arr, env) in enumerate(zip(beat_arrays, beat_envs)):
            prev = beat_arrays[b_idx - 1] if b_idx > 0 else None
            for lf in range(len(env)):
                frame = (np.clip(prev * (1.0 - (lf + 1) / (fade_frames + 1)) + arr * ((lf + 1) / (fade_frames + 1)), 0, 255).astype(np.uint8) if (prev is not None and lf < fade_frames) else arr.copy())
                frame[wy0 : wy0 + wh, wx0 : wx0 + ww] = _waveform_strip(float(env[lf]), gf, ww, wh)
                fx = 68 + int((w - 136) * min(1.0, (gf + 1) / max(1, total_frames)))
                frame[1520:1528, 68 : w - 68] = (46, 72, 120)
                if fx > 68:
                    frame[1520:1528, 68:fx] = (253, 224, 71)
                proc.stdin.write(frame.tobytes())
                gf += 1
        proc.stdin.close()
    finally:
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg encoding failed for KruKeaw reel")
    return output_path, round(total_dur, 1)
