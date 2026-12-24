---
name: pcb-eda-review
description: 用 EasyEDA（嘉立创EDA）跑 PCB 审板与改板的证据化流程——按可计算的判据查载流/过孔/回流/丝印，用 API 读写设计并做外部核验，跑 DRC 拿结构化违规。适用于"审这块板/检查布线/加宽电源线/帮我改板/跑DRC"，以及与 pcb-revision-release 系列技能配合使用时作为执行与判据层。
metadata:
  version: "2026.11.14.1"
  edition: "实测版：判据可计算 + 写操作必须外部核验 + 八步审板流程"
---

# PCB 审板与改板：判据 + EasyEDA 执行层

> **这份技能的定位**：`pcb-revision-release` 系列（三份 SKILL）负责"流程与验收标准"，
> 本技能负责**判据从哪来**和**怎么真的在 EasyEDA 里做**。
> 两者配合：读那三份定标准 → 用本技能算数、动手、核验。
>
> **一句话原则**：**结论必须能算出数或指出证据；接口返回"成功"不算证据。**

---

## 0. 三条铁律（违反过，代价是整晚白干）

**① 断言"没有/断了/不够"之前，先确认枚举范围覆盖全域。**
EasyEDA 里"电源断线"的假结论，来自只枚举了 `pcb_PrimitiveLine`，漏掉了 **PLANE 平面层**。
→ 读图元必须一次列全：`line / arc / via / pad / pour / region / poured / fill / string / image / component`，
   并且**单独确认叠层里哪些层是 `type=PLANE`、平面各自属于哪个网络**（平面不走"线"，走整片铜）。

**② 写操作必须外部核验，不信返回值。**
`pcb_Document.save()` 在 headless/无头环境下**可能返回 true 但未落盘**（官方文档原话）。
→ 核验方式：改前记 `文件 mtime + MD5`，save 后等 3 秒，再查一遍，**两项都变才算成功**。
→ 还有一个更隐蔽的坑：**`save()` 只保存"当前活动文档"**。若活动标签是原理图，PCB 的保存会静默失败。

**③ 批量改之前先存快照。**
没有记录旧值，改坏了就只能"逐条试"，留下混合状态。
→ `python scripts\eda_snapshot.py save <名字>`（本项目已有），出问题 `restore`。

---

## 1. 可计算的判据（不要背表，现算）

### 1.1 载流（IPC-2221）

```
I = k · ΔT^0.44 · A^0.725
  I   电流 (A)
  ΔT  允许温升 (°C)
  A   铜截面积 (mil²) = 线宽(mil) × 铜厚(mil)
  k   0.048（外层 Top/Bottom）  0.024（内层）
铜厚：1 oz = 1.37 mil ≈ 35 µm；2 oz = 2.74 mil
```

**关键事实（用它避免低级错误）**：
- **内层同样宽度只有外层的一半电流**（k 差一倍）
- **温升 20°C 时 ≈ 10°C 的 1.36 倍；30°C ≈ 1.63 倍**（同一系数可套全表）
- 查**全路径最窄处**：焊盘接入、过孔、端子，不是画得最宽那段

参考值（10°C 温升，1 oz）：外层 0.15mm→0.60A、0.25mm→0.87A、0.5mm→1.44A、1.0mm→2.38A；
内层对应 0.30A / 0.44A / 0.72A / 1.19A。

### 1.2 过孔

```
环宽 = (焊盘直径 − 孔径) / 2
  ≥0.15mm 宽松；0.10mm 常规下限附近；0.05mm 偏紧（要问厂）
载流：0.3mm 孔、25µm 镀铜 ≈ 1A（10°C）；大电流并联多个
```

### 1.3 缝合孔

没有统一标准，起点可按最高信号频率 **λ/20**；但**实务看"回流有没有断"**：
每个跨层信号，换层过孔旁 1–2mm 内应有地过孔。

### 1.4 丝印 / 线宽（工艺类，必须问厂，不当真理用）

| 项 | 常见下限 |
|---|---|
| 丝印线宽 / 字高 | 0.15 mm / 0.8 mm |
| 丝印距开窗 | ≥ 0.15 mm |
| 线宽·普通档 / 加严 / 精细 | 0.15 / 0.10 / 0.075 mm |

**验收看的是导出 Gerber 上的可读性**（字高、遮挡、正反方向、1 脚对应），不是源工程有没有字。

---

## 2. EasyEDA API：读写与核查

### 2.1 读（先列全，再下结论）

```javascript
// 叠层与类型（PLANE 是平面层，电源可能走这里）
const layers = await eda.pcb_Layer.getAllLayers();       // 看 type / name / id
const copper = await eda.pcb_Layer.getTheNumberOfCopperLayers();

// 图元（缺一类就可能误判）
const lines = await eda.pcb_PrimitiveLine.getAll();      // {primitiveId, net, layer, startX/Y, endX/Y, lineWidth}
const vias  = await eda.pcb_PrimitiveVia.getAll();       // {holeDiameter, diameter, net}
const pads  = await eda.pcb_PrimitivePad.getAll();
const pours = await eda.pcb_PrimitivePour.getAll();      // {net, layer}
const comps = await eda.pcb_PrimitiveComponent.getAll();

// 坐标为 mil：mm = mil × 0.0254
```

