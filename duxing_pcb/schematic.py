# -*- coding: utf-8 -*-
"""Schematic zone layout, full S-1..S-6 + ERC readability gate, and auto-corrector.

Units: schematic grid units (gu), where 1 gu = 0.1 inch = 2.54 mm = 10 sch units.
All rule IDs strictly match docs/rules-schematic.md and rules/catalog.json.
"""
from __future__ import annotations

import copy
import math
import re

from . import rules as rules_mod

GU_MM = 2.54
DEFAULT_SIZES = {
    "connector": (6, 4),
    "power": (5, 4),
    "mcu": (8, 7),
    "analog": (5, 4),
    "driver": (5, 4),
    "debug": (4, 3),
    "other": (3, 2),
}
PIN_STUB_MARGIN_GU = 1.0
PAD = 3.0
GAP = 3.0
TITLE_OFFSET_GU = 1.0
TITLE_H_GU = 1.5
ZONE_GAP = 6.0
MAX_WIDTH = 140.0
MAX_ZONES_PER_PAGE = 6
CROSS_ZONE_WIRE_MAX_GU = 50.0 / GU_MM

FLOW_RANK = {
    "接口": 0, "输入": 0, "connector": 0, "input": 0,
    "电源": 1, "power": 1, "充电": 1,
    "主控": 2, "核心": 2, "定时器": 2, "mcu": 2, "control": 2,
    "模拟": 3, "传感": 3, "analog": 3, "sensor": 3,
    "驱动": 4, "执行": 4, "输出": 4, "driver": 4, "output": 4,
    "其他": 5, "other": 5,
    "调试": 6, "debug": 6,
}

POLARIZED_PREFIXES = ("D", "LED", "U", "J", "Q", "BT", "B")
POWER_RAIL_RE = re.compile(r"^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT|\+VDC)$", re.I)
GND_RAIL_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS)$", re.I)


def _size(group: str) -> tuple[float, float]:
    return DEFAULT_SIZES.get(group, DEFAULT_SIZES["other"])


def _flow_key(module_name: str) -> tuple[int, str]:
    low = module_name.lower()
    for k, rank in FLOW_RANK.items():
        if k in low or k in module_name:
            return (rank, module_name)
    return (5, module_name)


def _visual_bbox(c: dict) -> dict:
    if "visual_bbox" in c and isinstance(c["visual_bbox"], dict):
        return c["visual_bbox"]
    m = float(c.get("pin_margin", PIN_STUB_MARGIN_GU))
    return {
        "x": round(c["x"] - m, 3),
        "y": round(c["y"] - m, 3),
        "w": round(c["w"] + 2 * m, 3),
        "h": round(c["h"] + 2 * m, 3),
    }


def _rects_overlap(a: dict, b: dict, tol: float = 1e-6) -> bool:
    return not (
        a["x"] + a["w"] <= b["x"] + tol
        or b["x"] + b["w"] <= a["x"] + tol
        or a["y"] + a["h"] <= b["y"] + tol
        or b["y"] + b["h"] <= a["y"] + tol
    )


def _seg_intersects_rect(x1: float, y1: float, x2: float, y2: float, r: dict, tol: float = 1e-6) -> bool:
    rx0, ry0 = r["x"] + tol, r["y"] + tol
    rx1, ry1 = r["x"] + r["w"] - tol, r["y"] + r["h"] - tol
    if rx0 >= rx1 or ry0 >= ry1:
        return False
    if max(x1, x2) <= rx0 or min(x1, x2) >= rx1 or max(y1, y2) <= ry0 or min(y1, y2) >= ry1:
        return False
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - rx0), (dx, rx1 - x1), (-dy, y1 - ry0), (dy, ry1 - y1)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                if t > t1:
                    return False
                if t > t0:
                    t0 = t
            else:
                if t < t0:
                    return False
                if t < t1:
                    t1 = t
    return t0 < t1 - 1e-9


def _is_polarized(comp: dict) -> bool:
    ref = str(comp.get("refdes", ""))
    m = re.match(r"^([A-Z]+)", ref)
    prefix = m.group(1) if m else ""
    if comp.get("polarized"):
        return True
    if prefix in POLARIZED_PREFIXES:
        return True
    val = str(comp.get("value", "")).lower()
    if prefix == "C" and any(k in val for k in ("elec", "电解", "tant", "极性", "polarized")):
        return True
    return False


