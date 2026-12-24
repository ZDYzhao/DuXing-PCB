# 更新日志（CHANGELOG）

## [1.3.0-offline-complete] - 2026-12-25（云端离线能力全收口）

- **修复 `gate.py` 漏接并完成全量接入**：`duxing-pcb gate` 现已真正串接 `topology`（P2/P3/P6/P8/P9/P10）、`drc_guard`（SHA-256 防篡改锁）与 `design_rules`（T2/T3/R1/R2/D2/D3/D4/D5），并通过端到端测试锁死。
- **12 类拓扑驱动布局与布线**：`router.py` 按 `rules/topology.json` 驱动优先级、默认线宽并输出 `topology_class`；`placement.py` 增加 `P5/T3` 拓扑罚项。
- **补齐剩余 8 条 `todo` 规则**：新增 `duxing_pcb/design_rules.py` 与 `duxing-pcb design-check`。
- **补齐 `cases/case2-revision`（M5 增量改版）与 `duxing-pcb rev-merge`**：含锁定约束正反例与人优先三向合并实跑产物。
- **P1 工程卫生与本地联调脚本**：新增 `THIRD_PARTY_NOTICES.md`、`tests/test_numbers_consistency.py`、`bom.py` 可选 HTTP 可达性探针、`scripts/local_m1_verify.ps1`；全量单元测试 **104 项全过**。
