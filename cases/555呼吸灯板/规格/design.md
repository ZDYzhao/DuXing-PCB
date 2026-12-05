# 设计说明（design）

> 结构与选型的取舍写在这里；实现细节可回查代码与工程文件。

## 1 模块划分

| 模块 | 功能 | 关键器件 | 选型理由 |
|---|---|---|---|
| (待填) | | | |

## 2 选型与成本

| 位号 | 型号 | 数量 | 单价 | 贴装 | 理由 |
|---|---|---|---|---|---|
| U1 | NE555DR | 1 | 1.2 | 贴 | (待补) |
| Q1 | AO3400 | 1 | 0.35 | 贴 | (待补) |
| L1 | 10uH | 1 | 0.6 | 贴 | (待补) |
| C1 | 100nF | 2 | 0.05 | 贴 | (待补) |
| D2 | 调试 LED（可选） | 1 | 0.2 | 不贴 | (待补) |

## 3 关键计算

- 走线载流、温升、IR drop、结温：见 `工程解读/计算明细.csv`。
- 公式：外层 `I = 0.048·ΔT^0.44·A^0.725`，内层 `k = 0.024`。

## 4 风险

- part selection not performed yet (needs model adapter or manual input)
- mechanical envelope of the largest part vs C1 not checked yet
