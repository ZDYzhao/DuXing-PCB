# -*- coding: utf-8 -*-
"""Deterministic, fail-closed universal datasheet reader in code.

Capabilities:
  1. Multi-format ingestion: PDF (pdfplumber -> pypdf -> raw fallback), MD, TXT, HTML, JSON.
  2. Scanned/image-only PDF detection -> fail-closed `status='needs_ocr'`, pluggable `ocr_fn`.
  3. Anti-pitfall Diagram Classifier: separates INTERNAL_EQUIVALENT_SCHEMATIC /
     FUNCTIONAL_BLOCK_DIAGRAM (`usable_as_external_circuit=False`) from
     TYPICAL_APPLICATION_CIRCUIT (`usable_as_external_circuit=True`).
  4. Multi-strategy Pinout Extractor (PDF/MD/HTML/text tables) + package pin-count check.
  5. SI-normalized AMR / Operating / Thermal parameter extractor with page+quote provenance.
  6. L2 project verifier: checks netlist pins, footprint pads, supply rails, NC/GND shorts, T1 Tj.
"""
from __future__ import annotations

import html as html_mod
import json
import re
from pathlib import Path
from typing import Any, Callable

from . import physics
from ._io import atomic_write_json

OcrCallback = Callable[[Path, int], str]

INTERNAL_DIAGRAM_RE = re.compile(
    r"(functional\s+block\s+diagram|block\s+diagram|equivalent\s+(schematic|circuit)|"
    r"internal\s+(schematic|circuit|block|diagram)|simplified\s+internal|"
    r"功能框图|内部原理图|内部框图|等效电路|等效原理图|内部结构图)",
    re.I,
)
APPLICATION_DIAGRAM_RE = re.compile(
    r"(typical\s+application|application\s+circuit|reference\s+(schematic|circuit|design)|"
    r"recommended\s+application|basic\s+application|example\s+circuit|"
    r"典型应用电路|应用电路|参考电路|参考原理图|推荐应用电路)",
    re.I,
)
FIGURE_LINE_RE = re.compile(r"^\s*(?:fig(?:ure)?\.?\s*\d+[\w.-]*|图\s*\d+[\w.-]*)\s*[:：.\-]?\s*(.+)$", re.I)

UNIT_SCALE = {
    "mv": (1e-3, "V"), "v": (1.0, "V"), "kv": (1e3, "V"),
    "ua": (1e-6, "A"), "µa": (1e-6, "A"), "ma": (1e-3, "A"), "a": (1.0, "A"),
    "mw": (1e-3, "W"), "w": (1.0, "W"),
    "hz": (1.0, "Hz"), "khz": (1e3, "Hz"), "mhz": (1e6, "Hz"), "ghz": (1e9, "Hz"),
    "ps": (1e-3, "ns"), "ns": (1.0, "ns"), "us": (1e3, "ns"), "µs": (1e3, "ns"), "ms": (1e6, "ns"),
    "°c/w": (1.0, "C/W"), "c/w": (1.0, "C/W"), "k/w": (1.0, "C/W"), "℃/w": (1.0, "C/W"),
    "°c": (1.0, "C"), "℃": (1.0, "C"),
}

PIN_NUM_RE = re.compile(r"^(?:[AB]?\d{1,3}|EP|PAD|DAP|TAB|GND_PAD|SHIELD|S\d+|\d+[-–]\d+)$", re.I)


def _infer_pin_type(name: str, io_col: str = "", desc: str = "") -> str:
    io = (io_col or "").strip().upper()
    nm = (name or "").strip().upper()
    ds = (desc or "").lower()
    if nm in ("EP", "PAD", "DAP", "EXP", "EXPOSED_PAD", "THERMAL_PAD") or "exposed pad" in ds or "散热焊盘" in ds:
        return "EP"
    if nm in ("NC", "DNC", "N/C", "NO_CONNECT") or "no connect" in ds or "空脚" in ds:
        return "NC"
    if re.match(r"^(GND|AGND|DGND|PGND|VSS|AVSS|DVSS|COM|SHIELD)", nm) or "ground" in ds:
        return "GND"
    if re.match(r"^(VCC|VDD|VIN|VBUS|VBAT|AVCC|DVDD|PVDD|V\+|VS|BAT|VOUT|LDO)", nm) or io in ("P", "PWR", "POWER", "SUPPLY"):
        return "POWER"
    if any(k in nm for k in ("CLK", "XTAL", "OSC", "SCK", "SCLK")):
        return "CLOCK"
    if io in ("I/O", "IO", "BI", "BIDIR", "BIDIRECTIONAL"):
        return "IO"
    if io in ("O", "OUT", "OUTPUT"):
        return "OUTPUT"
    if io in ("I", "IN", "INPUT"):
        return "INPUT"
    if io in ("A", "AI", "AO", "ANALOG"):
        return "ANALOG"
    if any(k in ds for k in ("output", "输出", "driver")):
        return "OUTPUT"
    if any(k in ds for k in ("input", "输入", "trigger", "reset", "enable", "sense", "feedback")):
        return "INPUT"
    return "PASSIVE"


