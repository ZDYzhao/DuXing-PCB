# EasyEDA Pro 官方 API 参考（全量导出）

来源：本机 `lceda-pro doc api` / `doc format`（客户端 4.1.123.e61f456f），2026-12-24 导出。

| 路径 | 内容 |
|---|---|
| `INDEX.md` | 一份总索引：728 个 API 类型 + 199 个 format 类型 |
| `api/<Type>.json` | 类型详情：title / remarks / methods（含参数与示例） |
| `api/<Type>/<method>.json` | 单个方法详情：params、returns、remarks、example |
| `format/<Type>.json` | 设计文件格式（.eprj3）类型参考 |
| `index.json` | 机读索引 |

同目录还附三份官方说明（见仓库 docs/easyeda-cli/）：cli-for-ai.md、easyeda-cli.md、easyeda-format.md。

## 怎么查

```powershell
lceda-pro doc api --search <关键词>
lceda-pro doc api --class-name <Type> --method-name <method>
```

读 JSON 时先看 `value.remarks`——坑大多写在那里（例如「写入异步生效，需 waitForPersistReady」）。