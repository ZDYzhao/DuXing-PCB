# -*- coding: utf-8 -*-
"""Optional external routing helpers (secondary fallback to DuXing PathFinder-45).

Patches applied after bytecode audit of .tmp/freerouting.jar (v2.0.1, class v65.0):
  * Enforces Java >= 21 check before launch (Java 17 throws UnsupportedClassVersionError).
  * Passes `--gui.enabled=false` and `-da` (disable analytics) for true headless execution.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


def locate_freerouting_jar(root: str | Path | None = None) -> Path | None:
    candidates = []
    if root:
        candidates.append(Path(root) / ".tmp" / "freerouting.jar")
    candidates.append(Path(__file__).resolve().parents[1] / ".tmp" / "freerouting.jar")
    for p in candidates:
        if p.is_file():
            return p
    return None


def check_java_version(java_bin: str = "java", runner=subprocess.run) -> tuple[bool, int | None, str]:
    """Verify Java runtime is installed and major version >= 21 (required by Freerouting v2.0.1)."""
    if shutil.which(java_bin) is None and not Path(java_bin).is_file():
        return False, None, f"Java runtime not found ({java_bin}); install JDK 21+ or use DuXing PathFinder-45 router"
    try:
        proc = runner([java_bin, "-version"], capture_output=True, text=True, timeout=15)
    except Exception as exc:
        return False, None, f"failed to query java -version: {exc}"
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', text)
    if not m:
        return False, None, f"unable to parse Java version from: {text.strip()[:120]}"
    major = int(m.group(1))
    if major == 1 and m.group(2):
        major = int(m.group(2))
    if major < 21:
        return False, major, (
            f"Java {major} detected, but .tmp/freerouting.jar (v2.0.1) requires Java 21+ (class file version 65.0) "
            "| fix: install JDK 21+ (e.g. Microsoft OpenJDK 21) or use `duxing-pcb route`"
        )
    return True, major, f"Java {major} OK"


def build_ultra_fast_script(engine_config: dict | None = None,
                            poll_ms: int = 2000, max_polls: int = 180) -> str:
    cfg = engine_config or {"corner": {"chamfer": 45}, "keepExisting": False}
    return "\n".join([
        "const out = { engine: 'ULTRA_FAST', jobId: null, status: null, logs: [], drc: null, errors: [] };",
        "async function sleep(ms){ return new Promise(r => setTimeout(r, ms)); }",
        "try {",
        f"  const engineConfig = {json.dumps(cfg, ensure_ascii=False)};",
        "  const handle = await eda.pcb_Document.startAutoRouting({",
        "    optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,",
        "    existingPrimitiveMode: engineConfig.keepExisting ? EPCB_AutoRoutingExistingPrimitiveMode.KEEP : EPCB_AutoRoutingExistingPrimitiveMode.DELETE,",
        "    engineConfig",
        "  });",
        "  out.jobId = handle && (handle.jobId || handle.id || handle);",
        f"  for (let i = 0; i < {int(max_polls)}; i++) {{",
        "    const st = await eda.pcb_Document.getAutoJobStatus(out.jobId);",
        "    out.status = st;",
        "    const state = String((st && st.state) || '').toLowerCase();",
        "    if (state === 'completed' || state === 'failed' || state === 'cancelled' || state === 'error') break;",
        f"    await sleep({int(poll_ms)});",
        "  }",
        "  try { out.logs = await eda.pcb_Document.getAutoJobLog(out.jobId) || []; } catch (e) {}",
        "  try { out.drc = await eda.pcb_Drc.checkDetailed({ includeGroups: true }); } catch (e) { out.drc = await eda.pcb_Drc.check(true, false, true); }",
        "  await eda.pcb_Document.save();",
        "} catch (e) { out.errors.push(String(e && e.message || e)); }",
        "return out;",
    ])


def run_freerouting_cli(dsn_path: str | Path, ses_path: str | Path,
                        jar_path: str | Path | None = None,
                        java_bin: str = "java", max_passes: int = 20,
                        timeout_s: int = 300, runner=subprocess.run) -> dict[str, Any]:
    """Invoke freerouting.jar in true headless mode (`--gui.enabled=false -da`) after Java >= 21 check."""
    jar = Path(jar_path) if jar_path else locate_freerouting_jar()
    if jar is None or not jar.is_file():
        return {"ok": False, "error": "freerouting.jar not found in .tmp/freerouting.jar"}
    if not Path(dsn_path).is_file():
        return {"ok": False, "error": f"DSN input file not found: {dsn_path}"}
    j_ok, j_ver, j_msg = check_java_version(java_bin, runner=runner)
    if not j_ok:
        return {"ok": False, "java_version": j_ver, "error": j_msg}

    cmd = [
        java_bin, "-Djava.awt.headless=true", "-jar", str(jar),
        "--gui.enabled=false", "-da",
        "-de", str(dsn_path), "-do", str(ses_path), "-mp", str(max_passes),
    ]
    try:
        proc = runner(cmd, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Freerouting timed out after {timeout_s}s", "cmd": cmd}
    ok = proc.returncode == 0 and Path(ses_path).is_file() and Path(ses_path).stat().st_size > 0
    return {
        "ok": ok, "returncode": proc.returncode, "java_version": j_ver,
        "ses_path": str(ses_path),
        "stdout": (proc.stdout or "")[-1000:], "stderr": (proc.stderr or "")[-1000:], "cmd": cmd,
    }
