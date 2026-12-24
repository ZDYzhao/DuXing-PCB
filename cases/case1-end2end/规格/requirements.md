# 需求规格（requirements）

> 本文件在动手画图之前写定，由人确认后才进入实现。

## 1 目标

USB-C 5V 供电的 555 呼吸灯板（2 层板）

## 2 物理与系统约束

| 编号 | 约束 | 来源 | 可否变更 |
|---|---|---|---|
| C1 | outline 42.0x30.0 mm | brief | 锁定 |
| C2 | 2 layers | brief | 锁定 |
| C3 | thickness 1.6 mm | brief | 锁定 |
| C4 | shape rect | brief | 锁定 |
| C5 | 4x hole 3.2 mm | brief | 锁定 |
| C6 | connector faces usb-c=left | brief | 锁定 |

## 3 验收标准

| 编号 | 判据 | 检查方式 |
|---|---|---|
| A1 | schematic passes S-1..S-6 readability & ERC gates | `schematic.violations == 0` |
| A2 | no unconnected nets (native DRC / netlist closure) | `drc.unconnected == 0` |
| A3 | no DRC violations (native DRC) | `drc.violations == 0` |
| A4 | every physical constraint C1..C6 holds | `brief.locked` |
| A5 | BOM has valid non-placeholder source URLs per populated part | `bom.source_url all present` |
| A6 | BOM cost <= 30.0 CNY (single unit) | `bom.cost <= budget` |

## 4 明确不做的事

- 不做 SI / 串扰 / 瞬态热 / EMC 的自动判定（需场求解或实测）。
- 不替代人工审核：原理图与 PCB 定稿必须由人确认。
