"""KruKeaw 6-slot daily Thai Math Games, Fast Math, Multiplication, Worksheets & O-NET content writer."""
from __future__ import annotations

import json
import logging
import os
import random
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview")
SITE_URL = "https://www.krukeaw.online"
_THAI_ATTACHED = frozenset("\u0e30\u0e31\u0e32\u0e33\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a\u0e45\u0e46\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e")

SLOT_THEMES: dict[str, tuple[str, str, str]] = {
    "07:00": ("คิดเลขเร็วตอนเช้า", "ทริคคิดเลขเร็ว 180 IQ ก่อนไปโรงเรียน สำหรับเด็ก ป.1–ป.6", f"{SITE_URL}/fastmath"),
    "09:30": ("สูตรลัด 1 หน้า", "สรุปสูตรลัด 1 หน้า / ตารางสูตรคูณ แม่ 2–12 เน้นกดเซฟเก็บไว้สอนลูก", f"{SITE_URL}/times_table"),
    "12:00": ("แนะนำเกมคณิตฟรี", "พาเล่น/แนะนำเกมคณิตศาสตร์สนุกๆ เล่นฟรีบนเว็บครูแก้ว", f"{SITE_URL}/games"),
    "15:30": ("แจกไอเดียใบงานฟรี", "แจกไอเดียใบงานคณิต PDF ฟรี หรือสรุปเตรียมสอบ O-NET ป.6 สำหรับครูและผู้ปกครอง", f"{SITE_URL}/worksheet"),
    "18:00": ("ทบทวน 3 นาทีหลังเลิกเรียน", "โจทย์สั้นเข้าใจง่าย 3 ขั้นตอนจบ ทบทวนหลังเลิกเรียน ป.1–ม.3", f"{SITE_URL}/learn"),
    "20:00": ("ควิซ IQ ก่อนนอน", "คำถาม/ปริศนาคณิตศาสตร์สนุกๆ ก่อนนอน ชวนพ่อแม่ลูกตอบในคอมเมนต์", f"{SITE_URL}/arcade"),
}

