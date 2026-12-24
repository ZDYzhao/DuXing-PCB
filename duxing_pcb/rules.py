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

TOPOLOGY_PATH = Path(__file__).resolve().parent.parent / "rules" / "topology.json"


def load_topology_rules(path: Path | None = None) -> dict:
    """Load the 12-class topology rule table (rules/topology.json)."""
    data = json.loads(Path(path or TOPOLOGY_PATH).read_text(encoding="utf-8"))
    classes = data.get("net_classes") or []
    seen = set()
    for c in classes:
        cid = c.get("id")
        if not cid or cid in seen:
            raise RuleError(f"invalid or duplicate net_class id: {cid!r}")
        seen.add(cid)
    return data


def classify_net(name: str, explicit_class: str | None = None, topo: dict | None = None) -> dict:
    """Classify a net into one of the 12 deterministic topology classes."""
    data = topo or load_topology_rules()
    by_id = {c["id"]: c for c in data.get("net_classes", [])}
    if explicit_class and explicit_class in by_id:
        return by_id[explicit_class]
    alias_map = {
        "power": "power_main",
        "gnd": "gnd_main",
        "diff_pair": "diff_hs",
        "signal": "signal_std",
    }
    upper = (name or "").strip().upper()
    for c in data.get("net_classes", []):
        if c["id"] == data.get("default_class", "signal_std"):
            continue
        for pat in c.get("patterns", []):
            if re.match(pat, upper):
                return c
    if explicit_class and explicit_class in alias_map and alias_map[explicit_class] in by_id:
        return by_id[alias_map[explicit_class]]
    return by_id[data.get("default_class", "signal_std")]


def check_diff_pair_naming(p_name: str, n_name: str) -> dict:
    """Verify differential pair naming symmetry (_P/_N, _DP/_DM, +/-, _H/_L)."""
    p, n = (p_name or "").strip(), (n_name or "").strip()
    pairs = [("_P", "_N"), ("_DP", "_DM"), ("+", "-"), ("_H", "_L")]
    for sp, sn in pairs:
        if p.endswith(sp) and n.endswith(sn) and p[:-len(sp)] == n[:-len(sn)]:
            return {"id": "S-4.1", "ok": True, "detail": f"symmetric diff pair ({sp}/{sn})"}
    return {"id": "S-4.1", "ok": False, "detail": f"asymmetric diff pair names: {p!r} vs {n!r}"}


def check_net_conventions(nets: list[dict], diff_pairs: list[dict] | None = None) -> list[dict]:
    """Check S-4.1 naming, S-4.3 alias/case collisions, and diff-pair symmetry across all nets."""
    issues = []
    canonical_seen: dict[str, str] = {}
    for net in nets:
        name = str(net.get("name", "")).strip()
        chk = check_net_name(name)
        if not chk["ok"]:
            issues.append({"rule": "S-4.1", "net": name, "detail": chk["detail"]})
        canon = re.sub(r"[^A-Z0-9]+", "", name.upper())
        if canon and canon in canonical_seen and canonical_seen[canon] != name:
            issues.append({
                "rule": "S-4.3",
                "net": name,
                "detail": f"possible alias collision with {canonical_seen[canon]!r}",
            })
        elif canon:
            canonical_seen[canon] = name
    for dp in (diff_pairs or []):
        dchk = check_diff_pair_naming(dp.get("p", ""), dp.get("n", ""))
        if not dchk["ok"]:
            issues.append({"rule": "S-4.1", "net": f"{dp.get('p')}/{dp.get('n')}", "detail": dchk["detail"]})
    return issues
