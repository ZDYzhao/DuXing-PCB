from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from duxing_pcb import pcb_route


class PcbRouteM2Tests(unittest.TestCase):
    def test_partition_nets_follows_12_class_topology_priority(self):
        nets = ["+5V", "GND", "USB_DP", "USB_DM", "SPI_CLK", "LED_DRV", "LED_K", "TIMER_OUT"]
        part = pcb_route.partition_nets_by_topology(nets, critical_max_priority=2)
        crit_names = [c["net"] for c in part["critical"]]
        non_crit = [c["net"] for c in part["non_critical"]]
        self.assertEqual(crit_names[:3], ["SPI_CLK", "USB_DM", "USB_DP"])
        self.assertIn("+5V", crit_names)
        self.assertIn("GND", crit_names)
        self.assertEqual(non_crit, ["LED_DRV", "LED_K", "TIMER_OUT"])

    def test_scripts_never_call_auto_layout_and_pass_required_autoroute_params(self):
        js1 = pcb_route.build_inspect_pcb_script("proj-1")
        js2 = pcb_route.build_execute_route_and_drc_script(
            tracks=[{"net": "+5V", "layer": 1, "x1_mil": 100, "y1_mil": 100, "x2_mil": 200, "y2_mil": 100, "width_mil": 24}],
            vias=[],
            auto_route_nets=["LED_DRV", "LED_K"],
            ignore_nets=["+5V", "GND"],
            layers=[1, 2],
        )
        self.assertNotIn("autoLayout", js1)
        self.assertNotIn("autoLayout", js2)
        self.assertIn("cornerStyle: 0", js2)
        self.assertIn("optimization: 1", js2)
        self.assertIn("pcb_Drc.check(true, false, true)", js2)
        self.assertIn("getCurrentRuleConfiguration()", js1)
        self.assertIn("getCurrentRuleConfiguration()", js2)

    def test_critical_route_planner_produces_real_mil_tracks(self):
        pads = [
            {"padNumber": "1", "net": "+5V", "layer": 1, "x_mil": 100.0, "y_mil": 100.0, "w_mil": 20.0, "h_mil": 20.0},
            {"padNumber": "2", "net": "+5V", "layer": 1, "x_mil": 500.0, "y_mil": 100.0, "w_mil": 20.0, "h_mil": 20.0},
            {"padNumber": "3", "net": "GND", "layer": 1, "x_mil": 100.0, "y_mil": 300.0, "w_mil": 20.0, "h_mil": 20.0},
            {"padNumber": "4", "net": "GND", "layer": 1, "x_mil": 500.0, "y_mil": 300.0, "w_mil": 20.0, "h_mil": 20.0},
        ]
        part = pcb_route.partition_nets_by_topology(["+5V", "GND"])
        plan = pcb_route.plan_critical_routes_from_pcb_pads(pads, part["critical"], layers=2, grid_mm=0.5)
        self.assertEqual(plan["fallback_nets"], [])
        self.assertEqual(sorted(plan["routed_nets"]), ["+5V", "GND"])
        self.assertGreater(len(plan["tracks"]), 0)
        self.assertTrue(all(t["width_mil"] >= 20 for t in plan["tracks"]))

    def test_summarize_drc_tree_separates_same_footprint_defect_from_design_violations(self):
        detail = [
            {
                "name": "Clearance Error in the same footprint",
                "count": 1,
                "list": [{"name": "SMD Pad to TH Pad", "count": 1, "list": [{"globalIndex": "err24", "objs": ["a", "b"]}]}],
            },
            {
                "name": "Connection Error",
                "count": 2,
                "list": [{"name": "GND", "count": 2, "list": [{"globalIndex": "err25"}, {"globalIndex": "err26"}]}],
            },
        ]
        s = pcb_route.summarize_drc_tree(detail)
        self.assertEqual(s["total_violations"], 3)
        self.assertEqual(s["same_footprint_library_defects"], 1)
        self.assertEqual(s["connection_errors"], 2)
        self.assertEqual(s["design_violations"], 2)

    def test_route_project_pcb_catches_drc_rule_tampering_and_writes_reports(self):
        inspect_ret = {
            "projectId": "p1",
            "pcbUuid": "pcb1",
            "enabledLayers": [1, 2],
            "pads": [
                {"padNumber": "1", "net": "+5V", "layer": 1, "x_mil": 100.0, "y_mil": 100.0, "w_mil": 20.0, "h_mil": 20.0},
                {"padNumber": "2", "net": "+5V", "layer": 1, "x_mil": 400.0, "y_mil": 100.0, "w_mil": 20.0, "h_mil": 20.0},
                {"padNumber": "3", "net": "LED_DRV", "layer": 1, "x_mil": 100.0, "y_mil": 300.0, "w_mil": 20.0, "h_mil": 20.0},
                {"padNumber": "4", "net": "LED_DRV", "layer": 1, "x_mil": 400.0, "y_mil": 300.0, "w_mil": 20.0, "h_mil": 20.0},
            ],
            "nets": ["+5V", "LED_DRV"],
            "drcRulesBefore": {"min_clearance_mm": 0.15, "min_track_width_mm": 0.15},
            "errors": [],
        }
        exec_ok = {
            "criticalTracksWritten": 2,
            "criticalViasWritten": 0,
            "autoRouteResult": {"success": True, "successNetsCount": 1, "totalNetsCount": 1},
            "drcRulesAfter": {"min_clearance_mm": 0.15, "min_track_width_mm": 0.15},
            "drcPassed": True,
            "drcDetail": [],
            "saved": True,
            "errors": [],
        }
        exec_tampered = dict(exec_ok, drcRulesAfter={"min_clearance_mm": 0.08, "min_track_width_mm": 0.15})

        with tempfile.TemporaryDirectory() as td:
            drc_out = Path(td) / "m2-drc-report.json"
            lock_out = Path(td) / "m2-drc-rules.lock.json"
            with mock.patch.object(pcb_route.eda, "open_project", return_value="sid1"),                  mock.patch.object(pcb_route.eda, "close"),                  mock.patch.object(pcb_route.eda, "invoke", side_effect=[inspect_ret, exec_ok]):
                rep = pcb_route.route_project_pcb(project_path="fake.eprj3", drc_out=drc_out, drc_lock_out=lock_out)
            self.assertTrue(rep["ok"])
            self.assertTrue(rep["drcGuard"]["passed"])
            self.assertEqual(rep["drcSummary"]["total_violations"], 0)
            self.assertTrue(drc_out.exists() and lock_out.exists())

            with mock.patch.object(pcb_route.eda, "open_project", return_value="sid2"),                  mock.patch.object(pcb_route.eda, "close"),                  mock.patch.object(pcb_route.eda, "invoke", side_effect=[inspect_ret, exec_tampered]):
                rep_bad = pcb_route.route_project_pcb(project_path="fake.eprj3")
            self.assertFalse(rep_bad["ok"])
            self.assertFalse(rep_bad["drcGuard"]["passed"])
            self.assertEqual(rep_bad["drcGuard"]["violations"][0]["rule"], "DRC-TAMPER")


if __name__ == "__main__":
    unittest.main()