# 7-day rotating themes aligned with Asia/Bangkok weekday (0=Monday .. 6=Sunday)
WEEKLY_THEMES: dict[int, dict[str, tuple[str, str]]] = {
    0: {  # วันจันทร์: สูตรคูณ & คิดเลขเร็ว
        "theme": ("สูตรคูณ & คิดเลขเร็ว", f"{SITE_URL}/times_table"),
        "12:00": ("ทริคคูณแม่ 9 / แม่ 11 ฉบับเร็ว", f"{SITE_URL}/times_table"),
        "15:30": ("ใบงานฝึกสูตรคูณและคิดเลขเร็วฟรี", f"{SITE_URL}/worksheet"),
        "18:00": ("วิธีบวกเลขจับคู่ 10 ในใจ 3 วิ", f"{SITE_URL}/fastmath"),
        "20:00": ("ควิซแข่งความไวสูตรคูณก่อนนอน", f"{SITE_URL}/arcade"),
    },
    1: {  # วันอังคาร: เศษส่วน & ทศนิยม (ป.4–ป.6)
        "theme": ("เศษส่วน & ทศนิยม (ป.4–ป.6)", f"{SITE_URL}/learn"),
        "12:00": ("เทคนิคบวกเศษส่วนแบบผีเสื้อจำง่าย", f"{SITE_URL}/learn"),
        "15:30": ("ใบงานเศษส่วนและทศนิยมพร้อมเฉลยฟรี", f"{SITE_URL}/worksheet"),
        "18:00": ("แปลง % เป็นเศษส่วนใน 5 วินาที", f"{SITE_URL}/fastmath"),
        "20:00": ("โจทย์เศษส่วนหลอกตา ตอบถูกกี่คน?", f"{SITE_URL}/arcade"),
    },
    2: {  # วันพุธ: วันแห่งเกมคณิต
        "theme": ("วันแห่งเกมคณิตครูแก้ว", f"{SITE_URL}/games"),
        "12:00": ("รีวิวเกม Math Racing แข่งรถคิดเลขฟรี", f"{SITE_URL}/math_racing"),
        "15:30": ("แนะนำเกม Math Shop ฝึกคิดเงิน-ทอนเงินสนุกๆ", f"{SITE_URL}/math_shop"),
        "18:00": ("ตะลุยด่าน Math Knight อัศวินคณิตศาสตร์", f"{SITE_URL}/math_knight"),
        "20:00": ("ท้าชิง Leaderboard เกมคณิตประจำสัปดาห์", f"{SITE_URL}/leaderboard"),
    },
    3: {  # วันพฤหัสบดี: เรขาคณิต & มุม (360°)
        "theme": ("เรขาคณิต & มุม (360°)", f"{SITE_URL}/learn"),
        "12:00": ("ทำไมวงกลมถึงมี 360 องศา? เข้าใจใน 30 วิ", f"{SITE_URL}/learn"),
        "15:30": ("สรุปสูตรพื้นที่รูปทรงเรขาคณิต 1 หน้า + ใบงานฟรี", f"{SITE_URL}/worksheet"),
        "18:00": ("ทริคจำมุมภายในสามเหลี่ยม 180 องศา", f"{SITE_URL}/learn"),
        "20:00": ("ปริศนานับจำนวนสามเหลี่ยม ทายได้ไหมคะ?", f"{SITE_URL}/arcade"),
    },
    4: {  # วันศุกร์: พิชิต O-NET ป.6
        "theme": ("พิชิต O-NET ป.6", f"{SITE_URL}/onet"),
        "12:00": ("เก็งแนวโจทย์ปัญหา O-NET ป.6 ออกบ่อย", f"{SITE_URL}/onet"),
        "15:30": ("แจกแนวข้อสอบ O-NET ป.6 พร้อมเฉลยฟรี", f"{SITE_URL}/onet"),
        "18:00": ("3 จุดที่เด็กชอบพลาดในข้อสอบคณิต O-NET", f"{SITE_URL}/onet"),
        "20:00": ("ลองทำโจทย์ O-NET 1 ข้อก่อนนอน!", f"{SITE_URL}/onet"),
    },
    5: {  # วันเสาร์: วันของครู & ผู้ปกครอง
        "theme": ("วันของครู & ผู้ปกครอง", f"{SITE_URL}/teaching-media"),
        "12:00": ("แนะนำสื่อการสอนคณิตฟรีบนเว็บครูแก้ว", f"{SITE_URL}/teaching-media"),
        "15:30": ("วิธีพิมพ์ใบงาน PDF ฟรีพร้อมเฉลยไว้สอนลูก", f"{SITE_URL}/worksheet"),
        "18:00": ("เคล็ดลับสอนลูกไม่ให้เบื่อและไม่กลัววิชาเลข", f"{SITE_URL}/games"),
        "20:00": ("คำถามชวนพ่อแม่ลูกช่วยกันตอบก่อนนอน", f"{SITE_URL}/arcade"),
    },
    6: {  # วันอาทิตย์: ป.1–ม.3 & 180 IQ
        "theme": ("ป.1–ม.3 & 180 IQ", f"{SITE_URL}/fastmath"),
        "12:00": ("เกมคิดเลขเร็ว 180 IQ ฝึกสมองวันหยุดฟรี", f"{SITE_URL}/fastmath"),
        "15:30": ("รวมลิงก์เกม 1,290 เกม ป.1–ม.3 บนเว็บครูแก้ว", f"{SITE_URL}/games"),
        "18:00": ("ปริศนาสมการ ม.1–ม.3 คิดยังไงให้ไวที่สุด", f"{SITE_URL}/learn"),
        "20:00": ("ทายตัวเลขซ่อนเงื่อน ปิดท้ายวันหยุด", f"{SITE_URL}/arcade"),
    },
}

_DAY_NAMES_TH = ("วันจันทร์", "วันอังคาร", "วันพุธ", "วันพฤหัสบดี", "วันศุกร์", "วันเสาร์", "วันอาทิตย์")


