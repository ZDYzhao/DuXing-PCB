# -*- coding: utf-8 -*-
"""Deterministic 2D topology & reference-plane projection gate (P2/P3/P6/P8/P9/P10)."""
from __future__ import annotations

import math
from typing import Any

from . import physics, rules


def _point_in_rect(x: float, y: float, r: dict) -> bool:
    return (float(r["x"]) - 1e-9 <= x <= float(r["x"]) + float(r["w"]) + 1e-9 and
            float(r["y"]) - 1e-9 <= y <= float(r["y"]) + float(r["h"]) + 1e-9)


def _point_in_plane(x: float, y: float, plane: dict) -> bool:
    if not _point_in_rect(x, y, plane):
        return False
    for void in plane.get("voids", []):
        if _point_in_rect(x, y, void):
            return False
    return True


def _sample_segment(p1: dict, p2: dict, step_mm: float = 0.25) -> list[tuple[float, float]]:
    x1, y1 = float(p1["x"]), float(p1["y"])
    x2, y2 = float(p2["x"]), float(p2["y"])
    dist = math.hypot(x2 - x1, y2 - y1)
    n = max(2, int(math.ceil(dist / max(step_mm, 0.05))))
    return [(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n + 1)]


def _adjacent_ref_layers(sig_layer: int, total_layers: int) -> list[int]:
    if total_layers >= 4:
        if sig_layer == 0:
            return [1]
        if sig_layer == total_layers - 1:
            return [total_layers - 2]
        return [1, 2]
    return [1 if sig_layer == 0 else 0]


def _plane_net_area_mm2(plane: dict) -> float:
    gross = max(0.0, float(plane.get("w", 0.0)) * float(plane.get("h", 0.0)))
    void_area = sum(max(0.0, float(v.get("w", 0.0)) * float(v.get("h", 0.0))) for v in plane.get("voids", []))
    return max(0.0, gross - void_area)


