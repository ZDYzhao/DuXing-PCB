# DUXING-TEST 实测报告（2026-12-05）

> 目的：**验证"理论上写了的东西"是否真能跑通**，不美化。
> 全部命令在 `E:\Documents\deepseek-harness\default-workspace\DuXing-PCB` 下执行，Python 3.8.6。

## 一、能跑的（退出码都是 0）

| 步骤 | 命令 | 实际输出 |
|---|---|---|
| 建工程 | `duxing-pcb new DUXING-TEST --root cases` | 六个子目录建好（规格/数据手册/封装和模型/工程解读/仿真结果/嘉立创工程） |
| 物理契约 | `brief --answers-file answers.json` | `35x25 / 2 层 / 4×3.2 孔 / 1.6mm / usb-c=left` |
| 目标卡 | `plan --requirement ...` | 6 条锁定约束 + 6 个验收闸门 + 2 条未决项 |
| 规格三件套 | `spec` | requirements / design / tasks 三份生成 |
| 工程解读 | `explain` | 成本 **4.50 元/单板**（D1 不贴不计），L1 缺链接被标红 |
| 走线计算 | `explain` 内 | +5V：0.5A/0.6mm/25mm → 温升 0.66℃、IR 0.0102V（0.20%）PASS |
| 布局 greedy | `place --netlist ...` | 9/9 放置，HPWL **39.6** |
| 布局 anneal | `place --solver anneal` | 9/9 放置，HPWL **39.6**（小板上没收益） |

## 二、跑不通的（这就是差距）

| 步骤 | 实际结果 | 根因 |
|---|---|---|
| **布线** | `duxing-pcb route` → `invalid choice: 'route'`，退出码 **2** | **布线器根本不存在**。A3 只做了 placement |
| **闸门检查** | 没有 `gate` 子命令 | 依赖几何数据（走线/铜皮/过孔），而这些数据要等布线产出 |
| **写回 EDA** | 无 | `builder.py` 未实现；布局结果只是 JSON 坐标 |
| **几何导出** | 无 | 同上，没有工程可导 |

## 三、这和"规则表"的落差

- catalog 里 **51 条**规则，其中 `status=done` 只有 **4 条**（T1 结温、P15 线宽、S-4.1 网络命名、S-4.2 位号）；
- 剩下 **45 条**不是"没想到怎么判"，而是**没有数据可判**：没有布线就没有走线几何，没有几何就没有跨分割、3W、回流孔、stub 这些检查；
- 所以"理论覆盖 51 条"和"实际能判 4 条"之间隔着一个**布线器 + 几何导出**。

## 四、结论

**流水线的前半段（契约 → 目标卡 → 规格 → 解读 → 布局）确实能跑通，后半段（布线 → 检查 → 回写）完全空白。**

不是"某条规则写错了"，是**缺了一整段实现**。

## 五、下一步（按依赖）

1. **布线器**（A3 剩余）：通道分配 + 逐网连接 + 冲突回溯，确定性优先；
2. **几何导出**（B1）：从布线结果生成走线/过孔/铜皮几何；
3. **gate 命令**（B2）：把 45 条规则里能判的接上，输出三分报告；
4. **build 回写**（A1）：把坐标与布线写进 .eprj3。
## 六、布线（2026-12-05 补测，router.py 已落地）

```
grid=1.0mm  → 9 segments, 1 via, 1 unrouted   (TIMER: R1 -> C2)
grid=0.5mm  → 9 segments, 1 via, 1 unrouted   (同上)
grid=0.25mm → 12 segments, 2 vias, 0 unrouted
```

**结论**：布线器能跑通，但**布通率对网格精度敏感**——1 mm 网格下 TIMER 那条短网被自家焊盘间隙卡死，缩到 0.25 mm 才通。不是几何上不可布，是**分辨率不足**。

**输出已对上 EasyEDA**（`lceda-pro doc api` 实测签名，坐标单位 mil）：

```js
await eda.pcb_PrimitiveLine.create("+5V", EPCB_LayerId.TOP, x1, y1, x2, y2, 10, false)
await eda.pcb_PrimitiveVia.create("+5V", x, y, 12, 24)
```