def _infer_package_pins(text: str) -> tuple[str | None, int | None, bool]:
    m = re.search(
        r"\b(ESOP[-_]?\d+(?:[-_]?EP)?|SOIC[-_]?\d+[-_]?EP|QFN[-_]?\d+|DFN[-_]?\d+|"
        r"SOP[-_]?\d+|DIP[-_]?\d+|TSSOP[-_]?\d+|MSOP[-_]?\d+|LQFP[-_]?\d+|"
        r"SOT[-_]?23[-_]?\d+|USB[-_]?C[-_]?\d+P)\b",
        text, re.I,
    )
    if not m:
        return None, None, False
    pkg = m.group(1).upper()
    has_ep = any(k in pkg for k in ("ESOP", "EP", "QFN", "DFN"))
    nums = re.findall(r"(\d+)", pkg)
    if "SOT" in pkg and "23" in pkg and len(nums) >= 2:
        return pkg, int(nums[-1]), False
    if nums:
        return pkg, int(nums[-1]), has_ep
    return pkg, None, has_ep


def _extract_pages_from_pdf(path: Path, ocr_fn: OcrCallback | None = None) -> tuple[list[dict], list[dict], str]:
    pages: list[dict] = []
    tables: list[dict] = []
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                txt = (page.extract_text() or "").strip()
                has_media = bool(getattr(page, "images", None) or getattr(page, "curves", None))
                needs_ocr = (len(txt) < 40 and has_media) or (len(txt) == 0)
                if needs_ocr and ocr_fn is not None:
                    ocr_txt = (ocr_fn(path, idx) or "").strip()
                    if ocr_txt:
                        txt, needs_ocr = ocr_txt, False
                pages.append({"page": idx, "text": txt, "char_count": len(txt), "needs_ocr": needs_ocr})
                try:
                    for tb in page.extract_tables() or []:
                        clean_rows = [[(c or "").replace("\n", " ").strip() for c in row] for row in tb if row]
                        if len(clean_rows) >= 2:
                            tables.append({"page": idx, "rows": clean_rows})
                except Exception:
                    pass
        return pages, tables, "pdfplumber"
    except ImportError:
        pass

    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            needs_ocr = len(txt) < 40
            if needs_ocr and ocr_fn is not None:
                ocr_txt = (ocr_fn(path, idx) or "").strip()
                if ocr_txt:
                    txt, needs_ocr = ocr_txt, False
            pages.append({"page": idx, "text": txt, "char_count": len(txt), "needs_ocr": needs_ocr})
        return pages, tables, "pypdf"
    except ImportError:
        pass

    raw = path.read_bytes().decode("latin-1", errors="ignore")
    chunks = re.findall(r"\(([^()]{2,200})\)\s*Tj", raw)
    txt = "\n".join(chunks).strip()
    pages.append({"page": 1, "text": txt, "char_count": len(txt), "needs_ocr": len(txt) < 40})
    return pages, tables, "stdlib-fallback"


def _extract_md_tables(text: str, page: int = 1) -> list[dict]:
    tables, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:\-|]+\|[\s:\-|]*$", lines[i + 1]):
            rows = []
            while i < len(lines) and "|" in lines[i]:
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            if len(rows) >= 3:
                tables.append({"page": page, "rows": [rows[0]] + rows[2:]})
            continue
        i += 1
    return tables


def _extract_html_tables(raw_html: str, page: int = 1) -> list[dict]:
    tables = []
    for tb in re.findall(r"<table[^>]*>(.*?)</table>", raw_html, re.I | re.S):
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.I | re.S):
            cells = [html_mod.unescape(re.sub(r"<[^>]+>", " ", c)).strip()
                     for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.I | re.S)]
            if cells:
                rows.append(cells)
        if len(rows) >= 2:
            tables.append({"page": page, "rows": rows})
    return tables


def _classify_diagrams(pages: list[dict]) -> list[dict]:
    diagrams, seen = [], set()
    for p in pages:
        pg = p["page"]
        for line in p["text"].splitlines():
            s = line.strip()
            if not s or len(s) > 180:
                continue
            key = (pg, s)
            if key in seen:
                continue
            if INTERNAL_DIAGRAM_RE.search(s):
                seen.add(key)
                diagrams.append({
                    "page": pg, "title": s, "category": "INTERNAL_EQUIVALENT_SCHEMATIC",
                    "usable_as_external_circuit": False,
                    "warning": "INTERNAL chip block/equivalent diagram — DO NOT wire as external PCB circuit",
                })
            elif APPLICATION_DIAGRAM_RE.search(s):
                seen.add(key)
                diagrams.append({
                    "page": pg, "title": s, "category": "TYPICAL_APPLICATION_CIRCUIT",
                    "usable_as_external_circuit": True, "warning": "",
                })
            elif FIGURE_LINE_RE.match(s) and re.search(r"(pinout|pin\s+config|pin\s+assign|引脚)", s, re.I):
                seen.add(key)
                diagrams.append({
                    "page": pg, "title": s, "category": "PIN_CONFIGURATION",
                    "usable_as_external_circuit": False, "warning": "",
                })
    return diagrams


