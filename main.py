"""Sandbox entrypoint for predicted-forex-week-01 (PIP TIDE).

Copies PREDICTED.json from the repository root (/bot) to /output/PREDICTED.json.
Live trading runs on the entrant's own infrastructure via bot.py; the sandbox
runs offline with env_secrets: false.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

EXPECTED_HANDLE = "pip-tide-fx"


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        payload = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"PREDICTED.json is not readable JSON in {bot_dir}: {exc}", file=sys.stderr)
        return 1
    handle = payload.get("handle")
    if handle != EXPECTED_HANDLE:
        print(f"PREDICTED.json handle {handle!r} != {EXPECTED_HANDLE!r}", file=sys.stderr)
        return 1
    if not payload.get("receipt") or not payload.get("order"):
        print("PREDICTED.json is missing its bind receipt or order", file=sys.stderr)
        return 1
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    print(f"PIP TIDE bind receipt for {handle} copied to {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
