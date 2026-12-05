# -*- coding: utf-8 -*-
"""Footprint model v2 - exact geometry from lib_Footprint.getGeometry.

Everything here is measured, not estimated:
  * fullBBox  -> the footprint extent (pads included) used for collision
  * bodyBBox  -> the body outline
  * pads[]    -> centre, size, shape, layer

All values in mm. The origin is the library origin; bbox offsets are kept so
placement can go from a bounding-box corner back to absolute pad positions
without assuming symmetry.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

FOOTPRINT_DIR = "元器件的封装和模型"
MIL_MM = 0.0254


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
    layer: int = 1


@dataclass
class Footprint:
    refdes: str
    device: str
    package: str
    bbox_min_x: float
    bbox_min_y: float
    bbox_w: float
    bbox_h: float
    body_min_x: float = 0.0
    body_min_y: float = 0.0
    body_w: float = 0.0
    body_h: float = 0.0
    pads: list = field(default_factory=list)

    @property
    def courtyard_w(self) -> float:
        return self.bbox_w

    @property
    def courtyard_h(self) -> float:
        return self.bbox_h

    def pad_by_number(self, number: str):
        for p in self.pads:
            if str(p.number) == str(number):
                return p
        return None

    def absolute_pads(self, left: float, top: float, rotation: float = 0.0) -> list:
        """Pad centres when the footprint bbox top-left sits at (left, top)."""
        rad = math.radians(rotation)
        out = []
        for p in self.pads:
            oy = p.y - self.bbox_min_y
            ox = p.x - self.bbox_min_x
            if rotation:
                ox, oy = ox * math.cos(rad) - oy * math.sin(rad), ox * math.sin(rad) + oy * math.cos(rad)
            out.append({"number": str(p.number), "x": left + ox, "y": top + oy,
                        "w": p.w, "h": p.h, "layer": p.layer})
        return out


def load_footprint(path: str | Path) -> Footprint:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("refdes", "device", "package", "bbox", "pads"):
        if key not in d:
            raise FootprintError("%s: missing %s" % (path, key))
    bb = d["bbox"]
    body = d.get("body") or {}
    pads = [Pad(str(p["number"]), float(p["x"]), float(p["y"]), float(p["w"]),
                float(p["h"]), p.get("shape", "rect"), int(p.get("layer", 1)))
            for p in d["pads"]]
    if not pads:
        raise FootprintError("%s: no pads" % path)
    return Footprint(d["refdes"], d["device"], d["package"],
                     float(bb["minX"]), float(bb["minY"]), float(bb["w"]), float(bb["h"]),
                     float(body.get("minX", 0.0)), float(body.get("minY", 0.0)),
                     float(body.get("w", 0.0)), float(body.get("h", 0.0)), pads)


def load_project_footprints(project: str | Path) -> dict:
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
    out = d / ("%s-%s.json" % (fp.refdes, fp.package.replace("/", "_")))
    payload = {
        "refdes": fp.refdes, "device": fp.device, "package": fp.package,
        "bbox": {"minX": fp.bbox_min_x, "minY": fp.bbox_min_y, "w": fp.bbox_w, "h": fp.bbox_h},
        "body": {"minX": fp.body_min_x, "minY": fp.body_min_y, "w": fp.body_w, "h": fp.body_h},
        "pads": [{"number": p.number, "x": p.x, "y": p.y, "w": p.w, "h": p.h,
                  "shape": p.shape, "layer": p.layer} for p in fp.pads],
    }
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=1))
    return out