def _extract_pins_from_tables(tables: list[dict]) -> list[dict]:
    pins, seen_nums = [], set()
    for tb in tables:
        rows = tb["rows"]
        header = [h.lower() for h in rows[0]]
        col_num = col_name = col_io = col_desc = None
        for idx, h in enumerate(header):
            if col_num is None and any(k in h for k in ("pin#", "pin no", "pin number", "no.", "引脚号", "脚位", "管脚号", "pin")):
                if not any(b in h for b in ("name", "desc", "func", "名")):
                    col_num = idx
            if col_name is None and any(k in h for k in ("name", "symbol", "signal", "引脚名", "名称", "符号")):
                col_name = idx
            if col_io is None and any(k in h for k in ("type", "i/o", "dir", "类型", "方向")):
                col_io = idx
            if col_desc is None and any(k in h for k in ("desc", "function", "说明", "功能", "描述")):
                col_desc = idx
        if col_num is None or col_name is None:
            continue
        for row in rows[1:]:
            if len(row) <= max(col_num, col_name):
                continue
            raw_num, raw_name = row[col_num].strip(), row[col_name].strip()
            raw_io = row[col_io].strip() if (col_io is not None and col_io < len(row)) else ""
            raw_desc = row[col_desc].strip() if (col_desc is not None and col_desc < len(row)) else ""
            if not raw_num or not raw_name:
                continue
            expanded: list[str] = []
            for tok in [t.strip() for t in re.split(r"[,;/\s]+", raw_num) if t.strip()]:
                m_rng = re.match(r"^(\d+)[-–](\d+)$", tok)
                if m_rng:
                    a, b = int(m_rng.group(1)), int(m_rng.group(2))
                    if 0 < a < b <= a + 32:
                        expanded.extend(str(k) for k in range(a, b + 1))
                        continue
                if PIN_NUM_RE.match(tok):
                    expanded.append(tok.upper())
            for pnum in expanded:
                if pnum not in seen_nums:
                    seen_nums.add(pnum)
                    pins.append({"number": pnum, "name": raw_name,
                                 "type": _infer_pin_type(raw_name, raw_io, raw_desc),
                                 "io_raw": raw_io, "description": raw_desc, "page": tb["page"]})
    return pins


def _extract_pins_from_text(pages: list[dict]) -> list[dict]:
    pins, seen, in_sec = [], set(), False
    line_re = re.compile(
        r"^\s*([AB]?\d{1,3}|EP|PAD)\s+([A-Z0-9_/+~#-]{1,18})\s+(?:(I/O|IO|IN|OUT|PWR|POWER|GND|NC|P|I|O|A)\s+)?(.{2,140})$",
        re.I,
    )
    for p in pages:
        for line in p["text"].splitlines():
            s = line.strip()
            if re.search(r"(pin\s+(description|configuration|function|assignment|definitions?)|引脚定义|引脚说明|管脚功能)", s, re.I):
                in_sec = True
                continue
            if in_sec and re.search(r"(absolute\s+maximum|electrical\s+characteristic|recommended\s+operating|极限参数|电气特性)", s, re.I):
                in_sec = False
                continue
            if not in_sec:
                continue
            m = line_re.match(line)
            if not m:
                continue
            pnum, pname = m.group(1).upper(), m.group(2).strip()
            pio, pdesc = (m.group(3) or "").strip(), m.group(4).strip()
            if pname.upper() in ("PIN", "NAME", "NO", "NUMBER", "TYPE", "DESCRIPTION"):
                continue
            if pnum not in seen:
                seen.add(pnum)
                pins.append({"number": pnum, "name": pname, "type": _infer_pin_type(pname, pio, pdesc),
                             "io_raw": pio, "description": pdesc, "page": p["page"]})
    return pins


def _norm_val(num_str: str, unit_str: str) -> tuple[float, str] | None:
    try:
        v = float(num_str)
    except ValueError:
        return None
    u = unit_str.strip().lower().replace("μ", "µ")
    if u in UNIT_SCALE:
        scale, canon = UNIT_SCALE[u]
        return round(v * scale, 6), canon
    return None


