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

    def test_mil_conversion(self):
        self.assertEqual(mm_to_mil(1.0), 39)
        self.assertEqual(mm_to_mil(25.4), 1000)


if __name__ == "__main__":
    unittest.main()
