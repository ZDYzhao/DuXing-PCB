# -*- coding: utf-8 -*-
"""Export footprints from the EasyEDA library into project JSON.

Why not lib_Footprint.get: it returns metadata only (libraryType/uuid/name),
no pad geometry. Pads are only materialised when a component is placed, so the
exporter places each device in a scratch PCB, reads PCB_PrimitivePad.getAll(),
and converts mil -> mm relative to the component origin.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import eda
from .footprint import FOOTPRINT_DIR, Footprint, Pad, save_footprint

MIL_MM = 0.0254


def export_script(specs: list, spacing_mm: float = 60.0) -> str:
    """specs: [{"refdes": "U1", "device": "NE555"}]; returns JS."""
    rows = []
    for i, s in enumerate(specs):
        x = int((10 + i * spacing_mm) / MIL_MM)
        y = int(10 / MIL_MM)
        rows.append({"refdes": s["refdes"], "device": s["device"], "x": x, "y": y})
    spec_json = json.dumps(rows, ensure_ascii=False)
    return "\n".join([
        "const out = { placed: [], errors: [] };",
        "async function sleep(ms){return new Promise(r=>setTimeout(r,ms));}",
        "const specs = %s;" % spec_json,
        "try {",
        "  const uuid = await eda.dmt_Project.createProject(\"DUXING-TEST-fpexport-\" + Date.now());",
        "  await eda.dmt_Project.openProject(uuid);",
        "  await eda.dmt_Pcb.createPcb(\"PCB1\");",
        "  await eda.dmt_Project.waitForReady(uuid, 30000);",
        "  let pcbs=null; for(let i=0;i<40;i++){pcbs=await eda.dmt_Pcb.getAllPcbsInfo(); if(pcbs&&pcbs.length)break; await sleep(300);}",
        "  if (!pcbs || !pcbs.length) throw new Error(\"no pcb document after createPcb\");",
        "  const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);",
        "  try { await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000); } catch(e){}",
        "  await eda.dmt_EditorControl.activateDocument(tab);",
        "  for (const s of specs) {",
        "    try {",
        "      let devs=null; for(let i=0;i<15;i++){ try{devs=await eda.lib_Device.search(s.device);break;}catch(e){await sleep(400);} }",
        "      if (!devs || !devs.length) { out.errors.push(s.refdes + \": device not found\"); continue; }",
        "      const dev = devs[0];",
        "      const comp = await eda.pcb_PrimitiveComponent.create(dev, 1, s.x, s.y, 0);",
        "      await sleep(200);",
        "      await sleep(300);",
        "      const all = await eda.pcb_PrimitivePad.getAll() || [];",
        "      const near = all.filter(function(p){",
        "        const dx = Math.abs(p.getState_X() - s.x), dy = Math.abs(p.getState_Y() - s.y);",
        "        return dx < 1000 && dy < 1000;",
        "      });",
        "      const pads = near.map(function(p){ return { number: String(p.getState_PadNumber()),",
        "        x: p.getState_X() - s.x, y: p.getState_Y() - s.y }; });",
        "      out.placed.push({ refdes: s.refdes, device: s.device, package: String(dev.footprintName || ''),",
        "                        manufacturer: String(dev.manufacturerId || ''), pads: pads });",
        "    } catch (e) { out.errors.push(s.refdes + \": \" + String((e&&e.message)||e)); }",
        "  }",
        "} catch (e) { out.fatal = String((e&&e.message)||e); }",
        "return out;",
    ])


def mil_to_mm(v: float) -> float:
    return round(float(v) * MIL_MM, 3)


def export_footprints(project: str | Path, specs: list, spacing_mm: float = 60.0) -> dict:
    """Place devices in a scratch board, read pads, write <project>/元器件的封装和模型."""
    session = eda.open_project(headless=True)
    try:
        res = eda.invoke(session, export_script(specs, spacing_mm), timeout_ms=240000)
    finally:
        eda.close(session)
    out_dir = Path(project) / FOOTPRINT_DIR
    written, skipped = [], []
    for item in res.get("placed", []):
        pads = [Pad(p["number"], mil_to_mm(p["x"]), mil_to_mm(p["y"]), 0.6, 0.3) for p in item["pads"]]
        if not pads:
            skipped.append(item["refdes"])
            continue
        xs = [p.x for p in pads]
        ys = [p.y for p in pads]
        bw = max(xs) - min(xs) + 1.0
        bh = max(ys) - min(ys) + 0.6
        fp = Footprint(item["refdes"], item["device"], item["package"] or "unknown",
                       round(bw, 2), round(bh, 2), round(bw + 0.8, 2), round(bh + 0.8, 2), pads)
        written.append(str(save_footprint(fp, out_dir).name))
    return {"written": written, "skipped": skipped, "errors": res.get("errors", []),
            "fatal": res.get("fatal")}