def resolve_slot_plan(slot_time: str | None = None, now_bkk: datetime | None = None) -> tuple[str, str, str, str]:
    """Return (day_name_th, category, prompt_desc, target_url) using Asia/Bangkok weekday & slot."""
    now = now_bkk or datetime.now(ZoneInfo("Asia/Bangkok"))
    wd = now.weekday()
    day_th = _DAY_NAMES_TH[wd]
    day_plan = WEEKLY_THEMES.get(wd, WEEKLY_THEMES[0])
    theme_name, theme_url = day_plan["theme"]
    st = (slot_time or "").strip()
    if st in day_plan:
        sub_topic, sub_url = day_plan[st]
        return day_th, f"{theme_name}", f"คอนเทนต์ประจำ{day_th} รอบ {st} น. ธีม '{theme_name}' หัวข้อ '{sub_topic}'", sub_url
    if st in SLOT_THEMES:
        cat, desc, url = SLOT_THEMES[st]
        return day_th, cat, f"คอนเทนต์ประจำ{day_th} รอบ {st} น. ธีม '{theme_name}' — {desc}", url if st == "07:00" else theme_url
    return day_th, theme_name, f"คอนเทนต์ประจำ{day_th} ธีม '{theme_name}' ทริคคณิต เกมคณิต ใบงานฟรี ป.1–ม.3", theme_url


def clean_cut(text: str, limit: int) -> str:
    s = " ".join((text or "").split()).strip()
    if len(s) <= limit:
        return s
    sp = s[:limit].rfind(" ")
    if sp >= limit // 2:
        return s[:sp].strip()
    cut = limit
    while cut > limit // 2 and s[cut] in _THAI_ATTACHED:
        cut -= 1
    return s[:cut].strip()


@dataclass
class KruKeawBeat:
    beat_id: str
    tag: str
    headline: str
    bullet: str
    spoken_script: str


@dataclass
class KruKeawPost:
    title: str
    category: str
    summary: str
    bullets: list[str]
    caption: str
    hashtags: list[str]
    source_url: str
    beats: list[KruKeawBeat] = field(default_factory=list)


