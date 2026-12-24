# -*- coding: utf-8 -*-
"""Single source of truth mapping EVERY file in DuXing-PCB to direct or indirect AI Skill calls.

Version policy: filenames remain fixed without version suffixes; actual versions are read
dynamically from `duxing_pcb.__version__` and `duxing_datasheet_pipeline.__version__`.
"""
from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

ASSET_REGISTRY: list[dict[str, Any]] = [
    {"path": "skills/duxing-pcb/SKILL.md", "role": "skill_entry", "call_mode": "read_on_demand",
     "tasks": ["all"], "invoked_via": "AI Skill Loader / DuXing-PCB 唯一入口",
     "summary": "笃行·PCB 主控编排 Skill（整合 PDCA + 数据手册流水线 + 原理图 + PathFinder-45 + 仿真包 + JLCEDA CLI）"},
    {"path": "skills/duxing-pcb/ASSET_MAP.md", "role": "skill_index_doc", "call_mode": "read_on_demand",
     "tasks": ["all", "audit"], "invoked_via": "SKILL.md -> ASSET_MAP.md / skill_index.render_asset_map_md()",
     "summary": "全目录资产调用地图，保证文件夹内每个文件都有明确调用入口"},
    {"path": "duxing_pcb/__init__.py", "role": "package_meta", "call_mode": "direct_import",
     "tasks": ["all"], "invoked_via": "import duxing_pcb", "summary": "包初始化与主包唯一版本变量 __version__"},
    {"path": "duxing_pcb/__main__.py", "role": "cli_entry", "call_mode": "direct_cli",
     "tasks": ["all"], "invoked_via": "python -m duxing_pcb", "summary": "模块命令行启动入口"},
    {"path": "duxing_pcb/_io.py", "role": "core_util", "call_mode": "indirect_by_module",
     "tasks": ["all", "spec", "datasheet", "sim", "gate"], "invoked_via": "spec/plan/builder/datasheet/gate/sim_pack/cli",
     "summary": "原子写入 UTF-8（无 BOM）+ LF 行尾工具"},
    {"path": "duxing_pcb/cli.py", "role": "cli_router", "call_mode": "direct_cli",
     "tasks": ["all", "datasheet", "schematic", "layout", "route", "sim", "eda", "bom", "revision", "audit"],
     "invoked_via": "duxing-pcb <subcommand>", "summary": "全功能 CLI 调度器（动态读取模块版本；含 ds-handoff/ds-analyze/ds-validate/skill-audit/sim-export）"},
    {"path": "duxing_pcb/spec.py", "role": "contract", "call_mode": "direct_cli",
     "tasks": ["plan", "revision"], "invoked_via": "duxing-pcb brief / revision.py / placement.py",
     "summary": "物理契约校验（板框/层数/孔/板形/板厚/接口朝向）与拒绝修法"},
    {"path": "duxing_pcb/plan.py", "role": "contract", "call_mode": "direct_cli",
     "tasks": ["plan", "revision"], "invoked_via": "duxing-pcb plan / sdd.py / report.py",
     "summary": "目标卡（C1..Cn 锁定约束 + A1..An 验收闸门）"},
    {"path": "duxing_pcb/sdd.py", "role": "spec_docs", "call_mode": "direct_cli",
     "tasks": ["plan"], "invoked_via": "duxing-pcb spec <project>", "summary": "生成 规格/ 三件套，默认不覆盖人工改动"},
    {"path": "duxing_pcb/package.py", "role": "project_layout", "call_mode": "direct_cli",
     "tasks": ["plan", "audit"], "invoked_via": "duxing-pcb new <name> / report.py",
     "summary": "创建并统计六大标准工程子目录（规格/数据手册/封装和模型/工程解读/仿真结果/嘉立创工程）"},
    {"path": "duxing_pcb/bom.py", "role": "bom_gate", "call_mode": "direct_cli",
     "tasks": ["bom", "gate"], "invoked_via": "duxing-pcb bom-check / gate.py",
     "summary": "BOM 与网表同步、非占位链接校验、DNP 隔离与预算闸门（A5/A6）"},
    {"path": "duxing_pcb/duxing_datasheet_pipeline.py", "role": "datasheet_pipeline_engine", "call_mode": "direct_cli",
     "tasks": ["datasheet", "curve", "sim", "schematic"],
     "invoked_via": "duxing-datasheet | duxing-pcb ds-handoff / ds-analyze / ds-validate | datasheet.py",
     "summary": "固定文件名数据手册解析流水线（版本由文件内 __version__ 动态决定，更新时直接替换本文件）"},
    {"path": "duxing_pcb/datasheet.py", "role": "datasheet_facade", "call_mode": "direct_cli",
     "tasks": ["datasheet", "curve", "gate", "sim"],
     "invoked_via": "duxing-pcb datasheet | ds-handoff | ds-analyze | ds-validate | gate.py | sim_pack.py",
     "summary": "统一数据手册门面：按固定变量路由加载 duxing_datasheet_pipeline.py 并动态读取 __version__"},
    {"path": "duxing_pcb/rules.py", "role": "rules_engine", "call_mode": "direct_import",
     "tasks": ["schematic", "layout", "audit"], "invoked_via": "schematic.py / tests/test_rules.py",
     "summary": "加载校验 rules/catalog.json、tier 分级、S-4.1 网络命名与 S-4.2 位号检查"},
    {"path": "duxing_pcb/schematic.py", "role": "schematic_rules", "call_mode": "direct_cli",
     "tasks": ["schematic", "gate"], "invoked_via": "duxing-pcb sch / sch-correct / gate.py",
     "summary": "原理图左进右出分区、S-1.1..S-6.4 完整检查 + 严格 ERC + 自动纠错"},
    {"path": "duxing_pcb/sch_build.py", "role": "schematic_eda_bridge", "call_mode": "direct_cli",
     "tasks": ["schematic", "eda", "datasheet"],
     "invoked_via": "duxing-pcb sch-build [--from-plan <jlceda_plan.json>]",
     "summary": "M1 原理图源层建图与推 PCB（直接消费数据手册流水线复刻计划）"},
    {"path": "duxing_pcb/footprint.py", "role": "geometry_model", "call_mode": "direct_import",
     "tasks": ["layout", "route", "schematic", "datasheet", "sim", "gate"],
     "invoked_via": "placement.py / router.py / schematic.py / datasheet.py / sim_pack.py / gate.py",
     "summary": "精确封装模型"},
    {"path": "duxing_pcb/footprint_export.py", "role": "eda_footprint_export", "call_mode": "direct_cli",
     "tasks": ["eda", "layout"], "invoked_via": "duxing-pcb footprint-export",
     "summary": "调用 lib_Footprint.getGeometry 零近似导出精确封装 JSON"},
    {"path": "duxing_pcb/placement.py", "role": "pcb_placement", "call_mode": "direct_cli",
     "tasks": ["layout", "gate"], "invoked_via": "duxing-pcb place / gate.py",
     "summary": "greedy/anneal 双求解器"},
    {"path": "duxing_pcb/router.py", "role": "pcb_router_primary", "call_mode": "direct_cli",
     "tasks": ["route", "sim"], "invoked_via": "duxing-pcb route / sim_pack.py / builder.py",
     "summary": "自研主力拓扑感知分层 45° PathFinder 拆线重布引擎"},
    {"path": "duxing_pcb/freerouting.py", "role": "pcb_router_optional", "call_mode": "direct_cli",
     "tasks": ["route", "eda"], "invoked_via": "duxing-pcb autoroute --engine ultra-fast|freerouting",
     "summary": "可选布线桥：JLCEDA ULTRA_FAST + .tmp/freerouting.jar"},
    {"path": "duxing_pcb/physics.py", "role": "physics_engine", "call_mode": "direct_import",
     "tasks": ["sim", "datasheet", "layout", "report"],
     "invoked_via": "report.py / sim_pack.py / datasheet.py",
     "summary": "闭式物理公式库"},
    {"path": "duxing_pcb/sim_pack.py", "role": "simulation_llm_pack", "call_mode": "direct_cli",
     "tasks": ["sim", "datasheet", "review"], "invoked_via": "duxing-pcb sim-export <project>",
     "summary": "零幻觉仿真包导出器"},
    {"path": "duxing_pcb/builder.py", "role": "eda_pcb_builder", "call_mode": "direct_cli",
     "tasks": ["eda", "route"], "invoked_via": "duxing-pcb build / duxing-pcb probe-api",
     "summary": "2/4/6 层 PCB 写入与只读探针 probe-api"},
    {"path": "duxing_pcb/eda.py", "role": "eda_cli_driver", "call_mode": "direct_import",
     "tasks": ["eda", "schematic", "layout", "route"],
     "invoked_via": "builder.py / sch_build.py / footprint_export.py / cli.py",
     "summary": "lceda-pro 无头会话驱动"},
    {"path": "duxing_pcb/check.py", "role": "eda_health_check", "call_mode": "direct_cli",
     "tasks": ["eda", "audit"], "invoked_via": "duxing-pcb check doctor|sessions",
     "summary": "CLI 桥接连接状态与只读会话检查"},
    {"path": "duxing_pcb/report.py", "role": "explain_report", "call_mode": "direct_cli",
     "tasks": ["review", "bom"], "invoked_via": "duxing-pcb explain <project> / gate.py",
     "summary": "生成 工程解读/解读.md 与 计算明细.csv"},
    {"path": "duxing_pcb/gate.py", "role": "gate_verifier", "call_mode": "direct_cli",
     "tasks": ["gate", "review", "datasheet"], "invoked_via": "duxing-pcb gate <project>",
     "summary": "统一闸门与三分审查报告"},
    {"path": "duxing_pcb/revision.py", "role": "revision_m5", "call_mode": "direct_cli",
     "tasks": ["revision"], "invoked_via": "duxing-pcb rev-check",
     "summary": "M5 增量改版锁定约束核对与三向合并"},
    {"path": "duxing_pcb/skill_index.py", "role": "skill_router_audit", "call_mode": "direct_cli",
     "tasks": ["all", "audit"], "invoked_via": "duxing-pcb skill-audit [--route <task>]",
     "summary": "全目录资产登记表、孤儿文件检测器与任务->文件动态路由器"},
    {"path": "duxing_pcb/js/probe.js", "role": "eda_js_probe", "call_mode": "read_on_demand",
     "tasks": ["eda", "audit"], "invoked_via": "lceda-pro invoke --session <id> --code-file duxing_pcb/js/probe.js",
     "summary": "只读编辑器 API 探测脚本"},
    {"path": "rules/catalog.json", "role": "rules_catalog", "call_mode": "indirect_by_module",
     "tasks": ["all", "schematic", "layout", "datasheet", "audit"], "invoked_via": "rules.load_catalog()",
     "summary": "57 条机读规则总表（含 DS-1..DS-6）"},
    {"path": "README.md", "role": "repo_overview", "call_mode": "read_on_demand",
     "tasks": ["all"], "invoked_via": "SKILL.md 总览入口", "summary": "项目总说明与快速开始"},
    {"path": "ACCEPTANCE.md", "role": "acceptance_matrix", "call_mode": "read_on_demand",
     "tasks": ["all", "audit", "review"], "invoked_via": "评审验收总表（目标->证据路径->判定方法->状态）",
     "summary": "项目验收矩阵与诚实状态声明"},
    {"path": "limitations.md", "role": "honest_boundaries", "call_mode": "read_on_demand",
     "tasks": ["all", "audit", "review"], "invoked_via": "能力边界与受影响验收项清单",
     "summary": "诚实边界说明（M2/DRC/L3b/桌面端限制）"},
    {"path": "CHANGELOG.md", "role": "changelog", "call_mode": "read_on_demand",
     "tasks": ["audit", "review"], "invoked_via": "版本变更日志",
     "summary": "按版本号与提交记录整理的历史变更日志"},
    {"path": "THIRD_PARTY_NOTICES.md", "role": "third_party_notices", "call_mode": "read_on_demand",
     "tasks": ["audit", "review"], "invoked_via": "第三方许可与引用声明",
     "summary": "开源依赖、公开标准与外部工具许可归属声明"},
    {"path": "evidence/*", "role": "empirical_evidence", "call_mode": "read_on_demand",
     "tasks": ["audit", "review", "sim", "gate"], "invoked_via": "evidence/README.md 单一真相源索引",
     "summary": "实跑测试输出、M1/M2 真机证据与布线/仿真/拓扑/闸门原始证据目录"},
    {"path": ".github/workflows/ci.yml", "role": "ci_workflow", "call_mode": "direct_cli",
     "tasks": ["test", "audit"], "invoked_via": "GitHub Actions CI",
     "summary": "Python 3.8/3.10 自动测试、数字一致性守卫与案例复现 CI"},
    {"path": "rules/topology.json", "role": "topology_rules", "call_mode": "indirect_by_module",
     "tasks": ["route", "sim", "gate", "audit"], "invoked_via": "rules.load_topology_rules() / router.py / pcb_route.py / topology.py",
     "summary": "12 类确定性网类拓扑与回流面约束机读表"},
    {"path": "docs/topology-rules.md", "role": "topology_doc", "call_mode": "read_on_demand",
     "tasks": ["route", "sim", "gate", "review"], "invoked_via": "SKILL.md -> 拓扑与设计规则说明",
     "summary": "12 类网类驱动布局布线、P2/P3/P6/P8/P9/P10 回流投影与 T2/T3/R1/R2/D2-D5 说明"},
    {"path": "duxing_pcb/topology.py", "role": "topology_gate", "call_mode": "direct_cli",
     "tasks": ["route", "sim", "gate"], "invoked_via": "duxing-pcb topo-check | gate.py",
     "summary": "P2/P3/P6/P8/P9/P10 2D 回流面投影与回路分离几何闸门"},
    {"path": "duxing_pcb/design_rules.py", "role": "design_rules_gate", "call_mode": "direct_cli",
     "tasks": ["route", "gate", "review"], "invoked_via": "duxing-pcb design-check | gate.py",
     "summary": "T2/T3/R1/R2/D2/D3/D4/D5 剩余 8 条确定性设计规则检查器"},
    {"path": "duxing_pcb/drc_guard.py", "role": "drc_anti_tamper", "call_mode": "direct_cli",
     "tasks": ["build", "gate", "audit"], "invoked_via": "duxing-pcb drc-guard lock|verify|emit-js | pcb_route.py | gate.py",
     "summary": "DRC 规则配置 SHA-256 防篡改与放松拦截护栏"},
    {"path": "duxing_pcb/pcb_route.py", "role": "m2_hybrid_router", "call_mode": "direct_cli",
     "tasks": ["route", "build", "gate"], "invoked_via": "duxing-pcb pcb-route --project-path <eprj3>",
     "summary": "M2 混合布线编排器（12 类关键网先布 + 非关键网 EasyEDA autoRouting + drc-guard + DRC 分类统计）"},
    {"path": "duxing_pcb/recipes.py", "role": "l4_recipes", "call_mode": "direct_cli",
     "tasks": ["build", "route", "schematic"], "invoked_via": "duxing-pcb recipe --step 01..10|all",
     "summary": "10 步 L4 编排 EasyEDA Pro JS 脚本生成器"},
    {"path": "duxing_pcb/js/recipes/*", "role": "l4_recipe_js", "call_mode": "read_on_demand",
     "tasks": ["build", "route", "schematic"], "invoked_via": "lceda-pro invoke --code-file duxing_pcb/js/recipes/step*.js",
     "summary": "已导出的 10 步 L4 EasyEDA Pro 可审计 JS 配方脚本"},
    {"path": "scripts/local_m1_verify.ps1", "role": "local_verify_script", "call_mode": "direct_cli",
     "tasks": ["build", "audit"], "invoked_via": "Windows 本地 PowerShell 一键联调脚本",
     "summary": "本机桌面端离线测试 + lceda-pro 桥接探测 + M1/M2 联调脚本"},
    {"path": "pyproject.toml", "role": "packaging", "call_mode": "direct_cli",
     "tasks": ["all"], "invoked_via": "pip install -e .", "summary": "Python 包定义（动态绑定 duxing_pcb.__version__）"},
    {"path": "requirements.txt", "role": "dependencies", "call_mode": "direct_cli",
     "tasks": ["all", "datasheet"], "invoked_via": "pip install -r requirements.txt", "summary": "推荐依赖"},
    {"path": "LICENSE", "role": "legal", "call_mode": "read_on_demand", "tasks": ["audit"], "invoked_via": "仓库合规说明", "summary": "MIT 开源许可"},
    {"path": ".gitignore", "role": "vcs_config", "call_mode": "indirect_by_module", "tasks": ["audit"], "invoked_via": "git 自动读取", "summary": "排除 .tmp/ 与缓存"},
    {"path": ".gitattributes", "role": "vcs_config", "call_mode": "indirect_by_module", "tasks": ["audit"], "invoked_via": "git 自动读取", "summary": "跨平台统一 LF 行尾"},
    {"path": "0-README-四份怎么配合用.md", "role": "process_ref_index", "call_mode": "read_on_demand",
     "tasks": ["review", "eda"], "invoked_via": "SKILL.md -> 审板流程查阅顺序", "summary": "四份早期参考技能书分工导览"},
    {"path": "1-内置脚本指令SKILL-20261019.md", "role": "process_ref", "call_mode": "read_on_demand",
     "tasks": ["eda", "legacy"], "invoked_via": "历史 KiCad/AD 脚本参考", "summary": "早期版本"},
    {"path": "2-pcbSKILL-20261027.md", "role": "process_ref", "call_mode": "read_on_demand",
     "tasks": ["route", "review"], "invoked_via": "工整布线与回流参考", "summary": "工整布线标准"},
    {"path": "3-pcbSKILL-20261101.md", "role": "process_ref", "call_mode": "read_on_demand",
     "tasks": ["review", "sim", "gate"], "invoked_via": "电源容量与首板验收主查", "summary": "主流程验收标准"},
    {"path": "4-pcb-eda-review-SKILL-20261114.md", "role": "process_ref", "call_mode": "read_on_demand",
     "tasks": ["eda", "review", "route"], "invoked_via": "EasyEDA 实测判据与八步审板", "summary": "EasyEDA 实测判据"},
    {"path": "docs/SKILL_INTEGRATION.md", "role": "integration_doc", "call_mode": "read_on_demand",
     "tasks": ["all", "datasheet", "audit"], "invoked_via": "SKILL.md -> 固定文件名集成架构说明", "summary": "固定命名与变量版本路由集成说明"},
    {"path": "docs/AUDIT-FIXES-v1.1.0.md", "role": "changelog", "call_mode": "read_on_demand",
     "tasks": ["audit", "route", "sim"], "invoked_via": "历史审计记录", "summary": "v1.1.0 交付记录"},
    {"path": "docs/AUDIT-FIXES-v1.0.0.md", "role": "changelog", "call_mode": "read_on_demand",
     "tasks": ["audit"], "invoked_via": "历史审计记录", "summary": "v1.0.0 修复记录"},
    {"path": "docs/rules-ai.md", "role": "rules_doc", "call_mode": "read_on_demand",
     "tasks": ["all", "review", "gate"], "invoked_via": "AI 行为约束", "summary": "AI 执行规范"},
    {"path": "docs/rules-layout.md", "role": "rules_doc", "call_mode": "read_on_demand",
     "tasks": ["layout", "route", "sim", "review"], "invoked_via": "布线与热/SI 判据", "summary": "布线规则表"},
    {"path": "docs/rules-schematic.md", "role": "rules_doc", "call_mode": "read_on_demand",
     "tasks": ["schematic", "review"], "invoked_via": "原理图规则口径", "summary": "原理图规范"},
    {"path": "docs/project-layout.md", "role": "spec_doc", "call_mode": "read_on_demand",
     "tasks": ["plan", "review"], "invoked_via": "工程目录规范", "summary": "每板一目录规范"},
    {"path": "docs/technical-path.md", "role": "arch_doc", "call_mode": "read_on_demand",
     "tasks": ["all", "plan"], "invoked_via": "五层技术路径对齐稿", "summary": "架构对齐"},
    {"path": "docs/HANDOVER.md", "role": "handover_doc", "call_mode": "read_on_demand",
     "tasks": ["eda", "audit", "legacy"], "invoked_via": "交接记录", "summary": "早期交接"},
    {"path": "docs/decisions-pcb-agent.md", "role": "decisions_doc", "call_mode": "read_on_demand",
     "tasks": ["plan", "revision", "bom"], "invoked_via": "决策记录", "summary": "D1-D15"},
    {"path": "docs/requirements.md", "role": "req_doc", "call_mode": "read_on_demand",
     "tasks": ["plan"], "invoked_via": "需求卡", "summary": "需求卡"},
    {"path": "docs/placement.md", "role": "algo_doc", "call_mode": "read_on_demand",
     "tasks": ["layout"], "invoked_via": "布局求解器对比", "summary": "greedy vs anneal"},
    {"path": "docs/status.md", "role": "status_doc", "call_mode": "read_on_demand",
     "tasks": ["audit", "plan"], "invoked_via": "进度与缺口", "summary": "历史进度"},
    {"path": "docs/submission.md", "role": "submission_doc", "call_mode": "read_on_demand",
     "tasks": ["audit", "review"], "invoked_via": "赛事提交说明", "summary": "提交稿"},
    {"path": "duxing_datasheet_pipeline.py", "role": "datasheet_pipeline_canonical_root", "call_mode": "indirect_by_module",
     "tasks": ["datasheet", "curve"], "invoked_via": "datasheet.py 按固定名回退加载（直接替换原文件即可升级）",
     "summary": "外层固定文件名数据手册流水线权威源（版本只写在文件内 __version__）"},
    {"path": "batch*_verified/*", "role": "empirical_evidence", "call_mode": "read_on_demand",
     "tasks": ["datasheet", "curve", "audit"], "invoked_via": "真实 PDF 实跑验证基线目录", "summary": "批量真实 PDF 曲线实跑报告、CSV 与验真图"},
    {"path": "*_real_run_log.md", "role": "empirical_evidence", "call_mode": "read_on_demand",
     "tasks": ["datasheet", "curve", "audit"], "invoked_via": "实跑基线日志", "summary": "真实 PDF 实跑日志"},
    {"path": "archive/*", "role": "archive_snapshot", "call_mode": "archive_snapshot",
     "tasks": ["legacy", "audit"], "invoked_via": "历史归档目录", "summary": "所有历史带版本号脚本与旧副本统一归档处"},
    {"path": "duxing_datasheet_pipeline_v*.py", "role": "archive_snapshot", "call_mode": "archive_snapshot",
     "tasks": ["legacy", "audit"], "invoked_via": "历史带版本号流水线快照", "summary": "历史版本快照（默认被活跃路由排除）"},
    {"path": "DuXing-PCB-v1.1.0-full.zip", "role": "archive_bundle", "call_mode": "archive_snapshot",
     "tasks": ["legacy", "audit"], "invoked_via": "离线全量快照", "summary": "历史离线全量包"},
    {"path": "DuXing-PCB-v1.1.0-light.zip", "role": "archive_bundle", "call_mode": "archive_snapshot",
     "tasks": ["legacy", "audit"], "invoked_via": "离线轻量快照", "summary": "历史离线轻量包"},
    {"path": ".tmp/freerouting.jar", "role": "external_router_bin", "call_mode": "indirect_by_module",
     "tasks": ["route"], "invoked_via": "freerouting.py (JDK 21+)", "summary": "Freerouting v2.0.1"},
    {"path": "tests/test_*.py", "role": "unit_and_adversarial_tests", "call_mode": "direct_cli",
     "tasks": ["test", "audit"], "invoked_via": "python -m unittest discover -s tests -v", "summary": "全量测试"},
    {"path": "cases/case1-end2end/*", "role": "reference_case", "call_mode": "test_fixture",
     "tasks": ["plan", "datasheet", "schematic", "layout", "route", "sim", "gate", "test"],
     "invoked_via": "duxing-pcb gate|sim-export cases/case1-end2end", "summary": "2 层参考案例"},
    {"path": "cases/case2-revision/*", "role": "reference_case", "call_mode": "test_fixture",
     "tasks": ["revision", "test"], "invoked_via": "duxing-pcb rev-check", "summary": "M5 改版案例"},
    {"path": "cases/case3-conflict/*", "role": "reference_case", "call_mode": "test_fixture",
     "tasks": ["plan", "test"], "invoked_via": "duxing-pcb brief", "summary": "超尺寸反例"},
    {"path": "cases/case4-4layer-hs/*", "role": "reference_case", "call_mode": "test_fixture",
     "tasks": ["route", "sim", "gate", "test"], "invoked_via": "duxing-pcb sim-export|gate cases/case4-4layer-hs", "summary": "4 层高速高流案例"},
    {"path": "cases/DUXING-TEST/*", "role": "legacy_negative_case", "call_mode": "test_fixture",
     "tasks": ["gate", "audit", "test"], "invoked_via": "duxing-pcb gate cases/DUXING-TEST", "summary": "旧假网表反例"},
    {"path": "cases/555呼吸灯板/*", "role": "legacy_case", "call_mode": "archive_snapshot",
     "tasks": ["legacy", "audit"], "invoked_via": "历史演示", "summary": "555 演示"},
    {"path": "cases/demo/*", "role": "demo_fixture", "call_mode": "test_fixture",
     "tasks": ["plan", "test"], "invoked_via": "README 示例", "summary": "最小演示"},
    {"path": ".duxing-projects.json", "role": "runtime_state", "call_mode": "indirect_by_module",
     "tasks": ["build"], "invoked_via": "duxing_pcb/builder.py -> _save_registry", "summary": "探针工程登记表（uuid/name）"},
    {"path": "docs/easyeda-api-4.1.123.zip", "role": "reference_archive", "call_mode": "read_on_demand",
     "tasks": ["eda"], "invoked_via": "docs/easyeda-cli/README.md", "summary": "EasyEDA 官方 API 全量导出（728 类型 + 199 format，2 MB）"},
    {"path": "docs/easyeda-cli/cli-for-ai.md", "role": "reference_doc", "call_mode": "read_on_demand",
     "tasks": ["eda"], "invoked_via": "docs/easyeda-cli/README.md", "summary": "官方：写给 AI 的 CLI 用法（三级帮助发现）"},
    {"path": "docs/easyeda-cli/easyeda-cli.md", "role": "reference_doc", "call_mode": "read_on_demand",
     "tasks": ["eda"], "invoked_via": "docs/easyeda-cli/README.md", "summary": "官方：CLI 概念（session/bridge/invoke）"},
    {"path": "docs/easyeda-cli/easyeda-format.md", "role": "reference_doc", "call_mode": "read_on_demand",
     "tasks": ["eda"], "invoked_via": "docs/easyeda-cli/README.md", "summary": "官方：.eprj3 设计文件格式"},
    {"path": "docs/easyeda-cli/README.md", "role": "reference_doc", "call_mode": "read_on_demand",
     "tasks": ["eda"], "invoked_via": "docs/HANDOVER.md §5 中的一条链接", "summary": "CLI 速查（命令、坑、怎么看 doc api）"},
    {"path": "scripts/migrate_versionless_names.py", "role": "migration_script", "call_mode": "direct_cli",
     "tasks": ["maintenance"], "invoked_via": "python scripts/migrate_versionless_names.py", "summary": "把无版本号的流水线文件迁移为带版本名"},
]

