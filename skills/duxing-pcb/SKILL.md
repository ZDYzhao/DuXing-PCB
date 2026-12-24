---
name: duxing-pcb
description: PCB 专用的笃行编排 Skill（方案 B 嵌套结构，固定文件名 + 变量动态版本路由）。统筹物理契约 -> 数据手册精读与曲线数字化 -> 原理图 S-1..S-6/ERC 与 Source 建图 -> 分层真实焊盘 45° PathFinder 布线 -> 大模型零幻觉仿真包 -> 嘉立创 CLI 闭环 -> 三分审查闸门与增量改版。
---

# 笃行 · PCB（DuXing-PCB · 固定命名与变量动态路由）

> **单一版本真相源约定**：核心脚本与文档**文件名永远不带版本号**。主包版本唯一定义在 `duxing_pcb/__init__.py`（`__version__`），数据手册解析流水线版本唯一定义在 `duxing_datasheet_pipeline.py`（`__version__`）。后续升级只需直接替换同名文件，CLI / Gate / 仿真包 / 路由均通过运行时变量自动识别最新版本，无需批量修改引用文件名。

全目录逐文件映射表见 **[ASSET_MAP.md](ASSET_MAP.md)**，集成架构见 **[docs/SKILL_INTEGRATION.md](../../docs/SKILL_INTEGRATION.md)**。

## 关键文件与命令索引
- `duxing_pcb/__init__.py`、`duxing_pcb/__main__.py`、`duxing_pcb/_io.py`、`duxing_pcb/cli.py`
- `duxing_pcb/spec.py`、`duxing_pcb/plan.py`、`duxing_pcb/sdd.py`、`duxing_pcb/package.py`、`duxing_pcb/bom.py`
- `duxing_pcb/duxing_datasheet_pipeline.py`、`duxing_pcb/datasheet.py`、`duxing_datasheet_pipeline.py`、`batch*_verified/*`、`*_real_run_log.md`
- `duxing_pcb/rules.py`、`duxing_pcb/schematic.py`、`duxing_pcb/sch_build.py`、`duxing_pcb/footprint.py`、`duxing_pcb/footprint_export.py`
- `duxing_pcb/placement.py`、`duxing_pcb/router.py`、`duxing_pcb/freerouting.py`、`.tmp/freerouting.jar`
- `duxing_pcb/physics.py`、`duxing_pcb/sim_pack.py`、`duxing_pcb/builder.py`、`duxing_pcb/eda.py`、`duxing_pcb/check.py`
- `duxing_pcb/report.py`、`duxing_pcb/gate.py`、`duxing_pcb/revision.py`、`duxing_pcb/skill_index.py`、`duxing_pcb/js/probe.js`
- `rules/catalog.json`、`rules/topology.json`、`docs/topology-rules.md`、`duxing_pcb/topology.py`、`duxing_pcb/design_rules.py`、`duxing_pcb/drc_guard.py`、`duxing_pcb/pcb_route.py`、`duxing_pcb/recipes.py`、`duxing_pcb/js/recipes/*`、`scripts/local_m1_verify.ps1`、`THIRD_PARTY_NOTICES.md`、`README.md`、`ACCEPTANCE.md`、`limitations.md`、`CHANGELOG.md`、`evidence/*`、`.github/workflows/ci.yml`、`.duxing-projects.json`、`pyproject.toml`、`requirements.txt`、`LICENSE`、`.gitignore`、`.gitattributes`
- `0-README-四份怎么配合用.md`、`1-内置脚本指令SKILL-20261019.md`、`2-pcbSKILL-20261027.md`、`3-pcbSKILL-20261101.md`、`4-pcb-eda-review-SKILL-20261114.md`
- `docs/SKILL_INTEGRATION.md`、`docs/AUDIT-FIXES-v1.1.0.md`、`docs/AUDIT-FIXES-v1.0.0.md`、`docs/rules-ai.md`、`docs/rules-layout.md`、`docs/rules-schematic.md`、`docs/project-layout.md`、`docs/technical-path.md`、`docs/HANDOVER.md`、`docs/decisions-pcb-agent.md`、`docs/requirements.md`、`docs/placement.md`、`docs/status.md`、`docs/submission.md`
- `tests/test_*.py`、`cases/case1-end2end/*`、`cases/case2-revision/*`、`cases/case3-conflict/*`、`cases/case4-4layer-hs/*`、`cases/DUXING-TEST/*`、`cases/555呼吸灯板/*`、`cases/demo/*`
- 历史归档：`archive/*`、`duxing_datasheet_pipeline_v*.py`、`DuXing-PCB-v1.1.0-full.zip`、`DuXing-PCB-v1.1.0-light.zip`
