# -*- coding: utf-8 -*-
"""Turn a one-line requirement plus a physical brief into a design contract."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date
from typing import Any

from . import __version__

PLANNER_ID = f"rule-based@{__version__}"


@dataclass
class Constraint:
    id: str
    text: str
    source: str


def build_plan(requirement: str, brief: dict, budget_cny: float | None = None,
               modules: list[dict[str, Any]] | None = None) -> dict:
    requirement = (requirement or "").strip()
    if not requirement:
        raise ValueError("requirement must not be empty")

    locked = [
        Constraint("C1", f"outline {brief['size_mm'][0]}x{brief['size_mm'][1]} mm", "brief"),
        Constraint("C2", f"{brief['layers']} layers", "brief"),
        Constraint("C3", f"thickness {brief['thickness_mm']} mm", "brief"),
        Constraint("C4", f"shape {brief['shape']}", "brief"),
    ]
    next_id = 5
    for group in brief.get("mounting_holes") or []:
        locked.append(Constraint(f"C{next_id}", f"{group['count']}x hole {group['diameter_mm']} mm", "brief"))
        next_id += 1
    if brief.get("connector_faces"):
        locked.append(Constraint(f"C{next_id}", f"connector faces {brief['connector_faces']}", "brief"))
        next_id += 1

    last_c = locked[-1].id
    acceptance = [
        {"id": "A1", "text": "schematic passes S-1..S-6 readability & ERC gates", "gate": "schematic.violations == 0"},
        {"id": "A2", "text": "no unconnected nets (native DRC / netlist closure)", "gate": "drc.unconnected == 0"},
        {"id": "A3", "text": "no DRC violations (native DRC)", "gate": "drc.violations == 0"},
        {"id": "A4", "text": f"every physical constraint C1..{last_c} holds", "gate": "brief.locked"},
        {"id": "A5", "text": "BOM has valid non-placeholder source URLs per populated part", "gate": "bom.source_url all present"},
    ]
    if budget_cny is not None:
        acceptance.append({
            "id": "A6",
            "text": f"BOM cost <= {budget_cny} CNY (single unit)",
            "gate": "bom.cost <= budget",
        })

    open_questions = []
    if not modules:
        open_questions.append("part selection not performed yet (run datasheet/BOM review or model adapter)")
    open_questions.append("mechanical envelope vs C1 verified after footprint export")

    plan: dict[str, Any] = {
        "version": 2,
        "created": date.today().isoformat(),
        "planner": PLANNER_ID,
        "requirement": requirement,
        "brief": brief,
        "locked_constraints": [asdict(c) for c in locked],
        "acceptance": acceptance,
        "budget_cny": budget_cny,
        "open_questions": open_questions,
        "workflow": [
            "parse and verify datasheets (L2)",
            "AI drafts schematic following S-1..S-6 rules",
            "human reviews and confirms schematic",
            "re-confirm physical brief",
            "place components with exact footprints & mounting-hole keepouts",
            "route via JLCEDA ULTRA_FAST or Freerouting DSN->SES",
            "run gate (A1..A6 + tri-partite review report)",
        ],
    }
    if modules:
        plan["modules"] = modules
    return plan
