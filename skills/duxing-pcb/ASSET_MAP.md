# DuXing-PCB 全目录资产调用地图（ASSET_MAP）

> 本文件由 `duxing_pcb/skill_index.py` 自动生成，与 `ASSET_REGISTRY` 严格同源。
> 命名原则：核心代码与文档文件名均不带版本号；运行时从模块内 `__version__` 动态读取版本。

| 路径 / 通配模式 | 调用方式 | 适用任务 | 怎么调 / 何时读 | 说明 |
|---|---|---|---|---|
| `skills/duxing-pcb/SKILL.md` | `read_on_demand` | all | AI Skill Loader / DuXing-PCB 唯一入口 | 笃行·PCB 主控编排 Skill（整合 PDCA + 数据手册流水线 + 原理图 + PathFinder-45 + 仿真包 + JLCEDA CLI） |
| `skills/duxing-pcb/ASSET_MAP.md` | `read_on_demand` | all, audit | SKILL.md -> ASSET_MAP.md / skill_index.render_asset_map_md() | 全目录资产调用地图，保证文件夹内每个文件都有明确调用入口 |
| `duxing_pcb/__init__.py` | `direct_import` | all | import duxing_pcb | 包初始化与主包唯一版本变量 __version__ |
| `duxing_pcb/__main__.py` | `direct_cli` | all | python -m duxing_pcb | 模块命令行启动入口 |
| `duxing_pcb/_io.py` | `indirect_by_module` | all, spec, datasheet, sim, gate | spec/plan/builder/datasheet/gate/sim_pack/cli | 原子写入 UTF-8（无 BOM）+ LF 行尾工具 |
| `duxing_pcb/cli.py` | `direct_cli` | all, datasheet, schematic, layout, route, sim, eda, bom, revision, audit | duxing-pcb <subcommand> | 全功能 CLI 调度器（动态读取模块版本；含 ds-handoff/ds-analyze/ds-validate/skill-audit/sim-export） |
| `duxing_pcb/spec.py` | `direct_cli` | plan, revision | duxing-pcb brief / revision.py / placement.py | 物理契约校验（板框/层数/孔/板形/板厚/接口朝向）与拒绝修法 |
| `duxing_pcb/plan.py` | `direct_cli` | plan, revision | duxing-pcb plan / sdd.py / report.py | 目标卡（C1..Cn 锁定约束 + A1..An 验收闸门） |
| `duxing_pcb/sdd.py` | `direct_cli` | plan | duxing-pcb spec <project> | 生成 规格/ 三件套，默认不覆盖人工改动 |
| `duxing_pcb/package.py` | `direct_cli` | plan, audit | duxing-pcb new <name> / report.py | 创建并统计六大标准工程子目录（规格/数据手册/封装和模型/工程解读/仿真结果/嘉立创工程） |
| `duxing_pcb/bom.py` | `direct_cli` | bom, gate | duxing-pcb bom-check / gate.py | BOM 与网表同步、非占位链接校验、DNP 隔离与预算闸门（A5/A6） |
| `duxing_pcb/duxing_datasheet_pipeline.py` | `direct_cli` | datasheet, curve, sim, schematic | duxing-datasheet | duxing-pcb ds-handoff / ds-analyze / ds-validate | datasheet.py | 固定文件名数据手册解析流水线（版本由文件内 __version__ 动态决定，更新时直接替换本文件） |
| `duxing_pcb/datasheet.py` | `direct_cli` | datasheet, curve, gate, sim | duxing-pcb datasheet | ds-handoff | ds-analyze | ds-validate | gate.py | sim_pack.py | 统一数据手册门面：按固定变量路由加载 duxing_datasheet_pipeline.py 并动态读取 __version__ |
| `duxing_pcb/rules.py` | `direct_import` | schematic, layout, audit | schematic.py / tests/test_rules.py | 加载校验 rules/catalog.json、tier 分级、S-4.1 网络命名与 S-4.2 位号检查 |
| `duxing_pcb/schematic.py` | `direct_cli` | schematic, gate | duxing-pcb sch / sch-correct / gate.py | 原理图左进右出分区、S-1.1..S-6.4 完整检查 + 严格 ERC + 自动纠错 |
| `duxing_pcb/sch_build.py` | `direct_cli` | schematic, eda, datasheet | duxing-pcb sch-build [--from-plan <jlceda_plan.json>] | M1 原理图源层建图与推 PCB（直接消费数据手册流水线复刻计划） |
| `duxing_pcb/footprint.py` | `direct_import` | layout, route, schematic, datasheet, sim, gate | placement.py / router.py / schematic.py / datasheet.py / sim_pack.py / gate.py | 精确封装模型 |
| `duxing_pcb/footprint_export.py` | `direct_cli` | eda, layout | duxing-pcb footprint-export | 调用 lib_Footprint.getGeometry 零近似导出精确封装 JSON |
| `duxing_pcb/placement.py` | `direct_cli` | layout, gate | duxing-pcb place / gate.py | greedy/anneal 双求解器 |
| `duxing_pcb/router.py` | `direct_cli` | route, sim | duxing-pcb route / sim_pack.py / builder.py | 自研主力拓扑感知分层 45° PathFinder 拆线重布引擎 |
| `duxing_pcb/freerouting.py` | `direct_cli` | route, eda | duxing-pcb autoroute --engine ultra-fast|freerouting | 可选布线桥：JLCEDA ULTRA_FAST + .tmp/freerouting.jar |
| `duxing_pcb/physics.py` | `direct_import` | sim, datasheet, layout, report | report.py / sim_pack.py / datasheet.py | 闭式物理公式库 |
| `duxing_pcb/sim_pack.py` | `direct_cli` | sim, datasheet, review | duxing-pcb sim-export <project> | 零幻觉仿真包导出器 |
| `duxing_pcb/builder.py` | `direct_cli` | eda, route | duxing-pcb build / duxing-pcb probe-api | 2/4/6 层 PCB 写入与只读探针 probe-api |
| `duxing_pcb/eda.py` | `direct_import` | eda, schematic, layout, route | builder.py / sch_build.py / footprint_export.py / cli.py | lceda-pro 无头会话驱动 |
| `duxing_pcb/check.py` | `direct_cli` | eda, audit | duxing-pcb check doctor|sessions | CLI 桥接连接状态与只读会话检查 |
| `duxing_pcb/report.py` | `direct_cli` | review, bom | duxing-pcb explain <project> / gate.py | 生成 工程解读/解读.md 与 计算明细.csv |
| `duxing_pcb/gate.py` | `direct_cli` | gate, review, datasheet | duxing-pcb gate <project> | 统一闸门与三分审查报告 |
| `duxing_pcb/revision.py` | `direct_cli` | revision | duxing-pcb rev-check | M5 增量改版锁定约束核对与三向合并 |
| `duxing_pcb/skill_index.py` | `direct_cli` | all, audit | duxing-pcb skill-audit [--route <task>] | 全目录资产登记表、孤儿文件检测器与任务->文件动态路由器 |
| `duxing_pcb/js/probe.js` | `read_on_demand` | eda, audit | lceda-pro invoke --session <id> --code-file duxing_pcb/js/probe.js | 只读编辑器 API 探测脚本 |
| `rules/catalog.json` | `indirect_by_module` | all, schematic, layout, datasheet, audit | rules.load_catalog() | 57 条机读规则总表（含 DS-1..DS-6） |
| `README.md` | `read_on_demand` | all | SKILL.md 总览入口 | 项目总说明与快速开始 |
| `ACCEPTANCE.md` | `read_on_demand` | all, audit, review | 评审验收总表（目标->证据路径->判定方法->状态） | 项目验收矩阵与诚实状态声明 |
| `limitations.md` | `read_on_demand` | all, audit, review | 能力边界与受影响验收项清单 | 诚实边界说明（M2/DRC/L3b/桌面端限制） |
| `CHANGELOG.md` | `read_on_demand` | audit, review | 版本变更日志 | 按版本号与提交记录整理的历史变更日志 |
| `THIRD_PARTY_NOTICES.md` | `read_on_demand` | audit, review | 第三方许可与引用声明 | 开源依赖、公开标准与外部工具许可归属声明 |
| `evidence/*` | `read_on_demand` | audit, review, sim, gate | evidence/README.md 单一真相源索引 | 实跑测试输出、M1/M2 真机证据与布线/仿真/拓扑/闸门原始证据目录 |
| `.github/workflows/ci.yml` | `direct_cli` | test, audit | GitHub Actions CI | Python 3.8/3.10 自动测试、数字一致性守卫与案例复现 CI |
| `rules/topology.json` | `indirect_by_module` | route, sim, gate, audit | rules.load_topology_rules() / router.py / pcb_route.py / topology.py | 12 类确定性网类拓扑与回流面约束机读表 |
| `docs/topology-rules.md` | `read_on_demand` | route, sim, gate, review | SKILL.md -> 拓扑与设计规则说明 | 12 类网类驱动布局布线、P2/P3/P6/P8/P9/P10 回流投影与 T2/T3/R1/R2/D2-D5 说明 |
| `duxing_pcb/topology.py` | `direct_cli` | route, sim, gate | duxing-pcb topo-check | gate.py | P2/P3/P6/P8/P9/P10 2D 回流面投影与回路分离几何闸门 |
| `duxing_pcb/design_rules.py` | `direct_cli` | route, gate, review | duxing-pcb design-check | gate.py | T2/T3/R1/R2/D2/D3/D4/D5 剩余 8 条确定性设计规则检查器 |
| `duxing_pcb/drc_guard.py` | `direct_cli` | build, gate, audit | duxing-pcb drc-guard lock|verify|emit-js | pcb_route.py | gate.py | DRC 规则配置 SHA-256 防篡改与放松拦截护栏 |
| `duxing_pcb/pcb_route.py` | `direct_cli` | route, build, gate | duxing-pcb pcb-route --project-path <eprj3> | M2 混合布线编排器（12 类关键网先布 + 非关键网 EasyEDA autoRouting + drc-guard + DRC 分类统计） |
| `duxing_pcb/recipes.py` | `direct_cli` | build, route, schematic | duxing-pcb recipe --step 01..10|all | 10 步 L4 编排 EasyEDA Pro JS 脚本生成器 |
| `duxing_pcb/js/recipes/*` | `read_on_demand` | build, route, schematic | lceda-pro invoke --code-file duxing_pcb/js/recipes/step*.js | 已导出的 10 步 L4 EasyEDA Pro 可审计 JS 配方脚本 |
| `scripts/local_m1_verify.ps1` | `direct_cli` | build, audit | Windows 本地 PowerShell 一键联调脚本 | 本机桌面端离线测试 + lceda-pro 桥接探测 + M1/M2 联调脚本 |
| `pyproject.toml` | `direct_cli` | all | pip install -e . | Python 包定义（动态绑定 duxing_pcb.__version__） |
| `requirements.txt` | `direct_cli` | all, datasheet | pip install -r requirements.txt | 推荐依赖 |
| `LICENSE` | `read_on_demand` | audit | 仓库合规说明 | MIT 开源许可 |
| `.gitignore` | `indirect_by_module` | audit | git 自动读取 | 排除 .tmp/ 与缓存 |
| `.gitattributes` | `indirect_by_module` | audit | git 自动读取 | 跨平台统一 LF 行尾 |
| `0-README-四份怎么配合用.md` | `read_on_demand` | review, eda | SKILL.md -> 审板流程查阅顺序 | 四份早期参考技能书分工导览 |
| `1-内置脚本指令SKILL-20261019.md` | `read_on_demand` | eda, legacy | 历史 KiCad/AD 脚本参考 | 早期版本 |
| `2-pcbSKILL-20261027.md` | `read_on_demand` | route, review | 工整布线与回流参考 | 工整布线标准 |
| `3-pcbSKILL-20261101.md` | `read_on_demand` | review, sim, gate | 电源容量与首板验收主查 | 主流程验收标准 |
| `4-pcb-eda-review-SKILL-20261114.md` | `read_on_demand` | eda, review, route | EasyEDA 实测判据与八步审板 | EasyEDA 实测判据 |
| `docs/SKILL_INTEGRATION.md` | `read_on_demand` | all, datasheet, audit | SKILL.md -> 固定文件名集成架构说明 | 固定命名与变量版本路由集成说明 |
| `docs/AUDIT-FIXES-v1.1.0.md` | `read_on_demand` | audit, route, sim | 历史审计记录 | v1.1.0 交付记录 |
| `docs/AUDIT-FIXES-v1.0.0.md` | `read_on_demand` | audit | 历史审计记录 | v1.0.0 修复记录 |
| `docs/rules-ai.md` | `read_on_demand` | all, review, gate | AI 行为约束 | AI 执行规范 |
| `docs/rules-layout.md` | `read_on_demand` | layout, route, sim, review | 布线与热/SI 判据 | 布线规则表 |
| `docs/rules-schematic.md` | `read_on_demand` | schematic, review | 原理图规则口径 | 原理图规范 |
| `docs/project-layout.md` | `read_on_demand` | plan, review | 工程目录规范 | 每板一目录规范 |
| `docs/technical-path.md` | `read_on_demand` | all, plan | 五层技术路径对齐稿 | 架构对齐 |
| `docs/HANDOVER.md` | `read_on_demand` | eda, audit, legacy | 交接记录 | 早期交接 |
| `docs/decisions-pcb-agent.md` | `read_on_demand` | plan, revision, bom | 决策记录 | D1-D15 |
| `docs/requirements.md` | `read_on_demand` | plan | 需求卡 | 需求卡 |
| `docs/placement.md` | `read_on_demand` | layout | 布局求解器对比 | greedy vs anneal |
| `docs/status.md` | `read_on_demand` | audit, plan | 进度与缺口 | 历史进度 |
| `docs/submission.md` | `read_on_demand` | audit, review | 赛事提交说明 | 提交稿 |
| `duxing_datasheet_pipeline.py` | `indirect_by_module` | datasheet, curve | datasheet.py 按固定名回退加载（直接替换原文件即可升级） | 外层固定文件名数据手册流水线权威源（版本只写在文件内 __version__） |
| `batch*_verified/*` | `read_on_demand` | datasheet, curve, audit | 真实 PDF 实跑验证基线目录 | 批量真实 PDF 曲线实跑报告、CSV 与验真图 |
| `*_real_run_log.md` | `read_on_demand` | datasheet, curve, audit | 实跑基线日志 | 真实 PDF 实跑日志 |
| `archive/*` | `archive_snapshot` | legacy, audit | 历史归档目录 | 所有历史带版本号脚本与旧副本统一归档处 |
| `duxing_datasheet_pipeline_v*.py` | `archive_snapshot` | legacy, audit | 历史带版本号流水线快照 | 历史版本快照（默认被活跃路由排除） |
| `DuXing-PCB-v1.1.0-full.zip` | `archive_snapshot` | legacy, audit | 离线全量快照 | 历史离线全量包 |
| `DuXing-PCB-v1.1.0-light.zip` | `archive_snapshot` | legacy, audit | 离线轻量快照 | 历史离线轻量包 |
| `.tmp/freerouting.jar` | `indirect_by_module` | route | freerouting.py (JDK 21+) | Freerouting v2.0.1 |
| `tests/test_*.py` | `direct_cli` | test, audit | python -m unittest discover -s tests -v | 全量测试 |
| `cases/case1-end2end/*` | `test_fixture` | plan, datasheet, schematic, layout, route, sim, gate, test | duxing-pcb gate|sim-export cases/case1-end2end | 2 层参考案例 |
| `cases/case2-revision/*` | `test_fixture` | revision, test | duxing-pcb rev-check | M5 改版案例 |
| `cases/case3-conflict/*` | `test_fixture` | plan, test | duxing-pcb brief | 超尺寸反例 |
| `cases/case4-4layer-hs/*` | `test_fixture` | route, sim, gate, test | duxing-pcb sim-export|gate cases/case4-4layer-hs | 4 层高速高流案例 |
| `cases/DUXING-TEST/*` | `test_fixture` | gate, audit, test | duxing-pcb gate cases/DUXING-TEST | 旧假网表反例 |
| `cases/555呼吸灯板/*` | `archive_snapshot` | legacy, audit | 历史演示 | 555 演示 |
| `cases/demo/*` | `test_fixture` | plan, test | README 示例 | 最小演示 |
| `.duxing-projects.json` | `indirect_by_module` | build | duxing_pcb/builder.py -> _save_registry | 探针工程登记表（uuid/name） |
| `docs/easyeda-api-4.1.123.zip` | `read_on_demand` | eda | docs/easyeda-cli/README.md | EasyEDA 官方 API 全量导出（728 类型 + 199 format，2 MB） |
| `docs/easyeda-cli/cli-for-ai.md` | `read_on_demand` | eda | docs/easyeda-cli/README.md | 官方：写给 AI 的 CLI 用法（三级帮助发现） |
| `docs/easyeda-cli/easyeda-cli.md` | `read_on_demand` | eda | docs/easyeda-cli/README.md | 官方：CLI 概念（session/bridge/invoke） |
| `docs/easyeda-cli/easyeda-format.md` | `read_on_demand` | eda | docs/easyeda-cli/README.md | 官方：.eprj3 设计文件格式 |
| `docs/easyeda-cli/README.md` | `read_on_demand` | eda | docs/HANDOVER.md §5 中的一条链接 | CLI 速查（命令、坑、怎么看 doc api） |
| `scripts/migrate_versionless_names.py` | `direct_cli` | maintenance | python scripts/migrate_versionless_names.py | 把无版本号的流水线文件迁移为带版本名 |