def _default_module_desc(name: str, members: list[dict]) -> str:
    refs = ", ".join(c["refdes"] for c in members[:4])
    return f"{name}（{refs}）"


def layout(netlist: dict, modules: dict, columns: int = 2,
           page_name: str = "Sheet1", page_version: str = "v1.0") -> dict:
    """Place every part into its module frame in left-to-right signal flow order."""
    parts = netlist.get("components", [])
    nets = netlist.get("nets", [])
    by_module: dict[str, list[dict]] = {}
    for p in parts:
        mod = modules.get(p["refdes"], "其他")
        by_module.setdefault(mod, []).append(p)

    specs = []
    for name in sorted(by_module, key=_flow_key):
        members = sorted(by_module[name], key=lambda p: p["refdes"])
        n = len(members)
        cols = 1 if n <= 2 else max(1, min(columns, 2))
        rows = (n + cols - 1) // cols
        max_vw = max(_size(p.get("group", "other"))[0] + 2 * PIN_STUB_MARGIN_GU for p in members)
        max_vh = max(_size(p.get("group", "other"))[1] + 2 * PIN_STUB_MARGIN_GU for p in members)
        cell_w = max_vw + GAP
        cell_h = max_vh + GAP
        fw = cols * cell_w - GAP + 2 * PAD
        fh = rows * cell_h - GAP + 2 * PAD
        specs.append({
            "name": name, "members": members, "cols": cols,
            "cell_w": cell_w, "cell_h": cell_h,
            "w": round(fw, 3), "h": round(fh, 3),
        })

    zones, placed, texts, power_flags, wires, junctions = [], [], [], [], [], []
    top_margin = TITLE_OFFSET_GU + TITLE_H_GU + 2.0
    x, y, row_h = 4.0, top_margin, 0.0
    page_idx = 1

    for z_idx, z in enumerate(specs):
        if z_idx > 0 and z_idx % MAX_ZONES_PER_PAGE == 0:
            page_idx += 1
            x, y, row_h = 4.0, top_margin, 0.0
        if x + z["w"] > MAX_WIDTH and x > 4.0:
            x, y, row_h = 4.0, y + row_h + ZONE_GAP + TITLE_OFFSET_GU + TITLE_H_GU, 0.0

        pg = page_name if page_idx == 1 else f"Sheet{page_idx}"
        title_text = _default_module_desc(z["name"], z["members"])
        title_box = {
            "x": round(x, 3),
            "y": round(y - TITLE_OFFSET_GU - TITLE_H_GU, 3),
            "w": round(min(z["w"], max(8.0, len(title_text) * 0.6)), 3),
            "h": TITLE_H_GU,
        }
        zones.append({
            "name": z["name"], "page": pg,
            "x": round(x, 3), "y": round(y, 3), "w": z["w"], "h": z["h"],
            "style": "solid", "fill": "none", "line_width_mm": 0.15,
            "title": title_text, "title_font_pt": 14, "title_box": title_box,
        })
        texts.append({"kind": "zone_title", "text": title_text, "font_pt": 14, **title_box})

        for i, p in enumerate(z["members"]):
            r, c_col = divmod(i, z["cols"])
            bw, bh = _size(p.get("group", "other"))
            cx = round(x + PAD + c_col * z["cell_w"] + PIN_STUB_MARGIN_GU, 3)
            cy = round(y + PAD + r * z["cell_h"] + PIN_STUB_MARGIN_GU, 3)
            val = p.get("value") or p.get("part") or ""
            pol = _is_polarized(p)
            placed.append({
                "refdes": p["refdes"], "module": z["name"], "group": p.get("group", "other"),
                "page": pg, "value": str(val), "polarized": pol,
                "polarity_mark": bool(p.get("polarity_mark", pol)),
                "x": cx, "y": cy, "w": bw, "h": bh, "pin_margin": PIN_STUB_MARGIN_GU,
                "visual_bbox": {
                    "x": round(cx - PIN_STUB_MARGIN_GU, 3),
                    "y": round(cy - PIN_STUB_MARGIN_GU, 3),
                    "w": round(bw + 2 * PIN_STUB_MARGIN_GU, 3),
                    "h": round(bh + 2 * PIN_STUB_MARGIN_GU, 3),
                },
            })
        x = round(x + z["w"] + ZONE_GAP, 3)
        row_h = max(row_h, z["h"])

    comp_map = {c["refdes"]: c for c in placed}
    pin_counter: dict[tuple[str, str], int] = {}
    for net in nets:
        net_name = str(net.get("name", ""))
        for node in net.get("nodes", []):
            ref, _, _ = str(node).partition(".")
            comp = comp_map.get(ref)
            if not comp:
                continue
            if POWER_RAIL_RE.match(net_name):
                k = (ref, "pwr")
                idx = pin_counter.get(k, 0)
                pin_counter[k] = idx + 1
                step = min(0.8, max(0.3, (comp["w"] - 0.6) / 5.0))
                px = round(comp["x"] + 0.3 + idx * step, 3)
                py = round(comp["y"], 3)
                sx, sy = px, round(py - 0.8, 3)
                wires.append({"net": net_name, "x1": px, "y1": py, "x2": sx, "y2": sy, "cross_zone": False})
                power_flags.append({"net": net_name, "kind": "power", "direction": "up", "x": sx, "y": sy})
            elif GND_RAIL_RE.match(net_name):
                k = (ref, "gnd")
                idx = pin_counter.get(k, 0)
                pin_counter[k] = idx + 1
                step = min(0.8, max(0.3, (comp["w"] - 0.6) / 5.0))
                px = round(comp["x"] + 0.3 + idx * step, 3)
                py = round(comp["y"] + comp["h"], 3)
                sx, sy = px, round(py + 0.8, 3)
                wires.append({"net": net_name, "x1": px, "y1": py, "x2": sx, "y2": sy, "cross_zone": False})
                power_flags.append({"net": net_name, "kind": "gnd", "direction": "down", "x": sx, "y": sy})
            else:
                k = (ref, "sig")
                idx = pin_counter.get(k, 0)
                pin_counter[k] = idx + 1
                step = min(0.5, max(0.25, (comp["h"] - 0.4) / 6.0))
                px = round(comp["x"] + comp["w"], 3)
                py = round(comp["y"] + 0.2 + idx * step, 3)
                sx, sy = round(px + 0.9, 3), py
                wires.append({"net": net_name, "x1": px, "y1": py, "x2": sx, "y2": sy, "cross_zone": False})

    max_x = max([z["x"] + z["w"] for z in zones], default=60.0) + 6.0
    max_y = max([z["y"] + z["h"] for z in zones], default=40.0) + 6.0
    return {
        "unit": "gu",
        "sheet": {"name": page_name, "version": page_version,
                  "width": round(max_x, 3), "height": round(max_y, 3), "net_font_pt": 9},
        "zones": zones, "components": placed, "nets": copy.deepcopy(nets),
        "wires": wires, "junctions": junctions, "power_flags": power_flags, "texts": texts,
    }


