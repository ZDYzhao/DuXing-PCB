# 设计说明（design）

> 结构与选型的取舍写在这里；实现细节可回查代码与工程文件。

## 1 模块划分

| 模块 | 功能 | 关键器件 | 选型理由 |
|---|---|---|---|
| (待填) | | | |

## 2 选型与成本

| 位号 | 型号 | 数量 | 单价 | 贴装 | 理由 |
|---|---|---|---|---|---|
| J1 | USB-C-16P | 1 | unknown | 贴 | (待补) |
| U2 | TP4056 | 1 | unknown | 贴 | (待补) |
| U1 | NE555DR | 1 | unknown | 贴 | (待补) |
| Q1 | AO3400A | 1 | unknown | 贴 | (待补) |
| C1 | 100nF 0603 X7R | 1 | unknown | 贴 | (待补) |
| C2 | 10uF 0603 X5R | 1 | unknown | 贴 | (待补) |
| R1 | 10k 0603 1% | 1 | unknown | 贴 | (待补) |
| R2 | 330R 0603 1% | 1 | unknown | 贴 | (待补) |
| D1 | LED-GREEN 0603 | 1 | unknown | 贴 | (待补) |

## 3 关键计算

- 走线载流、温升、IR drop、结温：见 `工程解读/计算明细.csv`。
- 公式：外层 `I = 0.048·ΔT^0.44·A^0.725`，内层 `k = 0.024`。

## 4 风险

- part selection not performed yet (run datasheet/BOM review or model adapter)
- mechanical envelope vs C1 verified after footprint export
