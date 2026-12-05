# -*- coding: utf-8 -*-
"""Rule catalog: the single source of truth for what must be checked.

Rules live in rules/catalog.json so the docs, the gate and the report never
drift apart. A rule is only usable when its status says so: done / todo /
model / human. Anything not done must NOT be reported as passing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parent.parent / "rules" / "catalog.json"
VALID_STATUS = {"done", "todo", "model", "human"}
VALID_CHECK = {"code", "model", "human"}
VALID_IMPL = {"own-physics", "own-code", "own-geometry", "native-drc", "kicad-cli", "model", "human"}
VALID_TIER = {"hard", "default", "decision"}


class RuleError(ValueError):
    pass


def load_catalog(path: Path = None) -> list:
    data = json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))
    validate(data)
    return data


def validate(rules: list) -> None:
    seen = set()
    for r in rules:
        for key in ("id", "area", "title", "check", "status", "source", "impl"):
            if key not in r:
                raise RuleError("rule missing %s: %r" % (key, r.get("id")))
        if r["id"] in seen:
            raise RuleError("duplicate rule id: %s" % r["id"])
        seen.add(r["id"])
        if r["status"] not in VALID_STATUS:
            raise RuleError("%s has invalid status %r" % (r["id"], r["status"]))
        if r.get("tier") is not None and r["tier"] not in VALID_TIER:
            raise RuleError("%s has invalid tier %r" % (r["id"], r["tier"]))
        if r["impl"] not in VALID_IMPL:
            raise RuleError("%s has invalid impl %r" % (r["id"], r["impl"]))
        if r["check"] not in VALID_CHECK:
            raise RuleError("%s has invalid check %r" % (r["id"], r["check"]))
        if r["status"] == "done" and r["check"] != "code":
            raise RuleError("%s claims done but is not code-checkable" % r["id"])


def by_area(area: str, rules: list = None) -> list:
    return [r for r in (rules or load_catalog()) if r["area"] == area]


def enforceable(rules: list = None) -> list:
    """Only these may appear in a gate result as PASS/FAIL."""
    return [r for r in (rules or load_catalog()) if r["status"] == "done"]


def not_enforced(rules: list = None) -> list:
    return [r for r in (rules or load_catalog()) if r["status"] != "done"]


def by_tier(tier: str, rules: list = None) -> list:
    """hard / default / decision, mirroring docs/rules-ai.md."""
    return [r for r in (rules or load_catalog()) if r.get("tier") == tier]


POWER_NAMES = re.compile(r"^\+(\d+V\d*|VDC|VBAT|VBUS)$|^GND$|^AGND$|^DGND$")
SIGNAL_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


def check_net_name(name: str) -> dict:
    """S-4.1: power rails use +5V/+3V3 style, signals are UPPER_SNAKE."""
    if not name:
        return {"id": "S-4.1", "ok": False, "detail": "empty net name"}
    if POWER_NAMES.match(name):
        return {"id": "S-4.1", "ok": True, "detail": "power/gnd naming"}
    ok = bool(SIGNAL_NAME.match(name))
    return {"id": "S-4.1", "ok": ok,
            "detail": "signal naming" if ok else "use UPPER_SNAKE like UART_TX or _N suffix"}


DEFAULT_PREFIX = {"U1": "mcu", "U2": "power", "J1": "connector", "C1": "passive",
                  "R1": "passive", "L1": "passive", "D1": "passive", "SW1": "control"}


def check_refdes(refdes: str, area_prefix: dict = None) -> dict:
    """S-4.2: reference designators encode the block they belong to."""
    table = area_prefix or DEFAULT_PREFIX
    m = re.match(r"^([A-Z]+)(\d+)$", refdes or "")
    if not m:
        return {"id": "S-4.2", "ok": False, "detail": "refdes must be LETTERS+DIGITS"}
    prefix, num = m.group(1), m.group(2)
    band = prefix + num[0] if len(num) >= 2 else prefix + "1"
    known = any(band == k for k in table)
    return {"id": "S-4.2", "ok": known, "detail": "band %s" % band}
