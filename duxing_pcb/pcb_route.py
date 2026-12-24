# -*- coding: utf-8 -*-
"""M2 PCB Routing Orchestrator: topology-first critical nets + EasyEDA autoRouting non-critical nets + DRC guard.

Fixes verified against real EasyEDA Pro M2 run (m2-drc-report.json / m2-route-report.json):
  1. Ensures a valid BOARD_OUTLINE (layer 11) polyline exists around existing components (NO autoLayout()).
  2. Uses string 'keep' for EPCB_AutoRoutingExistingPrimitiveMode.KEEP (fixes autoRouting 0ms rejection).
  3. Idempotent clean of prior tracks/vias before writing new routes (preserves all components & pads).
  4. Exact pad-center landing on pad's own copper layer + automatic via when grid segment arrives on
     opposite layer (eliminates 0.25mm grid-snap misses & floating bottom-layer tracks on Top SMD pads).
  5. If EasyEDA autoRouting fails/skips any non-critical net, falls back to exact-pad 45-deg PathFinder
     while keeping drc-guard locked (zero DRC rule tampering).
"""
from __future__ import annotations

import json
import math
import time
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
    grid_mm: float = 0.25,
    clearance_mm: float = 0.2,
) -> dict[str, Any]:
    """Route selected nets from measured EasyEDA PCB pad coordinates with exact same-layer pad landing."""
    if not pads or not critical_specs:
        return {"tracks": [], "vias": [], "routed_nets": [], "fallback_nets": [c["net"] for c in critical_specs]}

    xs_mm = [float(p["x_mil"]) * MIL_MM for p in pads]
    ys_mm = [float(p["y_mil"]) * MIL_MM for p in pads]
    pad_margin_mm = 4.0
    ox = min(xs_mm) - pad_margin_mm
    oy = min(ys_mm) - pad_margin_mm
    board_w = max(10.0, (max(xs_mm) - min(xs_mm)) + 2.0 * pad_margin_mm)
    board_h = max(10.0, (max(ys_mm) - min(ys_mm)) + 2.0 * pad_margin_mm)

    placements: list[dict[str, Any]] = []
    by_net: dict[str, list[str]] = {}
    pads_by_net: dict[str, list[dict[str, Any]]] = {}
    for idx, p in enumerate(pads):
        ref = f"P{idx}"
        px = float(p["x_mil"]) * MIL_MM - ox
        py = float(p["y_mil"]) * MIL_MM - oy
        pw = max(0.25, float(p.get("w_mil") or 16.0) * MIL_MM)
        ph = max(0.25, float(p.get("h_mil") or 16.0) * MIL_MM)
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
            pads_by_net.setdefault(net, []).append({
                "x_mil": float(p["x_mil"]),
                "y_mil": float(p["y_mil"]),
                "layer": int(p.get("layer", 1)) if int(p.get("layer", 1)) in (1, 2) else 1,
                "is_th": int(p.get("layer", 1)) not in (1, 2),
            })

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
    vias: list[dict[str, Any]] = []
    via_keys: set[tuple[str, int, int]] = set()

    def _add_via(net: str, x_mil: float, y_mil: float) -> None:
        key = (net, int(round(x_mil)), int(round(y_mil)))
        if key not in via_keys:
            via_keys.add(key)
            vias.append({"net": net, "x_mil": round(x_mil, 3), "y_mil": round(y_mil, 3), "drill_mil": 12, "outer_mil": 24})

    for v in res.get("vias", []):
        if v["net"] in unrouted_nets:
            continue
        _add_via(v["net"], (float(v["x"]) + ox) / MIL_MM, (float(v["y"]) + oy) / MIL_MM)

    # Collect per-net segment endpoints (with their copper layer) for exact pad-center landing
    net_endpoints: dict[str, list[tuple[float, float, int, int]]] = {}
    for seg in res.get("segments", []):
        if seg["net"] in unrouted_nets:
            continue
        pts = seg.get("points", [])
        if len(pts) < 2:
            continue
        w_mil = max(6, int(round(float(seg.get("width_mm", 0.25)) / MIL_MM)))
        lyr_id = layer_map.get(int(seg.get("layer", 0)), 1)
        mil_pts = [(round((float(pt["x"]) + ox) / MIL_MM, 3), round((float(pt["y"]) + oy) / MIL_MM, 3)) for pt in pts]
        for (x1, y1), (x2, y2) in zip(mil_pts, mil_pts[1:]):
            if math.hypot(x2 - x1, y2 - y1) < 0.2:
                continue
            tracks.append({
                "net": seg["net"],
                "topology_class": seg.get("topology_class", "signal_std"),
                "layer": lyr_id,
                "x1_mil": x1, "y1_mil": y1,
                "x2_mil": x2, "y2_mil": y2,
                "width_mil": w_mil,
            })
        net_endpoints.setdefault(seg["net"], []).append((mil_pts[0][0], mil_pts[0][1], lyr_id, w_mil))
        net_endpoints.setdefault(seg["net"], []).append((mil_pts[-1][0], mil_pts[-1][1], lyr_id, w_mil))

    # Exact pad-center landing: bridge any grid-snap offset & layer mismatch right onto the pad center
    for net in routed_nets:
        eps = net_endpoints.get(net, [])
        if not eps:
            continue
        for pad in pads_by_net.get(net, []):
            px, py, plyr = pad["x_mil"], pad["y_mil"], pad["layer"]
            ex, ey, elyr, ew = min(eps, key=lambda e: math.hypot(e[0] - px, e[1] - py))
            dist = math.hypot(ex - px, ey - py)
            if not pad["is_th"] and elyr != plyr:
                # Place a transition via at the nearest grid endpoint, then land on pad's copper layer
                _add_via(net, ex, ey)
                if dist >= 0.2:
                    tracks.append({
                        "net": net,
                        "topology_class": "pad_landing",
                        "layer": plyr,
                        "x1_mil": ex, "y1_mil": ey,
                        "x2_mil": round(px, 3), "y2_mil": round(py, 3),
                        "width_mil": ew,
                    })
            elif dist >= 0.2:
                tracks.append({
                    "net": net,
                    "topology_class": "pad_landing",
                    "layer": plyr,
                    "x1_mil": ex, "y1_mil": ey,
                    "x2_mil": round(px, 3), "y2_mil": round(py, 3),
                    "width_mil": ew,
                })

    return {
        "tracks": tracks,
        "vias": vias,
        "routed_nets": routed_nets,
        "fallback_nets": fallback_nets,
        "stats": res.get("stats", {}),
    }


