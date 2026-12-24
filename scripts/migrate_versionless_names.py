#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-contained, zero-destructive atomic migration script for DuXing-PCB.

Design guarantees (v2.0.0):
  1. Strictly self-contained inside the project root (never reads/writes outer parent dirs).
  2. Project root folder name is arbitrary (discovered dynamically via duxing_pcb/__init__.py).
  3. --help / invalid args short-circuit before touching the filesystem.
  4. Default mode is --dry-run (0 disk mutations); pass --apply to execute.
  5. Full lossless backup into <repo_root>/archive/pre_versionless_<ts>/ before any write.
  6. Atomic writes (same-dir temp file + size check + os.replace, UTF-8 no BOM, LF).
  7. Idempotent & hermetic --selftest (tested under a renamed custom root folder).
"""
from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__version__ = "2.0.0"

_WRITE_GUARD_ROOT: Optional[Path] = None

IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".crawl_cache",
    "archive",
    ".tmp",
}

ACTIVE_VERSION_RE = re.compile(
    r"(?:^|[-_.])v\d+\.\d+\.\d+(?:[-_.]|$)|-20\d{6}(?=\.)"
)

SKILL_DOC_RENAMES = [
    ("1-内置脚本指令SKILL-20261019.md", "1-内置脚本指令SKILL.md"),
    ("2-pcbSKILL-20261027.md", "2-pcbSKILL.md"),
    ("3-pcbSKILL-20261101.md", "3-pcbSKILL.md"),
    ("4-pcb-eda-review-SKILL-20261114.md", "4-pcb-eda-review-SKILL.md"),
]

OUTER_ONLY_REGISTRY_PATHS = [
    "batch*_verified/*",
    "*_real_run_log.md",
    "DuXing-PCB-v1.1.0-full.zip",
    "DuXing-PCB-v1.1.0-light.zip",
]

MOJIBAKE_FIXES = [
    ("\u00f0\u009f\u0093\u008a", "\U0001f4ca"),
    ("\u00f0\u009f\u0094\u008d", "\U0001f50d"),
    ("\u00f0\u0178\u201c\u0160", "\U0001f4ca"),
    ("\u00f0\u0178\u201d\u008d", "\U0001f50d"),
]

CLEAN_END_CHARS = (
    "。", "）", ")", ".", "`", "」", "]", "!", "！", "—", "-", "?", "？", "”", '"',
)


def discover_repo_root(hint: Optional[Path] = None) -> Path:
    """Locate project root containing duxing_pcb/__init__.py regardless of root folder name."""
    candidates: List[Path] = []
    if hint is not None:
        h = hint.resolve()
        candidates.extend([h, h.parent])
    else:
        here = Path(__file__).resolve()
        candidates.extend([here.parent, here.parent.parent, Path.cwd().resolve()])
    for c in candidates:
        if (c / "duxing_pcb" / "__init__.py").is_file():
            return c
    raise FileNotFoundError(
        "Cannot locate project root containing duxing_pcb/__init__.py from %s"        % (hint or Path(__file__).resolve())
    )


def _assert_write_allowed(target: Path) -> None:
    if _WRITE_GUARD_ROOT is None:
        return
    resolved_target = target.resolve()
    resolved_guard = _WRITE_GUARD_ROOT.resolve()
    try:
        resolved_target.relative_to(resolved_guard)
    except ValueError:
        raise AssertionError(
            "Write guard blocked path outside repo root: %s (guard=%s)"
            % (resolved_target, resolved_guard)
        )


def _atomic_write_text(path: Path, text: str) -> None:
    _assert_write_allowed(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    data = normalized.encode("utf-8")
    if len(data) == 0:
        raise ValueError("Refusing to write 0-byte file: %s" % path)
    fd, tmp_name = tempfile.mkstemp(prefix=".mig_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if tmp_path.stat().st_size != len(data):
            raise IOError("Short write detected for %s" % path)
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _read_text_utf8(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _safe_move_to_archive(src: Path, archive_dir: Path, dst_name: Optional[str] = None) -> Path:
    _assert_write_allowed(src)
    archive_dir.mkdir(parents=True, exist_ok=True)
    name = dst_name or src.name
    dst = archive_dir / name
    _assert_write_allowed(dst)
    if dst.exists():
        if src.is_file() and dst.is_file() and _file_sha256(src) == _file_sha256(dst):
            src.unlink()
            return dst
        stem, suf, idx = dst.stem, dst.suffix, 1
        while (archive_dir / ("%s_dup%d%s" % (stem, idx, suf))).exists():
            idx += 1
        dst = archive_dir / ("%s_dup%d%s" % (stem, idx, suf))
        _assert_write_allowed(dst)
    shutil.move(str(src), str(dst))
    return dst


def _backup_item(src: Path, repo_root: Path, backup_root: Path) -> None:
    if not src.exists():
        return
    rel = src.relative_to(repo_root)
    dst = backup_root / rel
    _assert_write_allowed(dst)
    if dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(str(src), str(dst))
    else:
        shutil.copy2(str(src), str(dst))


def _fix_mojibake(text: str) -> str:
    out = text
    for bad, good in MOJIBAKE_FIXES:
        out = out.replace(bad, good)
    return out


def _demote_md_headings(text: str, levels: int = 2) -> str:
    lines = []
    in_fence = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        if not in_fence and re.match(r"^#{1,6}\s", line):
            m = re.match(r"^(#{1,6})(\s.*)$", line)
            if m:
                lines.append("#" * min(6, len(m.group(1)) + levels) + m.group(2))
                continue
        lines.append(line)
    return "\n".join(lines)


def _annotate_truncation(text: str, orig_name: str) -> str:
    stripped = text.rstrip()
    if not stripped:
        return text
    last_line = stripped.splitlines()[-1].rstrip()
    if not last_line.endswith(CLEAN_END_CHARS):
        note = (
            "\n\n> [原件截断待补：历史原文件 `%s` 在末尾处不完整，"
            "原件已无损归档至 `archive/`，请对照 git 历史核补，本迁移脚本未作推测补写]"
            % orig_name
        )
        return stripped + note + "\n"
    return stripped + "\n"


def _build_merged_audit_fixes(v11_text: Optional[str], v10_text: Optional[str]) -> str:
    versions: List[str] = []
    sections: List[str] = []
    if v11_text is not None:
        versions.append("1.1.0")
        body11 = _annotate_truncation(_fix_mojibake(v11_text), "AUDIT-FIXES-v1.1.0.md")
        sections.append("## v1.1.0\n\n" + _demote_md_headings(body11, levels=2).strip())
    if v10_text is not None:
        versions.append("1.0.0")
        body10 = _annotate_truncation(_fix_mojibake(v10_text), "AUDIT-FIXES-v1.0.0.md")
        sections.append("## v1.0.0\n\n" + _demote_md_headings(body10, levels=2).strip())
    latest = versions[0] if versions else "1.1.0"
    ver_yaml = "\n".join('  - "%s"' % v for v in versions)
    header = (
        "---\n"
        "document: audit_fixes\n"
        'version: "%s"\n'
        "versions:\n"
        "%s\n"
        "---\n\n"
        "# DuXing-PCB 缺陷核查与版本交付审计记录\n\n"
        "> 本文件合并原 `docs/AUDIT-FIXES-v1.1.0.md` 与 `docs/AUDIT-FIXES-v1.0.0.md`"
        "（原件均已无损归档至 `archive/`）。各版本独立验收口径与置信卡按版本分节保留，不混算总分。\n\n"
    ) % (latest, ver_yaml)
    return header + "\n\n---\n\n".join(sections) + "\n"


def _patch_datasheet_py(src: str) -> Tuple[str, bool]:
    """Enforce strict self-containment: never scan parent dirs outside project root."""
    new_src = src
    new_src = new_src.replace(
        "for lvl in (1, 2):",
        "for lvl in (1,):  # self-contained: never escape project root",
    )
    new_src = new_src.replace(
        "2. Fixed filename in repo root / parent workspace (`duxing_datasheet_pipeline.py`)",
        "2. Fixed filename in project root (`duxing_datasheet_pipeline.py`, never escapes project root)",
    )
    new_src = new_src.replace(
        "not found in duxing_pcb/ or repo/parent root",
        "not found in duxing_pcb/ or project root",
    )
    changed = new_src != src
    if changed:
        ast.parse(new_src, filename="datasheet.py", feature_version=(3, 8))
    return new_src, changed


def _patch_integration_test_py(src: str) -> Tuple[str, bool]:
    """Align candidate-discovery tests to strict self-containment (inside repo root)."""
    new_src = src
    new_src = new_src.replace(
        '(root / "duxing_datasheet_pipeline_v9.1.0.py")',
        '(repo / "duxing_datasheet_pipeline_v9.1.0.py")',
    )
    new_src = new_src.replace(
        '(root / "duxing_datasheet_pipeline.py")',
        '(repo / "duxing_datasheet_pipeline.py")',
    )
    new_src = new_src.replace(
        '(root / "duxing_datasheet_pipeline_v8.1.0.py")',
        '(repo / "duxing_datasheet_pipeline_v8.1.0.py")',
    )
    new_src = new_src.replace(
        '(root / "duxing_datasheet_pipeline_v8.2.0.py")',
        '(repo / "duxing_datasheet_pipeline_v8.2.0.py")',
    )
    new_src = new_src.replace(
        '(root / "duxing_datasheet_pipeline_v9.0.1.py")',
        '(repo / "duxing_datasheet_pipeline_v9.0.1.py")',
    )
    changed = new_src != src
    if changed:
        ast.parse(new_src, filename="test_datasheet_pipeline_integration.py", feature_version=(3, 8))
    return new_src, changed


def _patch_skill_index_source(src: str) -> Tuple[str, bool]:
    new_src = src
    for old_name, new_name in SKILL_DOC_RENAMES:
        new_src = new_src.replace('"%s"' % old_name, '"%s"' % new_name)

    merged_audit_entry = (
        '    {"path": "docs/AUDIT-FIXES.md", "role": "changelog", "call_mode": "read_on_demand",\n'
        '     "tasks": ["audit", "route", "sim"], "invoked_via": "历史审计记录（按版本分节保留独立置信卡）",\n'
        '     "summary": "合并版缺陷核查与版本交付审计记录（版本记于内部 YAML 元数据）"},\n'
    )
    audit_pair_re = re.compile(
        r'[ \t]*\{"path":\s*"docs/AUDIT-FIXES-v1\.1\.0\.md"[^\n]*\n'
        r'[ \t]*"tasks":[^\n]*\n'
        r'[ \t]*\{"path":\s*"docs/AUDIT-FIXES-v1\.0\.0\.md"[^\n]*\n'
        r'[ \t]*"tasks":[^\n]*\n',
        re.M,
    )
    if audit_pair_re.search(new_src):
        new_src = audit_pair_re.sub(merged_audit_entry, new_src, count=1)
    else:
        single_11 = re.compile(r'[ \t]*\{"path":\s*"docs/AUDIT-FIXES-v1\.1\.0\.md".*?\},\n', re.S)
        single_10 = re.compile(r'[ \t]*\{"path":\s*"docs/AUDIT-FIXES-v1\.0\.0\.md".*?\},\n', re.S)
        if single_11.search(new_src):
            new_src = single_11.sub(merged_audit_entry, new_src, count=1)
            new_src = single_10.sub("", new_src, count=1)

    # Remove outer-directory entries so repo is strictly self-contained
    for outer_pat in OUTER_ONLY_REGISTRY_PATHS:
        o_re = re.compile(r'[ \t]*\{"path":\s*"%s".*?\},\n' % re.escape(outer_pat), re.S)
        new_src = o_re.sub("", new_src)

    # Register scripts/*.py so self-contained scripts pass skill-audit
    if '"scripts/*.py"' not in new_src:
        anchor = '"path": "tests/test_*.py"'
        idx = new_src.find(anchor)
        if idx != -1:
            line_start = new_src.rfind("\n", 0, idx) + 1
            scripts_entry = (
                '    {"path": "scripts/*.py", "role": "maintenance_script", "call_mode": "direct_cli",\n'
                '     "tasks": ["audit"], "invoked_via": "python scripts/migrate_versionless_names.py",\n'
                '     "summary": "项目内自包含维护与无版本号迁移脚本"},\n'
            )
            new_src = new_src[:line_start] + scripts_entry + new_src[line_start:]

    changed = new_src != src
    if changed:
        ast.parse(new_src, filename="skill_index.py", feature_version=(3, 8))
    return new_src, changed


def _patch_markdown_refs(src: str) -> Tuple[str, bool]:
    new_src = src
    for old_name, new_name in SKILL_DOC_RENAMES:
        new_src = new_src.replace(old_name, new_name)

    new_src = new_src.replace(
        "`docs/AUDIT-FIXES-v1.1.0.md`、`docs/AUDIT-FIXES-v1.0.0.md`",
        "`docs/AUDIT-FIXES.md`",
    )
    new_src = new_src.replace("docs/AUDIT-FIXES-v1.1.0.md", "docs/AUDIT-FIXES.md")
    new_src = new_src.replace("docs/AUDIT-FIXES-v1.0.0.md", "docs/AUDIT-FIXES.md")

    # Remove outer-directory references
    new_src = new_src.replace("、`batch*_verified/*`、`*_real_run_log.md`", "")
    new_src = new_src.replace("、`DuXing-PCB-v1.1.0-full.zip`、`DuXing-PCB-v1.1.0-light.zip`", "")
    new_src = new_src.replace("DuXing-PCB/duxing_pcb/", "<project_root>/")
    new_src = new_src.replace("DuXing-PCB\\duxing_pcb", "<project_root>")
    if "`tests/test_*.py`" in new_src and "`scripts/*.py`" not in new_src:
        new_src = new_src.replace("`tests/test_*.py`", "`scripts/*.py`、`tests/test_*.py`")
    return new_src, (new_src != src)


def _patch_test_skill_coverage(src: str) -> Tuple[str, bool]:
    new_src = src
    if not new_src.startswith("from __future__ import annotations"):
        new_src = "from __future__ import annotations\n\n" + new_src

    guard_lines = [
        "",
        "    def test_active_filenames_have_no_version_or_date_suffixes(self):",
        "        import re as _re",
        "        pat = _re.compile(r\"(?:^|[-_.])v\\d+\\.\\d+\\.\\d+(?:[-_.]|$)|-20\\d{6}(?=\\.)\")",
        "        ignore_dirs = {\".git\", \"__pycache__\", \".venv\", \"venv\", \".pytest_cache\", \".crawl_cache\", \"archive\", \".tmp\"}",
        "        bad = []",
        "        for p in sorted(ROOT.rglob(\"*\")):",
        "            rel_parts = p.relative_to(ROOT).parts",
        "            if any(pt in ignore_dirs for pt in rel_parts):",
        "                continue",
        "            if pat.search(p.name):",
        "                bad.append(p.relative_to(ROOT).as_posix())",
        "        self.assertEqual(bad, [], f\"Active versioned/dated filenames found: {bad}\")",
        "        audit_doc = ROOT / \"docs\" / \"AUDIT-FIXES.md\"",
        "        if audit_doc.is_file():",
        "            txt = audit_doc.read_text(encoding=\"utf-8\")",
        "            self.assertTrue(txt.startswith(\"---\\n\"), \"docs/AUDIT-FIXES.md missing YAML frontmatter\")",
        "            self.assertIn(\"version:\", txt.split(\"\\n---\\n\", 1)[0])",
        "",
    ]
    guard_method = "\n".join(guard_lines)

    if "def test_active_filenames_have_no_version_or_date_suffixes" not in new_src:
        marker = '\nif __name__ == "__main__":'
        if marker in new_src:
            new_src = new_src.replace(marker, guard_method + marker, 1)
        else:
            new_src = new_src.rstrip() + "\n" + guard_method

    changed = new_src != src
    if changed:
        ast.parse(new_src, filename="test_skill_coverage.py", feature_version=(3, 8))
    return new_src, changed


def _regenerate_asset_map(skill_index_path: Path, asset_map_path: Path) -> bool:
    spec = importlib.util.spec_from_file_location("_mig_skill_index", str(skill_index_path))
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load skill_index.py from %s" % skill_index_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rendered = mod.render_asset_map_md()
    existing = _read_text_utf8(asset_map_path) if asset_map_path.is_file() else ""
    if rendered == existing:
        return False
    _atomic_write_text(asset_map_path, rendered)
    return True


def scan_versioned_active_paths(repo_root: Path) -> List[str]:
    bad: List[str] = []
    for p in sorted(repo_root.rglob("*")):
        rel_parts = p.relative_to(repo_root).parts
        if any(pt in IGNORE_DIRS for pt in rel_parts):
            continue
        if ACTIVE_VERSION_RE.search(p.name):
            bad.append(p.relative_to(repo_root).as_posix())
    return bad


def run_migration(repo_root: Path, apply: bool = False) -> Dict[str, Any]:
    repo_root = repo_root.resolve()
    archive_dir = repo_root / "archive"
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = archive_dir / ("pre_versionless_%s" % ts)

    actions: List[Dict[str, str]] = []
    skipped: List[str] = []
    warnings: List[str] = []

    def record(kind: str, detail: str) -> None:
        actions.append({"action": kind, "detail": detail})

    # 1. Merge docs/AUDIT-FIXES-v1.1.0.md + v1.0.0.md -> docs/AUDIT-FIXES.md
    docs_dir = repo_root / "docs"
    a11 = docs_dir / "AUDIT-FIXES-v1.1.0.md"
    a10 = docs_dir / "AUDIT-FIXES-v1.0.0.md"
    a_merged = docs_dir / "AUDIT-FIXES.md"
    if a11.is_file() or a10.is_file():
        record("merge_audit_docs", "docs/AUDIT-FIXES-v1.1.0.md + v1.0.0.md -> docs/AUDIT-FIXES.md (originals -> archive/)")
        if apply:
            v11_txt = _read_text_utf8(a11) if a11.is_file() else None
            v10_txt = _read_text_utf8(a10) if a10.is_file() else None
            if a11.is_file():
                _backup_item(a11, repo_root, backup_root)
            if a10.is_file():
                _backup_item(a10, repo_root, backup_root)
            _atomic_write_text(a_merged, _build_merged_audit_fixes(v11_txt, v10_txt))
            if a11.is_file():
                _safe_move_to_archive(a11, archive_dir, "AUDIT-FIXES-v1.1.0.md")
            if a10.is_file():
                _safe_move_to_archive(a10, archive_dir, "AUDIT-FIXES-v1.0.0.md")
    elif a_merged.is_file():
        skipped.append("docs/AUDIT-FIXES.md (already merged)")

    # 2. Rename 4 dated reference SKILL docs
    for old_name, new_name in SKILL_DOC_RENAMES:
        src_doc = repo_root / old_name
        dst_doc = repo_root / new_name
        if src_doc.is_file():
            txt = _read_text_utf8(src_doc)
            if "version:" not in txt[:1200]:
                warnings.append("%s missing internal version metadata" % old_name)
            record("rename_skill_doc", "%s -> %s" % (old_name, new_name))
            if apply:
                _backup_item(src_doc, repo_root, backup_root)
                _assert_write_allowed(dst_doc)
                shutil.move(str(src_doc), str(dst_doc))
        elif dst_doc.is_file():
            skipped.append("%s (already renamed)" % new_name)

    # 3. Enforce strict self-containment in duxing_pcb/datasheet.py
    ds_path = repo_root / "duxing_pcb" / "datasheet.py"
    if ds_path.is_file():
        ds_old = _read_text_utf8(ds_path)
        ds_new, ds_chg = _patch_datasheet_py(ds_old)
        if ds_chg:
            record("patch_py", "duxing_pcb/datasheet.py (strict self-containment: never scan outer parent dirs)")
            if apply:
                _backup_item(ds_path, repo_root, backup_root)
                _atomic_write_text(ds_path, ds_new)
        else:
            skipped.append("duxing_pcb/datasheet.py (already self-contained)")

    # 4. Align tests/test_datasheet_pipeline_integration.py to self-containment
    it_path = repo_root / "tests" / "test_datasheet_pipeline_integration.py"
    if it_path.is_file():
        it_old = _read_text_utf8(it_path)
        it_new, it_chg = _patch_integration_test_py(it_old)
        if it_chg:
            record("patch_test", "tests/test_datasheet_pipeline_integration.py (align discovery tests to repo root)")
            if apply:
                _backup_item(it_path, repo_root, backup_root)
                _atomic_write_text(it_path, it_new)
        else:
            skipped.append("tests/test_datasheet_pipeline_integration.py (already aligned)")

    # 5. Update duxing_pcb/skill_index.py + mechanically regenerate ASSET_MAP.md
    si_path = repo_root / "duxing_pcb" / "skill_index.py"
    am_path = repo_root / "skills" / "duxing-pcb" / "ASSET_MAP.md"
    if si_path.is_file():
        si_old = _read_text_utf8(si_path)
        si_new, si_chg = _patch_skill_index_source(si_old)
        if si_chg:
            record("patch_py", "duxing_pcb/skill_index.py (sync paths, add scripts/*.py, drop outer-dir entries)")
            if apply:
                _backup_item(si_path, repo_root, backup_root)
                _atomic_write_text(si_path, si_new)
        else:
            skipped.append("duxing_pcb/skill_index.py (already synced)")

        if apply:
            if am_path.is_file():
                _backup_item(am_path, repo_root, backup_root)
            if _regenerate_asset_map(si_path, am_path):
                record("regen_asset_map", "skills/duxing-pcb/ASSET_MAP.md (regenerated from skill_index.py)")
            else:
                skipped.append("skills/duxing-pcb/ASSET_MAP.md (already up to date)")
        elif si_chg:
            record("regen_asset_map", "skills/duxing-pcb/ASSET_MAP.md (will regenerate from skill_index.py)")

    # 6. Update Markdown cross-references inside repo
    for rel_md in (
        Path("skills") / "duxing-pcb" / "SKILL.md",
        Path("0-README-四份怎么配合用.md"),
        Path("docs") / "SKILL_INTEGRATION.md",
    ):
        md_path = repo_root / rel_md
        if md_path.is_file():
            old_md = _read_text_utf8(md_path)
            new_md, md_chg = _patch_markdown_refs(old_md)
            if md_chg:
                record("patch_md", rel_md.as_posix())
                if apply:
                    _backup_item(md_path, repo_root, backup_root)
                    _atomic_write_text(md_path, new_md)
            else:
                skipped.append("%s (already synced)" % rel_md.as_posix())

    # 7. Update tests/test_skill_coverage.py with versionless filename guard
    tc_path = repo_root / "tests" / "test_skill_coverage.py"
    if tc_path.is_file():
        tc_old = _read_text_utf8(tc_path)
        tc_new, tc_chg = _patch_test_skill_coverage(tc_old)
        if tc_chg:
            record("patch_test", "tests/test_skill_coverage.py (+active versionless filename guard)")
            if apply:
                _backup_item(tc_path, repo_root, backup_root)
                _atomic_write_text(tc_path, tc_new)
        else:
            skipped.append("tests/test_skill_coverage.py (already has guard)")

    return {
        "mode": "apply" if apply else "dry-run",
        "repo_root": str(repo_root),
        "backup_root": str(backup_root) if (apply and backup_root.exists()) else None,
        "actions_count": len(actions),
        "actions": actions,
        "skipped": skipped,
        "warnings": warnings,
        "remaining_versioned_active_paths": scan_versioned_active_paths(repo_root),
    }


def run_repo_verification(repo_root: Path) -> Tuple[bool, List[Dict[str, Any]]]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(repo_root)
    cmds = [
        ("unittest", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("skill-audit", [sys.executable, "-m", "duxing_pcb", "skill-audit", "--root", "."]),
        ("ds-validate", [sys.executable, "-m", "duxing_pcb", "ds-validate", "--selftest"]),
    ]
    results: List[Dict[str, Any]] = []
    all_ok = True
    for label, cmd in cmds:
        proc = subprocess.run(
            cmd, cwd=str(repo_root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
        )
        ok = proc.returncode == 0
        if not ok:
            all_ok = False
        results.append({
            "name": label,
            "rc": proc.returncode,
            "ok": ok,
            "stdout_tail": "\n".join((proc.stdout or "").splitlines()[-12:]),
            "stderr_tail": "\n".join((proc.stderr or "").splitlines()[-12:]),
        })
    return all_ok, results


def _create_synthetic_repo(repo_root: Path) -> None:
    pkg = repo_root / "duxing_pcb"
    docs = repo_root / "docs"
    skills = repo_root / "skills" / "duxing-pcb"
    tests = repo_root / "tests"
    scripts = repo_root / "scripts"
    for d in (pkg, docs, skills, tests, scripts):
        d.mkdir(parents=True, exist_ok=True)

    _atomic_write_text(pkg / "__init__.py", '__version__ = "1.3.0"\n')
    _atomic_write_text(scripts / "migrate_versionless_names.py", '__version__ = "2.0.0"\n')
    _atomic_write_text(
        pkg / "datasheet.py",
        "from __future__ import annotations\n"
        "from pathlib import Path\n"
        "PIPELINE_FILENAME = \"duxing_datasheet_pipeline.py\"\n"
        "def _discover_pipeline_candidates(pkg_dir=None):\n"
        "    base = Path(pkg_dir) if pkg_dir is not None else Path(__file__).resolve().parent\n"
        "    candidates = [base / PIPELINE_FILENAME]\n"
        "    search_dirs = []\n"
        "    for lvl in (1, 2):\n"
        "        if len(base.parents) >= lvl:\n"
        "            search_dirs.append(base.parents[lvl - 1])\n"
        "    for d in search_dirs:\n"
        "        candidates.append(d / PIPELINE_FILENAME)\n"
        "    return candidates\n",
    )
    _atomic_write_text(
        docs / "AUDIT-FIXES-v1.0.0.md",
        "# DuXing-PCB v1.0.0\n\n\u00f0\u009f\u0093\u008a 置信卡：A 18/20\n\u00f0\u009f\u0094\u008d 核验：需本机桌面端/人",
    )
    _atomic_write_text(
        docs / "AUDIT-FIXES-v1.1.0.md",
        "# DuXing-PCB v1.1.0\n\n\u00f0\u009f\u0093\u008a 置信卡：A 19/20\n\u00f0\u009f\u0094\u008d 核验：L3b 场求解明标「",
    )
    _atomic_write_text(docs / "SKILL_INTEGRATION.md", "# 集成\nDuXing-PCB/duxing_pcb/\n")
    _atomic_write_text(
        repo_root / "0-README-四份怎么配合用.md",
        "| 1 | `1-内置脚本指令SKILL-20261019.md` |\n"
        "| 4 | `4-pcb-eda-review-SKILL-20261114.md` |\n",
    )
    for idx, (old_name, _) in enumerate(SKILL_DOC_RENAMES, start=1):
        _atomic_write_text(
            repo_root / old_name,
            '---\nname: ref-%d\nmetadata:\n  version: "2026.10.%02d.1"\n---\n# Ref %d\n' % (idx, idx, idx),
        )
    _atomic_write_text(
        skills / "SKILL.md",
        "---\nname: duxing-pcb\n---\n"
        "- `duxing_datasheet_pipeline.py`、`batch*_verified/*`、`*_real_run_log.md`\n"
        "- `docs/AUDIT-FIXES-v1.1.0.md`、`docs/AUDIT-FIXES-v1.0.0.md`\n"
        "- `tests/test_*.py`\n"
        "- `archive/*`、`DuXing-PCB-v1.1.0-full.zip`、`DuXing-PCB-v1.1.0-light.zip`\n",
    )
    si_lines = [
        "from __future__ import annotations",
        "ASSET_REGISTRY = [",
        '    {"path": "skills/duxing-pcb/SKILL.md", "role": "entry", "call_mode": "read_on_demand", "tasks": ["all"], "invoked_via": "e", "summary": "e"},',
        '    {"path": "docs/AUDIT-FIXES-v1.1.0.md", "role": "changelog", "call_mode": "read_on_demand", "tasks": ["audit", "route", "sim"], "invoked_via": "a", "summary": "a"},',
        '    {"path": "docs/AUDIT-FIXES-v1.0.0.md", "role": "changelog", "call_mode": "read_on_demand", "tasks": ["audit"], "invoked_via": "a", "summary": "a"},',
        '    {"path": "4-pcb-eda-review-SKILL-20261114.md", "role": "ref", "call_mode": "read_on_demand", "tasks": ["eda"], "invoked_via": "r", "summary": "r"},',
        '    {"path": "batch*_verified/*", "role": "ev", "call_mode": "read_on_demand", "tasks": ["audit"], "invoked_via": "b", "summary": "b"},',
        '    {"path": "*_real_run_log.md", "role": "ev", "call_mode": "read_on_demand", "tasks": ["audit"], "invoked_via": "l", "summary": "l"},',
        '    {"path": "DuXing-PCB-v1.1.0-full.zip", "role": "arc", "call_mode": "archive_snapshot", "tasks": ["legacy"], "invoked_via": "z", "summary": "z"},',
        '    {"path": "DuXing-PCB-v1.1.0-light.zip", "role": "arc", "call_mode": "archive_snapshot", "tasks": ["legacy"], "invoked_via": "z", "summary": "z"},',
        '    {"path": "tests/test_*.py", "role": "test", "call_mode": "direct_cli", "tasks": ["test"], "invoked_via": "t", "summary": "t"},',
        "]",
        "def render_asset_map_md() -> str:",
        "    return \"\\n\".join(e[\"path\"] for e in ASSET_REGISTRY) + \"\\n\"",
        "",
    ]
    _atomic_write_text(pkg / "skill_index.py", "\n".join(si_lines))
    _atomic_write_text(skills / "ASSET_MAP.md", "# stale\n")
    _atomic_write_text(
        tests / "test_skill_coverage.py",
        "import unittest\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
        "class T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(ROOT.is_dir())\n"
        'if __name__ == "__main__":\n    unittest.main()\n',
    )


def run_selftest() -> int:
    global _WRITE_GUARD_ROOT
    with tempfile.TemporaryDirectory(prefix="duxing_selfcontained_") as td:
        outer = Path(td).resolve()
        # Deliberately use a custom non-fixed project root name!
        repo = outer / "CustomReleaseName_2027"
        repo.mkdir(parents=True)
        # Put an unrelated file in outer dir to prove outer dir is NEVER touched
        outer_file = outer / "user_personal_v9.9.9.txt"
        outer_file.write_text("do not touch\n", encoding="utf-8")
        outer_pipe = outer / "duxing_datasheet_pipeline.py"
        outer_pipe.write_text('__version__ = "9.9.9"\n', encoding="utf-8")

        _WRITE_GUARD_ROOT = repo
        try:
            # Anti-example #1: write guard blocks outer dir escape
            blocked = False
            try:
                _assert_write_allowed(outer_file)
            except AssertionError:
                blocked = True
            assert blocked, "FAIL: write guard did not block outer dir"
            print("[PASS] Anti-example #1: write guard blocks outer parent directory")

            _create_synthetic_repo(repo)
            assert discover_repo_root(repo / "scripts") == repo
            print("[PASS] Dynamic root discovery works under renamed root: %s" % repo.name)

            # Dry-run: 0 mutations
            before = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
            dry = run_migration(repo, apply=False)
            after_dry = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
            assert before == after_dry and dry["actions_count"] >= 6
            print("[PASS] Dry-run planned %d actions with 0 disk mutations" % dry["actions_count"])

            # Apply inside renamed repo
            res = run_migration(repo, apply=True)
            assert res["remaining_versioned_active_paths"] == [], res["remaining_versioned_active_paths"]
            assert outer_file.is_file() and outer_file.read_text(encoding="utf-8") == "do not touch\n"

            # Verify patched datasheet.py does NOT include outer_pipe outside repo
            spec = importlib.util.spec_from_file_location("_test_ds", str(repo / "duxing_pcb" / "datasheet.py"))
            ds_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ds_mod)
            cands = ds_mod._discover_pipeline_candidates(repo / "duxing_pcb")
            assert outer_pipe not in cands, "FAIL: datasheet.py escaped project root into outer dir!"
            assert (repo / "duxing_datasheet_pipeline.py") in cands
            print("[PASS] datasheet.py strictly self-contained (ignores outer parent dir)")

            # Verify ASSET_MAP & AUDIT-FIXES & patched unittest
            am = _read_text_utf8(repo / "skills" / "duxing-pcb" / "ASSET_MAP.md")
            assert "docs/AUDIT-FIXES.md" in am and "scripts/*.py" in am
            assert "batch*_verified/*" not in am and "DuXing-PCB-v1.1.0-full.zip" not in am
            af = _read_text_utf8(repo / "docs" / "AUDIT-FIXES.md")
            assert "\U0001f4ca" in af and "\u00f0\u009f" not in af and af.count("[原件截断待补：") == 2
            tc_path = repo / "tests" / "test_skill_coverage.py"
            proc = subprocess.run([sys.executable, str(tc_path)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, proc.stdout + proc.stderr
            print("[PASS] Apply + ASSET_MAP + AUDIT-FIXES + unittest PASS under custom root name")

            # Idempotency
            res2 = run_migration(repo, apply=True)
            assert res2["actions_count"] == 0, res2["actions"]
            print("[PASS] Idempotency verified: second --apply executed 0 actions")

            # Anti-example #2: rogue versioned file inside repo MUST fail
            _atomic_write_text(repo / "docs" / "rogue_v2.3.4.md", "# bad\n")
            assert scan_versioned_active_paths(repo) == ["docs/rogue_v2.3.4.md"]
            proc_bad = subprocess.run([sys.executable, str(tc_path)], capture_output=True, text=True, encoding="utf-8")
            assert proc_bad.returncode != 0
            print("[PASS] Anti-example #2: rogue versioned file caught as FAIL")
            print("[SELFTEST v%s PASS]" % __version__)
            return 0
        finally:
            _WRITE_GUARD_ROOT = None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="migrate_versionless_names.py",
        description="Self-contained migration for DuXing-PCB (never touches outer parent directories).",
    )
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    p.add_argument("--root", default=None, help="Project root dir (auto-discovered via duxing_pcb/__init__.py)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview changes without writing (default)")
    mode.add_argument("--apply", action="store_true", help="Backup to <project_root>/archive/ and apply")
    p.add_argument("--no-verify", action="store_true", help="Skip post-apply unittest / skill-audit / ds-validate")
    p.add_argument("--selftest", action="store_true", help="Run hermetic self-test in temp dir")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.selftest:
        return run_selftest()
    try:
        repo_root = discover_repo_root(Path(args.root) if args.root else None)
    except FileNotFoundError as exc:
        print("FAIL: %s" % exc, file=sys.stderr)
        return 2

    res = run_migration(repo_root, apply=bool(args.apply))
    print("=== DuXing-PCB Self-Contained Migration [%s] (v%s) ===" % (res["mode"], __version__))
    print("Project Root: %s" % res["repo_root"])
    if res["backup_root"]:
        print("Backup: %s" % res["backup_root"])
    print("Planned/Executed actions (%d):" % res["actions_count"])
    for a in res["actions"]:
        print("  - [%s] %s" % (a["action"], a["detail"]))
    if res["skipped"]:
        print("Skipped (%d): %s" % (len(res["skipped"]), ", ".join(res["skipped"])))
    if res["warnings"]:
        for w in res["warnings"]:
            print("  ! WARN: %s" % w)
    print("Remaining versioned/dated active paths: %d %s" % (
        len(res["remaining_versioned_active_paths"]), res["remaining_versioned_active_paths"]
    ))

    if not args.apply:
        print("Dry-run complete (0 files modified). Re-run with --apply to execute.")
        return 0
    if res["remaining_versioned_active_paths"]:
        print("FAIL: active paths still carry version/date suffixes.", file=sys.stderr)
        return 1
    if not args.no_verify:
        print("\n=== Running post-migration verification ===")
        ok, checks = run_repo_verification(repo_root)
        for c in checks:
            print("[%s] %s (rc=%d)" % ("PASS" if c["ok"] else "FAIL", c["name"], c["rc"]))
            if not c["ok"]:
                if c["stdout_tail"]:
                    print("  stdout:\n" + c["stdout_tail"])
                if c["stderr_tail"]:
                    print("  stderr:\n" + c["stderr_tail"])
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
