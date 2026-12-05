# DuXing-PCB

> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道

把「一句话需求」变成一块**能被检查、能被人接手改**的板子——先立契约，再画图，最后逐条验约。

## 为什么

硬件真正贵的是返工：封装选错、机械孔挡住连接器、层数定错、BOM 缺货，往往在打样之后才发现。
DuXing-PCB 把这些决定提前成一份**机器可查的契约**，并在每一步执行前用它卡住。

## 工作流

```
① 物理契约（一次问全：板框/层数/孔/板形/接口朝向）
② 目标卡（锁定约束 C1–Cn + 验收闸门 A1–An）
③ 规格三件套（SDD：requirements / design / tasks，人审核后才动手）
④ 选型与 BOM（带立创链接；DNP 不贴件单列、不计成本）
⑤ AI 画原理图 → 人工审核定稿
⑥ 取封装（焊盘/本体/3D）→ 按真实几何摆放 → 按焊盘布线 → 写进工程 → 原生 DRC
⑦ 跑闸门（契约 + DRC + 载流/温升/IR）+ 生成工程解读
```

顺序不可换：**没确认原理图不开 PCB；没立规格不画图。**

三档模式，由用户每次选：**自主**（AI 画，人审）/ **协作**（AI 画一版，人改，AI 接）/ **托管**（人画，AI 只查）。
人工只负责审核与纠正——选型判断由 AI 承担。

## 现在能跑什么

| 能力 | 状态 |
|---|---|
| 物理契约校验（含拒绝路径 + 修法） | ✅ |
| 目标卡（C1–C9 锁定约束 + A1–A6 闸门） | ✅ |
| 载流 / 温升 / IR drop / 稳态结温 | ✅ IPC-2221 + Rθja |
| 布局求解（greedy / anneal 双后端） | ✅ 可复现，见 [docs/placement.md](docs/placement.md) |
| 封装模型（焊盘坐标/本体的 courtyard） | ✅ `footprint.py`，布局与布线都用它 |
| 布线（迷宫 + 异网间距 + 焊盘起止） | ✅ `router.py`，输出映射 EDA 图元 |
| 规则目录（布线 29 + 原理图 22） | ✅ 51 条，机读；4 条已实现、45 条待实现、2 条需人工 |
| EDA 桥连接（无头会话 + `invoke` 跑 JS） | ✅ 实测 `connected:true` |
| 规格三件套（requirements / design / tasks） | ✅ 生成器不覆盖人工改动 |
| 工程目录 + 工程解读 + 计算明细 | ✅ 每个工程一个文件夹 |
| BOM 成本与 DNP（不贴件） | ✅ 不计成本、单列清单 |
| 原理图 / PCB 自动生成 | ⏳ 待 `builder.py` 与模型接入 |

## 跨平台（macOS / Linux / Windows）

- **行尾统一 LF**：仓库带 `.gitattributes`（`* text=auto eol=lf`），Windows 检出也不会变 CRLF，macOS 打开不会出现整文件 diff。
- **Python 3.8+**：macOS 自带 3.9 可用；没有的话 `brew install python@3.12`。
- **中文目录名**（规格/数据手册/工程解读…）：用 `git clone` 取仓库；**不要下 zip**，zip 在 macOS 上可能把中文名变成乱码。
- 有守卫测试：`tests/test_portability.py` 会在 CRLF / BOM / 非 NFC 文件名 / 大小写重名出现时直接失败。

## 快速开始

```bash
# 需要嘉立创 EDA 专业版桌面客户端（CLI 内置，4.1.70+）
pip install -e .

duxing-pcb check doctor                      # 连接自检
duxing-pcb brief --answers-file cases/demo/answers.json --out cases/demo/brief.json
duxing-pcb plan  --requirement "锂电供电的 555 呼吸灯板，Type-C 充电" \
                 --brief cases/demo/brief.json --budget 30 --out cases/demo/plan.json

# 拒绝路径（应当失败并给出修法）
duxing-pcb brief --answers-file cases/case3-conflict/answers.json
```

算一条走线的载流：

```python
from duxing_pcb import physics
physics.trace_current(100, 1.0, 10.0)   # 100 mil / 1 oz / 允许 10 ℃ → 约 4.7 A
physics.junction_temp(1.0, 50, 25)      # 1 W、Rθja 50 ℃/W、环温 25 ℃ → 75 ℃
```

## 检查分五层（敢说不覆盖哪层）