def build_inspect_pcb_script(project_id: str | None = None) -> str:
    """JS Stage 1: open/activate PCB (NO autoLayout), ensure board outline, snapshot DRC rules & real pads."""
    return "\n".join([
        "const out = { projectId: null, pcbUuid: null, enabledLayers: [], hasBoardOutline: false, outlineCreated: false, pads: [], nets: [], drcRulesBefore: null, errors: [] };",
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
        "  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;",
        "  for (const p of rawPads) {",
        "    if (!p || typeof p.getState_X !== 'function') continue;",
        "    const px = Number(p.getState_X()), py = Number(p.getState_Y());",
        "    if (px < minX) minX = px; if (px > maxX) maxX = px;",
        "    if (py < minY) minY = py; if (py > maxY) maxY = py;",
        "    const net = (typeof p.getState_Net === 'function' ? String(p.getState_Net() || '') : '').trim();",
        "    if (net) netSet.add(net);",
        "    const padShape = typeof p.getState_Pad === 'function' ? p.getState_Pad() : null;",
        "    const wMil = Array.isArray(padShape) && padShape.length >= 2 ? Number(padShape[1]) || 16 : 16;",
        "    const hMil = Array.isArray(padShape) && padShape.length >= 3 ? Number(padShape[2]) || 16 : wMil;",
        "    out.pads.push({",
        "      padNumber: typeof p.getState_PadNumber === 'function' ? String(p.getState_PadNumber() || '') : '',",
        "      net,",
        "      layer: typeof p.getState_Layer === 'function' ? Number(p.getState_Layer()) : 1,",
        "      x_mil: px, y_mil: py, w_mil: wMil, h_mil: hMil,",
        "    });",
        "  }",
        "  out.nets = Array.from(netSet).sort();",
        "  // Ensure a closed BOARD_OUTLINE (layer 11) exists so EasyEDA autoRouting can compute routing area",
        "  try {",
        "    const polys = (eda.pcb_PrimitivePolyline && eda.pcb_PrimitivePolyline.getAll) ? (await eda.pcb_PrimitivePolyline.getAll() || []) : [];",
        "    out.hasBoardOutline = polys.some(pl => pl && typeof pl.getState_Layer === 'function' && Number(pl.getState_Layer()) === 11);",
        "    if (!out.hasBoardOutline && isFinite(minX) && eda.pcb_MathPolygon && eda.pcb_PrimitivePolyline) {",
        "      const padM = 200;",
        "      const rx = Math.floor(minX - padM), ry = Math.floor(minY - padM);",
        "      const rw = Math.ceil((maxX - minX) + 2 * padM), rh = Math.ceil((maxY - minY) + 2 * padM);",
        "      const rectPoly = eda.pcb_MathPolygon.createPolygon(['R', rx, ry, rw, rh, 0, 0]);",
        "      if (rectPoly) {",
        "        await eda.pcb_PrimitivePolyline.create('', 11, rectPoly, 10, false);",
        "        out.hasBoardOutline = true; out.outlineCreated = true;",
        "      }",
        "    }",
        "  } catch (e) { out.errors.push('boardOutline: ' + String(e && e.message || e)); }",
        "} catch (e) { out.errors.push('inspect: ' + String(e && e.message || e)); }",
        "return out;",
    ])


