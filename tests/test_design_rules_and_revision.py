from __future__ import annotations

import json
import unittest
from pathlib import Path

from duxing_pcb import design_rules, revision

ROOT = Path(__file__).resolve().parents[1]


class DesignRulesTests(unittest.TestCase):
    def test_remaining_8_rules_catch_violations_and_risks(self):
        meta = {
            "thermal_parts": [{"refdes": "U2", "power_w": 1.0, "copper_area_mm2": 40.0}],
            "layer_names": ["Top", "Layer2", "Bottom"],
            "silkscreen": [{"refdes": "D1", "has_designator": True, "clearance_to_pad_mm": 0.05, "polarized": True, "has_polarity_mark": False}],
            "teardrops": {"enabled": True, "drc_rerun_after": False},
            "pad_connections": [{"refdes": "U2", "high_current": True, "style": "thermal_relief", "spokes": 2}],
            "copper_pours": [{"net": "GND", "layer": 1, "fill": "hatched", "is_high_speed_ref": True, "current_a": 2.0, "width_mm": 1.0, "hatch_fill_ratio": 0.4}],
            "power_plane_pullback": {"dielectric_h_mm": 0.2, "pullback_mm": 1.0},
        }
        pl = {"placements": [
            {"refdes": "U2", "x": 10, "y": 10, "w": 3, "h": 3},
            {"refdes": "Y1", "x": 12, "y": 11, "w": 2, "h": 2},
        ]}
        nl = {"components": [
            {"refdes": "U2", "power_w": 0.5, "group": "power"},
            {"refdes": "Y1", "value": "8MHz XTAL", "group": "other"},
        ]}
        res = design_rules.evaluate_design_rules(meta, placement=pl, netlist=nl)
        hard_ids = {v["rule"] for v in res["hard_violations"]}
        risk_ids = {r["rule"] for r in res["risks"]}
        self.assertTrue({"R2", "D2", "D4"}.issubset(hard_ids))
        self.assertTrue({"T2", "T3", "R1", "D3", "D5"}.issubset(risk_ids))

    def test_case2_revision_benchmark_passes_and_preserves_human_edits(self):
        c2 = ROOT / "cases" / "case2-revision"
        base_plan = json.loads((c2 / "base-plan.json").read_text(encoding="utf-8"))
        rev_brief = json.loads((c2 / "revised-brief.json").read_text(encoding="utf-8"))
        bad_brief = json.loads((c2 / "conflict-brief.json").read_text(encoding="utf-8"))
        self.assertTrue(revision.check_locked_constraints(base_plan, rev_brief)["passed"])
        self.assertFalse(revision.check_locked_constraints(base_plan, bad_brief)["passed"])

        m = revision.three_way_merge_records(
            json.loads((c2 / "base-bom.json").read_text(encoding="utf-8")),
            json.loads((c2 / "human-bom.json").read_text(encoding="utf-8")),
            json.loads((c2 / "agent-bom.json").read_text(encoding="utf-8")),
        )
        by_ref = {r["refdes"]: r for r in m["merged"]}
        self.assertEqual(by_ref["R1"]["part"], "12k 0603")
        self.assertIn("D2", by_ref)
        self.assertTrue(m["has_conflicts"])


if __name__ == "__main__":
    unittest.main()
