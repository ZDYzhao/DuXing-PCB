# case2-revision（M5 增量改版与三向合并基准案例）

演示同一工程在增量改版时：
1. **锁定约束守卫（`rev-check`）**：`revised-brief.json` 保持 C1..C6 不变（通过）；`conflict-brief.json` 私改层数 `2 -> 4`（必红拦截）。
2. **三向合并（`rev-merge`，人优先）**：人工将 `R1` 调为 `12k`，Agent 建议 `R1=15k` 并新增 `D2`；合并结果保留人工 `R1=12k`、采纳 Agent 新增 `D2`，并在 `merge-report.json` 中显式记录冲突项。

## 可复现命令

```bash
python -m duxing_pcb rev-check --base-plan cases/case2-revision/base-plan.json --revised-brief cases/case2-revision/revised-brief.json --out cases/case2-revision/rev-check.json
python -m duxing_pcb rev-merge --base cases/case2-revision/base-bom.json --human cases/case2-revision/human-bom.json --agent cases/case2-revision/agent-bom.json --out cases/case2-revision/merge-report.json
```