生成的 `eda-route.js` 可用 `lceda-pro invoke --code-file` 执行（尚未实跑写板，等 builder）。

**当前限制**：引脚位置=器件中心（无封装引脚几何）；只走正交；无网络优先级与网类线宽；先布后查、查完不回头。
## 七、写板与原生 DRC（2026-12-05 补测，builder.py）

```
steps: createProject -> openProject -> createPcb -> waitReady -> openPcb -> activatePcb -> drc -> save
lines=228  vias=2  lineIds=21  drc=false  errors=none
project uuid: 373beebd95db7594e530f09e2a29aa832c001e45d6c17b0ca3965219f9a5051e
```

这是第一次真的把走线写进 EasyEDA 工程并跑原生 DRC，不是模拟。

结果：

- 链路全通：建工程 -> 开工程 -> 建 PCB -> 等就绪 -> 开文档 -> 激活 -> 逐段建线/建过孔 -> DRC -> 保存；
- DRC = false，2 类违规，首类是 Clearance Error / Track to Track —— 合理，因为路由器只避让器件，没有避让其他网络的走线间距；
- lineIds=21 与 lines=228 对不上，待核实（可能 getAllPrimitiveId 语义不是线图元总数）。

结论：写板这条路是通的；DRC 不通过不是链路问题，是布线器还没做异网间距约束。
## 八、加异网间距后（2026-12-05 第二轮）

```
grid=0.5  -> 8 segments, 2 vias, 2 unrouted (LED: U1->Q1, TIMER: U1->R1)
grid=0.25 -> 8 segments, 2 vias, 2 unrouted (同上)
build     -> DRC still false
```

**改动**：占用表从「按层」改成「按层+网络」，布新网时把其他网络的格子按 clearance 膨胀成禁布区。

**代价与结论**：

- 布通率下降（原来 0 条未布，现在 2 条），这是间距约束的真实代价；
- **DRC 仍然 false**——根因不是间距，是**引脚位置用器件中心代替**：走线从焊盘中心出发，必然穿过自己的焊盘与邻近焊盘；
- 想根治必须先有**封装引脚坐标**（pad 位置/尺寸），这属于数据缺口，不是算法缺口。
## 九、焊盘路径验证（2026-12-05，结论修正）

之前我说「缺封装引脚坐标」不准确。**数据不是缺的，是我的实现路径错了**：器件没实例化进 PCB，自然看不到焊盘。

实测（探针工程）：

```
pcb_PrimitiveComponent.create(device, 1, x_mil, y_mil, 0)   // 层号是数字：1=TOP, 2=BOTTOM
comp.getState_Designator() -> 'U1'
comp.getState_Pads()       -> 8 个焊盘
焊盘对象: { primitiveId: 'e25', net: '', padNumber: '1' }
```

**关键发现**：焊盘对象本身**不带坐标**，只有 `primitiveId` / `padNumber` / `net`；
要拿几何必须再查 `PCB_PrimitivePad`。该类的方法有 `create / delete / modify / get / getAllPrimitiveId / getAll`。

`pcb_PrimitivePad.get([id])` 我试过，返回对象**没有 getState_* 方法**（keys 为空）——接口用错了；
`getAll()` 带 remarks，**下一步应当试它**（大概率返回带 getState_X/Y 的图元数组）。

**所以真实顺序是**：放器件 → 读焊盘 id → 用 `getAll()` 取几何 → 按 `padNumber` 绑定网表 → 从**焊盘**布线（而不是器件中心）。
## 十、按封装几何重整（2026-12-05 架构修正）

**此前错在哪**：摆放与布线都用抽象矩形，引脚=器件中心。实际数据是有的——器件一进 PCB 就有焊盘。

**现在的链路**：

```
封装数据(焊盘/本体/courtyard) -> 布局(按 courtyard 避让, HPWL 用真实焊盘)
                              -> 布线(焊盘到焊盘) -> 写工程 -> 原生 DRC
```

**实测（DUXING-TEST，只有 U1/R1 有封装）**：

```
placement[greedy] 9/9, hpwl=40.1   (器件中心法为 39.6，差别来自焊盘位置)
route            10 segments, 3 vias, 0 unrouted  (器件中心法为 8 segments/2 vias/2 unrouted)
```

