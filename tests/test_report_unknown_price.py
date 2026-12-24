from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from duxing_pcb import bom, report


class ReportUnknownPriceTests(unittest.TestCase):
    def test_explain_handles_unknown_unit_price_without_crashing(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "brief.json").write_text(json.dumps({"size_mm": [30, 20], "layers": 2}), encoding="utf-8")
            (proj / "plan.json").write_text(json.dumps({"requirement": "unknown price test", "locked_constraints": []}), encoding="utf-8")
            (proj / "bom.json").write_text(json.dumps([
                {"refdes": "U1", "part": "NE555DR", "qty": 1, "unit_cny": "unknown", "source_url": "https://www.ti.com/product/NE555"},
                {"refdes": "D1", "part": "LED", "qty": 1, "unit_cny": "unknown", "dnp": True},
            ]), encoding="utf-8")
            (proj / "traces.json").write_text("[]", encoding="utf-8")
            out = report.write_explanation(proj)
            self.assertIn("unknown", out.read_text(encoding="utf-8"))
            data = report.build_explanation(proj)
            self.assertEqual(data["unknown_price"], ["U1"])
            self.assertEqual(data["cost"], 0.0)

    def test_explain_still_rejects_corrupt_price_string(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "bom.json").write_text(json.dumps([{"refdes": "U1", "part": "BAD", "qty": 1, "unit_cny": "not_a_number"}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                report.build_explanation(proj)

    def test_bom_url_reachability_probe_catches_dead_links(self):
        rows = [{"refdes": "U1", "part": "NE555", "qty": 1, "unit_cny": "unknown", "source_url": "https://www.ti.com/product/NE555"}]
        ok_res = bom.validate_bom(rows, check_url_reachable=True, probe_fn=lambda u: (True, "HTTP 200"))
        self.assertTrue(ok_res["passed"])
        bad_res = bom.validate_bom(rows, check_url_reachable=True, probe_fn=lambda u: (False, "HTTP 404"))
        self.assertFalse(bad_res["passed"])
        self.assertEqual(bad_res["violations"][0]["rule"], "A5-HTTP")


if __name__ == "__main__":
    unittest.main()
