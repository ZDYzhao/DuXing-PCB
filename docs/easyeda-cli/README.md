# 嘉立创 EDA Pro 命令行客户端（lceda-pro）

> 本目录是**官方文档的副本**（来自 `C:/Program Files/lceda-pro/docs/`，客户端版本 4.1.123），
> 加上我们这边实测可用的命令速查。**命令以 `--help` 为准**，文档会过期。

## 它是什么

- 嘉立创 EDA 专业版**桌面客户端内置**的 CLI，同时起一个本地 bridge 服务；
- 国内版可执行文件：`lceda-pro`（国际版 `easyeda-pro`）；同一个二进制既开 GUI 也服务 CLI；
- **要求 v4.1.70+**，本机版本 4.1.123.e61f456f；**网页版不支持**；
- 不需要单独安装，装客户端就有；下载：https://easyeda.com/page/download

## 本机位置

```
C:/Program Files/lceda-pro/lceda-pro.exe      ← 222 MB（主程序）
C:/Program Files/lceda-pro/docs/               ← 官方文档三份
   ├── cli-for-ai.md        （写给 AI 的：怎么发现命令）
   ├── easyeda-cli.md       （写给人的：概念与约定）
   └── easyeda-format.md    （.eprj3 文件格式）
整套安装约 1.04 GB（含客户端本体）
```

## 官方文档副本（本目录）

| 文件 | 内容 |
|---|---|
| [cli-for-ai.md](cli-for-ai.md) | 给 AI 的：三级帮助发现法（--help / --search / 子命令 --help）、硬事实、响应契约 |
| [easyeda-cli.md](easyeda-cli.md) | 中英双语：CLI 概念、安装、session、bridge |
| [easyeda-format.md](easyeda-format.md) | .eprj3 工程文件格式 |

## 常用命令速查（我们实测用过的）

```powershell
lceda-pro --help                 # 顶级命令表（注意 PowerShell 抓不到 stdout，见下）
lceda-pro --search netlist       # 按关键词找命令
lceda-pro doctor                 # 探桥：{"ok":true,"value":{"connected":true,...}}
lceda-pro session list           # 列所有会话（每个编辑窗口一个 session）
lceda-pro open --headless        # 开无头会话（不弹窗口），拿 session id
lceda-pro open --path X.eprj3    # 打开工程（磁盘与编辑器双向同步）
lceda-pro invoke --session <id> --code-file script.js --timeout 180000
lceda-pro doc api --search <kw>                    # 搜 API
lceda-pro doc api --class-name X --method-name Y   # 看方法签名（必读）
lceda-pro session close <id> --destroy            # 关会话并关窗口
lceda-pro session list                            # 确认已关
```

### 三条硬规矩（踩过坑）

1. **PowerShell 抓不到它的 stdout**：`$x = & lceda-pro --help` 是空的。
   要用 `lceda-pro --help | Out-String` 或 `Start-Process -RedirectStandardOutput`。
2. **`invoke` 返回 ok:true 只代表代码跑了**，不代表业务成功——代码里要自己 throw。
   大段代码走 `--code-file`（Windows 命令行上限 ~32 KB）。
3. **API 有两个层**：画布层（要前端打开图页）和**源数据层**（`sch_Source*` / `pcb_*`，不需要 UI，官方推荐 CLI 用这层）。

## 看 API 文档（最重要的一条）

```powershell
lceda-pro doc api --search 'SourcePrimitive'                   # 找类
lceda-pro doc api --class-name SCH_SourcePrimitiveComponent    # 看类的方法
lceda-pro doc api --class-name SCH_SourcePin --method-name getGeometry
```

返回的 JSON 里 `value.params` 是参数表、`value.remarks` 是注意事项（通常藏着坑，比如"写入异步生效"）。

## 我们这边的封装

`duxing_pcb/eda.py` —— `open_project(headless=True)` / `invoke(session, code)` / `close(session)`，
统一 JSON 解析与超时。查 API 用 `duxing_pcb` 仓库里的用法，见 `docs/HANDOVER.md` §5。

## 想拷走整份 CLI？

把 `C:/Program Files/lceda-pro/` 整个目录拷走（1.04 GB，含客户端本体）；
或让对方装官方客户端（CLI 内置，免安装）。**CLI 不能单独运行**，必须带客户端本体。