def _extract_parameters(pages: list[dict]) -> dict[str, dict]:
    params: dict[str, dict] = {}
    specs = [
        ("vcc_amr_max_v", re.compile(r"(?:absolute\s+max|supply\s+voltage|vcc|vdd|vin)[^\n]{0,45}?(?:max(?:imum)?|最大|极限)[^\n]{0,20}?([+-]?\d+(?:\.\d+)?)\s*(m?V)\b", re.I), "V"),
        ("vin_min_v", re.compile(r"(?:operating|recommended|input|supply)\s+(?:supply\s+)?voltage[^\n]{0,40}?(?:min(?:imum)?|range|[:=])?\s*([+-]?\d+(?:\.\d+)?)\s*(m?V)?\s*(?:to|~|-)\s*([+-]?\d+(?:\.\d+)?)\s*(m?V)\b", re.I), "V_RANGE"),
        ("iout_max_a", re.compile(r"(?:max(?:imum)?\s+)?(?:output|charge|charging|continuous|load)\s+current[^\n]{0,35}?(\d+(?:\.\d+)?)\s*([mµu]?A)\b", re.I), "A"),
        ("tj_max_c", re.compile(r"(?:max(?:imum)?\s+)?(?:junction\s+temperature|tj\s*\(?max\)?|结温)[^\n]{0,30}?(\d+(?:\.\d+)?)\s*(°C|℃)\b", re.I), "C"),
        ("theta_ja_c_per_w", re.compile(r"(?:r[θΘ]ja|theta[_\s-]?ja|θja|thermal\s+resistance[^\n]{0,25}junction[- ]to[- ]ambient|热阻)[^\n]{0,35}?(\d+(?:\.\d+)?)\s*(°C/W|℃/W|C/W|K/W)", re.I), "C/W"),
        ("rise_time_ns", re.compile(r"(?:rise\s+time|output\s+rise\s+time|tr\b|上升时间)[^\n]{0,30}?(\d+(?:\.\d+)?)\s*(ps|ns|us|µs)", re.I), "ns"),
        ("fsw_hz", re.compile(r"(?:switching\s+frequency|oscillator\s+frequency|fsw|开关频率)[^\n]{0,30}?(\d+(?:\.\d+)?)\s*(kHz|MHz|Hz)", re.I), "Hz"),
    ]
    for p in pages:
        pg = p["page"]
        for line in p["text"].splitlines():
            s = line.strip()
            if not s:
                continue
            for key, pat, kind in specs:
                if key in params:
                    continue
                m = pat.search(s)
                if not m:
                    continue
                if kind == "V_RANGE":
                    u2 = m.group(4)
                    u1 = m.group(2) or u2
                    v1, v2 = _norm_val(m.group(1), u1), _norm_val(m.group(3), u2)
                    if v1 and v2 and v1[0] <= v2[0]:
                        params["vin_min_v"] = {"value": v1[0], "unit": "V", "page": pg, "quote": s[:140]}
                        params["vin_max_v"] = {"value": v2[0], "unit": "V", "page": pg, "quote": s[:140]}
                else:
                    nv = _norm_val(m.group(1), m.group(2))
                    if nv:
                        params[key] = {"value": nv[0], "unit": nv[1], "page": pg, "quote": s[:140]}
    return params


def parse_datasheet(path: str | Path, ocr_fn: OcrCallback | None = None) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"datasheet not found: {p}")
    ext = p.suffix.lower()
    if ext == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        data.setdefault("source_file", str(p.name))
        data.setdefault("status", "ok")
        return data

    tables: list[dict] = []
    if ext == ".pdf":
        pages, tables, backend = _extract_pages_from_pdf(p, ocr_fn=ocr_fn)
    elif ext in (".html", ".htm"):
        raw = p.read_text(encoding="utf-8", errors="replace")
        tables = _extract_html_tables(raw, page=1)
        plain = html_mod.unescape(re.sub(r"<[^>]+>", " ", raw))
        pages, backend = [{"page": 1, "text": plain, "char_count": len(plain), "needs_ocr": False}], "html"
    else:
        raw = p.read_text(encoding="utf-8", errors="replace")
        tables = _extract_md_tables(raw, page=1)
        pages, backend = [{"page": 1, "text": raw, "char_count": len(raw), "needs_ocr": False}], "text"

    full_text = "\n".join(pg["text"] for pg in pages)
    ocr_pages = [pg["page"] for pg in pages if pg["needs_ocr"]]
    m_part = re.search(r"\b([A-Z]{2,6}\d{2,5}[A-Z0-9_-]{0,8})\b", full_text[:600])
    part_number = m_part.group(1) if m_part else p.stem
    pkg, expected_pins, has_ep = _infer_package_pins(full_text[:4000] + " " + p.stem)
    diagrams = _classify_diagrams(pages)
    pins = _extract_pins_from_tables(tables) or _extract_pins_from_text(pages)
    params = _extract_parameters(pages)

    warnings, errors = [], []
    if ocr_pages and len(full_text.strip()) < 40:
        status, confidence = "needs_ocr", "D"
        errors.append(f"scanned/image-only datasheet (pages {ocr_pages}); supply ocr_fn or text-layer PDF — refusing to guess")
    else:
        status = "ok"
        confidence = "A" if (pins and params) else ("B" if (pins or params) else "C")
        if ocr_pages:
            warnings.append(f"some pages appear image-only and need OCR: {ocr_pages}")

    non_ep = [x for x in pins if x["type"] != "EP"]
    if expected_pins and pins and len(non_ep) != expected_pins and len(pins) != expected_pins:
        warnings.append(f"package {pkg} expects {expected_pins} pins (EP={has_ep}), extracted {len(pins)} ({len(non_ep)} non-EP)")

    if "vin_max_v" in params and "vcc_amr_max_v" in params and params["vin_max_v"]["value"] > params["vcc_amr_max_v"]["value"]:
        errors.append(f"inconsistent voltage: operating max {params['vin_max_v']['value']}V > AMR max {params['vcc_amr_max_v']['value']}V")
        status = "inconsistent"

    internal_figs = [d for d in diagrams if d["category"] == "INTERNAL_EQUIVALENT_SCHEMATIC"]
    if internal_figs:
        warnings.append(f"detected {len(internal_figs)} internal block/equivalent diagram(s) — marked usable_as_external_circuit=False")

    return {
        "schema_version": 1, "source_file": str(p.name), "backend": backend,
        "status": status, "confidence": confidence, "part_number": part_number,
        "package": pkg, "expected_pin_count": expected_pins, "has_exposed_pad": has_ep,
        "page_count": len(pages), "ocr_needed_pages": ocr_pages,
        "pins": pins, "parameters": params, "diagrams": diagrams,
        "warnings": warnings, "errors": errors,
    }