KRUKEAW_EPISODES: list[dict[str, Any]] = [
    {
        "title": "ทริคคูณแม่ 9 ด้วยนิ้วมือ ไม่ต้องท่องจำก็คิดถูกใน 3 วินาที!",
        "category": "ตารางสูตรคูณสนุก",
        "summary": "ชวนเด็กๆ และผู้ปกครองใช้เทคนิคชูนิ้ว 10 นิ้วคูณแม่ 9 เข้าใจง่าย จำได้ทันทีและนำไปฝึกต่อได้ฟรีที่เว็บครูแก้ว",
        "bullets": [
            "ตัวอย่าง 9 x 4: งอนิ้วที่ 4 ลง นับนิ้วซ้ายได้ 3 นิ้วขวาได้ 6 → คำตอบคือ 36",
            "สังเกตผลบวกเลขโดด: 9, 18 (1+8=9), 27 (2+7=9), 36 (3+6=9) ทุกตัวรวมกันได้ 9",
            "ฝึกตารางสูตรคูณ แม่ 2–12 และเกมจับเวลาฟรี กดลิงก์ในคอมเมนต์แรกได้เลยค่ะ",
        ],
        "source_url": f"{SITE_URL}/times_table",
        "hashtags": ["#ครูแก้ว", "#สูตรคูณ", "#คณิตศาสตร์สนุก", "#คิดเลขเร็ว", "#สื่อการสอน"],
        "beats": [
            ("hook", "ทริคสูตรคูณ", "คูณแม่ 9 ใน 3 วินาที ไม่ต้องท่องให้ปวดหัว!", "ใช้แค่นิ้วมือ 10 นิ้วของเราเองเลยค่ะ", "สวัสดีค่ะ ครูแก้วมีทริคคูณแม่ 9 แบบสนุกๆ มาฝาก ใช้แค่นิ้วมือก็ได้คำตอบใน 3 วินาทีนะคะ"),
            ("step1", "ลองทำตามกัน", "ตัวอย่าง 9 x 4 ให้งอนิ้วที่ 4 ลง", "ฝั่งซ้ายเหลือ 3 นิ้ว ฝั่งขวาเหลือ 6 นิ้ว", "ลองยกมือ 10 นิ้วขึ้นมานะคะ เช่น 9 คูณ 4 ให้งอนิ้วที่ 4 ซ้ายเหลือ 3 ขวาเหลือ 6 ค่ะ"),
            ("step2", "ได้คำตอบทันที", "นำเลขซ้ายกับขวามาต่อกัน = 36!", "แถมเลขโดดทุกตัวของแม่ 9 บวกกันได้ 9 เสมอ", "เอา 3 กับ 6 มาต่อกันก็ได้ 36 เลยค่ะ ง่ายมากๆ แถมบวกกันได้ 9 ทุกครั้งนะคะ"),
            ("cta", "ฝึกต่อฟรี", "ลองทาย 9 x 7 = ? คอมเมนต์บอกครูแก้วเลย", "ฝึกตารางสูตรคูณแม่ 2–12 ฟรี ดูลิงก์ในคอมเมนต์แรกค่ะ", "แล้ว 9 คูณ 7 ได้เท่าไหร่ พิมพ์ตอบไว้ใต้โพสต์ ส่วนลิงก์ฝึกฟรีอยู่ในคอมเมนต์แรกนะคะ"),
        ],
    },
    {
        "title": "ทริคบวกเลขเร็วในใจ แบบจับคู่ให้ครบ 10 คิดไวขึ้น 2 เท่า!",
        "category": "คิดเลขเร็วตอนเช้า",
        "summary": "สอนลูกจับคู่เลขสิบ (1+9, 2+8, 3+7, 4+6, 5+5) ช่วยให้คิดเลขเร็วในใจคล่องขึ้น ไม่ต้องนับนิ้วทีละตัว",
        "bullets": [
            "ท่องคู่สิบให้คล่อง: 1 คู่ 9 • 2 คู่ 8 • 3 คู่ 7 • 4 คู่ 6 • 5 คู่ 5",
            "ตัวอย่าง 7 + 8 + 3 = (7 + 3) + 8 = 10 + 8 = 18 คิดจบในเสี้ยววินาที",
            "ลองเล่นเกมคิดเลขเร็ว 180 IQ ฟรีบนเว็บครูแก้ว ดูลิงก์ในคอมเมนต์แรกค่ะ",
        ],
        "source_url": f"{SITE_URL}/fastmath",
        "hashtags": ["#ครูแก้ว", "#คิดเลขเร็ว", "#คณิตศาสตร์ป1", "#เกมคณิตศาสตร์", "#ใบงานฟรี"],
        "beats": [
            ("hook", "คิดเลขเร็ว", "บวกเลขในใจไวขึ้น 2 เท่า แค่รู้จักคู่สิบ!", "ฝึกก่อนไปโรงเรียนวันละ 2 นาทีนะคะ", "สวัสดีค่ะ วันนี้ครูแก้วชวนฝึกบวกเลขเร็วแบบไม่ต้องนับนิ้ว ด้วยเทคนิคจับคู่ให้ครบ 10 ค่ะ"),
            ("step1", "จำ 5 คู่สิบ", "1+9 • 2+8 • 3+7 • 4+6 • 5+5 = 10", "เห็นคู่ไหนรวมกันได้ 10 จับมารวมกันก่อนเลย", "จำแค่ 5 คู่ค่ะ 1 คู่ 9, 2 คู่ 8, 3 คู่ 7, 4 คู่ 6 และ 5 คู่ 5 ทุกคู่ได้ 10 นะคะ"),
            ("step2", "ตัวอย่างง่ายๆ", "7 + 8 + 3 จับ (7+3) = 10 แล้ว + 8 = 18", "ทำให้โจทย์ยาวๆ กลายเป็นเลขง่ายในพริบตา", "อย่าง 7 บวก 8 บวก 3 ให้จับ 7 กับ 3 เป็น 10 ก่อน แล้วค่อยบวก 8 ก็ได้ 18 ทันทีค่ะ"),
            ("cta", "ชวนตอบโจทย์", "ลองคิด 6 + 9 + 4 = ? พิมพ์ตอบเลยค่ะ", "เล่นเกมคิดเลขเร็ว 180 IQ ฟรี ลิงก์อยู่คอมเมนต์แรกนะคะ", "ลองตอบครูแก้วหน่อยนะคะว่า 6 บวก 9 บวก 4 ได้เท่าไหร่ ลิงก์เกมฟรีอยู่ในคอมเมนต์แรกค่ะ"),
        ],
    },
    {
        "title": "เบื่อแบบฝึกหัดเดิมๆ ไหม? ชวนลูกเล่นเกมคณิตศาสตร์ฟรี 1,290 เกม!",
        "category": "เกมคณิตศาสตร์ฟรี",
        "summary": "เปลี่ยนวิชาเลขให้เป็นเกมสนุก ทั้ง Math Knight, Math Racing และ Math Shop ครอบคลุมบทเรียน ป.1–ม.3 เล่นฟรีไม่เสียเงิน",
        "bullets": [
            "ครบ 209 บทเรียน ป.1–ม.3 รวมกว่า 1,290 เกมฝึกทักษะสนุกๆ",
            "มีทั้งเกมแข่งรถคิดเลข เกมอัศวินคณิต และเกมร้านค้าฝึกทอนเงิน",
            "กดเข้าเล่นฟรีได้เลยที่ลิงก์ในคอมเมนต์แรกนะคะ",
        ],
        "source_url": f"{SITE_URL}/games",
        "hashtags": ["#ครูแก้ว", "#เกมคณิตศาสตร์", "#เรียนฟรีออนไลน์", "#สื่อการสอน", "#คณิตศาสตร์สนุก"],
        "beats": [
            ("hook", "เกมคณิตฟรี", "ลูกไม่ชอบวิชาเลข ลองให้เล่นเป็นเกมดูนะคะ!", "เปลี่ยนโจทย์ยากให้กลายเป็นด่านสนุกๆ", "ถ้าลูกหรือนักเรียนเบื่อทำแบบฝึกหัด ลองเปลี่ยนมาเล่นเกมคณิตศาสตร์ของครูแก้วดูนะคะ"),
            ("step1", "เล่นได้ทุกระดับ", "ครบ ป.1 ถึง ม.3 กว่า 1,290 เกมฟรี", "เลือกเล่นตามบทเรียนที่กำลังเรียนในห้องได้ทันที", "บนเว็บมีให้เลือกครบตั้งแต่ ป.1 ถึง ม.3 กว่า 1,290 เกม ทั้งบวก ลบ คูณ หาร และสมการค่ะ"),
            ("step2", "เกมฮิตเด็กชอบ", "Math Racing แข่งรถคิดเลข & Math Shop ร้านค้า", "สนุกเพลิน แถมได้ฝึกคิดแม่นยำขึ้นโดยไม่รู้ตัว", "มีทั้งเกมแข่งรถคิดเลข อัศวินคณิต และเกมร้านค้าฝึกทอนเงินที่เด็กๆ ชอบมากค่ะ"),
            ("cta", "เข้าเล่นได้เลย", "กดลิงก์เว็บครูแก้วในคอมเมนต์แรกนะคะ", "เล่นฟรีบนมือถือ แท็บเล็ต และคอมพิวเตอร์ค่ะ", "ผู้ปกครองและคุณครูกดลิงก์ในคอมเมนต์แรกไปให้เด็กๆ ทดลองเล่นฟรีได้เลยนะคะ"),
        ],
    },
    {
        "title": "แจกแนวทางใบงานคณิต PDF ฟรี + สรุปเตรียมสอบ O-NET ป.6!",
        "category": "แจกไอเดียใบงานฟรี",
        "summary": "ครูและผู้ปกครองสามารถสร้างใบงานคณิตศาสตร์พร้อมเฉลยและฝึกข้อสอบ O-NET ป.6 ได้ฟรีตลอดทั้งเทอมที่เว็บครูแก้ว",
        "bullets": [
            "เลือกหัวข้อ ป.1–ม.3 แล้วพิมพ์ใบงานคณิต PDF ไปใช้ในห้องเรียนหรือที่บ้านได้ฟรี",
            "รวมแนวข้อสอบ O-NET ป.6 พร้อมคำอธิบายเข้าใจง่ายทีละขั้นตอน",
            "เก็บลิงก์ดาวน์โหลดใบงานฟรีได้ที่คอมเมนต์แรกเลยค่ะ",
        ],
        "source_url": f"{SITE_URL}/worksheet",
        "hashtags": ["#ครูแก้ว", "#ใบงานฟรี", "#ONETป6", "#สื่อการสอนคณิต", "#ครูประถม"],
        "beats": [
            ("hook", "ใบงานคณิตฟรี", "คุณครูและผู้ปกครอง! มีใบงาน PDF ฟรีพร้อมเฉลย", "ประหยัดเวลาออกข้อสอบไปใช้สอนเด็กๆ ได้เลยค่ะ", "สวัสดีค่ะ วันนี้ครูแก้วเอาแหล่งใบงานคณิตศาสตร์ฟรีสำหรับคุณครูและผู้ปกครองมาแบ่งปันนะคะ"),
            ("step1", "เลือกระดับชั้นได้", "ปรับระดับความยากได้ตั้งแต่ ป.1 ถึง ม.3", "สั่งพิมพ์เป็นใบงานฝึกทำที่บ้านหรือห้องเรียนได้ทันที", "เลือกบทเรียนและระดับชั้นได้เองตั้งแต่ ป.1 ถึง ม.3 พร้อมเฉลยครบชุดเลยค่ะ"),
            ("step2", "เตรียมสอบ O-NET", "มีชุดฝึกข้อสอบ O-NET ป.6 เข้าใจง่าย", "ช่วยให้เด็กๆ มั่นใจก่อนลงสนามสอบจริงมากขึ้น", "แถมยังมีชุดฝึกข้อสอบ O-NET ป.6 ให้เด็กๆ ลองทำจับเวลาจริงได้ด้วยนะคะ"),
            ("cta", "โหลดฟรีเลย", "กดดูลิงก์ใบงานฟรีในคอมเมนต์แรกค่ะ", "ฝากแชร์เก็บไว้ใช้สอนลูกหลานกันนะคะ", "กดลิงก์ในคอมเมนต์แรกไปเลือกใบงานฟรี และฝากแชร์เก็บไว้ใช้กันได้เลยนะคะ"),
        ],
    },
]


