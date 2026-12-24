from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from duxing_pcb import cli, datasheet, gate, sch_build, sim_pack


_MOCK_PIPELINE_TEMPLATE = """\
from __future__ import annotations

__version__ = "{ver}"
from dataclasses import dataclass, field

@dataclass
class PinDefinition:
    pin_number: str
    pin_name: str
    electrical_type: str = "passive"

@dataclass
class OperatingEnvelope:
    abs_max_ratings: dict = field(default_factory=dict)
    recommended_conditions: dict = field(default_factory=dict)
    thermal_resistance: dict = field(default_factory=dict)
    tj_max_c: float | None = None
    esd_ratings: dict = field(default_factory=dict)
    derating_notes: list = field(default_factory=list)
    source_pages: list = field(default_factory=list)

@dataclass
class ExternalComponentSpec:
    designator: str
    category: str
    value: str

@dataclass
class SchematicNet:
    net_name: str
    net_class: str = "signal"
    connections: list = field(default_factory=list)

@dataclass
class TypicalCircuitIR:
    circuit_name: str
    ic_designator: str = "U1"
    source_pages: list = field(default_factory=list)
    verified_external_only: bool = False
    external_components: list = field(default_factory=list)
    nets: list = field(default_factory=list)
    design_equations: list = field(default_factory=list)
    layout_constraints: list = field(default_factory=list)
    excluded_internal_references: list = field(default_factory=list)

@dataclass
class FootprintSpec:
    package_name: str
    exposed_pad_mm: tuple | None = None

@dataclass
class SimulationResource:
    model_type: str
    url: str = ""
    filename: str = ""

@dataclass
class ValidationIssue:
    rule_id: str
    severity: str
    category: str
    message: str
    evidence: str = ""

@dataclass
class ComponentKnowledgePack:
    part_number: str
    manufacturer: str = ""
    lcsc_id: str = ""
    component_category: str = "ic_or_module"
    pins: list = field(default_factory=list)
    operating_envelope: object = None
    typical_circuit: object = None
    footprint: object = None
    simulation_resources: list = field(default_factory=list)

class EngineeringValidator:
    def validate(self, pack, target_operating_point=None):
        if pack.typical_circuit is None and pack.component_category == "passive_magnetic":
            return [ValidationIssue("INT-001", "WARN", "anti_internal_leak", "passive_magnetic ok")]
        return [ValidationIssue("INT-003", "PASS", "anti_internal_leak", "clean")]

def run_selftest():
    print(f"[MOCK SELFTEST v{{__version__}} PASS]")
"""


