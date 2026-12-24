# -*- coding: utf-8 -*-
"""Write a schematic from netlist via EasyEDA Source API and close the M1 netlist->PCB loop.

Strictly aligned to EasyEDA Pro v4.1.123 API remarks:
  1. Uses LIB_Device.batchSearchDevices (CLI recommended) with fallback to search.
  2. Places symbols via sch_SourcePrimitiveComponent.add.
  3. Reads pin geometry via sch_SourcePin.getGeometry WITH schematicName & pageName (fixes PARAM_REQUIRED).
  4. Draws exact orthogonal stub wires outward by pin `side` via sch_SourcePrimitiveWire.add
     (endpoint matches pin coordinate identically — Source API does not snap).
  5. Attaches directional power/GND flags via sch_SourcePrimitiveComponent.addNetFlag (rotation=0:
     POWER up, GND down) or net labels via sch_SourcePrimitiveAttribute.addNetLabel at stub tip.
  6. Awaits sch_SourceDocument.waitForPersistReady AND activates schematic page +
     sch_Document.waitForAllDocsConsistent before reading netlist via
     sch_ManufactureData.getNetlistFile (Protel2 format) + sch_Drc.check(true, false, true).
  7. Binds schematic to PCB via dmt_Board.createBoard (prevents orphan PCB) and pushes
     via pcb_Document.importChanges(schematicUuid, true) (force=true, no modal dialog).
"""
from __future__ import annotations

import json
from pathlib import Path
import re

from . import eda

UNIT_PER_GU = 10
ORIGIN = 2000
STUB = 40  # 4 gu = 40 schematic units (400 mil)
POWER_RE = re.compile(r"^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT)$", re.I)
GND_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS)$", re.I)


