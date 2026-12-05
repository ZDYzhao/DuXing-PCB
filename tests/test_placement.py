import unittest

from duxing_pcb.placement import Board, Part, parse_netlist, place

NETLIST = {
    "board": {"w": 35, "h": 25, "margin": 1.0},
    "components": [
        {"refdes": "J1", "w": 8, "h": 6, "group": "connector"},
        {"refdes": "U2", "w": 5, "h": 4, "group": "power"},
        {"refdes": "U1", "w": 6, "h": 6, "group": "mcu"},
        {"refdes": "C1", "w": 2, "h": 1, "group": "other"},
        {"refdes": "C2", "w": 2, "h": 1, "group": "other"},
        {"refdes": "R1", "w": 1.5, "h": 1, "group": "other"},
    ],
    "nets": [
        {"name": "+5V", "nodes": ["J1.1", "U2.1", "C1.1"]},
        {"name": "+3V3", "nodes": ["U2.3", "U1.8", "C2.1"]},
        {"name": "SIG", "nodes": ["U1.2", "R1.1", "J1.2"]},
    ],
}


def overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or
                a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


class PlacementTests(unittest.TestCase):
    def setUp(self):
        board, parts, nets = parse_netlist(NETLIST)
        self.board, self.parts, self.nets = board, parts, nets
        self.res = place(board, parts, nets)

    def test_all_parts_placed(self):
        self.assertEqual(self.res["stats"]["requested"], 6)
        self.assertEqual(self.res["stats"]["placed"], 6)
        self.assertEqual(self.res["violations"], [])

    def test_inside_board(self):
        b = self.res["board"]
        for p in self.res["placements"]:
            self.assertGreaterEqual(p["x"], b["margin"] - 1e-9, p["refdes"])
            self.assertGreaterEqual(p["y"], b["margin"] - 1e-9, p["refdes"])
            self.assertLessEqual(p["x"] + p["w"], b["w"] - b["margin"] + 1e-9, p["refdes"])
            self.assertLessEqual(p["y"] + p["h"], b["h"] - b["margin"] + 1e-9, p["refdes"])

    def test_no_overlap(self):
        ps = self.res["placements"]
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                self.assertFalse(overlaps(ps[i], ps[j]), "%s vs %s" % (ps[i]["refdes"], ps[j]["refdes"]))

    def test_deterministic(self):
        b2, p2, n2 = parse_netlist(NETLIST)
        again = place(b2, p2, n2)
        self.assertEqual(self.res["placements"], again["placements"])

    def test_connector_placed_first(self):
        self.assertEqual(self.res["placements"][0]["group"], "connector")

    def test_anneal_is_legal_and_deterministic(self):
        b1, p1, n1 = parse_netlist(NETLIST)
        r1 = place(b1, p1, n1, solver="anneal", seed=7, iters=800)
        b2, p2, n2 = parse_netlist(NETLIST)
        r2 = place(b2, p2, n2, solver="anneal", seed=7, iters=800)
        self.assertEqual(r1["placements"], r2["placements"])
        self.assertEqual(r1["violations"], [])
        ps = r1["placements"]
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                self.assertFalse(overlaps(ps[i], ps[j]))

    def test_anneal_not_worse_than_greedy(self):
        b, p, n = parse_netlist(NETLIST)
        greedy = place(b, p, n, solver="greedy")
        b2, p2, n2 = parse_netlist(NETLIST)
        anneal = place(b2, p2, n2, solver="anneal", seed=3, iters=3000)
        self.assertLessEqual(anneal["stats"]["total_hpwl"], greedy["stats"]["total_hpwl"] * 1.02)

    def test_too_small_board_reports_violation(self):
        small = {"board": {"w": 8, "h": 8, "margin": 1.0},
                 "components": [{"refdes": "U1", "w": 7, "h": 7, "group": "mcu"},
                                {"refdes": "U2", "w": 7, "h": 7, "group": "power"}],
                 "nets": []}
        board, parts, nets = parse_netlist(small)
        res = place(board, parts, nets)
        self.assertTrue(res["violations"])
        self.assertEqual(res["violations"][0]["kind"], "no_free_space")


if __name__ == "__main__":
    unittest.main()
