# -*- coding: utf-8 -*-
"""BOM validation: refdes sync with netlist, non-placeholder URLs, optional reachability, DNP & budget gate."""
from __future__ import annotations

import re
import urllib.request
from typing import Any, Callable

PLACEHOLDER_URL_RE = re.compile(r"(placeholder|/x\d+$|example\.com|todo|tbd)", re.I)
VALID_URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.I)


def _default_url_probe(url: str, timeout: float = 5.0) -> tuple[bool, str]:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "DuXing-PCB-BOM-Checker/1.3"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            return (200 <= code < 400), f"HTTP {code}"
    except Exception as exc:
        return False, str(exc)


def validate_bom(
    bom: list[dict],
    netlist: dict | None = None,
    budget_cny: float | None = None,
    check_url_reachable: bool = False,
    probe_fn: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    violations, warnings, seen, total_cost, dnp_refs = [], [], set(), 0.0, []
    prober = probe_fn or _default_url_probe
    for row in bom:
        ref = str(row.get("refdes", "")).strip()
        if not ref:
            violations.append({"rule": "BOM-REFDES", "detail": f"BOM row missing refdes: {row!r}"})
            continue
        if ref in seen:
            violations.append({"rule": "BOM-DUP", "detail": f"duplicate refdes {ref} in BOM"})
        seen.add(ref)
        if bool(row.get("dnp", False)):
            dnp_refs.append(ref)
            continue
        qty = int(row.get("qty", 1))
        unit = row.get("unit_cny")
        if qty <= 0:
            violations.append({"rule": "BOM-QTY", "detail": f"{ref} non-positive qty={qty}"})
        if unit is None or unit == "unknown":
            warnings.append({"rule": "BOM-PRICE", "detail": f"{ref} price unknown"})
        else:
            val = float(unit)
            if val < 0:
                violations.append({"rule": "BOM-PRICE", "detail": f"{ref} negative unit_cny={val}"})
            else:
                total_cost += val * qty
        url = str(row.get("source_url") or "").strip()
        if not url:
            violations.append({"rule": "A5", "detail": f"{ref} ({row.get('part', '?')}) missing source_url"})
        elif not VALID_URL_RE.match(url):
            violations.append({"rule": "A5", "detail": f"{ref} invalid source_url {url!r}"})
        elif PLACEHOLDER_URL_RE.search(url):
            violations.append({"rule": "A5", "detail": f"{ref} uses placeholder URL {url!r}"})
        elif check_url_reachable:
            ok, msg = prober(url)
            if not ok:
                violations.append({"rule": "A5-HTTP", "detail": f"{ref} source_url unreachable ({msg}): {url}"})

    if netlist:
        nl_refs = {str(c["refdes"]) for c in netlist.get("components", [])}
        missing = sorted(nl_refs - seen)
        extra = sorted((seen - set(dnp_refs)) - nl_refs)
        if missing:
            violations.append({"rule": "BOM-SYNC", "detail": f"netlist parts missing from BOM: {', '.join(missing)}"})
        if extra:
            warnings.append({"rule": "BOM-SYNC", "detail": f"populated BOM parts not in netlist: {', '.join(extra)}"})

    if budget_cny is not None and total_cost > budget_cny + 1e-9:
        violations.append({"rule": "A6", "detail": f"BOM cost {total_cost:.2f} CNY > budget {budget_cny:.2f} CNY"})

    return {
        "total_cny": round(total_cost, 2),
        "dnp": dnp_refs,
        "populated_count": len(seen) - len(dnp_refs),
        "violations": violations,
        "warnings": warnings,
        "passed": len(violations) == 0,
    }
