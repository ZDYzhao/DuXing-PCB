import json
import tempfile
import unittest
from pathlib import Path

from duxing_pcb.package import (DATASHEETS, EXPLAIN, FOOTPRINTS, LCEDA, SIMULATION,
                                create_project, package_status)
from duxing_pcb.report import write_explanation


class PackageTests(unittest.TestCase):
    def test_creates_all_five_subfolders(self):
        with tempfile.TemporaryDirectory() as d:
            p = create_project(d, "demo")
            for sub in (DATASHEETS, FOOTPRINTS, EXPLAIN, SIMULATION, LCEDA):
                self.assertTrue((p / sub).is_dir(), sub)

    def test_rejects_duplicate_project(self):
        with tempfile.TemporaryDirectory() as d:
            p = create_project(d, "demo")
            (p / "x.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(Exception):
                create_project(d, "demo")

    def test_status_counts_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = create_project(d, "demo")
            (p / DATASHEETS / "U1-esp32.pdf").write_text("x", encoding="utf-8")
            self.assertEqual(package_status(p)[DATASHEETS]["files"], 1)


class ReportTests(unittest.TestCase):
    def _project(self, d):
        p = create_project(d, "demo")
        (p / "bom.json").write_text(json.dumps([
            {"refdes": "U1", "part": "ESP32-C3", "qty": 1, "unit_cny": 8.5, "source_url": "https://item.szlcsc.com/x"},
            {"refdes": "C1", "part": "10uF", "qty": 2, "unit_cny": 0.3, "source_url": ""}
        ]), encoding="utf-8")
        (p / "traces.json").write_text(json.dumps([
            {"net": "+5V", "current_a": 2, "width_mm": 1.0, "length_mm": 20, "copper_oz": 1, "voltage": 5}
        ]), encoding="utf-8")
        return p

    def test_report_contains_cost_and_formula(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            out = write_explanation(p)
            text = out.read_text(encoding="utf-8")
            self.assertIn("合计：9.10 元", text)
            self.assertIn("I = 0.048", text)
            self.assertIn("+5V", text)
            self.assertTrue((p / EXPLAIN / "计算明细.csv").exists())

    def test_dnp_excluded_from_cost_and_listed(self):
        with tempfile.TemporaryDirectory() as d:
            p = create_project(d, "demo")
            (p / "bom.json").write_text(json.dumps([
                {"refdes": "U1", "part": "ESP32", "qty": 1, "unit_cny": 10, "source_url": "https://x"},
                {"refdes": "D1", "part": "LED", "qty": 1, "unit_cny": 5, "dnp": True, "source_url": ""},
            ]), encoding="utf-8")
            text = write_explanation(p).read_text(encoding="utf-8")
            self.assertIn("合计：10.00 元", text)
            self.assertIn("不贴件", text)
            self.assertIn("D1", text.split("不贴件")[-1])
            self.assertNotIn("D1,", text.split("不能当作可采购")[-1])

    def test_missing_link_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            text = write_explanation(p).read_text(encoding="utf-8")
            self.assertIn("不能当作可采购", text)
            self.assertIn("C1", text)


if __name__ == "__main__":
    unittest.main()