def build_script(project_id: str, schematic: str, page: str,
                 comps: list, nets: list, push_to_pcb: bool = True,
                 pcb_name: str = "PCB1") -> str:
    """Render the complete JS script for M1 schematic creation, netlist verification, and PCB push."""
    # Map (refdes, pin) -> net_name
    pin_net_map = {}
    for n in nets:
        nname = str(n.get("name", ""))
        for node in n.get("nodes", []):
            ref, _, pin = str(node).partition(".")
            if ref and pin:
                pin_net_map[f"{ref}.{pin}"] = nname

    return "\n".join([
        "const out = { placed: [], stubs: 0, labels: 0, flags: 0, netlistChars: 0, schDrcErrors: [], pcbImported: false, errors: [] };",
        "async function sleep(ms){ return new Promise(r => setTimeout(r, ms)); }",
        f"const projectId = {json.dumps(project_id, ensure_ascii=False)};",
        f"const schematicName = {json.dumps(schematic, ensure_ascii=False)};",
        f"const pageName = {json.dumps(page, ensure_ascii=False)};",
        f"const comps = {json.dumps(comps, ensure_ascii=False)};",
        f"const pinNetMap = {json.dumps(pin_net_map, ensure_ascii=False)};",
        f"const STUB = {STUB};",
        r"const POWER_RE = /^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT)$/i;",
        r"const GND_RE = /^(GND|AGND|DGND|PGND|VSS)$/i;",
        "",
        "// 1. Resolve devices (prefer CLI-recommended batchSearchDevices, fallback to search)",
        "const devCache = {};",
        "try {",
        "  if (eda.lib_Device && typeof eda.lib_Device.batchSearchDevices === 'function') {",
        "    const terms = Array.from(new Set(comps.map(c => c.device).filter(Boolean)));",
        "    const groups = await eda.lib_Device.batchSearchDevices({ queries: terms.map(q => ({ keyword: q, limit: 1 })) });",
        "    for (const g of (groups || [])) {",
        "      if (g && g.items && g.items.length) devCache[g.keyword || g.query] = g.items[0];",
        "    }",
        "  }",
        "} catch (e) { out.errors.push('batchSearch fallback: ' + String(e && e.message || e)); }",
        "",
        "// 2. Place schematic symbols via Source API",
        "const byRef = {};",
        "for (const c of comps) {",
        "  try {",
        "    let dev = devCache[c.device];",
        "    if (!dev) {",
        "      let devs = null;",
        "      for (let i = 0; i < 10; i++) { try { devs = await eda.lib_Device.search(c.device); break; } catch (e) { await sleep(300); } }",
        "      if (!devs || !devs.length) { out.errors.push(c.refdes + ': device not found (' + c.device + ')'); continue; }",
        "      dev = devs[0];",
        "    }",
        "    const libUuid = dev.libraryUuid || (dev.symbol && dev.symbol.libraryUuid) || '';",
        "    const devName = dev.name || dev.title || c.device;",
        "    const res = await eda.sch_SourcePrimitiveComponent.add({",
        "      projectId, schematicName, pageName, libraryUuid: libUuid, name: devName,",
        "      x: c.x, y: c.y, designator: c.refdes",
        "    });",
        "    if (res && res.ok) { byRef[c.refdes] = res.value; out.placed.push(c.refdes); }",
        "    else { out.errors.push(c.refdes + ': ' + JSON.stringify(res && res.error)); }",
        "  } catch (e) { out.errors.push(c.refdes + ': ' + String(e && e.message || e)); }",
        "}",
        "",
        "// 3. Read exact pin geometry (MUST include schematicName & pageName) and wire stubs + labels/flags",
        "for (const ref of Object.keys(byRef)) {",
        "  const id = byRef[ref].primitiveId || byRef[ref];",
        "  let g = null;",
        "  try {",
        "    g = await eda.sch_SourcePin.getGeometry({ projectId, schematicName, pageName, primitiveId: id });",
        "  } catch (e) { out.errors.push(ref + ' getGeometry: ' + String(e && e.message || e)); continue; }",
        "  const pins = (g && g.ok && Array.isArray(g.value)) ? g.value : [];",
        "  for (const pin of pins) {",
        "    const pnum = String(pin.number || pin.pinNumber || '');",
        "    const net = pinNetMap[ref + '.' + pnum];",
        "    if (!net) continue;",
        "    const px = Number(pin.x), py = Number(pin.y);",
        "    const side = String(pin.side || 'right').toLowerCase();",
        "    let sx = px, sy = py;",
        "    if (side === 'left') sx = px - STUB;",
        "    else if (side === 'right') sx = px + STUB;",
        "    else if (side === 'top') sy = py + STUB;",
        "    else if (side === 'bottom') sy = py - STUB;",
        "    else sx = px + STUB;",
        "    try {",
        "      const wres = await eda.sch_SourcePrimitiveWire.add({",
        "        projectId, schematicName, pageName, line: [[px, py, sx, sy]], net",
        "      });",
        "      if (wres && wres.ok) out.stubs += 1;",
        "      else out.errors.push(ref + '.' + pnum + ' wire: ' + JSON.stringify(wres && wres.error));",
        "      if (GND_RE.test(net)) {",
        "        const fres = await eda.sch_SourcePrimitiveComponent.addNetFlag({",
        "          projectId, schematicName, pageName, type: 'Ground', net, x: sx, y: sy, rotation: 0",
        "        });",
        "        if (fres && fres.ok) out.flags += 1;",
        "      } else if (POWER_RE.test(net)) {",
        "        const fres = await eda.sch_SourcePrimitiveComponent.addNetFlag({",
        "          projectId, schematicName, pageName, type: 'Power', net, x: sx, y: sy, rotation: 0",
        "        });",
        "        if (fres && fres.ok) out.flags += 1;",
        "      } else {",
        "        const lres = await eda.sch_SourcePrimitiveAttribute.addNetLabel({",
        "          projectId, schematicName, pageName, net, x: sx, y: sy, rotation: 0",
        "        });",
        "        if (lres && lres.ok) out.labels += 1;",
        "      }",
        "    } catch (e) { out.errors.push(ref + '.' + pnum + ' net: ' + String(e && e.message || e)); }",
        "  }",
        "}",
        "",
        "// 4. Dual barrier: wait for disk persist AND activate schematic page for canvas consistency",
        "try { out.persist = await eda.sch_SourceDocument.waitForPersistReady({ projectId, timeoutMs: 30000 }); } catch (e) { out.errors.push('waitPersist: ' + String(e)); }",
        "const schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];",
        "const targetSch = schs.find(s => s.name === schematicName) || schs[0];",
        "const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];",
        "const targetPage = pages.find(p => p.name === pageName) || pages[0];",
        "if (targetPage) {",
        "  const tab = await eda.dmt_EditorControl.openDocument(targetPage.uuid);",
        "  await eda.dmt_EditorControl.waitForDocumentReady(tab, 20000);",
        "  await eda.dmt_EditorControl.activateDocument(tab);",
        "  out.consistent = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });",
        "}",
        "",
        "// 5. Read back netlist using non-deprecated getNetlistFile('Protel2') + run schematic DRC",
        "try {",
        "  const nlFile = await eda.sch_ManufactureData.getNetlistFile('netlist.net', 'Protel2');",
        "  const nlText = nlFile ? await nlFile.text() : '';",
        "  out.netlistChars = nlText.length;",
        "  out.netlistPreview = nlText.slice(0, 600);",
        "} catch (e) { out.errors.push('getNetlistFile: ' + String(e && e.message || e)); }",
        "try {",
        "  const drc = await eda.sch_Drc.check(true, false, true);",
        "  out.schDrcErrors = Array.isArray(drc) ? drc.filter(x => x && x.type !== 'warn') : [];",
        "} catch (e) { out.errors.push('schDrc: ' + String(e && e.message || e)); }",
        "",
        "// 6. Optional M1 closure: createBoard binding + importChanges(schematicUuid, true)",
        f"if ({'true' if push_to_pcb else 'false'} && targetSch) {{",
        "  try {",
        f"    const pcbUuid = await eda.dmt_Pcb.createPcb({json.dumps(pcb_name, ensure_ascii=False)});",
        "    await eda.dmt_Project.waitForReady(projectId, 20000);",
        "    if (pcbUuid && eda.dmt_Board && typeof eda.dmt_Board.createBoard === 'function') {",
        "      try { await eda.dmt_Board.createBoard(targetSch.uuid, pcbUuid); } catch (e) {}",
        "      await eda.dmt_Project.waitForReady(projectId, 10000);",
        "    }",
        "    const pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || [];",
        "    const pcbDoc = pcbs.find(p => p.uuid === pcbUuid) || pcbs[0];",
        "    if (pcbDoc) {",
        "      const ptab = await eda.dmt_EditorControl.openDocument(pcbDoc.uuid);",
        "      await eda.dmt_EditorControl.waitForDocumentReady(ptab, 20000);",
        "      await eda.dmt_EditorControl.activateDocument(ptab);",
        "      out.pcbImported = await eda.pcb_Document.importChanges(targetSch.uuid, true);",
        "      const pads = await eda.pcb_PrimitivePad.getAll() || [];",
        "      out.pcbPadsTotal = pads.length;",
        "      out.pcbPadsWithNet = pads.filter(p => p && typeof p.getState_Net === 'function' && p.getState_Net()).length;",
        "      await eda.pcb_Document.save();",
        "    }",
        "  } catch (e) { out.errors.push('pushToPcb: ' + String(e && e.message || e)); }",
        "}",
        "return out;",
    ])


