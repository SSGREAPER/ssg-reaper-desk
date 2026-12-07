#!/usr/bin/env python3
"""rule_tester: the learning loop's keep-or-rollback decision.

A new rule is tested on the agent's next N scored tasks (default 5) against
a baseline: the agent's average over its last 10 scored tasks.

Task scores:  2 = passed proof first try
              1 = passed after one fix
              0 = failed twice, redone, or corrected by the owner

  average >= baseline  -> KEEP     (bump the rule version)
  average <  baseline  -> ROLLBACK (restore the old text, log why)
  fewer than N scores  -> PENDING  (keep testing)

Usage:
    python scripts/rule_tester.py --history 2,2,1,2,2,1,2,2,2,1 --trial 2,2,1,2,2
Standard library only. Exit code: 0 KEEP, 1 ROLLBACK, 2 PENDING.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import List, Optional, Sequence

VALID = (0, 1, 2)


@dataclass
class Verdict:
    decision: str  # KEEP | ROLLBACK | PENDING
    baseline: Optional[float]
    trial_avg: Optional[float]
    detail: str


def _validate(scores: Sequence[int]) -> None:
    for s in scores:
        if s not in VALID:
            raise ValueError(f"score must be 0, 1 or 2, got {s!r}")


def baseline(history: Sequence[int], window: int = 10) -> float:
    _validate(history)
    recent = list(history)[-window:]
    if not recent:
        raise ValueError("need at least one scored task for a baseline")
    return sum(recent) / len(recent)


def judge(history: Sequence[int], trial: Sequence[int], n: int = 5) -> Verdict:
    base = baseline(history)
    _validate(trial)
    if len(trial) < n:
        return Verdict("PENDING", base, None, f"{len(trial)}/{n} trial tasks scored")
    window = list(trial)[:n]
    avg = sum(window) / n
    if avg >= base:
        return Verdict("KEEP", base, avg, f"trial avg {avg:.2f} >= baseline {base:.2f}")
    return Verdict("ROLLBACK", base, avg, f"trial avg {avg:.2f} < baseline {base:.2f}")


def _scores(text: str) -> List[int]:
    return [int(x) for x in text.split(",") if x.strip() != ""]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--history", required=True, help="comma-separated past scores, oldest first")
    ap.add_argument("--trial", required=True, help="comma-separated scores since the rule changed")
    ap.add_argument("--n", type=int, default=5, help="trial length (default 5)")
    args = ap.parse_args(argv)
    v = judge(_scores(args.history), _scores(args.trial), args.n)
    print(f"{v.decision}: {v.detail}")
    return {"KEEP": 0, "ROLLBACK": 1, "PENDING": 2}[v.decision]


if __name__ == "__main__":
    sys.exit(main())
