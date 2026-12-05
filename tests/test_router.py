import unittest

from duxing_pcb.router import mm_to_mil, route, to_eda_js

PLACE = [
    {"refdes": "J1", "x": 1.0, "y": 1.0, "w": 6, "h": 6},
    {"refdes": "U1", "x": 20.0, "y": 1.0, "w": 6, "h": 6},
]
NETS = [{"name": "+5V", "nodes": ["J1.1", "U1.1"]}]


class RouterTests(unittest.TestCase):
    def test_routes_a_two_pin_net(self):
        res = route(30, 20, PLACE, NETS)
        self.assertEqual(res["unrouted"], [])
        self.assertGreaterEqual(len(res["segments"]), 1)

    def test_points_inside_board(self):
        res = route(30, 20, PLACE, NETS)
        for seg in res["segments"]:
            for p in seg["points"]:
                self.assertGreaterEqual(p["x"], 0)
                self.assertLessEqual(p["x"], 30)
                self.assertGreaterEqual(p["y"], 0)
                self.assertLessEqual(p["y"], 20)

    def test_deterministic(self):
        a = route(30, 20, PLACE, NETS)
        b = route(30, 20, PLACE, NETS)
        self.assertEqual(a["segments"], b["segments"])

    def test_reports_unrouted_when_blocked(self):
        blocks = [{"refdes": "B%d" % i, "x": 12.0, "y": float(i * 3), "w": 4, "h": 3}
                  for i in range(7)]
        res = route(30, 20, PLACE + blocks, NETS, layers=1)
        self.assertTrue(res["unrouted"], "wall must block the single-layer route")

    def test_eda_js_uses_easyeeda_primitive_api(self):
        res = route(30, 20, PLACE, NETS)
        js = to_eda_js(res)
        self.assertIn("eda.pcb_PrimitiveLine.create", js)
        self.assertIn("EPCB_LayerId.", js)
        self.assertIn("+5V", js)
        self.assertIn("return { created:", js)

    def test_second_net_keeps_clearance_from_first(self):
        place = [
            {"refdes": "A", "x": 2, "y": 5, "w": 2, "h": 2},
            {"refdes": "B", "x": 2, "y": 9, "w": 2, "h": 2},
            {"refdes": "C", "x": 20, "y": 5, "w": 2, "h": 2},
            {"refdes": "D", "x": 20, "y": 9, "w": 2, "h": 2},
        ]
        nets = [{"name": "N1", "nodes": ["A.1", "C.1"]},
                {"name": "N2", "nodes": ["B.1", "D.1"]}]
        res = route(30, 20, place, nets, width_mm=0.25, clearance_mm=0.3, grid_mm=0.5)
        self.assertEqual(res["unrouted"], [])
        cells = {}
        for seg in res["segments"]:
            for p in seg["points"]:
                key = (seg["layer"], round(p["x"], 2), round(p["y"], 2))
                cells.setdefault(key, set()).add(seg["net"])
        overlap = {k: v for k, v in cells.items() if len(v) > 1}
        self.assertEqual(overlap, {}, "two nets share a cell")

    def test_router_still_routes_when_space_is_tight(self):
        res = route(30, 20, PLACE, NETS, grid_mm=0.5)
        self.assertEqual(res["unrouted"], [])
    def test_route_uses_pad_positions_when_footprints_given(self):
        from duxing_pcb.footprint import Footprint, Pad
        fps = {
            "A": Footprint("A", "X", "0603", 1.6, 0.8, 2.0, 1.2,
                           [Pad("1", -0.8, 0, 0.8, 0.8), Pad("2", 0.8, 0, 0.8, 0.8)]),
            "B": Footprint("B", "Y", "0603", 1.6, 0.8, 2.0, 1.2,
                           [Pad("1", -0.8, 0, 0.8, 0.8), Pad("2", 0.8, 0, 0.8, 0.8)]),
        }
        place = [{"refdes": "A", "x": 2, "y": 5, "w": 2, "h": 1.2},
                 {"refdes": "B", "x": 20, "y": 5, "w": 2, "h": 1.2}]
        nets = [{"name": "N", "nodes": ["A.2", "B.1"]}]
        res = route(30, 20, place, nets, grid_mm=0.5, footprints=fps)
        self.assertEqual(res["unrouted"], [])
        segs = res["segments"]
        xs = [p["x"] for s in segs for p in s["points"]]
        # A.2 pad sits at x = 2+1+0.8 = 3.8 ; B.1 pad at 20+1-0.8 = 20.2
        self.assertLessEqual(min(xs), 4.01)
        self.assertGreaterEqual(max(xs), 19.99)

    def test_mil_conversion(self):
        self.assertEqual(mm_to_mil(1.0), 39)
        self.assertEqual(mm_to_mil(25.4), 1000)


if __name__ == "__main__":
    unittest.main()
