#!/usr/bin/env python3
"""post_gate: decide whether a post may go out right now.

Run this before any send or retry. It checks, in order:

  1. Daily cap       - at most `daily_cap` posts per local day.
  2. Minimum spacing - at least `min_gap_minutes` since the last post.
  3. Reserved slots  - nothing inside +/- `reserved_window_minutes` of a
                       slot the human owner keeps for himself.
  4. Exact duplicate - this exact text must not already be in the log.

Exit code 0 = ALLOW, 1 = BLOCK (reason printed). Standard library only.

The log is JSON Lines, one object per post:
    {"ts": "2026-12-06T18:25:54-08:00", "text": "..."}

Usage:
    python scripts/post_gate.py --log posts.jsonl --text "hello" \
        [--now 2026-12-06T21:00:00-08:00] [--config gate.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo


@dataclass
class GateConfig:
    daily_cap: int = 3
    min_gap_minutes: int = 150
    # "HH:MM" local-time slots the owner keeps for himself.
    reserved_slots: List[str] = field(default_factory=lambda: ["10:00", "13:00", "16:00"])
    reserved_window_minutes: int = 15
    timezone: str = "America/Los_Angeles"


@dataclass
class Decision:
    allowed: bool
    reason: str

    def __bool__(self) -> bool:  # pragma: no cover - convenience
        return self.allowed


def normalize(text: str) -> str:
    """Collapse whitespace so a re-flowed copy still counts as a duplicate."""
    return " ".join(text.split())


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def parse_ts(value: str, tz: ZoneInfo) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def load_log(lines: Iterable[str], tz: ZoneInfo) -> List[Tuple[datetime, str]]:
    posts = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        posts.append((parse_ts(row["ts"], tz), row.get("text", "")))
    posts.sort(key=lambda p: p[0])
    return posts


def check(posts: List[Tuple[datetime, str]], text: str, now: datetime,
          cfg: GateConfig) -> Decision:
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)

    today = [p for p in posts if p[0].date() == now.date()]
    if len(today) >= cfg.daily_cap:
        return Decision(False, f"daily cap reached ({len(today)}/{cfg.daily_cap})")

    if posts:
        last = posts[-1][0]
        gap = now - last
        need = timedelta(minutes=cfg.min_gap_minutes)
        if gap < need:
            wait = int((need - gap).total_seconds() // 60) + 1
            return Decision(False, f"too soon: last post {int(gap.total_seconds() // 60)} min ago, "
                                   f"need {cfg.min_gap_minutes}; wait {wait} min")

    for slot in cfg.reserved_slots:
        hh, mm = (int(x) for x in slot.split(":"))
        slot_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if abs(now - slot_dt) <= timedelta(minutes=cfg.reserved_window_minutes):
            return Decision(False, f"inside reserved slot {slot} "
                                   f"(+/-{cfg.reserved_window_minutes} min)")

    h = text_hash(text)
    for ts, old in posts:
        if text_hash(old) == h:
            return Decision(False, f"exact duplicate of a post at {ts.isoformat()}")

    return Decision(True, f"ok ({len(today) + 1}/{cfg.daily_cap} today)")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", required=True, help="JSONL post log (missing file = empty)")
    ap.add_argument("--text", required=True, help="exact text about to be posted")
    ap.add_argument("--now", help="ISO timestamp override (default: current time)")
    ap.add_argument("--config", help="JSON file overriding GateConfig fields")
    args = ap.parse_args(argv)

    cfg = GateConfig()
    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            for k, v in json.load(fh).items():
                if not hasattr(cfg, k):
                    ap.error(f"unknown config key: {k}")
                setattr(cfg, k, v)
    tz = ZoneInfo(cfg.timezone)

    try:
        with open(args.log, encoding="utf-8") as fh:
            posts = load_log(fh, tz)
    except FileNotFoundError:
        posts = []

    now = parse_ts(args.now, tz) if args.now else datetime.now(timezone.utc).astimezone(tz)
    d = check(posts, args.text, now, cfg)
    print(("ALLOW: " if d.allowed else "BLOCK: ") + d.reason)
    return 0 if d.allowed else 1


if __name__ == "__main__":
    sys.exit(main())
