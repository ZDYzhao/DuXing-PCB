# 任务清单（tasks）

> 一条一勾；没做完的不写「已验证」。

## 计划阶段
- [ ] 物理契约已确认（brief.json）
- [ ] 目标卡已确认（plan.json）
- [ ] 需求规格已由人审核（本目录 requirements.md）
- [ ] 选型与 BOM 已确认（含 DNP 标记）

## 实现阶段
- [ ] 原理图已生成
- [ ] 原理图已人工审核并定稿
- [ ] PCB 已生成
- [ ] PCB 已人工修改

## 验收阶段
- [ ] A1：schematic passes S-1..S-6 readability & ERC gates（`schematic.violations == 0`）
- [ ] A2：no unconnected nets (native DRC / netlist closure)（`drc.unconnected == 0`）
- [ ] A3：no DRC violations (native DRC)（`drc.violations == 0`）
- [ ] A4：every physical constraint C1..C6 holds（`brief.locked`）
- [ ] A5：BOM has valid non-placeholder source URLs per populated part（`bom.source_url all present`）
- [ ] A6：BOM cost <= 30.0 CNY (single unit)（`bom.cost <= budget`）