**识别器件不许看位号首字母**，用三个硬证据：
**焊盘间距**（1.25mm ≈ 49 mil 就是 1.25 连接器）、**引脚数**、**网络名**。

### 2.2 写（异步累积 + 一次提交）

```javascript
const obj = await eda.pcb_PrimitiveLine.get(id);
const a = obj.toAsync();
a.setState_LineWidth(16);          // 单位 mil
a.setState_Layer(2);
await a.done();                    // 提交到画布
const re = await eda.pcb_PrimitiveLine.get(id);   // 必须重读验证
```

### 2.3 保存与核验（顺序不能省）

```javascript
await eda.pcb_Document.save();     // 仅保存"当前活动文档"
```

**外部核验（PowerShell）**：

```powershell
# 改前
$f = "…\projects\<工程>\pcb\<板>.epcb2"
(Get-Item $f).LastWriteTime; (Get-FileHash $f -Algorithm MD5).Hash.Substring(0,16)
# save 后等 3 秒再查一次，mtime 与 MD5 都变才算落盘
```

**若 mtime 没变**：先确认活动标签是不是 PCB（`getSplitScreenTree` 看 `doctype==3` 且是当前页），
必要时先 `activateDocument` 再 save。

### 2.4 让用户看见改动（比报坐标有效）

```javascript
await eda.pcb_SelectControl.doSelectPrimitives([id]);          // 画布高亮
const img = await eda.dmt_EditorControl.getCurrentRenderedAreaImage();  // 返回 Blob
```

**渲染图可以用来做像素级证明**：改前改后各取一张，`ImageChops.difference` 算差异像素数。

---

## 3. DRC：三参数才有效

```javascript
// ❌ 不传参 → 返回 false，分不清"有错"还是"没跑"
await eda.pcb_Drc.check()

// ✅ 三参数
const res = await eda.pcb_Drc.check(strict, userInterface, includeVerboseError);
//   userInterface=false   不弹窗（脚本必用）
//   includeVerboseError=true  返回结构化违规列表
```

返回结构（节选）：

```
[ { name:"Clearance Error",
    list:[ { name:"SMD Pad to Track",
             list:[ { obj1:{typeName,suffix}, obj2:{...}, layer, pos:{x,y},
                      explanation:{param:{minDistance, shouldBe}},
                      objs:[id1,id2], globalIndex } ] } ] } ]
```

`suffix` 形如 `(VBAT): e4960` —— 直接看出网络与对象，比看图快。

**收敛策略（实测有效）**：违规 → 按其 `objs` 收窄相关网络线宽 → 重跑，直到 `total==0`
或剩下的确实与本次改动无关（用"收到最小值仍违规"来证明是布线本身问题）。

---

## 4. 八步审板流程（照顺序走，不许跳）

```
1. 列全图元类型 + 确认哪些层是 PLANE、平面属于哪个网络
2. 读叠层、板框尺寸、元件/焊盘/走线/过孔/铺铜数量
3. 算载流：最窄截面 × 铜厚 × 温升 → 对照实际电流
4. 算过孔：环宽、孔径、并联数量
5. 查回流：换层处有没有地过孔；平面有没有被 logo/挖空切断
6. 跑 DRC（三参数 + verbose），按网络分组统计
7. 图面：丝印可读、1 脚标记、正反方向
8. 出结论，分三档：【确定错】【需核实】【看着不好但合规】
```

**第 1、2 步不做，后面全是猜。**（实例：跳过第 1 步的"平面层"检查，直接判"5V 断线"。）

---

## 5. 已知坑清单（都亲身踩过）

| 坑 | 表现 | 正确做法 |
|---|---|---|
| 漏 PLANE 层 | 判"电源断线"，其实走平面 | 先看层类型，电源可能不走线 |
| 按位号猜器件 | 把 1.25 连接器当芯片 | 看焊盘间距/引脚数/网络 |
| 火线写盘 | `save()` true 但文件没变 | 查 mtime+MD5 |
| 活动标签不对 | PCB 保存静默失败 | 确认 `doctype==3` 且在活动页 |
| 批量改无快照 | 改坏无法还原 | 先 `eda_snapshot.py save` |
| 实验对象太小 | 0.2mm 短线改完看不见 | 选长、在顶层、显眼的线 |
| 层不对 | 改在底层，用户看顶层 | 报告里写清层名 |
| DRC 无参 | 返回 false 含义不明 | 三参数 + verbose |
| 只看返回值 | 以为成功，实际没发/没存 | 外部核验（文件、渲染、选中） |

---

## 6. 交付要求

报告里每条结论标来源：

```
【算的】IPC-2221：0.15mm/1oz/内层 → 0.30A（ΔT=10°C）
【读的】pcb_PrimitiveLine.getAll()：该网络 43 段，最窄 0.15mm（6 mil）
【跑的】DRC verbose：3 条 Track-to-Via，均在 Inner2，USB_P/USB_N
【核实的】文件 mtime 10:33:24、MD5 变 → 确实落盘
【工艺】0.13mm 线宽 → 需向板厂确认档位（非标准档）
```

**没有来源的句子，不许写成结论。**
