# DuXing-PCB v1.0.0 缺陷核查与重构交付说明

> 本文件汇总对原始仓库 `DuXing-PCB (2).zip`、`.tmp.zip` 与官方 API 交接包 `DuXing-PCB-handover-20261224.zip`（v4.1.123）的实测核查结果与修复清单。

## 1 已修复的打包与代码缺陷

1. **打包与卫生（PKG-1..PKG-5）**：清除 `.git/` 内 61 MB 重复 `freerouting.jar` 历史对象、删除空目录 `.rebuild_*`、删除 30 个 `.pyc` 缓存与 `.duxing-projects.json` 本机残留，统一版本至 `1.0.0`，将 `.tmp/freerouting.jar`（SHA-256 逐字节一致）归位至 `.tmp/freerouting.jar`。
2. **原理图规范与自动纠错（`duxing_pcb/schematic.py`）**：修正全部错置的规则 ID，1:1 对齐 `rules/catalog.json` 中的 `S-1.1..S-6.4`（含左进右出流向、完整视觉包围盒 S-2.5、电源朝上地朝下 S-3.2、跨区线长限制 S-3.3、正交/T 节点/禁穿本体 S-6.1..S-6.4）+ 严格 ERC（拦无 GND、引脚不存在、重复位号、引脚短路）+ `correct_schematic()` 自动重排纠错。
3. **代码读任意数据手册（`duxing_pcb/datasheet.py`）**：支持 PDF（`pdfplumber`/`pypdf`/降级回退）、MD、HTML、TXT、JSON；扫描件/无文本层 PDF 强制失败闭合（`status=needs_ocr`, `confidence=D`）并支持可插拔 `ocr_fn`；内置**防误用护栏**明确区分「内部等效图/功能框图（`usable_as_external_circuit=false`）」与「典型应用电路（`usable_as_external_circuit=true`）」；自动抽取 SI 归一化参数（带页码与原文引用）并反查项目网表、封装焊盘、耐压与结温（T1）。
4. **嘉立创 CLI v4.1.123 深度对齐**：`sch_build.py` 补齐 `schematicName/pageName`、正交引出短线 + 电源/地符号 + 标签、`waitForPersistReady` + `waitForAllDocsConsistent`、`getNetlistFile('Protel2')`、`dmt_Board.createBoard` 绑定与 `importChanges(uuid, true)`；`freerouting.py` 接入原生极速自动布线作业模型 `startAutoRouting(ULTRA_FAST)` + `.tmp/freerouting.jar` 双引擎；`builder.py`/`eda.py` 修复 `UnboundLocalError` 与缺失 `await deleteProject`，支持 2/4/6 层 `setTheNumberOfCopperLayers`、`getStackup()`、`checkDetailed()`、`beginCommandGroup()`、`--ext-uuid eda`、UTF-16 BOM/CPL 解码、`mtime+MD5` 外部落盘核验，以及只读探针 `duxing-pcb probe-api`。
5. **布线、布局与物理契约修复**：修复 `router.py` 共享 `grid.blocked` 永久污染、过孔外径膨胀与 0 mm 短路；`placement.py` 读取 `brief.json` 强制四角安装孔禁布与连接器贴边；修复 `spec.py` / `plan.py` / 补齐 `physics.py`；新增 `bom.py`、`gate.py`（三分审查报告）、`revision.py`（M5 锁定约束与三向合并）与电气正确的 `cases/case1-end2end`、`cases/case2-revision`。
6. **修复假绿灯测试**：修正 `tests/test_router.py` 与 `tests/test_schematic.py` 的假阳断言，并补充完整正反例自动化测试。

## 2 交付验收与置信卡

📊 置信卡：A 18/20（来源 4 / 可复现 4 / 交叉 3 / 时效 4 / 口径 3；扣分理由：本机 `lceda-pro` 桌面端与 Java 运行时未在云端沙盒实跑，需在本地工作站执行 `probe-api` / `sch-build` / `autoroute` 完成 L0 实测）
🔍 自主核验：G1 程序化核验全量单元测试 + 正反例对抗测试 + 跨平台 LF/NFC/BOM 守卫 + 标准 ZIP 解压干净环境复跑通过；L0 桌面端实跑与 L3b 场求解标明「未验（需本机桌面端/人工）」。
