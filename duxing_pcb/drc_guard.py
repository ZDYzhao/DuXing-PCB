# -*- coding: utf-8 -*-
"""DRC rule anti-tampering hash guard."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ._io import atomic_write_json

MONOTONIC_MIN_KEYS = (
    "min_track_width_mm",
    "min_clearance_mm",
    "min_via_drill_mm",
    "min_via_annular_ring_mm",
    "min_copper_to_edge_mm",
    "min_solder_mask_bridge_mm",
)


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def hash_drc_rules(config: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(config)).hexdigest()


def create_drc_lock(config: dict[str, Any], source: str = "manual-or-eda") -> dict[str, Any]:
    if not isinstance(config, dict) or not config:
        raise ValueError("DRC rule configuration must be a non-empty JSON object")
    floors = {k: float(config[k]) for k in MONOTONIC_MIN_KEYS if k in config and config[k] is not None}
    return {
        "schema_version": 1,
        "locked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source,
        "sha256": hash_drc_rules(config),
        "floors": floors,
        "rules_snapshot": config,
    }


def save_drc_lock(lock: dict[str, Any], path: str | Path) -> Path:
    return atomic_write_json(path, lock, indent=2)


def verify_drc_rules(lock: dict[str, Any], current_config: dict[str, Any]) -> dict[str, Any]:
    expected_hash = str(lock.get("sha256") or "")
    actual_hash = hash_drc_rules(current_config)
    violations: list[dict[str, Any]] = []
    for k, baseline_val in (lock.get("floors") or {}).items():
        if k not in current_config or current_config[k] is None:
            violations.append({"rule": "DRC-TAMPER", "param": k, "detail": f"DRC floor parameter {k} removed (was {baseline_val} mm)"})
            continue
        cur_val = float(current_config[k])
        if cur_val < float(baseline_val) - 1e-9:
            violations.append({"rule": "DRC-TAMPER", "param": k, "detail": f"DRC rule relaxed: {k} lowered from {baseline_val} mm to {cur_val} mm"})
    if actual_hash != expected_hash and not violations:
        violations.append({"rule": "DRC-TAMPER", "param": "sha256", "detail": f"DRC rule config hash drift: expected {expected_hash[:12]}, got {actual_hash[:12]}"})
    return {"passed": len(violations) == 0, "expected_sha256": expected_hash, "actual_sha256": actual_hash, "violations": violations}


def build_drc_snapshot_js() -> str:
    return "\n".join([
        "// Read-only DRC rule configuration snapshot for duxing-pcb drc-guard",
        "const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();",
        "if (!cfg) throw new Error('no active PCB or DRC configuration unavailable');",
        "return { ok: true, rules: cfg };",
    ])
