# DuXing-PCB

> **参赛作品**｜《AI驱动硬件开发工具生态热身赛》AI Agent 赛道
> 话题：`#嘉立创EDA AI生态热身赛`

**一句话**：把「一句话需求」变成一块**能被检查、能被人接手改**的板子——先立契约，再画图，最后逐条验约。

## 它解决什么问题

硬件开发真正贵的不是画图，是**返工**：封装选错、机械孔挡住连接器、层数定错、BOM 缺货，
往往在打样后才发现。DuXing-PCB 把这些决定提前成一份**机器可查的契约**，并在每一步执行前用它卡住。

## 工作流（人机分工，逐段可接管）

1. **问物理属性**（只问一次，画板前再确认一次）：板框尺寸、层数、机械孔、板形、接口朝向。
2. **AI 出原理图** → 人工审核、修改 → 人工确认定稿。
3. **AI 按需求出 PCB** → 人工再改。
4. **跑验收闸门**：契约锁定的每一条约束、DRC、BOM 来源链接。

人工只做「审核与纠正」，选型判断由 AI 承担——否则就等于人工画完让 AI 签个字。

## 现在能跑什么（v0.0.1）

| 能力 | 状态 |
|---|---|
| 物理契约校验（含拒绝路径 + 修法提示） | ✅ 已跑通 |
| 目标卡生成（锁定约束 + 验收闸门 A1–A6） | ✅ 已跑通 |
| EDA 桥连接自检 | ✅ 已跑通（实测 `connected:true`） |
| 载流 / 温升 / IR drop / 结温计算 | ✅ 已跑通（IPC-2221 + Rθja） |
| 原理图/PCB 自动生成 | ⏳ 待接入 builder 与模型 |

## 三个可运行案例

| 案例 | 内容 | 预期结果 |
|---|---|---|
| case3-conflict | 板框 420×300 mm（超工艺友好范围） | **FAIL**，输出原因 + 修法，退出码 1 |
| case1-end2end | 锂电 + Type-C 充电的 555 呼吸灯板 | 待模型接入后补 golden |
| case2-revision | 在 case1 上改一个需求（如 5V→3.3V），保留已锁定约束 | 待实现 |

## 快速开始

```bash
# 0. 需要嘉立创 EDA 专业版桌面客户端（CLI 内置）
pip install -e .        # 无第三方运行时依赖

# 1. 连接自检
python -m duxing_pcb check doctor

# 2. 立契约
python -m duxing_pcb brief --answers-file cases/demo/answers.json --out cases/demo/brief.json

# 3. 出目标卡
python -m duxing_pcb plan --requirement "锂电供电的 555 呼吸灯板，Type-C 充电" \
    --brief cases/demo/brief.json --budget 30 --out cases/demo/plan.json

# 4. 跑拒绝路径（应当失败）
python -m duxing_pcb brief --answers-file cases/case3-conflict/answers.json
echo $?   # 1
```

## 边界（明确不承诺什么）

- **DRC 干净 ≠ 板子能用。** 本项目只承诺：几何/工艺（EDA 原生 DRC）、网表与电源树一致性、器件-封装与手册参数匹配。
- **不承诺**信号完整性、回流、时序、热与 EMC 的自动判定——这些列为"必须人工评审"清单。
- 规则来源分层：EDA 原生规则 / 嘉立创工艺上限 / 器件手册 / 项目契约。每条判据标注出处，不自造规则。

## 目录

```
duxing_pcb/   spec.py（契约） plan.py（目标卡） check.py（闸门） cli.py
cases/        demo / case1-end2end / case2-revision / case3-conflict
docs/         decisions-pcb-agent.md（决策记录）
tests/        19 个单元测试（契约 / 目标卡 / 闸门 / 载流热计算）
js 探针       duxing_pcb/js/probe.js（只读探测 EDA API 面）
```

## 许可

MIT，见 [LICENSE](LICENSE)。
