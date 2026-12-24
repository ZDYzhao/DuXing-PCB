# 拓扑网类、回流面投影与设计规则闭环（Topology & Design Rules）

> 单一真相源：`rules/topology.json`（12 类网类）；核心实现：`duxing_pcb/topology.py`（P2/P3/P6/P8/P9/P10）、`duxing_pcb/design_rules.py`（T2/T3/R1/R2/D2/D3/D4/D5）、`duxing_pcb/drc_guard.py`（DRC 防篡改锁）、`duxing_pcb/recipes.py`（10 步 L4 Recipe JS），全部已接入 `router.py`、`placement.py` 与 `gate.py`。

## 1 12 类网类驱动布局与布线

`duxing_pcb/router.py` 与 `duxing_pcb/placement.py` 直接读取 `rules/topology.json`：
- **布线优先级与默认线宽**：按 12 类 `priority`（0: 差分/时钟 → 1: 开关功率/高速/模拟采样 → 2: 主电源/地 → 3: 普通信号）排程，未显式指定 `width_mm` 时自动采用网类 `default_width_mm`。
- **布局拓扑罚项**：`placement.py` 在目标函数中计入 `P5`（去耦电容就近 IC 电源脚）、`T3`（热敏器件避开发热器件 ≥5 mm）与 `P10`（功率噪声器件与模拟安静器件隔离）。

## 2 回流面投影几何闸门（P2/P3/P6/P8/P9/P10）

- **P2**：高速/敏感走线投影跨越不同网络参考域 → HARD。
- **P3**：`require_solid_ref=true` 走线正下方参考面覆盖率 < 100% → HARD。
- **P6**：无网络铜皮面积 > 1.0 mm² → HARD。
- **P8**：电源/地平面有效颈宽不满足 IPC-2221 10℃ 温升 → HARD。
- **P9**：多地域未声明单点星形桥接 → HARD。
- **P10**：功率噪声回路与模拟安静回路包络重叠 > 1.0 mm² → HARD。

## 3 剩余 8 条工程规则（`duxing_pcb/design_rules.py`）

- **T2**（散热铜面积）、**T3**（热敏避让 ≥5 mm）、**R1**（层命名）、**R2**（丝印到焊盘 ≥0.15 mm + 位号/极性）、**D2**（泪滴后重跑 DRC）、**D3**（大电流直连 vs 热焊盘 ≥4 辐条）、**D4**（高速参考面禁网格铜 + 网格等效载流）、**D5**（20H 权衡风险提示，不作物理定律）。
