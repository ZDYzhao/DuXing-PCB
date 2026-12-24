# DuXing-PCB 集成说明（固定文件名 + 变量动态路由）

## 1 目录与命名约定（方案 B 嵌套结构）

```text
DuXing-PCB/
├── duxing_datasheet_pipeline.py         # 外层固定文件名权威源（版本号只记在文件内 __version__）
├── archive/                             # 历史带版本号快照与旧副本统一归档目录
├── batch*_verified/                     # 真实 PDF 实跑验证基线目录
├── *_real_run_log.md                    # 历史实跑基线日志
└── duxing_pcb/                          # 本项目完整仓库根目录（方案 B）
    ├── README.md / pyproject.toml / requirements.txt / LICENSE / .gitignore / .gitattributes
    ├── 0-README..4-pcb-eda-review-SKILL*.md
    ├── duxing_pcb/                      # Python 核心包（含固定名 duxing_datasheet_pipeline.py 与 js/probe.js）
    ├── skills/duxing-pcb/               # SKILL.md + ASSET_MAP.md
    ├── rules/catalog.json               # 57 条机读规则（含 DS-1..DS-6）
    ├── docs/                            # 全部规范、决策与集成说明（含本文件 SKILL_INTEGRATION.md）
    └── tests/                           # 单元测试、对抗测试与覆盖率守卫
```

## 2 单一版本真相源与热替换机制

1. **文件名永不带版本号**：当前生效的数据手册解析引擎固定命名为 `duxing_datasheet_pipeline.py`，集成说明固定命名为 `docs/SKILL_INTEGRATION.md`。
2. **版本号仅存于文件内部变量**：
   - 主包版本号唯一存放于 `duxing_pcb/__init__.py`（`__version__`），`pyproject.toml` 通过 `dynamic = ["version"]` 自动读取。
   - 数据手册流水线版本号唯一存放于 `duxing_datasheet_pipeline.py`（`__version__`），`duxing_pcb/datasheet.py` 通过 `PIPELINE_FILENAME` 常量路由加载并由 `get_pipeline_version()` / `get_pipeline_info()` 在运行时动态读取。
3. **升级方式**：日后发布任意新版本流水线时，**直接覆盖替换 `duxing_datasheet_pipeline.py` 原文件**，全仓库（CLI、Gate、SimPack、Skill 路由、规则目录、文档、测试）均无需任何连锁改名。

## 3 本机复跑与验真命令

```powershell
cd <你的云盘同步路径>\DuXing-PCB\duxing_pcb
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = $PWD
python -m unittest discover -s tests -v
python -m duxing_pcb skill-audit --root .
python -m duxing_pcb ds-validate --selftest
```
