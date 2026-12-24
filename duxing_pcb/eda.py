# -*- coding: utf-8 -*-
"""Thin driver over the EasyEDA Pro CLI (lceda-pro v4.1.70+)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CLI = "lceda-pro"


class EdaError(RuntimeError):
    """Raised when the CLI reports ok:false or the business result is invalid."""


def _last_json(text: str) -> dict:
    for line in reversed([l.strip() for l in text.splitlines() if l.strip()]):
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    raise EdaError("no JSON envelope in CLI output: %r" % text[:200])


def run(args: list, timeout: int = 120) -> dict:
    try:
        proc = subprocess.run([CLI] + args, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as exc:
        raise EdaError("lceda-pro not found on PATH; install EasyEDA Pro desktop client") from exc
    except subprocess.TimeoutExpired as exc:
        raise EdaError("CLI timed out after %ss: %s" % (timeout, " ".join(args))) from exc
    payload = _last_json((proc.stdout or "") + "\n" + (proc.stderr or ""))
    if not payload.get("ok"):
        err = payload.get("error") or {}
        raise EdaError("%s: %s" % (err.get("code"), err.get("message")))
    value = payload.get("value")
    return value if isinstance(value, dict) else {"value": value}


def sessions() -> list:
    value = run(["session", "list"])
    raw = value.get("sessions") or value.get("value") or value
    if isinstance(raw, dict):
        raw = raw.get("sessions", [])
    return raw if isinstance(raw, list) else []


def open_project(path: str = None, headless: bool = True, ext_uuid: str = "eda") -> str:
    """Open an isolated headless session; passes --ext-uuid eda for filesystem export permissions."""
    args = ["open", "--headless", "true" if headless else "false"]
    if ext_uuid:
        args += ["--ext-uuid", ext_uuid]
    if path:
        args += ["--path", path]
    value = run(args, timeout=180)
    sid = value.get("session") or value.get("sessionId") or value.get("id")
    if not sid:
        raise EdaError("open returned no session id: %r" % (value,))
    return str(sid)


def invoke(session: str, code: str, args: dict = None, timeout_ms: int = 60000) -> dict:
    fd, path = tempfile.mkstemp(suffix=".js", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(code)
        cmd = ["invoke", "--session", str(session), "--code-file", path, "--timeout", str(timeout_ms)]
        if args is not None:
            cmd += ["--args", json.dumps(args, ensure_ascii=False)]
        return run(cmd, timeout=int(timeout_ms / 1000) + 30)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def close(session: str, destroy: bool = True) -> None:
    cmd = ["session", "close", "--session", str(session)]
    if destroy:
        cmd.append("--destroy")
    try:
        run(cmd, timeout=60)
    except EdaError:
        pass


def decode_eda_export_bytes(raw: bytes) -> str:
    """Safely decode JLCEDA BOM/CPL exports (handles UTF-16LE b'\xff\xfe' magic per API remarks)."""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    return raw.decode("utf-8", errors="replace")


def file_fingerprint(path: str | Path) -> dict:
    """External disk verification fingerprint (mtime + size + MD5) for PCB_Document.save()."""
    p = Path(path)
    if not p.exists():
        return {"exists": False, "mtime": None, "size": 0, "md5": None}
    data = p.read_bytes()
    return {
        "exists": True,
        "mtime": p.stat().st_mtime,
        "size": len(data),
        "md5": hashlib.md5(data).hexdigest(),
    }


def verify_disk_saved(before: dict, path: str | Path) -> tuple[bool, str]:
    """Verify save() actually flushed to disk (both mtime and MD5 changed)."""
    after = file_fingerprint(path)
    if not after["exists"]:
        return False, f"file does not exist on disk: {path}"
    if before.get("exists") and before["md5"] == after["md5"] and before["mtime"] == after["mtime"]:
        return False, f"file mtime & MD5 unchanged after save() — verify active tab is PCB and retry"
    return True, f"verified disk flush: size={after['size']} md5={after['md5'][:12]}"


CANDIDATE_ROOTS = [
    Path.home() / "Documents" / "LCEDA-Pro" / "projects",
    Path.home() / "Documents" / "lceda-pro" / "projects",
] + [Path("%s:/Documents/LCEDA-Pro/projects" % d) for d in "CDEFGH"]


def project_roots() -> list:
    out = [p for p in CANDIDATE_ROOTS if p.is_dir()]
    env = os.environ.get("LCEDA_PROJECTS_DIR")
    if env and Path(env).is_dir():
        out.append(Path(env))
    return out


def remove_probe_project(friendly_name: str) -> list:
    removed = []
    for base in project_roots():
        for entry in base.iterdir():
            if not entry.is_dir():
                continue
            stem = entry.name[:-5] if entry.name.endswith(".eprj3") else entry.name
            if stem == friendly_name or stem.startswith(friendly_name):
                shutil.rmtree(entry, ignore_errors=True)
                if not entry.exists():
                    removed.append(str(entry))
    return removed
