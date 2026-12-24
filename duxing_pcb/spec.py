# -*- coding: utf-8 -*-
"""Design contract primitives."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._io import atomic_write_json

PHYSICAL_FIELDS = {
    "size_mm": "Board outline size, WxH in mm (e.g. 35x25)",
    "layers": "Layer count: 2, 4 or 6",
    "mounting_holes": "Mounting holes, counts and diameters (e.g. 4x3.2, or '0' for none)",
    "shape": "Board shape: rect | round | custom",
    "thickness_mm": "Board thickness in mm (default 1.6)",
    "connector_faces": "Where the connector faces, e.g. usb-c=left",
}
DEFAULTS = {"shape": "rect", "thickness_mm": 1.6}
VALID_LAYERS = (2, 4, 6)
VALID_SHAPES = ("rect", "round", "custom")


class BriefError(ValueError):
    def __init__(self, field_name: str, problem: str, fix: str):
        self.field_name = field_name
        self.problem = problem
        self.fix = fix
        super().__init__(f"{field_name}: {problem} | fix: {fix}")


def parse_size(raw: Any) -> tuple[float, float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            wv, hv = float(raw[0]), float(raw[1])
        except (TypeError, ValueError):
            raise BriefError("size_mm", f"non numeric {raw!r}", "use WxH such as 35x25")
        if wv <= 0 or hv <= 0:
            raise BriefError("size_mm", "size must be positive", "use WxH such as 35x25")
        return wv, hv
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


def parse_shape(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val not in VALID_SHAPES:
        raise BriefError("shape", f"unsupported board shape {raw!r}", "use one of: rect, round, custom")
    return val


def parse_thickness(raw: Any) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise BriefError("thickness_mm", f"non numeric thickness {raw!r}", "use a positive number in mm such as 1.6")
    if val <= 0 or val > 10.0:
        raise BriefError("thickness_mm", f"out-of-range thickness {val} mm", "use standard PCB thickness (0.4..3.2 mm)")
    return val


def parse_holes(raw: Any) -> list[dict]:
    if isinstance(raw, list):
        out = []
        for g in raw:
            if not isinstance(g, dict) or "count" not in g or "diameter_mm" not in g:
                raise BriefError("mounting_holes", f"invalid hole entry {g!r}", "use NxD, e.g. 4x3.2")
            cnt, dia = int(g["count"]), float(g["diameter_mm"])
            if cnt <= 0 or dia <= 0:
                raise BriefError("mounting_holes", "count and diameter must be positive", "use NxD, e.g. 4x3.2")
            out.append({"count": cnt, "diameter_mm": dia})
        return out
    cleaned = str(raw).strip().lower().replace(" ", "")
    if cleaned in ("0", "none", "no", "无"):
        return []
    groups = []
    for chunk in cleaned.split(","):
        if not chunk:
            continue
        if "x" not in chunk:
            raise BriefError("mounting_holes", f"cannot parse {chunk!r}", "use NxD, e.g. 4x3.2, or '0' for none")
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


def parse_connector_faces(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not raw:
        return out
    if isinstance(raw, dict):
        return {str(k).strip().lower(): str(v).strip().lower() for k, v in raw.items()}
    for item in str(raw).split(","):
        item = item.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        side = v.strip().lower()
        if side in ("left", "right", "top", "bottom"):
            out[k.strip().lower()] = side
    return out


def build_brief(answers: dict[str, Any]) -> dict:
    missing = [k for k in PHYSICAL_FIELDS if k not in answers]
    if missing:
        raise BriefError(missing[0], "required physical attribute missing",
                         f"answer {', '.join(missing)} before any schematic work")
    brief = {
        "size_mm": list(parse_size(answers["size_mm"])),
        "layers": parse_layers(answers["layers"]),
        "mounting_holes": parse_holes(answers["mounting_holes"]),
        "shape": parse_shape(answers.get("shape", DEFAULTS["shape"])),
        "thickness_mm": parse_thickness(answers.get("thickness_mm", DEFAULTS["thickness_mm"])),
        "connector_faces": str(answers.get("connector_faces", "")),
    }
    w, h = brief["size_mm"]
    if w > 400 or h > 400:
        raise BriefError("size_mm", f"{w}x{h} exceeds 400 mm jlcpcb-friendly range",
                         "split the board or confirm the size with the fab")
    return brief


def diff_brief(before: dict, after: dict) -> list[str]:
    out = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            out.append(f"{key}: {before.get(key)!r} -> {after.get(key)!r}")
    return out


def save_brief(brief: dict, path: str | Path) -> Path:
    return atomic_write_json(path, brief, indent=2)


def load_brief(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
