import unittest

from duxing_pcb.spec import BriefError, build_brief, diff_brief

GOOD = {
    "size_mm": "35x25",
    "layers": 2,
    "mounting_holes": "4x3.2",
    "shape": "rect",
    "thickness_mm": 1.6,
    "connector_faces": "usb-c=left",
}


class BriefTests(unittest.TestCase):
    def test_missing_layers_is_rejected_with_fix(self):
        answers = dict(GOOD)
        answers.pop("layers")
        with self.assertRaises(BriefError) as ctx:
            build_brief(answers)
        self.assertEqual(ctx.exception.field_name, "layers")
        self.assertIn("fix", str(ctx.exception))

    def test_normalises_size_and_holes(self):
        brief = build_brief(GOOD)
        self.assertEqual(brief["size_mm"], [35.0, 25.0])
        self.assertEqual(brief["mounting_holes"], [{"count": 4, "diameter_mm": 3.2}])
        self.assertEqual(brief["layers"], 2)

    def test_odd_layer_count_is_rejected(self):
        answers = dict(GOOD, layers=3)
        with self.assertRaises(BriefError) as ctx:
            build_brief(answers)
        self.assertIn("2, 4 or 6", ctx.exception.fix)

    def test_diff_brief_reports_changes(self):
        before = build_brief(GOOD)
        after = build_brief(dict(GOOD, layers=4))
        self.assertTrue(any("layers" in line for line in diff_brief(before, after)))


if __name__ == "__main__":
    unittest.main()
