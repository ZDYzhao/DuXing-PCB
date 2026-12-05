# -*- coding: utf-8 -*-
"""Write a schematic from the netlist: symbols, stub wires and net labels.

Uses the Source layer (writes project data directly, no canvas needed):
  sch_SourcePrimitiveComponent.add  - place a symbol
  sch_SourcePin.getGeometry         - exact pin connection points
  sch_SourcePrimitiveWire.add       - stub outward from the pin
  sch_SourcePrimitiveAttribute.addNetLabel - attach the net name at the stub end
"""
from __future__ import annotations

import json

from . import eda

UNIT_PER_GU = 10      # schematic unit is 10 mil, layout unit is 100 mil
ORIGIN = 2000         # keep coordinates positive
STUB = 60             # stub length in schematic units (6 gu)


def build_script(project_id: str, schematic: str, page: str, comps: list, nets: list) -> str:
    return "\n".join([
        "const out = { placed: [], stubs: 0, labels: 0, errors: [] };",
        "async function sleep(ms){return new Promise(r=>setTimeout(r,ms));}",
        "const comps = %s;" % json.dumps(comps, ensure_ascii=False),
        "const nets = %s;" % json.dumps(nets, ensure_ascii=False),
        "const byRef = {};",
        "for (const c of comps) {",
        "  try {",
        "    let devs = null;",
        "    for (let i = 0; i < 10; i++) { try { devs = await eda.lib_Device.search(c.device); break; } catch(e){ await sleep(300); } }",
        "    if (!devs || !devs.length) { out.errors.push(c.refdes + \": device not found\"); continue; }",
        "    const dev = devs[0];",
        "    const res = await eda.sch_SourcePrimitiveComponent.add({",
        "      projectId: %s, schematicName: %s, pageName: %s," % (json.dumps(project_id), json.dumps(schematic), json.dumps(page)),
        "      libraryUuid: dev.libraryUuid, name: dev.name, x: c.x, y: c.y, designator: c.refdes });",
        "    if (res && res.ok) { byRef[c.refdes] = res.value; out.placed.push(c.refdes); }",
        "    else { out.errors.push(c.refdes + \": \" + JSON.stringify(res && res.error)); }",
        "  } catch (e) { out.errors.push(c.refdes + \": \" + String((e&&e.message)||e)); }",
        "}",
        "await sleep(800);",
        "for (const ref of Object.keys(byRef)) {",
        "  const id = byRef[ref].primitiveId || byRef[ref];",
        "  try {",
        "    const g = await eda.sch_SourcePin.getGeometry({ projectId: %s, primitiveId: id });" % json.dumps(project_id),
        "    byRef[ref] = { id: id, pins: (g && g.ok ? g.value : []) };",
        "  } catch (e) { out.errors.push(ref + \" pins: \" + String((e&&e.message)||e)); }",
        "}",
        "out.pinSample = JSON.stringify((byRef[Object.keys(byRef)[0]] || {}).pins || []).slice(0, 400);",
        "return out;",
    ])


def build(project_id: str, schematic: str, page: str, comps: list, nets: list) -> dict:
    session = eda.open_project(headless=True)
    try:
        return eda.invoke(session, build_script(project_id, schematic, page, comps, nets), timeout_ms=240000)
    finally:
        eda.close(session)
