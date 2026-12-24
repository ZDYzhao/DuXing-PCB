#!/usr/bin/env python3
"""
DuXing-PCB Reusable Datasheet-to-Schematic & Simulation Pipeline
================================================================
Module: duxing_datasheet_pipeline.py
Version: 3.2.1

Battle-tested against real component datasheets (MCU/Wi-Fi modules, LDOs,
Schottky diodes, and CAD/scanned electromechanical DIP switches).

Core Capabilities
-----------------
1. Multi-engine PDF extraction (`pypdfium2` -> `pdfplumber` -> `pypdf`) with
   automatic CJK/ToUnicode garble detection so Chinese/mixed PDFs never turn
   into corrupted characters.
2. First-class PDF Bookmark/Outline routing + Anti-TOC page filtering +
   keyword scoring, separating:
   - Internal Block Diagrams & Module Internal Schematics (QUARANTINED)
   - External Typical Application / Peripheral Schematics (REPLICATED)
   - Pure-CAD / Scanned Image-only Pages (AUTO-RENDERED FOR VISION)
3. Targeted `pdfplumber` table extraction (Markdown tables) ONLY on relevant
   pin/spec/footprint pages so weak LLMs do not misalign multi-column tables.
4. PDF Hyperlink Annotation (`/Annots` `/URI`) + text URL + vendor page +
   EasyEDA/LCSC crawler harvesting SPICE/IBIS/S-Param/STEP 3D/DXF footprints,
   hardware design guidelines, and errata with local disk caching.
5. Schema-locked 4-stage AI micro-task handoff with native Base64 Vision
   multimodal support (`OpenAICompatibleAdapter`) AND zero-API-key handoff
   bundle export.
6. 2-Stage Operating Curve Auto-Slicer, Direct Vector Digitizer & ROI Annotator
   (temperature, current/load, magnetic field/DC-bias, transient, RF, reflow):
   - Stage 1 (`direct_vector_data`): auto-calibrates linear/log10 axes (R^2>=0.985),
     samples PDF Cubic Bezier & polyline paths into exact (x, y) JSON/CSV tables,
     and matches target part number against multi-part legend ranges.
   - Stage 2 (`guided_vision_roi`): draws color-coded ROI selection boxes
     (`[PLOT_AREA]`, `[TARGET_LEGEND]`, `[CONDITION/SCALE]`) for raster/non-vector
     charts so Vision LLMs read the exact target region reliably.
7. Component-category-aware deterministic engineering validator (anti-internal
   leak guard, ERC, thermal/electrical derating, pad clearance & stencil ratio)
   + downstream exporters (JLCEDA CLI plan, SPICE testbench, curves CSV, report).

Dependencies
------------
- Core IR, crawler, LLM HTTP adapter, validator, exporters: Python 3.9+ stdlib.
- Recommended for real PDFs: `pypdfium2`, `pdfplumber`, `pypdf`.

Quick Usage
-----------
1) Zero-API-key mode (split + table extraction + URI/model harvest + PNG render):
   $ python duxing_datasheet_pipeline.py export-prompt --pdf chip.pdf --part ESP32-S3-WROOM-1U --render-images --out ./out

2) Full automated LLM pipeline (supports Vision models via --vision):
   $ python duxing_datasheet_pipeline.py analyze --pdf chip.pdf --part RS3236 --vision --vin 5.0 --ta 45 --ploss 0.5 --out ./out

3) Built-in offline self-test:
   $ python duxing_datasheet_pipeline.py --selftest
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


__version__ = "3.2.1"


# =============================================================================
# 1. Core Data Models (Intermediate Representation / Single Source of Truth)
# =============================================================================


@dataclass
class DatasheetSectionChunk:
    """A deterministically classified slice of a datasheet PDF."""

    section_type: str
    page_numbers: List[int]
    title: str
    text_excerpt: str
    tables_markdown: List[str] = field(default_factory=list)
    image_paths: List[str] = field(default_factory=list)
    is_internal_diagram_warning: bool = False
    is_visual_only: bool = False
    routing_source: str = "keyword"  # outline|keyword|outline+keyword|visual_fallback
    confidence: float = 0.0
    matched_keywords: List[str] = field(default_factory=list)


@dataclass
class PinDefinition:
    """Physical pin definition extracted from Pin Configuration / Pin Functions."""

    pin_number: str
    pin_name: str
    electrical_type: str = "passive"  # power_in|power_out|ground|input|output|bidirectional|passive|nc
    abs_max_v: Optional[float] = None
    abs_min_v: Optional[float] = None
    description: str = ""
    source_page: Optional[int] = None


@dataclass
class OperatingEnvelope:
    """Component operating limits, thermal model, and application constraints."""

    abs_max_ratings: Dict[str, Any] = field(default_factory=dict)
    recommended_conditions: Dict[str, Any] = field(default_factory=dict)
    thermal_resistance: Dict[str, float] = field(default_factory=dict)  # r_theta_ja, r_theta_jc, psi_jt (C/W)
    tj_max_c: Optional[float] = None
    esd_ratings: Dict[str, str] = field(default_factory=dict)
    derating_notes: List[str] = field(default_factory=list)
    source_pages: List[int] = field(default_factory=list)


@dataclass
class ExternalComponentSpec:
    """External discrete/passive component required to replicate a typical circuit."""

    designator: str
    category: str  # resistor|capacitor|inductor|diode|mosfet|ic|connector|ferrite|other
    value: str
    formula: str = ""
    tolerance: str = ""
    rating_requirement: str = ""
    package_hint: str = ""
    required: bool = True
    placement_rule: str = ""
    lcsc_part_hint: str = ""


@dataclass
class SchematicNet:
    """Logical net connecting pins of the target part and external components."""

    net_name: str
    net_class: str = "signal"  # power|ground|signal|high_speed|switch_node|feedback
    connections: List[Tuple[str, str]] = field(default_factory=list)


@dataclass
class TypicalCircuitIR:
    """Verified external typical application circuit ready for schematic replication."""

    circuit_name: str
    ic_designator: str = "U1"
    source_pages: List[int] = field(default_factory=list)
    verified_external_only: bool = False
    external_components: List[ExternalComponentSpec] = field(default_factory=list)
    nets: List[SchematicNet] = field(default_factory=list)
    design_equations: List[str] = field(default_factory=list)
    layout_constraints: List[str] = field(default_factory=list)
    excluded_internal_references: List[str] = field(default_factory=list)


@dataclass
class FootprintSpec:
    """Package geometry, PCB land pattern (pad footprint), and solder stencil rules."""

    package_name: str
    jedec_code: str = ""
    pin_count: int = 0
    pitch_mm: Optional[float] = None
    body_length_mm: Optional[float] = None
    body_width_mm: Optional[float] = None
    body_height_max_mm: Optional[float] = None
    pad_width_mm: Optional[float] = None
    pad_length_mm: Optional[float] = None
    pad_span_mm: Optional[float] = None
    exposed_pad_mm: Optional[Tuple[float, float]] = None
    thermal_via_spec: str = ""
    paste_mask_ratio: Optional[float] = None
    solder_mask_expansion_mm: Optional[float] = None
    lcsc_footprint_ref: str = ""
    source_pages: List[int] = field(default_factory=list)


@dataclass
class SimulationResource:
    """Discovered simulation models, CAD footprints, 3D models, curves, and vendor docs."""

    model_type: str  # spice|pspice|ltspice|ibis|s_parameter|step_3d|cad_footprint|design_guide|errata|curve_table|app_note|lcsc_meta
    url: str
    filename: str = ""
    source_domain: str = ""
    source_page: Optional[int] = None
    verified_accessible: Optional[bool] = None
    extracted_curves: List[Dict[str, Any]] = field(default_factory=list)
    notes: str = ""


@dataclass
class CurveROIAnnotation:
    """A labeled ROI bounding box guiding AI/human readers on a sliced curve image."""

    role: str  # plot_area|target_legend|legend_item|condition_or_scale
    bbox_pt: Tuple[float, float, float, float]
    label: str = ""


@dataclass
class DigitizedCurveSeries:
    """Numerically digitized (x, y) data points extracted directly from PDF vector paths."""

    series_label: str
    dash_style: str = "solid"
    condition_tag: str = ""
    is_target_part: bool = True
    points: List[Tuple[float, float]] = field(default_factory=list)
    points_pt: List[Tuple[float, float]] = field(default_factory=list)


@dataclass
class CurveFigureCrop:
    """An individually sliced high-DPI characteristic curve with direct data + ROI boxes."""

    crop_id: str
    page_number: int
    bbox_pt: Tuple[float, float, float, float]
    image_path: str
    annotated_image_path: str = ""
    title: str = ""
    impact_factors: List[str] = field(default_factory=list)
    detection_method: str = "vector_frame"
    extraction_mode: str = "guided_vision_roi"  # direct_vector_data | guided_vision_roi
    x_axis_info: Dict[str, Any] = field(default_factory=dict)
    y_axis_info: Dict[str, Any] = field(default_factory=dict)
    digitized_series: List[DigitizedCurveSeries] = field(default_factory=list)
    roi_boxes: List[CurveROIAnnotation] = field(default_factory=list)
    nearby_text: str = ""


@dataclass
class ValidationIssue:
    """Single deterministic check result."""

    rule_id: str
    severity: str  # PASS|WARN|FAIL
    category: str  # anti_internal_leak|erc|operating_margin|footprint|simulation
    message: str
    evidence: str = ""


@dataclass
class ComponentKnowledgePack:
    """Unified, versioned output artifact for downstream EDA & AI agents."""

    part_number: str
    manufacturer: str = ""
    lcsc_id: str = ""
    component_category: str = "ic_or_module"  # ic_or_module|discrete|electromechanical
    datasheet_path: str = ""
    pipeline_version: str = __version__
    extraction_meta: Dict[str, Any] = field(default_factory=dict)
    sections: List[DatasheetSectionChunk] = field(default_factory=list)
    pins: List[PinDefinition] = field(default_factory=list)
    operating_envelope: OperatingEnvelope = field(default_factory=OperatingEnvelope)
    typical_circuit: Optional[TypicalCircuitIR] = None
    footprint: Optional[FootprintSpec] = None
    simulation_resources: List[SimulationResource] = field(default_factory=list)
    curve_crops: List[CurveFigureCrop] = field(default_factory=list)
    validation_issues: List[ValidationIssue] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def passed_hard_checks(self) -> bool:
        return not any(item.severity == "FAIL" for item in self.validation_issues)


# =============================================================================
# 2. Battle-Tested Multi-Engine Datasheet Splitter & Anti-Confusion Classifier
# =============================================================================


class DatasheetSplitter:
    """
    Deterministically parses real-world component datasheets BEFORE any LLM call:
    - Multi-engine text extraction (`pypdfium2` -> `pdfplumber` -> `pypdf`) with
      garbled-font detection.
    - PDF Bookmark/Outline range routing + Anti-TOC page filtering.
    - Explicit quarantine of Internal Block Diagrams AND Module Internal Schematics.
    - Auto-detection & rendering of pure-CAD / scanned image-only pages.
    - Targeted `pdfplumber` Markdown table extraction for pin/spec/footprint pages.
    - PDF `/Annots` `/URI` clickable link harvesting (catches hidden STEP/DXF/SPICE).
    """

    SECTION_PATTERNS: Dict[str, List[Tuple[str, float]]] = {
        "features_overview": [
            (r"\bfeatures\b", 2.5),
            (r"\bapplications\b", 1.8),
            (r"\bdescription\b", 1.8),
            (r"\bdevice\s+information\b", 2.0),
            (r"\bproduct\s+specification\b", 2.5),
            (r"\bscope\b", 1.5),
            (r"模组概述|产品概述|适用范围|(?<![电气功耗开关典型])特性|主要特点|应用场景", 2.8),
        ],
        "pin_config": [
            (r"\bpin\s+configuration", 3.8),
            (r"\bpin\s+functions?\b", 3.8),
            (r"\bpin\s+description", 3.5),
            (r"\bpinout\b", 3.2),
            (r"\bterminal\s+functions?\b", 3.2),
            (r"\bstrapping\s+(pins?|管脚)", 3.0),
            (r"\bpinning\b|引脚定义|引脚信息|引脚排列|管脚说明|管脚定义|管脚布局|引脚功能", 4.0),
        ],
        "operating_conditions": [
            (r"\babsolute\s+maximum\s+ratings?\b", 4.2),
            (r"\bmaximum\s+ratings?\b", 3.6),
            (r"\brecommended\s+operating\s+conditions?\b", 4.2),
            (r"\bthermal\s+(information|characteristics)\b", 3.2),
            (r"\besd\s+ratings?\b|静电放电", 2.6),
            (r"\bcontact\s+rating\b|\boperating\s+temperature\s+range\b", 3.2),
            (r"\blimiting\s+values\b|\b(reflow|flow)\s+soldering\s+profile\b|\breflow\s+profile\b|\bsolder\s*ability\b|回流焊(温度)?曲线|炉温曲线|可焊性|电磁特性", 3.2),
            (r"R[\s_]?[θΘ]JA|RthJA|RthetaJA|junction\s+temperature", 2.2),
            (r"极限参数|绝对最大额定值|建议工作条件|推荐工作条件|热阻|工作温度范围|适用条件", 4.2),
        ],
        "electrical_specs": [
            (r"\belectrical\s+characteristics\b", 3.8),
            (r"\bswitching\s+characteristics\b", 3.0),
            (r"\btiming\s+requirements?\b", 2.6),
            (r"\bperformance\s+and\s+test\s+description\b", 3.0),
            (r"\bforward\s+voltage\b|\breverse\s+current\b", 2.4),
            (r"\bmagnetic\s+characteristics\b|\belectrical\s+performance\b|电性能参数|电性参数|电学参数|电气特性|直流电气特性|功耗特性|射频|开关特性", 3.8),
        ],
        "internal_block_diagram": [
            (r"\b(functional\s+|internal\s+|output\s+)?block\s+diagram\b", 4.8),
            (r"\binternal\s+block\s+diagram\b", 4.8),
            (r"\binternal\s+schematic\b", 4.8),
            (r"\bmodule\s+schematic\b", 4.8),
            (r"\bequivalent\s+(input|output|internal)?\s*circuit\b", 3.8),
            (r"\bchip\s+architecture\b", 3.0),
            (r"内部框图|功能框图|内部原理图|模组原理图|模块内部原理图|模组内部元件的电路图|内部等效电路", 5.0),
        ],
        "typical_application": [
            (r"\btypical\s+application(\s+circuit|\s+schematic)?\b", 4.8),
            (r"\bperipheral\s+schematic\b", 4.8),
            (r"\bapplication\s+and\s+implementation\b", 4.2),
            (r"\bdetailed\s+design\s+procedure\b", 3.6),
            (r"\breference\s+design\b", 3.2),
            (r"\bexternal\s+component\s+selection\b", 3.4),
            (r"\blayout\s+guidelines?\b", 2.6),
            (r"\bwiring\s+diagrams?\b|\bpower\s+supply\s+schemes?\b|典型应用电路|应用电路|外围设计原理图|外围应用电路|参考电路|外围电路|设计指南|元器件选型", 5.0),
        ],
        "package_footprint": [
            (r"\bpackage\s+(outline|dimensions?|information|mechanical)\b", 4.2),
            (r"\brecommended\s+land\s+pattern\b|\bland\s+pattern\b", 4.8),
            (r"\bpcb\s+footprint\b|\brecommended\s+pcb\s+layout\b", 4.8),
            (r"\bsolder\s+paste\s+(stencil|example)\b", 3.6),
            (r"\bmechanical\s+data\b", 3.2),
            (r"\bdimensions?\s+in\s+millimeters?\b", 3.8),
            (r"\b(mounting|land|style\s+and|appearance\s+and)\s+dimensions\b|\bland\s+pattern\s+designing\b|封装尺寸|封装信息|规格尺寸|推荐\s*PCB\s*封装图|模组尺寸和\s*PCB\s*封装|推荐焊盘|焊盘封装|钢网开口|外形尺寸", 5.0),
        ],
        "simulation_curves": [
            (r"\btypical\s+(performance\s+)?characteristics\b", 4.0),
            (r"\bcharacteristics?\s+curves?\b|\boperating\s+curves?\b", 3.8),
            (r"\b(vs\.?|versus)\s+(temperature|load|current|voltage|frequency|magnetic|flux|field|dc\s+bias|time)\b", 3.4),
            (r"\b(derating\s+curve|forward\s+current\s+derating|transient\s+response|surge\s+current)\b", 3.2),
            (r"\b(b-h\s+curve|magnetic\s+field|flux\s+density|hall\s+sensitivity|inductance\s+vs|dc\s+bias|core\s+loss)\b", 3.6),
            (r"\b(bode\s+plot|psrr|soa|reflow\s+(soldering\s+)?profile|limit\s+profile|standard\s+profile|rated\s+current\s+is\s+derated|impedance\s+vs)\b", 3.0),
            (r"\bspice\b|\bpspice\b|\bltspice\b|\bibis\b|\bwebench\b|\bs-parameter\b", 3.6),
            (r"\brelated\s+(documentation|resources)\b", 2.4),
            (r"\btransfer\s+characteristics\b|\bmagnetic\s+performance\b|\bproduct\s+characteristic\s+curve\b|\bdc\s+current\s+gain\b|impedance\s*\[|frequency\s*\[|典型特性曲线|输出特性曲线|产品特性曲线图|特性曲线|温度曲线|电流曲线|随温度变化|磁感应强度|磁场|磁通密度|直流偏置|感量|霍尔|效率曲线|仿真模型|降额曲线|回流焊(温度)?曲线|炉温曲线|相关文档和资源", 3.8),
        ],
    }

    # Bookmark-title specific routing rules (high precision)
    OUTLINE_RULES: List[Tuple[str, re.Pattern[str]]] = [
        ("internal_block_diagram", re.compile(
            r"(functional\s+block\s+diagram|internal\s+block|internal\s+schematic|module\s+schematic|"
            r"功能框图|内部框图|内部原理图|模组原理图|模块原理图)", re.IGNORECASE)),
        ("typical_application", re.compile(
            r"(typical\s+application|peripheral\s+schematic|application\s+and\s+implementation|reference\s+design|"
            r"典型应用|外围设计原理图|外围电路|参考电路)", re.IGNORECASE)),
        ("pin_config", re.compile(
            r"(pin\s+config|pin\s+function|pin\s+def|pinout|strapping|管脚定义|管脚布局|引脚定义|引脚排列)", re.IGNORECASE)),
        ("package_footprint", re.compile(
            r"(package\s+outline|package\s+dim|land\s+pattern|pcb\s+footprint|mechanical\s+data|dimensions|"
            r"模组尺寸|封装尺寸|封装图|推荐焊盘|外形尺寸)", re.IGNORECASE)),
        ("operating_conditions", re.compile(
            r"(absolute\s+max|maximum\s+rating|recommended\s+operating|thermal\s+info|esd|reflow|产品处理|炉温|"
            r"绝对最大额定值|建议工作条件|推荐工作条件|极限参数)", re.IGNORECASE)),
        ("electrical_specs", re.compile(
            r"(electrical\s+char|switching\s+char|power\s+consumption|rf\s+char|电气特性|功耗特性|射频)", re.IGNORECASE)),
        ("simulation_curves", re.compile(
            r"(typical\s+(performance\s+)?char|curves|simulation|related\s+doc|resources|特性曲线|相关文档和资源)", re.IGNORECASE)),
        ("features_overview", re.compile(
            r"(overview|features|description|applications|模组概述|产品概述|概述)", re.IGNORECASE)),
    ]

    VISUAL_PRIORITY_SECTIONS = {
        "pin_config",
        "typical_application",
        "package_footprint",
        "simulation_curves",
        "visual_only_pages",
    }

    TABLE_PRIORITY_SECTIONS = {
        "pin_config",
        "operating_conditions",
        "electrical_specs",
        "package_footprint",
    }

    INTERNAL_DIAGRAM_REGEX = re.compile(
        r"(functional\s+block\s+diagram|internal\s+block\s+diagram|internal\s+schematic|"
        r"module\s+schematic|equivalent\s+circuit|"
        r"内部框图|功能框图|内部原理图|模组原理图|模组内部元件的电路图|内部等效电路)",
        re.IGNORECASE,
    )

    URL_REGEX = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)

    def __init__(
        self,
        max_chars_per_section: int = 14000,
        render_images: bool = False,
        render_scale: float = 1.8,
        max_rendered_pages_per_section: int = 4,
        extract_tables: bool = True,
        max_table_pages_per_section: int = 4,
        low_text_threshold: int = 80,
    ) -> None:
        self.max_chars_per_section = max_chars_per_section
        self.render_images = render_images
        self.render_scale = render_scale
        self.max_rendered_pages_per_section = max_rendered_pages_per_section
        self.extract_tables = extract_tables
        self.max_table_pages_per_section = max_table_pages_per_section
        self.low_text_threshold = low_text_threshold

    @staticmethod
    def _normalize_text(text: str) -> str:
        # Replace PDF control glyphs (e.g. CorelDRAW \x01 spaces, \x00 nulls) cleanly
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        return "\n".join(ln for ln in lines if ln)

    @staticmethod
    def _strip_running_headers_footers(pages: Sequence[Tuple[int, str]]) -> Dict[int, str]:
        """
        Remove repeating running header/footer lines (appearing in top 5 or bottom 3
        lines on >=50% of pages when total_pages>=4) for clean keyword classification.
        """
        if len(pages) < 4:
            return {pno: txt for pno, txt in pages}

        from collections import Counter

        edge_counter: Counter[str] = Counter()
        page_lines: Dict[int, List[str]] = {}
        for pno, txt in pages:
            lns = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            page_lines[pno] = lns
            edge = set(lns[:8] + lns[-3:])
            for ln in edge:
                # Normalize page numbers like "Page No. 3/8" -> "Page No. #/#"
                canon = re.sub(r"\b\d+(?:/\d+)?\b", "#", ln)
                if len(canon) >= 6:
                    edge_counter[canon] += 1

        threshold = max(3, int(len(pages) * 0.5))
        repeated = {k for k, cnt in edge_counter.items() if cnt >= threshold}

        cleaned: Dict[int, str] = {}
        for pno, lns in page_lines.items():
            kept = []
            for idx, ln in enumerate(lns):
                is_edge = idx < 8 or idx >= len(lns) - 3
                canon = re.sub(r"\b\d+(?:/\d+)?\b", "#", ln)
                if is_edge and canon in repeated:
                    continue
                kept.append(ln)
            cleaned[pno] = "\n".join(kept)
        return cleaned

    @staticmethod
    def is_garbled_text(text: str) -> bool:
        """
        Detect broken ToUnicode CMap extraction (e.g. pypdf decoding Chinese CIDFonts
        into Sinhala/Malayalam/Tamil/Devanagari/Replacement characters).
        """
        if not text or len(text) < 20:
            return False
        non_ws = [ch for ch in text if not ch.isspace()]
        if not non_ws:
            return False
        weird = 0
        for ch in non_ws:
            cp = ord(ch)
            # Replacement char or unexpected Indic/Sinhala/Ethiopic/Private-Use glyphs in EDA datasheets
            if (
                cp == 0xFFFD
                or (0x0900 <= cp <= 0x0DFF)  # Devanagari..Sinhala
                or (0x0E00 <= cp <= 0x13FF)  # Thai..Cherokee
                or (0xE000 <= cp <= 0xF8FF)  # Private Use Area
            ):
                weird += 1
        return (weird / len(non_ws)) > 0.08

    @staticmethod
    def is_toc_page(text: str) -> bool:
        """Detect Table of Contents pages so they do not pollute section matching."""
        if not text:
            return False
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        head = "\n".join(lines[:4])
        has_toc_header = bool(
            re.search(r"^(目\s*录|table\s+of\s+contents|contents)$", head, flags=re.IGNORECASE | re.MULTILINE)
        )
        # Count lines looking like "1.2 Something .... 14" or "3.1 管脚布局 10"
        toc_line_hits = sum(
            1
            for ln in lines
            if re.search(r"(\.{3,}\s*\d{1,3}$|^\d+(\.\d+)*\s+\S.{2,60}\s+\d{1,3}$)", ln)
        )
        if has_toc_header and toc_line_hits >= 2:
            return True
        if toc_line_hits >= 6 and (toc_line_hits / max(len(lines), 1)) >= 0.35:
            return True
        return False

    @staticmethod
    def is_revision_or_disclaimer_page(text: str) -> bool:
        """Detect Revision History / Disclaimer pages so cross-references don't pollute sections."""
        if not text:
            return False
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        head = "\n".join(lines[:4])
        if re.search(
            r"^(修订历史|修订履历|revision\s+history|document\s+revision\s+history|revision\s+of\s+resume|change\s+log|"
            r"data\s+sheet\s+status|免责声明和版权公告|disclaimer\s+and\s+copyright|legal\s+notice|important\s+notice)$",
            head,
            flags=re.IGNORECASE | re.MULTILINE,
        ):
            return True
        if re.search(r"(修订历史|修订履历|revision\s+history|revision\s+of\s+resume)", head, flags=re.IGNORECASE) and re.search(
            r"(发布说明|修订内容|release\s+notes|description|date|version)", "\n".join(lines[:10]), flags=re.IGNORECASE
        ):
            return True
        return False

    def extract_pages_text(self, pdf_path: str) -> Tuple[List[Tuple[int, str]], str]:
        """
        Extract 1-indexed (page_number, text) pairs.
        Priority: pypdfium2 (fast + accurate CJK CMap) -> pdfplumber -> pypdf.
        Automatically switches engine if garbled CMap output is detected.
        Returns: (pages, engine_used)
        """
        path = Path(pdf_path)
        if not path.exists():
            raise FileNotFoundError(f"Datasheet PDF not found: {pdf_path}")

        engines = [
            ("pypdfium2", self._extract_via_pypdfium2),
            ("pdfplumber", self._extract_via_pdfplumber),
            ("pypdf", self._extract_via_pypdf),
        ]
        best_fallback: Optional[Tuple[List[Tuple[int, str]], str]] = None

        for name, fn in engines:
            try:
                pages = fn(path)
            except ImportError:
                continue
            except Exception:
                continue

            sample = "\n".join(txt for _, txt in pages[:5] if txt)
            if not self.is_garbled_text(sample):
                return pages, name
            if best_fallback is None:
                best_fallback = (pages, f"{name}(garbled_warning)")

        if best_fallback is not None:
            return best_fallback
        raise RuntimeError(
            "PDF text extraction requires `pypdfium2`, `pdfplumber`, or `pypdf`. "
            "Install with: pip install pypdfium2 pdfplumber pypdf"
        )

    def _extract_via_pypdfium2(self, path: Path) -> List[Tuple[int, str]]:
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(str(path))
        pages: List[Tuple[int, str]] = []
        try:
            for idx in range(len(doc)):
                page = doc[idx]
                tp = page.get_textpage()
                txt = tp.get_text_range() or ""
                tp.close()
                page.close()
                pages.append((idx + 1, self._normalize_text(txt)))
        finally:
            doc.close()
        return pages

    def _extract_via_pdfplumber(self, path: Path) -> List[Tuple[int, str]]:
        import pdfplumber  # type: ignore

        pages: List[Tuple[int, str]] = []
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                pages.append((idx, self._normalize_text(txt)))
        return pages

    def _extract_via_pypdf(self, path: Path) -> List[Tuple[int, str]]:
        import pypdf  # type: ignore

        logging.getLogger("pypdf").setLevel(logging.ERROR)
        reader = pypdf.PdfReader(str(path))
        pages: List[Tuple[int, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = page.extract_text() or ""
            pages.append((idx, self._normalize_text(txt)))
        return pages

    def extract_outline_and_uri_links(
        self, pdf_path: str, total_pages: int
    ) -> Tuple[List[Tuple[int, int, str, int]], List[Tuple[int, str]]]:
        """
        Use pypdf metadata parser to extract:
        1. Hierarchical PDF outline bookmarks as `(start_page, end_page, title, depth)`
        2. Clickable `/Annots` -> `/A` -> `/URI` links as `(page_num, url)`
        """
        try:
            import pypdf  # type: ignore
        except ImportError:
            return [], []

        logging.getLogger("pypdf").setLevel(logging.ERROR)
        reader = pypdf.PdfReader(str(pdf_path))

        # 1) Flatten outline bookmarks
        flat: List[Tuple[int, str, int]] = []

        def _walk(items: Any, depth: int = 0) -> None:
            for item in items:
                if isinstance(item, list):
                    _walk(item, depth + 1)
                else:
                    try:
                        pno = reader.get_destination_page_number(item) + 1
                    except Exception:
                        pno = None
                    title = str(getattr(item, "title", "") or "").strip()
                    if pno and title:
                        flat.append((pno, title, depth))

        try:
            if isinstance(reader.outline, list):
                _walk(reader.outline)
        except Exception:
            pass

        outline_ranges: List[Tuple[int, int, str, int]] = []
        for idx, (start_p, title, depth) in enumerate(flat):
            end_p = total_pages
            for next_p, _, next_depth in flat[idx + 1 :]:
                if next_depth <= depth and next_p >= start_p:
                    # Include boundary page if next sibling starts on a later page
                    end_p = next_p - 1 if next_p > start_p else start_p
                    break
            end_p = max(start_p, min(end_p, total_pages))
            outline_ranges.append((start_p, end_p, title, depth))

        # 2) Extract clickable URI annotations
        uri_links: List[Tuple[int, str]] = []
        seen_uri = set()
        for pno, page in enumerate(reader.pages, start=1):
            annots = page.get("/Annots") or []
            for a in annots:
                try:
                    obj = a.get_object()
                    act = obj.get("/A")
                    if act and "/URI" in act:
                        u = str(act["/URI"]).strip()
                        if u.startswith(("http://", "https://")) and u not in seen_uri:
                            seen_uri.add(u)
                            uri_links.append((pno, u))
                except Exception:
                    pass

        return outline_ranges, uri_links

    def _map_outline_to_sections(
        self, outline_ranges: Sequence[Tuple[int, int, str, int]]
    ) -> Dict[str, List[Tuple[int, str]]]:
        """Map PDF bookmark ranges to semantic sections."""
        mapped: Dict[str, List[Tuple[int, str]]] = {sec: [] for sec in self.SECTION_PATTERNS}
        for start_p, end_p, title, _ in outline_ranges:
            for sec, pat in self.OUTLINE_RULES:
                if pat.search(title):
                    for pno in range(start_p, end_p + 1):
                        mapped[sec].append((pno, f"bookmark:{title}"))
                    break
        return mapped

    def classify_page(self, page_num: int, text: str) -> Dict[str, Tuple[float, List[str]]]:
        """Score a single non-TOC page against all semantic datasheet sections."""
        scores: Dict[str, Tuple[float, List[str]]] = {}
        for sec, patterns in self.SECTION_PATTERNS.items():
            total = 0.0
            matched: List[str] = []
            for pat, weight in patterns:
                hits = re.findall(pat, text, flags=re.IGNORECASE)
                if hits:
                    total += weight * (1.0 + 0.25 * min(len(hits) - 1, 4))
                    matched.append(pat)
            if total > 0:
                scores[sec] = (round(total, 2), matched)
        return scores

    @staticmethod
    def _extract_tables_markdown(pdf_path: str, page_numbers: Sequence[int]) -> List[str]:
        """Use pdfplumber selectively on targeted pages to emit clean Markdown tables."""
        if not Path(pdf_path).exists():
            return []
        try:
            import pdfplumber  # type: ignore
        except ImportError:
            return []

        md_tables: List[str] = []
        try:
            with pdfplumber.open(str(pdf_path)) as pdf:
                for pno in page_numbers:
                    idx = pno - 1
                    if not (0 <= idx < len(pdf.pages)):
                        continue
                    tables = pdf.pages[idx].extract_tables() or []
                    for ti, tbl in enumerate(tables, start=1):
                        rows = []
                        for row in tbl:
                            if not row:
                                continue
                            cells = [
                                re.sub(r"\s+", " ", (c or "").strip()).replace("|", "\\|")
                                for c in row
                            ]
                            if any(cells):
                                rows.append(cells)
                        if len(rows) < 2:
                            continue
                        col_n = max(len(r) for r in rows)
                        norm_rows = [r + [""] * (col_n - len(r)) for r in rows]
                        header = "| " + " | ".join(norm_rows[0]) + " |"
                        sep = "| " + " | ".join(["---"] * col_n) + " |"
                        body = ["| " + " | ".join(r) + " |" for r in norm_rows[1:35]]
                        md_tables.append(
                            f"#### [Page {pno} Table {ti}]\n" + "\n".join([header, sep] + body)
                        )
        except Exception:
            return []
        return md_tables

    @staticmethod
    def infer_component_category(all_text: str, filename: str = "") -> str:
        """Infer component category: ic_or_module | passive_magnetic | discrete | electromechanical."""
        blob = (filename + "\n" + all_text[:5000]).lower()
        if re.search(
            r"(\b(mcu|microcontroller|wi-?fi|bluetooth|linear\s+regulator|buck\s+converter|"
            r"boost\s+converter|ldo|esp32|stm32|op-?amp|transceiver|driver\s+ic|"
            r"hall[-\s]?effect\s+sensor|hall\s+sensor|current\s+sensor)\b|"
            r"模组|单片机|微处理器|线性稳压器|稳压器|霍尔传感器|霍尔开关|霍尔电流传感器|电流传感器|芯片技术规格书)",
            blob,
        ):
            return "ic_or_module"
        if re.search(
            r"(\b(ferrite\s+beads?|chip\s+inductors?|chip\s+coils?|power\s+inductors?|common[-\s]?mode\s+choke)\b|"
            r"磁珠|铁氧体磁珠|功率电感|贴片电感|共模电感)",
            blob,
        ):
            return "passive_magnetic"
        if re.search(
            r"(\b(dip\s+switch|tact\s+switch|rotary\s+switch|slide\s+switch|connector|pin\s+header|"
            r"socket|relay|fuse)\b|拨码开关|按键开关|轻触开关|连接器|排针|继电器|保险丝)",
            blob,
        ):
            return "electromechanical"
        if re.search(
            r"(\b(schottky|rectifier|zener|tvs\s+diode|switching\s+diode|mosfet|bjt|darlington|transistor)\b|"
            r"肖特基|二极管|达林顿管|三极管|场效应管)",
            blob,
        ):
            return "discrete"
        return "ic_or_module"

    def split(
        self,
        pdf_path: str,
        image_output_dir: Optional[str] = None,
        min_score: float = 2.0,
    ) -> Tuple[List[DatasheetSectionChunk], List[Tuple[int, str]], Dict[str, Any]]:
        """
        Split a real datasheet PDF into verified semantic chunks.
        Returns: (sections, discovered_page_urls, extraction_meta)
        """
        pages, engine_used = self.extract_pages_text(pdf_path)
        total_pages = len(pages)
        page_text_map = {pno: txt for pno, txt in pages}

        outline_ranges, uri_links = self.extract_outline_and_uri_links(pdf_path, total_pages)
        outline_buckets = self._map_outline_to_sections(outline_ranges)

        # Combine URI annotation links + plain-text URLs
        discovered_urls: List[Tuple[int, str]] = list(uri_links)
        seen_urls = {u for _, u in discovered_urls}

        toc_pages: List[int] = []
        meta_pages_excluded: List[int] = []
        visual_only_pages: List[int] = []
        keyword_buckets: Dict[str, Dict[int, Tuple[float, List[str]]]] = {
            sec: {} for sec in self.SECTION_PATTERNS
        }

        scoring_text_map = self._strip_running_headers_footers(pages)

        for page_num, text in pages:
            for url in self.URL_REGEX.findall(text):
                clean_url = url.rstrip(".,;:")
                if clean_url not in seen_urls:
                    seen_urls.add(clean_url)
                    discovered_urls.append((page_num, clean_url))

            if self.is_toc_page(text):
                toc_pages.append(page_num)
                continue

            if self.is_revision_or_disclaimer_page(text):
                meta_pages_excluded.append(page_num)
                continue

            if len(text) < self.low_text_threshold or self.is_garbled_text(text):
                visual_only_pages.append(page_num)

            scores = self.classify_page(page_num, scoring_text_map.get(page_num, text))
            for sec, (score, matched) in scores.items():
                if score >= min_score:
                    keyword_buckets[sec][page_num] = (score, matched)

        excluded_pages = set(toc_pages) | set(meta_pages_excluded)
        outline_page_owners: Dict[int, set] = {}
        for osec, pairs in outline_buckets.items():
            for pno, _ in pairs:
                if pno not in excluded_pages:
                    outline_page_owners.setdefault(pno, set()).add(osec)

        quarantined_outline_pages = {pno for pno, _ in outline_buckets.get("internal_block_diagram", [])}

        chunks: List[DatasheetSectionChunk] = []
        for sec in self.SECTION_PATTERNS:
            outline_hits = {
                pno: label
                for pno, label in outline_buckets.get(sec, [])
                if pno not in excluded_pages
            }
            kw_hits = {pno: val for pno, val in keyword_buckets[sec].items() if pno not in excluded_pages}

            if sec == "typical_application":
                for qp in quarantined_outline_pages:
                    kw_hits.pop(qp, None)

            if outline_hits and sec in {
                "features_overview",
                "pin_config",
                "internal_block_diagram",
                "typical_application",
                "package_footprint",
                "simulation_curves",
            }:
                for pno in list(kw_hits.keys()):
                    owners = outline_page_owners.get(pno, set())
                    if owners and sec not in owners:
                        kw_hits.pop(pno, None)

            all_pages = sorted(set(outline_hits.keys()) | set(kw_hits.keys()))
            if not all_pages:
                continue

            # Compute per-page combined score (outline bookmark carries strong priority)
            scored_items: List[Tuple[int, float, List[str]]] = []
            used_outline = bool(outline_hits)
            used_kw = bool(kw_hits)
            for pno in all_pages:
                sc = 0.0
                kws: List[str] = []
                if pno in outline_hits:
                    sc += 5.5
                    kws.append(outline_hits[pno])
                if pno in kw_hits:
                    sc += kw_hits[pno][0]
                    kws.extend(kw_hits[pno][1])
                scored_items.append((pno, round(sc, 2), kws))

            routing_source = (
                "outline+keyword"
                if (used_outline and used_kw)
                else ("outline" if used_outline else "keyword")
            )
            avg_score = sum(x[1] for x in scored_items) / len(scored_items)
            confidence = round(min(1.0, avg_score / 7.5), 2)
            all_kw = sorted({kw for x in scored_items for kw in x[2]})

            assembled_parts: List[str] = []
            used_chars = 0
            has_internal_warning = sec == "internal_block_diagram"
            for pno, _, _ in scored_items:
                txt = page_text_map.get(pno, "")
                if sec == "typical_application" and self.INTERNAL_DIAGRAM_REGEX.search(txt):
                    has_internal_warning = True
                header = f"\n--- [Page {pno}] ---\n"
                remain = self.max_chars_per_section - used_chars
                if remain <= len(header) + 50:
                    break
                snippet = txt[: remain - len(header)]
                assembled_parts.append(header + snippet)
                used_chars += len(header) + len(snippet)

            # Extract structured Markdown tables selectively on tabular sections
            tables_md: List[str] = []
            if self.extract_tables and sec in self.TABLE_PRIORITY_SECTIONS:
                table_pages = [
                    x[0]
                    for x in sorted(scored_items, key=lambda x: x[1], reverse=True)[
                        : self.max_table_pages_per_section
                    ]
                ]
                tables_md = self._extract_tables_markdown(pdf_path, sorted(table_pages))

            # Render key pages for visual inspection (circuit diagrams, footprints, pinouts)
            rendered_imgs: List[str] = []
            if (
                self.render_images
                and image_output_dir
                and sec in self.VISUAL_PRIORITY_SECTIONS
            ):
                # Prioritize outline-matched & sparse-text graphic pages (e.g. circuit/footprint drawings)
                ranked_for_vision = sorted(
                    scored_items,
                    key=lambda x: (
                        1 if x[0] in outline_hits else 0,
                        1 if len(page_text_map.get(x[0], "")) < 900 else 0,
                        x[1],
                    ),
                    reverse=True,
                )
                top_pages = sorted(x[0] for x in ranked_for_vision[: self.max_rendered_pages_per_section])
                rendered_imgs = self._render_pages(
                    pdf_path, top_pages, image_output_dir, prefix=sec
                )

            chunks.append(
                DatasheetSectionChunk(
                    section_type=sec,
                    page_numbers=all_pages,
                    title=sec.replace("_", " ").title(),
                    text_excerpt="".join(assembled_parts).strip(),
                    tables_markdown=tables_md,
                    image_paths=rendered_imgs,
                    is_internal_diagram_warning=has_internal_warning,
                    is_visual_only=all(p in visual_only_pages for p in all_pages),
                    routing_source=routing_source,
                    confidence=confidence,
                    matched_keywords=all_kw,
                )
            )

        # Auto-fallback section for pure-CAD / scanned image PDFs or zero/low-text pages
        if visual_only_pages:
            rendered_vis: List[str] = []
            if image_output_dir:
                # Always render visual-only pages even if render_images=False, because text is unusable!
                rendered_vis = self._render_pages(
                    pdf_path,
                    visual_only_pages[: self.max_rendered_pages_per_section],
                    image_output_dir,
                    prefix="visual_only",
                )
            vis_text = "\n".join(
                f"--- [Page {pno} (Visual/CAD Drawing, {len(page_text_map.get(pno, ''))} chars)] ---\n"
                f"{page_text_map.get(pno, '')}"
                for pno in visual_only_pages
            )
            chunks.append(
                DatasheetSectionChunk(
                    section_type="visual_only_pages",
                    page_numbers=visual_only_pages,
                    title="Visual / CAD Drawing Pages (Requires Vision Model)",
                    text_excerpt=vis_text.strip(),
                    image_paths=rendered_vis,
                    is_visual_only=True,
                    routing_source="visual_fallback",
                    confidence=1.0,
                    matched_keywords=["low_text_or_cad_drawing"],
                )
            )

        all_text_preview = "\n".join(txt for _, txt in pages[:5])
        meta = {
            "total_pages": total_pages,
            "text_engine": engine_used,
            "bookmark_count": len(outline_ranges),
            "toc_pages_excluded": toc_pages,
            "meta_pages_excluded": meta_pages_excluded,
            "visual_only_pages": visual_only_pages,
            "uri_annotation_links_count": len(uri_links),
            "inferred_category": self.infer_component_category(
                all_text_preview, os.path.basename(pdf_path)
            ),
        }
        return chunks, discovered_urls, meta

    def _render_pages(
        self, pdf_path: str, page_numbers: Sequence[int], output_dir: str, prefix: str
    ) -> List[str]:
        """Render targeted datasheet pages one at a time via pypdfium2 (low memory)."""
        if not Path(pdf_path).exists():
            return []
        try:
            import pypdfium2 as pdfium  # type: ignore
        except ImportError:
            return []

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: List[str] = []
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            for pno in page_numbers:
                idx = pno - 1
                if 0 <= idx < len(pdf):
                    page = pdf[idx]
                    bitmap = page.render(scale=self.render_scale)
                    pil_img = bitmap.to_pil()
                    out_file = out_dir / f"{prefix}_p{pno}.png"
                    pil_img.save(str(out_file))
                    saved.append(str(out_file))
                    page.close()
        finally:
            pdf.close()
        return saved




# =============================================================================
# 2.5. Real-World Operating Curve Auto-Slicer, Vector Digitizer & ROI Annotator
# =============================================================================


class CharacteristicCurveExtractor:
    """
    2-Stage Deterministic-First Operating Curve Extractor & ROI Annotator:
      Stage 1 (`direct_vector_data`):
        - Slices every characteristic curve (temperature, current/load, magnetic field,
          voltage/transient, RF, reflow) at high DPI.
        - Detects inner coordinate grid, calibrates X/Y axes (auto linear vs log10,
          grid-snapped to eliminate font baseline drift, requiring R^2 >= 0.985).
        - Evaluates exact PDF Cubic Bezier & polyline paths into numerical (x, y) tables.
        - Pairs legend dash patterns top-to-bottom and highlights the exact curve
          matching the user's target part number (e.g., `DSK34` in `DSK32-DSK36`).
      Stage 2 (`guided_vision_roi` fallback):
        - When a curve is an embedded raster screenshot (e.g. oscilloscope capture) or
          cannot be deterministically calibrated, draws color-coded ROI selection boxes
          (`[PLOT_AREA]`, `[TARGET_LEGEND]`, `[CONDITION/SCALE]`) on an annotated image
          so Vision LLMs read the exact target region with minimal hallucination.
    """

    IMPACT_FACTOR_PATTERNS: Dict[str, re.Pattern[str]] = {
        "temperature": re.compile(
            r"(\b(temp(erature)?|thermal|derating|tj|ta|tc|ambient|lead\s+temperature|junction)\b|"
            r"°c|℃|温度|温漂|热阻|热降额|降额)",
            re.IGNORECASE,
        ),
        "current_load": re.compile(
            r"(\b(current|load|iout|iload|if\b|ir\b|isat|irms|surge|dropout|efficiency|ground\s+current|"
            r"quiescent|forward\s+voltage|current\s+limit)\b|电流|负载|饱和电流|浪涌|压降|效率|功耗)",
            re.IGNORECASE,
        ),
        "magnetic_field": re.compile(
            r"(\b(magnetic|flux\s+density|gauss|tesla|milli-?tesla|b-h|hysteresis|hall\s+effect|"
            r"hall\s+sensitivity|operate\s+(max|typ)|release\s+(min|typ)|bop\b|brp\b|"
            r"transfer\s+characteristics|inductance\s+vs|dc\s+bias|permeability|core\s+loss|coercivity)\b|"
            r"\b\d+\s*(mt|gs)\b|mv/g(s)?|磁场|磁通|磁感应(强度)?|高斯|特斯拉|霍尔|直流偏置|感量|磁导率|磁芯损耗)",
            re.IGNORECASE,
        ),
        "voltage_transient": re.compile(
            r"(\b(input\s+voltage|output\s+voltage|reverse\s+(voltage|characteristics)|transient|"
            r"line\s+transient|load\s+transient|turn\s+on|turn\s+off|shutdown|startup|ripple|psrr|soa)\b|"
            r"电压|反向特性|瞬态|开关|上电|关断|纹波|电源抑制)",
            re.IGNORECASE,
        ),
        "frequency_rf": re.compile(
            r"(\b(frequency|bode|phase\s+margin|gain|impedance|s11|s21|return\s+loss|insertion\s+loss|"
            r"vswr|noise|evm|sensitivity|khz|mhz|ghz)\b|频率|波特图|阻抗|插损|回波损耗|噪声|射频)",
            re.IGNORECASE,
        ),
        "thermal_reflow": re.compile(
            r"(\b(reflow|soldering\s+profile|peak\s+temp|preheat|soak|liquidus)\b|"
            r"回流焊|炉温曲线|峰值温度|预热恒温区|焊接时间|波峰焊)",
            re.IGNORECASE,
        ),
        "mechanical_env": re.compile(
            r"(\b(operation\s+force|travel|cycles|vibration|humidity|life\s+test)\b|"
            r"操作力|行程|寿命|振动|湿度)",
            re.IGNORECASE,
        ),
    }

    CURVE_PAGE_HINT_PAT = re.compile(
        r"(typical\s+(performance\s+)?characteristics|transfer\s+characteristics|characteristics?\s+curves?|"
        r"product\s+characteristic\s+curve|derating\s+curve|rated\s+current\s+is\s+derated|"
        r"magnetic\s+performance|dc\s+current\s+gain|impedance\s*\[|frequency\s*\[|"
        r"\bvs\.?\s+(temperature|load|current|voltage|frequency|magnetic|flux|field|dc\s+bias)|"
        r"line\s+transient|load\s+transient|(reflow|flow)\s+(soldering\s+)?profile|limit\s+profile|standard\s+profile|b-h\s+curve|"
        r"特性曲线|输出特性曲线|随温度变化|降额曲线|回流焊(温度)?曲线|炉温曲线|磁感应强度|磁场|直流偏置)",
        re.IGNORECASE,
    )

    CAPTION_LINE_PAT = re.compile(
        r"(fig(ure)?\.?\s*\d+|图\s*\d+|\bvs\.?\b|transient|turn\s+on|turn\s+off|shutdown|"
        r"derating|profile|curve|characteristic|transfer|magnetic|impedance|b-h|hall|bias|hfe|"
        r"^[A-Z]{2,5}\d{4,}[A-Z0-9-]*$|温度|随温度变化|电流|磁场|磁感应|炉温|曲线)",
        re.IGNORECASE,
    )

    CONDITION_OR_SCALE_PAT = re.compile(
        r"(t[jca]\s*=|vin\s*=|vout\s*=|iout\s*=|iioouutt\s*==|iload\s*=|pulse\s+width|duty\s+cycle|"
        r"\d+(\.\d+)?\s*(mv|v|ma|a|us|ms|ns)/div|time\s*\(|single\s+half\s+sine|jedec)",
        re.IGNORECASE,
    )

    NON_CURVE_TITLE_PAT = re.compile(
        r"(\b(block\s+diagram|wiring\s+diagram|equivalent\s+circuit|pinout|pin\s+configuration|"
        r"taping\s+drawings?|reel\s+dimensions?|leader\s+and\s+blank|package\s+outline|"
        r"mounting\s+dimensions?|land\s+pattern|characteristic\s+min\.?\s+typ\.?)\b|"
        r"编带图|卷盘尺寸|导带及空格|型号\s*size|功能框图|内部框图|封装尺寸)",
        re.IGNORECASE,
    )

    @staticmethod
    def _color_signature(color: Any) -> str:
        if color is None:
            return "default"
        if isinstance(color, (int, float)):
            return f"g{round(float(color), 2):.2f}"
        if isinstance(color, (tuple, list)) and len(color) >= 3:
            return "rgb_" + "_".join(f"{round(float(v), 2):.2f}" for v in color[:3])
        return str(color)

    @staticmethod
    def _parse_axis_tick_tokens(raw_tokens: Sequence[Tuple[float, str]]) -> List[Tuple[float, float]]:
        """
        Parse numeric tick tokens along one axis, supporting standard floats AND
        scientific power-of-10 ticks flattened by PDFs (e.g. `10−1`, `1`, `10`, `102`, `103`
        -> `0.1, 1, 10, 100, 1000`).
        """
        ordered = sorted(raw_tokens, key=lambda item: item[0])
        has_explicit_pow10 = any(
            re.match(r"^10[−–\-\^]\d+$", t.strip()) for _, t in ordered
        )
        parsed: List[Tuple[float, float]] = []
        seen_ten = False
        for coord, raw_t in ordered:
            txt = raw_t.strip().replace("–", "-").replace("−", "-")
            m_neg = re.match(r"^10-(\d+)$", txt)
            if m_neg:
                parsed.append((coord, 10.0 ** (-int(m_neg.group(1)))))
                continue
            m_pow = re.match(r"^10\^(-?\d+)$", txt)
            if m_pow:
                parsed.append((coord, 10.0 ** int(m_pow.group(1))))
                continue
            if not re.match(r"^-?\d+(\.\d+)?$", txt):
                continue
            if has_explicit_pow10 and seen_ten and re.match(r"^10([2-9])$", txt):
                exp = int(txt[2:])
                parsed.append((coord, 10.0 ** exp))
                continue
            val = float(txt)
            if abs(val - 10.0) < 1e-6:
                seen_ten = True
            parsed.append((coord, val))
        return parsed

    @staticmethod
    def _is_axis_border_l_curve(
        c: Dict[str, Any], gx0: float, gtop: float, gx1: float, gbot: float
    ) -> bool:
        """Detect 3-point L-shaped or 4-point U-shaped coordinate axis borders (not data curves)."""
        pts = c.get("pts") or []
        if len(pts) not in (3, 4):
            return False
        for a, b in zip(pts, pts[1:]):
            if abs(float(a[0]) - float(b[0])) > 1.5 and abs(float(a[1]) - float(b[1])) > 1.5:
                return False
        return (
            abs(float(c["x0"]) - gx0) <= 6.0
            and abs(float(c["x1"]) - gx1) <= 6.0
            and abs(float(c["top"]) - gtop) <= 6.0
            and abs(float(c["bottom"]) - gbot) <= 6.0
        )

    def __init__(
        self,
        crop_scale: float = 2.6,
        min_chart_w_pt: float = 95.0,
        min_chart_h_pt: float = 65.0,
        max_crops_per_pdf: int = 24,
        digitize_points_per_series: int = 11,
        draw_roi_annotations: bool = True,
    ) -> None:
        self.crop_scale = crop_scale
        self.min_chart_w_pt = min_chart_w_pt
        self.min_chart_h_pt = min_chart_h_pt
        self.max_crops_per_pdf = max_crops_per_pdf
        self.digitize_points_per_series = digitize_points_per_series
        self.draw_roi_annotations = draw_roi_annotations

    @classmethod
    def classify_impact_factors(cls, text: str) -> List[str]:
        factors: List[str] = []
        for factor, pat in cls.IMPACT_FACTOR_PATTERNS.items():
            if pat.search(text or ""):
                factors.append(factor)
        return factors or ["general_characteristic"]

    @staticmethod
    def matches_part_range(target_part: str, label: str) -> bool:
        """
        Deterministically check whether `target_part` (e.g. 'DSK34', 'RS3236-3.3YF5')
        matches a datasheet legend label (e.g. 'DSK32-DSK36', 'DSK32-DSK34', 'DSK37-DSK320').
        """
        t = (target_part or "").upper().strip()
        l = (label or "").upper().strip()
        if not t or not l:
            return False
        t_tokens = [tok for tok in re.split(r"[\s_/()]+", t) if tok]
        core_candidates = [t] + [tok for tok in t_tokens if re.match(r"^[A-Z]{2,}\d+", tok)]
        for core in core_candidates:
            if core in l:
                return True
            m_t = re.match(r"^([A-Z]+)(\d+)", core)
            if not m_t:
                continue
            t_pre, t_num = m_t.group(1), int(m_t.group(2))
            for m_r in re.finditer(r"([A-Z]+)(\d+)\s*[-~～]\s*([A-Z]+)?(\d+)", l):
                p1, n1 = m_r.group(1), int(m_r.group(2))
                p2, n2 = (m_r.group(3) or p1), int(m_r.group(4))
                if p1 == t_pre and p2 == t_pre and min(n1, n2) <= t_num <= max(n1, n2):
                    return True
        return False

    @staticmethod
    def _dash_signature(dash: Any) -> str:
        if not dash:
            return "solid"
        arr = dash[0] if isinstance(dash, (tuple, list)) and len(dash) >= 1 else []
        if not arr:
            return "solid"
        first = round(float(arr[0]), 1)
        if first >= 6.0:
            return "long_dash"
        if first <= 1.2:
            return "dotted"
        return f"dash_{first}"

    @staticmethod
    def _eval_bezier(
        p0: Tuple[float, float],
        p1: Tuple[float, float],
        p2: Tuple[float, float],
        p3: Tuple[float, float],
        steps: int = 24,
    ) -> List[Tuple[float, float]]:
        pts: List[Tuple[float, float]] = []
        for i in range(steps + 1):
            t = i / steps
            mt = 1.0 - t
            x = (mt**3) * p0[0] + 3 * (mt**2) * t * p1[0] + 3 * mt * (t**2) * p2[0] + (t**3) * p3[0]
            y = (mt**3) * p0[1] + 3 * (mt**2) * t * p1[1] + 3 * mt * (t**2) * p2[1] + (t**3) * p3[1]
            pts.append((x, y))
        return pts

    @classmethod
    def _sample_curve_path(cls, curve_obj: Dict[str, Any], bezier_steps: int = 24) -> List[Tuple[float, float]]:
        path = curve_obj.get("path") or []
        pts: List[Tuple[float, float]] = []
        cur: Optional[Tuple[float, float]] = None
        for cmd in path:
            op = cmd[0]
            if op == "m":
                cur = (float(cmd[1][0]), float(cmd[1][1]))
                pts.append(cur)
            elif op == "l":
                p1 = (float(cmd[1][0]), float(cmd[1][1]))
                if cur is not None:
                    for k in range(1, 11):
                        t = k / 10.0
                        pts.append((cur[0] * (1 - t) + p1[0] * t, cur[1] * (1 - t) + p1[1] * t))
                else:
                    pts.append(p1)
                cur = p1
            elif op == "c" and cur is not None:
                p1 = (float(cmd[1][0]), float(cmd[1][1]))
                p2 = (float(cmd[2][0]), float(cmd[2][1]))
                p3 = (float(cmd[3][0]), float(cmd[3][1]))
                pts.extend(cls._eval_bezier(cur, p1, p2, p3, steps=bezier_steps)[1:])
                cur = p3
            elif op == "v" and cur is not None:
                p2 = (float(cmd[1][0]), float(cmd[1][1]))
                p3 = (float(cmd[2][0]), float(cmd[2][1]))
                pts.extend(cls._eval_bezier(cur, cur, p2, p3, steps=bezier_steps)[1:])
                cur = p3
            elif op == "y" and cur is not None:
                p1 = (float(cmd[1][0]), float(cmd[1][1]))
                p3 = (float(cmd[2][0]), float(cmd[2][1]))
                pts.extend(cls._eval_bezier(cur, p1, p3, p3, steps=bezier_steps)[1:])
                cur = p3
        if not pts:
            pts = [(float(p[0]), float(p[1])) for p in (curve_obj.get("pts") or [])]
        return pts

    @staticmethod
    def _fit_axis_calibrated(
        pairs: Sequence[Tuple[float, float]],
        grid_start: float,
        grid_end: float,
        is_y: bool = False,
    ) -> Optional[Dict[str, Any]]:
        if len(pairs) < 2:
            return None
        by_val: Dict[float, List[float]] = {}
        for c, v in pairs:
            by_val.setdefault(v, []).append(c)
        clean = [(sum(cs) / len(cs), v) for v, cs in sorted(by_val.items())]
        if len(clean) < 2:
            return None

        def _linreg(xs: Sequence[float], ys: Sequence[float]) -> Optional[Tuple[float, float, float]]:
            n = len(xs)
            mx, my = sum(xs) / n, sum(ys) / n
            sxx = sum((x - mx) ** 2 for x in xs)
            if sxx < 1e-9:
                return None
            sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
            a = sxy / sxx
            b = my - a * mx
            ss_tot = sum((y - my) ** 2 for y in ys)
            ss_res = sum((y - (a * x + b)) ** 2 for x, y in zip(xs, ys))
            r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
            return a, b, r2

        xs = [p[0] for p in clean]
        ys = [p[1] for p in clean]
        lin = _linreg(xs, ys)
        best = ("linear", lin[0], lin[1], lin[2]) if lin else None

        if all(y > 0 for y in ys) and (max(ys) / min(ys) >= 9.5) and len(clean) >= 3:
            lg = _linreg(xs, [math.log10(y) for y in ys])
            if lg and (best is None or lg[2] > best[3] + 0.003):
                best = ("log10", lg[0], lg[1], lg[2])

        if not best:
            return None

        stype, a, b, r2 = best
        if (not is_y and a <= 0) or (is_y and a >= 0):
            return None

        c_min_pos, c_max_pos = min(xs), max(xs)
        tick_span = c_max_pos - c_min_pos
        grid_span = abs(grid_end - grid_start)
        vmin, vmax = min(ys), max(ys)

        if tick_span > 20.0 and abs(tick_span - grid_span) <= 8.0 and abs(c_min_pos - grid_start) <= 10.0:
            if stype == "log10":
                t_start = math.log10(vmax if is_y else vmin)
                t_end = math.log10(vmin if is_y else vmax)
            else:
                t_start = vmax if is_y else vmin
                t_end = vmin if is_y else vmax
            a = (t_end - t_start) / (grid_end - grid_start)
            b = t_start - a * grid_start

        return {
            "scale": stype,
            "slope": a,
            "intercept": b,
            "r2": round(r2, 5),
            "min": vmin,
            "max": vmax,
            "tick_count": len(clean),
        }

    @staticmethod
    def _coord_to_val(coord: float, axis_info: Dict[str, Any]) -> float:
        v = axis_info["slope"] * coord + axis_info["intercept"]
        return 10.0**v if axis_info["scale"] == "log10" else v

    @staticmethod
    def _overlap_ratio(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
        ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
        ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
        if ix1 <= ix0 or iy1 <= iy0:
            return 0.0
        inter = (ix1 - ix0) * (iy1 - iy0)
        area_a = max((a[2] - a[0]) * (a[3] - a[1]), 1e-6)
        return inter / area_a

    @staticmethod
    def _contains(outer: Tuple[float, float, float, float], inner: Tuple[float, float, float, float], tol: float = 4.0) -> bool:
        return (
            outer[0] <= inner[0] + tol
            and outer[1] <= inner[1] + tol
            and outer[2] >= inner[2] - tol
            and outer[3] >= inner[3] - tol
        )

    def _detect_page_chart_boxes(self, pg: Any) -> List[Tuple[Tuple[float, float, float, float], str]]:
        pw, ph = float(pg.width), float(pg.height)
        page_area = max(pw * ph, 1.0)
        words = pg.extract_words() or []

        table_boxes: List[Tuple[float, float, float, float]] = []
        try:
            for tbl in (pg.find_tables() or []):
                extracted = tbl.extract() or []
                total_cells = sum(len(r) for r in extracted if r)
                filled_cells = sum(1 for r in extracted if r for c in r if (c or "").strip())
                non_empty_rows = [r for r in extracted if any((c or "").strip() for c in r)]
                fill_ratio = filled_cells / max(total_cells, 1)
                tb = tbl.bbox
                avg_row_h = (float(tb[3]) - float(tb[1])) / max(len(extracted), 1)
                curves_inside = sum(
                    1
                    for o in (pg.curves or [])
                    if o["x0"] >= tb[0] - 2 and o["x1"] <= tb[2] + 2 and o["top"] >= tb[1] - 2 and o["bottom"] <= tb[3] + 2
                )
                if (
                    len(non_empty_rows) >= 3
                    and max(len(r) for r in non_empty_rows) >= 2
                    and fill_ratio >= 0.40
                    and avg_row_h < 75.0
                    and (curves_inside == 0 or (fill_ratio >= 0.65 and avg_row_h < 35.0))
                ):
                    table_boxes.append((float(tb[0]), float(tb[1]), float(tb[2]), float(tb[3])))
        except Exception:
            pass

        def _is_inside_data_table(box: Tuple[float, float, float, float]) -> bool:
            return any(self._overlap_ratio(box, tb) > 0.65 for tb in table_boxes)

        def _count_words_inside(box: Tuple[float, float, float, float]) -> int:
            return sum(
                1
                for w in words
                if w["x0"] >= box[0] - 2
                and w["x1"] <= box[2] + 2
                and w["top"] >= box[1] - 2
                and w["bottom"] <= box[3] + 2
            )

        candidates: List[Tuple[Tuple[float, float, float, float], str]] = []

        # --- Tier 1: Embedded raster charts ---
        raster_boxes: List[Tuple[float, float, float, float]] = []
        for im in (pg.images or []):
            x0, top = max(0.0, float(im["x0"])), max(0.0, float(im["top"]))
            x1, bot = min(pw, float(im["x1"])), min(ph, float(im["bottom"]))
            w, h = x1 - x0, bot - top
            if w < self.min_chart_w_pt or h < self.min_chart_h_pt:
                continue
            if top < 55.0 and h < 75.0:
                continue
            if w / max(h, 1.0) > 4.5 or h / max(w, 1.0) > 4.5:
                continue
            box = (x0, top, x1, bot)
            w_in = _count_words_inside(box)
            if (w * h / page_area) > 0.38 and w_in > 35:
                continue
            if w_in > 60 or _is_inside_data_table(box):
                continue
            raster_boxes.append(box)

        if raster_boxes:
            for i, b in enumerate(raster_boxes):
                pad_l, pad_r, pad_t, pad_b = 26.0, 18.0, 15.0, 15.0
                left_nbr_x1, right_nbr_x0 = 0.0, pw
                for j, other in enumerate(raster_boxes):
                    if i == j:
                        continue
                    if min(b[2], other[2]) - max(b[0], other[0]) > 20.0:
                        if other[3] <= b[1]:
                            pad_t = min(pad_t, max(2.0, (b[1] - other[3]) * 0.54))
                        if other[1] >= b[3]:
                            pad_b = min(pad_b, max(2.0, (other[1] - b[3]) * 0.44))
                    if min(b[3], other[3]) - max(b[1], other[1]) > 20.0:
                        if other[2] <= b[0]:
                            left_nbr_x1 = max(left_nbr_x1, other[2])
                            pad_l = min(pad_l, max(2.0, (b[0] - other[2]) * 0.58))
                        if other[0] >= b[2]:
                            right_nbr_x0 = min(right_nbr_x0, other[0])
                            pad_r = min(pad_r, max(2.0, (other[0] - b[2]) * 0.40))

                # Word-aware horizontal expansion: include left/right axis labels clearly owned by THIS chart
                # (e.g. VOUT/IOUT sitting 2pt left of right-column oscilloscope grid) without touching neighbor labels!
                left_owned = [
                    w for w in words
                    if b[1] - 4.0 <= float(w["top"]) <= b[3] + 4.0
                    and left_nbr_x1 + 2.0 < float(w["x0"]) < b[0]
                    and float(w["x1"]) <= b[0] + 2.0
                    and (b[0] - float(w["x1"])) < (float(w["x0"]) - left_nbr_x1)
                ]
                if left_owned:
                    needed_l = b[0] - min(float(w["x0"]) for w in left_owned) + 2.5
                    # Cap before neighbor's right-attached words
                    nbr_right_words = [
                        w for w in words
                        if b[1] - 4.0 <= float(w["top"]) <= b[3] + 4.0
                        and left_nbr_x1 <= float(w["x0"]) < min(float(lw["x0"]) for lw in left_owned)
                    ]
                    safe_max_l = (b[0] - max(float(w["x1"]) for w in nbr_right_words) - 0.5) if nbr_right_words else (b[0] - left_nbr_x1 - 2.0)
                    pad_l = max(pad_l, min(needed_l, max(pad_l, safe_max_l)))

                right_owned = [
                    w for w in words
                    if b[1] - 4.0 <= float(w["top"]) <= b[3] + 4.0
                    and b[2] - 2.0 <= float(w["x0"]) < right_nbr_x0 - 2.0
                    and float(w["x1"]) < right_nbr_x0 - 2.0
                    and (float(w["x0"]) - b[2]) < (right_nbr_x0 - float(w["x1"]))
                ]
                if right_owned:
                    needed_r = max(float(w["x1"]) for w in right_owned) - b[2] + 1.5
                    nbr_left_words = [
                        w for w in words
                        if b[1] - 4.0 <= float(w["top"]) <= b[3] + 4.0
                        and max(float(rw["x1"]) for rw in right_owned) < float(w["x0"]) <= right_nbr_x0
                    ]
                    safe_max_r = (min(float(w["x0"]) for w in nbr_left_words) - b[2] - 1.0) if nbr_left_words else (right_nbr_x0 - b[2] - 2.0)
                    pad_r = max(pad_r, min(needed_r, max(pad_r, safe_max_r)))

                exp_x0 = max(0.0, b[0] - pad_l)
                exp_y0 = max(0.0, b[1] - pad_t)
                exp_x1 = min(pw, b[2] + pad_r)
                exp_y1 = min(ph, b[3] + pad_b)

                # Group nearby page words into visual horizontal lines so we never bisect a text line
                # and never pull half of an unrelated body paragraph into a raster chart crop.
                near_words = [
                    w for w in words
                    if (b[1] - 28.0 <= float(w["bottom"]) <= b[1] + 2.0)
                    or (b[3] - 2.0 <= float(w["top"]) <= b[3] + 26.0)
                ]
                h_lines_w: List[List[Dict[str, Any]]] = []
                for w in sorted(near_words, key=lambda x: (round(float(x["top"]) / 4.0), float(x["x0"]))):
                    if h_lines_w and abs(float(w["top"]) - float(h_lines_w[-1][0]["top"])) < 5.0:
                        h_lines_w[-1].append(w)
                    else:
                        h_lines_w.append([w])

                for grp in h_lines_w:
                    lx0 = min(float(w["x0"]) for w in grp)
                    lx1 = max(float(w["x1"]) for w in grp)
                    ly0 = min(float(w["top"]) for w in grp)
                    ly1 = max(float(w["bottom"]) for w in grp)
                    ltxt = " ".join(w["text"] for w in grp)
                    # Check horizontal overlap with chart
                    if lx1 < exp_x0 or lx0 > exp_x1:
                        continue
                    is_wide_body = (lx0 < b[0] - 28.0) or (lx1 > b[2] + 28.0) or (len(ltxt) > 65)
                    # Line above chart
                    if ly1 <= b[1] + 2.0:
                        if is_wide_body:
                            # Stop cleanly below unrelated full-width heading/paragraph
                            if exp_y0 < ly1 + 1.5:
                                exp_y0 = min(b[1] - 2.0, ly1 + 1.5)
                        elif ly0 < exp_y0 < ly1:
                            # Short chart caption bisected -> include whole caption line
                            exp_y0 = max(0.0, ly0 - 2.0)
                    # Line below chart
                    elif ly0 >= b[3] - 2.0:
                        if is_wide_body:
                            if exp_y1 > ly0 - 1.5:
                                exp_y1 = max(b[3] + 2.0, ly0 - 1.5)
                        elif ly0 < exp_y1 < ly1:
                            exp_y1 = min(ph, ly1 + 2.0)

                exp = (exp_x0, exp_y0, exp_x1, exp_y1)
                candidates.append((exp, "embedded_raster"))

        # --- Tier 2: Vector chart frames ---
        if not candidates:
            raw_rects: List[Tuple[float, float, float, float]] = []
            for r in (pg.rects or []):
                rx0, rtop, rx1, rbot = float(r["x0"]), float(r["top"]), float(r["x1"]), float(r["bottom"])
                if rx0 < -10.0 or rx1 > pw + 10.0 or rtop < -10.0 or rbot > ph + 10.0:
                    continue
                w, h = rx1 - rx0, rbot - rtop
                if w < 110.0 or h < 85.0 or (w > pw * 0.94 and h > ph * 0.72):
                    continue
                box = (max(0.0, rx0), max(0.0, rtop), min(pw, rx1), min(ph, rbot))
                if _is_inside_data_table(box):
                    continue
                vec_hits = sum(
                    1
                    for o in (pg.lines or []) + (pg.curves or [])
                    if o["x0"] >= box[0] - 5 and o["x1"] <= box[2] + 5 and o["top"] >= box[1] - 5 and o["bottom"] <= box[3] + 5
                )
                if vec_hits < 3:
                    continue
                raw_rects.append(box)

            raw_rects.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
            kept: List[Tuple[float, float, float, float]] = []
            for b in raw_rects:
                if any(self._contains(k, b, tol=6.0) or self._overlap_ratio(b, k) > 0.70 for k in kept):
                    continue
                kept.append(b)

            for i, b in enumerate(kept):
                pad_l, pad_r, pad_t, pad_b = 4.0, 4.0, 2.0, 6.0
                for j, other in enumerate(kept):
                    if i == j:
                        continue
                    if min(b[2], other[2]) - max(b[0], other[0]) > 20.0:
                        if other[1] >= b[3]:
                            pad_b = min(pad_b, max(2.0, (other[1] - b[3]) - 2.0))
                        if other[3] <= b[1]:
                            pad_t = min(pad_t, max(2.0, (b[1] - other[3]) - 2.0))
                exp = (
                    max(0.0, b[0] - pad_l),
                    max(0.0, b[1] - pad_t),
                    min(pw, b[2] + pad_r),
                    min(ph, b[3] + pad_b),
                )
                candidates.append((exp, "vector_frame"))

        # --- Tier 2.5: Borderless Vector Coordinate Grids (e.g. Honeywell SS41F, NXP PMBTA13) ---
        if not candidates:
            h_grid_lines = [
                o for o in (pg.lines or []) + (pg.curves or [])
                if abs(float(o["bottom"]) - float(o["top"])) < 1.5
                and 90.0 <= float(o["width"]) <= pw * 0.85
                and 55.0 <= float(o["top"]) <= ph - 50.0
                and not _is_inside_data_table((float(o["x0"]), float(o["top"]), float(o["x1"]), float(o["bottom"])))
            ]
            v_grid_lines = [
                o for o in (pg.lines or []) + (pg.curves or [])
                if abs(float(o["x1"]) - float(o["x0"])) < 1.5
                and 65.0 <= float(o["height"]) <= ph * 0.65
                and 55.0 <= float(o["top"]) <= ph - 50.0
                and not _is_inside_data_table((float(o["x0"]), float(o["top"]), float(o["x1"]), float(o["bottom"])))
            ]
            if len(h_grid_lines) >= 4 and len(v_grid_lines) >= 4:
                h_groups: List[List[Any]] = []
                for hl in sorted(h_grid_lines, key=lambda o: float(o["top"])):
                    placed = False
                    for grp in h_groups:
                        ref = grp[0]
                        if (
                            abs(float(hl["x0"]) - float(ref["x0"])) <= 15.0
                            and abs(float(hl["x1"]) - float(ref["x1"])) <= 15.0
                            and abs(float(hl["top"]) - float(grp[-1]["top"])) <= 65.0
                        ):
                            grp.append(hl)
                            placed = True
                            break
                    if not placed:
                        h_groups.append([hl])

                for grp in h_groups:
                    if len(grp) < 4:
                        continue
                    gx0 = min(float(o["x0"]) for o in grp)
                    gx1 = max(float(o["x1"]) for o in grp)
                    gtop = min(float(o["top"]) for o in grp)
                    gbot = max(float(o["bottom"]) for o in grp)
                    if (gx1 - gx0) < 90.0 or (gbot - gtop) < 65.0:
                        continue
                    v_match = [
                        vl for vl in v_grid_lines
                        if gx0 - 6.0 <= float(vl["x0"]) <= gx1 + 6.0
                        and float(vl["top"]) <= gtop + 12.0
                        and float(vl["bottom"]) >= gbot - 12.0
                    ]
                    if len(v_match) < 4:
                        continue
                    has_plot_data = any(
                        float(c["width"]) > 15.0
                        and float(c["height"]) > 6.0
                        and float(c["x0"]) >= gx0 - 8.0
                        and float(c["x1"]) <= gx1 + 8.0
                        and float(c["top"]) >= gtop - 8.0
                        and float(c["bottom"]) <= gbot + 8.0
                        and not self._is_axis_border_l_curve(c, gx0, gtop, gx1, gbot)
                        for c in (pg.curves or [])
                    )
                    if not has_plot_data:
                        continue
                    exp = (
                        max(0.0, gx0 - 52.0),
                        max(0.0, gtop - 30.0),
                        min(pw, gx1 + 20.0),
                        min(ph, gbot + 56.0),
                    )
                    if not _is_inside_data_table(exp):
                        candidates.append((exp, "vector_grid"))

        # --- Tier 3: Borderless vector curve ink clusters ---
        if not candidates:
            vec_objs = []
            for o in (pg.lines or []) + (pg.curves or []):
                ox0, otop, ox1, obot = float(o["x0"]), float(o["top"]), float(o["x1"]), float(o["bottom"])
                if otop < 65.0 or obot > ph - 55.0:
                    continue
                ob = (max(0.0, ox0), max(0.0, otop), min(pw, ox1), min(ph, obot))
                if _is_inside_data_table(ob) or ((ob[3] - ob[1]) < 2.0 and (ob[2] - ob[0]) > pw * 0.85):
                    continue
                vec_objs.append(ob)

            if len(vec_objs) >= 6:
                clusters: List[List[float]] = []
                margin = 24.0
                for ob in vec_objs:
                    merged = False
                    for cl in clusters:
                        if not (ob[2] + margin < cl[0] or ob[0] - margin > cl[2] or ob[3] + margin < cl[1] or ob[1] - margin > cl[3]):
                            cl[0], cl[1] = min(cl[0], ob[0]), min(cl[1], ob[1])
                            cl[2], cl[3] = max(cl[2], ob[2]), max(cl[3], ob[3])
                            merged = True
                            break
                    if not merged:
                        clusters.append([ob[0], ob[1], ob[2], ob[3]])

                changed = True
                while changed:
                    changed = False
                    new_cl: List[List[float]] = []
                    for cl in clusters:
                        m = False
                        for nc in new_cl:
                            if not (cl[2] + margin < nc[0] or cl[0] - margin > nc[2] or cl[3] + margin < nc[1] or cl[1] - margin > nc[3]):
                                nc[0], nc[1] = min(nc[0], cl[0]), min(nc[1], cl[1])
                                nc[2], nc[3] = max(nc[2], cl[2]), max(nc[3], cl[3])
                                m = True
                                changed = True
                                break
                        if not m:
                            new_cl.append(cl)
                    clusters = new_cl

                for cl in clusters:
                    w, h = cl[2] - cl[0], cl[3] - cl[1]
                    if w >= 120.0 and h >= 90.0:
                        has_curve_geom = any(
                            o["x0"] >= cl[0] - 5 and o["x1"] <= cl[2] + 5 and o["top"] >= cl[1] - 5 and o["bottom"] <= cl[3] + 5
                            for o in (pg.curves or [])
                        ) or any(
                            (o["x0"] >= cl[0] - 5 and o["x1"] <= cl[2] + 5 and o["top"] >= cl[1] - 5 and o["bottom"] <= cl[3] + 5)
                            and abs(float(o["x1"]) - float(o["x0"])) > 4.0
                            and abs(float(o["bottom"]) - float(o["top"])) > 4.0
                            for o in (pg.lines or [])
                        )
                        if not has_curve_geom:
                            continue
                        # Word-aware expansion around borderless vector curves (captures Y-axis labels
                        # like 'Temp. (°C)', '180', '150') while strictly clamping against data tables!
                        ex0 = max(0.0, cl[0] - 14.0)
                        ey0 = max(0.0, cl[1] - 10.0)
                        ex1 = min(pw, cl[2] + 14.0)
                        ey1 = min(ph, cl[3] + 18.0)

                        # Clamp strictly against data tables above and below the cluster
                        top_limit = 0.0
                        bot_limit = ph
                        for tb in table_boxes:
                            if min(cl[2] + 20.0, tb[2]) - max(cl[0] - 20.0, tb[0]) > 25.0:
                                if tb[1] >= cl[1] + 60.0 and tb[1] <= cl[3] + 28.0:
                                    bot_limit = min(bot_limit, tb[1] - 3.0)
                                elif tb[3] <= cl[1] + 2.0:
                                    top_limit = max(top_limit, tb[3] + 3.0)

                        def _word_in_table(w: Dict[str, Any]) -> bool:
                            wb = (float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]))
                            return any(self._overlap_ratio(wb, tb) > 0.35 for tb in table_boxes)

                        # Expand left to include Y-axis labels/ticks (up to 38pt left of cl[0])
                        left_axis_w = [
                            w for w in words
                            if cl[0] - 38.0 <= float(w["x0"]) < cl[0]
                            and float(w["x1"]) <= cl[0] + 4.0
                            and max(top_limit, cl[1] - 10.0) <= float(w["top"]) <= min(bot_limit, cl[3] + 8.0)
                            and not _word_in_table(w)
                        ]
                        if left_axis_w:
                            ex0 = min(ex0, max(0.0, min(float(w["x0"]) for w in left_axis_w) - 4.0))

                        # Expand right to include right-side labels (up to 28pt right of cl[2])
                        right_axis_w = [
                            w for w in words
                            if cl[2] - 2.0 <= float(w["x0"]) <= cl[2] + 28.0
                            and max(top_limit, cl[1] - 8.0) <= float(w["top"]) <= min(bot_limit, cl[3] + 8.0)
                            and not _word_in_table(w)
                        ]
                        if right_axis_w:
                            ex1 = max(ex1, min(pw, max(float(w["x1"]) for w in right_axis_w) + 4.0))

                        # Expand bottom to include X-axis label (e.g. 'Time.(s)') without entering table below
                        bot_axis_w = [
                            w for w in words
                            if cl[3] - 4.0 <= float(w["top"]) <= min(bot_limit, cl[3] + 20.0)
                            and float(w["bottom"]) <= bot_limit
                            and ex0 <= float(w["x0"]) <= ex1
                            and not _word_in_table(w)
                        ]
                        if bot_axis_w:
                            ey1 = max(cl[3] + 4.0, min(bot_limit, max(float(w["bottom"]) for w in bot_axis_w) + 4.0))
                        else:
                            ey1 = min(ey1, bot_limit)

                        ey0 = max(ey0, top_limit)
                        exp = (ex0, ey0, ex1, ey1)
                        candidates.append((exp, "vector_ink_cluster"))

        candidates.sort(key=lambda item: (int(item[0][1] // 60), item[0][0]))
        return candidates

    def _extract_caption_and_text(
        self, pg: Any, box: Tuple[float, float, float, float]
    ) -> Tuple[str, str]:
        pw, ph = float(pg.width), float(pg.height)
        inner_box = (max(0.0, box[0] - 2.0), max(0.0, box[1] - 2.0), min(pw, box[2] + 2.0), min(ph, box[3] + 2.0))
        try:
            inner_txt = (pg.within_bbox(inner_box).extract_text() or "").strip()
        except Exception:
            inner_txt = ""
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in inner_txt.splitlines() if ln.strip()]

        best_title = ""
        for ln in lines:
            if re.search(r"^(fig\.?\s*\d+|图\s*\d+)", ln, flags=re.IGNORECASE):
                best_title = ln[:90]
                break
        if not best_title:
            for ln in lines:
                if len(ln) >= 4 and self.CAPTION_LINE_PAT.search(ln) and not re.search(r"ratings\s+and\s+characteristics", ln, flags=re.IGNORECASE):
                    best_title = ln[:90]
                    break
        if not best_title:
            outer_box = (max(0.0, box[0] - 6.0), max(0.0, box[1] - 14.0), min(pw, box[2] + 6.0), min(ph, box[3] + 14.0))
            try:
                outer_txt = (pg.within_bbox(outer_box).extract_text() or "").strip()
            except Exception:
                outer_txt = ""
            outer_lines = [re.sub(r"\s+", " ", ln).strip() for ln in outer_txt.splitlines() if ln.strip()]
            for ln in outer_lines:
                if len(ln) >= 4 and self.CAPTION_LINE_PAT.search(ln):
                    best_title = ln[:90]
                    break
            if not lines:
                lines = outer_lines
        if not best_title and lines:
            for ln in lines:
                if re.search(r"[A-Za-z\u4e00-\u9fff]{3,}", ln):
                    best_title = ln[:90]
                    break
        return best_title, " | ".join(lines)[:400]

    def _analyze_and_digitize_chart(
        self,
        pg: Any,
        box: Tuple[float, float, float, float],
        method: str,
        target_part: str,
    ) -> Tuple[str, Dict[str, Any], Dict[str, Any], List[DigitizedCurveSeries], List[CurveROIAnnotation]]:
        fx0, ftop, fx1, fbot = box
        pw, ph = float(pg.width), float(pg.height)
        sub = pg.within_bbox((max(0.0, fx0 - 2.0), max(0.0, ftop - 2.0), min(pw, fx1 + 2.0), min(ph, fbot + 2.0)))
        raw_words = sub.extract_words() or []
        words = []
        for w in raw_words:
            clean_t = re.sub(r"[\x00-\x1f]+", " ", str(w.get("text", ""))).strip()
            if clean_t:
                w_copy = dict(w)
                w_copy["text"] = clean_t
                words.append(w_copy)
        rois: List[CurveROIAnnotation] = []

        # --- Raster fallback ROI detection ---
        if method == "embedded_raster":
            best_im = None
            for im in (pg.images or []):
                ib = (float(im["x0"]), float(im["top"]), float(im["x1"]), float(im["bottom"]))
                if self._overlap_ratio(ib, box) > 0.70:
                    if best_im is None or (ib[2] - ib[0]) * (ib[3] - ib[1]) > (best_im[2] - best_im[0]) * (best_im[3] - best_im[1]):
                        best_im = ib
            if best_im:
                rois.append(CurveROIAnnotation("plot_area", best_im, "READ_WAVEFORM_GRID"))

            # Group words into horizontal lines so full phrases like "IOUT=1mA to 300mA" get one clean box
            line_groups: List[List[Dict[str, Any]]] = []
            for w in sorted(words, key=lambda x: (round(float(x["top"]) / 4.0), float(x["x0"]))):
                if (
                    line_groups
                    and abs(float(w["top"]) - float(line_groups[-1][0]["top"])) < 4.5
                    and -2.0 <= (float(w["x0"]) - float(line_groups[-1][-1]["x1"])) < 12.0
                ):
                    line_groups[-1].append(w)
                else:
                    line_groups.append([w])
            for grp in line_groups:
                grp_txt = " ".join(w["text"] for w in grp)
                if self.CONDITION_OR_SCALE_PAT.search(grp_txt):
                    rois.append(
                        CurveROIAnnotation(
                            "condition_or_scale",
                            (
                                min(float(w["x0"]) for w in grp) - 2.0,
                                min(float(w["top"]) for w in grp) - 2.0,
                                max(float(w["x1"]) for w in grp) + 2.0,
                                max(float(w["bottom"]) for w in grp) + 2.0,
                            ),
                            grp_txt[:36],
                        )
                    )
            return "guided_vision_roi", {}, {}, [], rois

        # --- Vector chart: locate inner coordinate grid ---
        inner_rects = [
            r
            for r in (sub.rects or [])
            if 90.0 < float(r["width"]) < (fx1 - fx0) - 12.0 and 70.0 < float(r["height"]) < (fbot - ftop) - 12.0
        ]
        if inner_rects:
            ir = max(inner_rects, key=lambda r: float(r["width"]) * float(r["height"]))
            gx0, gtop, gx1, gbot = float(ir["x0"]), float(ir["top"]), float(ir["x1"]), float(ir["bottom"])
        else:
            all_h = [o for o in (sub.lines or []) + (sub.curves or []) if abs(float(o["bottom"]) - float(o["top"])) < 1.5 and float(o["width"]) > 80.0]
            all_v = [o for o in (sub.lines or []) + (sub.curves or []) if abs(float(o["x1"]) - float(o["x0"])) < 1.5 and float(o["height"]) > 70.0]
            if not (all_h and all_v):
                rois.append(CurveROIAnnotation("plot_area", box, "READ_PLOT_AREA"))
                return "guided_vision_roi", {}, {}, [], rois
            # Intersect horizontal & vertical grid families to reject external column dividers / tick overhangs
            hx0 = min(float(o["x0"]) for o in all_h)
            hx1 = max(float(o["x1"]) for o in all_h)
            valid_v = [o for o in all_v if hx0 - 6.0 <= float(o["x0"]) <= hx1 + 6.0] or all_v
            vy0 = min(float(o["top"]) for o in valid_v)
            vy1 = max(float(o["bottom"]) for o in valid_v)
            valid_h = [o for o in all_h if vy0 - 6.0 <= float(o["top"]) <= vy1 + 6.0] or all_h
            gx0 = max(min(float(o["x0"]) for o in valid_h), min(float(o["x0"]) for o in valid_v))
            gx1 = min(max(float(o["x1"]) for o in valid_h), max(float(o["x1"]) for o in valid_v))
            gtop = max(min(float(o["top"]) for o in valid_h), min(float(o["top"]) for o in valid_v))
            gbot = min(max(float(o["bottom"]) for o in valid_h), max(float(o["bottom"]) for o in valid_v))
            if (gx1 - gx0) < 60.0 or (gbot - gtop) < 50.0:
                gx0 = min(min(float(o["x0"]) for o in valid_h), min(float(o["x0"]) for o in valid_v))
                gx1 = max(max(float(o["x1"]) for o in valid_h), max(float(o["x1"]) for o in valid_v))
                gtop = min(min(float(o["top"]) for o in valid_h), min(float(o["top"]) for o in valid_v))
                gbot = max(max(float(o["bottom"]) for o in valid_h), max(float(o["bottom"]) for o in valid_v))

        # --- Calibrate X and Y axes (supports linear, log10, and scientific 10^-1 / 102 / 103 ticks!) ---
        raw_x_ticks: List[Tuple[float, str]] = []
        raw_y_ticks: List[Tuple[float, str]] = []
        for w in words:
            txt = w["text"].strip()
            cx = 0.5 * (float(w["x0"]) + float(w["x1"]))
            cy = 0.5 * (float(w["top"]) + float(w["bottom"]))
            if gx0 - 38.0 <= float(w["x1"]) <= gx0 + 2.0 and gtop - 10.0 <= cy <= gbot + 10.0:
                raw_y_ticks.append((cy, txt))
            elif gbot - 1.0 <= float(w["top"]) <= gbot + 18.0 and gx0 - 12.0 <= cx <= gx1 + 14.0:
                raw_x_ticks.append((cx, txt))

        x_ticks = self._parse_axis_tick_tokens(raw_x_ticks)
        y_ticks = self._parse_axis_tick_tokens(raw_y_ticks)

        x_info = self._fit_axis_calibrated(x_ticks, gx0, gx1, is_y=False) or {}
        y_info = self._fit_axis_calibrated(y_ticks, gtop, gbot, is_y=True) or {}

        axis_badge = "PLOT_AREA"
        if x_info and y_info:
            axis_badge = f"X:{x_info['scale']}[{x_info['min']}..{x_info['max']}] Y:{y_info['scale']}[{y_info['min']}..{y_info['max']}]"
        rois.append(CurveROIAnnotation("plot_area", (gx0, gtop, gx1, gbot), axis_badge))

        # --- Legend swatch-to-label pairing (supports BOTH in-plot dash legends AND right-margin color legends!) ---
        swatches = sorted(
            [
                o
                for o in (sub.lines or []) + (sub.curves or [])
                if 10.0 <= float(o["width"]) <= 45.0
                and abs(float(o["bottom"]) - float(o["top"])) < 2.0
                and fx0 <= float(o["x0"]) <= fx1
                and gtop - 4.0 <= float(o["top"]) <= gbot + 4.0
                and not (abs(float(o["top"]) - gtop) < 1.5 or abs(float(o["top"]) - gbot) < 1.5)
            ],
            key=lambda o: float(o["top"]),
        )
        legend_map: Dict[Tuple[str, str], Tuple[str, Tuple[float, float, float, float]]] = {}
        legend_by_dash: Dict[str, Tuple[str, Tuple[float, float, float, float]]] = {}
        if swatches:
            sw_x1_max = max(float(s["x1"]) for s in swatches)
            sw_y_min = min(float(s["top"]) for s in swatches) - 8.0
            sw_y_max = max(float(s["bottom"]) for s in swatches) + 12.0
            lbl_words = sorted(
                [
                    w
                    for w in words
                    if sw_x1_max - 2.0 <= float(w["x0"]) <= sw_x1_max + 28.0
                    and sw_y_min <= float(w["top"]) <= sw_y_max
                ],
                key=lambda w: float(w["top"]),
            )
            lbl_rows: List[Tuple[float, str, Tuple[float, float, float, float]]] = []
            for w in lbl_words:
                wy = 0.5 * (float(w["top"]) + float(w["bottom"]))
                if lbl_rows and abs(wy - lbl_rows[-1][0]) < 3.5:
                    prev_y, prev_t, prev_b = lbl_rows[-1]
                    lbl_rows[-1] = (
                        prev_y,
                        f"{prev_t} {w['text']}",
                        (min(prev_b[0], float(w["x0"])), min(prev_b[1], float(w["top"])), max(prev_b[2], float(w["x1"])), max(prev_b[3], float(w["bottom"]))),
                    )
                else:
                    lbl_rows.append((wy, w["text"], (float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]))))

            if len(lbl_rows) == len(swatches):
                paired = list(zip(swatches, lbl_rows))
            else:
                paired = []
                used_rows = set()
                for sw in swatches:
                    sy = 0.5 * (float(sw["top"]) + float(sw["bottom"]))
                    best_idx, best_d = -1, 12.0
                    for ri, (ry, _, _) in enumerate(lbl_rows):
                        if ri in used_rows:
                            continue
                        d = abs(ry - sy)
                        if d < best_d:
                            best_d, best_idx = d, ri
                    if best_idx >= 0:
                        used_rows.add(best_idx)
                        paired.append((sw, lbl_rows[best_idx]))

            for sw, (_, lbl_txt, lbl_box) in paired:
                dsig = self._dash_signature(sw.get("dash"))
                csig = self._color_signature(sw.get("stroking_color"))
                sy_mid = 0.5 * (float(sw["top"]) + float(sw["bottom"]))
                union_box = (
                    min(float(sw["x0"]), lbl_box[0]) - 2.0,
                    sy_mid - 4.2,
                    max(float(sw["x1"]), lbl_box[2]) + 2.0,
                    sy_mid + 4.2,
                )
                legend_map[(dsig, csig)] = (lbl_txt, union_box)
                legend_by_dash.setdefault(dsig, (lbl_txt, union_box))
                is_tgt = self.matches_part_range(target_part, lbl_txt)
                rois.append(
                    CurveROIAnnotation(
                        "target_legend" if is_tgt else "legend_item",
                        union_box,
                        f"TARGET:{lbl_txt}" if is_tgt else lbl_txt,
                    )
                )

        # --- Condition tags inside plot (excluding already-matched legend labels!) ---
        legend_boxes = [ub for _, ub in legend_map.values()]

        def _overlaps_legend(w: Dict[str, Any]) -> bool:
            wb = (float(w["x0"]), float(w["top"]) - 3.0, float(w["x1"]), float(w["bottom"]))
            return any(self._overlap_ratio(wb, lb) > 0.25 for lb in legend_boxes)

        cond_words: List[Dict[str, Any]] = []
        in_plot_words = [
            w for w in words
            if gx0 < float(w["x0"]) < gx1
            and gtop < float(w["top"]) < gbot
            and not _overlaps_legend(w)
        ]
        # Group same-line words strictly left-to-right with positive bounded gap
        v_groups: List[List[Dict[str, Any]]] = []
        for w in sorted(in_plot_words, key=lambda x: (round(float(x["top"]) / 4.0), float(x["x0"]))):
            if (
                v_groups
                and abs(float(w["top"]) - float(v_groups[-1][0]["top"])) < 4.0
                and -2.0 <= (float(w["x0"]) - float(v_groups[-1][-1]["x1"])) < 10.0
            ):
                v_groups[-1].append(w)
            else:
                v_groups.append([w])

        cond_line_boxes: List[Tuple[Tuple[float, float, float, float], str, Dict[str, Any]]] = []
        for grp in v_groups:
            grp_txt = " ".join(w["text"] for w in grp)
            if self.CONDITION_OR_SCALE_PAT.search(grp_txt):
                cond_words.append(grp[0])
                gx_0 = min(float(w["x0"]) for w in grp) - 2.0
                gy_0 = min(float(w["top"]) for w in grp) - 3.5
                gx_1 = max(float(w["x1"]) for w in grp) + 2.0
                gy_1 = max(float(w["bottom"]) for w in grp) - 0.5
                if gy_1 > gy_0 + 4.0:
                    cond_line_boxes.append(((gx_0, gy_0, gx_1, gy_1), grp_txt, grp[0]))

        # Merge vertically stacked condition lines (e.g. Tj=25C / Pulse width=300us / 1% Duty Cycle)
        merged_cond_boxes: List[Tuple[Tuple[float, float, float, float], str]] = []
        for b, txt, _ in sorted(cond_line_boxes, key=lambda item: (item[0][1], item[0][0])):
            if (
                merged_cond_boxes
                and abs(b[0] - merged_cond_boxes[-1][0][0]) < 12.0
                and -4.5 <= (b[1] - merged_cond_boxes[-1][0][3]) < 6.0
            ):
                pb, ptxt = merged_cond_boxes[-1]
                merged_cond_boxes[-1] = (
                    (min(pb[0], b[0]), min(pb[1], b[1]), max(pb[2], b[2]), max(pb[3], b[3])),
                    f"{ptxt}; {txt}",
                )
            else:
                merged_cond_boxes.append((b, txt))

        for cb, ctxt in merged_cond_boxes:
            rois.append(CurveROIAnnotation("condition_or_scale", cb, ctxt[:48]))

        # --- Extract & digitize vector data curves ---
        data_curves = [
            c
            for c in (sub.curves or [])
            if float(c["width"]) > 15.0
            and float(c["height"]) > 6.0
            and float(c["x0"]) >= gx0 - 5.0
            and float(c["x1"]) <= gx1 + 5.0
            and float(c["top"]) >= gtop - 5.0
            and float(c["bottom"]) <= max(gbot + 5.0, fbot)
            and float(c["top"]) < gbot - 4.0
            and not self._is_axis_border_l_curve(c, gx0, gtop, gx1, gbot)
        ]

        can_digitize = (
            bool(x_info)
            and bool(y_info)
            and x_info.get("r2", 0.0) >= 0.985
            and y_info.get("r2", 0.0) >= 0.985
            and len(data_curves) > 0
        )

        if not can_digitize:
            return "guided_vision_roi", x_info, y_info, [], rois

        # Non-condition in-plot text lines for directly labeled curves (e.g. SS41F Operate max/typ, Release typ/min)
        inline_curve_labels: List[Tuple[float, str]] = []
        if not legend_map:
            for grp in v_groups:
                gtxt = " ".join(w["text"] for w in grp)
                if re.search(r"[A-Za-z\u4e00-\u9fff]{2,}", gtxt) and not self.CONDITION_OR_SCALE_PAT.search(gtxt):
                    gy_m = sum(0.5 * (float(w["top"]) + float(w["bottom"])) for w in grp) / len(grp)
                    inline_curve_labels.append((gy_m, gtxt[:32]))

        used_inline_lbls = set()
        series_list: List[DigitizedCurveSeries] = []
        n_samples = max(5, self.digitize_points_per_series)
        for ci, c in enumerate(data_curves):
            dsig = self._dash_signature(c.get("dash"))
            csig = self._color_signature(c.get("stroking_color"))
            if (dsig, csig) in legend_map:
                lbl = legend_map[(dsig, csig)][0]
            elif dsig in legend_by_dash and len(legend_map) == len(legend_by_dash):
                lbl = legend_by_dash[dsig][0]
            elif inline_curve_labels:
                cy_mid = 0.5 * (float(c["top"]) + float(c["bottom"]))
                best_li, best_ld = -1, 22.0
                for li, (ly, _) in enumerate(inline_curve_labels):
                    if li in used_inline_lbls:
                        continue
                    d_y = abs(ly - cy_mid)
                    if d_y < best_ld:
                        best_ld, best_li = d_y, li
                if best_li >= 0:
                    used_inline_lbls.add(best_li)
                    lbl = inline_curve_labels[best_li][1]
                else:
                    lbl = f"curve_{ci + 1}"
            else:
                lbl = f"curve_{ci + 1}"

            sig = dsig
            same_sig_cnt = sum(
                1 for dc in data_curves
                if (self._dash_signature(dc.get("dash")), self._color_signature(dc.get("stroking_color"))) == (dsig, csig)
            )
            cond_tag = ""
            if same_sig_cnt > 1 and cond_words:
                cy_mid = 0.5 * (float(c["top"]) + float(c["bottom"]))
                nearest_c = min(cond_words, key=lambda w: abs(0.5 * (float(w["top"]) + float(w["bottom"])) - cy_mid))
                if abs(0.5 * (float(nearest_c["top"]) + float(nearest_c["bottom"])) - cy_mid) < 28.0:
                    cond_tag = nearest_c["text"]

            has_part_range_legend = any(
                re.search(r"[A-Z]{2,}\d+", v[0], re.I) for v in legend_map.values()
            )
            is_target = self.matches_part_range(target_part, lbl) if has_part_range_legend else True
            dense_pts = self._sample_curve_path(c, bezier_steps=24)
            if not dense_pts:
                continue

            if len(dense_pts) <= n_samples:
                sel_pts = dense_pts
            else:
                idxs = sorted({int(round(k * (len(dense_pts) - 1) / (n_samples - 1))) for k in range(n_samples)})
                sel_pts = [dense_pts[k] for k in idxs]

            data_xy = [
                (
                    round(self._coord_to_val(pt[0], x_info), 4),
                    round(self._coord_to_val(pt[1], y_info), 4),
                )
                for pt in sel_pts
            ]
            series_list.append(
                DigitizedCurveSeries(
                    series_label=lbl,
                    dash_style=sig,
                    condition_tag=cond_tag,
                    is_target_part=is_target,
                    points=data_xy,
                    points_pt=[(round(pt[0], 2), round(pt[1], 2)) for pt in sel_pts],
                )
            )

        if series_list and not any(s.is_target_part for s in series_list):
            for s in series_list:
                s.is_target_part = True

        return "direct_vector_data", x_info, y_info, series_list, rois

    @staticmethod
    def _render_roi_annotated_image(
        sub_img: Any,
        crop_box_pt: Tuple[float, float, float, float],
        sx: float,
        sy: float,
        extraction_mode: str,
        rois: Sequence[CurveROIAnnotation],
        series_list: Sequence[DigitizedCurveSeries],
        out_path: Path,
    ) -> str:
        from PIL import Image as PILImage, ImageDraw, ImageFont  # type: ignore

        bar_h = 28
        orig = sub_img.convert("RGB")
        w_img, h_orig = orig.size
        ann = PILImage.new("RGB", (w_img, h_orig + bar_h), (255, 255, 255))
        ann.paste(orig, (0, bar_h))
        h_img = h_orig + bar_h
        draw = ImageDraw.Draw(ann)
        font_sm = None
        for fp in [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]:
            if Path(fp).exists():
                font_sm = ImageFont.truetype(fp, 12)
                break

        def _measure_w(txt: str) -> int:
            try:
                bb = draw.textbbox((0, 0), txt, font=font_sm)
                return int(bb[2] - bb[0])
            except Exception:
                return len(txt) * 8

        # Top header bar: mode badge + axis info (never occludes the chart title!)
        mode_color = (22, 163, 74) if extraction_mode == "direct_vector_data" else (217, 119, 6)
        draw.rectangle([0, 0, w_img, bar_h], fill=(30, 41, 59))
        mode_txt = "DIRECT VECTOR DATA" if extraction_mode == "direct_vector_data" else "GUIDED VISION ROI"
        tw = _measure_w(mode_txt) + 14
        draw.rectangle([4, 4, min(w_img - 4, 4 + tw), bar_h - 4], fill=mode_color)
        draw.text((11, 7), mode_txt, fill=(255, 255, 255), font=font_sm)

        plot_label = next((r.label for r in rois if r.role == "plot_area"), "")
        if plot_label:
            clean_pl = re.sub(r"[^\x20-\x7E]+", "", plot_label)[:52]
            draw.text((min(w_img - 10, tw + 14), 7), clean_pl, fill=(226, 232, 240), font=font_sm)

        bx0, btop = crop_box_pt[0], crop_box_pt[1]

        def _to_px(x_pt: float, y_pt: float) -> Tuple[int, int]:
            return (
                max(0, min(w_img - 1, int(round((x_pt - bx0) * sx)))),
                max(bar_h, min(h_img - 1, bar_h + int(round((y_pt - btop) * sy)))),
            )

        ROLE_STYLE = {
            "plot_area": ((22, 163, 74), 3),          # Green
            "target_legend": ((220, 38, 38), 3),      # Red
            "legend_item": ((148, 163, 184), 1),      # Slate
            "condition_or_scale": ((217, 119, 6), 2), # Orange
        }

        for roi in rois:
            color, width = ROLE_STYLE.get(roi.role, ((37, 99, 235), 2))
            x0, y0 = _to_px(roi.bbox_pt[0], roi.bbox_pt[1])
            x1, y1 = _to_px(roi.bbox_pt[2], roi.bbox_pt[3])
            if x1 <= x0 + 2 or y1 <= y0 + 2:
                continue
            draw.rectangle([x0, y0, x1, y1], outline=color, width=width)
            if roi.role == "target_legend":
                tag_txt = re.sub(r"[^\x20-\x7E]+", "", roi.label)[:28]
                if tag_txt:
                    bw = _measure_w(tag_txt) + 10
                    tx0 = min(x0, max(2, w_img - bw - 2))
                    ty = max(bar_h + 2, y0 - 17)
                    draw.rectangle([tx0, ty, min(w_img - 1, tx0 + bw), ty + 16], fill=color)
                    draw.text((tx0 + 5, ty + 1), tag_txt, fill=(255, 255, 255), font=font_sm)

        SERIES_PALETTE = [
            (220, 38, 38),   # Red
            (37, 99, 235),   # Blue
            (147, 51, 234),  # Purple
            (13, 148, 136),  # Teal
        ]
        tgt_idx = 0
        for s in series_list:
            if not s.is_target_part or not s.points_pt:
                continue
            scol = SERIES_PALETTE[tgt_idx % len(SERIES_PALETTE)]
            tgt_idx += 1
            px_pts = [_to_px(pt[0], pt[1]) for pt in s.points_pt]
            if len(px_pts) >= 2:
                draw.line(px_pts, fill=scol, width=3)
            for px, py in px_pts:
                r = 4
                draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 0), outline=scol, width=2)

        ann.save(str(out_path), optimize=True)
        return str(out_path)

    def extract_curves(
        self,
        pdf_path: str,
        candidate_pages: Sequence[int],
        output_dir: str,
        part_prefix: str = "part",
        page_text_map: Optional[Dict[int, str]] = None,
    ) -> List[CurveFigureCrop]:
        if not Path(pdf_path).exists() or not candidate_pages:
            return []
        try:
            import pdfplumber  # type: ignore
            import pypdfium2 as pdfium  # type: ignore
        except ImportError:
            return []

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", part_prefix)[:32]

        crops: List[CurveFigureCrop] = []
        pdf_doc = pdfium.PdfDocument(str(pdf_path))
        try:
            with pdfplumber.open(str(pdf_path)) as plumber_pdf:
                uniq_pages = sorted(set(candidate_pages))
                part_upper = (part_prefix or "").upper().strip()
                part_core = re.sub(r"[^A-Z0-9]", "", part_upper)
                page_texts_cache: Dict[int, str] = {}
                target_matched_pages: List[int] = []
                other_pages: List[int] = []
                for pno in uniq_pages:
                    idx = pno - 1
                    if not (0 <= idx < len(plumber_pdf.pages)):
                        continue
                    ptxt = (page_text_map or {}).get(pno) or (plumber_pdf.pages[idx].extract_text() or "")
                    page_texts_cache[pno] = ptxt
                    if len(part_core) >= 5 and (part_upper in ptxt.upper() or part_core in re.sub(r"[^A-Z0-9]", "", ptxt.upper())):
                        target_matched_pages.append(pno)
                    else:
                        other_pages.append(pno)

                ordered_pages = target_matched_pages + other_pages

                for pno in ordered_pages:
                    if len(crops) >= self.max_crops_per_pdf:
                        break
                    idx = pno - 1
                    pg = plumber_pdf.pages[idx]
                    page_txt = page_texts_cache.get(pno, "")
                    if not self.CURVE_PAGE_HINT_PAT.search(page_txt):
                        continue

                    boxes = self._detect_page_chart_boxes(pg)
                    if not boxes:
                        continue

                    if len(boxes) > 6 and len(part_core) >= 5:
                        if pno in target_matched_pages:
                            matched_boxes = []
                            for b_item in boxes:
                                t_cand, n_cand = self._extract_caption_and_text(pg, b_item[0])
                                if self.matches_part_range(part_prefix, f"{t_cand} {n_cand}"):
                                    matched_boxes.append(b_item)
                            if matched_boxes:
                                boxes = matched_boxes
                        elif target_matched_pages:
                            continue

                    pdfium_page = pdf_doc[idx]
                    bitmap = pdfium_page.render(scale=self.crop_scale)
                    full_img = bitmap.to_pil()
                    pdfium_page.close()

                    img_w, img_h = full_img.size
                    sx = img_w / float(pg.width)
                    sy = img_h / float(pg.height)

                    for ci, (box, method) in enumerate(boxes, start=1):
                        if len(crops) >= self.max_crops_per_pdf:
                            break
                        title, nearby = self._extract_caption_and_text(pg, box)
                        if self.NON_CURVE_TITLE_PAT.search(title):
                            continue
                        factors = self.classify_impact_factors(f"{title} {nearby}")
                        if factors == ["general_characteristic"]:
                            factors = self.classify_impact_factors(" ".join(page_txt.splitlines()[:15]))
                        factor_tag = factors[0]

                        px0 = max(0, int(round(box[0] * sx)))
                        py0 = max(0, int(round(box[1] * sy)))
                        px1 = min(img_w, int(round(box[2] * sx)))
                        py1 = min(img_h, int(round(box[3] * sy)))
                        if (px1 - px0) < 120 or (py1 - py0) < 90:
                            continue

                        sub_img = full_img.crop((px0, py0, px1, py1))
                        crop_id = f"p{pno}_c{ci}"
                        out_file = out_dir / f"{safe_prefix}_{crop_id}_{factor_tag}.png"
                        sub_img.save(str(out_file), optimize=True)

                        mode, x_info, y_info, series_list, rois = self._analyze_and_digitize_chart(
                            pg, box, method, target_part=part_prefix
                        )

                        ann_path = ""
                        if self.draw_roi_annotations:
                            ann_file = out_dir / f"{safe_prefix}_{crop_id}_{factor_tag}_roi.png"
                            ann_path = self._render_roi_annotated_image(
                                sub_img, box, sx, sy, mode, rois, series_list, ann_file
                            )

                        crops.append(
                            CurveFigureCrop(
                                crop_id=crop_id,
                                page_number=pno,
                                bbox_pt=(round(box[0], 1), round(box[1], 1), round(box[2], 1), round(box[3], 1)),
                                image_path=str(out_file),
                                annotated_image_path=ann_path,
                                title=title or f"Page {pno} Curve #{ci}",
                                impact_factors=factors,
                                detection_method=method,
                                extraction_mode=mode,
                                x_axis_info=x_info,
                                y_axis_info=y_info,
                                digitized_series=series_list,
                                roi_boxes=rois,
                                nearby_text=nearby,
                            )
                        )
        finally:
            pdf_doc.close()

        return crops


