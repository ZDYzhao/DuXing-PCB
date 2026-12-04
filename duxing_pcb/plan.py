# -*- coding: utf-8 -*-
"""Turn a one-line requirement plus a physical brief into a design contract.

This is the "P" of the PDCA loop: nothing is drawn before the goal, the locked
constraints and the acceptance thresholds are written down. The planner is
rule-based on purpose (0.0.x): it must produce a valid contract even when no
model is available, and a model adapter can later fill the same schema.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date
from typing import Any

PLANNER_ID = "rule-based@0.0.1 (model adapter pending)"


@dataclass
class Constraint:
    id: str
    text: str
    source: str  # brief | requirement | fab-rule | datasheet


def build_plan(requirement: str, brief: dict, budget_cny: float | None = None) -> dict:
    """Return the design contract as a plain dict (JSON-serialisable)."""
    requirement = (requirement or "").strip()
    if not requirement:
        raise ValueError("requirement must not be empty")

    locked = [
        Constraint("C1", f"outline {brief['size_mm'][0]}x{brief['size_mm'][1]} mm", "brief"),
        Constraint("C2", f"{brief['layers']} layers", "brief"),
        Constraint("C3", f"thickness {brief['thickness_mm']} mm", "brief"),
        Constraint("C4", f"shape {brief['shape']}", "brief"),
    ]
    for i, group in enumerate(brief["mounting_holes"], start=5):
        locked.append(Constraint(f"C{i}", f"{group['count']}x hole {group['diameter_mm']} mm", "brief"))
    if brief.get("connector_faces"):
        locked.append(Constraint("C9", f"connector faces {brief['connector_faces']}", "brief"))

    acceptance = [
        {"id": "A1", "text": "schematic exists and opens in the editor", "gate": "open"},
        {"id": "A2", "text": "no unconnected nets (native DRC)", "gate": "drc.unconnected == 0"},
        {"id": "A3", "text": "no DRC violations (native DRC)", "gate": "drc.violations == 0"},
        {"id": "A4", "text": "every physical constraint C1..C9 holds", "gate": "brief.locked"},
        {"id": "A5", "text": "BOM has a source URL per part", "gate": "bom.source_url all present"},
    ]
    if budget_cny is not None:
        acceptance.append({
            "id": "A6",
            "text": f"BOM cost <= {budget_cny} CNY (single unit)",
            "gate": "bom.cost <= budget",
        })

    return {
        "version": 1,
        "created": date.today().isoformat(),
        "planner": PLANNER_ID,
        "requirement": requirement,
        "brief": brief,
        "locked_constraints": [asdict(c) for c in locked],
        "acceptance": acceptance,
        "budget_cny": budget_cny,
        "open_questions": [
            "part selection not performed yet (needs model adapter or manual input)",
            "mechanical envelope of the largest part vs C1 not checked yet",
        ],
        "workflow": [
            "AI drafts schematic",
            "human reviews and edits schematic",
            "human confirms schematic is final",
            "re-confirm physical brief (size / layers / holes / shape)",
            "AI drafts PCB",
            "human reviews and edits PCB",
            "run acceptance gates A1..A6",
        ],
    }