**结论**：换成真实焊盘后，布通率从 2 条未布变成 0 条——**不是算法变好，是输入变对了**。
## 十一、封装改为从库导出（2026-12-05 收尾）

```
$ duxing-pcb footprint-export --project cases/DUXING-TEST
written: J1-USB-C(2285B), U2-ESOP-8(1237B), U1-SOP-8(1120B), L1-IND(397B)
```

**方法**：`lib_Footprint.get` 只给元数据，没有焊盘；焊盘只有器件被放进 PCB 后才实体化。
所以导出器在临时工程里把器件摆成一排，读 `pcb_PrimitivePad.getAll()`，按邻域筛出本器件的焊盘，mil 转 mm 存成 JSON。

**修复的两个坑**：
1. `createProject` 重名会静默失败 → 工程名加 `Date.now()`；
2. USB-C 封装焊盘号重复（外壳）→ 取消唯一性校验，`pad_by_number` 取第一个。

**实测对比**：

```
手写样例   placement hpwl=40.1   route 10 段 / 3 孔 / 0 未布
库导出封装 placement hpwl=36.2   route 10 段 / 2 孔 / 0 未布
```

**限制**：body 尺寸由焊盘包围盒 + 边距近似（库接口不直接给本体）；3D 模型暂未使用。
## 十二、换用 getGeometry（2026-12-05，去近似）

**三条路都试了**：

| 方案 | 结果 |
|---|---|
| 焊盘包围盒近似 | ✗ 是近似，被否 |
| 封装名正则（`L5.0-W4.0`） | 只能拿本体，拿不到 exact bbox/焊盘层 |
| `lib_Footprint.getGeometry(uuid, libraryUuid)` | ✓ **精确**：bodyBBox / fullBBox / pads（含 bbox、shape、layerIds），一次调用，不用建临时工程 |

```
$ duxing-pcb footprint-export --project cases/DUXING-TEST
written: J1-USB-C(2285B) U2-ESOP-8 U1-SOP-8 L1-IND
U1: bbox 5.5469 x 7.5712 mm | body 5.5469 x 6.6977 | pads=8
pad1: (-1.905, -2.7678) 0.574 x 2.0355 mm
```

**影响**：
- 好：不再近似；不再建探针工程（原来每导出一次建一个工程）；速度从 ~60s 降到 ~5s；
- 代价：接口是 `beta`（ADD since EDA v4.1.91，本桥是 4.1.123，版本满足）；
- 注意：`bodyBBox` 宽与 `fullBBox` 相等（丝印/装配层跨度），本体长边用 body 的 h。

**布局/布线结果**：hpwl=39.0，route 10 段 / 2 孔 / 0 未布。
## 十三、全流程重测（2026-12-05 收尾，清空产物重跑）

```
1 brief             OK  35x25 / 2 层 / 4x3.2 孔
2 plan              OK  6 约束 + 6 闸门
3 spec              OK  requirements/design/tasks
4 footprint-export  OK  4 个封装（精确几何，一次调用，不建临时工程）
5 place             OK  9/9, hpwl=39.0
6 route             OK  10 段 / 2 孔 / 0 未布
7 explain           OK  工程解读生成
8 build             OK  写进 EDA：103 段线 + 2 孔；DRC = false
```

**DRC 违规明细（原生 DRC 返回）**：

```
Clearance Error: Track to Via, Hole to Track
Connection Error: +5V, +3V3, LED
```

**两个真问题**：

1. **Connection Error（+5V/+3V3/LED）**：走线建出来了，但**器件焊盘没有被分配网络**，DRC 认为网络没接通。修法：布线前对焊盘 `setState_Net`。
2. **Clearance（Track to Via / Hole to Track）**：过孔与走线的间距只按网格避让，**没有按过孔外径 + 间距算**；修法：过孔落点按直径膨胀禁布。

**仍然待核实的数值问题**：`lines=103` 而 `lineIds=18`，说明 `getAllPrimitiveId()` 不是"线图元总数"，或部分 create 被合并。这条一直是悬案，未下结论。