def _check_erc(result: dict, footprints: dict | None = None) -> list[dict]:
    out: list[dict] = []
    comps = result.get("components", [])
    nets = result.get("nets", [])
    comp_map = {}
    for c in comps:
        ref = c.get("refdes", "")
        if ref in comp_map:
            out.append({"rule": "ERC-DUP-REFDES", "severity": "error", "detail": f"duplicate refdes {ref}"})
        comp_map[ref] = c

    if nets:
        net_names = [str(n.get("name", "")) for n in nets]
        if not any(GND_RAIL_RE.match(n) for n in net_names):
            out.append({"rule": "ERC-NO-GND", "severity": "error", "detail": "netlist has no GND/AGND/DGND reference rail"})
        pin_to_net: dict[str, str] = {}
        for n in nets:
            name = str(n.get("name", ""))
            nodes = [str(x) for x in n.get("nodes", [])]
            if len(nodes) == 1 and not name.upper().startswith("NC"):
                out.append({"rule": "ERC-SINGLE-PIN", "severity": "warning",
                            "detail": f"net {name} has only 1 pin ({nodes[0]})"})
            for node in nodes:
                ref, _, pin = node.partition(".")
                if comp_map and ref not in comp_map:
                    out.append({"rule": "ERC-UNKNOWN-COMP", "severity": "error",
                                "detail": f"net {name} references unknown component {ref}"})
                if node in pin_to_net and pin_to_net[node] != name:
                    out.append({"rule": "ERC-PIN-CONFLICT", "severity": "error",
                                "detail": f"pin {node} shorted between {pin_to_net[node]} and {name}"})
                pin_to_net[node] = name
                if footprints and ref in footprints and pin:
                    if footprints[ref].pad_by_number(pin) is None:
                        out.append({"rule": "ERC-MISSING-PAD", "severity": "error",
                                    "detail": f"net {name} uses {node}, but pad {pin!r} does not exist in {footprints[ref].package}"})
    return out


