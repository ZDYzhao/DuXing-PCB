# -*- coding: utf-8 -*-
"""Export exact footprint geometry with lib_Footprint.getGeometry.

getGeometry(footprintUuid, libraryUuid) returns bodyBBox / fullBBox / pads[] with
positions and sizes in mil - measured data, no approximation and no scratch PCB.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import eda
from .footprint import FOOTPRINT_DIR, MIL_MM, Footprint, Pad, save_footprint


def export_script(specs: list) -> str:
    return "\n".join([
        "const out = { items: [], errors: [] };",
        "async function sleep(ms){return new Promise(r=>setTimeout(r,ms));}",
        "const specs = %s;" % json.dumps(specs, ensure_ascii=False),
        "for (const s of specs) {",
        "  try {",
        "    let devs=null;",
        "    for (let i=0;i<20;i++){ try{devs=await eda.lib_Device.search(s.device); break;} catch(e){ await sleep(400);} }",
        "    if (!devs || !devs.length) { out.errors.push(s.refdes + \": device not found\"); continue; }",
        "    const dev = devs[0];",
        "    const geo = await eda.lib_Footprint.getGeometry(dev.footprintUuid, dev.libraryUuid);",
        "    if (!geo) { out.errors.push(s.refdes + \": no geometry\"); continue; }",
        "    out.items.push({ refdes: s.refdes, device: dev.name || s.device,",
        "      package: String(dev.footprintName || \"\"), bodyBBox: geo.bodyBBox,",
        "      fullBBox: geo.fullBBox, pads: geo.pads });",
        "  } catch (e) { out.errors.push(s.refdes + \": \" + String((e&&e.message)||e)); }",
        "}",
        "return out;",
    ])


def _mm(v: float) -> float:
    return round(float(v) * MIL_MM, 4)


def export_footprints(project: str | Path, specs: list) -> dict:
    session = eda.open_project(headless=True)
    try:
        res = eda.invoke(session, export_script(specs), timeout_ms=180000)
    finally:
        eda.close(session)
    out_dir = Path(project) / FOOTPRINT_DIR
    written, skipped = [], []
    for item in res.get("items", []):
        pads = [Pad(str(p["padNumber"]), _mm(p["x"]), _mm(p["y"]), _mm(p["width"]),
                    _mm(p["height"]), str(p.get("shape", "rect")).lower(),
                    int((p.get("layerIds") or [1])[0]))
                for p in item["pads"]]
        if not pads:
            skipped.append(item["refdes"])
            continue
        bb, body = item["fullBBox"], item.get("bodyBBox") or {}
        fp = Footprint(item["refdes"], item["device"], item["package"] or "unknown",
                       _mm(bb["minX"]), _mm(bb["minY"]), _mm(bb["maxX"] - bb["minX"]),
                       _mm(bb["maxY"] - bb["minY"]),
                       _mm(body.get("minX", 0.0)), _mm(body.get("minY", 0.0)),
                       _mm(body.get("maxX", 0) - body.get("minX", 0)),
                       _mm(body.get("maxY", 0) - body.get("minY", 0)), pads)
        written.append(save_footprint(fp, out_dir).name)
    return {"written": written, "skipped": skipped, "errors": res.get("errors", [])}
