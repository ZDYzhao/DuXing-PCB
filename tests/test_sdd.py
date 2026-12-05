import json
import tempfile
import unittest

from duxing_pcb.package import create_project
from duxing_pcb.sdd import SPEC_DIR, write_spec


class SddTests(unittest.TestCase):
    def _project(self, d):
        p = create_project(d, "demo")
        (p / "plan.json").write_text(json.dumps({
            "requirement": "锂电供电的 555 呼吸灯板",
            "locked_constraints": [{"id": "C1", "text": "outline 35x25 mm", "source": "brief"}],
            "acceptance": [{"id": "A1", "text": "no unconnected nets", "gate": "drc.unconnected == 0"}],
            "open_questions": ["part selection not performed yet"],
        }), encoding="utf-8")
        (p / "bom.json").write_text(json.dumps([
            {"refdes": "U1", "part": "NE555", "qty": 1, "unit_cny": 1.2, "source_url": "https://x"},
            {"refdes": "D2", "part": "LED", "qty": 1, "unit_cny": 0.2, "dnp": True},
        ]), encoding="utf-8")
        return p

    def test_creates_three_spec_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            self.assertTrue((p / SPEC_DIR).is_dir())
            res = write_spec(p)
            self.assertEqual(sorted(res["written"]), ["design.md", "requirements.md", "tasks.md"])

    def test_requirements_contains_constraints_and_acceptance(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            write_spec(p)
            text = (p / SPEC_DIR / "requirements.md").read_text(encoding="utf-8")
            self.assertIn("C1", text)
            self.assertIn("A1", text)
            self.assertIn("555", text)

    def test_tasks_mark_dnp_and_acceptance(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            write_spec(p)
            tasks = (p / SPEC_DIR / "tasks.md").read_text(encoding="utf-8")
            self.assertIn("A1", tasks)
            self.assertIn("- [ ]", tasks)
            design = (p / SPEC_DIR / "design.md").read_text(encoding="utf-8")
            self.assertIn("不贴", design)

    def test_existing_spec_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            write_spec(p)
            f = p / SPEC_DIR / "requirements.md"
            f.write_text("HUMAN EDIT", encoding="utf-8")
            res = write_spec(p)
            self.assertEqual(f.read_text(encoding="utf-8"), "HUMAN EDIT")
            self.assertIn("requirements.md", res["skipped"])

    def test_force_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._project(d)
            write_spec(p)
            f = p / SPEC_DIR / "requirements.md"
            f.write_text("HUMAN EDIT", encoding="utf-8")
            write_spec(p, force=True)
            self.assertNotEqual(f.read_text(encoding="utf-8"), "HUMAN EDIT")


if __name__ == "__main__":
    unittest.main()
