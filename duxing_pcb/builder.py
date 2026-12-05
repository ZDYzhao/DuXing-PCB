# -*- coding: utf-8 -*-
"""Write a routed board into EasyEDA and run the native DRC.

Flow (each call verified against `lceda-pro doc api`):
  dmt_Project.createProject -> dmt_Pcb.createPcb -> openDocument/activateDocument
  -> pcb_PrimitiveLine/Via.create -> pcb_Drc.check -> pcb_Document.save

Everything happens in a CLI-owned headless session; the user window is never
touched. The project is created in the workspace and its uuid is reported so a
human can delete it if the run was only a probe.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import eda
from .router import mm_to_mil

LAYER_ENUM = {0: "TOP", 1: "BOTTOM"}


def build_script(project_friendly: str, pcb_name: str, routes: dict,
                 width_mm: float, hole_mil: int, outer_mil: int,
                 run_drc: bool = True, known_uuid: str = None,
                 existing_path: str = None) -> str:
    """Render the JS that the editor executes in one shot."""
    lines = [
        "const out = { steps: [], errors: [] };",
        "async function step(name, fn) {",
        "  try { const v = await fn(); out.steps.push(name); out[name] = v; return v; }",
        "  catch (e) { out.errors.push(name + \": \" + String(e && e.message || e)); throw e; }",
        "}",
        "try {",
        "  const uuid = await step(\"createProject\", () => eda.dmt_Project.createProject(%s));" % json.dumps(project_friendly, ensure_ascii=False),
        "  out.projectName = %s;" % json.dumps(project_friendly, ensure_ascii=False),
        "  out.createProject = uuid;",
        "  await step(\"openProject\", () => eda.dmt_Project.openProject(uuid));",
        "  await step(\"createPcb\", () => eda.dmt_Pcb.createPcb(%s + \"-\" + Date.now()));" % json.dumps(pcb_name),
        "  await step(\"waitReady\", () => eda.dmt_Project.waitForReady(uuid, 20000));",
        "  let pcbs = [];",
        "  for (let i = 0; i < 30 && !(pcbs && pcbs.length); i++) {",
        "    pcbs = await eda.dmt_Pcb.getAllPcbsInfo();",
        "    if (!pcbs || !pcbs.length) await new Promise(r => setTimeout(r, 250));",
        "  }",
        "  out.listPcbs = pcbs ? pcbs.length : 0;",
        "  if (!pcbs || !pcbs.length) throw new Error(\"no pcb document after createPcb\");",
        "  const tab = await step(\"openPcb\", () => eda.dmt_EditorControl.openDocument(pcbs[0].uuid));",
        "  try { await eda.dmt_EditorControl.waitForDocumentReady(tab, 20000); } catch (e) {}",
        "  await step(\"activatePcb\", () => eda.dmt_EditorControl.activateDocument(tab));",
    ]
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
    lines.append("  out.lines = %d; out.vias = %d;" % (
        sum(max(0, len(s["points"]) - 1) for s in routes.get("segments", [])),
        len(routes.get("vias", []))))
    if run_drc:
        lines.append("  try { out.lineIds = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length; } catch (e) { out.lineIds = -1; }")
        lines.append("  out.drc = await step(\"drc\", () => eda.pcb_Drc.check(true, false, false));")
        lines.append("  try { out.drcDetail = await eda.pcb_Drc.check(true, false, true); } catch (e) { out.drcDetail = [String(e.message || e)]; }")
    lines.append("  await step(\"save\", () => eda.pcb_Document.save());")
    lines += ["} catch (e) { out.fatal = String(e && e.message || e); }",
              "return out;"]
    return "\n".join(lines)


def build(routes: dict, project_friendly: str, pcb_name: str = "PCB1",
          width_mm: float = 0.25, hole_mil: int = 12, outer_mil: int = 24,
          run_drc: bool = True, keep: bool = False) -> dict:
    """Create the project, draw the routes, run DRC, save.

    Unless keep=True the probe project is deleted afterwards, so repeated runs do
    not litter the workspace (16 leftover projects once said hello).
    """
    registry = _load_registry()
    entry = registry.get(project_friendly) or {}
    known = entry.get("uuid")
    import time
    create_name = project_friendly + "-" + time.strftime("%m%d%H%M%S")
    script = build_script(create_name, pcb_name, routes, width_mm,
                          hole_mil, outer_mil, run_drc)
    session = eda.open_project(headless=True)
    try:
        rep = eda.invoke(session, script, timeout_ms=180000)
        if rep.get("createProject"):
            _save_registry(project_friendly, rep["createProject"], create_name)
        uuid = rep.get("createProject")
        if uuid and not keep:
            try:
                cleanup_script = ("const ok = eda.dmt_Project.deleteProject(%s);"
                                  "return { deleted: ok };" % json.dumps(uuid))
                rep["cleanup"] = eda.invoke(session, cleanup_script, timeout_ms=30000)
            except Exception as exc:  # cleanup must never hide a build result
                rep["cleanup"] = {"error": str(exc)}
        return rep
    finally:
        eda.close(session)
        # Deleting the directory while the client still holds the project leaves an
        # empty shell that cannot be opened ("database not exists"). Cleanup is an
        # explicit, offline operation instead: duxing-pcb cleanup --yes
        if not keep:
            rep.setdefault("cleanup", {})["note"] = "kept for reuse; run cleanup when the client is closed"

REGISTRY = Path(__file__).resolve().parents[1] / ".duxing-projects.json"


def _load_registry() -> dict:
    try:
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_registry(key: str, uuid: str, project_name: str = None) -> None:
    data = _load_registry()
    data[key] = {"uuid": uuid, "name": project_name}
    try:
        with REGISTRY.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=1))
    except Exception:
        pass