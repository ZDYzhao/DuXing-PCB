# -*- coding: utf-8 -*-
"""Schematic layout: modules with frames, titles, and non-overlapping parts.

Units are schematic grid units (gu): 1 gu = 0.1 inch = 2.54 mm.

Rules enforced here (docs/rules-schematic.md):
  S-1.1  every functional block gets its own frame with a title
  S-2.1  parts inside a block must not overlap each other
  S-2.2  parts must stay inside their frame with padding
  S-2.5  frames must not overlap (full visual bounds)
"""
from __future__ import annotations

DEFAULT_SIZES = {"connector": (6, 4), "power": (5, 4), "mcu": (8, 7), "other": (3, 2)}
PAD = 3          # gu between a part and its frame
GAP = 2          # gu between parts
TITLE_H = 3      # gu reserved for the block title
ZONE_GAP = 6     # gu between frames
MAX_WIDTH = 120  # gu before wrapping to a new row


def _size(group: str) -> tuple:
    return DEFAULT_SIZES.get(group, DEFAULT_SIZES["other"])


def layout(netlist: dict, modules: dict, columns: int = 2) -> dict:
    """Place every part into its module frame; modules tile left-to-right."""
    parts = netlist.get("components", [])
    by_module = {}
    for p in parts:
        mod = modules.get(p["refdes"], "其他")
        by_module.setdefault(mod, []).append(p)

    specs = []
    for name in sorted(by_module):
        members = sorted(by_module[name], key=lambda p: p["refdes"])
        n = len(members)
        cols = 1 if n <= 2 else 2
        rows = (n + cols - 1) // cols
        cell_w = max(_size(p.get("group", "other"))[0] for p in members) + GAP
        cell_h = max(_size(p.get("group", "other"))[1] for p in members) + GAP
        specs.append({"name": name, "members": members, "cols": cols,
                      "cell_w": cell_w, "cell_h": cell_h,
                      "w": cols * cell_w - GAP + 2 * PAD,
                      "h": rows * cell_h - GAP + 2 * PAD + TITLE_H})

    zones, placed = [], []
    x, y, row_h = 0.0, 0.0, 0.0
    for z in specs:
        if x + z["w"] > MAX_WIDTH and x > 0:
            x, y, row_h = 0.0, y + row_h + ZONE_GAP, 0.0
        zones.append({"name": z["name"], "x": x, "y": y, "w": z["w"], "h": z["h"],
                      "title": z["name"]})
        for i, p in enumerate(z["members"]):
            r, c = divmod(i, z["cols"])
            w, h = _size(p.get("group", "other"))
            placed.append({"refdes": p["refdes"], "module": z["name"],
                           "x": x + PAD + c * z["cell_w"],
                           "y": y + TITLE_H + PAD + r * z["cell_h"],
                           "w": w, "h": h})
        x += z["w"] + ZONE_GAP
        row_h = max(row_h, z["h"])
    return {"zones": zones, "components": placed, "unit": "gu"}


def _overlap(a, b) -> bool:
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or
                a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


def check(result: dict) -> list:
    """Readability gate: returns violations (empty list means pass)."""
    out = []
    comps, zones = result["components"], result["zones"]
    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            if _overlap(comps[i], comps[j]):
                out.append({"rule": "S-2.1", "detail": comps[i]["refdes"] + " overlaps " + comps[j]["refdes"]})
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            if _overlap(zones[i], zones[j]):
                out.append({"rule": "S-2.5", "detail": "zone " + zones[i]["name"] + " overlaps " + zones[j]["name"]})
    zone_by_name = {z["name"]: z for z in zones}
    for c in comps:
        z = zone_by_name.get(c["module"])
        if z is None:
            out.append({"rule": "S-1.1", "detail": c["refdes"] + " has no frame"})
            continue
        if (c["x"] < z["x"] or c["y"] < z["y"] or c["x"] + c["w"] > z["x"] + z["w"]
                or c["y"] + c["h"] > z["y"] + z["h"]):
            out.append({"rule": "S-2.2", "detail": c["refdes"] + " outside frame " + z["name"]})
    for z in zones:
        if not z.get("title"):
            out.append({"rule": "S-1.1", "detail": "zone " + z["name"] + " has no title"})
    return out