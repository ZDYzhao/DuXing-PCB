# -*- coding: utf-8 -*-
"""M5 Incremental revision checker: locked-constraint preservation & 3-way merge."""
from __future__ import annotations

import copy
from typing import Any

from .spec import diff_brief


def check_locked_constraints(base_plan: dict, revised_brief: dict,
                             allowed_changes: list[str] | None = None) -> dict[str, Any]:
    allowed = set(allowed_changes or [])
    diffs = diff_brief(base_plan.get("brief") or {}, revised_brief)
    authorized, unauthorized = [], []
    for line in diffs:
        field = line.split(":", 1)[0].strip()
        (authorized if field in allowed else unauthorized).append(line)
    return {
        "diffs": diffs, "authorized_changes": authorized,
        "unauthorized_changes": unauthorized, "passed": len(unauthorized) == 0,
    }


def three_way_merge_records(base: list[dict], human: list[dict], agent: list[dict],
                            key: str = "refdes") -> dict[str, Any]:
    b_map = {str(x[key]): x for x in base}
    h_map = {str(x[key]): x for x in human}
    a_map = {str(x[key]): x for x in agent}
    merged, conflicts, agent_applied, human_preserved = [], [], [], []
    for k in sorted(set(b_map) | set(h_map) | set(a_map)):
        bv, hv, av = b_map.get(k), h_map.get(k), a_map.get(k)
        hc, ac = (hv != bv), (av != bv)
        if not hc and not ac:
            if bv is not None:
                merged.append(copy.deepcopy(bv))
        elif hc and not ac:
            human_preserved.append(k)
            if hv is not None:
                merged.append(copy.deepcopy(hv))
        elif ac and not hc:
            agent_applied.append(k)
            if av is not None:
                merged.append(copy.deepcopy(av))
        elif hv == av:
            if hv is not None:
                merged.append(copy.deepcopy(hv))
        else:
            conflicts.append({"key": k, "resolution": "human_kept", "human": hv, "agent": av})
            human_preserved.append(k)
            if hv is not None:
                merged.append(copy.deepcopy(hv))
    return {"merged": merged, "conflicts": conflicts, "agent_applied": agent_applied,
            "human_preserved": human_preserved, "has_conflicts": len(conflicts) > 0}
