"""Master pipeline for KruKeaw Automation."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from engine.content_writer import ensure_five_seo_hashtags, select_next_krukeaw_post
from engine.fb_publisher import publish_fb_photo_post, publish_fb_reel
from engine.history_store import load_posted_titles, record_posted_item



def _report_post(page, post, fb, yt=None):
    import logging
    import requests

    log = logging.getLogger(__name__)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        log.warning("Telegram not configured")
        return
    status = f"✅ {page}\n{post.title}\nFacebook {fb}"
    if yt and str(yt).startswith("https://"):
        status += f"\nYouTube {yt}"
    try:
        caption = post.caption.strip()
        for message in [status] + [caption[n:n+4000] for n in range(0, len(caption), 4000)]:
            result = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": message, "disable_web_page_preview": True},
                timeout=12,
            )
            if not result.ok or not result.json().get("ok"):
                log.warning("Telegram rejected message (HTTP %s)", result.status_code)
                return
        log.info("Telegram report sent")
    except Exception:
        log.warning("Telegram delivery failed")


def _prepare_discussion(item, history, publishing):
    """Compare final titles before TTS. Avoid repeating a closing prompt on nearby posts."""
    import re
    import unicodedata
    from dataclasses import replace
    from difflib import SequenceMatcher

    def key(value):
        value = unicodedata.normalize("NFKC", str(value or "")).casefold()
        value = re.sub(r"(?<=\d),(?=\d{3}\b)", "", value)
        value = re.sub(r"(?<!\d)\.|\.(?!\d)", "", value)
        return "".join(c for c in value if unicodedata.category(c)[0] in "LMN" or c in "+-−×÷%/=.")

    title = key(item.title)
    previous = list(dict.fromkeys(key(t) for t in history if t))
    if publishing:
        for old in previous:
            if not old:
                continue
            same_values = re.findall(r"\d+|[+−×÷%/=.-]", title) == re.findall(r"\d+|[+−×÷%/=.-]", old)
            if title == old or (same_values and min(len(title), len(old)) >= 18 and
                                SequenceMatcher(None, title, old, autojunk=False).ratio() >= 0.94):
                print("Skipped duplicate before rendering:", item.title)
                raise SystemExit(0)

    def clean(value):
        value = re.sub(r"\s*\(?พิมพ์(?:คำว่า)?\s*['“\"]?สาธุ[^)\n]*\)?", "", str(value or ""))
        return re.sub(r"(?:กดลิงก์|ดูลิงก์|ลิงก์[^\n]{0,25})ในคอมเมนต์แรก[^\n]*|(?:ลอง)?พิมพ์(?:ตอบ|คุยกัน|ความเห็น|มุมมอง)[^\n]*|กดติดตาม[^\n]*", "", value).strip()

    caption = clean(item.caption) or item.summary or item.title
    beats = list(item.beats)
    if not beats:
        raise ValueError("Empty video script")
    last = beats[-1]
    closing = clean(last.spoken_script) or item.summary or item.title
    prompts = {"แบ่ง|หาร|÷":"ถ้าไม่ใช้วิธีหาร จะตรวจคำตอบข้อนี้ยังไงดีคะ?","กล่อง|คูณ|×":"ข้อนี้ใครใช้วิธีบวกซ้ำ ลองเล่าวิธีคิดให้ครูฟังหน่อยค่ะ","บาท|เงิน":"ถ้าเป็นคนขายของ จะตรวจเงินทอนยังไงให้เร็วคะ?",".*":"มีวิธีคิดข้อนี้อีกแบบไหมคะ?"}
    focus = next(q for pattern, q in prompts.items() if re.search(pattern, item.title))
    choices = [focus, "ขั้นตอนไหนที่อยากให้ครูลองอธิบายอีกวิธีคะ?", "ถ้าจะสอนเพื่อน ข้อนี้จะเริ่มอธิบายจากตรงไหนคะ?", ""]
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Asia/Bangkok"))
    slots = [420,930,1200]
    slot = min(range(len(slots)), key=lambda n: abs(slots[n] - now.hour * 60 - now.minute))
    question = choices[(now.toordinal() + slot) % len(choices)]
    if any(mark in closing for mark in ("?", "？", "ไหม", "หรือเปล่า", "อย่างไรบ้าง", "ยังไงบ้าง")) or re.search(r"บทสวด|คาถา|อธิษฐาน", item.title + str(getattr(item, "category", ""))):
        question = ""
    # Ignore URLs and hashtags when detecting an existing discussion prompt.
    prose = re.sub(r"https?://\S+|#\S+", "", caption).strip()
    asked = re.search(r"[?？]|(?:ไหม|มั้ย|หรือเปล่า|อย่างไร|ยังไง|แบบไหน|วิธีไหน|เท่าไร|เท่าไหร่|ใครบ้าง|ตรงไหน)(?:กัน|บ้าง|ดี|นะ|ครับ|คะ|ค่ะ|จ๊ะ|จ้ะ)*\s*$", prose, re.MULTILINE)
    if question and not asked and key(question) not in key(caption):
        if len(closing) + len(question) < 180:
            closing += " " + question
        body, sep, tags = caption.partition("\n#")
        caption = body.rstrip() + "\n\n" + question + ("\n\n#" + tags if sep else "")
    fields = {"spoken_script": closing}
    for field in ("headline", "bullet", "tag"):
        if hasattr(last, field):
            fields[field] = clean(getattr(last, field))
    if hasattr(last, "highlight_lines") and last.highlight_lines:
        fields["highlight_lines"] = [text for line in last.highlight_lines if (text := clean(line))]
    beats[-1] = replace(last, **fields)
    return replace(item, caption=caption, beats=beats)


def _renderers():
    from engine.media_renderer import render_krukeaw_photo_card, render_krukeaw_reel
    return render_krukeaw_photo_card, render_krukeaw_reel


def run_publish_pipeline(
    *,
    mode: str = "photo-post",
    topic_prompt: str | None = None,
    output_path: Path | None = None,
    publish: bool = False,
    history_path: Path | None = None,
) -> dict[str, str]:
    repo_root = Path(__file__).resolve().parent.parent
    fonts_dir = repo_root / "assets" / "fonts"
    posted_titles = load_posted_titles(history_path)
    slot_time = os.environ.get("KRUKEAW_SLOT_TIME", "").strip() or None
    post = select_next_krukeaw_post(
        topic_prompt=topic_prompt,
        slot_time=slot_time,
        posted_titles=posted_titles,
        api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
    )

    if mode == "reel":
        post = _prepare_discussion(post, posted_titles, publish)
    from dataclasses import replace as _replace
    post = _replace(
        post,
        caption=ensure_five_seo_hashtags(post.caption, title=post.title, category=post.category),
    )
    with tempfile.TemporaryDirectory(prefix="krukeaw-") as tmp_str:
        work_dir = Path(tmp_str)
        duration = "0.0s"
        if mode == "reel":
            out = output_path or (repo_root / "outputs" / "krukeaw-reel.mp4")
            tmp_mp4 = work_dir / "reel.mp4"
            _, dur = _renderers()[1](post=post, fonts_dir=fonts_dir, work_dir=work_dir, output_path=tmp_mp4, slot_time=slot_time)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tmp_mp4, out)
            duration = f"{dur:.1f}s"
            fb = publish_fb_reel(out, post) if publish else "render_only"
        else:
            out = output_path or (repo_root / "outputs" / "krukeaw-photo.png")
            _renderers()[0](post=post, fonts_dir=fonts_dir, output_path=out, slot_time=slot_time)
            fb = publish_fb_photo_post(out, post) if publish else "render_only"

        if publish and str(fb).startswith("http"):
            record_posted_item(post.title, mode, fb, history_path=history_path, source_url=post.source_url)
            _report_post("ครูแก้ว", post, fb)

        return {"title": post.title, "mode": mode, "output_path": str(out), "size": str(out.stat().st_size), "duration": duration, "facebook": fb}
