from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from duxing_pcb import drc_guard, gate, recipes, router, rules, topology


class TopologyRulesAndNamingTests(unittest.TestCase):
    def test_topology_catalog_has_12_unique_classes(self):
        cfg = rules.load_topology_rules()
        self.assertEqual(len(cfg["net_classes"]), 12)

    def test_net_classification_matches_all_12_classes(self):
        cases = [
            ("USB_DP", "diff_usb"), ("ETH_TX_P", "diff_hs"), ("SPI_CLK", "clock_xtal"),
            ("SW_BUCK", "power_sw"), ("QSPI_IO0", "high_speed"), ("ADC_VBAT", "analog_sense"),
            ("+5V", "power_main"), ("AVDD", "power_analog"), ("GND", "gnd_main"),
            ("PGND", "gnd_power"), ("AGND", "gnd_analog"), ("LED_STAT", "signal_std"),
        ]
        for net, expected in cases:
            self.assertEqual(rules.classify_net(net)["id"], expected, net)

    def test_diff_pair_naming_and_alias_detection(self):
        self.assertTrue(rules.check_diff_pair_naming("USB_DP", "USB_DM")["ok"])
        self.assertFalse(rules.check_diff_pair_naming("USB_DP", "USB_MINUS")["ok"])
        issues = rules.check_net_conventions([{"name": "UART_TX"}, {"name": "UARTTX"}], [{"p": "USB_DP", "n": "USB_BAD"}])
        rids = {i["rule"] for i in issues}
        self.assertIn("S-4.3", rids)
        self.assertIn("S-4.1", rids)

    def test_router_uses_12_class_topology_metadata(self):
        place = [{"refdes": "A", "x": 2, "y": 5, "w": 2, "h": 2}, {"refdes": "B", "x": 18, "y": 5, "w": 2, "h": 2}]
        res = router.route(30, 20, place, [{"name": "SW_BUCK", "nodes": ["A.1", "B.1"]}])
        self.assertEqual(res["unrouted"], [])
        self.assertEqual(res["segments"][0]["topology_class"], "power_sw")
        self.assertGreaterEqual(res["segments"][0]["width_mm"], 1.0)


class TopologyGeometryGateTests(unittest.TestCase):
    def test_p2_split_crossing_is_hard_violation(self):
        nl = {"nets": [{"name": "USB_DP", "net_class": "diff_usb"}]}
        rt = {"segments": [{"net": "USB_DP", "layer": 0, "points": [{"x": 5.0, "y": 10.0}, {"x": 25.0, "y": 10.0}]}]}
        pl = {"planes": [
            {"layer": 1, "net": "GND", "x": 0.0, "y": 0.0, "w": 14.0, "h": 20.0},
            {"layer": 1, "net": "AGND", "x": 16.0, "y": 0.0, "w": 14.0, "h": 20.0},
        ]}
        res = topology.evaluate_topology(nl, rt, pl, layers=4)
        self.assertFalse(res["passed"])
        self.assertTrue({"P2", "P3"}.issubset({v["rule"] for v in res["hard_violations"]}))

    def test_p3_reference_void_under_clock_is_hard_violation(self):
        nl = {"nets": [{"name": "SPI_CLK"}]}
        rt = {"segments": [{"net": "SPI_CLK", "layer": 0, "points": [{"x": 2.0, "y": 10.0}, {"x": 18.0, "y": 10.0}]}]}
        pl = {"planes": [{"layer": 1, "net": "GND", "x": 0.0, "y": 0.0, "w": 25.0, "h": 20.0,
                          "voids": [{"x": 8.0, "y": 8.0, "w": 4.0, "h": 4.0}]}]}
        res = topology.evaluate_topology(nl, rt, pl, layers=4)
        self.assertIn("P3", {v["rule"] for v in res["hard_violations"]})

    def test_p6_floating_copper_island_is_hard_violation(self):
        res = topology.evaluate_topology({"nets": []}, {"segments": []}, {"planes": [{"layer": 1, "net": "", "x": 0, "y": 0, "w": 3, "h": 3}]}, layers=2)
        self.assertIn("P6", {v["rule"] for v in res["hard_violations"]})

    def test_p8_narrow_plane_neck_for_high_current_is_hard_violation(self):
        res = topology.evaluate_topology({"nets": []}, {"segments": []}, {"planes": [{"layer": 1, "net": "+5V", "x": 0, "y": 0, "w": 10, "h": 10, "effective_width_mm": 0.4, "current_a": 2.0}]}, layers=4)
        self.assertIn("P8", {v["rule"] for v in res["hard_violations"]})

    def test_p9_unbridged_split_ground_is_hard_violation_and_bridged_passes(self):
        pl_bad = {"planes": [{"layer": 1, "net": "GND", "x": 0, "y": 0, "w": 10, "h": 10}, {"layer": 1, "net": "AGND", "x": 12, "y": 0, "w": 10, "h": 10}], "bridges": []}
        self.assertIn("P9", {v["rule"] for v in topology.evaluate_topology({"nets": []}, {"segments": []}, pl_bad, layers=4)["hard_violations"]})
        pl_ok = dict(pl_bad, bridges=[{"from": "GND", "to": "AGND", "x": 11, "y": 5}])
        self.assertNotIn("P9", {v["rule"] for v in topology.evaluate_topology({"nets": []}, {"segments": []}, pl_ok, layers=4)["hard_violations"]})

    def test_p10_power_sw_and_analog_loop_overlap_is_hard_violation(self):
        nl = {"nets": [{"name": "SW_BUCK"}, {"name": "ADC_TEMP"}]}
        rt = {"segments": [
            {"net": "SW_BUCK", "layer": 0, "points": [{"x": 5.0, "y": 5.0}, {"x": 15.0, "y": 15.0}]},
            {"net": "ADC_TEMP", "layer": 0, "points": [{"x": 8.0, "y": 8.0}, {"x": 18.0, "y": 18.0}]},
        ]}
        self.assertIn("P10", {v["rule"] for v in topology.evaluate_topology(nl, rt, {"planes": []}, layers=2)["hard_violations"]})


