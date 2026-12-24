# -*- coding: utf-8 -*-
"""Closed-form electrical, SI and thermal checks (IPC-2221, Ohm, IPC-2141)."""
from __future__ import annotations

import math

COPPER_OZ_MIL = 1.378
COPPER_OZ_MM = 0.035
RHO_CU = 1.72e-8
MIL = 2.54e-5
C_LIGHT_MM_NS = 299.792458


class PhysicsError(ValueError):
    pass


def copper_area_mil2(width_mil: float, thickness_oz: float = 1.0) -> float:
    if width_mil <= 0 or thickness_oz <= 0:
        raise PhysicsError("width and copper thickness must be positive")
    return width_mil * thickness_oz * COPPER_OZ_MIL


def trace_current(width_mil: float, thickness_oz: float = 1.0,
                  delta_t_c: float = 10.0, internal: bool = False) -> float:
    if delta_t_c <= 0:
        raise PhysicsError("delta_t_c must be positive")
    area = copper_area_mil2(width_mil, thickness_oz)
    k = 0.024 if internal else 0.048
    return k * (delta_t_c ** 0.44) * (area ** 0.725)


def trace_delta_t(current_a: float, width_mil: float,
                  thickness_oz: float = 1.0, internal: bool = False) -> float:
    if current_a <= 0:
        raise PhysicsError("current must be positive")
    area = copper_area_mil2(width_mil, thickness_oz)
    k = 0.024 if internal else 0.048
    return ((current_a / (k * area ** 0.725)) ** (1 / 0.44))


def via_current(drill_mil: float, plating_mil: float = 1.0,
                delta_t_c: float = 10.0) -> float:
    if drill_mil <= 0 or plating_mil <= 0 or delta_t_c <= 0:
        raise PhysicsError("drill, plating and delta_t_c must be positive")
    area = math.pi * drill_mil * plating_mil
    return 0.048 * (delta_t_c ** 0.44) * (area ** 0.725)


def vias_for_current(current_a: float, drill_mm: float = 0.3,
                     plating_mil: float = 1.0, delta_t_c: float = 10.0,
                     safety_factor: float = 1.5) -> int:
    if current_a <= 0 or drill_mm <= 0 or safety_factor <= 0:
        raise PhysicsError("current, drill_mm and safety_factor must be positive")
    per_via = via_current(drill_mm / 0.0254, plating_mil, delta_t_c)
    return max(1, math.ceil((current_a * safety_factor) / per_via))


def ir_drop(current_a: float, length_mm: float, width_mil: float,
            thickness_oz: float = 1.0) -> float:
    if current_a < 0 or length_mm < 0:
        raise PhysicsError("current and length must be non-negative")
    area_m2 = copper_area_mil2(width_mil, thickness_oz) * (MIL ** 2)
    return current_a * (RHO_CU * (length_mm * 1e-3) / area_m2)


def junction_temp(power_w: float, theta_ja_c_per_w: float, ambient_c: float) -> float:
    if theta_ja_c_per_w <= 0 or power_w < 0:
        raise PhysicsError("theta_ja must be positive and power_w non-negative")
    return ambient_c + power_w * theta_ja_c_per_w


def width_for_current(current_a: float, thickness_oz: float = 1.0,
                      delta_t_c: float = 10.0, internal: bool = False) -> float:
    if current_a <= 0 or thickness_oz <= 0 or delta_t_c <= 0:
        raise PhysicsError("current, thickness and delta_t_c must be positive")
    k = 0.024 if internal else 0.048
    area_mil2 = (current_a / (k * delta_t_c ** 0.44)) ** (1 / 0.725)
    width_mil = area_mil2 / (thickness_oz * COPPER_OZ_MIL)
    return width_mil * MIL * 1000.0


def width_for_ir_drop(current_a: float, length_mm: float, max_drop_v: float,
                      thickness_oz: float = 1.0) -> float:
    if current_a <= 0 or length_mm <= 0 or max_drop_v <= 0 or thickness_oz <= 0:
        raise PhysicsError("current, length, max_drop_v and thickness must be positive")
    t_m = thickness_oz * COPPER_OZ_MIL * MIL
    w_m = (current_a * RHO_CU * (length_mm * 1e-3)) / (t_m * max_drop_v)
    return w_m * 1e3