def load_project_datasheets(project: str | Path, ocr_fn: OcrCallback | None = None) -> dict[str, dict]:
    ds_dir = Path(project) / "数据手册"
    out: dict[str, dict] = {}
    if not ds_dir.is_dir():
        return out
    for p in sorted(ds_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in (".pdf", ".md", ".txt", ".html", ".htm", ".json"):
            out[p.stem.split("-", 1)[0].strip().upper()] = parse_datasheet(p, ocr_fn=ocr_fn)
    return out


def verify_project_against_datasheets(project: str | Path, netlist: dict,
                                      footprints: dict | None = None,
                                      traces: list | None = None,
                                      datasheets: dict[str, dict] | None = None,
                                      ambient_c: float = 25.0) -> dict[str, Any]:
    ds_map = datasheets if datasheets is not None else load_project_datasheets(project)
    violations, warnings, checked = [], [], []
    rail_voltages: dict[str, float] = {}
    for t in traces or []:
        if t.get("net") and t.get("voltage"):
            rail_voltages[str(t["net"])] = float(t["voltage"])
    for n in netlist.get("nets", []):
        nm = str(n.get("name", ""))
        if nm not in rail_voltages:
            m_v = re.match(r"^\+(\d+)V(\d*)$", nm)
            if m_v:
                rail_voltages[nm] = float(m_v.group(1) + ("." + m_v.group(2) if m_v.group(2) else ""))

    for ref, ds in sorted(ds_map.items()):
        checked.append(ref)
        if ds.get("status") != "ok":
            violations.append({"rule": "L2-DS-READ", "refdes": ref,
                               "detail": f"{ds.get('source_file')} status={ds.get('status')}: {'; '.join(ds.get('errors', []))}"})
            continue
        pin_by_num = {str(p["number"]).upper(): p for p in ds.get("pins", [])}
        if footprints and ref in footprints and pin_by_num:
            fp = footprints[ref]
            fp_nums = {str(pad.number).upper() for pad in fp.pads}
            for pnum in pin_by_num:
                if pnum not in fp_nums and pnum != "EP":
                    violations.append({"rule": "L2-PAD-MISMATCH", "refdes": ref,
                                       "detail": f"datasheet pin {pnum} ({pin_by_num[pnum]['name']}) missing from {fp.package}"})
        for net in netlist.get("nets", []):
            net_name = str(net.get("name", ""))
            for node in net.get("nodes", []):
                r, _, pin = str(node).partition(".")
                if r != ref or not pin:
                    continue
                pinfo = pin_by_num.get(pin.upper())
                if pin_by_num and pinfo is None:
                    violations.append({"rule": "L2-UNKNOWN-PIN", "refdes": ref,
                                       "detail": f"net {net_name} connects {node}, absent from {ds.get('part_number')}"})
                    continue
                if pinfo:
                    if pinfo["type"] == "NC":
                        violations.append({"rule": "L2-NC-CONNECTED", "refdes": ref,
                                           "detail": f"NC pin {node} connected to {net_name}"})
                    if pinfo["type"] == "GND" and re.match(r"^\+\d+V", net_name):
                        violations.append({"rule": "L2-GND-TO-POWER", "refdes": ref,
                                           "detail": f"GND pin {node} ({pinfo['name']}) shorted to {net_name}"})
                    if pinfo["type"] == "POWER" and net_name in rail_voltages:
                        vr = rail_voltages[net_name]
                        amr = (ds.get("parameters") or {}).get("vcc_amr_max_v")
                        if amr and vr > amr["value"]:
                            violations.append({"rule": "L2-OVERVOLTAGE", "refdes": ref,
                                               "detail": f"rail {net_name} ({vr}V) > AMR max {amr['value']}V (p.{amr['page']})"})
                        op_min = (ds.get("parameters") or {}).get("vin_min_v")
                        op_max = (ds.get("parameters") or {}).get("vin_max_v")
                        if op_min and vr < op_min["value"]:
                            warnings.append({"rule": "L2-UNDERVOLTAGE", "refdes": ref,
                                             "detail": f"rail {net_name} ({vr}V) < recommended min {op_min['value']}V"})
                        if op_max and vr > op_max["value"]:
                            warnings.append({"rule": "L2-ABOVE-RECOMMENDED", "refdes": ref,
                                             "detail": f"rail {net_name} ({vr}V) > recommended max {op_max['value']}V"})
        comp_entry = next((c for c in netlist.get("components", []) if c.get("refdes") == ref), None)
        params = ds.get("parameters") or {}
        if comp_entry and comp_entry.get("power_w") and "theta_ja_c_per_w" in params and "tj_max_c" in params:
            tj = physics.junction_temp(float(comp_entry["power_w"]), params["theta_ja_c_per_w"]["value"], ambient_c)
            limit = params["tj_max_c"]["value"] - 20.0
            if tj > limit:
                violations.append({"rule": "T1", "refdes": ref,
                                   "detail": f"Tj={tj:.1f}C exceeds derated limit {limit:.1f}C"})
    return {"checked_components": checked, "violations": violations, "warnings": warnings, "passed": len(violations) == 0}


def save_datasheet_summary(parsed: dict, out_path: str | Path) -> Path:
    return atomic_write_json(out_path, parsed, indent=2)


# =============================================================================
# Dynamic Pipeline Bridge -> fixed filename `duxing_datasheet_pipeline.py`
# Version is NEVER hardcoded in filenames or callers; it is read dynamically
# from the loaded module's `__version__` attribute at runtime.
# =============================================================================

PIPELINE_MODULE_NAME = "duxing_datasheet_pipeline"
PIPELINE_FILENAME = f"{PIPELINE_MODULE_NAME}.py"
_PIPELINE_SEMVER_RE = re.compile(rf"{PIPELINE_MODULE_NAME}_v(\d+)\.(\d+)\.(\d+)\.py$")


def _discover_pipeline_candidates(pkg_dir: Path | None = None) -> list[Path]:
    """Return ordered lookup paths for the datasheet pipeline module.

    Priority:
      1. Fixed filename inside package (`duxing_pcb/duxing_datasheet_pipeline.py`)
      2. Fixed filename in repo root / parent workspace (`duxing_datasheet_pipeline.py`)
      3. Legacy fallback: highest-semver `duxing_datasheet_pipeline_vX.Y.Z.py` if present
    """
    base = Path(pkg_dir) if pkg_dir is not None else Path(__file__).resolve().parent
    candidates: list[Path] = [base / PIPELINE_FILENAME]
    search_dirs: list[Path] = []
    for lvl in (1, 2):
        if len(base.parents) >= lvl:
            search_dirs.append(base.parents[lvl - 1])
    for d in search_dirs:
        candidates.append(d / PIPELINE_FILENAME)
    versioned: list[tuple[tuple[int, int, int], Path]] = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        for p in d.glob(f"{PIPELINE_MODULE_NAME}_v*.py"):
            m = _PIPELINE_SEMVER_RE.match(p.name)
            if m:
                versioned.append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), p))
    versioned.sort(key=lambda item: item[0], reverse=True)
    candidates.extend(p for _, p in versioned)
    return candidates


