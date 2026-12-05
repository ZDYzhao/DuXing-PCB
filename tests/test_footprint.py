import json
import tempfile
import unittest
from pathlib import Path

from duxing_pcb.footprint import Footprint, Pad, load_footprint, load_project_footprints, save_footprint
from duxing_pcb.placement import place, parse_netlist

FP = {
    "refdes": "U1", "device": "NE555", "package": "SOP-8",
    "bbox": {"minX": -2.54, "minY": -3.81, "w": 5.08, "h": 7.62},
    "body": {"minX": -2.03, "minY": -3.05, "w": 4.06, "h": 6.1},
    "pads": [{"number": "1", "x": -1.9, "y": -2.77, "w": 0.56, "h": 2.03},
             {"number": "2", "x": 1.9, "y": -2.77, "w": 0.56, "h": 2.03}],
}


class FootprintTests(unittest.TestCase):
    def _write(self, d, payload):
        p = Path(d) / "U1.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        return p

    def test_load_exact_bbox_and_pads(self):
        with tempfile.TemporaryDirectory() as d:
            fp = load_footprint(self._write(d, FP))
            self.assertAlmostEqual(fp.bbox_w, 5.08)
            self.assertAlmostEqual(fp.courtyard_h, 7.62)
            self.assertEqual(len(fp.pads), 2)

    def test_absolute_pads_use_bbox_offset(self):
        with tempfile.TemporaryDirectory() as d:
            fp = load_footprint(self._write(d, FP))
            pads = fp.absolute_pads(10.0, 20.0)
            self.assertAlmostEqual(pads[0]["x"], 10.0 + (-1.9 - (-2.54)))
            self.assertAlmostEqual(pads[0]["y"], 20.0 + (-2.77 - (-3.81)))

    def test_project_footprints_by_refdes(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "元器件的封装和模型"
            save_footprint(Footprint("U1", "NE555", "SOP-8", -2.54, -3.81, 5.08, 7.62, 0, 0, 0, 0,
                                      [Pad("1", -1.9, -2.77, 0.56, 2.03)]), sub)
            self.assertIn("U1", load_project_footprints(d))


class PlacementWithFootprintTests(unittest.TestCase):
    def test_courtyard_overrides_netlist_size(self):
        net = {"board": {"w": 40, "h": 30, "margin": 1.0},
               "components": [{"refdes": "U1", "w": 1, "h": 1, "group": "mcu"}],
               "nets": []}
        fps = {"U1": Footprint("U1", "NE555", "SOP-8", -2.54, -3.81, 5.08, 7.62, 0, 0, 0, 0,
                               [Pad("1", -1.9, -2.77, 0.56, 2.03)])}
        board, parts, nets = parse_netlist(net)
        res = place(board, parts, nets, footprints=fps)
        u1 = res["placements"][0]
        self.assertAlmostEqual(u1["w"], 5.08)
        self.assertAlmostEqual(u1["h"], 7.62)


if __name__ == "__main__":
    unittest.main()