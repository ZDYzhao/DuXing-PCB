# -*- coding: utf-8 -*-
"""Deterministic checkers for the remaining 8 catalog rules: T2, T3, R1, R2, D2, D3, D4, D5."""
from __future__ import annotations

import math
import re
from typing import Any

from . import physics

GENERIC_LAYER_RE = re.compile(r"^(layer|inner|signal|copper)[ _-]?\d+$", re.I)
SEMANTIC_LAYER_RE = re.compile(r"(top|bottom|gnd|pwr|power|vcc|3v3|5v|sig|hs|clk|analog)", re.I)
THERMAL_SENSITIVE_RE = re.compile(r"(xtal|osc|crystal|ntc|temp|sensor|adc|electrolytic|cap_elec)", re.I)


def evaluate_design_rules(
    board_meta: dict[str, Any],
    placement: dict[str, Any] | None = None,
    netlist: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate T2, T3, R1, R2, D2, D3, D4, D5 deterministically with clear HARD vs RISK separation."""
    hard: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    passed: list[str] = []

    # T2: Thermal copper area for power > 0.5 W SMD parts (default 100 mm^2 / W estimated)
    t2_checked = t2_bad = 0
    for c in board_meta.get("thermal_parts", []):
        pw = float(c.get("power_w") or 0.0)
        if pw <= 0.5:
            continue
        t2_checked += 1
        copper_mm2 = float(c.get("copper_area_mm2") or 0.0)
        req_mm2 = float(c.get("datasheet_min_copper_mm2") or (pw * 100.0))
        est_note = "" if c.get("datasheet_min_copper_mm2") else " (estimated 100 mm^2/W)"
        if copper_mm2 + 1e-6 < req_mm2:
            t2_bad += 1
            risks.append({
                "rule": "T2",
                "location": c.get("refdes", "?"),
                "detail": f"thermal copper {copper_mm2:.1f} mm^2 < {req_mm2:.1f} mm^2 for {pw:.2f} W{est_note}",
            })
    if t2_checked and t2_bad == 0:
        passed.append(f"T2 散热铜面积满足要求（已核对 {t2_checked} 颗 >0.5W 器件）")

    # T3: Thermal-sensitive components >= 5 mm away from hot parts (>= 0.25 W) on same side
    placements = (placement or {}).get("placements", [])
    comp_meta = {c.get("refdes"): c for c in (netlist or {}).get("components", [])}
    hot_parts, sens_parts = [], []
    for p in placements:
        ref = p.get("refdes", "")
        meta = comp_meta.get(ref, {})
        cx = float(p["x"]) + float(p["w"]) / 2.0
        cy = float(p["y"]) + float(p["h"]) / 2.0
        side = str(p.get("side") or meta.get("side") or "top").lower()
        pw = float(meta.get("power_w") or p.get("power_w") or 0.0)
        val_s = f"{meta.get('value', '')} {meta.get('group', '')} {ref}"
        if pw >= 0.25:
            hot_parts.append((ref, cx, cy, side, pw))
        if bool(meta.get("thermal_sensitive")) or THERMAL_SENSITIVE_RE.search(val_s):
            sens_parts.append((ref, cx, cy, side))
    t3_bad = 0
    for sref, sx, sy, sside in sens_parts:
        for href, hx, hy, hside, hpw in hot_parts:
            if sref == href or sside != hside:
                continue
            dist = math.hypot(sx - hx, sy - hy)
            if dist < 5.0 - 1e-6:
                t3_bad += 1
                risks.append({
                    "rule": "T3",
                    "location": f"{sref} vs {href}",
                    "detail": f"thermal-sensitive {sref} is {dist:.2f} mm (< 5.0 mm) from hot part {href} ({hpw:.2f} W)",
                })
    if sens_parts and hot_parts and t3_bad == 0:
        passed.append(f"T3 热敏器件与发热器件间距均 >= 5.0 mm（{len(sens_parts)} 颗热敏）")

    # R1: Semantic layer naming (Top/GND1/PWR/Bottom, rejecting generic Layer1/Inner1)
    layer_names = board_meta.get("layer_names") or []
    r1_bad = 0
    for ln in layer_names:
        s = str(ln).strip()
        if GENERIC_LAYER_RE.match(s) or not SEMANTIC_LAYER_RE.search(s):
            r1_bad += 1
            risks.append({"rule": "R1", "location": s, "detail": f"generic/non-semantic layer name {s!r}; rename to Top/GND1/PWR/Bottom"})
    if layer_names and r1_bad == 0:
        passed.append(f"R1 层命名体现用途（{', '.join(layer_names)}）")

    # R2: Silkscreen-to-pad clearance >= 0.15 mm, designator present, polarity marked
    silk_items = board_meta.get("silkscreen") or []
    r2_bad = 0
    for item in silk_items:
        ref = item.get("refdes", "?")
        if not item.get("has_designator", True):
            r2_bad += 1
            hard.append({"rule": "R2", "location": ref, "detail": f"{ref} missing silkscreen designator"})
        clr = item.get("clearance_to_pad_mm")
        if clr is not None and float(clr) < 0.15 - 1e-9:
            r2_bad += 1
            hard.append({"rule": "R2", "location": ref, "detail": f"{ref} silkscreen-to-pad clearance {float(clr):.3f} mm < 0.15 mm"})
        if bool(item.get("polarized", False)) and not bool(item.get("has_polarity_mark", False)):
            r2_bad += 1
            hard.append({"rule": "R2", "location": ref, "detail": f"polarized part {ref} missing polarity / pin-1 mark"})
    if silk_items and r2_bad == 0:
        passed.append(f"R2 丝印间距 >= 0.15 mm 且位号/极性标记完整（{len(silk_items)} 颗器件）")

    # D2: Teardrops require post-teardrop DRC re-run
    td = board_meta.get("teardrops")
    if isinstance(td, dict) and td.get("enabled"):
        if not td.get("drc_rerun_after"):
            hard.append({"rule": "D2", "location": "board.teardrops", "detail": "teardrops enabled without post-teardrop DRC re-run"})
        else:
            passed.append("D2 泪滴已启用且已完成生成后 DRC 复跑")

    # D3: Copper connection style (high current/thermal -> solid; hand-solder -> thermal_relief with >= 4 spokes)
    conns = board_meta.get("pad_connections") or []
    d3_bad = 0
    for pc in conns:
        ref = pc.get("refdes", "?")
        style = str(pc.get("style", "")).lower()
        high_cur = bool(pc.get("high_current", False)) or bool(pc.get("thermal_pad", False))
        if high_cur and style != "solid":
            d3_bad += 1
            risks.append({"rule": "D3", "location": ref, "detail": f"high-current/thermal pad {ref} uses {style!r} instead of solid direct connect"})
        elif not high_cur and style == "thermal_relief" and int(pc.get("spokes", 0)) < 4:
            d3_bad += 1
            risks.append({"rule": "D3", "location": ref, "detail": f"thermal relief on {ref} has {pc.get('spokes', 0)} spokes (< 4)"})
    if conns and d3_bad == 0:
        passed.append(f"D3 焊盘铜连接方式合规（{len(conns)} 处）")

    # D4: Hatched vs solid copper (high-speed ref plane forbids hatched; hatched carries reduced effective width)
    pours = board_meta.get("copper_pours") or []
    d4_bad = 0
    for pr in pours:
        fill = str(pr.get("fill", "solid")).lower()
        loc = f"{pr.get('net', 'pour')}@L{pr.get('layer', '?')}"
        if fill == "hatched":
            if bool(pr.get("is_high_speed_ref", False)):
                d4_bad += 1
                hard.append({"rule": "D4", "location": loc, "detail": "hatched copper forbidden as high-speed reference plane"})
            cur_a = float(pr.get("current_a") or 0.0)
            if cur_a > 0:
                eff_w = float(pr.get("width_mm") or 0.0) * float(pr.get("hatch_fill_ratio") or 0.5)
                req_w = physics.width_for_current(cur_a, thickness_oz=float(pr.get("copper_oz") or 1.0), delta_t_c=10.0, internal=bool(pr.get("internal", False)))
                if eff_w + 1e-6 < req_w:
                    d4_bad += 1
                    hard.append({"rule": "D4", "location": loc, "detail": f"hatched copper effective width {eff_w:.2f} mm < required {req_w:.2f} mm for {cur_a:.2f} A"})
    if pours and d4_bad == 0:
        passed.append(f"D4 实心/网格铺铜选型与等效载流合规（{len(pours)} 块铺铜）")

    # D5: 20H rule (decision/tradeoff only — NEVER treated as a hard physics law per rules-ai.md N08)
    s20 = board_meta.get("power_plane_pullback")
    if isinstance(s20, dict):
        h_mm = float(s20.get("dielectric_h_mm") or 0.0)
        pb_mm = float(s20.get("pullback_mm") or 0.0)
        if h_mm > 0:
            target = 20.0 * h_mm
            if pb_mm + 1e-9 < target:
                risks.append({
                    "rule": "D5",
                    "location": "power_plane_pullback",
                    "detail": f"power plane pullback {pb_mm:.2f} mm < 20H ({target:.2f} mm); empirical guideline only — record tradeoff",
                })
            else:
                passed.append(f"D5 电源平面内缩 {pb_mm:.2f} mm >= 20H ({target:.2f} mm)")

    return {
        "schema_version": 1,
        "hard_violations": hard,
        "risks": risks,
        "passed_checks": passed,
        "passed": len(hard) == 0,
    }