def check(result: dict, footprints: dict | None = None, strict_values: bool = False) -> list[dict]:
    """Full schematic readability & ERC gate (S-1.1..S-6.4 + ERC)."""
    out: list[dict] = []
    comps = result.get("components", [])
    zones = result.get("zones", [])
    nets = result.get("nets", [])
    wires = result.get("wires", [])
    junctions = result.get("junctions", [])
    power_flags = result.get("power_flags", [])
    texts = result.get("texts", [])
    sheet = result.get("sheet") or {}
    net_font_pt = float(sheet.get("net_font_pt", 9))

    zone_by_name = {z["name"]: z for z in zones}
    comps_by_mod: dict[str, list[dict]] = {}
    for c in comps:
        comps_by_mod.setdefault(c.get("module", ""), []).append(c)

    for z in zones:
        if len(comps_by_mod.get(z["name"], [])) < 1:
            out.append({"rule": "S-1.1", "severity": "error", "detail": f"zone {z['name']} contains 0 components"})

    min_pad_gu = 2.0 / GU_MM - 1e-3
    for c in comps:
        mod = c.get("module")
        z = zone_by_name.get(mod)
        if z is None:
            out.append({"rule": "S-1.2", "severity": "error", "detail": f"{c['refdes']} has no frame for module {mod!r}"})
            continue
        vb = _visual_bbox(c)
        if (vb["x"] < z["x"] - 1e-6 or vb["y"] < z["y"] - 1e-6
                or vb["x"] + vb["w"] > z["x"] + z["w"] + 1e-6 or vb["y"] + vb["h"] > z["y"] + z["h"] + 1e-6):
            out.append({"rule": "S-2.5", "severity": "error", "detail": f"{c['refdes']} full visual bbox exceeds frame {z['name']}"})
        elif (c["x"] - z["x"] < min_pad_gu or c["y"] - z["y"] < min_pad_gu
              or (z["x"] + z["w"]) - (c["x"] + c["w"]) < min_pad_gu
              or (z["y"] + z["h"]) - (c["y"] + c["h"]) < min_pad_gu):
            out.append({"rule": "S-1.3", "severity": "error", "detail": f"{c['refdes']} margin to frame {z['name']} < 2 mm"})

    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            if comps[i].get("page", "Sheet1") == comps[j].get("page", "Sheet1") and _rects_overlap(comps[i], comps[j]):
                out.append({"rule": "S-1.3", "severity": "error", "detail": f"{comps[i]['refdes']} overlaps {comps[j]['refdes']}"})
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            if zones[i].get("page", "Sheet1") == zones[j].get("page", "Sheet1") and _rects_overlap(zones[i], zones[j]):
                out.append({"rule": "S-1.3", "severity": "error", "detail": f"zone {zones[i]['name']} overlaps zone {zones[j]['name']}"})

    for z in zones:
        if z.get("style") and z["style"] != "solid":
            out.append({"rule": "S-1.4", "severity": "error", "detail": f"zone {z['name']} style must be solid"})
        if z.get("fill") and z["fill"] != "none":
            out.append({"rule": "S-1.4", "severity": "error", "detail": f"zone {z['name']} fill must be none"})
        if float(z.get("line_width_mm", 0.15)) > 0.25 + 1e-6:
            out.append({"rule": "S-1.4", "severity": "error", "detail": f"zone {z['name']} line_width_mm > 0.25"})
        if not z.get("title"):
            out.append({"rule": "S-2.1", "severity": "error", "detail": f"zone {z['name']} has no title"})
        else:
            tbox = z.get("title_box")
            if tbox:
                if _rects_overlap(tbox, z):
                    out.append({"rule": "S-2.1", "severity": "error", "detail": f"zone {z['name']} title overlaps frame"})
                gap_mm = (z["y"] - (tbox["y"] + tbox["h"])) * GU_MM
                if gap_mm < -1e-6 or gap_mm > 5.0 + 1e-3:
                    out.append({"rule": "S-2.1", "severity": "error", "detail": f"zone {z['name']} title gap {gap_mm:.2f} mm not in 0..5 mm"})
            tfont = z.get("title_font_pt")
            if tfont is not None and float(tfont) <= net_font_pt:
                out.append({"rule": "S-2.2", "severity": "error", "detail": f"zone {z['name']} title font {tfont}pt <= net font {net_font_pt}pt"})

    if comps and (strict_values or any("value" in c for c in comps)):
        valued = sum(1 for c in comps if str(c.get("value", "")).strip())
        if valued / len(comps) < 0.90:
            missing = [c["refdes"] for c in comps if not str(c.get("value", "")).strip()]
            out.append({"rule": "S-2.3", "severity": "error" if strict_values else "warning",
                        "detail": f"only {valued}/{len(comps)} parts have values; missing: {', '.join(missing)}"})

    for c in comps:
        if c.get("polarized") and not c.get("polarity_mark"):
            out.append({"rule": "S-2.4", "severity": "error", "detail": f"polarized {c['refdes']} missing polarity/PIN1 mark"})

    by_row: dict[float, list[dict]] = {}
    for z in zones:
        by_row.setdefault(round(z["y"], 1), []).append(z)
    for _, rz in by_row.items():
        if len(rz) >= 2:
            ordered_x = sorted(rz, key=lambda item: item["x"])
            ranks = [_flow_key(z["name"])[0] for z in ordered_x]
            if ranks != sorted(ranks):
                out.append({"rule": "S-3.1", "severity": "error",
                            "detail": f"zones out of left-to-right flow: {[z['name'] for z in ordered_x]}"})

    for pf in power_flags:
        k, d = str(pf.get("kind", "")).lower(), str(pf.get("direction", "")).lower()
        if k == "power" and d != "up":
            out.append({"rule": "S-3.2", "severity": "error", "detail": f"power flag {pf.get('net')} must point up"})
        if k == "gnd" and d != "down":
            out.append({"rule": "S-3.2", "severity": "error", "detail": f"ground flag {pf.get('net')} must point down"})

    for w in wires:
        length_gu = math.hypot(w["x2"] - w["x1"], w["y2"] - w["y1"])
        if w.get("cross_zone") and length_gu > CROSS_ZONE_WIRE_MAX_GU + 1e-6:
            out.append({"rule": "S-3.3", "severity": "error",
                        "detail": f"cross-zone wire {w.get('net')} length {length_gu * GU_MM:.1f} mm > 50 mm"})

    pin_sets: dict[tuple[str, ...], str] = {}
    lower_names: dict[str, str] = {}
    for n in nets:
        name = str(n.get("name", ""))
        chk = rules_mod.check_net_name(name)
        if not chk["ok"]:
            out.append({"rule": "S-4.1", "severity": "error", "detail": f"net {name!r}: {chk['detail']}"})
        low = name.lower()
        if low in lower_names and lower_names[low] != name:
            out.append({"rule": "S-4.3", "severity": "error", "detail": f"case-alias net {lower_names[low]!r} vs {name!r}"})
        lower_names[low] = name
        pset = tuple(sorted(str(x) for x in n.get("nodes", [])))
        if len(pset) >= 2 and pset in pin_sets and pin_sets[pset] != name:
            out.append({"rule": "S-4.3", "severity": "error", "detail": f"alias net {name!r} == {pin_sets[pset]!r}"})
        if pset:
            pin_sets[pset] = name

    page_counts: dict[str, int] = {}
    for z in zones:
        pg = z.get("page", "Sheet1")
        page_counts[pg] = page_counts.get(pg, 0) + 1
    for pg, cnt in page_counts.items():
        if cnt > MAX_ZONES_PER_PAGE:
            out.append({"rule": "S-5.1", "severity": "error", "detail": f"page {pg} has {cnt} blocks (max {MAX_ZONES_PER_PAGE})"})

    if sheet and (not str(sheet.get("name", "")).strip() or not str(sheet.get("version", "")).strip()):
        out.append({"rule": "S-5.2", "severity": "error", "detail": "sheet footer missing page name or version"})

    endpoint_counts: dict[tuple[float, float], int] = {}
    junc_set = {(round(j["x"], 3), round(j["y"], 3)) for j in junctions}
    for w in wires:
        x1, y1, x2, y2 = float(w["x1"]), float(w["y1"]), float(w["x2"]), float(w["y2"])
        if abs(x1 - x2) > 1e-6 and abs(y1 - y2) > 1e-6:
            out.append({"rule": "S-6.1", "severity": "error", "detail": f"non-orthogonal wire on {w.get('net')}"})
        for pt in ((round(x1, 3), round(y1, 3)), (round(x2, 3), round(y2, 3))):
            endpoint_counts[pt] = endpoint_counts.get(pt, 0) + 1
        for c in comps:
            if _seg_intersects_rect(x1, y1, x2, y2, c):
                out.append({"rule": "S-6.4", "severity": "error", "detail": f"wire {w.get('net')} crosses body {c['refdes']}"})

    for pt, deg in endpoint_counts.items():
        if deg == 3 and pt not in junc_set:
            out.append({"rule": "S-6.2", "severity": "error", "detail": f"T-junction at {pt} missing junction dot"})
        elif deg >= 4:
            out.append({"rule": "S-6.2", "severity": "error", "detail": f"ambiguous {deg}-way wire cross at {pt}"})

    sw, sh = float(sheet.get("width", 0)), float(sheet.get("height", 0))
    for t in texts:
        for c in comps:
            if _rects_overlap(t, c):
                out.append({"rule": "S-6.3", "severity": "error", "detail": f"text {t.get('text')!r} overlaps {c['refdes']}"})
        for w in wires:
            if _seg_intersects_rect(w["x1"], w["y1"], w["x2"], w["y2"], t):
                out.append({"rule": "S-6.3", "severity": "error", "detail": f"text {t.get('text')!r} overlaps wire {w.get('net')}"})
        if sw > 0 and sh > 0 and (t["x"] < 0 or t["y"] < 0 or t["x"] + t["w"] > sw or t["y"] + t["h"] > sh):
            out.append({"rule": "S-6.3", "severity": "error", "detail": f"text {t.get('text')!r} outside sheet border"})

    out.extend(_check_erc(result, footprints=footprints))
    return out


