# -*- coding: utf-8 -*-
"""Connection and gate checks.

Every check returns (ok, detail). detail always carries a fix hint when ok is
False, because a checker that cannot say "no" is not a checker.
"""
from __future__ import annotations

import json
import subprocess
from typing import Callable, Sequence

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


def _default_runner(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=30)


def _first_json(text: str) -> dict | None:
    for line in reversed([l.strip() for l in text.splitlines() if l.strip()]):
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return None


def check_doctor(cli: str = "lceda-pro", runner: Runner = _default_runner) -> tuple[bool, str]:
    """Probe the EDA bridge. ok is True only when connected and versions match."""
    try:
        proc = runner([cli, "doctor"])
    except FileNotFoundError:
        return False, f"{cli} not found on PATH | fix: install EasyEDA Pro desktop client and reopen the terminal"
    except subprocess.TimeoutExpired:
        return False, "doctor timed out after 30 s | fix: start EasyEDA Pro, then retry"

    payload = _first_json(proc.stdout or "")
    if payload is None:
        return False, "doctor printed no JSON | fix: run 'lceda-pro doctor' manually and check the client is running"

    value = payload.get("value") or {}
    if not payload.get("ok"):
        err = payload.get("error") or {}
        return False, f"doctor failed: {err.get('code')} {err.get('message')} | fix: check the client version and connection mode"
    if not value.get("connected"):
        return False, "bridge not connected | fix: open EasyEDA Pro and run 'lceda-pro activate'"
    if not value.get("versionMatch", True):
        return False, f"version mismatch (bridge {value.get('bridgeVersion')}) | fix: update the desktop client"
    return True, f"connected, bridge {value.get('bridgeVersion')}"


def check_sessions(cli: str = "lceda-pro", runner: Runner = _default_runner) -> tuple[bool, str]:
    """List open sessions; used to prove read-only behaviour before touching a board."""
    try:
        proc = runner([cli, "session", "list"])
    except FileNotFoundError:
        return False, f"{cli} not found on PATH | fix: install EasyEDA Pro desktop client"
    text = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        return False, f"session list failed (exit {proc.returncode}) | fix: run 'lceda-pro doctor' first"
    count = text.count("{")
    return True, f"{count} session record(s) reported"
