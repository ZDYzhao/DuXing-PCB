# -*- coding: utf-8 -*-
"""Project package: one folder per board, fixed sub-folders, human-reviewable.

Every design gets its own folder so a reviewer can check it without asking us
anything: datasheets, footprints, the explanation, simulation output and the
LCEDA project itself all sit together.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

SPEC = "规格"
DATASHEETS = "数据手册"
FOOTPRINTS = "元器件的封装和模型"
EXPLAIN = "工程解读"
SIMULATION = "仿真结果"
LCEDA = "嘉立创工程"

SUBDIRS = [SPEC, DATASHEETS, FOOTPRINTS, EXPLAIN, SIMULATION, LCEDA]


class PackageError(ValueError):
    pass


def create_project(root: str | Path, name: str, force: bool = False) -> Path:
    """Create <root>/<name>/ with the fixed sub-folders and a manifest."""
    if not name or any(ch in name for ch in "\\/:*?\"<>|"):
        raise PackageError("project name must be a valid folder name: %r" % name)
    project = Path(root) / name
    if project.exists() and any(project.iterdir()) and not force:
        raise PackageError("project folder already exists and is not empty: %s" % project)
    for sub in SUBDIRS:
        (project / sub).mkdir(parents=True, exist_ok=True)
    (project / EXPLAIN).mkdir(exist_ok=True)
    manifest = {
        "project": name,
        "created": date.today().isoformat(),
        "layout": SUBDIRS,
        "notes": {
            SPEC: "requirements.md / design.md / tasks.md（先定规格，再动手）",
            DATASHEETS: "每颗器件一个 PDF，命名 <位号>-<型号>.pdf",
            FOOTPRINTS: "封装与 3D 模型，命名 <位号>-<封装名>",
            EXPLAIN: "解读.md + 计算明细.csv（自动生成，可人工批注）",
            SIMULATION: "仿真输出的图、原始数据与结论",
            LCEDA: "嘉立创 EDA 工程原件（.eprj3 / .epro）",
        },
    }
    with (project / "manifest.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False, indent=2))
    readme = project / "README.md"
    if not readme.exists():
        content = ("# %s\n\n> 本目录结构由 duxing-pcb 生成，供人工核查。\n\n" % name
                   + "".join("- `%s/`\n" % s for s in SUBDIRS))
        with readme.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
    return project


def package_status(project: str | Path) -> dict:
    """Report what is still empty; used by the gate before submission."""
    project = Path(project)
    out = {}
    for sub in SUBDIRS:
        d = project / sub
        out[sub] = {"exists": d.is_dir(), "files": sum(1 for _ in d.rglob("*") if _.is_file()) if d.is_dir() else 0}
    return out
