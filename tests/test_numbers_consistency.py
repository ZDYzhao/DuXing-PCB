from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NumbersConsistencyTests(unittest.TestCase):
    """Guard against manual number drift across README.md, ACCEPTANCE.md, and evidence/."""

    def test_unittest_count_matches_evidence_across_docs(self):
        ev_sum = json.loads((ROOT / "evidence" / "unittest-summary.json").read_text(encoding="utf-8"))
        n = int(ev_sum["tests_ran"])
        self.assertTrue(ev_sum["passed"])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        acc = (ROOT / "ACCEPTANCE.md").read_text(encoding="utf-8")
        ev_md = (ROOT / "evidence" / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"**{n} 项全过**", readme)
        self.assertIn(f"tests_ran == {n}", acc)
        self.assertIn(f"`{n}` / `{n}`", ev_md)

    def test_case1_and_case4_metrics_match_evidence(self):
        r1 = json.loads((ROOT / "evidence" / "case1-routes.json").read_text(encoding="utf-8"))
        r4 = json.loads((ROOT / "evidence" / "case4-routes.json").read_text(encoding="utf-8"))
        sc4 = json.loads((ROOT / "evidence" / "case4-sim-context.json").read_text(encoding="utf-8"))
        self.assertEqual(r1["stats"]["unrouted"], 0)
        self.assertEqual(r4["stats"]["unrouted"], 0)
        self.assertEqual(sc4["summary"]["hard_violations"], 0)
        self.assertTrue(sc4["summary"]["passed"])


if __name__ == "__main__":
    unittest.main()