def _call_gemini_json(system_prompt: str, user_prompt: str, api_key: str) -> dict[str, Any] | None:
    if not api_key:
        return None
    import time

    for model in GEMINI_MODELS:
        for attempt in range(2):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 2048, "responseMimeType": "application/json"},
                    },
                    timeout=30,
                )
                if r.ok:
                    txt = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    txt = re.sub(r"^```json\s*|\s*```$", "", txt)
                    return json.loads(txt)
                logger.warning("Gemini (%s) HTTP %s (attempt %d/2)", model, r.status_code, attempt + 1)
                if r.status_code in (429, 500, 503) and attempt == 0:
                    time.sleep(3)
                    continue
                break
            except Exception as exc:
                logger.warning("Gemini (%s) error (attempt %d/2): %s", model, attempt + 1, exc)
                if attempt == 0:
                    time.sleep(2)
                    continue
                break
    return None


def _episode_to_post(ep: dict[str, Any]) -> KruKeawPost:
    beats = [
        KruKeawBeat(b[0], clean_cut(b[1], 22), clean_cut(b[2], 70), clean_cut(b[3], 90), clean_cut(b[4], 185))
        for b in ep["beats"]
    ]
    tags = list(ep.get("hashtags") or ["#ครูแก้ว", "#คณิตศาสตร์สนุก", "#เกมคณิตศาสตร์", "#คิดเลขเร็ว", "#ใบงานฟรี"])[:5]
    bullets = list(ep["bullets"])
    caption = (
        f"💙 {ep['title']}\n\n"
        f"{ep['summary']}\n\n"
        f"• {bullets[0]}\n• {bullets[1]}\n• {bullets[2]}\n\n"
        + " ".join(tags[:3])
    )
    return KruKeawPost(
        title=ep["title"],
        category=ep["category"],
        summary=ep["summary"],
        bullets=bullets,
        caption=caption,
        hashtags=tags,
        source_url=str(ep.get("source_url") or SITE_URL),
        beats=beats,
    )


