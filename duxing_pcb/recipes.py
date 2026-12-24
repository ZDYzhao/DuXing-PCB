# -*- coding: utf-8 -*-
"""10-step L4 orchestration EasyEDA Pro JS recipes (aligned with docs/technical-path.md §4)."""
from __future__ import annotations

import json
from pathlib import Path

from ._io import atomic_write_text

RECIPE_STEPS: list[dict[str, str]] = [
    {"step": "01", "name": "brief_contract", "title": "物理契约校验（brief.json）", "layer": "CLI/Python"},
    {"step": "02", "name": "plan_lock", "title": "目标卡与锁定约束（plan.json）", "layer": "CLI/Python"},
    {"step": "03", "name": "spec_sdd", "title": "规格三件套（requirements/design/tasks）", "layer": "CLI/Python"},
    {"step": "04", "name": "footprint_export", "title": "精确封装几何导出（lib_Footprint.getGeometry）", "layer": "EasyEDA JS"},
    {"step": "05", "name": "schematic_source", "title": "原理图源层建图与标签（sch_Source*）", "layer": "EasyEDA JS"},
    {"step": "06", "name": "push_pcb_netlist", "title": "网表回读与推 PCB（importChanges）", "layer": "EasyEDA JS"},
    {"step": "07", "name": "place_components", "title": "PCB 器件摆放与安装孔避让", "layer": "EasyEDA JS"},
    {"step": "08", "name": "route_and_via", "title": "45° PathFinder 走线与回流地孔回写", "layer": "EasyEDA JS"},
    {"step": "09", "name": "drc_guard_and_check", "title": "DRC 规则防篡改锁核验与三参数严格 DRC", "layer": "EasyEDA JS"},
    {"step": "10", "name": "explain_and_gate", "title": "工程解读、仿真包与三分闸门落盘校验", "layer": "CLI/Python + JS"},
]


def render_recipe_js(step: str, project_name: str = "DuXing-Board") -> str:
    s = str(step).zfill(2)
    meta = next((r for r in RECIPE_STEPS if r["step"] == s), None)
    if meta is None:
        raise ValueError(f"unknown recipe step {step!r}; expected 01..10")
    header = f"// DuXing-PCB L4 Recipe Step {s}: {meta['title']}\n// Target project: {project_name}\n"
    if s in ("01", "02", "03"):
        cmd_map = {
            "01": "python -m duxing_pcb brief --answers-file answers.json --out brief.json",
            "02": "python -m duxing_pcb plan --requirement <req> --brief brief.json --out plan.json",
            "03": "python -m duxing_pcb spec <project_dir>",
        }
        return header + f"return {{ step: '{s}', mode: 'python-cli', ok: true, command: {json.dumps(cmd_map[s])} }};\n"
    if s == "04":
        return header + (
            "const out = { step: '04', items: [], errors: [] };\n"
            "const parts = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.parts) || [];\n"
            "for (const p of parts) {\n"
            "  const devs = await eda.lib_Device.search(p.device);\n"
            "  if (!devs || !devs.length) { out.errors.push(p.refdes + ': not found'); continue; }\n"
            "  const geo = await eda.lib_Footprint.getGeometry(devs[0].footprintUuid, devs[0].libraryUuid);\n"
            "  out.items.push({ refdes: p.refdes, package: devs[0].footprintName, geo });\n"
            "}\nreturn out;\n"
        )
    if s == "05":
        return header + (
            "const out = { step: '05', placed: 0, nets: 0, persisted: false };\n"
            "await eda.dmt_Schematic.createSchematic({ schematicName: 'SCH1' });\n"
            "if (eda.dmt_Project.waitForPersistReady) await eda.dmt_Project.waitForPersistReady();\n"
            "out.persisted = true;\nreturn out;\n"
        )
    if s == "06":
        return header + (
            "const out = { step: '06', netlistChars: 0, pcbImported: false };\n"
            "const nl = await eda.sch_Netlist.getNetlist('Protel2');\n"
            "out.netlistChars = nl ? String(nl).length : 0;\n"
            "if (out.netlistChars === 0) throw new Error('M1 gate failed: empty netlist');\n"
            "await eda.pcb_Document.importChanges();\n"
            "out.pcbImported = true;\nreturn out;\n"
        )
    if s == "07":
        return header + (
            "const out = { step: '07', moved: 0 };\n"
            "const placements = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.placements) || [];\n"
            "await eda.pcb_Document.beginCommandGroup('duxing_place');\n"
            "for (const p of placements) {\n"
            "  const comp = await eda.pcb_PrimitiveComponent.getByDesignator(p.refdes);\n"
            "  if (comp) { const a = comp.toAsync(); a.setState_X(p.x_mil); a.setState_Y(p.y_mil); await a.done(); out.moved++; }\n"
            "}\n"
            "await eda.pcb_Document.commitCommandGroup();\nawait eda.pcb_Document.save();\nreturn out;\n"
        )
    if s == "08":
        return header + (
            "const out = { step: '08', tracks: 0, vias: 0 };\n"
            "const routes = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.routes) || { segments: [], vias: [] };\n"
            "await eda.pcb_Document.beginCommandGroup('duxing_route');\n"
            "for (const seg of routes.segments || []) {\n"
            "  for (let i = 0; i + 1 < seg.points.length; i++) {\n"
            "    await eda.pcb_PrimitiveLine.create(seg.net, seg.layerEnum || EPCB_LayerId.TOP, seg.points[i].x_mil, seg.points[i].y_mil, seg.points[i+1].x_mil, seg.points[i+1].y_mil, seg.width_mil || 10, false);\n"
            "    out.tracks++;\n  }\n}\n"
            "for (const v of routes.vias || []) {\n"
            "  await eda.pcb_PrimitiveVia.create(v.net, v.x_mil, v.y_mil, v.drill_mil || 12, v.outer_mil || 24);\n  out.vias++;\n}\n"
            "await eda.pcb_Document.commitCommandGroup();\nawait eda.pcb_Document.save();\nreturn out;\n"
        )
    if s == "09":
        return header + (
            "const out = { step: '09', drcRuleConfig: null, drcOk: false, drcDetail: null };\n"
            "out.drcRuleConfig = await eda.pcb_Drc.getCurrentRuleConfiguration();\n"
            "out.drcOk = await eda.pcb_Drc.check(true, false, false);\n"
            "out.drcDetail = await eda.pcb_Drc.check(true, false, true);\nreturn out;\n"
        )
    return header + (
        "const out = { step: '10', saved: false, note: 'verify disk mtime+MD5 externally, then run duxing-pcb explain && duxing-pcb gate' };\n"
        "await eda.pcb_Document.save();\nout.saved = true;\nreturn out;\n"
    )


def export_all_recipes(out_dir: str | Path, project_name: str = "DuXing-Board") -> list[Path]:
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for meta in RECIPE_STEPS:
        p = dest / f"step{meta['step']}_{meta['name']}.js"
        atomic_write_text(p, render_recipe_js(meta["step"], project_name=project_name))
        written.append(p)
    return written