def width_for_current_and_drop(current_a: float, length_mm: float,
                               max_drop_v: float | None = None,
                               thickness_oz: float = 1.0,
                               delta_t_c: float = 10.0,
                               internal: bool = False) -> dict:
    w_th = width_for_current(current_a, thickness_oz, delta_t_c, internal)
    w_ir = width_for_ir_drop(current_a, length_mm, max_drop_v, thickness_oz) if (max_drop_v and length_mm > 0) else 0.0
    return {
        "width_mm": round(max(w_th, w_ir), 4),
        "thermal_width_mm": round(w_th, 4),
        "ir_drop_width_mm": round(w_ir, 4),
        "governing": "ir_drop" if w_ir > w_th else "thermal",
    }


def critical_length_mm(rise_time_ns: float, er_eff: float = 4.0) -> float:
    if rise_time_ns <= 0 or er_eff <= 0:
        raise PhysicsError("rise_time_ns and er_eff must be positive")
    return (rise_time_ns * (C_LIGHT_MM_NS / math.sqrt(er_eff))) / 6.0


def max_stub_length_mm(rise_time_ns: float, er_eff: float = 4.0) -> float:
    if rise_time_ns <= 0 or er_eff <= 0:
        raise PhysicsError("rise_time_ns and er_eff must be positive")
    return (rise_time_ns * (C_LIGHT_MM_NS / math.sqrt(er_eff))) / 20.0


def stitching_via_pitch_mm(max_freq_mhz: float | None = None, er_eff: float = 4.0) -> dict:
    if max_freq_mhz is None:
        return {"pitch_mm": 5.0, "estimated": True, "formula": "default 5 mm (frequency unspecified)"}
    if max_freq_mhz <= 0 or er_eff <= 0:
        raise PhysicsError("max_freq_mhz and er_eff must be positive")
    wl = ((C_LIGHT_MM_NS * 1e9) / math.sqrt(er_eff)) / (max_freq_mhz * 1e6)
    return {"pitch_mm": round(wl / 20.0, 3), "estimated": False, "formula": "lambda/20"}


def via_aspect_ratio(board_thickness_mm: float, drill_mm: float, max_ratio: float = 10.0) -> dict:
    if board_thickness_mm <= 0 or drill_mm <= 0 or max_ratio <= 0:
        raise PhysicsError("thickness, drill and max_ratio must be positive")
    ratio = board_thickness_mm / drill_mm
    return {"rule": "P14", "ratio": round(ratio, 2), "limit": max_ratio, "ok": ratio <= max_ratio}


def analog_ripple_limit_v(vref_v: float, adc_bits: int) -> float:
    if vref_v <= 0 or adc_bits <= 0:
        raise PhysicsError("vref_v and adc_bits must be positive")
    return (vref_v / (2 ** adc_bits)) / 10.0


def microstrip_impedance_ohm(width_mm: float, height_mm: float,
                             er: float = 4.2, thickness_oz: float = 1.0) -> float:
    if width_mm <= 0 or height_mm <= 0 or er <= 1.0 or thickness_oz <= 0:
        raise PhysicsError("width, height, er (>1) and thickness must be positive")
    t_mm = thickness_oz * COPPER_OZ_MM
    return (87.0 / math.sqrt(er + 1.41)) * math.log((5.98 * height_mm) / (0.8 * width_mm + t_mm))


def check_impedance(measured_ohm: float, target_ohm: float, tolerance_pct: float = 10.0) -> dict:
    if target_ohm <= 0 or tolerance_pct <= 0:
        raise PhysicsError("target_ohm and tolerance_pct must be positive")
    err_pct = abs(measured_ohm - target_ohm) / target_ohm * 100.0
    return {"rule": "D7", "measured_ohm": round(measured_ohm, 2), "target_ohm": target_ohm,
            "error_pct": round(err_pct, 2), "tolerance_pct": tolerance_pct, "ok": err_pct <= tolerance_pct}


def check_margin(measured: float, limit: float, kind: str) -> dict:
    ratio = measured / limit if limit else float("inf")
    return {"kind": kind, "value": round(measured, 4), "limit": limit,
            "ratio": round(ratio, 3), "ok": measured <= limit}
