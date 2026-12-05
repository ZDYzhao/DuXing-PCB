# -*- coding: utf-8 -*-
"""Spec-Driven Development package: requirements / design / tasks.

SDD discipline: the spec is written BEFORE implementation and reviewed by a
human. The generator therefore never overwrites an existing file unless forced
- a spec that silently rewrites itself is not a spec.
"""
from __future__ import annotations

import json
from pathlib import Path

SPEC_DIR = "规格"
FILES = {
    "requirements": "requirements.md",
    "design": "design.md",
    "tasks": "tasks.md",
}


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def render_requirements(plan: dict, brief: dict) -> str:
    L = ["# 需求规格（requirements）", "",
         "> 本文件在动手画图之前写定，由人确认后才进入实现。", ""]
    L.append("## 1 目标")
    L.append("")
    L.append(plan.get("requirement") or "(待填：一句话说明这块板要解决什么问题)")
    L.append("")
    L.append("## 2 物理与系统约束")
    L.append("")
    L.append("| 编号 | 约束 | 来源 | 可否变更 |")
    L.append("|---|---|---|---|")
    for c in plan.get("locked_constraints", []):
        L.append("| %s | %s | %s | 锁定 |" % (c.get("id"), c.get("text"), c.get("source")))
    if not plan.get("locked_constraints"):
        L.append("| - | (未填) | brief.json | - |")
    L.append("")
    L.append("## 3 验收标准")
    L.append("")
    L.append("| 编号 | 判据 | 检查方式 |")
    L.append("|---|---|---|")
    for a in plan.get("acceptance", []):
        L.append("| %s | %s | `%s` |" % (a.get("id"), a.get("text"), a.get("gate")))
    L.append("")
    L.append("## 4 明确不做的事")
    L.append("")
    L.append("- 不做 SI / 串扰 / 瞬态热 / EMC 的自动判定（需场求解或实测）。")
    L.append("- 不替代人工审核：原理图与 PCB 定稿必须由人确认。")
    L.append("")
    return "\n".join(L)


def render_design(plan: dict, bom: list) -> str:
    L = ["# 设计说明（design）", "",
         "> 结构与选型的取舍写在这里；实现细节可回查代码与工程文件。", ""]
    L.append("## 1 模块划分")
    L.append("")
    L.append("| 模块 | 功能 | 关键器件 | 选型理由 |")
    L.append("|---|---|---|---|")
    mods = plan.get("modules") or []
    if mods:
        for m in mods:
            L.append("| %s | %s | %s | %s |" % (m.get("name"), m.get("function"), m.get("parts"), m.get("why", "(待补)")))
    else:
        L.append("| (待填) | | | |")
    L.append("")
    L.append("## 2 选型与成本")
    L.append("")
    if bom:
        L.append("| 位号 | 型号 | 数量 | 单价 | 贴装 | 理由 |")
        L.append("|---|---|---|---|---|---|")
        for b in bom:
            L.append("| %s | %s | %s | %s | %s | %s |" % (
                b.get("refdes"), b.get("part"), b.get("qty", 1), b.get("unit_cny", 0),
                "不贴" if b.get("dnp") else "贴", b.get("why", "(待补)")))
    else:
        L.append("(选型后自动填入)")
    L.append("")
    L.append("## 3 关键计算")
    L.append("")
    L.append("- 走线载流、温升、IR drop、结温：见 `工程解读/计算明细.csv`。")
    L.append("- 公式：外层 `I = 0.048·ΔT^0.44·A^0.725`，内层 `k = 0.024`。")
    L.append("")
    L.append("## 4 风险")
    L.append("")
    for q in plan.get("open_questions", []):
        L.append("- %s" % q)
    L.append("")
    return "\n".join(L)


def render_tasks(plan: dict) -> str:
    L = ["# 任务清单（tasks）", "", "> 一条一勾；没做完的不写「已验证」。", ""]
    L.append("## 计划阶段")
    for t in ["物理契约已确认（brief.json）", "目标卡已确认（plan.json）",
              "需求规格已由人审核（本目录 requirements.md）", "选型与 BOM 已确认（含 DNP 标记）"]:
        L.append("- [ ] %s" % t)
    L.append("")
    L.append("## 实现阶段")
    for t in ["原理图已生成", "原理图已人工审核并定稿", "PCB 已生成", "PCB 已人工修改"]:
        L.append("- [ ] %s" % t)
    L.append("")
    L.append("## 验收阶段")
    for a in plan.get("acceptance", []):
        L.append("- [ ] %s：%s（`%s`）" % (a.get("id"), a.get("text"), a.get("gate")))
    L.append("")
    return "\n".join(L)


def write_spec(project: str | Path, force: bool = False) -> dict:
    """Write the three spec files; existing files are kept unless force=True."""
    project = Path(project)
    d = project / SPEC_DIR
    d.mkdir(parents=True, exist_ok=True)
    plan = _load(project / "plan.json", {})
    brief = _load(project / "brief.json", {})
    bom = _load(project / "bom.json", [])
    payload = {
        "requirements": render_requirements(plan, brief),
        "design": render_design(plan, bom),
        "tasks": render_tasks(plan),
    }
    written, skipped = [], []
    for key, text in payload.items():
        p = d / FILES[key]
        if p.exists() and not force:
            skipped.append(p.name)
            continue
        with p.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        written.append(p.name)
    return {"written": written, "skipped": skipped, "dir": str(d)}
