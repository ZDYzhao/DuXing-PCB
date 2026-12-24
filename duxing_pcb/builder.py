# -*- coding: utf-8 -*-
"""EasyEDA Pro PCB builder, multi-layer stackup helper, manufacture exporter, and runtime API probe."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import eda
from ._io import atomic_write_json
from .router import mm_to_mil

LAYER_ENUM = {0: "TOP", 1: "BOTTOM"}
REGISTRY = Path(__file__).resolve().parents[1] / ".duxing-projects.json"


def build_script(project_friendly: str, pcb_name: str, routes: dict,
                 width_mm: float, hole_mil: int, outer_mil: int,
                 run_drc: bool = True, layers: int = 2) -> str:
    """Render JS to create project + PCB, configure copper layers, write routes in a command group, run DRC, save."""
    lines = [
        "const out = { steps: [], errors: [], layersRequested: %d };" % int(layers),
        "async function step(name, fn) {",
        "  try { const v = await fn(); out.steps.push(name); out[name] = v; return v; }",
        "  catch (e) { out.errors.push(name + ': ' + String(e && e.message || e)); throw e; }",
        "}",
        "try {",
        "  const uuid = await step('createProject', () => eda.dmt_Project.createProject(%s));" % json.dumps(project_friendly, ensure_ascii=False),
        "  if (!uuid) throw new Error('createProject returned empty uuid (name collision?)');",
        "  out.projectName = %s;" % json.dumps(project_friendly, ensure_ascii=False),
        "  out.createProject = uuid;",
        "  await step('openProject', () => eda.dmt_Project.openProject(uuid));",
        "  await step('createPcb', () => eda.dmt_Pcb.createPcb(%s + '-' + Date.now()));" % json.dumps(pcb_name),
        "  await step('waitReady', () => eda.dmt_Project.waitForReady(uuid, 20000));",
        "  let pcbs = [];",
        "  for (let i = 0; i < 30 && !(pcbs && pcbs.length); i++) {",
        "    pcbs = await eda.dmt_Pcb.getAllPcbsInfo();",
        "    if (!pcbs || !pcbs.length) await new Promise(r => setTimeout(r, 250));",
        "  }",
        "  out.listPcbs = pcbs ? pcbs.length : 0;",
        "  if (!pcbs || !pcbs.length) throw new Error('no pcb document after createPcb');",
        "  const tab = await step('openPcb', () => eda.dmt_EditorControl.openDocument(pcbs[0].uuid));",
        "  await step('waitDocReady', () => eda.dmt_EditorControl.waitForDocumentReady(tab, 20000));",
        "  await step('activatePcb', () => eda.dmt_EditorControl.activateDocument(tab));",
    ]
    if layers in (4, 6):
        lines.append("  await step('setCopperLayers', () => eda.pcb_Layer.setTheNumberOfCopperLayers(%d));" % int(layers))
        lines.append("  try { out.stackup = await eda.pcb_Layer.getStackup(); } catch (e) { out.stackupError = String(e); }")
    lines.append("  let inGroup = false;")
    lines.append("  try { await eda.pcb_Document.beginCommandGroup('duxing_route_write'); inGroup = true; } catch (e) {}")
    for seg in routes.get("segments", []):
        pts = seg["points"]
        for p, q in zip(pts, pts[1:]):
            lines.append("  await eda.pcb_PrimitiveLine.create(%s, EPCB_LayerId.%s, %d, %d, %d, %d, %d, false);" % (
                json.dumps(seg["net"], ensure_ascii=False),
                LAYER_ENUM.get(seg["layer"], "TOP"),
                mm_to_mil(p["x"]), mm_to_mil(p["y"]),
                mm_to_mil(q["x"]), mm_to_mil(q["y"]), mm_to_mil(width_mm)))
    for via in routes.get("vias", []):
        lines.append("  await eda.pcb_PrimitiveVia.create(%s, %d, %d, %d, %d);" % (
            json.dumps(via["net"], ensure_ascii=False),
            mm_to_mil(via["x"]), mm_to_mil(via["y"]), hole_mil, outer_mil))
    lines.append("  if (inGroup) { try { await eda.pcb_Document.commitCommandGroup(); } catch (e) {} }")
    lines.append("  out.lines = %d; out.vias = %d;" % (
        sum(max(0, len(s["points"]) - 1) for s in routes.get("segments", [])),
        len(routes.get("vias", []))))
    if run_drc:
        lines.append("  try { out.drcDetailed = await eda.pcb_Drc.checkDetailed({ includeGroups: true }); } catch (e) { out.drcDetailedErr = String(e); }")
        lines.append("  out.drc = await step('drc', () => eda.pcb_Drc.check(true, false, false));")
        lines.append("  try { out.drcDetail = await eda.pcb_Drc.check(true, false, true); } catch (e) { out.drcDetail = [String(e && e.message || e)]; }")
    lines.append("  await step('save', () => eda.pcb_Document.save());")
    lines += [
        "} catch (e) { out.fatal = String(e && e.message || e); }",
        "return out;",
    ]
    return "\n".join(lines)


def build_probe_api_script() -> str:
    """Read-only probe for the 5 runtime blind spots (9 undocumented Source* namespaces, DRC rule schema, DFM availability)."""
    return "\n".join([
        "// Read-only probe: inspects 9 undocumented Source* namespaces + DRC rule schema + DFM availability.",
        "const out = { probedAt: new Date().toISOString(), version: null, undocumentedNamespaces: {}, drcRuleSchemaKeys: [], dfm: null, totalNamespaces: 0 };",
        "const TARGETS = ['dmt_SourceBoard', 'dmt_SourcePcb', 'dmt_SourceProject', 'dmt_SourceSchematic', 'pcb_SourcePrimitiveComponent', 'sch_Net', 'sch_SourceDrc', 'sch_SourceNet', 'sch_SourceNetlist'];",
        "try { out.version = await eda.sys_Environment.getEditorCurrentVersion(); } catch (e) {}",
        "if (typeof eda !== 'undefined') {",
        "  out.totalNamespaces = Object.keys(eda).length;",
        "  for (const ns of TARGETS) {",
        "    const obj = eda[ns];",
        "    if (!obj) { out.undocumentedNamespaces[ns] = null; continue; }",
        "    const own = Object.getOwnPropertyNames(obj);",
        "    const proto = Object.getPrototypeOf(obj);",
        "    const pnames = (proto && proto !== Object.prototype) ? Object.getOwnPropertyNames(proto) : [];",
        "    out.undocumentedNamespaces[ns] = Array.from(new Set(own.concat(pnames))).filter(m => m !== 'constructor' && !m.startsWith('_')).sort();",
        "  }",
        "}",
        "try { out.dfm = await eda.pcb_Dfm.getDfmAvailability(); } catch (e) { out.dfm = { error: String(e) }; }",
        "try {",
        "  const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();",
        "  if (cfg && typeof cfg === 'object') out.drcRuleSchemaKeys = Object.keys(cfg).sort();",
        "} catch (e) { out.drcRuleSchemaKeys = ['unavailable-no-active-pcb']; }",
        "return out;",
    ])


def build(routes: dict, project_friendly: str, pcb_name: str = "PCB1",
          width_mm: float = 0.25, hole_mil: int = 12, outer_mil: int = 24,
          run_drc: bool = True, keep: bool = False, layers: int = 2) -> dict:
    """Create the project, draw routes, run DRC, save; safe exception handling & atomic registry."""
    rep: dict[str, Any] = {}
    create_name = project_friendly + "-" + time.strftime("%m%d%H%M%S")
    script = build_script(create_name, pcb_name, routes, width_mm, hole_mil, outer_mil, run_drc, layers=layers)
    session = eda.open_project(headless=True)
    try:
        rep = eda.invoke(session, script, timeout_ms=180000)
        uuid = rep.get("createProject")
        if uuid:
            _save_registry(project_friendly, uuid, create_name)
        if uuid and not keep:
            try:
                cleanup_script = (
                    "const ok = await eda.dmt_Project.deleteProject(%s); return { deleted: ok };"
                    % json.dumps(uuid)
                )
                rep["cleanup"] = eda.invoke(session, cleanup_script, timeout_ms=30000)
            except Exception as exc:
                rep["cleanup"] = {"error": str(exc)}
        return rep
    finally:
        eda.close(session)
        if not keep and isinstance(rep, dict):
            rep.setdefault("cleanup", {})["note"] = "run `duxing-pcb cleanup --yes` when desktop client is closed to remove local folder"


def probe_api() -> dict:
    """Run read-only API probe against local lceda-pro."""
    session = eda.open_project(headless=True)
    try:
        return eda.invoke(session, build_probe_api_script(), timeout_ms=60000)
    finally:
        eda.close(session)


def _load_registry() -> dict:
    try:
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_registry(key: str, uuid: str, project_name: str = None) -> None:
    data = _load_registry()
    data[key] = {"uuid": uuid, "name": project_name}
    try:
        atomic_write_json(REGISTRY, data, indent=1)
    except Exception:
        pass