# Backward-compatible alias
_discover_v3_fallback_candidates = _discover_pipeline_candidates


def _load_module_from_path(path: Path):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(PIPELINE_MODULE_NAME, str(path))
    if spec and spec.loader:
        mod = importlib.util.module_from_spec(spec)
        sys.modules[PIPELINE_MODULE_NAME] = mod  # Python 3.8 dataclasses need this
        spec.loader.exec_module(mod)
        return mod
    return None


def _import_v3_pipeline(pkg_dir: Path | None = None):
    """Dynamically import the canonical `duxing_datasheet_pipeline.py` module."""
    if pkg_dir is None:
        try:
            from . import duxing_datasheet_pipeline as mod
            return mod
        except ImportError:
            pass
    for c in _discover_pipeline_candidates(pkg_dir):
        if c.is_file():
            mod = _load_module_from_path(c)
            if mod is not None:
                return mod
    return None


def get_pipeline_info(pkg_dir: Path | None = None) -> dict[str, Any]:
    """Return runtime metadata for the active datasheet pipeline module."""
    mod = _import_v3_pipeline(pkg_dir=pkg_dir)
    if mod is None:
        return {"available": False, "module": PIPELINE_MODULE_NAME, "version": None, "path": None}
    return {
        "available": True,
        "module": PIPELINE_MODULE_NAME,
        "version": str(getattr(mod, "__version__", "unknown")),
        "path": str(getattr(mod, "__file__", "")),
    }


def is_v3_pipeline_available(pkg_dir: Path | None = None) -> bool:
    return _import_v3_pipeline(pkg_dir=pkg_dir) is not None


def get_pipeline_version(pkg_dir: Path | None = None) -> str | None:
    """Dynamically read `__version__` from the active `duxing_datasheet_pipeline` module."""
    mod = _import_v3_pipeline(pkg_dir=pkg_dir)
    if mod is None:
        return None
    return str(getattr(mod, "__version__", "unknown"))


# Backward-compatible alias
get_v3_pipeline_version = get_pipeline_version


