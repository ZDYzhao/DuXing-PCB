import unittest

from duxing_pcb.plan import build_plan
from duxing_pcb.spec import build_brief

BRIEF = build_brief({
    "size_mm": "35x25",
    "layers": 2,
    "mounting_holes": "4x3.2",
    "shape": "rect",
    "thickness_mm": 1.6,
    "connector_faces": "usb-c=left",
})


class PlanTests(unittest.TestCase):
    def test_locks_every_physical_constraint(self):
        plan = build_plan("a 555 breathing LED board powered by a Li-ion cell", BRIEF)
        texts = " ".join(c["text"] for c in plan["locked_constraints"])
        self.assertIn("35.0x25.0", texts)
        self.assertIn("2 layers", texts)
        self.assertIn("4x hole 3.2", texts)

    def test_budget_adds_acceptance_gate(self):
        plan = build_plan("anything", BRIEF, budget_cny=30)
        ids = [a["id"] for a in plan["acceptance"]]
        self.assertIn("A6", ids)

    def test_empty_requirement_is_rejected(self):
        with self.assertRaises(ValueError):
            build_plan("   ", BRIEF)

    def test_plan_is_json_serialisable(self):
        import json
        plan = build_plan("a board", BRIEF)
        json.dumps(plan, ensure_ascii=False)
        self.assertIn("planner", plan)


if __name__ == "__main__":
    unittest.main()