def select_next_krukeaw_post(
    *,
    topic_prompt: str | None = None,
    slot_time: str | None = None,
    posted_titles: list[str] | set[str] | None = None,
    api_key: str = "",
) -> KruKeawPost:
    key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    posted = {re.sub(r"\s+", "", t.lower())[:28] for t in (posted_titles or []) if t}
    now_bkk = datetime.now(ZoneInfo("Asia/Bangkok"))
    today_th = now_bkk.strftime("%d/%m/%Y")
    day_th, slot_cat, slot_desc, slot_url = resolve_slot_plan(slot_time, now_bkk)

    if key:
        sys_p = (
            "คุณคือ 'ครูแก้ว' คุณครูคณิตศาสตร์ใจดี สนุก เข้าใจง่าย ของเพจ 'ครูแก้ว - สนุกกับคณิต' (เว็บ krukeaw.online) "
            "เขียนบทโพสต์/คลิปสั้น 4 Beats (hook, step1, step2, cta) ภาษาไทยอบอุ่น เป็นกันเอง เสียงผู้หญิงลงท้าย 'ค่ะ / นะคะ' "
            "สอนทริคคิดเลขเร็ว ตารางสูตรคูณ ป.1–ม.3 เกมคณิต ใบงานฟรี หรือคำถามชวนคิดที่เฉลยชัดเจนถูกต้อง 100% "
            "ตั้งชื่อด้วยโจทย์จริง ระบุระดับชั้น เลขและหน่วยให้ครบ แคปชันต้องมีวิธีคิดและเฉลยที่ตรวจย้อนกลับแล้ว จบด้วยวิธีตรวจคำตอบ ห้ามชวนคลิกหรือใส่ URL ใช้ 2-3 แฮชแท็กเฉพาะเรื่อง ตอบเป็น JSON เท่านั้น "
            '{"title":"...","category":"...","summary":"...","bullets":["1","2","3"],"hashtags":["#ครูแก้ว","#คณิตศาสตร์สนุก",...],"caption":"...","beats":[{"beat_id":"hook","tag":"...","headline":"...","bullet":"...","spoken_script":"..."}]}'
        )
        avoid = "\n".join(list(posted_titles or [])[:8])
        prompt = (
            f"วันนี้{day_th}ที่ {today_th}\nโจทย์: {topic_prompt.strip()}\nห้ามซ้ำหัวข้อเหล่านี้:\n{avoid}"
            if (topic_prompt and topic_prompt.strip())
            else f"วันนี้{day_th}ที่ {today_th}\nหมวดรอบนี้ ({slot_cat}): {slot_desc}\nห้ามซ้ำหัวข้อเหล่านี้:\n{avoid}"
        )
        style = ("เปิดด้วยคำตอบผิดแล้วหาจุดผิด", "ใช้ของใกล้ตัวอธิบายทีละขั้น", "เทียบวิธีคิดสองแบบกับโจทย์เดียว")[(now_bkk.toordinal() + {"07:00": 0, "15:30": 1, "20:00": 2}.get(slot_time, 0)) % 3]
        prompt += f"\nรูปแบบบทและภาพ {style} ฉากแรกถามโจทย์สั้นหนึ่งข้อให้ลองคิด ห้ามแสดงคำตอบในภาพแรก ฉากสองใบ้จุดสังเกต ฉากสามเฉลยด้วยสมการและหน่วย ฉากสุดท้ายตรวจย้อนกลับและให้โจทย์ต่อยอดพร้อมคำตอบในแคปชัน ห้ามเกริ่นแนะนำช่อง"
        obj = _call_gemini_json(sys_p, prompt, key)
        if obj and obj.get("title") and len(obj.get("beats") or []) >= 4:
            title = str(obj["title"]).strip()
            if re.sub(r"\s+", "", title.lower())[:28] not in posted or (topic_prompt and topic_prompt.strip()):
                raw_tags = [str(t) for t in (obj.get("hashtags") or []) if str(t).startswith("#")]
                defaults = ["#ครูแก้ว", "#คณิตศาสตร์สนุก", "#เกมคณิตศาสตร์", "#คิดเลขเร็ว", "#ใบงานฟรี"]
                for dtag in defaults:
                    if len(raw_tags) >= 5:
                        break
                    if dtag not in raw_tags:
                        raw_tags.append(dtag)
                tags = list(dict.fromkeys(raw_tags))[:3]
                cap = re.sub(r"https?://\S+|#\S+", "", str(obj.get("caption") or "")).strip()
                if not cap:
                    cap = title + "\n" + str(obj.get("summary") or "")
                cap += "\n\n" + " ".join(tags)
                beats = [
                    KruKeawBeat(
                        beat_id=str(b.get("beat_id", f"b{i}")),
                        tag=clean_cut(str(b.get("tag", slot_cat)), 22),
                        headline=clean_cut(str(b.get("headline", "")), 70),
                        bullet=clean_cut(str(b.get("bullet", "")), 90),
                        spoken_script=clean_cut(str(b.get("spoken_script", "")), 185),
                    )
                    for i, b in enumerate(obj["beats"][:4])
                ]
                if all(b.spoken_script for b in beats):
                    return KruKeawPost(
                        title=title,
                        category=str(obj.get("category", slot_cat)),
                        summary=str(obj.get("summary", "")).strip(),
                        bullets=[str(x) for x in (obj.get("bullets") or [])][:3],
                        caption=cap,
                        hashtags=tags,
                        source_url=slot_url,
                        beats=beats,
                    )

    fresh = [ep for ep in KRUKEAW_EPISODES if re.sub(r"\s+", "", ep["title"].lower())[:28] not in posted]
    if not fresh:
        # Build an original, checkable lesson offline when the API and library are exhausted.
        seed = now_bkk.toordinal() * 3 + {"07:00": 0, "15:30": 1, "20:00": 2}.get(slot_time, 0)
        for offset in range(720):
            n = (seed + offset) % 720
            a, b = 12 + n // 24, 2 + (n // 3) % 8
            if n % 3 == 0:
                title = f"{b} กล่อง กล่องละ {a} แท่ง รวมกี่แท่ง?"
                hint = f"แยก {a} เป็น 10 กับ {a-10} แล้วคูณทีละส่วน"
                work = f"{10*b} + {(a-10)*b} = {a*b} แท่ง"
                check = f"{a*b} ÷ {b} = {a} แท่งต่อกล่อง"
            elif n % 3 == 1:
                title = f"ส้ม {a*b} ผล แบ่งเท่ากัน {b} คน ได้คนละกี่ผล?"
                hint = f"ลองหาเลขที่คูณ {b} แล้วได้ {a*b}"
                work = f"{a*b} ÷ {b} = {a} ผลต่อคน"
                check = f"{a} × {b} = {a*b} ผล ครบพอดี"
            else:
                title = f"มี {a} บาท จ่ายไป {b} บาท เหลือเท่าไร?"
                hint = f"ลองลบ 10 ก่อน แล้วบวกคืน {10-b} บาท"
                work = f"{a-10} + {10-b} = {a-b} บาท"
                check = f"{a-b} + {b} = {a} บาท เท่าเงินตั้งต้น"
            if re.sub(r"\s+", "", title.lower())[:28] in posted:
                continue
            return _episode_to_post(dict(
                title=title, category="คณิตในชีวิตประจำวัน", summary="คิดในใจก่อนดูเฉลยนะคะ",
                bullets=[hint, work, check], hashtags=["#ครูแก้ว", "#คิดเลขในใจ"],
                beats=[(bid, label, line, "", line.replace("÷", "หาร").replace("×", "คูณ").replace("=", "เท่ากับ").replace("+", "บวก"))
                       for bid, label, line in zip(("hook", "step1", "step2", "cta"),
                                                   ("ลองคิดดู", "คำใบ้", "เฉลย", "ตรวจย้อนกลับ"),
                                                   (title, hint, work, check))]))
        raise RuntimeError("No unused math lesson available; skipping duplicate")
    return _episode_to_post(random.choice(fresh))
