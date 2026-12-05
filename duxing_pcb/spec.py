# -*- coding: utf-8 -*-
"""Design contract primitives.

The contract is the authority: everything the agent later does (part choice,
schematic, layout, checks) is validated against it. JSON is used so the file
stays diffable and dependency-free; a YAML mirror can be added later without
changing the semantics.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


PHYSICAL_FIELDS = {
    "size_mm": "Board outline size, WxH in mm (e.g. 35x25)",
    "layers": "Layer count: 2, 4 or 6",
    "mounting_holes": "Mounting holes, counts and diameters (e.g. 4x3.2)",
    "shape": "Board shape: rect | round | custom",
    "thickness_mm": "Board thickness in mm (default 1.6)",
    "connector_faces": "Where the connector faces, e.g. usb-c=left",
}

DEFAULTS = {
    "shape": "rect",
    "thickness_mm": 1.6,
}

VALID_LAYERS = (2, 4, 6)


class BriefError(ValueError):
    """Raised when a physical attribute is missing or malformed."""

    def __init__(self, field_name: str, problem: str, fix: str):
        self.field_name = field_name
        self.problem = problem
        self.fix = fix
        super().__init__(f"{field_name}: {problem} | fix: {fix}")


def parse_size(raw: str) -> tuple[float, float]:
    txt = str(raw).lower().replace(" ", "").replace("*", "x")
    if "x" not in txt:
        raise BriefError("size_mm", f"cannot parse {raw!r}", "use WxH such as 35x25")
    w, h = txt.split("x", 1)
    try:
        wv, hv = float(w), float(h)
    except ValueError:
        raise BriefError("size_mm", f"non numeric {raw!r}", "use WxH such as 35x25")
    if wv <= 0 or hv <= 0:
        raise BriefError("size_mm", "size must be positive", "use WxH such as 35x25")
    return wv, hv


def parse_layers(raw: Any) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise BriefError("layers", f"not an integer: {raw!r}", "use 2, 4 or 6")
    if n not in VALID_LAYERS:
        raise BriefError("layers", f"unsupported layer count {n}", "use 2, 4 or 6")
    return n


def parse_holes(raw: str) -> list[dict]:
    """Parse '4x3.2' or '2x2.2,2x3.2' into a list of hole groups."""
    groups = []
    for chunk in str(raw).replace(" ", "").split(","):
        if not chunk:
            continue
        if "x" not in chunk:
            raise BriefError("mounting_holes", f"cannot parse {chunk!r}", "use NxD, e.g. 4x3.2")
        n, d = chunk.split("x", 1)
        try:
            count, dia = int(n), float(d)
        except ValueError:
            raise BriefError("mounting_holes", f"cannot parse {chunk!r}", "use NxD, e.g. 4x3.2")
        if count <= 0 or dia <= 0:
            raise BriefError("mounting_holes", "count and diameter must be positive", "use NxD, e.g. 4x3.2")
        groups.append({"count": count, "diameter_mm": dia})
    if not groups:
        raise BriefError("mounting_holes", "no hole group given", "use NxD, or '0' when the board has none")
    return groups


def build_brief(answers: dict[str, Any]) -> dict:
    """Validate raw answers and return a normalised brief."""
    missing = [k for k in PHYSICAL_FIELDS if k not in answers]
    if missing:
        raise BriefError(missing[0], "required physical attribute missing",
                         f"answer {', '.join(missing)} before any schematic work")
    brief = {
        "size_mm": list(parse_size(answers["size_mm"])),
        "layers": parse_layers(answers["layers"]),
        "mounting_holes": parse_holes(answers["mounting_holes"]),
        "shape": str(answers.get("shape", DEFAULTS["shape"])),
        "thickness_mm": float(answers.get("thickness_mm", DEFAULTS["thickness_mm"])),
        "connector_faces": str(answers.get("connector_faces", "")),
    }
    w, h = brief["size_mm"]
    if w > 400 or h > 400:
        raise BriefError("size_mm", f"{w}x{h} exceeds 400 mm jlcpcb-friendly range",
                         "split the board or confirm the size with the fab")
    return brief


def diff_brief(before: dict, after: dict) -> list[str]:
    """Return human-readable differences, used for the pre-PCB re-confirmation."""
    out = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            out.append(f"{key}: {before.get(key)!r} -> {after.get(key)!r}")
    return out


def save_brief(brief: dict, path: str | Path) -> Path:
    p = Path(path)
    with p.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(brief, ensure_ascii=False, indent=2))
    return p


def load_brief(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