def correct_schematic(result: dict, footprints: dict | None = None) -> dict:
    """Auto-correct fixable S-1..S-6 violations and return rebuilt schematic + action log."""
    actions: list[str] = []
    comps = result.get("components", [])
    nets = copy.deepcopy(result.get("nets", []))

    seen_low: dict[str, str] = {}
    cleaned_nets = []
    for n in nets:
        orig = str(n.get("name", "")).strip()
        fixed = orig
        if not rules_mod.check_net_name(fixed)["ok"]:
            cand = re.sub(r"[^A-Za-z0-9_+]+", "_", fixed).strip("_").upper()
            if cand and rules_mod.check_net_name(cand)["ok"]:
                actions.append(f"S-4.1 renamed net {orig!r} -> {cand!r}")
                fixed = cand
        low = fixed.lower()
        if low in seen_low and seen_low[low] != fixed:
            actions.append(f"S-4.3 merged case-alias net {fixed!r} into {seen_low[low]!r}")
            for cn in cleaned_nets:
                if cn["name"] == seen_low[low]:
                    cn["nodes"] = sorted(set(cn["nodes"]) | set(n.get("nodes", [])))
            continue
        seen_low[low] = fixed
        cleaned_nets.append({"name": fixed, "nodes": list(n.get("nodes", []))})

    modules = {c["refdes"]: c.get("module", "其他") for c in comps}
    netlist_in = {
        "components": [
            {
                "refdes": c["refdes"], "group": c.get("group", "other"),
                "value": c.get("value", ""),
                "polarized": c.get("polarized", _is_polarized(c)),
                "polarity_mark": True if (c.get("polarized") or _is_polarized(c)) else False,
            }
            for c in comps
        ],
        "nets": cleaned_nets,
    }
    sheet = result.get("sheet") or {}
    rebuilt = layout(netlist_in, modules, page_name=sheet.get("name") or "Sheet1", page_version=sheet.get("version") or "v1.0")
    before_v = check(result, footprints=footprints)
    after_v = check(rebuilt, footprints=footprints)
    if len(before_v) > len(after_v):
        actions.append(f"reflowed schematic: violations reduced {len(before_v)} -> {len(after_v)}")
    rebuilt["correction_actions"] = actions
    rebuilt["violations"] = after_v
    return rebuilt