class DrcGuardGateAndRecipesTests(unittest.TestCase):
    def test_drc_guard_catches_rule_relaxation(self):
        base = {"min_track_width_mm": 0.15, "min_clearance_mm": 0.15, "min_via_drill_mm": 0.3, "min_via_annular_ring_mm": 0.15}
        lock = drc_guard.create_drc_lock(base)
        self.assertTrue(drc_guard.verify_drc_rules(lock, dict(base))["passed"])
        res = drc_guard.verify_drc_rules(lock, dict(base, min_clearance_mm=0.08))
        self.assertFalse(res["passed"])
        self.assertEqual(res["violations"][0]["rule"], "DRC-TAMPER")

    def test_gate_integrates_topology_and_drc_guard(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "brief.json").write_text(json.dumps({"size_mm": [40, 30], "layers": 4, "mounting_holes": [], "shape": "rect", "thickness_mm": 1.6, "connector_faces": ""}), encoding="utf-8")
            (proj / "netlist.json").write_text(json.dumps({"board": {"w": 40, "h": 30, "margin": 1}, "components": [], "nets": [{"name": "USB_DP", "nodes": []}]}), encoding="utf-8")
            (proj / "routes.json").write_text(json.dumps({"segments": [{"net": "USB_DP", "layer": 0, "points": [{"x": 2, "y": 5}, {"x": 20, "y": 5}]}]}), encoding="utf-8")
            (proj / "planes.json").write_text(json.dumps({"planes": [{"layer": 1, "net": "", "x": 0, "y": 0, "w": 5, "h": 5}]}), encoding="utf-8")
            base_drc = {"min_clearance_mm": 0.15}
            (proj / "drc-rules.lock.json").write_text(json.dumps(drc_guard.create_drc_lock(base_drc)), encoding="utf-8")
            (proj / "drc-rules.json").write_text(json.dumps({"min_clearance_mm": 0.08}), encoding="utf-8")
            rep = gate.run_gate(proj)
            rids = {v["rule"] for v in rep["hard_violations"]}
            self.assertIn("P6", rids)
            self.assertIn("DRC-TAMPER", rids)

    def test_10_step_recipes_export_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            written = recipes.export_all_recipes(td, project_name="TestBoard")
            self.assertEqual(len(written), 10)
            s9 = (Path(td) / "step09_drc_guard_and_check.js").read_text(encoding="utf-8")
            self.assertIn("pcb_Drc.getCurrentRuleConfiguration", s9)


if __name__ == "__main__":
    unittest.main()