def build(project_id: str, schematic: str, page: str, comps: list, nets: list,
          push_to_pcb: bool = True, pcb_name: str = "PCB1") -> dict:
    session = eda.open_project(headless=True)
    try:
        # The fresh headless session has no project open: the source-layer APIs
        # answer PROJECT_NOT_FOUND until we open it explicitly.
        eda.invoke(
            session,
            'const ok = await eda.dmt_Project.openProject(%s);'
            ' const r = await eda.dmt_Project.waitForReady(%s, 30000);'
            ' return { ok: ok, ready: r };' % (json.dumps(project_id), json.dumps(project_id)),
            timeout_ms=60000,
        )
        return eda.invoke(
            session,
            build_script(project_id, schematic, page, comps, nets, push_to_pcb=push_to_pcb, pcb_name=pcb_name),
            timeout_ms=240000,
        )
    finally:
        eda.close(session)


def plan_to_sch_inputs(plan_or_path: dict | str | Path,
                       start_x: int = ORIGIN, start_y: int = ORIGIN,
                       spacing_x: int = 400, spacing_y: int = 250) -> tuple[list[dict], list[dict]]:
    """Convert a `duxing-pcb/jlceda-schematic-plan/v2` JSON from `duxing_datasheet_pipeline` into (comps, nets).

    Fail-closed: refuses to replicate if `hard_checks_passed` is explicitly False (e.g., INT-003 leak).
    """
    if isinstance(plan_or_path, (str, Path)):
        plan = json.loads(Path(plan_or_path).read_text(encoding="utf-8"))
    else:
        plan = dict(plan_or_path)

    if plan.get("hard_checks_passed") is False:
        raise ValueError(
            f"Refusing to build schematic from {plan.get('part_number', '?')} plan: "
            "hard_checks_passed is False (fix INT-001..003 / ERC / FP violations first)"
        )

    comps: list[dict] = []
    nets: list[dict] = []
    idx = 0
    for act in plan.get("actions", []):
        kind = act.get("action")
        if kind == "place_component":
            comps.append({
                "refdes": act["designator"],
                "device": act.get("lcsc_id") or act.get("mpn") or act["designator"],
                "x": start_x,
                "y": start_y,
                "footprint": act.get("footprint", ""),
            })
            idx += 1
        elif kind == "place_external_component":
            col = (idx - 1) % 4 + 1
            row = (idx - 1) // 4
            comps.append({
                "refdes": act["designator"],
                "device": act.get("lcsc_part_hint") or act.get("value") or act.get("category", "R"),
                "x": start_x + col * spacing_x,
                "y": start_y + row * spacing_y,
                "value": act.get("value", ""),
                "package_hint": act.get("package_hint", ""),
            })
            idx += 1
        elif kind == "connect_net":
            nets.append({
                "name": act["net_name"],
                "net_class": act.get("net_class", "signal"),
                "nodes": list(act.get("pins", [])),
            })
    return comps, nets
