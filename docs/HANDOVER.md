# 交接文档（DuXing-PCB → Gemini）

> 写于 2026-12-10。交接对象：接手本项目的 AI 代理。
> 只写**事实与踩过的坑**，不写愿景。路径用正斜杠表示，Windows 下等价。

---

## 0 一句话现状

**流水线前半段能跑（需求→契约→目标卡→规格→封装导出→布局→写进 EDA→原生 DRC），后半段断在「原理图网表闭环」：符号能放进原理图、引脚坐标能读、网络标号能写，但网表读回来是空字符串，因此 PCB 焊盘没有网络、DRC 必然不过。**

---

## 1 三个地方（所有文件都在这三处）

### 1.1 代码仓库
```
E:/Documents/deepseek-harness/default-workspace/DuXing-PCB
```

- Git：`main`，HEAD `fadc54b`，与 origin 同步
- 远端：`https://github.com/ZDYzhao/DuXing-PCB.git`（**私有**，可见性由用户自己管）
- **71 个测试全过**（Python 3.8.6）

### 1.2 EDA 工程与数据库（嘉立创 EDA Pro）
```
E:/Documents/LCEDA-Pro/projects              ← 每个工程一个目录（用户 29 个 + 探针工程）
E:/Documents/LCEDA-Pro/database/web.db       ← 客户端主库（55 MB）
   备份：web.db.bak-20261205-161005
E:/Documents/LCEDA-Pro/projects-recovery     ← 客户端自带恢复副本
```

**注意**：本机工程目录在 **E 盘**，不是 `C:/Users/.../Documents`。

### 1.3 外部资产（未入库）
```
E:/Documents/deepseek-harness/default-workspace/DuXing-PCB/.tmp/freerouting.jar   ← 63.3 MB, v2.0.1, MIT
C:/Program Files/python/python.exe                                              ← Python 3.8.6
C:/Program Files/Microsoft/jdk-21.0.12.101-hotspot/bin/java.exe                  ← Java 21
lceda-pro                                                                        ← EDA 命令行（在 PATH 中）
```

`.tmp/` 没入库，接手方需重新下载 Freerouting 或向用户索取。

---

## 2 目录地图

```
DuXing-PCB/
├── duxing_pcb/                 库代码（19 个模块）
├── tests/                      12 个测试文件，71 个用例
├── rules/catalog.json          51 条规则机读目录（layout 29 + schematic 22）
├── docs/
│   ├── technical-path.md       ★ 技术路径五层对齐（先读这个）
│   ├── status.md               能力清单 + 缺口（按阻塞排序）
│   ├── requirements.md         需求卡
│   ├── decisions-pcb-agent.md  D1–D15 决策记录
│   ├── project-layout.md       工程目录规范
│   ├── rules-layout.md         布线判据（P/D/T/R）
│   ├── rules-schematic.md      原理图判据（S-1..S-6）
│   ├── rules-ai.md             ★ AI 执行规范（元规则/HARD/DEFAULT/NEVER/ASK/输出格式）
│   └── placement.md            两套布局求解器对比
├── skills/duxing-pcb/SKILL.md  技能入口（PDCA 编排 v0.2.0）
├── cases/DUXING-TEST/          ★ 全流程实测工程（含 测试报告.md）
├── cases/555呼吸灯板/          早期演示工程
├── cases/case1-end2end/        占位（未实现）
├── cases/case2-revision/       占位（未实现）
├── cases/case3-conflict/       拒绝路径测试（已实现）
└── .tmp/freerouting.jar        未入库
```

---

## 3 代码模块速查

| 模块 | 行数 | 作用 | 状态 |
|---|---|---|---|
| `spec.py` | 104 | 物理契约校验 + 拒绝路径带修法 | ✅ 4 测试 |
| `plan.py` | 68 | 目标卡：锁定约束 C1..Cn + 验收闸门 A1..An | ✅ 4 测试 |
| `sdd.py` | 122 | 规格三件套，不覆盖人工改动 | ✅ 5 测试 |
| `package.py` | 60 | 工程目录结构 | ✅ 3 测试 |
| `report.py` | 164 | 工程解读 + 计算明细（成本/DNP/逐条走线） | ✅ 5 测试 |
| `physics.py` | 75 | IPC-2221 载流/温升/IR/结温 | ✅ 9 测试 |
| `rules.py` | 73 | 规则目录校验 + tier 分级 | ✅ 8 测试 |
| `footprint.py` | 104 | 封装模型：bbox/本体/焊盘 | ✅ 3 测试 |
| `footprint_export.py` | 57 | 从 EDA 库精确导出封装 | ✅ 实测 4/4 |
| `schematic.py` | 82 | 原理图分区布局 + 可读性闸门 | ✅ 5 测试 |
| `placement.py` | 185 | 布局两求解器（greedy/anneal） | ✅ 8 测试 |
| `router.py` | 197 | 自研迷宫布线（**已降级为兜底**） | ✅ 8 测试 |
| `builder.py` | 117 | 建工程/建 PCB/写线/DRC/保存 | ⚠️ 无自动化测试 |
| `eda.py` | 106 | CLI 驱动（会话/invoke/工程路径） | ⚠️ 实测通 |
| `sch_build.py` | 51 | **原理图生成（半成品，见 §6）** | ❌ 未完成 |
| `check.py` | 51 | 连接与会话自检 | ✅ |
| `cli.py` | 272 | 命令行入口 | ✅ |

