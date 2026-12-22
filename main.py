#!/usr/bin/env python3
"""CLI entrypoint for KruKeaw Facebook Automation."""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone
from pathlib import Path

from engine.history_store import load_posted_items
from engine.pipeline import run_publish_pipeline


def _posted_within_minutes(minutes: int = 45, history_path: Path | None = None) -> tuple[bool, str]:
    items = load_posted_items(history_path)
    if not items:
        return False, ""
    now = datetime.now(timezone.utc)
    for row in reversed(items[-5:]):
        raw_ts = str(row.get("published_at") or "").strip()
        if not raw_ts:
            continue
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_s = (now - dt.astimezone(timezone.utc)).total_seconds()
            if 0 <= age_s < minutes * 60:
                return True, f"{age_s / 60:.1f}m ago ({row.get('title', '')[:45]})"
        except Exception:
            continue
    return False, ""


def main() -> int:
    parser = argparse.ArgumentParser(description="KruKeaw Math Education Publisher")
    parser.add_argument("--mode", choices=["photo-post", "reel"], default="photo-post")
    parser.add_argument("--topic", default="", help="Optional custom topic")
    parser.add_argument("--output", default="", help="Optional output path")
    parser.add_argument("--publish", action="store_true", help="Publish to Facebook Page")
    args = parser.parse_args()
    out = Path(args.output) if args.output else None

    if args.publish and not args.topic and os.environ.get("KRUKEAW_FORCE", "").strip() != "1":
        too_soon, info = _posted_within_minutes(45)
        if too_soon:
            print(f"[KRUKEAW SKIP: recent_post] Already posted {info}; preventing double-post.")
            return 0

    res = run_publish_pipeline(mode=args.mode, topic_prompt=args.topic or None, output_path=out, publish=args.publish)
    print(f"[KRUKEAW COMPLETE: {res['mode']}] {res['title']} | FB: {res['facebook']} | Dur: {res['duration']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
