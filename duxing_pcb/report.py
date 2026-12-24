# -*- coding: utf-8 -*-
"""Generate the human-reviewable explanation that ships with every project."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from . import physics
from .package import DATASHEETS, EXPLAIN, LCEDA, SIMULATION

DT_LIMIT_C = 10.0


def _load(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def trace_rows(traces: list) -> list:
    """One row per trace: formula, temperature rise, IR drop, verdict."""
    rows = []
    for t in traces:
        net = t.get("net", "?")
        i = float(t.get("current_a", 0))
        w = float(t.get("width_mm", 0)) / 0.0254
        length = float(t.get("length_mm", 0))
        oz = float(t.get("copper_oz", 1.0))
        internal = bool(t.get("internal", False))
        v = float(t.get("voltage", 0) or 0)
        dt = physics.trace_delta_t(i, w, oz, internal) if i > 0 else 0.0
        drop = physics.ir_drop(i, length, w, oz) if i > 0 else 0.0
        pct = (drop / v * 100.0) if v else None
        rows.append({
            "net": net, "current_a": i, "width_mm": round(w * 0.0254, 3),
            "copper_oz": oz, "internal": internal, "length_mm": length,
            "delta_t_c": round(dt, 2), "ir_drop_v": round(drop, 4),
            "ir_drop_pct": None if pct is None else round(pct, 2),
            "ok_temp": dt <= DT_LIMIT_C,
            "formula": "I = k*dT^0.44*A^0.725 (k=%s); R = rho*L/A" % ("0.024" if internal else "0.048"),
        })
    return rows


def build_explanation(project: Path) -> dict:
    brief = _load(project / "brief.json", {})
    plan = _load(project / "plan.json", {})
    bom = _load(project / "bom.json", [])
    traces = _load(project / "traces.json", [])
    sim_files = sorted(p.name for p in (project / SIMULATION).glob("*") if p.is_file()) if (project / SIMULATION).is_dir() else []
    sheets = sorted(p.name for p in (project / DATASHEETS).glob("*") if p.is_file()) if (project / DATASHEETS).is_dir() else []
    proj_files = sorted(p.name for p in (project / LCEDA).glob("*") if p.is_file()) if (project / LCEDA).is_dir() else []

    # DNP (do not populate) parts keep their pads but are not fitted, so they
    # must never be counted into unit cost and never block the missing-link check.
    def _unit_val(raw):
        if raw is None or str(raw).strip().lower() in ("", "unknown"):
            return None
        return float(raw)

    unknown_price = [b.get("refdes", "?") for b in bom
                     if not b.get("dnp", False) and _unit_val(b.get("unit_cny")) is None]
    cost = sum((_unit_val(b.get("unit_cny")) or 0.0) * int(b.get("qty", 1))
               for b in bom if not b.get("dnp", False))
    missing_link = [b.get("refdes", "?") for b in bom
                    if not b.get("source_url") and not b.get("dnp", False)]
    dnp = [b.get("refdes", "?") for b in bom if b.get("dnp", False)]
    rows = trace_rows(traces)
    return {"brief": brief, "plan": plan, "bom": bom, "cost": cost,
            "unknown_price": unknown_price,
            "missing_link": missing_link, "dnp": dnp, "traces": rows,
            "datasheets": sheets, "sim": sim_files, "lcda": proj_files}


def render_markdown(data: dict, project_name: str) -> str:
    L = []
    L.append("# %s · 工程解读" % project_name)
    L.append("")
    L.append("> 本文件由 `duxing-pcb explain` 生成，数据来自同目录下的 brief / plan / bom / traces。"
             "每一节都可回溯到原始文件或数据手册，便于人工核查。")
    L.append("")

    L.append("## 1 设计目标与锁定约束")
    L.append("")
    req = data["plan"].get("requirement") or data["brief"].get("requirement") or "(未填)"
    L.append("- 需求：%s" % req)
    for c in data["plan"].get("locked_constraints", []):
        L.append("- %s：%s（来源 %s）" % (c.get("id"), c.get("text"), c.get("source")))
    L.append("")

    L.append("## 2 原理图为什么这么画")
    L.append("")
    L.append("| 模块 | 功能 | 关键器件 | 理由 |")
    L.append("|---|---|---|---|")
    for m in data["plan"].get("modules", []):
        L.append("| %s | %s | %s | %s |" % (m.get("name"), m.get("function"), m.get("parts"), m.get("why")))
    if not data["plan"].get("modules"):
        L.append("| (未填) | - | - | 选型后由 agent 补写，人工审核 |")
    L.append("")

    L.append("## 3 BOM 与成本")
    L.append("")
    if data["bom"]:
        L.append("| 位号 | 型号 | 数量 | 单价(元) | 小计(元) | 贴装 | 立创链接 |")
        L.append("|---|---|---|---|---|---|---|")
        for b in data["bom"]:
            qty = int(b.get("qty", 1))
            raw_u = b.get("unit_cny")
            is_unk = raw_u is None or str(raw_u).strip().lower() in ("", "unknown")
            unit = None if is_unk else float(raw_u)
            is_dnp = bool(b.get("dnp", False))
            unit_s = "unknown" if unit is None else "%.2f" % unit
            sub_s = "—" if is_dnp else ("unknown" if unit is None else "%.2f" % (unit * qty))
            L.append("| %s | %s | %d | %s | %s | %s | %s |" % (
                b.get("refdes", "?"), b.get("part", "?"), qty, unit_s, sub_s,
                "不贴" if is_dnp else "贴",
                b.get("source_url") or ("—" if is_dnp else "**缺失**")))
        L.append("")
        L.append("")
        L.append("**合计：%.2f 元 / 单板**（不含不贴件）" % data["cost"])
        if data.get("dnp"):
            L.append("")
            L.append("> 不贴件（焊盘保留、不上件，不计成本、不需采购）：**%s**" % ", ".join(data["dnp"]))
    else:
        L.append("(未提供 bom.json)")
    if data["missing_link"]:
        L.append("")
        L.append("> ⚠️ 以下器件没有立创链接，不能当作可采购：%s" % ", ".join(data["missing_link"]))
    L.append("")

    L.append("## 4 每条走线的计算")
    L.append("")
    if data["traces"]:
        L.append("公式：外层 `I = 0.048·ΔT^0.44·A^0.725`，内层 `k = 0.024`；`A` 为截面积（mil²），`R = ρL/A`，`ρ = 1.72e-8 Ω·m`。")
        L.append("")
        L.append("| 网络 | 电流(A) | 线宽(mm) | 铜厚(oz) | 内层 | 长度(mm) | 温升(℃) | IR drop(V) | 压降占比 | 判定 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in data["traces"]:
            L.append("| %s | %.2f | %.3f | %.1f | %s | %.1f | %.2f | %.4f | %s | %s |" % (
                r["net"], r["current_a"], r["width_mm"], r["copper_oz"], "是" if r["internal"] else "否",
                r["length_mm"], r["delta_t_c"], r["ir_drop_v"],
                "-" if r["ir_drop_pct"] is None else "%.2f%%" % r["ir_drop_pct"],
                "PASS" if r["ok_temp"] else "FAIL"))
    else:
        L.append("(未提供 traces.json)")
    L.append("")

    L.append("## 5 回路与回流路径")
    L.append("")
    L.append("- 电源回路：`VIN → 开关/MOS → 电感 → 输出电容 → 负载 → 地 → 输入电容`，环路面积越小越好。")
    L.append("- 信号回路：`驱动源 → 信号线 → 负载 → 参考地 → 驱动源`；高频时回流紧贴信号线正下方，**正下方必须连续**。")
    L.append("- 分割检查：高速/敏感信号不得跨越参考面分割；换层处必须就近打回流地孔。")
    L.append("")

    L.append("## 6 数据手册索引")
    L.append("")
    if data["datasheets"]:
        for s in data["datasheets"]:
            L.append("- `数据手册/%s`" % s)
    else:
        L.append("(数据手册目录为空)")
    L.append("")

    L.append("## 7 仿真结果")
    L.append("")
    if data["sim"]:
        for s in data["sim"]:
            L.append("- `仿真结果/%s`" % s)
    else:
        L.append("(暂无仿真结果)")
    L.append("")

    L.append("## 8 未验项")
    L.append("")
    L.append("- SI / 串扰 / 瞬态热 / EMC 未做自动判定，需人工评审。")
    L.append("- 器件参数的准确性依赖数据手册摘录，未逐项复核。")
    L.append("")
    return "\n".join(L)


def write_explanation(project: str | Path) -> Path:
    project = Path(project)
    data = build_explanation(project)
    out = project / EXPLAIN / "解读.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_markdown(data, project.name))
    csv_path = project / EXPLAIN / "计算明细.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, lineterminator="\n", fieldnames=["net", "current_a", "width_mm", "copper_oz", "internal",
                                           "length_mm", "delta_t_c", "ir_drop_v", "ir_drop_pct",
                                           "ok_temp", "formula"])
        w.writeheader()
        for r in data["traces"]:
            w.writerow(r)
    return out
