"""History & anti-duplicate store for KruKeaw Automation."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

DEFAULT_HISTORY_PATH = Path(__file__).resolve().parent.parent / "history" / "posted_items.json"


def load_posted_items(history_path: Path | None = None) -> list[dict[str, object]]:
    path = history_path or DEFAULT_HISTORY_PATH
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("posted", [])
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def load_posted_titles(history_path: Path | None = None) -> list[str]:
    path = history_path or DEFAULT_HISTORY_PATH
    titles: list[str] = []
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for row in data.get("posted", []):
                if isinstance(row, dict) and row.get("title"):
                    titles.append(str(row["title"]))
        except Exception:
            pass
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if page_id and token:
        try:
            r = requests.get(
                f"https://graph.facebook.com/v27.0/{page_id}/posts",
                params={"fields": "message", "limit": 15, "access_token": token},
                timeout=10,
            )
            if r.ok:
                for row in r.json().get("data", []):
                    msg = str(row.get("message") or "").splitlines()[0].strip()
                    if msg:
                        titles.append(msg)
        except Exception:
            pass
    return titles


def record_posted_item(title: str, mode: str, fb_url: str, history_path: Path | None = None, source_url: str = "") -> None:
    path = history_path or DEFAULT_HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"posted": []}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {"posted": []}
    data.setdefault("posted", []).append(
        {
            "title": title,
            "source_url": source_url,
            "mode": mode,
            "facebook": fb_url,
            "published_at": datetime.now(ZoneInfo("Asia/Bangkok")).isoformat(),
        }
    )
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