TASK_KEYWORDS = {
    "datasheet": "数据手册解析流水线（动态版本路由）",
    "curve": "特性曲线 2 阶段数字化（含无框网格、科学计数对数刻度与色标图例）",
    "schematic": "原理图绘制规则与 Source 建图",
    "layout": "PCB 布局",
    "route": "PCB 布线（主力 PathFinder-45）",
    "sim": "仿真与大模型评审包",
    "eda": "嘉立创 EDA Pro CLI",
    "bom": "BOM 校验",
    "gate": "统一闸门与三分审查",
    "revision": "M5 增量改版",
    "review": "评审口径",
    "plan": "物理契约与目标卡",
    "test": "正反例自动化测试",
    "audit": "目录与覆盖审计",
    "legacy": "历史归档快照",
}

IGNORE_DIRS = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", ".crawl_cache"}
IGNORE_SUFFIXES = {".pyc", ".pyo", ".DS_Store"}


def _matches(rel: str, pattern: str) -> bool:
    if pattern == rel:
        return True
    if "*" in pattern:
        if pattern.endswith("/*") and rel.startswith(pattern[:-1]):
            return True
        return fnmatch.fnmatch(rel, pattern)
    return False


def audit_coverage(root: str | Path) -> dict[str, Any]:
    base = Path(root)
    files: list[str] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        parts = rel.split("/")
        if any(pt in IGNORE_DIRS for pt in parts[:-1]) or p.name in IGNORE_SUFFIXES or p.suffix in IGNORE_SUFFIXES:
            continue
        files.append(rel)

    unmapped: list[str] = []
    by_mode: dict[str, int] = {}
    for rel in files:
        hit = next((e for e in ASSET_REGISTRY if _matches(rel, e["path"])), None)
        if hit is None:
            unmapped.append(rel)
        else:
            mode = hit["call_mode"]
            by_mode[mode] = by_mode.get(mode, 0) + 1

    skill_md = base / "skills" / "duxing-pcb" / "SKILL.md"
    asset_map_md = base / "skills" / "duxing-pcb" / "ASSET_MAP.md"
    combined_doc = ""
    if skill_md.is_file():
        combined_doc += skill_md.read_text(encoding="utf-8")
    if asset_map_md.is_file():
        combined_doc += "\n" + asset_map_md.read_text(encoding="utf-8")

    missing_in_skill_docs = [
        e["path"] for e in ASSET_REGISTRY
        if e["path"] not in combined_doc and e["path"].rstrip("/*") not in combined_doc
    ]

    return {
        "root": str(base),
        "total_files_scanned": len(files),
        "registry_entries": len(ASSET_REGISTRY),
        "coverage_by_mode": by_mode,
        "unmapped_files": unmapped,
        "registry_missing_in_skill_docs": missing_in_skill_docs,
        "passed": len(unmapped) == 0 and len(missing_in_skill_docs) == 0,
    }


