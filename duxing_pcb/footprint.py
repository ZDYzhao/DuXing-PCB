# -*- coding: utf-8 -*-
"""Footprint model: the real geometry a part has on the board.

Placement and routing must not think in rectangles: a part is its body plus its
pads, and routing connects pads, not centres. Footprints live next to the
project under 元器件的封装和模型/, one JSON per refdes, so the same data is used
by the placer, the router and the human review artefacts.

Schema (all lengths in mm, pad x/y relative to the part origin = body centre):
  {
    "refdes": "U1", "device": "NE555DR", "package": "SOIC-8",
    "body": {"w": 4.9, "h": 3.9},
    "courtyard": {"w": 6.2, "h": 5.2},
    "pads": [{"number": "1", "x": -2.7, "y": -1.905, "w": 1.5, "h": 0.6,
              "shape": "rect", "net": ""}]
  }
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

FOOTPRINT_DIR = "元器件的封装和模型"


class FootprintError(ValueError):
    pass


@dataclass
class Pad:
    number: str
    x: float
    y: float
    w: float
    h: float
    shape: str = "rect"
    net: str = ""


@dataclass
class Footprint:
    refdes: str
    device: str
    package: str
    body_w: float
    body_h: float
    courtyard_w: float
    courtyard_h: float
    pads: list = field(default_factory=list)

    def pad_by_number(self, number: str):
        for p in self.pads:
            if str(p.number) == str(number):
                return p
        return None

    def absolute_pads(self, x: float, y: float, rotation: float = 0.0) -> list:
        """Pad centres in board coordinates for a part placed at (x, y) = body centre."""
        rad = math.radians(rotation)
        out = []
        for p in self.pads:
            dx, dy = p.x, p.y
            if rotation:
                dx, dy = dx * math.cos(rad) - dy * math.sin(rad), dx * math.sin(rad) + dy * math.cos(rad)
            out.append({"number": str(p.number), "x": x + dx, "y": y + dy,
                        "w": p.w, "h": p.h, "net": p.net})
        return out


def load_footprint(path: str | Path) -> Footprint:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("refdes", "device", "package", "body", "pads"):
        if key not in data:
            raise FootprintError("%s: missing %s" % (path, key))
    body = data["body"]
    cy = data.get("courtyard") or {"w": body["w"] + 0.6, "h": body["h"] + 0.6}
    pads = [Pad(str(p["number"]), float(p["x"]), float(p["y"]), float(p["w"]),
                float(p["h"]), p.get("shape", "rect"), p.get("net", ""))
            for p in data["pads"]]
    if not pads:
        raise FootprintError("%s: no pads" % path)
    # Real footprints (USB-C shells, shields) legitimately repeat pad numbers;
    # pad_by_number returns the first match, and routing uses exact coordinates
    # whenever the netlist pin maps to a single pad.
    return Footprint(data["refdes"], data["device"], data["package"], float(body["w"]),
                     float(body["h"]), float(cy["w"]), float(cy["h"]), pads)


def load_project_footprints(project: str | Path) -> dict:
    """All footprints in <project>/元器件的封装和模型/*.json keyed by refdes."""
    d = Path(project) / FOOTPRINT_DIR
    out = {}
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.json")):
        fp = load_footprint(p)
        out[fp.refdes] = fp
    return out


def save_footprint(fp: Footprint, directory: str | Path) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    out = d / ("%s-%s.json" % (fp.refdes, fp.package))
    payload = {"refdes": fp.refdes, "device": fp.device, "package": fp.package,
               "body": {"w": fp.body_w, "h": fp.body_h},
               "courtyard": {"w": fp.courtyard_w, "h": fp.courtyard_h},
               "pads": [{"number": p.number, "x": p.x, "y": p.y, "w": p.w, "h": p.h,
                         "shape": p.shape, "net": p.net} for p in fp.pads]}
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=1))
    return out
