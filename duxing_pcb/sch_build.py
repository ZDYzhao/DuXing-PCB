# -*- coding: utf-8 -*-
"""Write a schematic from netlist via EasyEDA Source API and close the M1 netlist->PCB loop."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from . import builder, eda, schematic

UNIT_PER_GU = 20
ORIGIN = 2000
STUB = 40
POWER_RE = re.compile(r"^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT)$", re.I)
GND_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS)$", re.I)


def hydrate_sch_components(
    netlist: dict[str, Any],
    bom: list[dict[str, Any]] | None = None,
    sch_layout: dict[str, Any] | None = None,
    origin: int = ORIGIN,
    unit_per_gu: int = UNIT_PER_GU,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw_comps = list(netlist.get("components", []))
    nets = list(netlist.get("nets", []))
    expected_pins: dict[str, list[str]] = {}
    for n in nets:
        for node in n.get("nodes", []):
            ref, _, pin = str(node).partition(".")
            if ref and pin:
                expected_pins.setdefault(ref, [])
                if pin not in expected_pins[ref]:
                    expected_pins[ref].append(pin)

    bom_by_ref = {str(r.get("refdes", "")).strip(): r for r in (bom or []) if str(r.get("refdes", "")).strip()}
    need_xy = any(c.get("x") is None or c.get("y") is None for c in raw_comps)
    layout_by_ref: dict[str, dict[str, Any]] = {}
    if need_xy:
        lay = sch_layout
        if lay is None:
            mods = {str(c.get("refdes", "")): str(c.get("module") or c.get("group") or "其他") for c in raw_comps if c.get("refdes")}
            lay = schematic.layout(netlist, mods)
        for lc in (lay or {}).get("components", []):
            ref = str(lc.get("refdes", "")).strip()
            if ref:
                layout_by_ref[ref] = lc

    hydrated: list[dict[str, Any]] = []
    for idx, c in enumerate(raw_comps):
        ref = str(c.get("refdes", "")).strip()
        if not ref:
            raise ValueError(f"component at index {idx} missing refdes")
        if c.get("x") is not None and c.get("y") is not None:
            sx, sy = int(round(float(c["x"]))), int(round(float(c["y"])))
        elif ref in layout_by_ref:
            lc = layout_by_ref[ref]
            sx = int(round(float(lc["x"]) * unit_per_gu + origin))
            sy = int(round(float(lc["y"]) * unit_per_gu + origin))
        else:
            sx, sy = origin + (idx % 4) * 400, origin + (idx // 4) * 300

        b = bom_by_ref.get(ref, {})
        cand_raw = []
        for val in (c.get("device"), *(c.get("device_candidates") or []), b.get("lcsc"), b.get("device"), b.get("part"), c.get("value")):
            s = str(val or "").strip()
            if s and s not in cand_raw:
                cand_raw.append(s)
        if not cand_raw:
            raise ValueError(f"component {ref} has no device/part/value; provide bom.json or explicit 'device' in netlist.json")

        item = dict(c)
        item.update({"refdes": ref, "x": sx, "y": sy, "device": cand_raw[0], "device_candidates": cand_raw, "expected_pins": expected_pins.get(ref, [])})
        hydrated.append(item)
    return hydrated, nets


def build_script(
    project_id: str | None,
    schematic_name: str,
    page_name: str = "P1",
    comps: list[dict[str, Any]] = (),
    nets: list[dict[str, Any]] = (),
    push_to_pcb: bool = True,
    pcb_name: str = "PCB1",
    create_project_name: str | None = None,
) -> str:
    for idx, c in enumerate(comps):
        ref = str(c.get("refdes") or f"comp[{idx}]")
        if not str(c.get("device") or "").strip():
            raise ValueError(f"{ref}: missing device (refusing to call lib_Device.search(undefined))")
        if c.get("x") is None or c.get("y") is None:
            raise ValueError(f"{ref}: missing schematic x/y coordinates")

    pin_net_map: dict[str, str] = {}
    for n in nets:
        nname = str(n.get("name", ""))
        for node in n.get("nodes", []):
            ref, _, pin = str(node).partition(".")
            if ref and pin:
                pin_net_map[f"{ref}.{pin}"] = nname

    lines = [
        "const out = { projectId: null, projectName: null, schematicName: null, pageName: null, placed: [], resolvedDevices: {}, pinDiagnostics: {}, stubs: 0, labels: 0, flags: 0, netlistChars: 0, schDrcErrors: [], pcbImported: false, pcbPadsTotal: 0, pcbPadsWithNet: 0, pcbPadsSample: [], errors: [] };",
        "async function sleep(ms){ return new Promise(r => setTimeout(r, ms)); }",
        f"let projectId = {json.dumps(project_id or '', ensure_ascii=False)};",
        f"const createProjectName = {json.dumps(create_project_name or '', ensure_ascii=False)};",
        f"let schematicName = {json.dumps(schematic_name, ensure_ascii=False)};",
        f"let pageName = {json.dumps(page_name or 'P1', ensure_ascii=False)};",
        f"const comps = {json.dumps(list(comps), ensure_ascii=False)};",
        f"const pinNetMap = {json.dumps(pin_net_map, ensure_ascii=False)};",
        f"const STUB = {STUB};",
        r"const POWER_RE = /^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT)$/i;",
        r"const GND_RE = /^(GND|AGND|DGND|PGND|VSS)$/i;",
        "try {",
        "  if (createProjectName) {",
        "    const uuid = await eda.dmt_Project.createProject(createProjectName);",
        "    if (!uuid) throw new Error('createProject returned empty uuid');",
        "    projectId = uuid;",
        "    out.projectName = createProjectName;",
        "    const opened = await eda.dmt_Project.openProject(projectId);",
        "    if (!opened) throw new Error('openProject returned false for uuid=' + projectId);",
        "    await eda.dmt_Project.waitForReady(projectId, 20000);",
        "  } else if (projectId) {",
        "    const curInfo = (eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null);",
        "    if (!curInfo || curInfo.uuid !== projectId) {",
        "      const opened = await eda.dmt_Project.openProject(projectId);",
        "      if (!opened) out.errors.push('openProject returned false for projectId=' + projectId);",
        "      await eda.dmt_Project.waitForReady(projectId, 20000);",
        "    }",
        "  } else {",
        "    const curInfo = (eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null);",
        "    if (!curInfo || !curInfo.uuid) throw new Error('no active project');",
        "    projectId = curInfo.uuid;",
        "  }",
        "  out.projectId = projectId;",
        "  let schs0 = await eda.dmt_Schematic.getAllSchematicsInfo() || [];",
        "  if (!schs0.length) {",
        "    await eda.dmt_Schematic.createSchematic({ schematicName });",
        "    await eda.dmt_Project.waitForReady(projectId, 15000);",
        "    schs0 = await eda.dmt_Schematic.getAllSchematicsInfo() || [];",
        "  }",
        "  if (schs0.length && !schs0.some(s => s.name === schematicName)) schematicName = schs0[0].name;",
        "  // Poll getAllSchematicPagesInfo() until ready so default page name (e.g. P1) is always resolved dynamically",
        "  let pages0 = [];",
        "  for (let i = 0; i < 15 && !pages0.length; i++) {",
        "    pages0 = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];",
        "    if (!pages0.length) await sleep(300);",
        "  }",
        "  if (pages0.length && !pages0.some(p => p.name === pageName)) pageName = pages0[0].name;",
        "  out.schematicName = schematicName;",
        "  out.pageName = pageName;",
        "} catch (e) { out.errors.push('initProject: ' + String(e && e.message || e)); return out; }",
        "async function resolveDevice(c) {",
        "  const cands = (Array.isArray(c.device_candidates) && c.device_candidates.length) ? c.device_candidates : [c.device];",
        "  for (const rawTerm of cands) {",
        "    const term = String(rawTerm || '').trim();",
        "    if (!term) continue;",
        "    let devs = null;",
        "    for (let i = 0; i < 6; i++) { try { devs = await eda.lib_Device.search(term); break; } catch (e) { await sleep(300); } }",
        "    if (devs && devs.length) {",
        "      const upper = term.toUpperCase();",
        "      const scored = devs.slice(0, 8).map(d => {",
        "        const nm = String(d.name || d.title || '').toUpperCase();",
        "        let s = (nm === upper ? 100 : (nm.includes(upper) ? 40 : 0)) + (d.footprintName ? 10 : 0);",
        "        return { d, s };",
        "      }).sort((a, b) => b.s - a.s);",
        "      return { dev: scored[0].d, query: term };",
        "    }",
        "  }",
        "  return null;",
        "}",
        "const byRef = {};",
        "for (const c of comps) {",
        "  try {",
        "    const hit = await resolveDevice(c);",
        "    if (!hit || !hit.dev) { out.errors.push(c.refdes + ': device not found (' + c.device + ')'); continue; }",
        "    const dev = hit.dev;",
        "    const libUuid = dev.libraryUuid || (dev.symbol && dev.symbol.libraryUuid) || '';",
        "    const devName = dev.name || dev.title || c.device;",
        "    out.resolvedDevices[c.refdes] = { query: hit.query, name: devName, footprint: dev.footprintName || '', supplierId: dev.supplierId || '' };",
        "    const res = await eda.sch_SourcePrimitiveComponent.add({ projectId, schematicName, pageName, libraryUuid: libUuid, name: devName, x: Number(c.x), y: Number(c.y), designator: c.refdes });",
        "    if (res && res.ok) { byRef[c.refdes] = res.value; out.placed.push(c.refdes); }",
        "    else { out.errors.push(c.refdes + ': ' + JSON.stringify(res && res.error)); }",
        "  } catch (e) { out.errors.push(c.refdes + ': ' + String(e && e.message || e)); }",
        "}",
        "const expectedByRef = {};",
        "for (const c of comps) expectedByRef[c.refdes] = c.expected_pins || [];",
        "for (const ref of Object.keys(byRef)) {",
        "  const id = byRef[ref].primitiveId || byRef[ref];",
        "  let g = null;",
        "  try { g = await eda.sch_SourcePin.getGeometry({ projectId, schematicName, pageName, primitiveId: id }); }",
        "  catch (e) { out.errors.push(ref + ' getGeometry: ' + String(e && e.message || e)); continue; }",
        "  const pins = (g && g.ok && Array.isArray(g.value)) ? g.value : [];",
        "  const foundPins = pins.map(p => String(p.number || p.pinNumber || ''));",
        "  const matchedPins = [];",
        "  for (const pin of pins) {",
        "    const pnum = String(pin.number || pin.pinNumber || '');",
        "    const net = pinNetMap[ref + '.' + pnum];",
        "    if (!net) continue;",
        "    matchedPins.push(pnum);",
        "    const px = Number(pin.x), py = Number(pin.y);",
        "    const side = String(pin.side || 'right').toLowerCase();",
        "    let sx = px, sy = py;",
        "    if (side === 'left') sx = px - STUB; else if (side === 'right') sx = px + STUB; else if (side === 'top') sy = py + STUB; else if (side === 'bottom') sy = py - STUB; else sx = px + STUB;",
        "    try {",
        "      const wres = await eda.sch_SourcePrimitiveWire.add({ projectId, schematicName, pageName, line: [[px, py, sx, sy]], net });",
        "      if (wres && wres.ok) out.stubs += 1; else out.errors.push(ref + '.' + pnum + ' wire: ' + JSON.stringify(wres && wres.error));",
        "      if (GND_RE.test(net)) {",
        "        const fres = await eda.sch_SourcePrimitiveComponent.addNetFlag({ projectId, schematicName, pageName, type: 'Ground', net, x: sx, y: sy, rotation: 0 });",
        "        if (fres && fres.ok) out.flags += 1; else out.errors.push(ref + '.' + pnum + ' gndFlag: ' + JSON.stringify(fres && fres.error));",
        "      } else if (POWER_RE.test(net)) {",
        "        const fres = await eda.sch_SourcePrimitiveComponent.addNetFlag({ projectId, schematicName, pageName, type: 'Power', net, x: sx, y: sy, rotation: 0 });",
        "        if (fres && fres.ok) out.flags += 1; else out.errors.push(ref + '.' + pnum + ' pwrFlag: ' + JSON.stringify(fres && fres.error));",
        "      } else {",
        "        const lres = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ projectId, schematicName, pageName, net, x: sx, y: sy, rotation: 0 });",
        "        if (lres && lres.ok) out.labels += 1; else out.errors.push(ref + '.' + pnum + ' netLabel: ' + JSON.stringify(lres && lres.error));",
        "      }",
        "    } catch (e) { out.errors.push(ref + '.' + pnum + ' net: ' + String(e && e.message || e)); }",
        "  }",
        "  const exp = expectedByRef[ref] || [];",
        "  out.pinDiagnostics[ref] = { foundPins, matchedPins, missingExpectedPins: exp.filter(p => !matchedPins.includes(String(p))) };",
        "}",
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
        "try {",
        "  const nlFile = await eda.sch_ManufactureData.getNetlistFile('netlist.net', 'Protel2');",
        "  const nlText = nlFile ? await nlFile.text() : '';",
        "  out.netlistChars = nlText.length; out.netlistPreview = nlText.slice(0, 600);",
        "} catch (e) { out.errors.push('getNetlistFile: ' + String(e && e.message || e)); }",
        "try {",
        "  const drc = await eda.sch_Drc.check(true, false, true);",
        "  out.schDrcErrors = Array.isArray(drc) ? drc.filter(x => x && x.type !== 'warn') : [];",
        "} catch (e) { out.errors.push('schDrc: ' + String(e && e.message || e)); }",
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
        "      const withNet = pads.filter(p => p && typeof p.getState_Net === 'function' && p.getState_Net());",
        "      out.pcbPadsWithNet = withNet.length;",
        "      out.pcbPadsSample = pads.slice(0, 10).map(p => ({ padNumber: typeof p.getState_PadNumber === 'function' ? p.getState_PadNumber() : '', net: typeof p.getState_Net === 'function' ? p.getState_Net() : '' }));",
        "      await eda.pcb_Document.save();",
        "    }",
        "  } catch (e) { out.errors.push('pushToPcb: ' + String(e && e.message || e)); }",
        "}",
        "return out;",
    ]
    return "\n".join(lines)


def build(
    project_id: str | None,
    schematic_name: str,
    page_name: str = "P1",
    comps: list[dict[str, Any]] = (),
    nets: list[dict[str, Any]] = (),
    push_to_pcb: bool = True,
    pcb_name: str = "PCB1",
    session: str | None = None,
    create_project_name: str | None = None,
    project_path: str | None = None,
) -> dict[str, Any]:
    create_name = f"{create_project_name}-{time.strftime('%m%d%H%M%S')}" if create_project_name else None
    script = build_script(project_id, schematic_name, page_name, comps, nets, push_to_pcb=push_to_pcb, pcb_name=pcb_name, create_project_name=create_name)
    own_session = session is None
    sid = session if session is not None else eda.open_project(path=project_path, headless=True)
    try:
        rep = eda.invoke(sid, script, timeout_ms=240000)
        if create_name and isinstance(rep, dict) and rep.get("projectId"):
            builder._save_registry(create_project_name, str(rep["projectId"]), create_name)
        return rep
    finally:
        if own_session:
            eda.close(sid)


def plan_to_sch_inputs(plan_or_path: dict | str | Path, start_x: int = ORIGIN, start_y: int = ORIGIN, spacing_x: int = 400, spacing_y: int = 250) -> tuple[list[dict], list[dict]]:
    plan = json.loads(Path(plan_or_path).read_text(encoding="utf-8")) if isinstance(plan_or_path, (str, Path)) else dict(plan_or_path)
    if plan.get("hard_checks_passed") is False:
        raise ValueError(f"Refusing to build schematic from {plan.get('part_number', '?')} plan: hard_checks_passed is False")
    comps, nets, idx = [], [], 0
    for act in plan.get("actions", []):
        kind = act.get("action")
        if kind == "place_component":
            comps.append({"refdes": act["designator"], "device": act.get("lcsc_id") or act.get("mpn") or act["designator"], "x": start_x, "y": start_y, "footprint": act.get("footprint", "")})
            idx += 1
        elif kind == "place_external_component":
            col, row = (idx - 1) % 4 + 1, (idx - 1) // 4
            comps.append({"refdes": act["designator"], "device": act.get("lcsc_part_hint") or act.get("value") or act.get("category", "R"), "x": start_x + col * spacing_x, "y": start_y + row * spacing_y, "value": act.get("value", ""), "package_hint": act.get("package_hint", "")})
            idx += 1
        elif kind == "connect_net":
            nets.append({"name": act["net_name"], "net_class": act.get("net_class", "signal"), "nodes": list(act.get("pins", []))})
    return comps, nets