**CLI 子命令**：`brief / plan / spec / new / explain / place / route / sch / footprint-export / build / check / cleanup`

---

## 4 怎么跑

```powershell
cd E:/Documents/deepseek-harness/default-workspace/DuXing-PCB
$env:PYTHONIOENCODING='utf-8'
$env:PYTHONPATH='E:/Documents/deepseek-harness/default-workspace/DuXing-PCB'
$py = 'C:/Program Files/python/python.exe'

& $py -m unittest discover -s tests          # 71 测试

& $py -m duxing_pcb brief --answers-file "cases/DUXING-TEST/answers.json" --out "cases/DUXING-TEST/brief.json"
& $py -m duxing_pcb plan --requirement "..." --brief "cases/DUXING-TEST/brief.json" --budget 30 --out "cases/DUXING-TEST/plan.json"
& $py -m duxing_pcb spec "cases/DUXING-TEST"
& $py -m duxing_pcb footprint-export --project "cases/DUXING-TEST"
& $py -m duxing_pcb sch   --netlist "cases/DUXING-TEST/netlist.json" --out "cases/DUXING-TEST/sch-layout.json"
& $py -m duxing_pcb place --netlist "cases/DUXING-TEST/netlist.json" --project "cases/DUXING-TEST" --out "cases/DUXING-TEST/placement.json"
& $py -m duxing_pcb route --netlist ... --placement ... --project ... --grid 0.5 --out routes.json
& $py -m duxing_pcb build --routes "cases/DUXING-TEST/routes.json" --name "DUXING-PCB" --out build-report.json
& $py -m duxing_pcb cleanup --prefix duxing    # 只列；加 --yes 才删
```

---

## 5 ★ EasyEDA API 事实手册（已踩过的坑，别再踩）

| 目的 | 正确用法 | 坑 |
|---|---|---|
| 建工程 | `dmt_Project.createProject(friendlyName)` | **名字必须唯一**，重名静默返回 undefined |
| 打开工程 | `dmt_Project.openProject(uuid)` | 建完必须 open，否则 createPcb 落到「无当前工程」 |
| 工程就绪 | `dmt_Project.waitForReady(uuid, ms)` | 工程树**异步**，不等就读到空数组 |
| 建 PCB | `dmt_Pcb.createPcb(name)` | 需先 openProject |
| 打开文档 | `openDocument` + `waitForDocumentReady` + `activateDocument` | 缺一步画布 API 全不可用 |
| 删除工程 | `dmt_Project.deleteProject(uuid)` | **工程开着时返回 false**；客户端运行时删目录会被写回空壳 |
| 封装几何 | `lib_Footprint.getGeometry(fpUuid, libUuid)` | `lib_Footprint.get()` **只给元数据没焊盘**；本接口返回 bodyBBox/fullBBox/pads，**单位 mil** |
| 焊盘几何 | 放器件后 `pcb_PrimitivePad.getAll()` | `get([id])` 拿不到坐标 |
| 放原理图符号 | `sch_SourcePrimitiveComponent.add({projectId, schematicName, pageName, libraryUuid, name, x, y, designator})` | 源层无需 UI；画布层 `sch_PrimitiveComponent.create` 官方标 notRecommendedFor cli |
| 读引脚坐标 | `sch_SourcePin.getGeometry({projectId, **schematicName**, **pageName**, primitiveId})` | 漏 schematicName/pageName 报 `PARAM_REQUIRED` |
| 写网络标号 | `sch_SourcePrimitiveAttribute.addNetLabel({projectId, schematicName, pageName, net, x, y})` | 返回 ok 只代表进队列 |
| 落盘/画布等待 | `sch_SourceDocument.waitForPersistReady()`、`sch_Document.waitForAllDocsConsistent()` | **不等就读网表，一定读到旧数据** |
| 读网表 | `sch_Netlist.getNetlist()` | **当前返回空字符串，未解决** |
| 推 PCB | `pcb_Document.importChanges` | 未验证 |
| 自动布线 | `pcb_ManufactureData.getDsnFile()` → Freerouting → `pcb_Document.importAutoRouteSesFile()`；或 `getAutoRouteJsonFileForJRouter()` → `importAutoRouteJsonFile()` | 应用内「极速布线」按钮**没有暴露 API** |
| DRC | `pcb_Drc.check(true,false,false)` 布尔；`(true,false,true)` 明细树 | 明细模式顶层数组长度是**类别数**不是错误总数 |

