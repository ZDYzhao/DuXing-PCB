# DuXing-PCB（方案 B 嵌套结构 · 固定命名与变量路由）

[![CI](https://github.com/ZDYzhao/DuXing-PCB/actions/workflows/ci.yml/badge.svg)](https://github.com/ZDYzhao/DuXing-PCB/actions/workflows/ci.yml)

> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道 — 契约先行、数据手册精读与曲线数字化、12 类网类拓扑驱动布局布线与回流投影闸门、DRC 规则防篡改锁、零幻觉大模型仿真复核、增量改版三向合并与全链路 Skill 调度。

## 当前状态（诚实边界）

- **M1 真机网表闭环已通过（`evidence/m1-sch-build.json`）**：本地 EasyEDA Pro 桌面端实测 `placed=9/9`、`stubs=23`、`labels=10`、`flags=13`、`netlistChars=8014`、`pcbImported=true`、`pcbPadsWithNet=23/52`、`errors=[]`。
- **离线全栈能力与门禁已收口**：当前全量单元测试 **113 项全过**（单一真相源见 `evidence/unittest-summary.json`）。
- **下一步（M2 真机布线 + 原生 DRC 归零）**：`duxing-pcb pcb-route` 已就绪（关键网按 `rules/topology.json` 12 类先布、非关键网交 `autoRouting({layers, cornerStyle: 0, optimization: 1})`、绝不调 `autoLayout()`、`drc-guard` 防改规则），待本地实跑输出 `evidence/m2-drc-report.json` 闭环 `A2/A3-DRC`（详见 [`ACCEPTANCE.md`](ACCEPTANCE.md) 与 [`limitations.md`](limitations.md)）。

## 快速开始

```bash
pip install -e .
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m duxing_pcb skill-audit --root .
python -m duxing_pcb gate cases/case1-end2end
python -m duxing_pcb gate cases/case4-4layer-hs
```

## 许可

MIT · 见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
