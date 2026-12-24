import json
import re
import tempfile
import unittest
from pathlib import Path

from duxing_pcb import skill_index

ROOT = Path(__file__).resolve().parents[1]


class SkillCoverageTests(unittest.TestCase):
    def test_every_file_in_repo_is_mapped_and_documented_in_skill(self):
        rep = skill_index.audit_coverage(ROOT)
        self.assertEqual(rep["unmapped_files"], [], f"orphan files not in ASSET_REGISTRY: {rep['unmapped_files']}")
        self.assertEqual(rep["registry_missing_in_skill_docs"], [],
                         f"registry entries missing from SKILL.md/ASSET_MAP.md: {rep['registry_missing_in_skill_docs']}")
        self.assertTrue(rep["passed"])

    def test_adversarial_orphan_file_triggers_failure(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            (tmp / "skills" / "duxing-pcb").mkdir(parents=True)
            (tmp / "skills" / "duxing-pcb" / "SKILL.md").write_text((ROOT / "skills/duxing-pcb/SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
            (tmp / "skills" / "duxing-pcb" / "ASSET_MAP.md").write_text((ROOT / "skills/duxing-pcb/ASSET_MAP.md").read_text(encoding="utf-8"), encoding="utf-8")
            (tmp / "rogue_untracked_script.py").write_text("print('orphan')", encoding="utf-8")
            rep = skill_index.audit_coverage(tmp)
            self.assertFalse(rep["passed"])
            self.assertIn("rogue_untracked_script.py", rep["unmapped_files"])

    def test_task_routing_uses_fixed_filenames_and_excludes_archives(self):
        ds = skill_index.resolve_for_task("datasheet")
        paths = {a["path"] for a in ds["assets"]}
        self.assertIn("duxing_pcb/duxing_datasheet_pipeline.py", paths)
        self.assertIn("duxing_pcb/datasheet.py", paths)
        self.assertIn("duxing_datasheet_pipeline.py", paths)
        self.assertNotIn("archive/*", paths)
        self.assertNotIn("duxing_datasheet_pipeline_v*.py", paths)

        leg = skill_index.resolve_for_task("legacy")
        leg_paths = {a["path"] for a in leg["assets"]}
        self.assertIn("archive/*", leg_paths)
        self.assertIn("duxing_datasheet_pipeline_v*.py", leg_paths)

    def test_archive_wildcard_maps_historical_files_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            (tmp / "skills" / "duxing-pcb").mkdir(parents=True)
            (tmp / "skills" / "duxing-pcb" / "SKILL.md").write_text((ROOT / "skills/duxing-pcb/SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
            (tmp / "skills" / "duxing-pcb" / "ASSET_MAP.md").write_text((ROOT / "skills/duxing-pcb/ASSET_MAP.md").read_text(encoding="utf-8"), encoding="utf-8")
            (tmp / "archive").mkdir()
            (tmp / "archive" / "old_snapshot.py").write_text("# archived\n", encoding="utf-8")
            rep = skill_index.audit_coverage(tmp)
            self.assertTrue(rep["passed"], rep)

    def test_active_modules_catalog_and_docs_contain_no_hardcoded_v3_versions(self):
        pat = re.compile(r"v3\.\d+\.\d+")
        targets = [
            ROOT / "duxing_pcb" / "__init__.py",
            ROOT / "duxing_pcb" / "datasheet.py",
            ROOT / "duxing_pcb" / "cli.py",
            ROOT / "duxing_pcb" / "gate.py",
            ROOT / "duxing_pcb" / "sim_pack.py",
            ROOT / "duxing_pcb" / "sch_build.py",
            ROOT / "duxing_pcb" / "skill_index.py",
            ROOT / "rules" / "catalog.json",
            ROOT / "skills" / "duxing-pcb" / "SKILL.md",
            ROOT / "skills" / "duxing-pcb" / "ASSET_MAP.md",
            ROOT / "docs" / "SKILL_INTEGRATION.md",
            ROOT / "README.md",
            ROOT / "pyproject.toml",
            ROOT / "requirements.txt",
        ]
        for p in targets:
            txt = p.read_text(encoding="utf-8")
            self.assertIsNone(pat.search(txt), f"Hardcoded pipeline version found in {p.name}")
        catalog = json.loads((ROOT / "rules" / "catalog.json").read_text(encoding="utf-8"))
        for r in catalog:
            if str(r.get("id", "")).startswith("DS-"):
                self.assertEqual(r["source"], "duxing_datasheet_pipeline")


if __name__ == "__main__":
    unittest.main()
