# -*- coding: utf-8 -*-
"""Unified verification gate and tri-partite review report (docs/rules-ai.md §7).

Outputs three explicit categories (never conflating unverified items with PASS):
  1. 确定违规 (HARD / definite violations with rule ID & evidence)
  2. 疑似风险 (warnings / borderline findings requiring confirmation)
  3. 信息不足 (missing datasheets, unrun native DRC, L3b field-solver boundaries)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._io import atomic_write_json, atomic_write_text
from . import design_rules, drc_guard, topology
from .bom import validate_bom
from .datasheet import get_pipeline_version, load_project_datasheets, load_v3_knowledge_packs, validate_v3_knowledge_pack_dict, verify_project_against_datasheets
from .footprint import load_project_footprints
from .placement import parse_netlist, place
from .report import DT_LIMIT_C, trace_rows
from .schematic import check as sch_check, layout as sch_layout


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def run_gate(project: str | Path) -> dict[str, Any]:
    proj = Path(project)
    brief = _load(proj / "brief.json", {})
    plan = _load(proj / "plan.json", {})
    bom = _load(proj / "bom.json", [])
    netlist = _load(proj / "netlist.json", {})
    traces = _load(proj / "traces.json", [])
    sch_data = _load(proj / "sch-layout.json", None)
    pl_data = _load(proj / "placement.json", None)
    drc_report = _load(proj / "build-report.json", None)
    fps = load_project_footprints(proj)

    hard_violations: list[dict] = []
    risks: list[dict] = []
    insufficient: list[dict] = []
    passed_items: list[str] = []

    # 1. Brief & Plan presence
    if not brief:
        insufficient.append({"item": "brief.json", "missing": "physical contract brief.json", "ask": "run duxing-pcb brief"})
    else:
        passed_items.append(f"物理契约 brief.json 已加载（{brief.get('size_mm')} mm, {brief.get('layers')}层）")

    # 2. BOM check (A5 / A6 / sync)
    if not bom:
        insufficient.append({"item": "bom.json", "missing": "BOM list", "ask": "provide bom.json with real LCSC URLs"})
    else:
        bres = validate_bom(bom, netlist=netlist or None, budget_cny=plan.get("budget_cny"))
        for v in bres["violations"]:
            hard_violations.append({"rule": v["rule"], "location": "bom.json", "problem": v["detail"],
                                    "basis": "A5/A6 BOM gate", "fix": "fix BOM refdes/URL/budget"})
        for w in bres["warnings"]:
            risks.append({"rule": w["rule"], "location": "bom.json", "risk": w["detail"],
                          "confirm": "price/BOM sync", "action": "confirm with LCSC"})
        if bres["passed"]:
            passed_items.append(f"BOM 校验通过（{bres['populated_count']} 颗贴装，合计 {bres['total_cny']:.2f} 元，DNP {len(bres['dnp'])} 颗）")

    # 3. Schematic S-1..S-6 + ERC gate (A1)
    if netlist:
        if sch_data is None:
            mods = {c["refdes"]: c.get("module") or c.get("group", "other") for c in netlist.get("components", [])}
            sch_data = sch_layout(netlist, mods)
        elif not sch_data.get("nets") and netlist.get("nets"):
            sch_data = dict(sch_data, nets=netlist["nets"])
        sv = sch_check(sch_data, footprints=fps)
        for v in sv:
            sev = v.get("severity", "error")
            if sev == "error":
                hard_violations.append({"rule": v["rule"], "location": "schematic", "problem": v["detail"],
                                        "basis": "docs/rules-schematic.md", "fix": "run duxing-pcb sch-correct or fix netlist"})
            else:
                risks.append({"rule": v["rule"], "location": "schematic", "risk": v["detail"],
                              "confirm": "schematic annotation", "action": "add component values/check floating pin"})
        if not [v for v in sv if v.get("severity", "error") == "error"]:
            passed_items.append("原理图 S-1..S-6 可读性与 ERC 门禁通过")
    else:
        insufficient.append({"item": "netlist.json", "missing": "netlist", "ask": "provide netlist.json"})

    # 4. Datasheet L2 verification
    ds_map = load_project_datasheets(proj)
    if not ds_map:
        insufficient.append({"item": "数据手册/", "missing": "component datasheet PDF/MD files",
                             "ask": "place <REF>-<PART>.pdf in 数据手册/ for L2 pin/AMR/thermal verification"})
    elif netlist:
        dres = verify_project_against_datasheets(proj, netlist, footprints=fps, traces=traces, datasheets=ds_map)
        for v in dres["violations"]:
            hard_violations.append({"rule": v["rule"], "location": v["refdes"], "problem": v["detail"],
                                    "basis": "L2 datasheet verification", "fix": "align pinout/voltage/thermal with datasheet"})
        for w in dres["warnings"]:
            risks.append({"rule": w["rule"], "location": w["refdes"], "risk": w["detail"],
                          "confirm": "datasheet operating window", "action": "verify supply/operating margin"})
        if dres["passed"]:
            passed_items.append(f"L2 数据手册核验通过（已核对 {', '.join(dres['checked_components'])}）")

    # 4.5. Datasheet ComponentKnowledgePack hard checks (INT/ERC/FP/OP/SIM)
    v3_packs = load_v3_knowledge_packs(proj)
    active_pv = get_pipeline_version()
    for part_name, kp in sorted(v3_packs.items()):
        vres = validate_v3_knowledge_pack_dict(kp)
        pv = str(kp.get("pipeline_version") or active_pv or "unknown")
        pv_label = f"v{pv}" if pv != "unknown" else "dynamic"
        for hf in vres["hard_fails"]:
            hard_violations.append({
                "rule": hf.get("rule_id", "DS-PIPE"), "location": part_name,
                "problem": hf.get("message", f"datasheet pipeline ({pv_label}) hard check failed"),
                "basis": f"duxing_datasheet_pipeline ({pv_label})",
                "fix": "fix datasheet extraction / remove internal block terms / re-run ds-analyze",
            })
        for wn in vres["warnings"]:
            risks.append({
                "rule": wn.get("rule_id", "DS-PIPE"), "location": part_name,
                "risk": wn.get("message", ""),
                "confirm": f"datasheet pack warning ({pv_label})",
                "action": "verify curve/thermal/footprint data",
            })
        if vres["passed"]:
            passed_items.append(f"数据手册知识包校验通过（{part_name}，pipeline={pv_label}，validator={vres['validator']}）")

    # 5. L3a Physics trace checks (P15 / ΔT)
    if traces:
        trows = trace_rows(traces)
        bad_t = [r for r in trows if not r["ok_temp"]]
        for r in bad_t:
            hard_violations.append({"rule": "P15", "location": f"net {r['net']}",
                                    "problem": f"temp rise {r['delta_t_c']} C > {DT_LIMIT_C} C",
                                    "basis": "IPC-2221", "fix": "widen trace or increase copper oz"})
        if not bad_t:
            passed_items.append(f"L3a 载流与压降计算通过（{len(trows)} 条走线 ΔT <= {DT_LIMIT_C}℃）")
    else:
        insufficient.append({"item": "traces.json", "missing": "trace current/length specs", "ask": "provide traces.json"})

    # 6. Placement & mounting-hole check
    if netlist and brief:
        if pl_data is None:
            board, parts, nets = parse_netlist(netlist)
            pl_data = place(board, parts, nets, footprints=fps, brief=brief)
        for v in pl_data.get("violations", []):
            hard_violations.append({"rule": "C4/M3", "location": v.get("refdes", "board"),
                                    "problem": f"{v.get('kind')}: {v.get('detail')}",
                                    "basis": "brief.json physical contract", "fix": "re-run placement with --brief"})
        if not pl_data.get("violations"):
            passed_items.append(f"布局无重叠、不压安装孔（{pl_data['stats']['placed']}/{pl_data['stats']['requested']}）")

    # 6b. Topology & reference-plane projection gate (P2/P3/P6/P8/P9/P10)
    routes_data = _load(proj / "routes.json", None)
    planes_data = _load(proj / "planes.json", None)
    if netlist and routes_data and planes_data:
        layers_n = int((brief or {}).get("layers", 2))
        t_res = topology.evaluate_topology(netlist, routes_data, planes_data, layers=layers_n)
        for v in t_res["hard_violations"]:
            hard_violations.append({"rule": v["rule"], "location": v["location"], "problem": v["detail"], "basis": "rules/topology.json", "fix": "fix trace/plane geometry"})
        for r in t_res["risks"]:
            risks.append({"rule": r["rule"], "location": r["location"], "risk": r["detail"], "confirm": "net naming / topology", "action": "align with rules/topology.json"})
        passed_items.extend(t_res["passed_checks"])

    # 6c. DRC rule anti-tampering hash guard
    drc_lock = _load(proj / "drc-rules.lock.json", None)
    drc_cur = _load(proj / "drc-rules.json", None)
    if drc_lock and drc_cur:
        g_res = drc_guard.verify_drc_rules(drc_lock, drc_cur)
        if g_res["passed"]:
            passed_items.append(f"DRC 规则防篡改锁核验通过（sha256={g_res['actual_sha256'][:12]}）")
        else:
            for v in g_res["violations"]:
                hard_violations.append({"rule": v["rule"], "location": v["param"], "problem": v["detail"], "basis": "drc-rules.lock.json", "fix": "restore locked DRC rules and fix layout/routing"})

    # 6d. Remaining design rules (T2/T3/R1/R2/D2/D3/D4/D5)
    board_meta = _load(proj / "board-meta.json", None)
    if board_meta:
        dr_res = design_rules.evaluate_design_rules(board_meta, placement=pl_data, netlist=netlist)
        for v in dr_res["hard_violations"]:
            hard_violations.append({"rule": v["rule"], "location": v["location"], "problem": v["detail"], "basis": "duxing_pcb/design_rules.py", "fix": "fix design rule violation"})
        for r in dr_res["risks"]:
            risks.append({"rule": r["rule"], "location": r["location"], "risk": r["detail"], "confirm": "design rule review", "action": "verify or record tradeoff"})
        passed_items.extend(dr_res["passed_checks"])

    # 7. Native DRC status & L3b boundary
    if drc_report and drc_report.get("drc") is True and not drc_report.get("fatal"):
        passed_items.append("L0 EasyEDA 原生 DRC 通过")
    elif drc_report and (drc_report.get("fatal") or drc_report.get("drc") is False):
        hard_violations.append({"rule": "A2/A3", "location": "build-report.json",
                                "problem": f"native DRC failed or fatal: {drc_report.get('fatal') or 'drc=false'}",
                                "basis": "EasyEDA native DRC", "fix": "close M1 netlist->PCB loop and re-route"})
    else:
        insufficient.append({"item": "L0 原生 DRC", "missing": "local lceda-pro DRC run",
                             "ask": "run duxing-pcb sch-build + autoroute/build on desktop client"})

    insufficient.append({"item": "L3b 场求解（SI/串扰/EMC/瞬态热）",
                         "missing": "not covered by closed-form code or CLI",
                         "ask": "external field solver or lab measurement"})

    if hard_violations:
        verdict = "不通过"
    elif risks or any(i["item"] not in ("L3b 场求解（SI/串扰/EMC/瞬态热）",) for i in insufficient):
        verdict = "信息不足 / 有条件通过"
    else:
        verdict = "通过"

    return {
        "project": proj.name,
        "verdict": verdict,
        "hard_violations": hard_violations,
        "risks": risks,
        "insufficient": insufficient,
        "passed": passed_items,
    }


def render_gate_markdown(rep: dict) -> str:
    L = [f"# {rep['project']} · 审查与闸门报告", "", "## 结论", rep["verdict"], ""]
    L += ["## 确定违规（HARD）", "| 编号 | 位置 | 问题 | 依据 | 修复建议 |", "|---|---|---|---|---|"]
    if rep["hard_violations"]:
        for v in rep["hard_violations"]:
            L.append(f"| {v['rule']} | {v['location']} | {v['problem']} | {v['basis']} | {v['fix']} |")
    else:
        L.append("| - | - | 无 | - | - |")
    L += ["", "## 疑似风险（需确认）", "| 编号 | 位置 | 风险 | 需确认信息 | 建议动作 |", "|---|---|---|---|---|"]
    if rep["risks"]:
        for r in rep["risks"]:
            L.append(f"| {r['rule']} | {r['location']} | {r['risk']} | {r['confirm']} | {r['action']} |")
    else:
        L.append("| - | - | 无 | - | - |")
    L += ["", "## 信息不足（无法判断）", "| 项目 | 缺什么 | 向谁确认 |", "|---|---|---|"]
    for i in rep["insufficient"]:
        L.append(f"| {i['item']} | {i['missing']} | {i['ask']} |")
    L += ["", "## 已通过项"]
    for p in rep["passed"]:
        L.append(f"- {p}")
    L += ["", "## 下一步"]
    if rep["hard_violations"]:
        L.append("1. 优先清零上方「确定违规（HARD）」条目后重跑 `duxing-pcb gate`。")
    L.append("2. 在本机嘉立创桌面端跑 `duxing-pcb sch-build` 与 `duxing-pcb autoroute` 完成 L0 原生 DRC 闭环。")
    L.append("3. 人工复核 L3b（SI/EMC/瞬态热）与关键测试点（R3/S-5.3）。")
    return "\n".join(L) + "\n"


def write_gate_report(project: str | Path) -> tuple[Path, Path, dict]:
    proj = Path(project)
    rep = run_gate(proj)
    md_path = atomic_write_text(proj / "工程解读" / "审查报告.md", render_gate_markdown(rep))
    json_path = atomic_write_json(proj / "gate-report.json", rep)
    return md_path, json_path, rep