| 层 | 判什么 | 承诺 |
|---|---|---|
| L0 几何/工艺 | 间距、线宽、孔、环宽、短路、开窗（EDA 原生 DRC） | 是 |
| L1 网表/电源树 | 原理图↔PCB 一致、未连接网络、电源脚去耦 | 是 |
| L2 器件/手册 | 封装引脚匹配、极性、绝对最大额定值、温区 | 报出来，判对不承诺 |
| L3a 可解析 | 载流、温升、IR drop、稳态结温 | **是** |
| L3b 需场求解 | SI/串扰/反射、瞬态热、EMC | 不承诺，转人工 |

**DRC 干净 ≠ 板子能用。** 电源够不够、结温超没超，要另算；能算的（L3a）不拿"不承诺"当挡箭牌。

## 每个工程一个文件夹（可核查）

`duxing-pcb new <工程名> --root <目录>` 会建好五类子目录，`duxing-pcb explain` 生成可核查的解读：

```
<工程名>/
  规格/  数据手册/  元器件的封装和模型/  工程解读/  仿真结果/  嘉立创工程/
```

`规格/` 是 SDD（规格驱动开发）三件套：`requirements.md`（要什么、验收标准）、`design.md`（怎么实现、选型理由）、`tasks.md`（可勾选任务）。**生成器不覆盖人工改过的文件**，除非显式 `--force`。

`工程解读/解读.md` 回答：为什么这么画原理图、BOM 多少钱、每条走线的温升与 IR drop（带公式）、回路怎么走、数据手册索引、仿真结论、未验项。
详见 [docs/project-layout.md](docs/project-layout.md)。

## 规则（这是本体的一半）

| 文档 | 内容 |
|---|---|
| [docs/rules-layout.md](docs/rules-layout.md) | 布线规则 21 条：几何/电源回流/热/DFM/可读性 |
| [docs/rules-schematic.md](docs/rules-schematic.md) | 原理图规范 20 条：**分区、框线、文本标注**、流向、命名、排版 |
| [rules/catalog.json](rules/catalog.json) | 机读目录，与文档同源；每条标 `code` / `model` / `human` |
| [docs/rules-ai.md](docs/rules-ai.md) | **AI 执行规范**：元规则、优先级、HARD/DEFAULT/IF-THEN、NEVER、ASK、审查输出格式 |

规则状态：**已实现 4 / 待实现 45 / 需人工 2**。

结构：**P 组**（几何/回流 21）+ **D 组**（设计决策 8：3W、泪滴、铜连接、网格铜、20H、铺铜载流、阻抗、拐角）+ **T 组**（热 3）+ **R 组**（可读/可测 3）。
按紧要程度分三级：**hard 11 / default 8 / decision 32**，与 [rules-ai.md](docs/rules-ai.md) 的 HARD/DEFAULT/IF-THEN 一一对应。
只有 EDA 原生 DRC 能拦的工艺阈值不重复写。
```python
from duxing_pcb import rules
rules.enforceable()      # 只有 done 的能出现在 PASS/FAIL 里
rules.not_enforced()     # 其余必须写进"未验项"，不许假装通过
```

## 不造轮子

| 环节 | 采用现成 | 许可 |
|---|---|---|
| 几何/工艺 DRC | EasyEDA 原生 DRC；更细规则走 `kicad-cli pcb drc` | 内置 / GPL（调用不传染） |
| 载流与 IPC-2221 | 复用 `kicad-tools` 的 ampacity 规则做交叉校验（golden 值一致） | MIT |
| 原理图可读性规范 | 口径对齐 `schematic-readability`（门禁 + 评分双层） | MIT |
| 跨分割 / 回流孔 / 浮岛铜 / 去耦就近 | **没有现成实现，只有这四类自己做** | — |

## 三个案例

| 案例 | 内容 | 状态 |
|---|---|---|
| `case3-conflict` | 板框 420×300 mm 超工艺友好范围 | ✅ 拒绝并给修法 |
| `case1-end2end` | 555 呼吸灯板（锂电 + Type-C） | ⏳ 待模型接入 |
| `case2-revision` | 改一个需求，锁定约束不变 | ⏳ 待实现 |

## 目录

```
duxing_pcb/   spec plan check physics eda rules cli  +  js/probe.js
rules/        catalog.json（机读规则目录）
skills/       duxing-pcb/SKILL.md   ← 笃行的 PCB 特化版
docs/         decisions（含时间表）· 需求卡
cases/        demo · case3-conflict
tests/        19 个单元测试
```

## 边界

- 不承诺 SI / 串扰 / 瞬态热 / EMC 的自动判定；
- 规则不自造：几何用 EDA 原生 DRC，工艺用嘉立创上限，器件用手册参数；
- 未实测的能力不写"支持"。

## 许可

MIT · 见 [LICENSE](LICENSE)
