#!/usr/bin/env python3
"""CLI entrypoint for KruKeaw Facebook Automation."""
from __future__ import annotations

import argparse
from pathlib import Path

from engine.pipeline import run_publish_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description="KruKeaw Math Education Publisher")
    parser.add_argument("--mode", choices=["photo-post", "reel"], default="photo-post")
    parser.add_argument("--topic", default="", help="Optional custom topic")
    parser.add_argument("--output", default="", help="Optional output path")
    parser.add_argument("--publish", action="store_true", help="Publish to Facebook Page")
    args = parser.parse_args()
    out = Path(args.output) if args.output else None
    res = run_publish_pipeline(mode=args.mode, topic_prompt=args.topic or None, output_path=out, publish=args.publish)
    print(f"[KRUKEAW COMPLETE: {res['mode']}] {res['title']} | FB: {res['facebook']} | Dur: {res['duration']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