def run_v3_handoff(pdf_path: str | Path, part_number: str, output_dir: str | Path,
                   lcsc_id: str = "", vendor_url: str = "",
                   render_images: bool = True, extract_tables: bool = True,
                   extract_curves: bool = True, max_render_pages: int = 4,
                   curve_scale: float = 2.6, enable_network: bool = True) -> dict[str, Any]:
    """Zero-API-key pipeline mode: multi-engine split, outline/TOC/garble guard, tables, URIs, 2-stage curves."""
    mod = _import_v3_pipeline()
    if mod is None:
        raise RuntimeError(
            f"{PIPELINE_FILENAME} not found in duxing_pcb/ or repo/parent root | "
            f"fix: place {PIPELINE_FILENAME} into duxing_pcb/{PIPELINE_FILENAME}"
        )
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    wf = mod.DatasheetAIWorkflow(
        splitter=mod.DatasheetSplitter(
            render_images=render_images,
            max_rendered_pages_per_section=max_render_pages,
            extract_tables=extract_tables,
        ),
        curve_extractor=mod.CharacteristicCurveExtractor(
            crop_scale=curve_scale,
            max_crops_per_pdf=24 if extract_curves else 0,
        ),
        crawler=mod.SimulationAndMetaCrawler(
            cache_dir=str(out / ".crawl_cache"),
            enable_network=enable_network,
        ),
    )
    return wf.prepare_handoff_bundle(
        pdf_path=str(pdf_path),
        part_number=part_number,
        lcsc_id=lcsc_id,
        vendor_url=vendor_url,
        output_dir=str(out),
    )


def run_v3_analyze(pdf_path: str | Path, part_number: str, output_dir: str | Path,
                   api_key: str, model: str = "gpt-4o-mini",
                   base_url: str = "https://api.openai.com/v1",
                   enable_vision: bool = True, lcsc_id: str = "", vendor_url: str = "",
                   vin_v: float | None = None, ta_c: float = 25.0,
                   power_loss_w: float | None = None, enable_network: bool = True) -> dict[str, Any]:
    """Full automated Vision/LLM pipeline -> KnowledgePack + JLCEDA plan + SPICE + curves + report."""
    mod = _import_v3_pipeline()
    if mod is None:
        raise RuntimeError(f"{PIPELINE_FILENAME} not found")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    llm = mod.OpenAICompatibleAdapter(
        api_key=api_key, model=model, base_url=base_url, enable_vision=enable_vision
    )
    wf = mod.DatasheetAIWorkflow(
        llm=llm,
        splitter=mod.DatasheetSplitter(render_images=enable_vision),
        crawler=mod.SimulationAndMetaCrawler(
            cache_dir=str(out / ".crawl_cache"),
            enable_network=enable_network,
        ),
    )
    target_op: dict[str, float] = {"ta_c": float(ta_c)}
    if vin_v is not None:
        target_op["vin_v"] = float(vin_v)
    if power_loss_w is not None:
        target_op["power_loss_w"] = float(power_loss_w)
    pack = wf.run(
        pdf_path=str(pdf_path),
        part_number=part_number,
        lcsc_id=lcsc_id,
        vendor_url=vendor_url,
        target_operating_point=target_op if len(target_op) > 1 else None,
        output_dir=str(out),
    )
    return {
        "part_number": pack.part_number,
        "pipeline_version": pack.pipeline_version,
        "hard_checks_passed": pack.passed_hard_checks(),
        "knowledge_pack": pack.to_dict(),
    }


