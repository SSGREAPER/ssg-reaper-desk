#!/usr/bin/env python3
"""usage_governor: turn "percent of weekly usage used" into a work mode.

Daily budget = (100 - used%) / days until reset.

  used <  60%  NORMAL          everything runs
  60-80%       LEAN            one scan a day, no long-form, review weekly only
  80-95%       PAUSE_NONURGENT queued posts, inbound replies, crisis replies only
  >= 95%       HOLD            queued posts and crisis replies only

Paid or extra usage is never bought; the governor only throttles work.

Usage:
    python scripts/usage_governor.py --used 97 --days-to-reset 1.5
Standard library only.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Optional, List


@dataclass
class Mode:
    name: str
    daily_budget_pct: float
    allowed: str


def governor(used_pct: float, days_to_reset: float) -> Mode:
    if not 0 <= used_pct <= 100:
        raise ValueError("used_pct must be between 0 and 100")
    if days_to_reset <= 0:
        raise ValueError("days_to_reset must be positive")
    budget = (100 - used_pct) / days_to_reset
    if used_pct >= 95:
        return Mode("HOLD", budget, "queued posts and crisis replies only")
    if used_pct >= 80:
        return Mode("PAUSE_NONURGENT", budget,
                    "queued posts, inbound replies and crisis replies; no new video jobs")
    if used_pct >= 60:
        return Mode("LEAN", budget, "one scan a day, no long-form, weekly review only")
    return Mode("NORMAL", budget, "everything runs")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--used", type=float, required=True, help="percent of usage used")
    ap.add_argument("--days-to-reset", type=float, required=True)
    args = ap.parse_args(argv)
    m = governor(args.used, args.days_to_reset)
    print(f"{m.name}: budget {m.daily_budget_pct:.1f}%/day - {m.allowed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