def build_execute_route_and_drc_script(
    tracks: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    auto_route_nets: list[str],
    ignore_nets: list[str],
    layers: list[int],
    clean_existing: bool = True,
    fallback_tracks: list[dict[str, Any]] | None = None,
    fallback_vias: list[dict[str, Any]] | None = None,
) -> str:
    """JS Stage 2: clean old copper tracks/vias (keeps components), write critical tracks, run autoRouting, fallback if needed, save & strict DRC."""
    return "\n".join([
        "const out = { commandGroupCommitted: null, cleanedTracks: 0, cleanedVias: 0, criticalTracksWritten: 0, criticalViasWritten: 0, autoRouteResult: null, fallbackTracksWritten: 0, fallbackViasWritten: 0, drcRulesAfter: null, drcPassed: false, drcDetail: null, saved: false, errors: [] };",
        f"const tracks = {json.dumps(tracks, ensure_ascii=False)};",
        f"const vias = {json.dumps(vias, ensure_ascii=False)};",
        f"const autoRouteNets = {json.dumps(auto_route_nets, ensure_ascii=False)};",
        f"const ignoreNets = {json.dumps(ignore_nets, ensure_ascii=False)};",
        f"const enabledLayers = {json.dumps(layers, ensure_ascii=False)};",
        f"const cleanExisting = {'true' if clean_existing else 'false'};",
        f"const fbTracks = {json.dumps(fallback_tracks or [], ensure_ascii=False)};",
        f"const fbVias = {json.dumps(fallback_vias or [], ensure_ascii=False)};",
        "try {",
        "  // 0. Idempotent cleanup of prior copper tracks/vias ONLY (never touches components or layout)",
        "  if (cleanExisting) {",
        "    try {",
        "      const oldLines = await eda.pcb_PrimitiveLine.getAll() || [];",
        "      const copperIds = oldLines.filter(l => l && typeof l.getState_Layer === 'function' && enabledLayers.includes(Number(l.getState_Layer()))).map(l => l.getState_PrimitiveId());",
        "      if (copperIds.length) { await eda.pcb_PrimitiveLine.delete(copperIds); out.cleanedTracks = copperIds.length; }",
        "      const oldVias = await eda.pcb_PrimitiveVia.getAll() || [];",
        "      const viaIds = oldVias.map(v => v && v.getState_PrimitiveId ? v.getState_PrimitiveId() : null).filter(Boolean);",
        "      if (viaIds.length) { await eda.pcb_PrimitiveVia.delete(viaIds); out.cleanedVias = viaIds.length; }",
        "    } catch (e) { out.errors.push('cleanExisting: ' + String(e && e.message || e)); }",
        "  }",
        "",
        "  // 1. Write topology-constrained critical net tracks & vias",
        "  if (tracks.length || vias.length) {",
        "    let grpId = null;",
        "    try { const grp = await eda.pcb_Document.beginCommandGroup('duxing_m2_critical_topology'); grpId = (grp && grp.groupId) ? grp.groupId : null; if (!grpId) out.errors.push('beginCommandGroup returned no groupId: ' + JSON.stringify(grp)); } catch (e) { out.errors.push('beginCommandGroup: ' + String(e && e.message || e)); }",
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
        "    if (grpId) { try { out.commandGroupCommitted = await eda.pcb_Document.commitCommandGroup(grpId); if (!out.commandGroupCommitted) out.errors.push('commitCommandGroup returned false'); } catch (e) { out.errors.push('commitCommandGroup: ' + String(e && e.message || e)); } }",
        "  }",
        "",
        "  // 2. Route non-critical nets via EasyEDA autoRouting({layers, cornerStyle: 0, optimization: 1, existingPrimitiveMode: 'keep'})",
        "  let needFallback = false;",
        "  if (autoRouteNets.length) {",
        "    const props = { layers: enabledLayers, cornerStyle: 0, optimization: 1, existingPrimitiveMode: 'keep', RoutingNets: autoRouteNets };",
        "    if (ignoreNets.length) props.ignoreNets = ignoreNets;",
        "    out.autoRouteResult = await eda.pcb_Document.autoRouting(props);",
        "    if (!out.autoRouteResult || !out.autoRouteResult.success || Number(out.autoRouteResult.successNetsCount || 0) < autoRouteNets.length) {",
        "      needFallback = true;",
        "    }",
        "  }",
        "",
        "  // 2b. If EasyEDA autoRouting returned success=false / 0 routed, apply precomputed exact-pad fallback for failed non-critical nets",
        "  if (needFallback && (fbTracks.length || fbVias.length)) {",
        "    const failedSet = new Set((out.autoRouteResult && Array.isArray(out.autoRouteResult.failedNets)) ? out.autoRouteResult.failedNets : autoRouteNets);",
        "    for (const t of fbTracks) {",
        "      if (!failedSet.has(t.net)) continue;",
        "      try {",
        "        const res = await eda.pcb_PrimitiveLine.create(t.net, t.layer, t.x1_mil, t.y1_mil, t.x2_mil, t.y2_mil, t.width_mil, false);",
        "        if (res) out.fallbackTracksWritten += 1;",
        "      } catch (e) { out.errors.push('fbTrack ' + t.net + ': ' + String(e && e.message || e)); }",
        "    }",
        "    for (const v of fbVias) {",
        "      if (!failedSet.has(v.net)) continue;",
        "      try {",
        "        const res = await eda.pcb_PrimitiveVia.create(v.net, v.x_mil, v.y_mil, v.drill_mil, v.outer_mil);",
        "        if (res) out.fallbackViasWritten += 1;",
        "      } catch (e) { out.errors.push('fbVia ' + v.net + ': ' + String(e && e.message || e)); }",
        "    }",
        "  }",
        "",
        "  // 3. Save, snapshot DRC rules post-route (anti-tamper guard), and run strict 3-arg DRC",
        "  await eda.pcb_Document.save();",
        "  await new Promise(r => setTimeout(r, 1500));",
        "  await eda.pcb_Document.save();",
        "  out.saved = true;",
        "  try { out.drcRulesAfter = await eda.pcb_Drc.getCurrentRuleConfiguration(); } catch (e) { out.errors.push('drcRulesAfter: ' + String(e)); }",
        "  out.drcPassed = await eda.pcb_Drc.check(true, false, false);",
        "  out.drcDetail = await eda.pcb_Drc.check(true, false, true);",
        "} catch (e) { out.errors.push('execute: ' + String(e && e.message || e)); }",
        "return out;",
    ])


