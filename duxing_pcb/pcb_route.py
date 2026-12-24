# -*- coding: utf-8 -*-
"""M2 PCB Routing Orchestrator: unified topology-aware routing + DRC-feedback keepout pass + DRC guard."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from . import drc_guard, eda, router, rules
from ._io import atomic_write_json
from .footprint import Footprint, Pad

MIL_MM = 0.0254


def summarize_drc_tree(drc_detail: Any) -> dict[str, Any]:
    categories: dict[str, int] = {}
    subcategories: dict[str, int] = {}
    total = same_footprint_count = connection_count = 0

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

    return {
        "total_violations": total,
        "design_violations": max(0, total - same_footprint_count),
        "connection_errors": connection_count,
        "same_footprint_library_defects": same_footprint_count,
        "by_category": categories,
        "by_subcategory": subcategories,
    }


def extract_drc_obstacle_keepouts(drc_detail: Any) -> list[dict[str, float]]:
    """Extract footprint-embedded Slot Region / Hole / Cutout keepouts from DRC clearance violations.

    EasyEDA DRC `errData.position` is in 10-mil units (`x_mil = pos.x * 10`, `y_mil = pos.y * 10`).
    Feeding discovered non-API footprint obstacles back into the router closes the DRC loop
    deterministically without ever touching or relaxing DRC rules.
    """
    keepouts: list[dict[str, float]] = []
    seen: set[tuple[int, int]] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if "list" in node and isinstance(node["list"], list):
            _walk(node["list"])
            return
        etype = str(node.get("errorType") or "").lower()
        otype = str(node.get("errorObjType") or "").lower()
        if "clearance" in etype and ("slot" in otype or "hole" in otype or "outline" in otype):
            pos = node.get("pos") or ((node.get("explanation") or {}).get("errData") or {}).get("position")
            if isinstance(pos, dict) and pos.get("x") is not None and pos.get("y") is not None:
                xm = float(pos["x"]) * 10.0
                ym = float(pos["y"]) * 10.0
                key = (int(round(xm / 10.0)), int(round(ym / 10.0)))
                if key not in seen:
                    seen.add(key)
                    half = 16.0  # 16 mil (~0.4 mm) keepout box around discovered footprint-embedded obstacle
                    keepouts.append({
                        "minX_mil": round(xm - half, 3),
                        "minY_mil": round(ym - half, 3),
                        "maxX_mil": round(xm + half, 3),
                        "maxY_mil": round(ym + half, 3),
                    })

    _walk(drc_detail)
    return keepouts


def partition_nets_by_topology(
    net_names: list[str],
    critical_max_priority: int = 2,
    topo: dict | None = None,
) -> dict[str, Any]:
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
        (critical if info["priority"] <= critical_max_priority else non_critical).append(info)
    critical.sort(key=lambda x: (x["priority"], x["net"]))
    non_critical.sort(key=lambda x: x["net"])
    return {"classified": classified, "critical": critical, "non_critical": non_critical}


def _pad_rotated_wh_mm(w_mil: float, h_mil: float, rot_deg: float) -> tuple[float, float]:
    rad = math.radians(rot_deg % 180.0)
    c, s = abs(math.cos(rad)), abs(math.sin(rad))
    return max(0.25, (w_mil * c + h_mil * s) * MIL_MM), max(0.25, (w_mil * s + h_mil * c) * MIL_MM)


def _seg_to_rect_dist_mil(x1: float, y1: float, x2: float, y2: float, rx0: float, ry0: float, rx1: float, ry1: float) -> float:
    best = 1e9
    for k in range(11):
        t = k / 10.0
        px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        d = math.hypot(max(rx0 - px, 0.0, px - rx1), max(ry0 - py, 0.0, py - ry1))
        if d < best:
            best = d
    return best


def plan_critical_routes_from_pcb_pads(
    pads: list[dict[str, Any]],
    critical_specs: list[dict[str, Any]],
    layers: int = 2,
    grid_mm: float = 0.2,
    clearance_mm: float = 0.2,
    holes: list[dict[str, Any]] | None = None,
    slots: list[dict[str, Any]] | None = None,
    fills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not pads or not critical_specs:
        return {"tracks": [], "vias": [], "routed_nets": [], "fallback_nets": [c["net"] for c in critical_specs], "unrouted_edges": []}

    xs_mm = [float(p["x_mil"]) * MIL_MM for p in pads]
    ys_mm = [float(p["y_mil"]) * MIL_MM for p in pads]
    pad_margin_mm = 5.0
    ox = min(xs_mm) - pad_margin_mm
    oy = min(ys_mm) - pad_margin_mm
    board_w = max(12.0, (max(xs_mm) - min(xs_mm)) + 2.0 * pad_margin_mm)
    board_h = max(12.0, (max(ys_mm) - min(ys_mm)) + 2.0 * pad_margin_mm)

    placements: list[dict[str, Any]] = []
    footprints: dict[str, Footprint] = {}
    by_net: dict[str, list[str]] = {}
    pads_by_net: dict[str, list[dict[str, Any]]] = {}
    all_pad_boxes_mil: list[tuple[str, int, bool, float, float, float, float]] = []
    all_slot_boxes_mil: list[tuple[float, float, float, float]] = []
    hole_keepouts: list[dict[str, Any]] = []
    slot_keepouts: list[dict[str, Any]] = []
    fill_keepouts: list[dict[str, Any]] = []

    for idx, p in enumerate(pads):
        ref = f"P{idx}"
        rot = float(p.get("rotation") or 0.0)
        w_mil = float(p.get("w_mil") or 16.0)
        h_mil = float(p.get("h_mil") or 16.0)
        if p.get("bbox_minX_mil") is not None and p.get("bbox_maxX_mil") is not None:
            bx0, bx1 = float(p["bbox_minX_mil"]), float(p["bbox_maxX_mil"])
            by0, by1 = float(p["bbox_minY_mil"]), float(p["bbox_maxY_mil"])
            px = ((bx0 + bx1) * 0.5) * MIL_MM - ox
            py = ((by0 + by1) * 0.5) * MIL_MM - oy
            pw = max(0.25, abs(bx1 - bx0) * MIL_MM)
            ph = max(0.25, abs(by1 - by0) * MIL_MM)
        else:
            px = float(p["x_mil"]) * MIL_MM - ox
            py = float(p["y_mil"]) * MIL_MM - oy
            pw, ph = _pad_rotated_wh_mm(w_mil, h_mil, rot)

        raw_layer = int(p.get("layer", 1))
        hole_info = p.get("hole")
        net = str(p.get("net") or "").strip()
        is_th = (raw_layer not in (1, 2)) or (hole_info is not None)
        fp_layer = 12 if is_th else raw_layer

        if isinstance(hole_info, list) and len(hole_info) >= 2:
            htype = str(hole_info[0]).upper()
            if htype == "SLOT" and len(hole_info) >= 3:
                sw, slen = _pad_rotated_wh_mm(float(hole_info[1]), float(hole_info[2]), rot)
                if not net:
                    slot_keepouts.append({"x0": px - sw / 2.0, "y0": py - slen / 2.0, "x1": px + sw / 2.0, "y1": py + slen / 2.0})
                    all_slot_boxes_mil.append((
                        float(p["x_mil"]) - (sw / MIL_MM) / 2.0, float(p["y_mil"]) - (slen / MIL_MM) / 2.0,
                        float(p["x_mil"]) + (sw / MIL_MM) / 2.0, float(p["y_mil"]) + (slen / MIL_MM) / 2.0,
                    ))
                else:
                    pw, ph = max(pw, sw + 0.10), max(ph, slen + 0.10)
            else:
                hdia_mm = max(0.3, float(hole_info[1]) * MIL_MM)
                if not net:
                    hole_keepouts.append({"x": px, "y": py, "diameter_mm": hdia_mm, "keepout_r": hdia_mm / 2.0 + 0.05})
                else:
                    pw, ph = max(pw, hdia_mm + 0.08), max(ph, hdia_mm + 0.08)

        placements.append({"refdes": ref, "x": round(px - pw / 2.0, 4), "y": round(py - ph / 2.0, 4), "w": round(pw, 4), "h": round(ph, 4)})
        footprints[ref] = Footprint(
            refdes=ref, device="PAD", package="PAD",
            bbox_min_x=-pw / 2.0, bbox_min_y=-ph / 2.0, bbox_w=pw, bbox_h=ph,
            pads=[Pad(number="1", x=0.0, y=0.0, w=pw, h=ph, shape="rect", layer=fp_layer)],
        )

        rw_mil, rh_mil = pw / MIL_MM, ph / MIL_MM
        cx_mil = (px + ox) / MIL_MM
        cy_mil = (py + oy) / MIL_MM
        all_pad_boxes_mil.append((
            net, 1 if is_th else raw_layer, is_th,
            cx_mil - rw_mil / 2.0, cy_mil - rh_mil / 2.0,
            cx_mil + rw_mil / 2.0, cy_mil + rh_mil / 2.0,
        ))

        if net:
            by_net.setdefault(net, []).append(f"{ref}.1")
            pads_by_net.setdefault(net, []).append({
                "x_mil": float(p["x_mil"]), "y_mil": float(p["y_mil"]),
                "min_dim_mil": min(w_mil, h_mil),
                "layer": 1 if is_th else raw_layer, "is_th": is_th,
            })

    for h in (holes or []):
        hx, hy = float(h["x_mil"]) * MIL_MM - ox, float(h["y_mil"]) * MIL_MM - oy
        hd = max(0.3, float(h.get("diameter_mil") or 30.0) * MIL_MM)
        hole_keepouts.append({"x": hx, "y": hy, "diameter_mm": hd, "keepout_r": hd / 2.0 + 0.05})
    for sl in (slots or []):
        sx0_mil, sy0_mil = float(sl["minX_mil"]), float(sl["minY_mil"])
        sx1_mil, sy1_mil = float(sl["maxX_mil"]), float(sl["maxY_mil"])
        slot_keepouts.append({
            "x0": sx0_mil * MIL_MM - ox, "y0": sy0_mil * MIL_MM - oy,
            "x1": sx1_mil * MIL_MM - ox, "y1": sy1_mil * MIL_MM - oy,
        })
        all_slot_boxes_mil.append((sx0_mil, sy0_mil, sx1_mil, sy1_mil))
    for fl in (fills or []):
        fill_keepouts.append({
            "layer": int(fl.get("layer", 1)),
            "net": str(fl.get("net") or ""),
            "x0": float(fl["minX_mil"]) * MIL_MM - ox, "y0": float(fl["minY_mil"]) * MIL_MM - oy,
            "x1": float(fl["maxX_mil"]) * MIL_MM - ox, "y1": float(fl["maxY_mil"]) * MIL_MM - oy,
        })

    nets_in = [
        {"name": spec["net"], "net_class": spec["topology_class"], "width_mm": spec["default_width_mm"], "nodes": by_net[spec["net"]]}
        for spec in critical_specs if len(by_net.get(spec["net"], [])) >= 2
    ]
    if not nets_in:
        return {"tracks": [], "vias": [], "routed_nets": [], "fallback_nets": [], "unrouted_edges": []}

    res = router.route(
        board_w, board_h, placements, nets_in,
        width_mm=0.25, clearance_mm=clearance_mm, grid_mm=grid_mm, layers=layers,
        footprints=footprints, mounting_holes=hole_keepouts,
        slot_keepouts=slot_keepouts, fill_keepouts=fill_keepouts,
        allow_45=True, auto_return_vias=False,
    )

    unrouted_edges = list(res.get("unrouted", []))
    unrouted_nets = {u["net"] for u in unrouted_edges}
    routed_nets = sorted({n["name"] for n in nets_in if n["name"] not in unrouted_nets})
    fallback_nets = sorted(unrouted_nets)

    layer_map = {0: 1, 1: 2} if layers == 2 else {0: 1, 1: 15, 2: 16, 3: 2}
    tracks: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    via_keys: set[tuple[str, int, int]] = set()
    net_endpoints: dict[str, list[tuple[float, float, int, int]]] = {}
    net_default_w_mil = {n["name"]: max(6, int(round(float(n["width_mm"]) / MIL_MM))) for n in nets_in}

    def _add_via(net: str, x_mil: float, y_mil: float, w_mil: int = 10) -> None:
        rx, ry = round(x_mil, 3), round(y_mil, 3)
        key = (net, int(round(rx)), int(round(ry)))
        if key not in via_keys:
            via_keys.add(key)
            vias.append({"net": net, "x_mil": rx, "y_mil": ry, "drill_mil": 12, "outer_mil": 24})
        net_endpoints.setdefault(net, []).append((rx, ry, 1, w_mil))
        net_endpoints.setdefault(net, []).append((rx, ry, 2, w_mil))

    for v in res.get("vias", []):
        wn = net_default_w_mil.get(v["net"], 10)
        _add_via(v["net"], (float(v["x"]) + ox) / MIL_MM, (float(v["y"]) + oy) / MIL_MM, w_mil=wn)

    def _safe_width_mil(net: str, lyr_id: int, x1: float, y1: float, x2: float, y2: float, w_mil: int) -> int:
        if w_mil <= 8:
            return w_mil
        out_w = w_mil
        min_pad_d = 1e9
        for pnet, plyr, p_th, rx0, ry0, rx1, ry1 in all_pad_boxes_mil:
            if pnet == net:
                continue
            if not p_th and plyr != lyr_id:
                continue
            if max(x1, x2) + out_w + 10 < rx0 or min(x1, x2) - out_w - 10 > rx1:
                continue
            if max(y1, y2) + out_w + 10 < ry0 or min(y1, y2) - out_w - 10 > ry1:
                continue
            d = _seg_to_rect_dist_mil(x1, y1, x2, y2, rx0, ry0, rx1, ry1)
            if d < min_pad_d:
                min_pad_d = d
        if min_pad_d - out_w / 2.0 < 6.5:
            out_w = max(8, min(out_w, int(math.floor((min_pad_d - 6.5) * 2.0))))
        min_slot_d = 1e9
        for sx0, sy0, sx1, sy1 in all_slot_boxes_mil:
            if max(x1, x2) + out_w + 16 < sx0 or min(x1, x2) - out_w - 16 > sx1:
                continue
            if max(y1, y2) + out_w + 16 < sy0 or min(y1, y2) - out_w - 16 > sy1:
                continue
            d = _seg_to_rect_dist_mil(x1, y1, x2, y2, sx0, sy0, sx1, sy1)
            if d < min_slot_d:
                min_slot_d = d
        if min_slot_d - out_w / 2.0 < 12.5:
            out_w = max(8, min(out_w, int(math.floor((min_slot_d - 12.5) * 2.0))))
        return out_w

    for seg in res.get("segments", []):
        pts = seg.get("points", [])
        if len(pts) < 2:
            continue
        w_mil = max(6, int(round(float(seg.get("width_mm", 0.25)) / MIL_MM)))
        lyr_id = layer_map.get(int(seg.get("layer", 0)), 1)
        mil_pts = [(round((float(pt["x"]) + ox) / MIL_MM, 3), round((float(pt["y"]) + oy) / MIL_MM, 3)) for pt in pts]
        for (x1, y1), (x2, y2) in zip(mil_pts, mil_pts[1:]):
            if math.hypot(x2 - x1, y2 - y1) < 0.2:
                continue
            seg_w = _safe_width_mil(seg["net"], lyr_id, x1, y1, x2, y2, w_mil)
            tracks.append({
                "net": seg["net"], "topology_class": seg.get("topology_class", "signal_std"),
                "layer": lyr_id, "x1_mil": x1, "y1_mil": y1, "x2_mil": x2, "y2_mil": y2, "width_mil": seg_w,
            })
        net_endpoints.setdefault(seg["net"], []).append((mil_pts[0][0], mil_pts[0][1], lyr_id, w_mil))
        net_endpoints.setdefault(seg["net"], []).append((mil_pts[-1][0], mil_pts[-1][1], lyr_id, w_mil))

    max_snap_mil = max(16.0, (grid_mm * 1.6) / MIL_MM)
    for net, eps in list(net_endpoints.items()):
        if not eps:
            continue
        for pad in pads_by_net.get(net, []):
            px, py, plyr = pad["x_mil"], pad["y_mil"], pad["layer"]
            near_same = [e for e in eps if (e[2] == plyr or pad["is_th"]) and math.hypot(e[0] - px, e[1] - py) <= max_snap_mil]
            near_any = [e for e in eps if math.hypot(e[0] - px, e[1] - py) <= max_snap_mil]
            pool = near_same if near_same else near_any
            if not pool:
                continue
            ex, ey, elyr, ew = min(pool, key=lambda e: math.hypot(e[0] - px, e[1] - py))
            dist = math.hypot(ex - px, ey - py)
            if not pad["is_th"] and elyr != plyr:
                _add_via(net, ex, ey, w_mil=ew)
            if dist >= 0.2:
                land_w = _safe_width_mil(net, plyr, ex, ey, round(px, 3), round(py, 3), ew)
                tracks.append({
                    "net": net, "topology_class": "pad_landing", "layer": plyr,
                    "x1_mil": ex, "y1_mil": ey, "x2_mil": round(px, 3), "y2_mil": round(py, 3), "width_mil": land_w,
                })

    return {
        "tracks": tracks, "vias": vias, "routed_nets": routed_nets,
        "fallback_nets": fallback_nets, "unrouted_edges": unrouted_edges, "stats": res.get("stats", {}),
    }


def _count_epcb2_primitives(eprj3_dir: str | Path) -> dict[str, Any]:
    base = Path(eprj3_dir)
    if base.is_file():
        base = base.parent
    epcbs = sorted((base / "pcb").glob("*.epcb2")) if (base / "pcb").is_dir() else sorted(base.rglob("*.epcb2"))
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


def build_inspect_pcb_script(project_id: str | None = None, layers_hint: int = 2) -> str:
    return "\n".join([
        "const out = { projectId: null, pcbUuid: null, enabledLayers: [], hasBoardOutline: false, outlineCreated: false, pads: [], holes: [], slots: [], fills: [], nets: [], drcRulesBefore: null, errors: [] };",
        "async function sleep(ms){ return new Promise(r => setTimeout(r, ms)); }",
        f"const targetProjectId = {json.dumps(project_id or '', ensure_ascii=False)};",
        f"const layersHint = {int(layers_hint)};",
        "try {",
        "  if (targetProjectId) {",
        "    const cur = eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null;",
        "    if (!cur || cur.uuid !== targetProjectId) {",
        "      await eda.dmt_Project.openProject(targetProjectId);",
        "      await eda.dmt_Project.waitForReady(targetProjectId, 30000);",
        "    }",
        "    out.projectId = targetProjectId;",
        "  } else {",
        "    try { await eda.dmt_Project.waitForReady(undefined, 30000); } catch (e) {}",
        "    const cur = eda.dmt_Project.getCurrentProjectInfo ? await eda.dmt_Project.getCurrentProjectInfo() : null;",
        "    out.projectId = cur && cur.uuid ? cur.uuid : null;",
        "  }",
        "  let pcbs = [];",
        "  for (let i = 0; i < 60 && !pcbs.length; i++) {",
        "    pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || [];",
        "    if (!pcbs.length) await sleep(500);",
        "  }",
        "  if (!pcbs.length) throw new Error('no PCB document found in project');",
        "  out.pcbUuid = pcbs[0].uuid;",
        "  const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);",
        "  await eda.dmt_EditorControl.waitForDocumentReady(tab, 20000);",
        "  await eda.dmt_EditorControl.activateDocument(tab);",
        "  if (layersHint === 2) { out.enabledLayers = [1, 2]; } else {",
        "    try {",
        "      const lyrs = await eda.pcb_Layer.getAllLayers() || [];",
        "      out.enabledLayers = lyrs.filter(l => l && l.layerStatus !== 'NOT_USED' && (l.id === 1 || l.id === 2 || (l.id >= 15 && l.id <= 46))).map(l => l.id);",
        "    } catch (e) { out.enabledLayers = [1, 2]; }",
        "    if (!out.enabledLayers.length) out.enabledLayers = [1, 2];",
        "  }",
        "  try { out.drcRulesBefore = await eda.pcb_Drc.getCurrentRuleConfiguration(); } catch (e) { out.errors.push('drcRulesBefore: ' + String(e)); }",
        "  async function _primBBox(prim) {",
        "    try {",
        "      if (eda.pcb_Primitive && eda.pcb_Primitive.getPrimitivesBBox) {",
        "        const b = await eda.pcb_Primitive.getPrimitivesBBox([prim]);",
        "        if (b && isFinite(b.minX) && isFinite(b.maxX) && isFinite(b.minY) && isFinite(b.maxY)) {",
        "          return { minX_mil: Number(b.minX), minY_mil: Number(b.minY), maxX_mil: Number(b.maxX), maxY_mil: Number(b.maxY) };",
        "        }",
        "      }",
        "    } catch (e) {}",
        "    return null;",
        "  }",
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
        "    const rot = typeof p.getState_Rotation === 'function' ? Number(p.getState_Rotation() || 0) : 0;",
        "    const hole = typeof p.getState_Hole === 'function' ? p.getState_Hole() : null;",
        "    const pbox = await _primBBox(p);",
        "    out.pads.push({",
        "      padNumber: typeof p.getState_PadNumber === 'function' ? String(p.getState_PadNumber() || '') : '',",
        "      net, layer: typeof p.getState_Layer === 'function' ? Number(p.getState_Layer()) : 1,",
        "      x_mil: px, y_mil: py, w_mil: wMil, h_mil: hMil, rotation: rot, hole: hole || null,",
        "      bbox_minX_mil: pbox ? pbox.minX_mil : null, bbox_minY_mil: pbox ? pbox.minY_mil : null,",
        "      bbox_maxX_mil: pbox ? pbox.maxX_mil : null, bbox_maxY_mil: pbox ? pbox.maxY_mil : null,",
        "    });",
        "  }",
        "  out.nets = Array.from(netSet).sort();",
        "  const seenSlotIds = new Set();",
        "  try {",
        "    const regs = (eda.pcb_PrimitiveRegion && eda.pcb_PrimitiveRegion.getAll) ? (await eda.pcb_PrimitiveRegion.getAll() || []) : [];",
        "    for (const r of regs) {",
        "      const rid = (r && typeof r.getState_PrimitiveId === 'function') ? String(r.getState_PrimitiveId()) : '';",
        "      if (rid) seenSlotIds.add(rid);",
        "      const b = await _primBBox(r);",
        "      if (b) out.slots.push(b);",
        "    }",
        "  } catch (e) {}",
        "  try {",
        "    const fills = (eda.pcb_PrimitiveFill && eda.pcb_PrimitiveFill.getAll) ? (await eda.pcb_PrimitiveFill.getAll() || []) : [];",
        "    for (const f of fills) {",
        "      if (!f || typeof f.getState_Layer !== 'function') continue;",
        "      const lyr = Number(f.getState_Layer());",
        "      if (!out.enabledLayers.includes(lyr) && lyr !== 12) continue;",
        "      const fnet = typeof f.getState_Net === 'function' ? String(f.getState_Net() || '') : '';",
        "      const b = await _primBBox(f);",
        "      if (b) out.fills.push({ layer: lyr, net: fnet, ...b });",
        "    }",
        "  } catch (e) {}",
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
    return "\n".join([
        "const out = { clearedRouting: false, cleanedTracks: 0, cleanedVias: 0, commandGroupCommitted: null, criticalTracksWritten: 0, criticalViasWritten: 0, autoRouteResult: null, fallbackTracksWritten: 0, fallbackViasWritten: 0, drcRulesAfter: null, drcPassed: false, drcDetail: null, saved: false, errors: [] };",
        f"const tracks = {json.dumps(tracks, ensure_ascii=False)};",
        f"const vias = {json.dumps(vias, ensure_ascii=False)};",
        f"const autoRouteNets = {json.dumps(auto_route_nets, ensure_ascii=False)};",
        f"const ignoreNets = {json.dumps(ignore_nets, ensure_ascii=False)};",
        f"const enabledLayers = {json.dumps(layers, ensure_ascii=False)};",
        f"const cleanExisting = {'true' if clean_existing else 'false'};",
        f"const fbTracks = {json.dumps(fallback_tracks or [], ensure_ascii=False)};",
        f"const fbVias = {json.dumps(fallback_vias or [], ensure_ascii=False)};",
        "try {",
        "  if (cleanExisting) {",
        "    try {",
        "      const oldLines = await eda.pcb_PrimitiveLine.getAll() || [];",
        "      const copperIds = oldLines.filter(l => l && typeof l.getState_Layer === 'function' && enabledLayers.includes(Number(l.getState_Layer()))).map(l => l.getState_PrimitiveId());",
        "      const oldVias = await eda.pcb_PrimitiveVia.getAll() || [];",
        "      const viaIds = oldVias.map(v => v && v.getState_PrimitiveId ? v.getState_PrimitiveId() : null).filter(Boolean);",
        "      if ((copperIds.length || viaIds.length) && eda.pcb_Document && typeof eda.pcb_Document.clearRouting === 'function') {",
        "        await eda.pcb_Document.clearRouting('all');",
        "        out.clearedRouting = true;",
        "      }",
        "      if (copperIds.length) { try { await eda.pcb_PrimitiveLine.delete(copperIds); } catch (e) {} out.cleanedTracks = copperIds.length; }",
        "      if (viaIds.length) { try { await eda.pcb_PrimitiveVia.delete(viaIds); } catch (e) {} out.cleanedVias = viaIds.length; }",
        "    } catch (e) { out.errors.push('cleanExisting: ' + String(e && e.message || e)); }",
        "  }",
        "  if (tracks.length || vias.length) {",
        "    let grpId = null;",
        "    try {",
        "      const grp = await eda.pcb_Document.beginCommandGroup('duxing_m2_critical_topology');",
        "      grpId = grp && grp.groupId ? grp.groupId : null;",
        "    } catch (e) { out.errors.push('beginCommandGroup: ' + String(e && e.message || e)); }",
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
        "    if (grpId) {",
        "      try {",
        "        out.commandGroupCommitted = await eda.pcb_Document.commitCommandGroup(grpId);",
        "        if (!out.commandGroupCommitted) out.errors.push('commitCommandGroup returned false');",
        "      } catch (e) { out.errors.push('commitCommandGroup: ' + String(e && e.message || e)); }",
        "    }",
        "  }",
        "  let needFallback = false;",
        "  if (autoRouteNets.length) {",
        "    const props = { layers: enabledLayers, cornerStyle: 0, optimization: 1, existingPrimitiveMode: 'keep', RoutingNets: autoRouteNets };",
        "    if (ignoreNets.length) props.ignoreNets = ignoreNets;",
        "    out.autoRouteResult = await eda.pcb_Document.autoRouting(props);",
        "    if (!out.autoRouteResult || !out.autoRouteResult.success || Number(out.autoRouteResult.successNetsCount || 0) < autoRouteNets.length) {",
        "      needFallback = true;",
        "    }",
        "  }",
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
        "  await eda.pcb_Document.save();",
        "  out.saved = true;",
        "  try { out.drcRulesAfter = await eda.pcb_Drc.getCurrentRuleConfiguration(); } catch (e) { out.errors.push('drcRulesAfter: ' + String(e)); }",
        "  out.drcPassed = await eda.pcb_Drc.check(true, false, false);",
        "  out.drcDetail = await eda.pcb_Drc.check(true, false, true);",
        "} catch (e) { out.errors.push('execute: ' + String(e && e.message || e)); }",
        "return out;",
    ])


def locate_project_eprj3(project_name_or_id: str) -> str | None:
    if not project_name_or_id:
        return None
    p = Path(project_name_or_id)
    if p.is_file():
        return str(p)
    if p.is_dir():
        eprj = sorted(p.glob("*.eprj3"))
        return str(eprj[0]) if eprj else str(p)
    needle = project_name_or_id.lower()
    for base in eda.project_roots():
        for entry in sorted(base.iterdir()):
            if entry.is_dir() and needle in entry.name.lower():
                eprj = sorted(entry.glob("*.eprj3"))
                return str(eprj[0]) if eprj else str(entry)
    return None


def route_project_pcb(
    project_id: str | None = None,
    project_path: str | None = None,
    session: str | None = None,
    layers: int = 2,
    critical_max_priority: int = 2,
    grid_mm: float = 0.2,
    clearance_mm: float = 0.2,
    drc_out: str | Path | None = None,
    drc_lock_out: str | Path | None = None,
) -> dict[str, Any]:
    resolved_path = locate_project_eprj3(project_path) if project_path else None
    if not resolved_path and not session and project_id:
        resolved_path = locate_project_eprj3(project_id)

    own_session = session is None
    sid = session if session is not None else eda.open_project(path=resolved_path, headless=True)
    try:
        insp = eda.invoke(
            sid,
            build_inspect_pcb_script(project_id=project_id if not resolved_path else None, layers_hint=layers),
            timeout_ms=120000,
        )
        if own_session and insp.get("errors") and not insp.get("pads"):
            eda.close(sid)
            time.sleep(2.0)
            sid = eda.open_project(path=resolved_path, headless=True)
            insp = eda.invoke(
                sid,
                build_inspect_pcb_script(project_id=project_id if not resolved_path else None, layers_hint=layers),
                timeout_ms=120000,
            )
        if insp.get("errors") and not insp.get("pads"):
            return {"ok": False, "stage": "inspect", "inspect": insp, "errors": insp["errors"]}

        drc_before = insp.get("drcRulesBefore")
        drc_lock = None
        if isinstance(drc_before, dict) and drc_before:
            drc_lock = drc_guard.create_drc_lock(drc_before, source="lceda-pro:pre-m2-route")
            if drc_lock_out:
                drc_guard.save_drc_lock(drc_lock, drc_lock_out)

        part = partition_nets_by_topology(insp.get("nets", []), critical_max_priority=critical_max_priority)
        all_specs = list(part["critical"]) + list(part["non_critical"])
        crit_net_set = {c["net"] for c in part["critical"]}
        enabled_layers = [1, 2] if layers == 2 else (insp.get("enabledLayers") or [1, 15, 16, 2])

        def _plan_and_exec(extra_slots: list[dict[str, float]]):
            merged_slots = list(insp.get("slots") or []) + extra_slots
            uni = plan_critical_routes_from_pcb_pads(
                insp.get("pads", []),
                all_specs,
                layers=layers,
                grid_mm=grid_mm,
                clearance_mm=clearance_mm,
                holes=insp.get("holes"),
                slots=merged_slots,
                fills=insp.get("fills"),
            )
            c_routed = [n for n in uni["routed_nets"] if n in crit_net_set]
            c_fb = [n for n in uni["fallback_nets"] if n in crit_net_set]
            c_tr = [t for t in uni["tracks"] if t["net"] in crit_net_set]
            c_vi = [v for v in uni["vias"] if v["net"] in crit_net_set]
            a_nets = [c["net"] for c in part["non_critical"]] + c_fb
            f_tr = [t for t in uni["tracks"] if t["net"] not in crit_net_set]
            f_vi = [v for v in uni["vias"] if v["net"] not in crit_net_set]
            ex = eda.invoke(
                sid,
                build_execute_route_and_drc_script(
                    tracks=c_tr,
                    vias=c_vi,
                    auto_route_nets=a_nets,
                    ignore_nets=list(c_routed),
                    layers=enabled_layers,
                    clean_existing=True,
                    fallback_tracks=f_tr,
                    fallback_vias=f_vi,
                ),
                timeout_ms=600000,
            )
            return uni, c_routed, c_fb, a_nets, ex

        unified, crit_routed, crit_fallback, auto_route_nets, exec_res = _plan_and_exec([])

        # DRC-driven closed-loop feedback pass (max 1 retry): discovers footprint-embedded Slot Regions / Holes
        # that EasyEDA does not expose via getAll(), feeds their exact DRC coordinates back as keepouts, and reroutes.
        drc_feedback_slots = extract_drc_obstacle_keepouts(exec_res.get("drcDetail"))
        drc_feedback_retries = 0
        if drc_feedback_slots and not exec_res.get("drcPassed"):
            drc_feedback_retries = 1
            unified, crit_routed, crit_fallback, auto_route_nets, exec_res = _plan_and_exec(drc_feedback_slots)

        expected_vias = int(exec_res.get("criticalViasWritten", 0)) + int(exec_res.get("fallbackViasWritten", 0))
        expected_lines = int(exec_res.get("criticalTracksWritten", 0)) + int(exec_res.get("fallbackTracksWritten", 0))
        disk_state: dict[str, Any] = {}
        if resolved_path:
            for attempt in range(16):
                disk_state = _count_epcb2_primitives(resolved_path)
                if disk_state.get("vias", 0) >= expected_vias and disk_state.get("lines", 0) >= expected_lines:
                    break
                if attempt in (4, 10):
                    eda.invoke(sid, "await eda.pcb_Document.save(); return { resaved: true };", timeout_ms=30000)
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
            "clearedRouting": exec_res.get("clearedRouting", False),
            "slotsDetected": len(insp.get("slots") or []),
            "drcFeedbackRetries": drc_feedback_retries,
            "drcFeedbackKeepouts": len(drc_feedback_slots),
            "fillsDetected": len(insp.get("fills") or []),
            "commandGroupCommitted": exec_res.get("commandGroupCommitted"),
            "cleanedPrior": {"tracks": exec_res.get("cleanedTracks", 0), "vias": exec_res.get("cleanedVias", 0)},
            "topologyPartition": {
                "critical": [c["net"] for c in part["critical"]],
                "non_critical": [c["net"] for c in part["non_critical"]],
                "classes": {k: v["topology_class"] for k, v in part["classified"].items()},
            },
            "criticalRouting": {
                "routed_by_topology": crit_routed,
                "fallback_to_autorouting": crit_fallback,
                "unrouted_edges": unified.get("unrouted_edges", []),
                "tracks_written": exec_res.get("criticalTracksWritten", 0),
                "vias_written": exec_res.get("criticalViasWritten", 0),
            },
            "autoRouteNets": auto_route_nets,
            "autoRouteResult": exec_res.get("autoRouteResult"),
            "fallbackWritten": {"tracks": exec_res.get("fallbackTracksWritten", 0), "vias": exec_res.get("fallbackViasWritten", 0)},
            "diskPersist": disk_state,
            "drcGuard": drc_guard_res,
            "drcPassed": bool(exec_res.get("drcPassed")),
            "drcSummary": drc_summary,
            "drcOut": str(drc_out) if drc_out else None,
            "errors": (insp.get("errors") or []) + (exec_res.get("errors") or []),
        }
    finally:
        if own_session:
            eda.close(sid)