class DatasheetPipelineDynamicRoutingTests(unittest.TestCase):
    def test_fixed_filename_takes_priority_over_legacy_versioned_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            pkg = repo / "duxing_pcb"
            pkg.mkdir(parents=True)
            (root / "duxing_datasheet_pipeline_v9.1.0.py").write_text("__version__='9.1.0'\n", encoding="utf-8")
            (root / "duxing_datasheet_pipeline.py").write_text("__version__='9.9.9'\n", encoding="utf-8")
            cands = datasheet._discover_pipeline_candidates(pkg)
            existing = [p.name for p in cands if p.is_file()]
            self.assertEqual(existing[0], "duxing_datasheet_pipeline.py")
            self.assertEqual(datasheet.get_pipeline_version(pkg_dir=pkg), "9.9.9")

    def test_legacy_semver_fallback_orders_descending(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            pkg = repo / "duxing_pcb"
            pkg.mkdir(parents=True)
            (root / "duxing_datasheet_pipeline_v8.1.0.py").write_text("__version__='8.1.0'\n", encoding="utf-8")
            (root / "duxing_datasheet_pipeline_v8.2.0.py").write_text("__version__='8.2.0'\n", encoding="utf-8")
            (root / "duxing_datasheet_pipeline_v9.0.1.py").write_text("__version__='9.0.1'\n", encoding="utf-8")
            cands = datasheet._discover_pipeline_candidates(pkg)
            existing = [p.name for p in cands if p.is_file()]
            self.assertEqual(existing[0], "duxing_datasheet_pipeline_v9.0.1.py")
            self.assertEqual(datasheet.get_pipeline_version(pkg_dir=pkg), "9.0.1")

    def test_hot_swap_version_9_9_9_propagates_without_code_changes(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "duxing_pcb"
            pkg.mkdir(parents=True)
            (pkg / "duxing_datasheet_pipeline.py").write_text(
                _MOCK_PIPELINE_TEMPLATE.format(ver="9.9.9"), encoding="utf-8"
            )
            info = datasheet.get_pipeline_info(pkg_dir=pkg)
            self.assertTrue(info["available"])
            self.assertEqual(info["version"], "9.9.9")

            pack = {
                "part_number": "BLM18PG121SN1",
                "component_category": "passive_magnetic",
                "typical_circuit": None,
            }
            vres = datasheet.validate_v3_knowledge_pack_dict(pack, pkg_dir=pkg)
            self.assertTrue(vres["passed"])
            self.assertEqual(vres["validator"], "v9.9.9")
            self.assertTrue(datasheet.run_v3_selftest(pkg_dir=pkg))

            buf = io.StringIO()
            with mock.patch.object(cli, "get_pipeline_version", return_value=info["version"]):
                with redirect_stdout(buf):
                    rc = cli.main(["skill-audit", "--root", str(Path(__file__).resolve().parents[1])])
            self.assertEqual(rc, 0)
            self.assertIn("v3_pipeline=9.9.9", buf.getvalue())

    def test_passive_magnetic_missing_typical_circuit_is_warn_not_hard_fail(self):
        pack = {
            "part_number": "BLM18PG121SN1",
            "component_category": "passive_magnetic",
            "typical_circuit": None,
        }
        res = datasheet.validate_v3_knowledge_pack_dict(pack)
        self.assertTrue(res["passed"], res)
        self.assertTrue(any(w.get("rule_id") == "INT-001" for w in res["warnings"]))

    def test_plan_to_sch_inputs_converts_valid_plan_and_blocks_failed_plan(self):
        good_plan = {
            "schema": "duxing-pcb/jlceda-schematic-plan/v2",
            "part_number": "RS3236",
            "lcsc_id": "C379349",
            "hard_checks_passed": True,
            "actions": [
                {"action": "place_component", "designator": "U1", "mpn": "RS3236", "lcsc_id": "C379349", "footprint": "SOT-23-5"},
                {"action": "place_external_component", "designator": "C1", "category": "capacitor", "value": "1uF", "package_hint": "0402"},
                {"action": "connect_net", "net_name": "VIN", "net_class": "power", "pins": ["U1.1", "C1.1"]},
            ],
        }
        comps, nets = sch_build.plan_to_sch_inputs(good_plan)
        self.assertEqual(len(comps), 2)
        with tempfile.TemporaryDirectory() as d:
            pp = Path(d) / "RS3236_jlceda_plan.json"
            pp.write_text(json.dumps(good_plan, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(sch_build.plan_to_sch_inputs(pp), (comps, nets))
        with self.assertRaises(ValueError):
            sch_build.plan_to_sch_inputs(dict(good_plan, hard_checks_passed=False))

    def test_gate_catches_internal_block_leak_in_knowledge_pack(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d)
            (proj / "数据手册").mkdir()
            (proj / "brief.json").write_text(json.dumps({
                "size_mm": [30, 20], "layers": 2, "mounting_holes": [], "shape": "rect", "thickness_mm": 1.6, "connector_faces": ""
            }), encoding="utf-8")
            bad_pack = {
                "part_number": "FAKE-LDO",
                "pipeline_version": "9.9.9",
                "typical_circuit": {
                    "circuit_name": "Broken Circuit",
                    "verified_external_only": True,
                    "external_components": [{"designator": "U_INT", "category": "ic", "value": "bandgap"}],
                    "nets": [],
                    "excluded_internal_references": ["functional block diagram"],
                },
            }
            (proj / "数据手册" / "FAKE-LDO_knowledge_pack.json").write_text(json.dumps(bad_pack), encoding="utf-8")
            rep = gate.run_gate(proj)
            self.assertIn("INT-003", {v["rule"] for v in rep["hard_violations"]})
            self.assertTrue(any("v9.9.9" in v["basis"] for v in rep["hard_violations"]))

    def test_sim_pack_ingests_curves_csv_and_spice_assets(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d)
            (proj / "数据手册").mkdir()
            (proj / "仿真结果").mkdir()
            (proj / "数据手册" / "DSK34_curves_data.csv").write_text(
                "crop_id,page,title,x_val,y_val\np2_c1,2,Derating,25.0,3.0\n",
                encoding="utf-8",
            )
            (proj / "数据手册" / "DSK34_testbench.cir").write_text("* test\n.end\n", encoding="utf-8")
            out = sim_pack.export_simulation_package(proj)
            self.assertEqual(out["sim"]["datasheet_v3_assets"]["digitized_curve_points"], 1)

    def test_cli_skill_audit_route_works(self):
        self.assertEqual(cli.main(["skill-audit", "--route", "datasheet"]), 0)
        self.assertEqual(cli.main(["skill-audit", "--root", str(Path(__file__).resolve().parents[1])]), 0)


if __name__ == "__main__":
    unittest.main()
