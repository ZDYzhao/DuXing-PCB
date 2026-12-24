# -*- coding: utf-8 -*-
"""Atomic file writers guaranteeing UTF-8 (no BOM) and LF line endings."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    fd, tmp_name = tempfile.mkstemp(prefix=".dx_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(normalized.encode(encoding))
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(path: str | Path, payload: Any, indent: int = 2) -> Path:
    return atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")
