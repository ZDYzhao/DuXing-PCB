## 1. 场景与痛点（具体到会坏在哪）

硬件 layout 的返工成本最高：原理图改一根线是改一行字，PCB 改一次是重开板。但实际流程里，**能算的东西常被凭手感拍**——线宽按经验给、去耦电容随手放、地平面随便切。代价在打样后才出现：温升超标、回流断裂、DRC 一堆违规，而这时已经花了钱和时间。

笃行-PCB 要解决的就一件事：**把能算的算清楚，把必须人判断的显式标出来，每一次判定都有输入、有输出、可复跑。**

## 2. 一个具体的用户任务（可验收）

**任务**：给出一句话需求 + 物理边界 + BOM + 网表，Agent 产出一个「可评审的 PCB 工程包」。

**Agent 的真实输入**（4 个文件，均在仓库 `cases/DUXING-TEST/`）：

```json
answers.json  {"size_mm":"35x25","layers":2,"mounting_holes":"4x3.2",
              "shape":"rect","thickness_mm":1.6,"connector_faces":"usb-c=left"}
bom.json      5 行器件（其中 D1 为 DNP 不贴件，不计成本、不采购）
netlist.json  9 个器件、4 条网络（+5V / +3V3 / LED / TIMER）
traces.json   2 条走线的电流、长度、允许压降
```

**Agent 的真实输出**（同目录，全部由命令生成）：

```
brief.json                     物理契约（6 个字段）
plan.json                      6 条锁定约束 C1–C6 + 6 个验收闸门 A1–A6
规格/requirements|design|tasks.md   规格三件套（tasks 可逐条勾）
元器件的封装和模型/*.json      4 个器件，来自嘉立创库精确几何（焊盘坐标/本体 bbox，单位 mm）
placement.json / routes.json   布局坐标与走线（层、折点、过孔）
工程解读/解读.md + 计算明细.csv  成本 4.50 元、逐条走线的温升与 IR drop
build-report.json              写入嘉立创工程后的原生 DRC 结果
```

## 3. CLI 接入（全部无需打开图形界面）

```bash
duxing-pcb brief  --answers-file answers.json --out brief.json
duxing-pcb plan   --requirement "..." --brief brief.json --budget 30 --out plan.json
duxing-pcb spec   cases/DUXING-TEST
duxing-pcb footprint-export --project cases/DUXING-TEST
duxing-pcb place  --netlist netlist.json --project cases/DUXING-TEST --out placement.json
duxing-pcb route  --netlist netlist.json --placement placement.json --grid 0.5 --out routes.json
duxing-pcb build  --routes routes.json --name DUXING-PCB --out build-report.json
duxing-pcb explain cases/DUXING-TEST
```

底层通过 `lceda-pro invoke --session <id> --code-file <js>` 在嘉立创 EDA 进程内执行；写工程走**源数据接口**（`sch_Source*` / `pcb_*`），不依赖前端打开图页。

## 4. 复跑步骤（约 40 秒）

```bash
cd DuXing-PCB
$py = 'C:/Program Files/python/python.exe'; $env:PYTHONPATH=$PWD
& $py -m unittest discover -s tests                       # 71 个测试全过
& $py -m duxing_pcb place --netlist cases/DUXING-TEST/netlist.json --project cases/DUXING-TEST --out cases/DUXING-TEST/placement.json
& $py -m duxing_pcb explain cases/DUXING-TEST
```

预期输出：
```
Ran 71 tests ... OK
OK placement[greedy]: 9/9, total hpwl=39.0
OK explanation written: cases/DUXING-TEST/工程解读/解读.md
```

## 5. 正常 / 异常判据（可直接对照）

**正常路径——满足全部 6 条才算通过：**

| # | 判据 | 实测值 |
|---|---|---|
| 1 | 全部命令 exit 0 | ✅ |
| 2 | brief 输出 6 个物理字段，缺项即报错并给修法 | ✅ size/layers/holes/shape/thickness/faces |
| 3 | plan 产出锁定约束与验收闸门 | ✅ C1–C6、A1–A6 |
| 4 | 封装来自库且为精确几何 | ✅ 4/4，含焊盘坐标（如 U1 pad1 = -1.905,-2.768 mm） |
| 5 | 布局 9/9 放置、无重叠 | ✅ hpwl=39.0，重叠 0 对 |
| 6 | 解读成本正确：DNP 不计价、缺链接标红 | ✅ 合计 4.50 元（D1 不贴） |

**异常路径——必须失败且给修法：**

```bash
& $py -m duxing_pcb brief --answers-file cases/case3-conflict/answers.json --out out.json
```
```
FAIL size_mm: 420.0x300.0 exceeds 400 mm jlcpcb-friendly range
     fix: split the board or confirm the size with the fab
exit code = 1
```

## 6. 当前的已知边界（不掩饰，写清楚）

- **原生 DRC 目前为 false**：根因已定位——原理图网表尚未闭环，PCB 焊盘没有网络，故报 `Connection Error`；这是里程碑 M1 的在研项，不是隐藏问题。
- 不承诺 SI / 串扰 / 瞬态热 / EMC 的自动判定（需场求解或实测）。
- 所有未取到的数据（如板厂工艺极限）一律输出「待确认」，不编数值。
