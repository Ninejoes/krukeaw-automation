"""Unit tests for KruKeaw automation."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from engine.content_writer import KRUKEAW_EPISODES, SITE_URL, WEEKLY_THEMES, clean_cut, resolve_slot_plan, select_next_krukeaw_post
from engine.fb_publisher import post_first_comment
from engine.pipeline import run_publish_pipeline


class KruKeawTests(unittest.TestCase):
    def test_weekly_plan_maps_all_days_and_slots(self) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        self.assertEqual(len(WEEKLY_THEMES), 7)
        for day_offset, slot in ((0, "07:00"), (2, "12:00"), (4, "15:30"), (6, "20:00")):
            dt = datetime(2026, 12, 21 + day_offset, 12, 0, tzinfo=ZoneInfo("Asia/Bangkok"))
            _, cat, _, url = resolve_slot_plan(slot, dt)
            self.assertTrue(cat)
            self.assertTrue(url.startswith(SITE_URL))
        _, _, _, wed_url = resolve_slot_plan("12:00", datetime(2026, 12, 23, 12, 0, tzinfo=ZoneInfo("Asia/Bangkok")))
        self.assertEqual(wed_url, f"{SITE_URL}/math_racing")
    def test_thai_word_wrap_never_breaks_words_mid_syllable(self) -> None:
        from engine.media_renderer import _fit_and_wrap_headline
        fp = Path("assets/fonts/Kanit-Bold.ttf")
        _, lines1 = _fit_and_wrap_headline("เบื่อไหมคะกับการท่องสูตรคูณแบบเดิมๆ?", fp, 470, start_size=56, min_size=36, max_lines=3)
        joined = "\n".join(lines1)
        self.assertNotIn("ท่\nอง", joined)
        self.assertNotIn("เดิ\nม", joined)
        _, lines2 = _fit_and_wrap_headline("โหลดใบงาน PDF ไปฝึกทำได้เลย", fp, 760, start_size=58, min_size=38, max_lines=2)
        self.assertNotEqual(lines2[-1].strip(), "ย")

    def test_voice_uses_gemini_aoede_female_and_never_male_fallback(self) -> None:
        from engine.media_renderer import GEMINI_TTS_VOICE, VOICE_NAME
        self.assertEqual(GEMINI_TTS_VOICE, "Aoede")
        self.assertEqual(VOICE_NAME, "th-TH-PremwadeeNeural")

    def test_clean_cut_thai_safe(self) -> None:
        cut = clean_cut("ทริคคูณแม่ 9 ด้วยนิ้วมือ ไม่ต้องท่องจำก็คิดถูกใน 3 วินาที", 28)
        self.assertLessEqual(len(cut), 28)
        self.assertTrue(cut)

    def test_caption_rules_and_skip_posted(self) -> None:
        p = select_next_krukeaw_post(posted_titles=[KRUKEAW_EPISODES[0]["title"]])
        self.assertNotEqual(p.title, KRUKEAW_EPISODES[0]["title"])
        self.assertEqual(len(p.hashtags), 5)
        self.assertNotIn("http", p.caption.lower())
        self.assertIn("คอมเมนต์แรก", p.caption)

    def test_photo_card_render(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "krukeaw.png"
            res = run_publish_pipeline(mode="photo-post", output_path=out, publish=False, history_path=Path(td) / "h.json")
            self.assertEqual(res["facebook"], "render_only")
            self.assertTrue(out.is_file() and out.stat().st_size > 20_000)
            with Image.open(out) as im:
                self.assertEqual(im.size, (1080, 1350))

    def test_first_comment_posts_krukeaw_link(self) -> None:
        ok = MagicMock(ok=True, status_code=200)
        ok.json.return_value = {"id": "c1"}
        with patch("engine.fb_publisher.requests.post", return_value=ok) as mp:
            cid = post_first_comment("https://www.facebook.com/123_456", "tok", "https://www.krukeaw.online/games")
        self.assertEqual(cid, "c1")
        self.assertIn("https://www.krukeaw.online/games", mp.call_args.kwargs["data"]["message"])

    def test_main_import_and_recent_post_guard(self) -> None:
        import json
        from datetime import datetime, timezone
        import main as krukeaw_main

        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "posted_items.json"
            now_iso = datetime.now(timezone.utc).isoformat()
            hp.write_text(json.dumps({"posted": [{"title": "recent", "published_at": now_iso}]}), encoding="utf-8")
            too_soon, _ = krukeaw_main._posted_within_minutes(45, history_path=hp)
            self.assertTrue(too_soon)
            hp.write_text(json.dumps({"posted": [{"title": "old", "published_at": "2020-01-01T00:00:00+00:00"}]}), encoding="utf-8")
            too_soon_old, _ = krukeaw_main._posted_within_minutes(45, history_path=hp)
            self.assertFalse(too_soon_old)


if __name__ == "__main__":
    unittest.main()
