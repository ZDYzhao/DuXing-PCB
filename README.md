# DuXing-PCB（方案 B 嵌套结构 · 固定命名与变量路由）

[![CI](https://github.com/ZDYzhao/DuXing-PCB/actions/workflows/ci.yml/badge.svg)](https://github.com/ZDYzhao/DuXing-PCB/actions/workflows/ci.yml)

> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道 — 契约先行、数据手册精读与曲线数字化、12 类网类拓扑驱动布局布线与回流投影闸门、DRC 规则防篡改锁、零幻觉大模型仿真复核、增量改版三向合并与全链路 Skill 调度。

## 当前状态（诚实边界）

- **云端离线能力已全部收口**：物理契约 → 目标卡 → 规格三件套 → 原理图 `S-1..S-6` 与严格 ERC → 封装几何 → 拓扑感知布局（`P5/T3` 罚项 + 安装孔避让 + 连接器贴边）→ 12 类网类 45° PathFinder 布线 → 回流投影闸门（`P2/P3/P6/P8/P9/P10`）→ 剩余 8 条设计规则（`T2/T3/R1/R2/D2-D5`）→ DRC 防篡改 SHA-256 锁（`drc-guard`）→ 10 步 L4 Recipe JS → 增量改版三向合并（`case2-revision`）→ 零幻觉仿真包（`sim-export`）→ 统一三分闸门（`gate`）；当前全量单元测试 **104 项全过**（单一真相源见 `evidence/unittest-summary.json`）。
- **尚未闭环（需本机桌面端实跑）**：EasyEDA Pro **M1 原理图网表回读闭环** 与 **原生 DRC 归零**（详见 [`ACCEPTANCE.md`](ACCEPTANCE.md)、[`limitations.md`](limitations.md) 与本地联调脚本 [`scripts/local_m1_verify.ps1`](scripts/local_m1_verify.ps1)）。
- **评审入口**：[`ACCEPTANCE.md`](ACCEPTANCE.md) · [`evidence/README.md`](evidence/README.md) · [`docs/topology-rules.md`](docs/topology-rules.md) · [`limitations.md`](limitations.md) · [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) · [`CHANGELOG.md`](CHANGELOG.md)。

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