def load_v3_knowledge_packs(project: str | Path) -> dict[str, dict]:
    """Discover all `*_knowledge_pack.json` files inside `<project>/数据手册/` or `<project>/仿真结果/`."""
    proj = Path(project)
    packs: dict[str, dict] = {}
    for sub in (proj / "数据手册", proj / "仿真结果"):
        if not sub.is_dir():
            continue
        for p in sorted(sub.rglob("*_knowledge_pack.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            key = str(data.get("part_number") or p.stem.replace("_knowledge_pack", ""))
            data["_pack_file"] = str(p)
            packs[key] = data
    return packs


def validate_v3_knowledge_pack_dict(pack_dict: dict[str, Any],
                                    target_operating_point: dict[str, float] | None = None,
                                    pkg_dir: Path | None = None) -> dict[str, Any]:
    """Validate a ComponentKnowledgePack dict using the dynamically loaded pipeline EngineeringValidator,
    with built-in fail-closed fallback for INT-001..003 / passive_magnetic / validation_issues."""
    issues: list[dict[str, Any]] = []
    mod = _import_v3_pipeline(pkg_dir=pkg_dir)
    if mod is not None:
        try:
            pins = [mod.PinDefinition(**p) for p in pack_dict.get("pins", [])]
            env_raw = pack_dict.get("operating_envelope") or {}
            env = mod.OperatingEnvelope(
                abs_max_ratings=env_raw.get("abs_max_ratings", {}),
                recommended_conditions=env_raw.get("recommended_conditions", {}),
                thermal_resistance=env_raw.get("thermal_resistance", {}),
                tj_max_c=env_raw.get("tj_max_c"),
                esd_ratings=env_raw.get("esd_ratings", {}),
                derating_notes=env_raw.get("derating_notes", []),
                source_pages=env_raw.get("source_pages", []),
            )
            tc_raw = pack_dict.get("typical_circuit")
            tc = None
            if isinstance(tc_raw, dict):
                tc = mod.TypicalCircuitIR(
                    circuit_name=tc_raw.get("circuit_name", ""),
                    ic_designator=tc_raw.get("ic_designator", "U1"),
                    source_pages=tc_raw.get("source_pages", []),
                    verified_external_only=bool(tc_raw.get("verified_external_only", False)),
                    external_components=[mod.ExternalComponentSpec(**c) for c in tc_raw.get("external_components", [])],
                    nets=[
                        mod.SchematicNet(
                            net_name=n["net_name"],
                            net_class=n.get("net_class", "signal"),
                            connections=[(str(c[0]), str(c[1])) for c in n.get("connections", [])],
                        )
                        for n in tc_raw.get("nets", [])
                    ],
                    design_equations=tc_raw.get("design_equations", []),
                    layout_constraints=tc_raw.get("layout_constraints", []),
                    excluded_internal_references=tc_raw.get("excluded_internal_references", []),
                )
            fp_raw = pack_dict.get("footprint")
            fp = None
            if isinstance(fp_raw, dict):
                ep = fp_raw.get("exposed_pad_mm")
                fp = mod.FootprintSpec(
                    **{k: v for k, v in fp_raw.items() if k != "exposed_pad_mm"},
                    exposed_pad_mm=tuple(ep) if isinstance(ep, (list, tuple)) and len(ep) == 2 else None,
                )
            sim_res = [mod.SimulationResource(**r) for r in pack_dict.get("simulation_resources", [])]
            pack = mod.ComponentKnowledgePack(
                part_number=pack_dict.get("part_number", "UNKNOWN"),
                manufacturer=pack_dict.get("manufacturer", ""),
                lcsc_id=pack_dict.get("lcsc_id", ""),
                component_category=pack_dict.get("component_category", "ic_or_module"),
                pins=pins, operating_envelope=env, typical_circuit=tc, footprint=fp,
                simulation_resources=sim_res,
            )
            res = mod.EngineeringValidator().validate(pack, target_operating_point)
            issues = [
                {"rule_id": i.rule_id, "severity": i.severity, "category": i.category, "message": i.message, "evidence": i.evidence}
                for i in res
            ]
            ver_tag = f"v{getattr(mod, '__version__', 'unknown')}"
            return {
                "part_number": pack.part_number,
                "validator": ver_tag,
                "issues": issues,
                "hard_fails": [i for i in issues if i["severity"] == "FAIL"],
                "warnings": [i for i in issues if i["severity"] == "WARN"],
                "passed": not any(i["severity"] == "FAIL" for i in issues),
            }
        except Exception as exc:
            issues.append({"rule_id": "DS-LOAD", "severity": "WARN", "category": "simulation",
                           "message": f"pipeline validator fallback engaged: {exc}", "evidence": ""})

    for item in pack_dict.get("validation_issues", []):
        if isinstance(item, dict):
            issues.append(item)
    tc_raw = pack_dict.get("typical_circuit")
    cat = pack_dict.get("component_category", "ic_or_module")
    if tc_raw is None:
        if cat in {"discrete", "electromechanical", "passive_magnetic"}:
            issues.append({
                "rule_id": "INT-001", "severity": "WARN", "category": "anti_internal_leak",
                "message": f"Missing typical_circuit IR (category={cat}).", "evidence": "",
            })
    elif isinstance(tc_raw, dict):
        if not tc_raw.get("verified_external_only", False):
            issues.append({
                "rule_id": "INT-002", "severity": "FAIL", "category": "anti_internal_leak",
                "message": "typical_circuit.verified_external_only is False", "evidence": "",
            })
        scan_copy = {k: v for k, v in tc_raw.items() if k != "excluded_internal_references"}
        blob = json.dumps(scan_copy, ensure_ascii=False).lower()
        forbidden = (
            "bandgap", "internal_osc", "error_amp", "thermal_shutdown", "internal_ldo",
            "comparator_int", "uvlo_block", "die_mosfet", "module_internal",
            "内部框图", "内部基准", "内部比较器", "模组原理图", "模组内部元件",
        )
        leaked = [kw for kw in forbidden if kw in blob]
        if leaked:
            issues.append({
                "rule_id": "INT-003", "severity": "FAIL", "category": "anti_internal_leak",
                "message": f"Internal block/module schematic leak detected: {leaked}",
                "evidence": ", ".join(leaked),
            })
    return {
        "part_number": pack_dict.get("part_number", "UNKNOWN"),
        "validator": "fallback",
        "issues": issues,
        "hard_fails": [i for i in issues if i.get("severity") == "FAIL"],
        "warnings": [i for i in issues if i.get("severity") == "WARN"],
        "passed": not any(i.get("severity") == "FAIL" for i in issues),
    }


def run_v3_selftest(pkg_dir: Path | None = None) -> bool:
    """Invoke the active datasheet pipeline's built-in offline selftest."""
    mod = _import_v3_pipeline(pkg_dir=pkg_dir)
    if mod is None:
        return False
    mod.run_selftest()
    return True
