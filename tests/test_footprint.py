import json
import tempfile
import unittest
from pathlib import Path

from duxing_pcb.footprint import Footprint, Pad, FootprintError, load_footprint, load_project_footprints, save_footprint
from duxing_pcb.placement import place, parse_netlist

FP = {
    "refdes": "U1", "device": "NE555", "package": "SOIC-8",
    "body": {"w": 4.9, "h": 3.9}, "courtyard": {"w": 6.2, "h": 5.2},
    "pads": [
        {"number": "1", "x": -2.7, "y": 1.0, "w": 1.5, "h": 0.6},
        {"number": "2", "x": 2.7, "y": 1.0, "w": 1.5, "h": 0.6},
    ],
}


class FootprintTests(unittest.TestCase):
    def test_load_and_absolute_pads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "U1-SOIC8.json"
            p.write_text(json.dumps(FP), encoding="utf-8")
            fp = load_footprint(p)
            self.assertEqual(fp.package, "SOIC-8")
            pads = fp.absolute_pads(10.0, 20.0)
            self.assertAlmostEqual(pads[0]["x"], 7.3)
            self.assertAlmostEqual(pads[0]["y"], 21.0)

    def test_duplicate_pad_numbers_are_allowed(self):
        # USB-C connectors repeat shell pad numbers in real library data
        dup = dict(FP)
        dup["pads"] = [dict(FP["pads"][0]), dict(FP["pads"][0])]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "dup.json"
            p.write_text(json.dumps(dup), encoding="utf-8")
            fp = load_footprint(p)
            self.assertEqual(len(fp.pads), 2)

    def test_project_footprints_by_refdes(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "元器件的封装和模型"
            save_footprint(Footprint("U1", "NE555", "SOIC-8", 4.9, 3.9, 6.2, 5.2,
                                      [Pad("1", -2.7, 1.0, 1.5, 0.6), Pad("2", 2.7, 1.0, 1.5, 0.6)]), sub)
            fps = load_project_footprints(d)
            self.assertIn("U1", fps)


class PlacementWithFootprintTests(unittest.TestCase):
    def test_courtyard_overrides_netlist_size(self):
        net = {"board": {"w": 40, "h": 30, "margin": 1.0},
               "components": [{"refdes": "U1", "w": 1, "h": 1, "group": "mcu"},
                              {"refdes": "R1", "w": 1, "h": 1, "group": "other"}],
               "nets": [{"name": "N", "nodes": ["U1.1", "R1.1"]}]}
        fps = {"U1": Footprint("U1", "NE555", "SOIC-8", 4.9, 3.9, 6.2, 5.2,
                               [Pad("1", -2.7, 1.0, 1.5, 0.6), Pad("2", 2.7, 1.0, 1.5, 0.6)])}
        board, parts, nets = parse_netlist(net)
        res = place(board, parts, nets, footprints=fps)
        u1 = [p for p in res["placements"] if p["refdes"] == "U1"][0]
        self.assertAlmostEqual(u1["w"], 6.2)
        self.assertAlmostEqual(u1["h"], 5.2)


if __name__ == "__main__":
    unittest.main()
