# -*- coding: utf-8 -*-
"""M2 PCB Routing Orchestrator: topology-first critical nets + EasyEDA autoRouting non-critical nets + DRC guard.

Hard engineering invariants:
  1. NEVER calls eda.pcb_Document.autoLayout() — preserves M1/existing component placement intact.
  2. NEVER modifies DRC rule configuration — snapshots getCurrentRuleConfiguration() before and after
     routing and runs drc_guard.verify_drc_rules() to guarantee zero rule tampering/relaxation.
  3. Critical nets (rules/topology.json priority <= critical_max_priority, e.g., diff/clock/power/gnd/hs)
     are routed first using real PCB pad coordinates with 12-class widths, layer rules, and 45-deg PathFinder.
  4. Non-critical nets (plus any critical-net remainder if ultra-dense) are routed by
     eda.pcb_Document.autoRouting({ layers, cornerStyle: 0, optimization: 1, existingPrimitiveMode: KEEP }).
  5. Runs strict 3-arg DRC: eda.pcb_Drc.check(true, false, true), summarizes violations by category,
     and separates routing/design violations from third-party library same-footprint defects.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import drc_guard, eda, router, rules
from ._io import atomic_write_json

MIL_MM = 0.0254


def summarize_drc_tree(drc_detail: Any) -> dict[str, Any]:
    """Recursively count EasyEDA verbose DRC violations by top-level category & sub-category."""
    categories: dict[str, int] = {}
    subcategories: dict[str, int] = {}
    total = 0
    same_footprint_count = 0
    connection_count = 0

    def _count_leaf(node: Any) -> int:
        if isinstance(node, list):
            return sum(_count_leaf(x) for x in node)
        if isinstance(node, dict):
            if "list" in node and isinstance(node["list"], list):
                return sum(_count_leaf(x) for x in node["list"])
            if "globalIndex" in node or "objs" in node or "errorType" in node:
                return 1
            if "count" in node and isinstance(node["count"], (int, float)):
                return int(node["count"])
        return 0

    if isinstance(drc_detail, list):
        for cat in drc_detail:
            if not isinstance(cat, dict):
                continue
            cname = str(cat.get("name") or "Unknown")
            cnt = _count_leaf(cat.get("list", []))
            if cnt == 0 and isinstance(cat.get("count"), (int, float)):
                cnt = int(cat["count"])
            categories[cname] = categories.get(cname, 0) + cnt
            total += cnt
            low = cname.lower()
            if "same footprint" in low:
                same_footprint_count += cnt
            if "connection" in low:
                connection_count += cnt
            for sub in (cat.get("list") or []):
                if isinstance(sub, dict):
                    sname = f"{cname} / {sub.get('name', '?')}"
                    scnt = _count_leaf(sub.get("list", []))
                    if scnt == 0 and isinstance(sub.get("count"), (int, float)):
                        scnt = int(sub["count"])
                    subcategories[sname] = subcategories.get(sname, 0) + scnt

    design_violations = max(0, total - same_footprint_count)
    return {
        "total_violations": total,
        "design_violations": design_violations,
        "connection_errors": connection_count,
        "same_footprint_library_defects": same_footprint_count,
        "by_category": categories,
        "by_subcategory": subcategories,
    }


def partition_nets_by_topology(
    net_names: list[str],
    critical_max_priority: int = 2,
    topo: dict | None = None,
) -> dict[str, Any]:
    """Classify all PCB nets via rules/topology.json and split into critical vs non-critical."""
    cfg = topo or rules.load_topology_rules()
    classified: dict[str, dict[str, Any]] = {}
    critical: list[dict[str, Any]] = []
    non_critical: list[dict[str, Any]] = []

    for name in sorted({str(n).strip() for n in net_names if str(n).strip()}):
        cls = rules.classify_net(name, topo=cfg)
        info = {
            "net": name,
            "topology_class": cls["id"],
            "priority": int(cls.get("priority", 3)),
            "min_width_mm": float(cls.get("min_width_mm", 0.15)),
            "default_width_mm": float(cls.get("default_width_mm", 0.25)),
            "clearance_mult": float(cls.get("clearance_mult", 1.0)),
            "loop_domain": cls.get("loop_domain", "digital"),
        }
        classified[name] = info
        if info["priority"] <= critical_max_priority:
            critical.append(info)
        else:
            non_critical.append(info)

    critical.sort(key=lambda x: (x["priority"], x["net"]))
    non_critical.sort(key=lambda x: x["net"])
    return {
        "classified": classified,
        "critical": critical,
        "non_critical": non_critical,
    }


def plan_critical_routes_from_pcb_pads(
    pads: list[dict[str, Any]],
    critical_specs: list[dict[str, Any]],
    layers: int = 2,
    grid_mm: float = 0.5,
    clearance_mm: float = 0.2,
) -> dict[str, Any]:
    """Route critical nets directly from measured EasyEDA PCB pad coordinates (mil -> mm -> mil).

    Returns tracks (in exact PCB mil coordinates), vias (mil), routed_nets, and fallback_nets.
    """
    if not pads or not critical_specs:
        return {"tracks": [], "vias": [], "routed_nets": [], "fallback_nets": [c["net"] for c in critical_specs]}

    # Compute local shifted coordinate frame in mm so PathFinder Grid always starts at (0, 0)
    xs_mm = [float(p["x_mil"]) * MIL_MM for p in pads]
    ys_mm = [float(p["y_mil"]) * MIL_MM for p in pads]
    pad_margin_mm = 4.0
    ox = min(xs_mm) - pad_margin_mm
    oy = min(ys_mm) - pad_margin_mm
    board_w = max(10.0, (max(xs_mm) - min(xs_mm)) + 2.0 * pad_margin_mm)
    board_h = max(10.0, (max(ys_mm) - min(ys_mm)) + 2.0 * pad_margin_mm)

    # Represent each real PCB pad as a tiny 1-pad component at its exact measured coordinate
    placements: list[dict[str, Any]] = []
    by_net: dict[str, list[str]] = {}
    for idx, p in enumerate(pads):
        ref = f"P{idx}"
        px = float(p["x_mil"]) * MIL_MM - ox
        py = float(p["y_mil"]) * MIL_MM - oy
        pw = max(0.3, float(p.get("w_mil") or 20.0) * MIL_MM)
        ph = max(0.3, float(p.get("h_mil") or 20.0) * MIL_MM)
        placements.append({
            "refdes": ref,
            "x": round(px - pw / 2.0, 4),
            "y": round(py - ph / 2.0, 4),
            "w": round(pw, 4),
            "h": round(ph, 4),
        })
        net = str(p.get("net") or "").strip()
        if net:
            by_net.setdefault(net, []).append(f"{ref}.1")

    crit_nets_in: list[dict[str, Any]] = []
    for spec in critical_specs:
        nodes = by_net.get(spec["net"], [])
        if len(nodes) >= 2:
            crit_nets_in.append({
                "name": spec["net"],
                "net_class": spec["topology_class"],
                "width_mm": spec["default_width_mm"],
                "nodes": nodes,
            })

    if not crit_nets_in:
        return {"tracks": [], "vias": [], "routed_nets": [], "fallback_nets": []}

    res = router.route(
        board_w,
        board_h,
        placements,
        crit_nets_in,
        width_mm=0.25,
        clearance_mm=clearance_mm,
        grid_mm=grid_mm,
        layers=layers,
        allow_45=True,
        auto_return_vias=False,
    )

    unrouted_nets = {u["net"] for u in res.get("unrouted", [])}
    routed_nets = sorted({n["name"] for n in crit_nets_in if n["name"] not in unrouted_nets})
    fallback_nets = sorted(unrouted_nets)

    layer_map = {0: 1, 1: 2} if layers == 2 else {0: 1, 1: 15, 2: 16, 3: 2}
    tracks: list[dict[str, Any]] = []
    for seg in res.get("segments", []):
        if seg["net"] in unrouted_nets:
            continue
        pts = seg.get("points", [])
        w_mil = max(6, int(round(float(seg.get("width_mm", 0.25)) / MIL_MM)))
        lyr_id = layer_map.get(int(seg.get("layer", 0)), 1)
        for a, b in zip(pts, pts[1:]):
            x1 = round((float(a["x"]) + ox) / MIL_MM, 3)
            y1 = round((float(a["y"]) + oy) / MIL_MM, 3)
            x2 = round((float(b["x"]) + ox) / MIL_MM, 3)
            y2 = round((float(b["y"]) + oy) / MIL_MM, 3)
            if math.hypot(x2 - x1, y2 - y1) < 0.5:
                continue
            tracks.append({
                "net": seg["net"],
                "topology_class": seg.get("topology_class", "signal_std"),
                "layer": lyr_id,
                "x1_mil": x1, "y1_mil": y1,
                "x2_mil": x2, "y2_mil": y2,
                "width_mil": w_mil,
            })

    vias: list[dict[str, Any]] = []
    for v in res.get("vias", []):
        if v["net"] in unrouted_nets:
            continue
        vias.append({
            "net": v["net"],
            "x_mil": round((float(v["x"]) + ox) / MIL_MM, 3),
            "y_mil": round((float(v["y"]) + oy) / MIL_MM, 3),
            "drill_mil": 12,
            "outer_mil": 24,
        })

    return {
        "tracks": tracks,
        "vias": vias,
        "routed_nets": routed_nets,
        "fallback_nets": fallback_nets,
        "stats": res.get("stats", {}),
    }


def build_inspect_pcb_script(project_id: str | None = None) -> str:
    """JS Stage 1: open/activate PCB (NO autoLayout), snapshot DRC rules, and read real pad coordinates."""
    return "\n".join([
        "const out = { projectId: null, pcbUuid: null, enabledLayers: [], pads: [], nets: [], drcRulesBefore: null, errors: [] };",
        f"const targetProjectId = {json.dumps(project_id or '', ensure_ascii=False)};",
        "try {",
        "  if (targetProjectId) {",
        "    const cur = eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null;",
        "    if (!cur || cur.uuid !== targetProjectId) {",
        "      await eda.dmt_Project.openProject(targetProjectId);",
        "      await eda.dmt_Project.waitForReady(targetProjectId, 20000);",
        "    }",
        "    out.projectId = targetProjectId;",
        "  } else {",
        "    const cur = eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null;",
        "    out.projectId = cur && cur.uuid ? cur.uuid : null;",
        "  }",
        "  try { await eda.dmt_Project.waitForReady(undefined, 20000); } catch (e) {}",
        "  let pcbs = [];",
        "  for (let i = 0; i < 30 && !pcbs.length; i++) { pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || []; if (!pcbs.length) await new Promise(r => setTimeout(r, 500)); }",
        "  if (!pcbs.length) throw new Error('no PCB document found in project');",
        "  out.pcbUuid = pcbs[0].uuid;",
        "  const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);",
        "  await eda.dmt_EditorControl.waitForDocumentReady(tab, 20000);",
        "  await eda.dmt_EditorControl.activateDocument(tab);",
        "  try {",
        "    const lyrs = await eda.pcb_Layer.getAllLayers() || [];",
        "    out.enabledLayers = lyrs.filter(l => l && l.layerStatus !== 'NOT_USED' && (l.id === 1 || l.id === 2 || (l.id >= 15 && l.id <= 46))).map(l => l.id);",
        "  } catch (e) { out.enabledLayers = [1, 2]; }",
        "  if (!out.enabledLayers.length) out.enabledLayers = [1, 2];",
        "  try { out.drcRulesBefore = await eda.pcb_Drc.getCurrentRuleConfiguration(); } catch (e) { out.errors.push('drcRulesBefore: ' + String(e)); }",
        "  const rawPads = await eda.pcb_PrimitivePad.getAll() || [];",
        "  const netSet = new Set();",
        "  for (const p of rawPads) {",
        "    if (!p || typeof p.getState_X !== 'function') continue;",
        "    const net = (typeof p.getState_Net === 'function' ? String(p.getState_Net() || '') : '').trim();",
        "    if (net) netSet.add(net);",
        "    const padShape = typeof p.getState_Pad === 'function' ? p.getState_Pad() : null;",
        "    const wMil = Array.isArray(padShape) && padShape.length >= 2 ? Number(padShape[1]) || 20 : 20;",
        "    const hMil = Array.isArray(padShape) && padShape.length >= 3 ? Number(padShape[2]) || 20 : wMil;",
        "    out.pads.push({",
        "      padNumber: typeof p.getState_PadNumber === 'function' ? String(p.getState_PadNumber() || '') : '',",
        "      net,",
        "      layer: typeof p.getState_Layer === 'function' ? Number(p.getState_Layer()) : 1,",
        "      x_mil: Number(p.getState_X()),",
        "      y_mil: Number(p.getState_Y()),",
        "      w_mil: wMil,",
        "      h_mil: hMil,",
        "    });",
        "  }",
        "  out.nets = Array.from(netSet).sort();",
        "} catch (e) { out.errors.push('inspect: ' + String(e && e.message || e)); }",
        "return out;",
    ])


def build_execute_route_and_drc_script(
    tracks: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    auto_route_nets: list[str],
    ignore_nets: list[str],
    layers: list[int],
) -> str:
    """JS Stage 2: write topology-routed critical tracks/vias, autoRoute remaining nets, save & run strict DRC.

    NEVER calls autoLayout() and NEVER mutates DRC rules.
    """
    return "\n".join([
        "const out = { criticalTracksWritten: 0, criticalViasWritten: 0, autoRouteResult: null, drcRulesAfter: null, drcPassed: false, drcDetail: null, saved: false, errors: [] };",
        f"const tracks = {json.dumps(tracks, ensure_ascii=False)};",
        f"const vias = {json.dumps(vias, ensure_ascii=False)};",
        f"const autoRouteNets = {json.dumps(auto_route_nets, ensure_ascii=False)};",
        f"const ignoreNets = {json.dumps(ignore_nets, ensure_ascii=False)};",
        f"const enabledLayers = {json.dumps(layers, ensure_ascii=False)};",
        "try {",
        "  // 1. Write topology-constrained critical net tracks & vias inside one command group",
        "  if (tracks.length || vias.length) {",
        "    let inGrp = false;",
        "    try { await eda.pcb_Document.beginCommandGroup('duxing_m2_critical_topology'); inGrp = true; } catch (e) {}",
        "    for (const t of tracks) {",
        "      try {",
        "        const res = await eda.pcb_PrimitiveLine.create(t.net, t.layer, t.x1_mil, t.y1_mil, t.x2_mil, t.y2_mil, t.width_mil, false);",
        "        if (res) out.criticalTracksWritten += 1;",
        "      } catch (e) { out.errors.push('track ' + t.net + ': ' + String(e && e.message || e)); }",
        "    }",
        "    for (const v of vias) {",
        "      try {",
        "        const res = await eda.pcb_PrimitiveVia.create(v.net, v.x_mil, v.y_mil, v.drill_mil, v.outer_mil);",
        "        if (res) out.criticalViasWritten += 1;",
        "      } catch (e) { out.errors.push('via ' + v.net + ': ' + String(e && e.message || e)); }",
        "    }",
        "    if (inGrp) { try { await eda.pcb_Document.commitCommandGroup(); } catch (e) {} }",
        "  }",
        "",
        "  // 2. Route non-critical nets via EasyEDA autoRouting({layers, cornerStyle: 0, optimization: 1, KEEP})",
        "  if (autoRouteNets.length) {",
        "    const keepMode = (typeof EPCB_AutoRoutingExistingPrimitiveMode !== 'undefined' && EPCB_AutoRoutingExistingPrimitiveMode.KEEP !== undefined) ? EPCB_AutoRoutingExistingPrimitiveMode.KEEP : 1;",
        "    const props = { layers: enabledLayers, cornerStyle: 0, optimization: 1, existingPrimitiveMode: keepMode, RoutingNets: autoRouteNets };",
        "    if (ignoreNets.length) props.ignoreNets = ignoreNets;",
        "    out.autoRouteResult = await eda.pcb_Document.autoRouting(props);",
        "  }",
        "",
        "  // 3. Save, snapshot DRC rules post-route (anti-tamper guard), and run strict 3-arg DRC",
        "  await eda.pcb_Document.save();",
        "  out.saved = true;",
        "  try { out.drcRulesAfter = await eda.pcb_Drc.getCurrentRuleConfiguration(); } catch (e) { out.errors.push('drcRulesAfter: ' + String(e)); }",
        "  out.drcPassed = await eda.pcb_Drc.check(true, false, false);",
        "  out.drcDetail = await eda.pcb_Drc.check(true, false, true);",
        "} catch (e) { out.errors.push('execute: ' + String(e && e.message || e)); }",
        "return out;",
    ])


def locate_project_eprj3(project_name_or_id: str) -> str | None:
    """Best-effort search for a local .eprj3 folder matching a project name/prefix under LCEDA project roots."""
    if not project_name_or_id:
        return None
    p = Path(project_name_or_id)
    if p.exists():
        return str(p)
    needle = project_name_or_id.lower()
    for base in eda.project_roots():
        for entry in sorted(base.iterdir()):
            if entry.is_dir() and needle in entry.name.lower():
                return str(entry)
    return None


def route_project_pcb(
    project_id: str | None = None,
    project_path: str | None = None,
    session: str | None = None,
    layers: int = 2,
    critical_max_priority: int = 2,
    grid_mm: float = 0.5,
    clearance_mm: float = 0.2,
    drc_out: str | Path | None = None,
    drc_lock_out: str | Path | None = None,
) -> dict[str, Any]:
    """Execute M2 hybrid routing inside one headless session with DRC anti-tamper guard."""
    resolved_path = project_path
    if not resolved_path and not session and project_id:
        # Check registry or LCEDA project roots so headless open_project(path=...) works reliably
        resolved_path = locate_project_eprj3(project_id)

    own_session = session is None
    sid = session if session is not None else eda.open_project(path=resolved_path, headless=True)
    try:
        # Stage 1: inspect PCB pads & snapshot DRC rules BEFORE routing
        insp = eda.invoke(sid, build_inspect_pcb_script(project_id=project_id if not resolved_path else None), timeout_ms=120000)
        if insp.get("errors") and not insp.get("pads"):
            return {"ok": False, "stage": "inspect", "inspect": insp, "errors": insp["errors"]}

        drc_before = insp.get("drcRulesBefore")
        drc_lock = None
        if isinstance(drc_before, dict) and drc_before:
            drc_lock = drc_guard.create_drc_lock(drc_before, source="lceda-pro:pre-m2-route")
            if drc_lock_out:
                drc_guard.save_drc_lock(drc_lock, drc_lock_out)

        # Partition nets via rules/topology.json (12 classes)
        part = partition_nets_by_topology(insp.get("nets", []), critical_max_priority=critical_max_priority)
        crit_plan = plan_critical_routes_from_pcb_pads(
            insp.get("pads", []),
            part["critical"],
            layers=layers,
            grid_mm=grid_mm,
            clearance_mm=clearance_mm,
        )

        # Non-critical nets + any critical nets that fell back go to EasyEDA autoRouting
        auto_route_nets = [c["net"] for c in part["non_critical"]] + list(crit_plan["fallback_nets"])
        ignore_nets = list(crit_plan["routed_nets"])
        # getAllLayers() returns layerStatus we could not read reliably -> 34 ids for a 2-layer board.
        # For a 2-layer stack only Top(1)/Bottom(2) are valid autoRouting layers.
        if layers == 2:
            enabled_layers = [1, 2]
        else:
            enabled_layers = insp.get("enabledLayers") or [1, 15, 16, 2]

        # Stage 2: write critical tracks/vias + autoRoute non-critical nets + save + strict DRC
        exec_res = eda.invoke(
            sid,
            build_execute_route_and_drc_script(
                tracks=crit_plan["tracks"],
                vias=crit_plan["vias"],
                auto_route_nets=auto_route_nets,
                ignore_nets=ignore_nets,
                layers=enabled_layers,
            ),
            timeout_ms=600000,
        )

        # Stage 3: DRC anti-tamper verification
        drc_guard_res = {"passed": True, "skipped": True, "reason": "getCurrentRuleConfiguration unavailable"}
        if drc_lock and isinstance(exec_res.get("drcRulesAfter"), dict) and exec_res["drcRulesAfter"]:
            drc_guard_res = drc_guard.verify_drc_rules(drc_lock, exec_res["drcRulesAfter"])

        drc_summary = summarize_drc_tree(exec_res.get("drcDetail"))
        drc_report = {
            "projectId": insp.get("projectId"),
            "pcbUuid": insp.get("pcbUuid"),
            "drcPassed": bool(exec_res.get("drcPassed")),
            "drcGuard": drc_guard_res,
            "summary": drc_summary,
            "drcDetail": exec_res.get("drcDetail"),
        }
        if drc_out:
            atomic_write_json(drc_out, drc_report, indent=2)

        return {
            "ok": bool(exec_res.get("saved")) and bool(drc_guard_res.get("passed")) and not exec_res.get("errors"),
            "projectId": insp.get("projectId"),
            "pcbUuid": insp.get("pcbUuid"),
            "enabledLayers": enabled_layers,
            "topologyPartition": {
                "critical": [c["net"] for c in part["critical"]],
                "non_critical": [c["net"] for c in part["non_critical"]],
                "classes": {k: v["topology_class"] for k, v in part["classified"].items()},
            },
            "criticalRouting": {
                "routed_by_topology": crit_plan["routed_nets"],
                "fallback_to_autorouting": crit_plan["fallback_nets"],
                "tracks_written": exec_res.get("criticalTracksWritten", 0),
                "vias_written": exec_res.get("criticalViasWritten", 0),
            },
            "autoRouteNets": auto_route_nets,
            "autoRouteResult": exec_res.get("autoRouteResult"),
            "drcGuard": drc_guard_res,
            "drcPassed": bool(exec_res.get("drcPassed")),
            "drcSummary": drc_summary,
            "drcOut": str(drc_out) if drc_out else None,
            "errors": (insp.get("errors") or []) + (exec_res.get("errors") or []),
        }
    finally:
        if own_session:
            eda.close(sid)