**单位**：PCB 图元 = mil；原理图 = 0.01 inch（10 mil）；布局内部用 mm（`router.mm_to_mil` 转换）。
**层号**：`TPCB_LayersOfComponent` 是**数字**（1=TOP，2=BOTTOM），传字符串 `"TOP"` 抛 `Cannot convert undefined or null to object`。

---

## 6 当前卡点（M1 网表闭环）——精确到证据

已验证能跑：

```
符号放置：placed: [U1 C1 C2 Q1 R1 R2 J1 L1 U2], errors: []
引脚几何：geoOk=true, pinCount=8
          pin 8 / VCC / (2050,2020) / side=right / length=10 / bodyBBox 齐全
网络标号：{"ok":true,"value":{"primitiveId":"...","net":"TESTNET"}}
网表读回：""     ← 空字符串
```

**下一步（按顺序）**：
1. 换接口读网表：查 `sch_SourceNetlist*` 系列，或先 `sch_Document.waitForAllDocsConsistent()` 再读；
2. 网表非空后 `pcb_Document.importChanges` 推 PCB，确认焊盘 `getState_Net()` 有值；
3. 有网络后 `getDsnFile()` 导出 DSN；
4. `java -jar .tmp/freerouting.jar -de in.dsn -do out.ses`（它会尝试拉 GUI，需真实 DSN 才能验证无头）；
5. `importAutoRouteSesFile(out.ses)` 导回；
6. `pcb_Drc.check` 出报告。

---

## 7 规则体系（不要推倒重来）

- `rules/catalog.json`：**51 条**，layout 29 + schematic 22；字段 `check/status/impl/tier/source`
- tier 分级：**hard 11 / default 8 / decision 32**
- `docs/rules-ai.md`：AI 行为约束（元规则 4、NEVER 10、ASK 9、审查输出三分：确定违规/疑似风险/信息不足）
- `docs/rules-layout.md`：P（几何/回流 21）+ D（设计决策 8：3W、泪滴、铜连接方式、网格铜、20H、铺铜载流、阻抗、拐角）+ T（热 3）+ R（可读 3）
- `docs/rules-schematic.md`：S-1..S-6（分区/框线/不重叠/可读性）
- 纪律：**EDA 原生 DRC 能判的工艺阈值不重复写**；判不了的放人工评审，不硬塞闸门

---

## 8 里程碑与验收

| 里程碑 | 内容 | 验收 |
|---|---|---|
| **M1** | 网表闭环 | 网表净数 = plan 预期；PCB 焊盘有网络；DRC 无 unconnected |
| **M2** | 布线闭环（DSN→Freerouting→SES） | DRC 0 违规；走线 45°；连通率 100% |
| **M3** | 布局质量 | 覆盖率 ≥60%；连接器在指定边；不压安装孔 |
| **M4** | 三案例 + 报告 | case1/2/3 可跑；报告无「未填」 |
| **M5** | 增量改版 | 锁定约束不变；差异可解释 |

---

## 9 待用户拍板的 4 件事（未拍板别自作主张）

1. **终点**：要「能评审的板子」还是「能过 DRC、能打样的板子」？
2. **原理图风格**：网络标号为主（少线、可读）还是导线为主（像教材）？
3. **布线引擎**：Freerouting（已下载，MIT）还是只用嘉立创 JRouter？
4. **验收口径**：每个里程碑「能演示即可」还是「必须有自动化测试」？

---

## 10 禁止事项（都是实际踩过的）

1. **不要自研布线器**——用户原话「你不应该自己写」。用 EDA 原生或 Freerouting；`router.py` 只作兜底。
2. **不要在 EDA 客户端运行时删除工程目录**——客户端会把空壳写回，产生打不开的工程（`database not exists`）。
3. **不要把「指标好看」当「板子可用」**——曾报「10 段/2 孔/0 未布」，实际 94 次走线穿过器件本体。
4. **不要用近似代替精确**——封装本体曾用焊盘包围盒近似，被否；改用 `getGeometry`。
5. **不要跳过原理图直接放 PCB**——焊盘没有网络，DRC 的 Connection Error 全来自此。
6. **破坏性操作只在 CLI 无头会话里做**，不碰用户界面。

---

## 11 待清理的探针工程（3 个，上一轮测试残留）

```
E:/Documents/LCEDA-Pro/projects/DUXING-PIN-1796459934708
E:/Documents/LCEDA-Pro/projects/DUXING-SCH2-1796459951959
E:/Documents/LCEDA-Pro/projects/DUXING-TRY-1796459900154
```

**清理前提**：嘉立创 EDA 客户端必须已关闭，否则重演空壳。
命令：`& $py -m duxing_pcb cleanup --prefix duxing --yes`，或直接删上述目录。
**用户的 29 个真实工程不要动。**

---

## 12 用户在意什么（判断依据）

- 规则要**能用**，不是多；「给 AI 的规则」与「给人的手册」分开（人读的不入库）。
- 设计规范要全（3W、泪滴、网格铜、20H 都要），**不能只照顾低速板**。
- **不能近似**，要精确值。
- 未验证不许写「支持」；结论必须带出处。
- 失败不要藏；跑崩了就记录跑崩。
