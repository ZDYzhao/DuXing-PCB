# 诚实边界与当前限制（Limitations）

1. **M1 原理图网表闭环与原生 DRC（影响 `M1-NETLIST`、`A2/A3-DRC`）**：历史真机证据 `evidence/duxing-test-build-demo.json` 仍为 `drc: false`，尚未在实体 EasyEDA Pro 桌面端完成网表回读非空与推 PCB 真机实测。
2. **不承诺 L3b 场求解与安规/EMC 自动签收**：`physics.py`、`sim_pack.py`、`topology.py`、`design_rules.py` 仅承诺 L3a 闭式计算与 2D 几何/规则校验；全波 SI 眼图、3D 串扰、瞬态 CFD 热仿真、EMC 与高压安规须交专业场求解器或实测。
3. **无实体桌面端与 JDK 21（影响 `L0-DESKTOP`）**：云端沙盒与 CI 无法运行本地 `lceda-pro` 客户端及 `.tmp/freerouting.jar`，且复杂异形铺铜多边形导出仍需桌面端 `lceda-pro` 接入。
4. **未接真实 API key 与实时商城采价（影响 `A5/A6`、模型判断层与跨模型矩阵）**：基准案例 BOM 单价标注 `unknown`，不编造价格；模型选型适配层与多模型/多平台实测矩阵需本地配置 API key 后补齐。
