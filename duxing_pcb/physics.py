# -*- coding: utf-8 -*-
"""Closed-form electrical and thermal checks.

Nothing here needs a field solver: current capacity, temperature rise, IR drop
and steady-state junction temperature are all analytic. The inputs come from
the design contract, the fab stackup and the datasheet (Rth, Vf, Imax).

Formulas: IPC-2221 for conductor current capacity (external and internal),
IPC-2152-style de-rating is NOT applied here; results are conservative enough
for a pre-fab gate and are labelled as estimates in the report.
"""
from __future__ import annotations

COPPER_OZ_MIL = 1.378       # 1 oz copper thickness in mil
RHO_CU = 1.72e-8            # ohm * metre at 20 C
MIL = 2.54e-5               # metre per mil


class PhysicsError(ValueError):
    pass


def copper_area_mil2(width_mil: float, thickness_oz: float = 1.0) -> float:
    if width_mil <= 0 or thickness_oz <= 0:
        raise PhysicsError("width and copper thickness must be positive")
    return width_mil * thickness_oz * COPPER_OZ_MIL


def trace_current(width_mil: float, thickness_oz: float = 1.0,
                  delta_t_c: float = 10.0, internal: bool = False) -> float:
    """Max current in A for a given allowed temperature rise (IPC-2221)."""
    if delta_t_c <= 0:
        raise PhysicsError("delta_t_c must be positive")
    area = copper_area_mil2(width_mil, thickness_oz)
    k = 0.024 if internal else 0.048
    return k * (delta_t_c ** 0.44) * (area ** 0.725)


def trace_delta_t(current_a: float, width_mil: float,
                  thickness_oz: float = 1.0, internal: bool = False) -> float:
    """Temperature rise in C for a given current (inverse of trace_current)."""
    if current_a <= 0:
        raise PhysicsError("current must be positive")
    area = copper_area_mil2(width_mil, thickness_oz)
    k = 0.024 if internal else 0.048
    return ((current_a / (k * area ** 0.725)) ** (1 / 0.44))


def via_current(drill_mil: float, plating_mil: float = 1.0,
                delta_t_c: float = 10.0) -> float:
    """Barrel current capacity, treated as an external conductor of the plating.

    The annulus is unfolded into a strip: width = circumference,
    thickness = plating.
    """
    if drill_mil <= 0 or plating_mil <= 0:
        raise PhysicsError("drill and plating must be positive")
    width = 3.141592653589793 * drill_mil
    area = width * plating_mil
    return 0.048 * (delta_t_c ** 0.44) * (area ** 0.725)


def ir_drop(current_a: float, length_mm: float, width_mil: float,
            thickness_oz: float = 1.0) -> float:
    """Resistance and IR drop of a straight copper run (volts)."""
    area_m2 = copper_area_mil2(width_mil, thickness_oz) * (MIL ** 2)
    length_m = length_mm * 1e-3
    r = RHO_CU * length_m / area_m2
    return current_a * r


def junction_temp(power_w: float, theta_ja_c_per_w: float, ambient_c: float) -> float:
    """Steady-state junction temperature from the datasheet thermal resistance."""
    if theta_ja_c_per_w <= 0:
        raise PhysicsError("theta_ja must be positive")
    return ambient_c + power_w * theta_ja_c_per_w


def width_for_current(current_a: float, thickness_oz: float = 1.0,
                      delta_t_c: float = 10.0, internal: bool = False) -> float:
    """Minimum trace width in mm for a current and allowed rise (IPC-2221).

    Golden cross-check against kicad-tools (MIT): 15 A, 2 oz, 10 C gives
    6.29 mm external and 16.37 mm internal.
    """
    if current_a <= 0:
        raise PhysicsError("current must be positive")
    k = 0.024 if internal else 0.048
    area_mil2 = (current_a / (k * delta_t_c ** 0.44)) ** (1 / 0.725)
    width_mil = area_mil2 / (thickness_oz * COPPER_OZ_MIL)
    return width_mil * MIL * 1000.0  # mil -> mm


def check_margin(measured: float, limit: float, kind: str) -> dict:
    """Uniform PASS/FAIL shape so every result can be reported the same way."""
    ratio = measured / limit if limit else float("inf")
    return {"kind": kind, "value": round(measured, 4), "limit": limit,
            "ratio": round(ratio, 3), "ok": measured <= limit}
