# -*- coding: utf-8 -*-
"""Deterministic electrical, thermal, shortest-loop & high-speed SI analyzer + LLM review exporter.

Design philosophy (zero LLM math hallucination):
  Python computes exact bottleneck widths, IPC-2221 current/temperature rise, IR drop,
  Joule heating, junction temperature (T1), decoupling distance (P5), power loop area (P10),
  detour ratio (shortest loop), high-speed critical length (P1), return GND via distance (P4),
  differential pair length skew (P13), 3W parallel crosstalk (D1), stub length (P12), and
  microstrip impedance (D7) directly from routed geometry (`routes.json` + `placement.json` +
  `footprints` + `datasheets` + `traces.json`).

  Exports three synchronized artifacts into `<project>/仿真结果/`:
    1. `sim-context.json`    — machine-readable ground truth for downstream agents / CI
    2. `parasitic.cir`       — lumped R/L SPICE parasitic netlist ready for ngspice
    3. `llm-sim-prompt.md`   — zero-hallucination prompt & physics tables for LLM review
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import physics
from ._io import atomic_write_json, atomic_write_text
from .datasheet import load_project_datasheets
from .footprint import load_project_footprints
from .router import classify_net

DT_LIMIT_C = 10.0
DETOUR_WARN_RATIO = 1.6
DETOUR_HARD_RATIO = 1.8
RETURN_VIA_MAX_MM = 3.0       # P4
DECOUPLING_MAX_MM = 2.0       # P5
DIFF_SKEW_DEFAULT_MM = 0.25   # P13 (or 0.1 mm for high-speed)
PAR_LEN_3W_MIN_MM = 10.0      # D1
L_PER_MM_NH = 0.8             # conservative FR-4 microstrip inductance ~0.8 nH/mm
VIA_IND_NH = 0.5              # typical 1.6mm through-via inductance ~0.5 nH


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _seg_len(a: dict, b: dict) -> float:
    return math.hypot(float(b["x"]) - float(a["x"]), float(b["y"]) - float(a["y"]))


def _is_internal_layer(layer: int, total_layers: int) -> bool:
    return total_layers > 2 and 0 < layer < (total_layers - 1)


def _pad_xy_map(placements: list, footprints: dict) -> dict[str, tuple[float, float]]:
    """Map 'REF.PIN' -> (x, y) in mm."""
    out: dict[str, tuple[float, float]] = {}
    for p in placements:
        ref = p["refdes"]
        cx, cy = p["x"] + p["w"] / 2.0, p["y"] + p["h"] / 2.0
        out[ref] = (cx, cy)
        fp = footprints.get(ref)
        if fp is not None:
            for pad in fp.absolute_pads(p["x"], p["y"]):
                out[f"{ref}.{pad['number']}"] = (pad["x"], pad["y"])
    return out


def _manhattan_mst_mm(nodes: list[str], xy_map: dict[str, tuple[float, float]]) -> float:
    pts = []
    seen = set()
    for nd in nodes:
        if nd in seen:
            continue
        seen.add(nd)
        if nd in xy_map:
            pts.append(xy_map[nd])
        elif nd.split(".")[0] in xy_map:
            pts.append(xy_map[nd.split(".")[0]])
    if len(pts) < 2:
        return 0.0
    visited = {0}
    total = 0.0
    while len(visited) < len(pts):
        best_d = 1e18
        best_j = -1
        for i in visited:
            x1, y1 = pts[i]
            for j in range(len(pts)):
                if j in visited:
                    continue
                x2, y2 = pts[j]
                d = abs(x1 - x2) + abs(y1 - y2)
                if d < best_d:
                    best_d = d
                    best_j = j
        if best_j < 0:
            break
        visited.add(best_j)
        total += best_d
    return total


def _find_diff_pairs(netlist: dict, net_metrics: dict[str, dict]) -> list[tuple[str, str, float]]:
    """Discover differential pairs from netlist['diff_pairs'] or canonical _DP/_DM, _P/_N suffixes."""
    pairs: list[tuple[str, str, float]] = []
    seen = set()
    for dp in netlist.get("diff_pairs", []) or []:
        p, n = str(dp["p"]), str(dp["n"])
        tol = float(dp.get("max_skew_mm", 0.1))
        if p in net_metrics and n in net_metrics:
            pairs.append((p, n, tol))
            seen.add((p, n))
    names = sorted(net_metrics.keys())
    name_set = set(names)
    for nm in names:
        for suf_p, suf_n in (("_DP", "_DM"), ("_P", "_N"), ("D+", "D-")):
            if nm.endswith(suf_p):
                mate = nm[:-len(suf_p)] + suf_n
                if mate in name_set and (nm, mate) not in seen:
                    pairs.append((nm, mate, DIFF_SKEW_DEFAULT_MM))
                    seen.add((nm, mate))
    return pairs


def _check_3w_parallel(segments: list[dict], high_speed_nets: set[str]) -> list[dict]:
    """D1: detect same-layer parallel segments > 10 mm on sensitive/HS nets with gap < 3*W."""
    # Flatten to atomic axis-aligned/45-deg subsegments
    flat = []
    for seg in segments:
        pts = seg.get("points", [])
        w = float(seg.get("width_mm", 0.25))
        lyr = int(seg.get("layer", 0))
        net = str(seg.get("net", ""))
        for a, b in zip(pts, pts[1:]):
            x1, y1, x2, y2 = float(a["x"]), float(a["y"]), float(b["x"]), float(b["y"])
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            if dx > 1e-6 and dy < 1e-6:
                flat.append(("H", lyr, net, w, min(x1, x2), max(x1, x2), y1))
            elif dy > 1e-6 and dx < 1e-6:
                flat.append(("V", lyr, net, w, min(y1, y2), max(y1, y2), x1))

    alerts = []
    for i in range(len(flat)):
        ori1, l1, n1, w1, a1, b1, c1 = flat[i]
        for j in range(i + 1, len(flat)):
            ori2, l2, n2, w2, a2, b2, c2 = flat[j]
            if ori1 != ori2 or l1 != l2 or n1 == n2:
                continue
            if high_speed_nets and (n1 not in high_speed_nets and n2 not in high_speed_nets):
                continue
            overlap = min(b1, b2) - max(a1, a2)
            if overlap <= PAR_LEN_3W_MIN_MM:
                continue
            edge_gap = abs(c1 - c2) - (w1 + w2) / 2.0
            req = 3.0 * max(w1, w2)
            if edge_gap < req - 1e-6:
                alerts.append({
                    "rule": "D1", "nets": [n1, n2], "layer": l1,
                    "parallel_mm": round(overlap, 2),
                    "edge_gap_mm": round(max(0.0, edge_gap), 3),
                    "required_3w_mm": round(req, 3),
                    "detail": f"{n1} || {n2} on L{l1} for {overlap:.1f}mm: gap {max(0.0, edge_gap):.3f}mm < 3W ({req:.3f}mm)",
                })
    return alerts



def load_v3_curve_assets(project: str | Path) -> dict[str, Any]:
    """Discover datasheet pipeline outputs (curves CSV, SPICE testbench, knowledge pack assets)."""
    proj = Path(project)
    curves_files, spice_files, assets = [], [], []
    total_points = 0
    versions_seen: set[str] = set()
    for sub in (proj / "数据手册", proj / "仿真结果"):
        if not sub.is_dir():
            continue
        for p in sorted(sub.rglob("*_curves_data.csv")):
            rows = max(0, len(p.read_text(encoding="utf-8", errors="replace").splitlines()) - 1)
            total_points += rows
            curves_files.append({"file": str(p.relative_to(proj).as_posix()), "points": rows})
        for p in sorted(sub.rglob("*_testbench.cir")):
            spice_files.append(str(p.relative_to(proj).as_posix()))
        for p in sorted(sub.rglob("*_knowledge_pack.json")):
            try:
                kp = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if kp.get("pipeline_version"):
                versions_seen.add(str(kp["pipeline_version"]))
            for r in kp.get("simulation_resources", []):
                assets.append({
                    "part": kp.get("part_number", p.stem),
                    "type": r.get("model_type", ""),
                    "url": r.get("url", ""),
                    "filename": r.get("filename", ""),
                })
    return {
        "pipeline_versions": sorted(versions_seen),
        "curves_csv_files": curves_files,
        "digitized_curve_points": total_points,
        "vendor_spice_testbenches": spice_files,
        "harvested_resources": assets,
    }


def analyze_simulation(project: str | Path, routes: dict | None = None,
                       placement: dict | None = None, netlist: dict | None = None,
                       brief: dict | None = None, traces: list | None = None,
                       ambient_c: float = 25.0) -> dict[str, Any]:
    """Run complete deterministic current, thermal, shortest-loop & high-speed SI analysis."""
    proj = Path(project)
    brief = brief if brief is not None else _load(proj / "brief.json", {})
    netlist = netlist if netlist is not None else _load(proj / "netlist.json", {})
    placement = placement if placement is not None else _load(proj / "placement.json", {})
    routes = routes if routes is not None else _load(proj / "routes.json", {})
    traces = traces if traces is not None else _load(proj / "traces.json", [])
    fps = load_project_footprints(proj)
    ds_map = load_project_datasheets(proj)

    total_layers = int(brief.get("layers") or (routes.get("stats") or {}).get("layers") or 2)
    board_thick_mm = float(brief.get("thickness_mm", 1.6))
    stackup = brief.get("stackup") or {
        "copper_oz": 1.0,
        "dielectric_h_mm": 0.2 if total_layers >= 4 else 1.5,
        "er": 4.2,
    }
    default_oz = float(stackup.get("copper_oz", 1.0))
    diel_h_mm = float(stackup.get("dielectric_h_mm", 0.2 if total_layers >= 4 else 1.5))
    er_val = float(stackup.get("er", 4.2))

    traces_by_net = {str(t["net"]): t for t in traces if t.get("net")}
    nets_by_name = {str(n["name"]): n for n in netlist.get("nets", []) if n.get("name")}
    xy_map = _pad_xy_map(placement.get("placements", []), fps)

    hard_violations: list[dict] = []
    risks: list[dict] = []
    net_metrics: dict[str, dict] = {}
    high_speed_nets: set[str] = set()

    # Collect segments & vias per net
    segs_by_net: dict[str, list[dict]] = {}
    for seg in routes.get("segments", []):
        segs_by_net.setdefault(str(seg["net"]), []).append(seg)
    vias_by_net: dict[str, list[dict]] = {}
    gnd_vias: list[tuple[float, float]] = []
    for v in routes.get("vias", []):
        vn = str(v["net"])
        vias_by_net.setdefault(vn, []).append(v)
        if vn.upper() in ("GND", "AGND", "DGND"):
            gnd_vias.append((float(v["x"]), float(v["y"])))

    all_net_names = sorted(set(nets_by_name.keys()) | set(segs_by_net.keys()) | set(traces_by_net.keys()))

    for nname in all_net_names:
        ndef = nets_by_name.get(nname, {"name": nname, "nodes": []})
        tdef = traces_by_net.get(nname, {})
        segs = segs_by_net.get(nname, [])
        n_vias = vias_by_net.get(nname, [])
        ncls = classify_net(ndef)

        routed_len_mm = 0.0
        ext_len_mm = 0.0
        int_len_mm = 0.0
        min_w_mm = None
        has_internal = False
        bbox_xs, bbox_ys = [], []

        for s in segs:
            pts = s.get("points", [])
            sw = float(s.get("width_mm", tdef.get("width_mm", 0.25)))
            min_w_mm = sw if min_w_mm is None else min(min_w_mm, sw)
            lyr = int(s.get("layer", 0))
            internal = _is_internal_layer(lyr, total_layers)
            if internal:
                has_internal = True
            for p in pts:
                bbox_xs.append(float(p["x"]))
                bbox_ys.append(float(p["y"]))
            for a, b in zip(pts, pts[1:]):
                d = _seg_len(a, b)
                routed_len_mm += d
                if internal:
                    int_len_mm += d
                else:
                    ext_len_mm += d

        if min_w_mm is None:
            min_w_mm = float(tdef.get("width_mm", 0.25))
        if routed_len_mm == 0.0 and tdef.get("length_mm"):
            routed_len_mm = float(tdef["length_mm"])
        if bool(tdef.get("internal", False)):
            has_internal = True

        # Shortest loop / detour ratio
        mst_mm = _manhattan_mst_mm(ndef.get("nodes", []), xy_map)
        detour_ratio = (routed_len_mm / mst_mm) if (mst_mm > 0.5 and routed_len_mm > 0) else 1.0

        # Current, ΔT, IR drop, Joule heat (P15 / D6)
        current_a = float(tdef.get("current_a", ndef.get("current_a", 0.0)) or 0.0)
        voltage_v = float(tdef.get("voltage", ndef.get("voltage", 0.0)) or 0.0)
        copper_oz = float(tdef.get("copper_oz", default_oz))
        w_mil = min_w_mm / 0.0254
        i_max_10c = physics.trace_current(w_mil, copper_oz, DT_LIMIT_C, internal=has_internal)
        delta_t_c = physics.trace_delta_t(current_a, w_mil, copper_oz, internal=has_internal) if current_a > 0 else 0.0
        drop_v = physics.ir_drop(current_a, routed_len_mm, w_mil, copper_oz) if (current_a > 0 and routed_len_mm > 0) else 0.0
        drop_pct = (drop_v / voltage_v * 100.0) if (voltage_v > 0 and drop_v > 0) else 0.0
        joule_w = current_a * drop_v
        r_ohm = (drop_v / current_a) if current_a > 0 else (
            physics.ir_drop(1.0, max(routed_len_mm, 0.1), w_mil, copper_oz)
        )
        l_nh = routed_len_mm * L_PER_MM_NH + len(n_vias) * VIA_IND_NH

        # High-speed critical length (P1) & impedance (D7)
        tr_ns = ndef.get("rise_time_ns") or tdef.get("rise_time_ns")
        if tr_ns is None:
            # Check connected IC datasheets for rise_time_ns if net is high-speed/diff
            if ncls in ("high_speed", "diff_pair"):
                for nd in ndef.get("nodes", []):
                    ref = str(nd).split(".")[0]
                    ds_tr = ((ds_map.get(ref) or {}).get("parameters") or {}).get("rise_time_ns")
                    if ds_tr:
                        tr_ns = ds_tr["value"]
                        break
        l_crit_mm = physics.critical_length_mm(float(tr_ns), er_val) if tr_ns else None
        is_hs = bool(ncls in ("high_speed", "diff_pair") or (l_crit_mm is not None and routed_len_mm > l_crit_mm))
        if is_hs:
            high_speed_nets.add(nname)

        z0_ohm = None
        if total_layers >= 4 and min_w_mm > 0 and diel_h_mm > 0:
            try:
                z0_ohm = round(physics.microstrip_impedance_ohm(min_w_mm, diel_h_mm, er=er_val, thickness_oz=copper_oz), 2)
            except Exception:
                z0_ohm = None

        # P4 Return GND via distance for signal/high-speed vias
        max_ret_dist = None
        if ncls in ("high_speed", "diff_pair", "signal") and n_vias:
            for v in n_vias:
                vx, vy = float(v["x"]), float(v["y"])
                if not gnd_vias:
                    max_ret_dist = float("inf")
                else:
                    d_min = min(math.hypot(vx - gx, vy - gy) for gx, gy in gnd_vias)
                    max_ret_dist = d_min if max_ret_dist is None else max(max_ret_dist, d_min)

        # Violations & risks for this net
        if current_a > 0 and delta_t_c > DT_LIMIT_C:
            req_w = physics.width_for_current(current_a, copper_oz, DT_LIMIT_C, internal=has_internal)
            hard_violations.append({
                "rule": "P15", "net": nname,
                "detail": f"current {current_a:.2f}A on {min_w_mm:.3f}mm ({'inner' if has_internal else 'outer'}) causes dT={delta_t_c:.1f}C > {DT_LIMIT_C}C (need >= {req_w:.3f}mm)",
            })
        if drop_pct > 5.0:
            risks.append({
                "rule": "P15-IR", "net": nname,
                "detail": f"IR drop {drop_v:.4f}V ({drop_pct:.2f}% of {voltage_v}V) exceeds 5% budget",
            })
        if current_a > 0 and n_vias:
            req_vias = physics.vias_for_current(current_a, drill_mm=float(n_vias[0].get("drill_mm", 0.3)))
            if len(n_vias) < req_vias:
                risks.append({
                    "rule": "D6/P8", "net": nname,
                    "detail": f"power net {nname} ({current_a:.2f}A) has {len(n_vias)} via(s), recommend >= {req_vias} parallel vias",
                })
        if n_vias:
            for v in n_vias:
                ar = physics.via_aspect_ratio(board_thick_mm, float(v.get("drill_mm", 0.3)))
                if not ar["ok"]:
                    hard_violations.append({"rule": "P14", "net": nname,
                                            "detail": f"via aspect ratio {ar['ratio']}:1 exceeds {ar['limit']}:1"})
                    break
        if is_hs and max_ret_dist is not None and max_ret_dist > RETURN_VIA_MAX_MM:
            dist_txt = "none" if math.isinf(max_ret_dist) else f"{max_ret_dist:.2f}mm"
            hard_violations.append({
                "rule": "P4", "net": nname,
                "detail": f"high-speed/signal via on {nname} nearest GND return via = {dist_txt} (> {RETURN_VIA_MAX_MM}mm)",
            })
        if (is_hs or ncls == "power") and mst_mm >= 3.0 and detour_ratio > DETOUR_HARD_RATIO:
            hard_violations.append({
                "rule": "LOOP-DETOUR", "net": nname,
                "detail": f"excessive detour ratio {detour_ratio:.2f}x (routed {routed_len_mm:.1f}mm vs MST {mst_mm:.1f}mm; limit {DETOUR_HARD_RATIO}x)",
            })
        elif mst_mm >= 3.0 and detour_ratio > DETOUR_WARN_RATIO:
            risks.append({
                "rule": "LOOP-DETOUR", "net": nname,
                "detail": f"detour ratio {detour_ratio:.2f}x (routed {routed_len_mm:.1f}mm vs MST {mst_mm:.1f}mm)",
            })
        target_z0 = ndef.get("target_impedance_ohm") or tdef.get("target_impedance_ohm")
        if target_z0 and z0_ohm is not None:
            imp_chk = physics.check_impedance(z0_ohm, float(target_z0))
            if not imp_chk["ok"]:
                hard_violations.append({
                    "rule": "D7", "net": nname,
                    "detail": f"estimated Z0={z0_ohm} Ohm deviates {imp_chk['error_pct']}% from target {target_z0} Ohm (> +/-10%)",
                })

        loop_area = ((max(bbox_xs) - min(bbox_xs)) * (max(bbox_ys) - min(bbox_ys))) if (len(bbox_xs) >= 2 and ncls == "power") else None
        net_metrics[nname] = {
            "net": nname, "net_class": ncls, "is_high_speed": is_hs,
            "routed_length_mm": round(routed_len_mm, 3),
            "external_length_mm": round(ext_len_mm, 3),
            "internal_length_mm": round(int_len_mm, 3),
            "manhattan_mst_mm": round(mst_mm, 3),
            "detour_ratio": round(detour_ratio, 3),
            "bottleneck_width_mm": round(min_w_mm, 3),
            "via_count": len(n_vias),
            "current_a": current_a, "voltage_v": voltage_v, "copper_oz": copper_oz,
            "max_current_10c_a": round(i_max_10c, 3),
            "delta_t_c": round(delta_t_c, 2),
            "ir_drop_v": round(drop_v, 4),
            "ir_drop_pct": round(drop_pct, 2),
            "joule_power_w": round(joule_w, 4),
            "est_resistance_ohm": round(r_ohm, 5),
            "est_inductance_nh": round(l_nh, 2),
            "rise_time_ns": tr_ns,
            "critical_length_mm": round(l_crit_mm, 2) if l_crit_mm else None,
            "nearest_return_gnd_via_mm": None if max_ret_dist is None else (None if math.isinf(max_ret_dist) else round(max_ret_dist, 2)),
            "est_z0_ohm": z0_ohm,
            "est_power_loop_bbox_mm2": round(loop_area, 2) if loop_area is not None else None,
        }

    # P13: Differential pair length skew check
    diff_results = []
    for p_net, n_net, tol_mm in _find_diff_pairs(netlist, net_metrics):
        lp = net_metrics[p_net]["routed_length_mm"]
        ln = net_metrics[n_net]["routed_length_mm"]
        skew = abs(lp - ln)
        ok = skew <= tol_mm + 1e-6
        diff_results.append({
            "p_net": p_net, "n_net": n_net,
            "p_len_mm": lp, "n_len_mm": ln,
            "skew_mm": round(skew, 3), "limit_mm": tol_mm, "ok": ok,
        })
        if not ok:
            hard_violations.append({
                "rule": "P13", "net": f"{p_net}/{n_net}",
                "detail": f"differential pair skew {skew:.3f}mm ({lp:.2f} vs {ln:.2f}mm) exceeds {tol_mm}mm",
            })

    # P5: Decoupling capacitor proximity check
    decoupling_results = []
    gnd_nodes = set(nets_by_name.get("GND", {}).get("nodes", []))
    gnd_refs = {nd.split(".")[0] for nd in gnd_nodes}
    for nname, ndef in nets_by_name.items():
        if classify_net(ndef) != "power":
            continue
        nodes = ndef.get("nodes", [])
        caps = [nd for nd in nodes if nd.split(".")[0].startswith("C") and nd.split(".")[0] in gnd_refs]
        ics = [nd for nd in nodes if nd.split(".")[0].startswith("U")]
        for ic in ics:
            if not caps or ic not in xy_map:
                continue
            ix, iy = xy_map[ic]
            dists = [(math.hypot(ix - xy_map[c][0], iy - xy_map[c][1]), c) for c in caps if c in xy_map]
            if not dists:
                continue
            d_min, best_cap = min(dists)
            ok = d_min <= DECOUPLING_MAX_MM
            decoupling_results.append({
                "net": nname, "ic_pin": ic, "cap_pin": best_cap,
                "distance_mm": round(d_min, 2), "limit_mm": DECOUPLING_MAX_MM, "ok": ok,
            })
            if not ok:
                risks.append({
                    "rule": "P5", "net": nname,
                    "detail": f"decoupling cap {best_cap} is {d_min:.2f}mm from {ic} (recommended <= {DECOUPLING_MAX_MM}mm)",
                })

    # D1: 3W parallel crosstalk check
    crosstalk_alerts = _check_3w_parallel(routes.get("segments", []), high_speed_nets)
    for ca in crosstalk_alerts:
        risks.append({"rule": "D1", "net": "/".join(ca["nets"]), "detail": ca["detail"]})

    # T1 & T2: Component thermal junction temperature & copper area check
    thermal_results = []
    for comp in netlist.get("components", []):
        ref = comp["refdes"]
        pwr_w = float(comp.get("power_w", 0.0) or 0.0)
        if pwr_w <= 0:
            continue
        params = (ds_map.get(ref) or {}).get("parameters") or {}
        rth = comp.get("theta_ja_c_per_w") or (params.get("theta_ja_c_per_w") or {}).get("value")
        tj_max = comp.get("tj_max_c") or (params.get("tj_max_c") or {}).get("value")
        if rth is None:
            risks.append({"rule": "T1", "net": ref, "detail": f"{ref} dissipates {pwr_w}W but Rtheta_ja not found in datasheet"})
            continue
        tj = physics.junction_temp(pwr_w, float(rth), ambient_c)
        derated_limit = (float(tj_max) - 20.0) if tj_max else 105.0
        ok = tj <= derated_limit
        copper_req_mm2 = round(pwr_w * 100.0, 1) if pwr_w > 0.5 else 0.0
        thermal_results.append({
            "refdes": ref, "power_w": pwr_w, "theta_ja_c_per_w": float(rth),
            "ambient_c": ambient_c, "tj_c": round(tj, 1),
            "derated_limit_c": round(derated_limit, 1),
            "est_copper_area_needed_mm2": copper_req_mm2, "ok": ok,
        })
        if not ok:
            hard_violations.append({
                "rule": "T1", "net": ref,
                "detail": f"{ref} Tj={tj:.1f}C exceeds derated limit {derated_limit:.1f}C (P={pwr_w}W, RthJA={rth}C/W, Ta={ambient_c}C)",
            })

    unrouted_cnt = len(routes.get("unrouted", []))
    if unrouted_cnt > 0:
        hard_violations.append({
            "rule": "H02", "net": "BOARD",
            "detail": f"{unrouted_cnt} unrouted connection(s) remain; electrical continuity incomplete",
        })

    return {
        "schema_version": 1,
        "project": proj.name,
        "board": {"layers": total_layers, "thickness_mm": board_thick_mm, "stackup": stackup, "ambient_c": ambient_c},
        "summary": {
            "nets_analyzed": len(net_metrics),
            "high_speed_nets": sorted(high_speed_nets),
            "unrouted_connections": unrouted_cnt,
            "hard_violations": len(hard_violations),
            "risks": len(risks),
            "passed": len(hard_violations) == 0,
        },
        "hard_violations": hard_violations,
        "risks": risks,
        "nets": list(net_metrics.values()),
        "differential_pairs": diff_results,
        "decoupling": decoupling_results,
        "thermal": thermal_results,
        "crosstalk_3w": crosstalk_alerts,
        "datasheet_v3_assets": load_v3_curve_assets(proj),
        "l3b_not_covered": [
            "3D full-wave electromagnetic radiation / EMC compliance (requires 3D EM solver or chamber test)",
            "Non-linear IBIS transient reflection / eye diagram / crosstalk waveform (requires SPICE+IBIS solver)",
            "Transient 3D CFD airflow & enclosure thermal dissipation (requires thermal FEM/CFD or IR camera)",
        ],
    }


def render_spice_parasitic_netlist(sim: dict) -> str:
    """Emit a valid lumped-RL SPICE parasitic netlist (.cir) ready for ngspice DC/AC checks."""
    L = [
        f"* DuXing-PCB Lumped Trace Parasitic Netlist — {sim['project']}",
        f"* Layers={sim['board']['layers']}, Copper={sim['board']['stackup'].get('copper_oz', 1.0)}oz, Ta={sim['board']['ambient_c']}C",
        "* Models each routed net as series R_trace (Ohm) + L_trace (nH) from IPC/Ohm geometry.",
        "",
    ]
    for idx, n in enumerate(sim.get("nets", []), start=1):
        safe = re.sub(r"[^A-Za-z0-9_]", "_", n["net"])
        r_val = max(1e-4, float(n["est_resistance_ohm"]))
        l_val = max(0.1, float(n["est_inductance_nh"]))
        L.append(f"* Net {n['net']} ({n['net_class']}): len={n['routed_length_mm']}mm, minW={n['bottleneck_width_mm']}mm, vias={n['via_count']}")
        L.append(f"R_{safe}_{idx} {safe}_SRC {safe}_MID {r_val:.5f}")
        L.append(f"L_{safe}_{idx} {safe}_MID {safe}_LOAD {l_val:.2f}n")
        if n["current_a"] > 0 and n["voltage_v"] > 0:
            L.append(f"V_{safe}_{idx} {safe}_SRC 0 DC {n['voltage_v']:.3f}")
            L.append(f"I_{safe}_{idx} {safe}_LOAD 0 DC {n['current_a']:.4f}")
        L.append("")
    L.append(".op")
    L.append(".end")
    return "\n".join(L) + "\n"


def render_llm_simulation_prompt(sim: dict) -> str:
    """Render a zero-hallucination structured Markdown review packet for any LLM."""
    s = sim["summary"]
    L = [
        f"# LLM 仿真复核数据包 · {sim['project']}",
        "",
        "> **给评审大模型的硬约束（严禁违反）**：",
        "> 1. 下表全部电流、温升、IR 压降、结温、绕线比、回流孔距与差分偏差均为 Python 确定性引擎基于真实布线坐标精算得出，**严禁重新口算或编造任何未给出的物理数值**。",
        "> 2. 结论必须三分：**【确定违规（HARD）】/【疑似风险（RISK）】/【信息不足（L3b 需场求解/实测）】**。",
        "> 3. 对每条违规，只允许基于下表给出的网络名、瓶颈线宽、回流孔距和绕线比提出具体可执行的改板指令。",
        "",
        f"## 1 总览（状态：{'PASS' if s['passed'] else 'FAIL'}）",
        f"- 层数：`{sim['board']['layers']}` 层｜板厚：`{sim['board']['thickness_mm']} mm`｜环温：`{sim['board']['ambient_c']} ℃`",
        f"- 分析网络数：`{s['nets_analyzed']}`｜高速/差分网络：`{', '.join(s['high_speed_nets']) or '无'}`｜未布通：`{s['unrouted_connections']}`",
        f"- 确定违规（HARD）：`{s['hard_violations']}`｜疑似风险（RISK）：`{s['risks']}`",
        "",
        "## 2 确定违规（HARD — 必须修改）",
    ]
    if sim["hard_violations"]:
        for v in sim["hard_violations"]:
            L.append(f"- **[{v['rule']}] `{v['net']}`**：{v['detail']}")
    else:
        L.append("- 无")

    L += ["", "## 3 疑似风险（需工程权衡）"]
    if sim["risks"]:
        for r in sim["risks"]:
            L.append(f"- **[{r['rule']}] `{r['net']}`**：{r['detail']}")
    else:
        L.append("- 无")

    L += [
        "",
        "## 4 逐网电流、热耗与最短回路明细（已精算真值）",
        "| 网络 | 类别 | 实布长(mm) | MST(mm) | 绕线比 | 最窄宽(mm) | 电流(A) | ΔT(℃) | IR(V) | 热耗(W) | 过孔 | 最近地孔(mm) | Z0(Ω) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for n in sim["nets"]:
        rv = "-" if n["nearest_return_gnd_via_mm"] is None else f"{n['nearest_return_gnd_via_mm']:.2f}"
        z0 = "-" if n["est_z0_ohm"] is None else f"{n['est_z0_ohm']:.1f}"
        L.append(
            f"| {n['net']} | {n['net_class']} | {n['routed_length_mm']:.2f} | {n['manhattan_mst_mm']:.2f} | "
            f"{n['detour_ratio']:.2f}x | {n['bottleneck_width_mm']:.3f} | {n['current_a']:.2f} | "
            f"{n['delta_t_c']:.2f} | {n['ir_drop_v']:.4f} | {n['joule_power_w']:.4f} | "
            f"{n['via_count']} | {rv} | {z0} |"
        )

    if sim["thermal"]:
        L += [
            "",
            "## 5 器件稳态结温（T1）与散热铜评估（T2）",
            "| 位号 | 功耗(W) | RθJA(℃/W) | 预测结温(℃) | 降额上限(℃) | 估算散热铜(mm²) | 判定 |",
            "|---|---:|---:|---:|---:|---:|---|",
        ]
        for t in sim["thermal"]:
            L.append(
                f"| {t['refdes']} | {t['power_w']:.2f} | {t['theta_ja_c_per_w']:.1f} | {t['tj_c']:.1f} | "
                f"{t['derated_limit_c']:.1f} | {t['est_copper_area_needed_mm2']:.1f} | {'PASS' if t['ok'] else 'FAIL'} |"
            )

    if sim["differential_pairs"]:
        L += [
            "",
            "## 6 差分对等长核对（P13）",
            "| 差分对 | P长(mm) | N长(mm) | 偏差(mm) | 限值(mm) | 判定 |",
            "|---|---:|---:|---:|---:|---|",
        ]
        for d in sim["differential_pairs"]:
            L.append(
                f"| {d['p_net']}/{d['n_net']} | {d['p_len_mm']:.2f} | {d['n_len_mm']:.2f} | "
                f"{d['skew_mm']:.3f} | {d['limit_mm']:.2f} | {'PASS' if d['ok'] else 'FAIL'} |"
            )

    if sim["decoupling"]:
        L += [
            "",
            "## 7 去耦电容最短回路核对（P5）",
            "| 电源网 | IC 引脚 | 去耦电容 | 直线距(mm) | 推荐上限(mm) | 判定 |",
            "|---|---|---|---:|---:|---|",
        ]
        for dc in sim["decoupling"]:
            L.append(
                f"| {dc['net']} | {dc['ic_pin']} | {dc['cap_pin']} | {dc['distance_mm']:.2f} | "
                f"{dc['limit_mm']:.1f} | {'PASS' if dc['ok'] else 'RISK'} |"
            )

    v3a = sim.get("datasheet_v3_assets") or {}
    if v3a.get("curves_csv_files") or v3a.get("harvested_resources") or v3a.get("vendor_spice_testbenches"):
        vers = ", ".join(v3a.get("pipeline_versions", []))
        ver_note = f"（pipeline v{vers}）" if vers else ""
        L += ["", f"## 8.1 数据手册实测曲线与官方模型资产{ver_note}"]
        L.append(f"- 已数字化曲线 CSV：`{len(v3a.get('curves_csv_files', []))}` 份，共 `{v3a.get('digitized_curve_points', 0)}` 个精确 (x, y) 采样点")
        for cf in v3a.get("curves_csv_files", []):
            L.append(f"  - `{cf['file']}`（{cf['points']} 行）")
        for sf in v3a.get("vendor_spice_testbenches", []):
            L.append(f"- SPICE Testbench：`{sf}`")
        for ar in v3a.get("harvested_resources", [])[:15]:
            L.append(f"- [{ar['type']}] {ar['part']}: `{ar['filename'] or ar['url']}`")

    L += ["", "## 8 L3b 未覆盖边界（禁止大模型臆测）"]
    for item in sim["l3b_not_covered"]:
        L.append(f"- {item}")

    L += [
        "",
        "## 9 请大模型按以下四项给出评审结论",
        "1. **电流与热安全**：哪些电源/功率路径存在温升或结温裕量不足？给出具体加宽（mm）或并联过孔/铺铜建议。",
        "2. **最短回路与高速 SI**：评估高绕线比网络、去耦距离、换层回流地孔与差分等长偏差对通信稳定性的影响。",
        "3. **优先级改板清单**：按「安规/热 → 电气连通 → SI/回流 → 工艺」给出 Top 3 改动动作。",
        "4. **明确需要人工或场求解器复核的项**：不得把 L3a 通过写成整板 EMC/SI 通过。",
    ]
    return "\n".join(L) + "\n"


def export_simulation_package(project: str | Path, ambient_c: float = 25.0) -> dict[str, Any]:
    """Run analysis and write sim-context.json, parasitic.cir, and llm-sim-prompt.md into 仿真结果/."""
    proj = Path(project)
    sim_dir = proj / "仿真结果"
    sim_dir.mkdir(parents=True, exist_ok=True)
    sim = analyze_simulation(proj, ambient_c=ambient_c)
    json_path = atomic_write_json(sim_dir / "sim-context.json", sim, indent=2)
    cir_path = atomic_write_text(sim_dir / "parasitic.cir", render_spice_parasitic_netlist(sim))
    md_path = atomic_write_text(sim_dir / "llm-sim-prompt.md", render_llm_simulation_prompt(sim))
    return {
        "sim": sim,
        "json_path": str(json_path),
        "spice_path": str(cir_path),
        "prompt_path": str(md_path),
    }
