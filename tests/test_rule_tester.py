import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import rule_tester as rt  # noqa: E402


class RuleTesterTests(unittest.TestCase):
    hist = [2, 2, 1, 2, 2, 1, 2, 2, 2, 1]  # baseline 1.7

    def test_baseline_uses_last_ten(self):
        self.assertAlmostEqual(rt.baseline([0] * 5 + self.hist), 1.7)

    def test_keep_when_trial_meets_baseline(self):
        self.assertEqual(rt.judge(self.hist, [2, 2, 1, 2, 2]).decision, "KEEP")  # 1.8 >= 1.7

    def test_rollback_when_lower(self):
        v = rt.judge(self.hist, [1, 1, 1, 1, 1])
        self.assertEqual(v.decision, "ROLLBACK")

    def test_pending_until_five(self):
        self.assertEqual(rt.judge(self.hist, [2, 2]).decision, "PENDING")

    def test_equal_to_baseline_keeps(self):
        self.assertEqual(rt.judge([1, 1, 1], [1, 1, 1, 1, 1]).decision, "KEEP")

    def test_invalid_score_rejected(self):
        with self.assertRaises(ValueError):
            rt.judge(self.hist, [3, 2, 2, 2, 2])

    def test_empty_history_rejected(self):
        with self.assertRaises(ValueError):
            rt.baseline([])

    def test_cli_exit_codes(self):
        self.assertEqual(rt.main(["--history", "1,1,1", "--trial", "2,2,2,2,2"]), 0)
        self.assertEqual(rt.main(["--history", "2,2,2", "--trial", "0,0,0,0,0"]), 1)
        self.assertEqual(rt.main(["--history", "2,2,2", "--trial", "2"]), 2)


if __name__ == "__main__":
    unittest.main()
