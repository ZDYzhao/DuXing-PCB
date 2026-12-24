from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from duxing_pcb import sch_build


class SchBuildM1FixTests(unittest.TestCase):
    def test_hydrate_fills_xy_from_layout_and_device_from_bom(self):
        nl = {
            "board": {"w": 42, "h": 30, "margin": 1.5},
            "components": [
                {"refdes": "U1", "value": "NE555", "w": 6, "h": 5, "group": "mcu", "module": "定时器"},
                {"refdes": "R1", "value": "10k", "w": 2, "h": 1.2, "group": "other", "module": "定时器"},
            ],
            "nets": [{"name": "TIMER_RC", "nodes": ["U1.6", "R1.1"]}],
        }
        bom = [
            {"refdes": "U1", "part": "NE555DR"},
            {"refdes": "R1", "part": "10k 0603 1%"},
        ]
        lay = {"components": [{"refdes": "U1", "x": 10, "y": 5}, {"refdes": "R1", "x": 20, "y": 5}]}
        comps, nets = sch_build.hydrate_sch_components(nl, bom=bom, sch_layout=lay)
        self.assertEqual(len(comps), 2)
        self.assertEqual(comps[0]["device"], "NE555DR")
        self.assertIn("NE555", comps[0]["device_candidates"])
        self.assertEqual(comps[0]["x"], 10 * sch_build.UNIT_PER_GU + sch_build.ORIGIN)
        self.assertEqual(comps[0]["expected_pins"], ["6"])
        self.assertEqual(comps[1]["device"], "10k 0603 1%")

    def test_hydrate_auto_computes_layout_when_missing_and_rejects_empty_device(self):
        nl_ok = {
            "board": {"w": 30, "h": 20, "margin": 1},
            "components": [{"refdes": "R1", "value": "10k", "w": 2, "h": 1, "module": "主控"}],
            "nets": [],
        }
        comps, _ = sch_build.hydrate_sch_components(nl_ok)
        self.assertIsInstance(comps[0]["x"], int)
        self.assertEqual(comps[0]["device"], "10k")

        nl_bad = {"board": {"w": 30, "h": 20}, "components": [{"refdes": "X1"}], "nets": []}
        with self.assertRaises(ValueError):
            sch_build.hydrate_sch_components(nl_bad)

    def test_build_script_rejects_undefined_device_and_supports_same_session_create(self):
        with self.assertRaises(ValueError):
            sch_build.build_script("p1", "SCH1", "P1", [{"refdes": "U1", "x": 2000, "y": 2000}], [])

        js = sch_build.build_script(
            None,
            "Schematic1",
            "Page1",
            [{"refdes": "U1", "device": "NE555DR", "x": 2100, "y": 2100, "expected_pins": ["8"]}],
            [{"name": "+5V", "nodes": ["U1.8"]}],
            create_project_name="DUXING-M1-001",
        )
        self.assertIn("createProject(createProjectName)", js)
        self.assertIn("pinDiagnostics", js)
        self.assertIn("resolvedDevices", js)
        self.assertIn("pcbPadsSample", js)
        self.assertIn("pwrFlag:", js)

    def test_build_reuses_caller_session_without_closing_and_closes_own_session(self):
        comps = [{"refdes": "U1", "device": "NE555DR", "x": 2000, "y": 2000}]
        with mock.patch.object(sch_build.eda, "open_project", return_value="sid-own") as m_open,              mock.patch.object(sch_build.eda, "invoke", return_value={"placed": ["U1"], "projectId": "u1"}) as m_inv,              mock.patch.object(sch_build.eda, "close") as m_close,              mock.patch.object(sch_build.builder, "_save_registry") as m_reg:
            # Caller-supplied session: must NOT open or close
            sch_build.build("u1", "SCH1", "P1", comps, [], session="sid-caller")
            m_open.assert_not_called()
            m_close.assert_not_called()
            m_inv.assert_called_once()

            # Self-created session with create_project_name: must open, register, and close
            sch_build.build(None, "SCH1", "P1", comps, [], create_project_name="DUXING-M1")
            m_open.assert_called_once()
            m_close.assert_called_once_with("sid-own")
            m_reg.assert_called_once()


if __name__ == "__main__":
    unittest.main()