def resolve_for_task(task: str) -> dict[str, Any]:
    t = task.strip().lower()
    items = [
        {"path": e["path"], "role": e["role"], "call_mode": e["call_mode"],
         "invoked_via": e["invoked_via"], "summary": e["summary"]}
        for e in ASSET_REGISTRY
        if (e["call_mode"] != "archive_snapshot" or t in ("legacy", "audit"))
        and ("all" in e["tasks"] or t in e["tasks"])
    ]
    return {"task": t, "description": TASK_KEYWORDS.get(t, "custom"), "count": len(items), "assets": items}


def render_asset_map_md() -> str:
    L = [
        "# DuXing-PCB 全目录资产调用地图（ASSET_MAP）",
        "",
        "> 本文件由 `duxing_pcb/skill_index.py` 自动生成，与 `ASSET_REGISTRY` 严格同源。",
        "> 命名原则：核心代码与文档文件名均不带版本号；运行时从模块内 `__version__` 动态读取版本。",
        "",
        "| 路径 / 通配模式 | 调用方式 | 适用任务 | 怎么调 / 何时读 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for e in ASSET_REGISTRY:
        L.append(f"| `{e['path']}` | `{e['call_mode']}` | {', '.join(e['tasks'])} | {e['invoked_via']} | {e['summary']} |")
    return "\n".join(L) + "\n"
