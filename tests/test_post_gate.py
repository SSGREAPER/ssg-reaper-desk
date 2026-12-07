import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import post_gate as pg  # noqa: E402

TZ = ZoneInfo("America/Los_Angeles")


def at(h, m=0, day=6):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


def log(*items):
    return [(ts, text) for ts, text in items]


class PostGateTests(unittest.TestCase):
    cfg = pg.GateConfig()

    def test_empty_log_allows(self):
        self.assertTrue(pg.check([], "hi", at(8), self.cfg).allowed)

    def test_daily_cap_blocks_fourth_post(self):
        posts = log((at(0, 30), "a"), (at(3, 30), "b"), (at(6, 30), "c"))
        d = pg.check(posts, "d", at(21), self.cfg)
        self.assertFalse(d.allowed)
        self.assertIn("daily cap", d.reason)

    def test_cap_resets_next_day(self):
        posts = log((at(0, 30), "a"), (at(3, 30), "b"), (at(6, 30), "c"))
        self.assertTrue(pg.check(posts, "d", at(8, day=7), self.cfg).allowed)

    def test_spacing_blocks_under_150_minutes(self):
        d = pg.check(log((at(18, 25), "a")), "b", at(20, 0), self.cfg)
        self.assertFalse(d.allowed)
        self.assertIn("too soon", d.reason)

    def test_spacing_allows_at_exactly_150_minutes(self):
        d = pg.check(log((at(18, 0), "a")), "b", at(20, 30), self.cfg)
        self.assertTrue(d.allowed, d.reason)

    def test_reserved_slot_blocks(self):
        d = pg.check([], "x", at(10, 5), self.cfg)
        self.assertFalse(d.allowed)
        self.assertIn("reserved", d.reason)

    def test_outside_reserved_window_allows(self):
        self.assertTrue(pg.check([], "x", at(10, 30), self.cfg).allowed)

    def test_exact_duplicate_blocked_even_when_reflowed(self):
        posts = log((at(0, 10), "Hello   world\nagain"))
        d = pg.check(posts, "Hello world again", at(8), self.cfg)
        self.assertFalse(d.allowed)
        self.assertIn("duplicate", d.reason)

    def test_near_duplicate_is_allowed(self):
        posts = log((at(0, 10), "Hello world"))
        self.assertTrue(pg.check(posts, "Hello world!", at(8), self.cfg).allowed)

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "log.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": "2026-12-06T08:00:00-08:00", "text": "a"}) + "\n")
            ok = pg.main(["--log", path, "--text", "b", "--now", "2026-12-06T12:00:00-08:00"])
            blocked = pg.main(["--log", path, "--text", "a", "--now", "2026-12-06T12:00:00-08:00"])
            missing = pg.main(["--log", os.path.join(d, "none.jsonl"), "--text", "b",
                               "--now", "2026-12-06T12:00:00-08:00"])
        self.assertEqual((ok, blocked, missing), (0, 1, 0))


if __name__ == "__main__":
    unittest.main()