def _rect_overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def evaluate_topology(
    netlist: dict,
    routes: dict,
    planes_doc: dict | None = None,
    layers: int = 2,
    copper_oz: float = 1.0,
) -> dict[str, Any]:
    topo_cfg = rules.load_topology_rules()
    hard: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    passed: list[str] = []

    nets = netlist.get("nets", [])
    diff_pairs = netlist.get("diff_pairs", [])
    net_classes: dict[str, dict] = {
        n.get("name", ""): rules.classify_net(n.get("name", ""), n.get("net_class"), topo_cfg)
        for n in nets
    }

    naming_issues = rules.check_net_conventions(nets, diff_pairs)
    for ni in naming_issues:
        risks.append({"rule": ni["rule"], "location": ni["net"], "detail": ni["detail"]})
    if not naming_issues:
        passed.append(f"网络命名规范与差分对称性检查通过（{len(nets)} 条网络）")

    planes = (planes_doc or {}).get("planes", [])
    bridges = (planes_doc or {}).get("bridges", [])

    p6_bad = 0
    for idx, pl in enumerate(planes):
        pnet = str(pl.get("net") or "").strip()
        area = _plane_net_area_mm2(pl)
        if not pnet and area > 1.0:
            p6_bad += 1
            hard.append({"rule": "P6", "location": f"layer {pl.get('layer')} plane[{idx}]",
                         "detail": f"floating copper island (no net) with area {area:.2f} mm^2 > 1.0 mm^2"})
    if planes and p6_bad == 0:
        passed.append(f"P6 无浮岛铜（已检查 {len(planes)} 块铜皮）")

    p8_bad = 0
    for pl in planes:
        cur_a = float(pl.get("current_a") or 0.0)
        if cur_a <= 0:
            continue
        is_internal = int(pl.get("layer", 0)) not in (0, max(0, layers - 1))
        base_w = min(float(pl.get("w", 0.0)), float(pl.get("h", 0.0)))
        eff_w = float(pl["effective_width_mm"]) if pl.get("effective_width_mm") is not None else max(
            0.05, base_w - sum(float(v.get("h", 0.0)) for v in pl.get("voids", []))
        )
        req_w = physics.width_for_current(cur_a, thickness_oz=copper_oz, delta_t_c=10.0, internal=is_internal)
        if eff_w + 1e-6 < req_w:
            p8_bad += 1
            hard.append({"rule": "P8", "location": f"{pl.get('net') or 'plane'}@L{pl.get('layer')}",
                         "detail": f"plane effective neck {eff_w:.2f} mm < required {req_w:.2f} mm for {cur_a:.2f} A (10C)"})
    if any(float(p.get("current_a") or 0.0) > 0 for p in planes) and p8_bad == 0:
        passed.append("P8 电源/地平面有效载流满足 10℃ 温升上限")

    p2_bad = p3_bad = 0
    if planes:
        by_layer: dict[int, list[dict]] = {}
        for pl in planes:
            by_layer.setdefault(int(pl.get("layer", 0)), []).append(pl)
        for seg in routes.get("segments", []):
            sname = seg.get("net", "")
            cls = net_classes.get(sname) or rules.classify_net(sname, seg.get("net_class"), topo_cfg)
            if not (cls.get("forbid_split_cross") or cls.get("require_solid_ref")):
                continue
            ref_layers = _adjacent_ref_layers(int(seg.get("layer", 0)), layers)
            ref_planes = [pl for rl in ref_layers for pl in by_layer.get(rl, []) if str(pl.get("net") or "").strip()]
            pts = seg.get("points", [])
            for a, b in zip(pts, pts[1:]):
                samples = _sample_segment(a, b, step_mm=0.25)
                domains_hit: set[str] = set()
                uncovered = 0
                for sx, sy in samples:
                    hit_nets = [str(pl["net"]).strip() for pl in ref_planes if _point_in_plane(sx, sy, pl)]
                    if not hit_nets:
                        uncovered += 1
                    else:
                        domains_hit.update(hit_nets)
                if cls.get("forbid_split_cross") and len(domains_hit) > 1:
                    p2_bad += 1
                    hard.append({"rule": "P2", "location": f"{sname}@L{seg.get('layer')}",
                                 "detail": f"trace crosses plane split between domains {sorted(domains_hit)}"})
                if cls.get("require_solid_ref") and uncovered > 0:
                    p3_bad += 1
                    cov_pct = (1.0 - uncovered / len(samples)) * 100.0
                    hard.append({"rule": "P3", "location": f"{sname}@L{seg.get('layer')}",
                                 "detail": f"reference plane discontinuity under trace (coverage {cov_pct:.1f}% < 100%)"})
        if p2_bad == 0:
            passed.append("P2 高速/敏感走线零跨分割")
        if p3_bad == 0:
            passed.append("P3 高速/敏感走线正下方参考面连续（100% 覆盖）")

    gnd_domains = sorted({
        str(pl.get("net")).strip()
        for pl in planes
        if str(pl.get("net") or "").strip().upper() in ("GND", "DGND", "AGND", "PGND", "GND_ANA", "GND_PWR")
    })
    if len(gnd_domains) > 1:
        bridged = {str(br.get(k, "")).strip() for br in bridges for k in ("from", "to") if str(br.get(k, "")).strip()}
        missing_br = [d for d in gnd_domains if d not in bridged]
        if missing_br:
            hard.append({"rule": "P9", "location": ",".join(gnd_domains),
                         "detail": f"split ground domains without declared single-point bridge: {missing_br}"})
        else:
            passed.append(f"P9 多地域单点桥接已声明（{', '.join(gnd_domains)}）")

    noisy_pts, quiet_pts = [], []
    for seg in routes.get("segments", []):
        sname = seg.get("net", "")
        cls = net_classes.get(sname) or rules.classify_net(sname, seg.get("net_class"), topo_cfg)
        dom = cls.get("loop_domain")
        if dom == "power_noisy":
            noisy_pts.extend((float(p["x"]), float(p["y"])) for p in seg.get("points", []))
        elif dom == "analog_quiet":
            quiet_pts.extend((float(p["x"]), float(p["y"])) for p in seg.get("points", []))
    if noisy_pts and quiet_pts:
        nb = (min(x for x, _ in noisy_pts), min(y for _, y in noisy_pts), max(x for x, _ in noisy_pts), max(y for _, y in noisy_pts))
        qb = (min(x for x, _ in quiet_pts), min(y for _, y in quiet_pts), max(x for x, _ in quiet_pts), max(y for _, y in quiet_pts))
        ov = _rect_overlap_area(nb, qb)
        if ov > 1.0:
            hard.append({"rule": "P10", "location": "power_noisy vs analog_quiet",
                         "detail": f"power switching loop overlaps analog quiet loop by {ov:.2f} mm^2 (> 1.0 mm^2)"})
        else:
            passed.append("P10 功率噪声回路与模拟小信号回路分离")

    return {
        "schema_version": 1,
        "layers": layers,
        "net_classes": {k: v["id"] for k, v in sorted(net_classes.items())},
        "planes_checked": len(planes),
        "hard_violations": hard,
        "risks": risks,
        "passed_checks": passed,
        "passed": len(hard) == 0,
    }
