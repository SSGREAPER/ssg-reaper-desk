import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import usage_governor as ug  # noqa: E402


class GovernorTests(unittest.TestCase):
    def test_modes_at_boundaries(self):
        cases = {0: "NORMAL", 59.9: "NORMAL", 60: "LEAN", 79.9: "LEAN",
                 80: "PAUSE_NONURGENT", 94.9: "PAUSE_NONURGENT", 95: "HOLD", 100: "HOLD"}
        for used, name in cases.items():
            self.assertEqual(ug.governor(used, 3).name, name, used)

    def test_daily_budget(self):
        self.assertAlmostEqual(ug.governor(40, 3).daily_budget_pct, 20.0)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            ug.governor(101, 1)
        with self.assertRaises(ValueError):
            ug.governor(10, 0)

    def test_cli(self):
        self.assertEqual(ug.main(["--used", "97", "--days-to-reset", "1.5"]), 0)


if __name__ == "__main__":
    unittest.main()
