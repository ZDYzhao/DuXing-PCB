# DuXing-PCB 验收矩阵（ACCEPTANCE）

> 原则：每条目标必须指向仓库内**真实存在**的证据文件与可复跑命令；未闭环项诚实标「未达」，未在真机桌面端实跑项标「待验」，绝不把离线通过写成真机打样通过。

| 编号 | 验收目标 | 证据路径（单一真相源） | 判定方法（可复跑命令） | 当前状态 |
|---|---|---|---|---|
| **T-UNIT** | 全量自动化单元测试（原 84 项 + 新增离线闭环与数字一致性守卫测试，总计 104 项） | `evidence/unittest-summary.json`、`evidence/unittest-output.txt` | `python -m unittest discover -s tests -v`（断言 `returncode == 0`、`tests_ran == 104`） | **通过** |
| **T-SKILL** | 全目录文件 100% 纳入 Skill 路由与覆盖率门禁（零孤儿文件、零文档遗漏） | `evidence/skill-audit.json` | `python -m duxing_pcb skill-audit --root .`（断言 `unmapped_files == []`、`passed == true`） | **通过** |
| **T-DS** | 数据手册解析流水线离线自测 | `evidence/ds-validate-selftest.txt` | `python -m duxing_pcb ds-validate --selftest`（断言退出码 `0`） | **通过** |
| **C1-GATE** | `cases/case1-end2end`（2 层 555 呼吸灯板）0 未布通且统一三分闸门零确定违规 | `evidence/case1-routes.json`、`evidence/case1-gate-report.json` | `python -m duxing_pcb gate cases/case1-end2end`（断言 `unrouted == 0`、`hard_violations == []`） | **通过** |
| **C2-REV** | `cases/case2-revision`（M5 增量改版锁定约束 + 人优先三向合并） | `evidence/case2-merge-report.json`、`cases/case2-revision/rev-check.json` | `python -m duxing_pcb rev-check --base-plan cases/case2-revision/base-plan.json --revised-brief cases/case2-revision/revised-brief.json` | **通过** |
| **C4-FULL** | `cases/case4-4layer-hs`（4 层高速高流板）：12 类网类布线 + 仿真包 + 拓扑投影（P2/P3/P6/P8/P9/P10）+ 剩余 8 条规则（T2/T3/R1/R2/D2-D5）+ DRC 防篡改锁全接入 `gate` | `evidence/case4-routes.json`、`evidence/case4-sim-context.json`、`evidence/case4-topo-report.json`、`evidence/case4-design-report.json`、`evidence/case4-drc-rules.lock.json`、`evidence/case4-gate-report.json` | `python -m duxing_pcb gate cases/case4-4layer-hs`（断言 `hard_violations == []`） | **通过** |
| **C3-NEG** | `cases/case3-conflict` 超尺寸物理契约拒绝路径（必红反例，带修法） | `cases/case3-conflict/answers.json`、`cases/case3-conflict/expected.txt` | `python -m duxing_pcb brief --answers-file cases/case3-conflict/answers.json --out /tmp/c3.json`（断言非 0 退出码） | **通过** |
| **M1-NETLIST** | EasyEDA Pro 原理图源层建图 → 网表回读非空 → `importChanges` 推送 PCB 焊盘带网络 | `evidence/duxing-test-build-report.json`、`docs/HANDOVER.md`、`scripts/local_m1_verify.ps1` | 本地安装 `lceda-pro` 后运行 `scripts/local_m1_verify.ps1` 与 `sch-build`，核验 `netlistChars > 0`、`pcbImported == true` | **未达** |
| **A2/A3-DRC** | EasyEDA Pro 原生严格 DRC（`pcb_Drc.check(true, false, true)`）0 未连接、0 违规 | `evidence/duxing-test-build-demo.json`（实测 `drc: false`，顶层 `2` 类、递归计数 `5` 条违规） | 本地 `lceda-pro` 桌面端完成 M1 后运行 `build` 检查 `drc == true` 且递归违规数 `== 0` | **未达** |
| **L0-DESKTOP** | 本地 `lceda-pro` 桌面端 API 探针、10 步 Recipe JS 真机实跑与 JDK 21 Freerouting 备援 | `docs/HANDOVER.md`、`duxing_pcb/js/recipes/step09_drc_guard_and_check.js` | 本地工作站运行 `scripts/local_m1_verify.ps1` | **待验** |
