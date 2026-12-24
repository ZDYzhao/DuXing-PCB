# 证据索引（Single Source of Truth）

| 指标 / 结论 | 实测数值 | 唯一来源文件 | 复跑命令 |
|---|---|---|---|
| 全量自动化单元测试通过数 | `104` / `104`（`passed=true`） | `evidence/unittest-summary.json`、`evidence/unittest-output.txt` | `python -m unittest discover -s tests -v` |
| Skill 目录覆盖审计 | `files=241`、`unmapped=0`、`missing_in_docs=0`、`passed=true` | `evidence/skill-audit.json` | `python -m duxing_pcb skill-audit --root . --out evidence/skill-audit.json` |
| 数据手册流水线离线自测 | `SELFTEST PASS`（`rc=0`） | `evidence/ds-validate-selftest.txt` | `python -m duxing_pcb ds-validate --selftest` |
| `case1-end2end` 2 层布线与闸门 | `unrouted=0`、`hard_violations=0` | `evidence/case1-routes.json`、`evidence/case1-gate-report.json` | `python -m duxing_pcb gate cases/case1-end2end` |
| `case2-revision` 增量改版与三向合并 | 保留人工修改、采纳 Agent 新增、拦截非法改层 | `evidence/case2-merge-report.json` | `python -m duxing_pcb rev-check --base-plan cases/case2-revision/base-plan.json --revised-brief cases/case2-revision/revised-brief.json` |
| `case4-4layer-hs` 全栈离线闸门（仿真+拓扑+设计规则+DRC 锁） | `unrouted=0`、`hard_violations=0`、`topo_passed=True`、`drc_lock=45a1bd6ae6f7...` | `evidence/case4-gate-report.json`、`evidence/case4-sim-context.json`、`evidence/case4-topo-report.json`、`evidence/case4-design-report.json`、`evidence/case4-drc-rules.lock.json` | `python -m duxing_pcb gate cases/case4-4layer-hs` |
| 真机 EasyEDA Pro 原生 DRC（历史未闭环实证） | `drc=False`（顶层 `2` 类、递归计数 `5` 条违规） | `evidence/duxing-test-build-demo.json`、`evidence/duxing-test-build-report.json` | 本地桌面端运行 `scripts/local_m1_verify.ps1` |
