# 证据索引（Single Source of Truth）

| 指标 / 结论 | 实测数值 | 唯一来源文件 | 复跑命令 |
|---|---|---|---|
| 全量自动化单元测试通过数 | `113` / `113`（`passed=true`） | `evidence/unittest-summary.json`、`evidence/unittest-output.txt` | `python -m unittest discover -s tests -v` |
| Skill 目录覆盖审计 | `unmapped=0`、`missing_in_docs=0`、`passed=true` | `evidence/skill-audit.json` | `python -m duxing_pcb skill-audit --root . --out evidence/skill-audit.json` |
| 数据手册流水线离线自测 | `SELFTEST PASS`（`rc=0`） | `evidence/ds-validate-selftest.txt` | `python -m duxing_pcb ds-validate --selftest` |
| **M1 真机原理图→网表→PCB 闭环** | `placed=9/9, stubs=23, labels=10, flags=13, netlistChars=8014, pcbImported=true, pcbPadsWithNet=23/52, errors=[]` | `evidence/m1-sch-build.json` | `python -m duxing_pcb sch-build --create-project DUXING-M1 --netlist cases/case1-end2end/netlist.json --out evidence/m1-sch-build.json` |
| M1 真机布线前 DRC 基线 | `Connection Error ×23`（未布线正常）+ `Clearance in same footprint ×1`（`J1_A1↔J1_21` 5.9mil<6mil） | `evidence/m1-drc-report.json` | 本地 M1 后 `pcb_Drc.check(true, false, true)` |
| `case1-end2end` 2 层离线布线与闸门 | `unrouted=0`、`hard_violations=0` | `evidence/case1-routes.json`、`evidence/case1-gate-report.json` | `python -m duxing_pcb gate cases/case1-end2end` |
| `case2-revision` 增量改版与三向合并 | 保留人工修改、采纳 Agent 新增、拦截非法改层 | `evidence/case2-merge-report.json` | `python -m duxing_pcb rev-check --base-plan cases/case2-revision/base-plan.json --revised-brief cases/case2-revision/revised-brief.json` |
| `case4-4layer-hs` 全栈离线闸门 | `unrouted=0`、`hard_violations=0`、`topo_passed=True` | `evidence/case4-gate-report.json`、`evidence/case4-sim-context.json`、`evidence/case4-topo-report.json`、`evidence/case4-design-report.json`、`evidence/case4-drc-rules.lock.json` | `python -m duxing_pcb gate cases/case4-4layer-hs` |
