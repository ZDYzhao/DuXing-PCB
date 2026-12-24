import unittest

from duxing_pcb.schematic import check, layout

NET = {
    "components": [
        {"refdes": "J1", "group": "connector"},
        {"refdes": "U2", "group": "power"},
        {"refdes": "L1", "group": "power"},
        {"refdes": "U1", "group": "mcu"},
        {"refdes": "R1", "group": "other"},
        {"refdes": "C1", "group": "other"},
    ],
    "nets": [],
}
MODULES = {"J1": "接口", "U2": "电源", "L1": "电源", "U1": "定时器", "R1": "定时器", "C1": "定时器"}


class SchematicLayoutTests(unittest.TestCase):
    def setUp(self):
        self.res = layout(NET, MODULES)

    def test_every_part_placed_once(self):
        refs = sorted(c["refdes"] for c in self.res["components"])
        self.assertEqual(refs, ["C1", "J1", "L1", "R1", "U1", "U2"])

    def test_zones_have_titles_and_do_not_overlap(self):
        zones = self.res["zones"]
        self.assertEqual(sorted(z["name"] for z in zones), ["定时器", "接口", "电源"])
        self.assertTrue(all(z["title"] for z in zones))

    def test_readability_gate_passes(self):
        errors = [v for v in check(self.res) if v.get("severity") == "error"]
        self.assertEqual(errors, [])

    def test_parts_stay_inside_their_zone(self):
        zmap = {z["name"]: z for z in self.res["zones"]}
        for c in self.res["components"]:
            z = zmap[c["module"]]
            self.assertGreaterEqual(c["x"], z["x"])
            self.assertLessEqual(c["x"] + c["w"], z["x"] + z["w"])
            self.assertLessEqual(c["y"] + c["h"], z["y"] + z["h"])

    def test_gate_detects_overlap(self):
        bad = {"zones": [{"name": "A", "x": 0, "y": 0, "w": 10, "h": 10, "title": "A"}],
               "components": [{"refdes": "U1", "module": "A", "x": 1, "y": 1, "w": 5, "h": 5},
                              {"refdes": "U2", "module": "A", "x": 3, "y": 3, "w": 5, "h": 5}]}
        rules = [v["rule"] for v in check(bad)]
        self.assertIn("S-1.3", rules)


if __name__ == "__main__":
    unittest.main()