# =============================================================================
# 3. Simulation Model, CAD Footprint, Vendor Doc & LCSC Metadata Crawler
# =============================================================================


class SimulationAndMetaCrawler:
    """
    Harvests SPICE/IBIS/S-Parameter/STEP 3D/DXF CAD footprint/Hardware Design Guide
    /Errata links from PDF URI annotations, PDF text, vendor pages, and LCSC APIs.
    Uses Python stdlib only + local disk caching.
    """

    ASSET_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
        ("pspice", re.compile(r"(pspice|sim.*zip|\.lib|\.olb)", re.IGNORECASE)),
        ("ltspice", re.compile(r"(ltspice|\.asc|\.asy)", re.IGNORECASE)),
        ("spice", re.compile(r"(spice|\.cir|\.mod|\.sub|\.ckt)", re.IGNORECASE)),
        ("ibis", re.compile(r"(\.ibs|ibis)", re.IGNORECASE)),
        ("s_parameter", re.compile(r"(\.s[1-8]p|s-param)", re.IGNORECASE)),
        ("step_3d", re.compile(r"(\.step|\.stp|3d[-_]?model)", re.IGNORECASE)),
        ("cad_footprint", re.compile(r"(\.dxf|\.dwg|footprint|land[-_]?pattern|\.kicad_mod|\.bxl)", re.IGNORECASE)),
        ("design_guide", re.compile(r"(hardware[-_]?design[-_]?guideline|design[-_]?guide|technical[-_]?reference)", re.IGNORECASE)),
        ("errata", re.compile(r"(errata|pcn|advisories)", re.IGNORECASE)),
        ("app_note", re.compile(r"(app.*note|slva|an[-_]?\d+|tida|reference[-_]?design|packaging[-_]?info)", re.IGNORECASE)),
    ]

    IGNORE_URL_PAT = re.compile(
        r"(documentation_feedback|contact-us|sales-questions|blog\.|privacy|terms)", re.IGNORECASE
    )

    HREF_REGEX = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        timeout_sec: int = 12,
        enable_network: bool = True,
        user_agent: str = "DuXing-PCB-DatasheetPipeline/3.2 (+https://github.com/ZDYzhao/DuXing-PCB)",
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout_sec = timeout_sec
        self.enable_network = enable_network
        self.user_agent = user_agent

    def _cache_path(self, key: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
        return self.cache_dir / f"cache_{digest}.json"

    def _http_get_text(self, url: str) -> Optional[str]:
        if not self.enable_network:
            return None
        cpath = self._cache_path(url)
        if cpath and cpath.exists():
            try:
                return json.loads(cpath.read_text(encoding="utf-8")).get("body")
            except Exception:
                pass

        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                if cpath:
                    cpath.write_text(
                        json.dumps({"url": url, "ts": time.time(), "body": raw}, ensure_ascii=False),
                        encoding="utf-8",
                    )
                return raw
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None

    def classify_url(self, url: str) -> Optional[str]:
        if self.IGNORE_URL_PAT.search(url):
            return None
        for model_type, pat in self.ASSET_PATTERNS:
            if pat.search(url):
                return model_type
        return None

    def harvest_from_page_urls(self, page_urls: Iterable[Tuple[Optional[int], str]]) -> List[SimulationResource]:
        """Classify and normalize simulation, 3D STEP, DXF footprint & design-guide links."""
        resources: List[SimulationResource] = []
        seen = set()
        for pno, url in page_urls:
            if url in seen:
                continue
            seen.add(url)
            mtype = self.classify_url(url)
            if not mtype:
                continue
            parsed = urllib.parse.urlparse(url)
            fname = urllib.parse.unquote(os.path.basename(parsed.path)) or ""
            resources.append(
                SimulationResource(
                    model_type=mtype,
                    url=url,
                    filename=fname,
                    source_domain=parsed.netloc,
                    source_page=pno,
                    notes="Harvested from datasheet URI annotations / embedded links",
                )
            )
        return resources

    def crawl_vendor_page(self, vendor_url: str) -> List[SimulationResource]:
        """Fetch a static vendor product/design-tools page and extract asset links."""
        html = self._http_get_text(vendor_url)
        if not html:
            return []
        found: List[Tuple[Optional[int], str]] = []
        for href in self.HREF_REGEX.findall(html):
            abs_url = urllib.parse.urljoin(vendor_url, href)
            if abs_url.startswith(("http://", "https://")):
                found.append((None, abs_url))
        resources = self.harvest_from_page_urls(found)
        for res in resources:
            res.notes = f"Crawled from vendor page: {vendor_url}"
        return resources

    def fetch_lcsc_metadata(self, lcsc_id: str) -> Optional[SimulationResource]:
        """
        Query EasyEDA/LCSC component JSON endpoint to locate symbol/footprint UUIDs
        and metadata for JLCEDA CLI integration.
        """
        lcsc_clean = lcsc_id.strip().upper()
        if not re.match(r"^C\d+$", lcsc_clean):
            return None
        api_url = f"https://easyeda.com/api/products/{lcsc_clean}/components?version=6.4.19.5"
        body = self._http_get_text(api_url)
        if not body:
            return SimulationResource(
                model_type="lcsc_meta",
                url=api_url,
                filename=f"{lcsc_clean}.json",
                source_domain="easyeda.com",
                verified_accessible=False,
                notes="Network disabled or EasyEDA/LCSC endpoint unreachable; query locally.",
            )
        try:
            data = json.loads(body)
            ok = bool(data.get("success") and data.get("result"))
            pkg_title = ""
            if ok and isinstance(data["result"], dict):
                pkg = data["result"].get("packageDetail") or {}
                pkg_title = pkg.get("title", "")
            return SimulationResource(
                model_type="lcsc_meta",
                url=api_url,
                filename=f"{lcsc_clean}.json",
                source_domain="easyeda.com",
                verified_accessible=ok,
                notes=f"EasyEDA metadata OK={ok}, footprint_title={pkg_title or 'N/A'}",
            )
        except json.JSONDecodeError:
            return None


# =============================================================================
# 4. AI Handoff Prompt Builder & Multimodal Model-Agnostic LLM Adapter
# =============================================================================


class BaseLLMAdapter:
    """Interface for plugging any text or multimodal LLM."""

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError


class OpenAICompatibleAdapter(BaseLLMAdapter):
    """
    Zero-dependency OpenAI-compatible HTTP client with native Base64 Vision
    image_url support (works with Gemini OpenAI-compat, OpenAI, Qwen-VL, vLLM/Ollama).
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        temperature: float = 0.0,
        enable_vision: bool = True,
        timeout_sec: int = 120,
        max_retries: int = 2,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.enable_vision = enable_vision
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    @staticmethod
    def extract_json_object(raw_text: str) -> Dict[str, Any]:
        cleaned = raw_text.strip()
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        else:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start != -1 and end != -1 and end > start:
                cleaned = cleaned[start : end + 1]
        return json.loads(cleaned)

    @staticmethod
    def _encode_image_data_url(img_path: str) -> Optional[str]:
        p = Path(img_path)
        if not p.exists():
            return None
        ext = p.suffix.lower().lstrip(".")
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    def build_user_content(
        self, user_prompt: str, image_paths: Optional[List[str]] = None
    ) -> Any:
        """Build plain string or OpenAI multimodal content array with base64 PNGs."""
        if not (self.enable_vision and image_paths):
            return user_prompt
        blocks: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for ipath in image_paths:
            data_url = self._encode_image_data_url(ipath)
            if data_url:
                blocks.append({"type": "image_url", "image_url": {"url": data_url}})
        return blocks if len(blocks) > 1 else user_prompt

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        endpoint = f"{self.base_url}/chat/completions"
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": self.build_user_content(user_prompt, image_paths)},
        ]
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
            "messages": messages,
        }
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(endpoint, data=body_bytes, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    resp_json = json.loads(resp.read().decode("utf-8"))
                    content = resp_json["choices"][0]["message"]["content"]
                    return self.extract_json_object(content)
            except Exception as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM call failed after {self.max_retries + 1} attempts: {last_err}")


class AIHandoffBuilder:
    """
    Splits datasheet comprehension into 4 atomic, schema-locked micro-tasks with
    extracted Markdown tables + rendered visual pages + internal-circuit quarantine.
    """

    ANTI_PITFALL_SYSTEM_PROMPT = (
        "You are a senior hardware & PCB design engineer extracting verified data "
        "from an official component datasheet.\n"
        "STRICT ENGINEERING RULES:\n"
        "1. NEVER fabricate missing numbers. If a value is not explicitly present in "
        "the provided text, tables, or rendered page images, return null or empty string.\n"
        "2. NEVER mistake an Internal Block Diagram, Functional Block Diagram, "
        "Internal Equivalent Circuit, or Module Internal Schematic (模组原理图/内部原理图) "
        "for an External Typical Application / Peripheral Circuit (外围设计原理图/典型应用电路).\n"
        "3. Every schematic connection MUST cite a verified physical external pin number.\n"
        "4. If the datasheet is a scanned/CAD visual drawing, read dimensions and pinouts "
        "strictly from the attached rendered page images.\n"
        "5. Output STRICT valid JSON matching the requested schema—no extra prose."
    )

    @staticmethod
    def _find_section(sections: Sequence[DatasheetSectionChunk], sec_type: str) -> Optional[DatasheetSectionChunk]:
        for s in sections:
            if s.section_type == sec_type:
                return s
        return None

    @staticmethod
    def _format_section(sec: Optional[DatasheetSectionChunk], char_limit: int = 8000) -> str:
        if not sec:
            return "NOT_FOUND"
        parts = [f"(Pages: {sec.page_numbers} | Routing: {sec.routing_source})"]
        if sec.tables_markdown:
            parts.append("[EXTRACTED STRUCTURED TABLES]\n" + "\n\n".join(sec.tables_markdown[:4]))
        parts.append("[TEXT EXCERPT]\n" + sec.text_excerpt[:char_limit])
        return "\n".join(parts)

    def build_task_a_pins_and_envelope(
        self, part_number: str, sections: Sequence[DatasheetSectionChunk]
    ) -> Dict[str, Any]:
        pin_sec = self._find_section(sections, "pin_config")
        env_sec = self._find_section(sections, "operating_conditions")
        elec_sec = self._find_section(sections, "electrical_specs")
        vis_sec = self._find_section(sections, "visual_only_pages")

        schema = {
            "manufacturer": "string",
            "component_category": "ic_or_module|discrete|electromechanical",
            "pins": [
                {
                    "pin_number": "string",
                    "pin_name": "string",
                    "electrical_type": "power_in|power_out|ground|input|output|bidirectional|passive|nc",
                    "abs_max_v": "number or null",
                    "abs_min_v": "number or null",
                    "description": "string",
                    "source_page": "integer or null",
                }
            ],
            "operating_envelope": {
                "abs_max_ratings": {"vin_max_v": "number"},
                "recommended_conditions": {
                    "vin_min_v": "number",
                    "vin_max_v": "number",
                    "ta_min_c": "number",
                    "ta_max_c": "number",
                },
                "thermal_resistance": {"r_theta_ja": "number", "r_theta_jc": "number"},
                "tj_max_c": "number or null",
                "esd_ratings": {"hbm": "string", "cdm": "string"},
                "derating_notes": ["string"],
                "source_pages": ["integer"],
            },
        }
        images = list(pin_sec.image_paths if pin_sec else [])
        if vis_sec and not images:
            images.extend(vis_sec.image_paths)

        prompt = (
            f"Target Part: {part_number}\n"
            "TASK A: Extract exact physical Pin Definitions and Operating Envelope (适用条件).\n"
            f"Required JSON Schema:\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n\n"
            f"[PIN CONFIG SECTION]\n{self._format_section(pin_sec, 6000)}\n\n"
            f"[OPERATING CONDITIONS SECTION]\n{self._format_section(env_sec, 6000)}\n\n"
            f"[ELECTRICAL SPECS EXCERPT]\n{self._format_section(elec_sec, 3000)}"
        )
        return {
            "task_id": "task_a_pins_and_envelope",
            "system_prompt": self.ANTI_PITFALL_SYSTEM_PROMPT,
            "user_prompt": prompt,
            "image_paths": images,
        }

    def build_task_b_typical_circuit(
        self,
        part_number: str,
        sections: Sequence[DatasheetSectionChunk],
        verified_pins: Sequence[PinDefinition],
    ) -> Dict[str, Any]:
        app_sec = self._find_section(sections, "typical_application")
        internal_sec = self._find_section(sections, "internal_block_diagram")
        pin_table = [{"pin": p.pin_number, "name": p.pin_name, "type": p.electrical_type} for p in verified_pins]

        schema = {
            "circuit_name": "string",
            "ic_designator": "U1",
            "source_pages": ["integer"],
            "verified_external_only": True,
            "external_components": [
                {
                    "designator": "string (e.g. C1, L1, R1)",
                    "category": "resistor|capacitor|inductor|diode|mosfet|ic|connector|ferrite|other",
                    "value": "string",
                    "formula": "string",
                    "tolerance": "string",
                    "rating_requirement": "string",
                    "package_hint": "string",
                    "required": True,
                    "placement_rule": "string",
                    "lcsc_part_hint": "string",
                }
            ],
            "nets": [
                {
                    "net_name": "string",
                    "net_class": "power|ground|signal|high_speed|switch_node|feedback",
                    "connections": [["U1", "1"], ["C1", "1"]],
                }
            ],
            "design_equations": ["string"],
            "layout_constraints": ["string"],
            "excluded_internal_references": ["string"],
        }
        quarantine_note = ""
        if internal_sec:
            quarantine_note = (
                f"QUARANTINED INTERNAL DIAGRAM / MODULE SCHEMATIC PAGES (DO NOT REPLICATE): "
                f"{internal_sec.page_numbers}. Ignore all internal circuits on those pages.\n"
            )
        prompt = (
            f"Target Part: {part_number}\n"
            "TASK B: Replicate ONLY the EXTERNAL Typical Application / Peripheral Circuit (典型应用/外围设计原理图).\n"
            "If this is a simple 2-pin discrete diode or passive switch without a required external circuit, "
            "provide a minimal connection template and set verified_external_only=true.\n"
            f"{quarantine_note}"
            f"VERIFIED PHYSICAL PINS:\n{json.dumps(pin_table, ensure_ascii=False)}\n\n"
            f"Required JSON Schema:\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n\n"
            f"[TYPICAL APPLICATION SECTION]\n{self._format_section(app_sec, 8000)}"
        )
        return {
            "task_id": "task_b_typical_circuit",
            "system_prompt": self.ANTI_PITFALL_SYSTEM_PROMPT,
            "user_prompt": prompt,
            "image_paths": list(app_sec.image_paths if app_sec else []),
        }

    def build_task_c_footprint(
        self, part_number: str, sections: Sequence[DatasheetSectionChunk]
    ) -> Dict[str, Any]:
        pkg_sec = self._find_section(sections, "package_footprint")
        vis_sec = self._find_section(sections, "visual_only_pages")
        schema = {
            "package_name": "string",
            "jedec_code": "string",
            "pin_count": "integer",
            "pitch_mm": "number or null",
            "body_length_mm": "number or null",
            "body_width_mm": "number or null",
            "body_height_max_mm": "number or null",
            "pad_width_mm": "number or null",
            "pad_length_mm": "number or null",
            "pad_span_mm": "number or null",
            "exposed_pad_mm": "[width_mm, length_mm] or null",
            "thermal_via_spec": "string",
            "paste_mask_ratio": "number (0.0~1.0) or null",
            "solder_mask_expansion_mm": "number or null",
            "lcsc_footprint_ref": "string",
            "source_pages": ["integer"],
        }
        images = list(pkg_sec.image_paths if pkg_sec else [])
        if vis_sec:
            for ip in vis_sec.image_paths:
                if ip not in images:
                    images.append(ip)

        prompt = (
            f"Target Part: {part_number}\n"
            "TASK C: Extract Package Mechanical Dimensions & Recommended PCB Land Pattern (焊盘封装) in mm.\n"
            f"Required JSON Schema:\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n\n"
            f"[PACKAGE & FOOTPRINT SECTION]\n{self._format_section(pkg_sec, 8000)}\n\n"
            f"[VISUAL/CAD FALLBACK PAGES]\n{self._format_section(vis_sec, 2000)}"
        )
        return {
            "task_id": "task_c_footprint",
            "system_prompt": self.ANTI_PITFALL_SYSTEM_PROMPT,
            "user_prompt": prompt,
            "image_paths": images,
        }

    def build_task_d_simulation_curves(
        self,
        part_number: str,
        sections: Sequence[DatasheetSectionChunk],
        crawled_resources: Sequence[SimulationResource],
        curve_crops: Optional[Sequence[CurveFigureCrop]] = None,
    ) -> Dict[str, Any]:
        sim_sec = self._find_section(sections, "simulation_curves")
        schema = {
            "extracted_curves": [
                {
                    "crop_id": "string (matching sliced curve crop_id if available)",
                    "curve_name": "string",
                    "impact_factors": ["temperature|current_load|magnetic_field|voltage_transient|frequency_rf|thermal_reflow"],
                    "x_axis": "string (quantity + unit)",
                    "y_axis": "string (quantity + unit)",
                    "test_conditions": "string",
                    "sample_points": [{"x": "number", "y": "number"}],
                    "engineering_takeaway": "string (actionable derating or design limit)",
                    "source_page": "integer or null",
                }
            ],
            "recommended_sim_checks": ["string"],
        }
        crawled_summary = [
            {"type": r.model_type, "url": r.url, "file": r.filename, "page": r.source_page}
            for r in crawled_resources
        ]
        crops_list = list(curve_crops or [])
        direct_data_curves = []
        vision_fallback_crops = []
        for c in crops_list:
            if c.extraction_mode == "direct_vector_data" and c.digitized_series:
                direct_data_curves.append(
                    {
                        "crop_id": c.crop_id,
                        "page": c.page_number,
                        "title": c.title,
                        "impact_factors": c.impact_factors,
                        "x_axis": {k: v for k, v in c.x_axis_info.items() if k in ("scale", "min", "max", "r2")},
                        "y_axis": {k: v for k, v in c.y_axis_info.items() if k in ("scale", "min", "max", "r2")},
                        "target_series": [
                            {
                                "label": s.series_label,
                                "condition": s.condition_tag,
                                "dash": s.dash_style,
                                "points_xy": s.points,
                            }
                            for s in c.digitized_series
                            if s.is_target_part
                        ],
                        "roi_verification_image": os.path.basename(c.annotated_image_path or c.image_path),
                    }
                )
            else:
                vision_fallback_crops.append(
                    {
                        "crop_id": c.crop_id,
                        "page": c.page_number,
                        "title": c.title,
                        "impact_factors": c.impact_factors,
                        "roi_boxes": [{"role": r.role, "label": r.label} for r in c.roi_boxes],
                        "image": os.path.basename(c.annotated_image_path or c.image_path),
                    }
                )

        if vision_fallback_crops:
            images = [
                (c.annotated_image_path or c.image_path)
                for c in crops_list
                if c.extraction_mode != "direct_vector_data"
            ]
        elif crops_list:
            images = [(c.annotated_image_path or c.image_path) for c in crops_list[:6]]
        else:
            images = list(sim_sec.image_paths if sim_sec else [])

        prompt = (
            f"Target Part: {part_number}\n"
            "TASK D: Consolidate real-world operating characteristic curves (温度/电流/磁场/电压瞬态/频率/炉温) "
            "for electrical & thermal current simulation.\n"
            "RULE: For curves in [DIRECTLY DIGITIZED VECTOR DATA], DO NOT re-guess numbers—reuse the exact (x, y) "
            "points provided and attach units + engineering takeaway.\n"
            "For curves in [VISION FALLBACK CROPS WITH ROI BOXES], read ONLY inside the green [PLOT_AREA] box, "
            "using the red [TARGET_LEGEND] and orange [CONDITION/SCALE] boxes.\n"
            f"[DIRECTLY DIGITIZED VECTOR DATA ({len(direct_data_curves)})]:\n{json.dumps(direct_data_curves, ensure_ascii=False, indent=2)}\n\n"
            f"[VISION FALLBACK CROPS WITH ROI BOXES ({len(vision_fallback_crops)})]:\n{json.dumps(vision_fallback_crops, ensure_ascii=False, indent=2)}\n\n"
            f"Harvested simulation / CAD / 3D / design-guide assets:\n{json.dumps(crawled_summary, ensure_ascii=False)}\n\n"
            f"Required JSON Schema:\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n\n"
            f"[SIMULATION & CURVES SECTION]\n{self._format_section(sim_sec, 8000)}"
        )
        return {
            "task_id": "task_d_simulation_curves",
            "system_prompt": self.ANTI_PITFALL_SYSTEM_PROMPT,
            "user_prompt": prompt,
            "image_paths": images,
        }


# =============================================================================
# 5. Category-Aware Deterministic Engineering Validator
# =============================================================================


class EngineeringValidator:
    """
    Deterministic zero-hallucination guardrails:
    1. Anti-internal-circuit & anti-module-internal-schematic leak guard
    2. Schematic ERC (pin bounds, dangling nets, shorts, power decoupling)
    3. Electrical & thermal derating margin calculator
    4. Land pattern / footprint geometry & solder-bridge clearance check
    """

    FORBIDDEN_INTERNAL_KEYWORDS = (
        "bandgap",
        "internal_osc",
        "error_amp",
        "thermal_shutdown",
        "internal_ldo",
        "comparator_int",
        "uvlo_block",
        "die_mosfet",
        "module_internal",
        "内部框图",
        "内部基准",
        "内部比较器",
        "模组原理图",
        "模组内部元件",
    )

    POWER_NAME_PAT = re.compile(r"^(V?IN|VCC|VDD|AVDD|DVDD|PVIN|VBAT|VSYS|3V3)", re.IGNORECASE)
    GND_NAME_PAT = re.compile(r"^(GND|AGND|PGND|VSS|DGND|EP|PAD)", re.IGNORECASE)

    def validate(
        self,
        pack: ComponentKnowledgePack,
        target_operating_point: Optional[Dict[str, float]] = None,
    ) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        issues.extend(self._check_internal_circuit_leak(pack))
        issues.extend(self._check_schematic_erc(pack))
        issues.extend(self._check_footprint(pack))
        issues.extend(self._check_operating_margin(pack, target_operating_point))
        issues.extend(self._check_simulation_readiness(pack))
        return issues

    def _check_internal_circuit_leak(self, pack: ComponentKnowledgePack) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        circuit = pack.typical_circuit
        if not circuit:
            sev = "WARN" if pack.component_category in {"discrete", "electromechanical", "passive_magnetic"} else "FAIL"
            issues.append(
                ValidationIssue(
                    "INT-001",
                    sev,
                    "anti_internal_leak",
                    f"Missing typical_circuit IR (category={pack.component_category}).",
                )
            )
            return issues

        if not circuit.verified_external_only:
            issues.append(
                ValidationIssue(
                    "INT-002",
                    "FAIL",
                    "anti_internal_leak",
                    "typical_circuit.verified_external_only is False; unverified against internal diagram confusion.",
                )
            )

        # Exclude `excluded_internal_references` from leak scan (since it documents what was ignored!)
        circuit_dict = asdict(circuit)
        circuit_dict.pop("excluded_internal_references", None)
        blob = json.dumps(circuit_dict, ensure_ascii=False).lower()
        leaked = [kw for kw in self.FORBIDDEN_INTERNAL_KEYWORDS if kw in blob]
        if leaked:
            issues.append(
                ValidationIssue(
                    "INT-003",
                    "FAIL",
                    "anti_internal_leak",
                    f"Detected internal-block/module-schematic terms inside external typical circuit IR: {leaked}!",
                    evidence=", ".join(leaked),
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    "INT-003",
                    "PASS",
                    "anti_internal_leak",
                    "No internal-block or internal-module-schematic leak terms detected.",
                )
            )
        return issues

    def _check_schematic_erc(self, pack: ComponentKnowledgePack) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        circuit = pack.typical_circuit
        if not circuit:
            return issues

        valid_ic_pins = {str(p.pin_number) for p in pack.pins}
        pin_name_map = {str(p.pin_number): p.pin_name for p in pack.pins}
        pin_type_map = {str(p.pin_number): p.electrical_type for p in pack.pins}
        valid_ext_des = {c.designator for c in circuit.external_components}

        connected_ic_pins = set()
        power_nets_with_cap = set()
        cap_designators = {
            c.designator for c in circuit.external_components if c.category == "capacitor"
        }

        for net in circuit.nets:
            if len(net.connections) < 2:
                issues.append(
                    ValidationIssue(
                        "ERC-001",
                        "WARN",
                        "erc",
                        f"Net '{net.net_name}' has fewer than 2 connections ({net.connections}).",
                    )
                )

            has_power_pin = False
            has_gnd_pin = False
            has_cap = False

            for des, pin in net.connections:
                pin_str = str(pin)
                if des == circuit.ic_designator:
                    connected_ic_pins.add(pin_str)
                    if valid_ic_pins and pin_str not in valid_ic_pins:
                        issues.append(
                            ValidationIssue(
                                "ERC-002",
                                "FAIL",
                                "erc",
                                f"Net '{net.net_name}' references non-existent pin ({des}, {pin_str}).",
                            )
                        )
                    pname = pin_name_map.get(pin_str, "")
                    ptype = pin_type_map.get(pin_str, "")
                    if ptype == "power_in" or self.POWER_NAME_PAT.match(pname):
                        has_power_pin = True
                    if ptype == "ground" or self.GND_NAME_PAT.match(pname):
                        has_gnd_pin = True
                else:
                    if des not in valid_ext_des:
                        issues.append(
                            ValidationIssue(
                                "ERC-003",
                                "FAIL",
                                "erc",
                                f"Net '{net.net_name}' references undefined external component '{des}'.",
                            )
                        )
                    if des in cap_designators:
                        has_cap = True

            if has_power_pin and has_gnd_pin:
                issues.append(
                    ValidationIssue(
                        "ERC-004",
                        "FAIL",
                        "erc",
                        f"Short-circuit hazard: Net '{net.net_name}' ties power pin directly to ground pin!",
                    )
                )

            if has_power_pin and has_cap:
                power_nets_with_cap.add(net.net_name)

        unconnected = [
            f"{p.pin_number}({p.pin_name})"
            for p in pack.pins
            if p.electrical_type != "nc" and str(p.pin_number) not in connected_ic_pins
        ]
        if unconnected:
            issues.append(
                ValidationIssue(
                    "ERC-005",
                    "WARN",
                    "erc",
                    f"Non-NC pins unconnected in typical circuit: {', '.join(unconnected[:10])}",
                )
            )
        elif pack.pins:
            issues.append(
                ValidationIssue("ERC-005", "PASS", "erc", "All non-NC physical pins connected.")
            )

        if pack.component_category == "ic_or_module":
            has_power_rail = any(
                p.electrical_type == "power_in" or self.POWER_NAME_PAT.match(p.pin_name)
                for p in pack.pins
            )
            if has_power_rail and not power_nets_with_cap:
                issues.append(
                    ValidationIssue(
                        "ERC-006",
                        "WARN",
                        "erc",
                        "No decoupling capacitor detected on IC/module power input net.",
                    )
                )
            elif has_power_rail:
                issues.append(
                    ValidationIssue(
                        "ERC-006",
                        "PASS",
                        "erc",
                        f"Decoupling capacitor verified on power rail(s): {sorted(power_nets_with_cap)}",
                    )
                )

        return issues

    def _check_footprint(self, pack: ComponentKnowledgePack) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        fp = pack.footprint
        if not fp:
            issues.append(
                ValidationIssue("FP-001", "WARN", "footprint", "Missing FootprintSpec.")
            )
            return issues

        if pack.pins and fp.pin_count:
            if abs(len(pack.pins) - fp.pin_count) > 1:
                issues.append(
                    ValidationIssue(
                        "FP-002",
                        "FAIL",
                        "footprint",
                        f"Footprint pin_count ({fp.pin_count}) mismatches Pin Table ({len(pack.pins)}).",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        "FP-002",
                        "PASS",
                        "footprint",
                        f"Footprint pin_count ({fp.pin_count}) consistent with Pin Table ({len(pack.pins)}).",
                    )
                )

        if fp.pitch_mm is not None and fp.pad_width_mm is not None:
            clearance = round(fp.pitch_mm - fp.pad_width_mm, 4)
            if clearance < 0.15:
                issues.append(
                    ValidationIssue(
                        "FP-003",
                        "FAIL",
                        "footprint",
                        f"Pad-to-pad clearance {clearance} mm < 0.15 mm; solder-bridge risk!",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        "FP-003",
                        "PASS",
                        "footprint",
                        f"Pad-to-pad clearance {clearance} mm >= 0.15 mm (IPC/JLC manufacturable).",
                    )
                )

        if fp.exposed_pad_mm and fp.paste_mask_ratio is not None:
            if not (0.45 <= fp.paste_mask_ratio <= 0.75):
                issues.append(
                    ValidationIssue(
                        "FP-004",
                        "WARN",
                        "footprint",
                        f"Exposed pad paste_mask_ratio={fp.paste_mask_ratio} outside 0.45~0.75 range.",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        "FP-004",
                        "PASS",
                        "footprint",
                        f"Exposed pad paste_mask_ratio={fp.paste_mask_ratio} within IPC window.",
                    )
                )

        return issues

    def _check_operating_margin(
        self,
        pack: ComponentKnowledgePack,
        target_op: Optional[Dict[str, float]],
    ) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        env = pack.operating_envelope
        if not target_op:
            return issues

        vin = target_op.get("vin_v")
        vin_abs_max = env.abs_max_ratings.get("vin_max_v")
        vin_rec_max = env.recommended_conditions.get("vin_max_v")
        vin_rec_min = env.recommended_conditions.get("vin_min_v")

        if vin is not None and isinstance(vin_abs_max, (int, float)):
            if vin >= vin_abs_max:
                issues.append(
                    ValidationIssue(
                        "OP-001", "FAIL", "operating_margin",
                        f"Target VIN={vin}V exceeds Absolute Maximum {vin_abs_max}V!"
                    )
                )
            elif vin > 0.8 * vin_abs_max:
                issues.append(
                    ValidationIssue(
                        "OP-001", "WARN", "operating_margin",
                        f"Target VIN={vin}V uses >80% of Abs Max ({vin_abs_max}V)."
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        "OP-001", "PASS", "operating_margin",
                        f"Target VIN={vin}V has safe margin vs Abs Max ({vin_abs_max}V)."
                    )
                )

        if vin is not None and isinstance(vin_rec_min, (int, float)) and isinstance(vin_rec_max, (int, float)):
            if not (vin_rec_min <= vin <= vin_rec_max):
                issues.append(
                    ValidationIssue(
                        "OP-002", "FAIL", "operating_margin",
                        f"Target VIN={vin}V outside recommended window [{vin_rec_min}V, {vin_rec_max}V]."
                    )
                )

        ta = target_op.get("ta_c", 25.0)
        ploss = target_op.get("power_loss_w")
        rja = env.thermal_resistance.get("r_theta_ja")
        tj_max = env.tj_max_c
        if ploss is not None and rja is not None:
            tj_est = round(ta + ploss * rja, 2)
            if tj_max is not None and tj_est > tj_max - 15.0:
                sev = "FAIL" if tj_est >= tj_max else "WARN"
                issues.append(
                    ValidationIssue(
                        "OP-003", sev, "operating_margin",
                        f"Estimated Tj={tj_est}C violates 15C safety margin below Tj_max={tj_max}C."
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        "OP-003", "PASS", "operating_margin",
                        f"Estimated Tj={tj_est}C within thermal limit (Tj_max={tj_max}C)."
                    )
                )

        return issues

    def _check_simulation_readiness(self, pack: ComponentKnowledgePack) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        found = {r.model_type for r in pack.simulation_resources}
        if found & {"spice", "pspice", "ltspice", "ibis", "s_parameter", "step_3d", "cad_footprint"}:
            issues.append(
                ValidationIssue(
                    "SIM-001",
                    "PASS",
                    "simulation",
                    f"Harvested simulation/CAD/3D asset types: {sorted(found)}",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    "SIM-001",
                    "WARN",
                    "simulation",
                    "No external SPICE/IBIS/STEP/DXF model URL found; relying on datasheet curves & equations.",
                )
            )
        if pack.curve_crops:
            factors = sorted({f for c in pack.curve_crops for f in c.impact_factors})
            issues.append(
                ValidationIssue(
                    "SIM-002",
                    "PASS",
                    "simulation",
                    f"Auto-sliced {len(pack.curve_crops)} individual operating curve image(s); impact factors={factors}.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    "SIM-002",
                    "WARN",
                    "simulation",
                    "No characteristic/operating curve figures detected or sliced from datasheet.",
                )
            )
        return issues


# =============================================================================
# 6. Downstream Exporters (JLCEDA CLI Plan, SPICE Netlist, Markdown Report)
# =============================================================================


class DownstreamExporter:
    """Converts a verified ComponentKnowledgePack into actionable EDA artifacts."""

    @staticmethod
    def to_jlceda_schematic_plan(pack: ComponentKnowledgePack) -> Dict[str, Any]:
        circuit = pack.typical_circuit
        if not circuit:
            return {"error": "No typical circuit available"}

        actions: List[Dict[str, Any]] = [
            {
                "step": 1,
                "action": "place_component",
                "designator": circuit.ic_designator,
                "mpn": pack.part_number,
                "lcsc_id": pack.lcsc_id,
                "footprint": pack.footprint.package_name if pack.footprint else "",
                "pin_count": len(pack.pins),
            }
        ]
        step = 2
        for comp in circuit.external_components:
            actions.append(
                {
                    "step": step,
                    "action": "place_external_component",
                    "designator": comp.designator,
                    "category": comp.category,
                    "value": comp.value,
                    "package_hint": comp.package_hint,
                    "rating_requirement": comp.rating_requirement,
                    "lcsc_part_hint": comp.lcsc_part_hint,
                    "placement_rule": comp.placement_rule,
                    "required": comp.required,
                }
            )
            step += 1

        for net in circuit.nets:
            actions.append(
                {
                    "step": step,
                    "action": "connect_net",
                    "net_name": net.net_name,
                    "net_class": net.net_class,
                    "pins": [f"{d}.{p}" for d, p in net.connections],
                }
            )
            step += 1

        return {
            "schema": "duxing-pcb/jlceda-schematic-plan/v2",
            "part_number": pack.part_number,
            "lcsc_id": pack.lcsc_id,
            "component_category": pack.component_category,
            "circuit_name": circuit.circuit_name,
            "hard_checks_passed": pack.passed_hard_checks(),
            "layout_constraints": circuit.layout_constraints,
            "actions": actions,
        }

    @staticmethod
    def to_spice_testbench(pack: ComponentKnowledgePack) -> str:
        circuit = pack.typical_circuit
        if not circuit:
            return "* No typical circuit extracted\n.end\n"

        lines = [
            f"* Auto-generated SPICE Testbench by DuXing-PCB Pipeline v{__version__}",
            f"* Target Part: {pack.part_number} ({circuit.circuit_name})",
            f"* Hard Validation Passed: {pack.passed_hard_checks()}",
            "",
        ]
        spice_refs = [
            r for r in pack.simulation_resources if r.model_type in {"spice", "pspice", "ltspice"}
        ]
        if spice_refs:
            lines.append(f"* Discovered vendor SPICE model: {spice_refs[0].url}")
            lines.append(f'* .include "{spice_refs[0].filename or pack.part_number + ".lib"}"')
        else:
            lines.append(f'* .include "{pack.part_number}.lib"  ; TODO: attach vendor SPICE model')
        lines.append("")

        pin_to_net: Dict[Tuple[str, str], str] = {}
        for net in circuit.nets:
            for des, pin in net.connections:
                pin_to_net[(des, str(pin))] = net.net_name

        ic_nodes = [
            pin_to_net.get((circuit.ic_designator, str(p.pin_number)), f"NC_{p.pin_number}")
            for p in pack.pins
        ]
        if ic_nodes:
            lines.append(f"X{circuit.ic_designator} {' '.join(ic_nodes)} {pack.part_number}")

        for comp in circuit.external_components:
            n1 = pin_to_net.get((comp.designator, "1"), f"UNCONN_{comp.designator}_1")
            n2 = pin_to_net.get((comp.designator, "2"), f"UNCONN_{comp.designator}_2")
            comment = f" ; {comp.rating_requirement}" if comp.rating_requirement else ""
            lines.append(f"{comp.designator} {n1} {n2} {comp.value}{comment}")

        lines.extend(["", ".tran 1u 5m", ".end", ""])
        return "\n".join(lines)

    @staticmethod
    def to_curves_csv(curve_crops: Sequence[CurveFigureCrop]) -> str:
        """Export all deterministically digitized (x, y) curve points to a simulation-ready CSV."""
        rows = [
            "crop_id,page,title,impact_factors,series_label,condition_tag,is_target_part,x_scale,y_scale,x_val,y_val"
        ]
        for c in curve_crops:
            if c.extraction_mode != "direct_vector_data":
                continue
            fac = ";".join(c.impact_factors)
            xs = c.x_axis_info.get("scale", "")
            ys = c.y_axis_info.get("scale", "")
            safe_title = c.title.replace(",", " ").replace('"', "'")
            for s in c.digitized_series:
                safe_lbl = s.series_label.replace(",", " ")
                safe_cond = s.condition_tag.replace(",", " ")
                for xv, yv in s.points:
                    rows.append(
                        f'{c.crop_id},{c.page_number},"{safe_title}",{fac},"{safe_lbl}","{safe_cond}",{s.is_target_part},{xs},{ys},{xv},{yv}'
                    )
        return "\n".join(rows) + "\n"

    @staticmethod
    def to_markdown_report(pack: ComponentKnowledgePack) -> str:
        status = "PASS" if pack.passed_hard_checks() else "FAIL"
        lines = [
            f"# {pack.part_number} 数据手册解析与复刻验证报告 (v{pack.pipeline_version})",
            "",
            f"- **硬校验状态**: `{status}` | **器件类型**: `{pack.component_category}`",
            f"- **制造商 / 立创编号**: {pack.manufacturer or 'N/A'} / {pack.lcsc_id or 'N/A'}",
            f"- **PDF 解析引擎**: `{pack.extraction_meta.get('text_engine', 'N/A')}` | 总页数: `{pack.extraction_meta.get('total_pages', 'N/A')}` | 已过滤目录页: `{pack.extraction_meta.get('toc_pages_excluded', [])}`",
            f"- **物理引脚数**: {len(pack.pins)} | **仿真/CAD/参考资源数**: {len(pack.simulation_resources)}",
            "",
            "## 1. 确定性工程校验清单",
            "",
            "| 规则编号 | 状态 | 类别 | 说明 |",
            "| :--- | :---: | :--- | :--- |",
        ]
        for issue in pack.validation_issues:
            lines.append(
                f"| `{issue.rule_id}` | **{issue.severity}** | {issue.category} | {issue.message} |"
            )

        if pack.typical_circuit:
            lines.extend(
                [
                    "",
                    f"## 2. 典型应用 / 外围电路 ({pack.typical_circuit.circuit_name})",
                    "",
                    "| 位号 | 类别 | 参数值 | 选型/耐压要求 | 布局要求 |",
                    "| :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for c in pack.typical_circuit.external_components:
                lines.append(
                    f"| {c.designator} | {c.category} | {c.value} | {c.rating_requirement} | {c.placement_rule} |"
                )

        if pack.footprint:
            fp = pack.footprint
            lines.extend(
                [
                    "",
                    f"## 3. 焊盘封装参数 ({fp.package_name})",
                    "",
                    f"- 引脚数: `{fp.pin_count}` | 引脚间距: `{fp.pitch_mm} mm`",
                    f"- 焊盘尺寸 (W x L): `{fp.pad_width_mm} x {fp.pad_length_mm} mm` | 焊盘跨距: `{fp.pad_span_mm} mm`",
                    f"- 散热焊盘: `{fp.exposed_pad_mm}` | 钢网开窗比例: `{fp.paste_mask_ratio}`",
                ]
            )

        if pack.curve_crops:
            lines.extend(
                [
                    "",
                    f"## 4. 自动切出的实际应用特性曲线 ({len(pack.curve_crops)} 张)",
                    "",
                    "| 编号 | 页码 | 提取模式 | 影响维度 | 曲线标题 | 选框验真图 |",
                    "| :--- | :---: | :---: | :--- | :--- | :--- |",
                ]
            )
            for c in pack.curve_crops:
                img_ref = os.path.basename(c.annotated_image_path or c.image_path)
                lines.append(
                    f"| `{c.crop_id}` | p{c.page_number} | `{c.extraction_mode}` | {', '.join(c.impact_factors)} | {c.title} | `{img_ref}` |"
                )

        if pack.simulation_resources:
            lines.extend(["", "## 5. 爬取/提取的仿真、CAD 与参考资源", ""])
            for r in pack.simulation_resources:
                pg = f"(p{r.source_page}) " if r.source_page else ""
                lines.append(f"- **[{r.model_type}]** {pg}`{r.filename or r.source_domain}` — {r.url}")

        return "\n".join(lines) + "\n"


# =============================================================================
# 7. High-Level Reusable Workflow Facade
# =============================================================================


class DatasheetAIWorkflow:
    """
    One-stop reusable orchestrator combining:
    Multi-Engine Split + Outline/TOC/Table/Visual -> URI/Vendor Crawl ->
    AI Micro-Task Extraction -> Deterministic Validation -> Export.
    """

    def __init__(
        self,
        llm: Optional[BaseLLMAdapter] = None,
        splitter: Optional[DatasheetSplitter] = None,
        curve_extractor: Optional[CharacteristicCurveExtractor] = None,
        crawler: Optional[SimulationAndMetaCrawler] = None,
        validator: Optional[EngineeringValidator] = None,
    ) -> None:
        self.llm = llm
        self.splitter = splitter or DatasheetSplitter()
        self.curve_extractor = curve_extractor or CharacteristicCurveExtractor()
        self.crawler = crawler or SimulationAndMetaCrawler()
        self.handoff_builder = AIHandoffBuilder()
        self.validator = validator or EngineeringValidator()

    @staticmethod
    def _collect_curve_candidate_pages(sections: Sequence[DatasheetSectionChunk]) -> List[int]:
        pages = set()
        for s in sections:
            if s.section_type == "simulation_curves":
                pages.update(s.page_numbers)
            elif s.section_type in {"operating_conditions", "electrical_specs"}:
                if re.search(
                    r"(reflow|flow\s+soldering\s+profile|limit\s+profile|standard\s+profile|derating\s+curve|rated\s+current\s+is\s+derated|"
                    r"transfer\s+characteristics|magnetic\s+performance|impedance\s*\[|frequency\s*\[|"
                    r"炉温曲线|回流焊(温度)?曲线|特性曲线|温度曲线|随温度变化|磁感应强度|磁场|b-h\s+curve|dc\s+bias)",
                    s.text_excerpt,
                    flags=re.IGNORECASE,
                ):
                    pages.update(s.page_numbers)
        return sorted(pages)

    def prepare_handoff_bundle(
        self,
        pdf_path: str,
        part_number: str,
        lcsc_id: str = "",
        vendor_url: str = "",
        output_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Zero-API-key mode: split, extract tables/URIs, render key pages, export prompt bundle."""
        img_dir = str(Path(output_dir) / "rendered_pages") if output_dir else None
        curve_dir = str(Path(output_dir) / "curves") if output_dir else None
        sections, discovered_urls, meta = self.splitter.split(pdf_path, image_output_dir=img_dir)

        curve_crops: List[CurveFigureCrop] = []
        if curve_dir:
            cand_pages = self._collect_curve_candidate_pages(sections)
            curve_crops = self.curve_extractor.extract_curves(
                pdf_path=pdf_path,
                candidate_pages=cand_pages,
                output_dir=curve_dir,
                part_prefix=part_number,
            )

        sim_resources = self.crawler.harvest_from_page_urls(discovered_urls)
        if vendor_url:
            sim_resources.extend(self.crawler.crawl_vendor_page(vendor_url))
        if lcsc_id:
            lcsc_res = self.crawler.fetch_lcsc_metadata(lcsc_id)
            if lcsc_res:
                sim_resources.append(lcsc_res)

        bundle = {
            "pipeline_version": __version__,
            "part_number": part_number,
            "lcsc_id": lcsc_id,
            "datasheet_path": str(pdf_path),
            "extraction_meta": meta,
            "sections_summary": [
                {
                    "section_type": s.section_type,
                    "pages": s.page_numbers,
                    "routing_source": s.routing_source,
                    "confidence": s.confidence,
                    "tables_count": len(s.tables_markdown),
                    "internal_diagram_warning": s.is_internal_diagram_warning,
                    "is_visual_only": s.is_visual_only,
                    "images": s.image_paths,
                }
                for s in sections
            ],
            "curve_crops": [asdict(c) for c in curve_crops],
            "simulation_resources": [asdict(r) for r in sim_resources],
            "prompts": {
                "task_a": self.handoff_builder.build_task_a_pins_and_envelope(part_number, sections),
                "task_c": self.handoff_builder.build_task_c_footprint(part_number, sections),
                "task_d": self.handoff_builder.build_task_d_simulation_curves(
                    part_number, sections, sim_resources, curve_crops=curve_crops
                ),
                "task_b_template": self.handoff_builder.build_task_b_typical_circuit(
                    part_number, sections, verified_pins=[]
                ),
            },
        }
        if output_dir:
            out_path = Path(output_dir)
            out_path.mkdir(parents=True, exist_ok=True)
            (out_path / f"{part_number}_ai_handoff_bundle.json").write_text(
                json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if curve_crops:
                (out_path / f"{part_number}_curves_data.csv").write_text(
                    DownstreamExporter.to_curves_csv(curve_crops), encoding="utf-8"
                )
        return bundle

    def run(
        self,
        pdf_path: str,
        part_number: str,
        lcsc_id: str = "",
        vendor_url: str = "",
        target_operating_point: Optional[Dict[str, float]] = None,
        output_dir: Optional[str] = None,
    ) -> ComponentKnowledgePack:
        """Full automated execution when an LLM adapter is provided."""
        if not self.llm:
            raise ValueError(
                "No LLM adapter configured. Pass `OpenAICompatibleAdapter` or call `prepare_handoff_bundle()`."
            )

        img_dir = str(Path(output_dir) / "rendered_pages") if output_dir else None
        curve_dir = str(Path(output_dir) / "curves") if output_dir else None
        sections, discovered_urls, meta = self.splitter.split(pdf_path, image_output_dir=img_dir)
        curve_crops: List[CurveFigureCrop] = []
        if curve_dir:
            cand_pages = self._collect_curve_candidate_pages(sections)
            curve_crops = self.curve_extractor.extract_curves(
                pdf_path=pdf_path,
                candidate_pages=cand_pages,
                output_dir=curve_dir,
                part_prefix=part_number,
            )

        sim_resources = self.crawler.harvest_from_page_urls(discovered_urls)
        if vendor_url:
            sim_resources.extend(self.crawler.crawl_vendor_page(vendor_url))
        if lcsc_id:
            lcsc_res = self.crawler.fetch_lcsc_metadata(lcsc_id)
            if lcsc_res:
                sim_resources.append(lcsc_res)

        t_a = self.handoff_builder.build_task_a_pins_and_envelope(part_number, sections)
        res_a = self.llm.complete_json(t_a["system_prompt"], t_a["user_prompt"], t_a["image_paths"])
        pins = [PinDefinition(**p) for p in res_a.get("pins", [])]
        env_raw = res_a.get("operating_envelope", {})
        operating_env = OperatingEnvelope(
            abs_max_ratings=env_raw.get("abs_max_ratings", {}),
            recommended_conditions=env_raw.get("recommended_conditions", {}),
            thermal_resistance=env_raw.get("thermal_resistance", {}),
            tj_max_c=env_raw.get("tj_max_c"),
            esd_ratings=env_raw.get("esd_ratings", {}),
            derating_notes=env_raw.get("derating_notes", []),
            source_pages=env_raw.get("source_pages", []),
        )
        comp_cat = res_a.get("component_category") or meta.get("inferred_category", "ic_or_module")

        t_b = self.handoff_builder.build_task_b_typical_circuit(part_number, sections, pins)
        res_b = self.llm.complete_json(t_b["system_prompt"], t_b["user_prompt"], t_b["image_paths"])
        ext_comps = [ExternalComponentSpec(**c) for c in res_b.get("external_components", [])]
        nets = [
            SchematicNet(
                net_name=n["net_name"],
                net_class=n.get("net_class", "signal"),
                connections=[(str(c[0]), str(c[1])) for c in n.get("connections", [])],
            )
            for n in res_b.get("nets", [])
        ]
        typical_circuit = TypicalCircuitIR(
            circuit_name=res_b.get("circuit_name", f"{part_number} Typical Application"),
            ic_designator=res_b.get("ic_designator", "U1"),
            source_pages=res_b.get("source_pages", []),
            verified_external_only=bool(res_b.get("verified_external_only", False)),
            external_components=ext_comps,
            nets=nets,
            design_equations=res_b.get("design_equations", []),
            layout_constraints=res_b.get("layout_constraints", []),
            excluded_internal_references=res_b.get("excluded_internal_references", []),
        )

        t_c = self.handoff_builder.build_task_c_footprint(part_number, sections)
        res_c = self.llm.complete_json(t_c["system_prompt"], t_c["user_prompt"], t_c["image_paths"])
        ep_raw = res_c.get("exposed_pad_mm")
        ep_tuple = (
            (float(ep_raw[0]), float(ep_raw[1]))
            if isinstance(ep_raw, list) and len(ep_raw) == 2
            else None
        )
        footprint = FootprintSpec(
            package_name=res_c.get("package_name", "UNKNOWN"),
            jedec_code=res_c.get("jedec_code", ""),
            pin_count=int(res_c.get("pin_count") or 0),
            pitch_mm=res_c.get("pitch_mm"),
            body_length_mm=res_c.get("body_length_mm"),
            body_width_mm=res_c.get("body_width_mm"),
            body_height_max_mm=res_c.get("body_height_max_mm"),
            pad_width_mm=res_c.get("pad_width_mm"),
            pad_length_mm=res_c.get("pad_length_mm"),
            pad_span_mm=res_c.get("pad_span_mm"),
            exposed_pad_mm=ep_tuple,
            thermal_via_spec=res_c.get("thermal_via_spec", ""),
            paste_mask_ratio=res_c.get("paste_mask_ratio"),
            solder_mask_expansion_mm=res_c.get("solder_mask_expansion_mm"),
            lcsc_footprint_ref=res_c.get("lcsc_footprint_ref", ""),
            source_pages=res_c.get("source_pages", []),
        )

        t_d = self.handoff_builder.build_task_d_simulation_curves(
            part_number, sections, sim_resources, curve_crops=curve_crops
        )
        res_d = self.llm.complete_json(t_d["system_prompt"], t_d["user_prompt"], t_d["image_paths"])
        if res_d.get("extracted_curves"):
            sim_resources.append(
                SimulationResource(
                    model_type="curve_table",
                    url=str(pdf_path),
                    filename=os.path.basename(pdf_path),
                    source_domain="local_datasheet",
                    verified_accessible=True,
                    extracted_curves=res_d["extracted_curves"],
                    notes="; ".join(res_d.get("recommended_sim_checks", [])),
                )
            )

        pack = ComponentKnowledgePack(
            part_number=part_number,
            manufacturer=res_a.get("manufacturer", ""),
            lcsc_id=lcsc_id,
            component_category=comp_cat,
            datasheet_path=str(pdf_path),
            extraction_meta=meta,
            sections=sections,
            pins=pins,
            operating_envelope=operating_env,
            typical_circuit=typical_circuit,
            footprint=footprint,
            simulation_resources=sim_resources,
            curve_crops=curve_crops,
        )
        pack.validation_issues = self.validator.validate(pack, target_operating_point)

        if output_dir:
            self.export_all(pack, output_dir)
        return pack

    @staticmethod
    def export_all(pack: ComponentKnowledgePack, output_dir: str) -> Dict[str, str]:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", pack.part_number)

        paths = {
            "knowledge_pack": str(out_dir / f"{safe_name}_knowledge_pack.json"),
            "jlceda_plan": str(out_dir / f"{safe_name}_jlceda_plan.json"),
            "spice_netlist": str(out_dir / f"{safe_name}_testbench.cir"),
            "report_md": str(out_dir / f"{safe_name}_report.md"),
        }
        Path(paths["knowledge_pack"]).write_text(pack.to_json(), encoding="utf-8")
        Path(paths["jlceda_plan"]).write_text(
            json.dumps(DownstreamExporter.to_jlceda_schematic_plan(pack), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        Path(paths["spice_netlist"]).write_text(
            DownstreamExporter.to_spice_testbench(pack), encoding="utf-8"
        )
        Path(paths["report_md"]).write_text(
            DownstreamExporter.to_markdown_report(pack), encoding="utf-8"
        )
        if pack.curve_crops:
            csv_path = str(out_dir / f"{safe_name}_curves_data.csv")
            Path(csv_path).write_text(DownstreamExporter.to_curves_csv(pack.curve_crops), encoding="utf-8")
            paths["curves_csv"] = csv_path
        return paths


# =============================================================================
# 8. Built-in Self-Test & CLI Entrypoint
# =============================================================================


class _SelfTestMockLLM(BaseLLMAdapter):
    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if "TASK A:" in user_prompt:
            return {
                "manufacturer": "DemoSemi",
                "component_category": "ic_or_module",
                "pins": [
                    {"pin_number": "1", "pin_name": "IN", "electrical_type": "power_in", "abs_max_v": 8.0, "abs_min_v": -0.3, "description": "Input supply", "source_page": 2},
                    {"pin_number": "2", "pin_name": "GND", "electrical_type": "ground", "abs_max_v": 0.3, "abs_min_v": -0.3, "description": "Ground", "source_page": 2},
                    {"pin_number": "3", "pin_name": "EN", "electrical_type": "input", "abs_max_v": 8.0, "abs_min_v": -0.3, "description": "Enable", "source_page": 2},
                    {"pin_number": "4", "pin_name": "BP", "electrical_type": "passive", "abs_max_v": 5.0, "abs_min_v": -0.3, "description": "Bypass", "source_page": 2},
                    {"pin_number": "5", "pin_name": "OUT", "electrical_type": "power_out", "abs_max_v": 6.0, "abs_min_v": -0.3, "description": "Regulator Output", "source_page": 2},
                ],
                "operating_envelope": {
                    "abs_max_ratings": {"vin_max_v": 8.0},
                    "recommended_conditions": {"vin_min_v": 1.7, "vin_max_v": 7.5, "ta_min_c": -40.0, "ta_max_c": 85.0},
                    "thermal_resistance": {"r_theta_ja": 180.0},
                    "tj_max_c": 150.0,
                    "esd_ratings": {"hbm": "2000V"},
                    "derating_notes": ["Keep Tj < 125C"],
                    "source_pages": [4],
                },
            }
        if "TASK B:" in user_prompt:
            return {
                "circuit_name": "RS3236 3.3V LDO Typical Circuit",
                "ic_designator": "U1",
                "source_pages": [6],
                "verified_external_only": True,
                "external_components": [
                    {"designator": "C1", "category": "capacitor", "value": "1uF", "rating_requirement": "16V X7R", "package_hint": "0402", "placement_rule": "Close to IN/GND"},
                    {"designator": "C2", "category": "capacitor", "value": "1uF", "rating_requirement": "10V X7R", "package_hint": "0402", "placement_rule": "Close to OUT/GND"},
                    {"designator": "C3", "category": "capacitor", "value": "10nF", "rating_requirement": "10V X7R", "package_hint": "0402", "placement_rule": "BP noise bypass"},
                ],
                "nets": [
                    {"net_name": "VIN", "net_class": "power", "connections": [["U1", "1"], ["U1", "3"], ["C1", "1"]]},
                    {"net_name": "GND", "net_class": "ground", "connections": [["U1", "2"], ["C1", "2"], ["C2", "2"], ["C3", "2"]]},
                    {"net_name": "BP", "net_class": "signal", "connections": [["U1", "4"], ["C3", "1"]]},
                    {"net_name": "VOUT_3V3", "net_class": "power", "connections": [["U1", "5"], ["C2", "1"]]},
                ],
                "design_equations": ["Ploss = (Vin - Vout) * Iout"],
                "layout_constraints": ["Place CIN and COUT within 2mm of IC pins"],
                "excluded_internal_references": ["Internal block diagram excluded"],
            }
        if "TASK C:" in user_prompt:
            return {
                "package_name": "SOT-23-5",
                "jedec_code": "MO-178",
                "pin_count": 5,
                "pitch_mm": 0.95,
                "body_length_mm": 2.9,
                "body_width_mm": 1.6,
                "body_height_max_mm": 1.25,
                "pad_width_mm": 0.69,
                "pad_length_mm": 0.99,
                "pad_span_mm": 2.59,
                "exposed_pad_mm": None,
                "source_pages": [9],
            }
        return {"extracted_curves": [], "recommended_sim_checks": ["Check line/load transient"]}


def run_selftest() -> None:
    import tempfile

    assert DatasheetSplitter.is_garbled_text("1ඍ 1.1 หྟ CPUோഈթԥఖ ଽᇂ ESP32-S3")
    assert not DatasheetSplitter.is_garbled_text("1 模组概述 1.1 特性 内置 ESP32-S3 系列芯片")
    assert DatasheetSplitter.is_toc_page("目录\n1 模组概述 2\n2 功能框图 9\n3 管脚定义 10\n4 电气特性 16")
    assert "magnetic_field" in CharacteristicCurveExtractor.classify_impact_factors("Inductance vs DC Bias & Magnetic Flux Density (mT)")
    assert CharacteristicCurveExtractor.matches_part_range("DSK34", "DSK32-DSK36")
    assert CharacteristicCurveExtractor.matches_part_range("DSK34", "DSK32-DSK34")
    assert [v for _, v in CharacteristicCurveExtractor._parse_axis_tick_tokens([(1,"10−1"),(2,"1"),(3,"10"),(4,"102"),(5,"103")])] == [0.1, 1.0, 10.0, 100.0, 1000.0]
    assert not CharacteristicCurveExtractor.matches_part_range("DSK34", "DSK37-DSK320")
    assert {"temperature", "current_load"}.issubset(set(CharacteristicCurveExtractor.classify_impact_factors("Forward Current Derating Curve vs Lead Temperature")))

    class _SyntheticSplitter(DatasheetSplitter):
        def extract_pages_text(self, pdf_path: str) -> Tuple[List[Tuple[int, str]], str]:
            return [
                (1, "目录\n1 模组概述 2\n2 功能框图 3\n3 模组原理图 4\n4 外围设计原理图 5"),
                (2, "Pin Configuration and Functions SOT23-5 1 IN 2 GND 3 EN 4 BP 5 OUT"),
                (3, "2 功能框图 Internal Block Diagram"),
                (4, "5 模组原理图 模组内部元件的电路图"),
                (5, "6 外围设计原理图 Typical Application Circuit CIN 1uF COUT 1uF"),
                (6, "Absolute Maximum Ratings VIN 8V Recommended Operating Conditions 1.7V to 7.5V"),
                (7, "Package Outline Dimensions Recommended Land Pattern SOT23-5 pitch 0.95mm"),
                (8, ""),  # visual-only page test
            ], "synthetic"

        def extract_outline_and_uri_links(self, pdf_path: str, total_pages: int):
            return [
                (3, 3, "2 功能框图", 0),
                (4, 4, "5 模组原理图", 0),
                (5, 5, "6 外围设计原理图", 0),
            ], [(7, "https://vendor.example.com/model/part.STEP"), (7, "https://vendor.example.com/fp/part.dxf")]

    with tempfile.TemporaryDirectory() as tmpdir:
        wf = DatasheetAIWorkflow(
            llm=_SelfTestMockLLM(),
            splitter=_SyntheticSplitter(extract_tables=False),
            crawler=SimulationAndMetaCrawler(enable_network=False),
        )
        pack = wf.run(
            pdf_path="synthetic.pdf",
            part_number="RS3236",
            lcsc_id="C379349",
            target_operating_point={"vin_v": 5.0, "ta_c": 45.0, "power_loss_w": 0.4},
            output_dir=tmpdir,
        )
        assert pack.passed_hard_checks(), f"Expected PASS, got: {pack.validation_issues}"
        assert 1 in pack.extraction_meta["toc_pages_excluded"], "TOC page not excluded!"
        assert 8 in pack.extraction_meta["visual_only_pages"], "Visual-only page not detected!"
        app_sec = next(s for s in pack.sections if s.section_type == "typical_application")
        assert 4 not in app_sec.page_numbers and 5 in app_sec.page_numbers, "Module internal schematic leaked!"
        assert any(r.model_type == "step_3d" for r in pack.simulation_resources)
        assert any(r.model_type == "cad_footprint" for r in pack.simulation_resources)

        # Negative test: inject internal leak
        pack.typical_circuit.external_components.append(  # type: ignore[union-attr]
            ExternalComponentSpec(designator="U_INT", category="ic", value="bandgap")
        )
        bad = EngineeringValidator().validate(pack)
        assert any(i.rule_id == "INT-003" and i.severity == "FAIL" for i in bad)

        print("[SELFTEST v3.2.1 PASS] Garble guard, TOC filter, Outline quarantine, URI STEP/DXF harvest, Visual-only detection, and Anti-leak guard all verified.")


def build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DuXing-PCB Reusable Datasheet-to-Schematic & Simulation Pipeline v3.2"
    )
    parser.add_argument("--selftest", action="store_true", help="Run built-in end-to-end self-test")
    sub = parser.add_subparsers(dest="command")

    p_prompt = sub.add_parser("export-prompt", help="Split PDF, extract tables/URIs, render PNGs, export AI handoff bundle")
    p_prompt.add_argument("--pdf", required=True)
    p_prompt.add_argument("--part", required=True)
    p_prompt.add_argument("--lcsc", default="")
    p_prompt.add_argument("--vendor-url", default="")
    p_prompt.add_argument("--render-images", action="store_true")
    p_prompt.add_argument("--max-render-pages", type=int, default=4)
    p_prompt.add_argument("--curve-scale", type=float, default=2.6)
    p_prompt.add_argument("--no-curves", action="store_true")
    p_prompt.add_argument("--no-tables", action="store_true")
    p_prompt.add_argument("--out", default="./duxing_out")

    p_run = sub.add_parser("analyze", help="Run full automated LLM pipeline + validation + export")
    p_run.add_argument("--pdf", required=True)
    p_run.add_argument("--part", required=True)
    p_run.add_argument("--lcsc", default="")
    p_run.add_argument("--vendor-url", default="")
    p_run.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    p_run.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    p_run.add_argument("--model", default=os.environ.get("DUXING_LLM_MODEL", "gpt-4o-mini"))
    p_run.add_argument("--vision", action="store_true", help="Send rendered datasheet page PNGs as multimodal Vision input")
    p_run.add_argument("--vin", type=float, default=None)
    p_run.add_argument("--ta", type=float, default=25.0)
    p_run.add_argument("--ploss", type=float, default=None)
    p_run.add_argument("--out", default="./duxing_out")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_cli()
    args = parser.parse_args(argv)

    if args.selftest:
        run_selftest()
        return 0

    if args.command == "export-prompt":
        wf = DatasheetAIWorkflow(
            splitter=DatasheetSplitter(
                render_images=args.render_images,
                max_rendered_pages_per_section=args.max_render_pages,
                extract_tables=not args.no_tables,
            ),
            curve_extractor=CharacteristicCurveExtractor(
                crop_scale=args.curve_scale,
                max_crops_per_pdf=0 if args.no_curves else 24,
            ),
            crawler=SimulationAndMetaCrawler(cache_dir=os.path.join(args.out, ".crawl_cache")),
        )
        bundle = wf.prepare_handoff_bundle(
            pdf_path=args.pdf,
            part_number=args.part,
            lcsc_id=args.lcsc,
            vendor_url=args.vendor_url,
            output_dir=args.out,
        )
        direct_n = sum(1 for c in bundle["curve_crops"] if c["extraction_mode"] == "direct_vector_data")
        vision_n = len(bundle["curve_crops"]) - direct_n
        print(f"Exported AI handoff bundle for {args.part} -> {args.out}")
        print(f"Meta: {bundle['extraction_meta']}")
        print(f"Sections: {[(s['section_type'], s['pages'], s['routing_source']) for s in bundle['sections_summary']]}")
        print(f"Curves: total={len(bundle['curve_crops'])} (direct_vector_data={direct_n}, guided_vision_roi={vision_n})")
        return 0

    if args.command == "analyze":
        if not args.api_key:
            print("ERROR: --api-key or OPENAI_API_KEY is required for `analyze`.", file=sys.stderr)
            return 2
        llm = OpenAICompatibleAdapter(
            api_key=args.api_key,
            model=args.model,
            base_url=args.base_url,
            enable_vision=args.vision,
        )
        wf = DatasheetAIWorkflow(
            llm=llm,
            splitter=DatasheetSplitter(render_images=args.vision),
            crawler=SimulationAndMetaCrawler(cache_dir=os.path.join(args.out, ".crawl_cache")),
        )
        target_op: Dict[str, float] = {"ta_c": args.ta}
        if args.vin is not None:
            target_op["vin_v"] = args.vin
        if args.ploss is not None:
            target_op["power_loss_w"] = args.ploss

        pack = wf.run(
            pdf_path=args.pdf,
            part_number=args.part,
            lcsc_id=args.lcsc,
            vendor_url=args.vendor_url,
            target_operating_point=target_op if len(target_op) > 1 else None,
            output_dir=args.out,
        )
        print(f"Completed {args.part} | Hard checks passed: {pack.passed_hard_checks()} | Out: {args.out}")
        return 0 if pack.passed_hard_checks() else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
