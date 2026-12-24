# DuXing-PCB（方案 B 嵌套结构 · 固定命名与变量路由）

> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道 — 契约先行、数据手册精读与曲线数字化、自研 45° PathFinder 拓扑布线、零幻觉大模型仿真复核与全链路 Skill 调度。
> 版本号采用**单一真相源**管理（主包见 `duxing_pcb/__init__.py`，数据手册流水线见 `duxing_datasheet_pipeline.py` 内部 `__version__`），更新流水线时直接替换同名文件即可自动生效。

## 唯一 AI Skill 入口

- 主控 Skill：[`skills/duxing-pcb/SKILL.md`](skills/duxing-pcb/SKILL.md)
- 全目录文件调用地图：[`skills/duxing-pcb/ASSET_MAP.md`](skills/duxing-pcb/ASSET_MAP.md)
- 集成架构说明：[`docs/SKILL_INTEGRATION.md`](docs/SKILL_INTEGRATION.md)

## 快速开始（`PYTHONPATH=.` 开箱即跑）

```bash
pip install -e .
pip install -r requirements.txt

python -m unittest discover -s tests -v
python -m duxing_pcb skill-audit --root .
python -m duxing_pcb skill-audit --route datasheet
python -m duxing_pcb ds-validate --selftest
python -m duxing_pcb ds-handoff --pdf chip.pdf --part RS3236 --out ./out
python -m duxing_pcb sch-build --project-id <uuid> --from-plan ./out/RS3236_jlceda_plan.json --out sch-build.json
python -m duxing_pcb sim-export cases/case4-4layer-hs
python -m duxing_pcb gate cases/case1-end2end
python -m duxing_pcb probe-api --out cli-runtime-probe.json
```

## 许可

MIT · 见 [LICENSE](LICENSE)