def _count_epcb2_primitives(eprj3_path: str | Path) -> dict[str, Any]:
    """Count persisted (non-deleted) LINE / VIA records in pcb/*.epcb2 on disk."""
    base = Path(eprj3_path)
    if base.is_file():
        base = base.parent
    pcbd = base / "pcb"
    epcbs = sorted(pcbd.glob("*.epcb2")) if pcbd.is_dir() else sorted(base.rglob("*.epcb2"))
    if not epcbs:
        return {"files": 0, "size": 0, "lines": 0, "vias": 0}
    target = epcbs[0]
    lines_n = vias_n = 0
    for raw in target.read_text(encoding="utf-8", errors="ignore").splitlines():
        if '||""' in raw:
            continue
        if '"type":"LINE"' in raw or '"type": "LINE"' in raw:
            lines_n += 1
        elif '"type":"VIA"' in raw or '"type": "VIA"' in raw:
            vias_n += 1
    return {"files": len(epcbs), "path": str(target), "size": target.stat().st_size, "lines": lines_n, "vias": vias_n}


def locate_project_eprj3(project_name_or_id: str) -> str | None:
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
    grid_mm: float = 0.25,
    clearance_mm: float = 0.2,
    drc_out: str | Path | None = None,
    drc_lock_out: str | Path | None = None,
) -> dict[str, Any]:
    """Execute M2 hybrid routing inside one headless session with DRC anti-tamper guard."""
    resolved_path = project_path
    if not resolved_path and not session and project_id:
        resolved_path = locate_project_eprj3(project_id)
    if resolved_path and Path(resolved_path).is_dir():
        eprjs = sorted(Path(resolved_path).glob("*.eprj3"))
        if eprjs:
            resolved_path = str(eprjs[0])

    own_session = session is None
    sid = session if session is not None else eda.open_project(path=resolved_path, headless=True)
    try:
        insp = eda.invoke(sid, build_inspect_pcb_script(project_id=project_id if not resolved_path else None), timeout_ms=120000)
        if insp.get("errors") and not insp.get("pads"):
            return {"ok": False, "stage": "inspect", "inspect": insp, "errors": insp["errors"]}

        drc_before = insp.get("drcRulesBefore")
        drc_lock = None
        if isinstance(drc_before, dict) and drc_before:
            drc_lock = drc_guard.create_drc_lock(drc_before, source="lceda-pro:pre-m2-route")
            if drc_lock_out:
                drc_guard.save_drc_lock(drc_lock, drc_lock_out)

        part = partition_nets_by_topology(insp.get("nets", []), critical_max_priority=critical_max_priority)
        crit_plan = plan_critical_routes_from_pcb_pads(
            insp.get("pads", []),
            part["critical"],
            layers=layers,
            grid_mm=grid_mm,
            clearance_mm=clearance_mm,
        )

        # Precompute exact-pad fallback for non-critical nets in case EasyEDA autoRouting returns 0 routed
        auto_route_nets = [c["net"] for c in part["non_critical"]] + list(crit_plan["fallback_nets"])
        non_crit_specs = [part["classified"][n] for n in auto_route_nets if n in part["classified"]]
        fb_plan = plan_critical_routes_from_pcb_pads(
            insp.get("pads", []),
            non_crit_specs,
            layers=layers,
            grid_mm=grid_mm,
            clearance_mm=clearance_mm,
        ) if non_crit_specs else {"tracks": [], "vias": []}

        ignore_nets = list(crit_plan["routed_nets"])
        if layers == 2:
            enabled_layers = [1, 2]   # getAllLayers() returns 34 ids on a 2-layer board
        else:
            enabled_layers = insp.get("enabledLayers") or [1, 15, 16, 2]

        exec_res = eda.invoke(
            sid,
            build_execute_route_and_drc_script(
                tracks=crit_plan["tracks"],
                vias=crit_plan["vias"],
                auto_route_nets=auto_route_nets,
                ignore_nets=ignore_nets,
                layers=enabled_layers,
                clean_existing=True,
                fallback_tracks=fb_plan["tracks"],
                fallback_vias=fb_plan["vias"],
            ),
            timeout_ms=600000,
        )

        # --- Disk persistence barrier: save() == true does NOT mean .epcb2 was written.
        expected_vias = int(exec_res.get("criticalViasWritten", 0)) + int(exec_res.get("fallbackViasWritten", 0))
        expected_lines = int(exec_res.get("criticalTracksWritten", 0)) + int(exec_res.get("fallbackTracksWritten", 0))
        disk_state: dict[str, Any] = {}
        if resolved_path:
            for attempt in range(16):
                disk_state = _count_epcb2_primitives(resolved_path)
                if disk_state.get("vias", 0) >= expected_vias and disk_state.get("lines", 0) >= expected_lines:
                    break
                if attempt in (4, 10):
                    try:
                        eda.invoke(sid, "await eda.pcb_Document.save(); return { resaved: true };", timeout_ms=30000)
                    except Exception:
                        pass
                time.sleep(0.5)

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
            "hasBoardOutline": insp.get("hasBoardOutline", False),
            "outlineCreated": insp.get("outlineCreated", False),
            "enabledLayers": enabled_layers,
            "cleanedPrior": {"tracks": exec_res.get("cleanedTracks", 0), "vias": exec_res.get("cleanedVias", 0)},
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
            "fallbackWritten": {"tracks": exec_res.get("fallbackTracksWritten", 0), "vias": exec_res.get("fallbackViasWritten", 0)},
            "drcGuard": drc_guard_res,
            "drcPassed": bool(exec_res.get("drcPassed")),
            "drcSummary": drc_summary,
            "drcOut": str(drc_out) if drc_out else None,
            "commandGroupCommitted": exec_res.get("commandGroupCommitted"),
            "diskPersist": disk_state,
            "expectedDisk": {"lines": expected_lines, "vias": expected_vias},
            "errors": (insp.get("errors") or []) + (exec_res.get("errors") or []),
        }
    finally:
        if own_session:
            eda.close(sid)
