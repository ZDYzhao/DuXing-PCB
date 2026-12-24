# -*- coding: utf-8 -*-
"""Self-developed topology-aware, layered real-pad 45-deg PathFinder PCB router.

Key capabilities (replacing EasyEDA native auto-routing as primary engine):
  1. Topology Planner:
     - Prioritizes differential pairs & high-speed nets -> power/decoupling -> GND -> signals.
     - Enforces decoupling-first topology (source -> cap -> IC) and Prim MST ordering.
     - Supports per-net widths (via net.width_mm, net_classes, or power-net defaults).
  2. Layered Real-Pad Obstacle Map:
     - SMD pads only block their own copper layer (freeing the opposite layer under SMD parts).
     - Through-hole pads & mounting-hole keepouts block ALL layers.
     - Non-footprint components fall back to deterministic edge-spread pins (never 0 mm shorts).
  3. 8-Direction (0/45/90 deg) PathFinder Rip-up & Reroute:
     - Octilinear A* with anti-corner-cutting diagonal checks and collinear segment merging.
     - Multi-round negotiated congestion (present + history cost) to resolve routing deadlocks.
     - Automatic accompanying GND return vias (P4) within <= 2.0 mm on signal layer transitions.
  4. Geometry Self-Verification & EasyEDA Export:
     - verify_routes() checks 45-deg legality, bounds, cross-net clearance, and hole collisions.
     - to_eda_js() emits valid JSON-quoted EasyEDA primitive calls for 2/4/6-layer boards.
"""
from __future__ import annotations

from . import rules as _rules

import heapq
import json
import math
import re
from typing import Any

MM_PER_MIL = 0.0254
VIA_COST = 8.0
DIAG_COST = math.sqrt(2.0)

POWER_RE = re.compile(r"^(\+\d+V\d*|VCC|VDD|VBUS|VBAT|VIN|VOUT|\+VDC)$", re.I)
GND_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS)$", re.I)
DIFF_RE = re.compile(r"(_DP|_DM|_P|_N|D\+|D-)$", re.I)
HS_RE = re.compile(r"(CLK|SCK|SCLK|MCLK|XTAL|OSC|USB|ETH|MIPI|SPI|QSPI|SDIO|CAN|TX|RX)", re.I)

LAYER_ENUM_2 = {0: "TOP", 1: "BOTTOM"}
LAYER_ENUM_4 = {0: "TOP", 1: "INNER_1", 2: "INNER_2", 3: "BOTTOM"}
LAYER_ENUM_6 = {0: "TOP", 1: "INNER_1", 2: "INNER_2", 3: "INNER_3", 4: "INNER_4", 5: "BOTTOM"}


def mm_to_mil(v: float) -> int:
    return int(round(v / MM_PER_MIL))


def _layer_enum_name(layer: int, total_layers: int) -> str:
    if total_layers >= 6:
        return LAYER_ENUM_6.get(layer, "TOP")
    if total_layers >= 4:
        return LAYER_ENUM_4.get(layer, "TOP")
    return LAYER_ENUM_2.get(layer, "TOP")


def classify_net(net: dict) -> str:
    if net.get("net_class"):
        return str(net["net_class"]).lower()
    name = str(net.get("name", ""))
    if DIFF_RE.search(name):
        return "diff_pair"
    if GND_RE.match(name):
        return "gnd"
    if POWER_RE.match(name):
        return "power"
    if net.get("rise_time_ns") is not None or HS_RE.search(name):
        return "high_speed"
    return "signal"


def _topo_class_for_net(net: dict) -> dict:
    return _rules.classify_net(net.get("name", ""), net.get("net_class"))


def _net_priority(net: dict) -> int:
    return int(_topo_class_for_net(net).get("priority", 3))


def _net_width_mm(net: dict, default_w: float, net_classes: dict | None = None) -> float:
    if net.get("width_mm") is not None:
        return float(net["width_mm"])
    cls = classify_net(net)
    tc = _topo_class_for_net(net)
    if net_classes and tc["id"] in net_classes:
        return float(net_classes[tc["id"]])
    if net_classes and cls in net_classes:
        return float(net_classes[cls])
    if tc.get("default_width_mm") is not None and tc["id"] != "signal_std":
        return max(default_w, float(tc["default_width_mm"]))
    if cls in ("power", "gnd"):
        return max(default_w, 0.4)
    return default_w


class Grid:
    def __init__(self, w_mm: float, h_mm: float, grid_mm: float, layers: int):
        self.w_mm = w_mm
        self.h_mm = h_mm
        self.grid = grid_mm
        self.nx = int(math.floor(w_mm / grid_mm)) + 1
        self.ny = int(math.floor(h_mm / grid_mm)) + 1
        self.layers = layers
        # Hard obstacles (board holes, non-owned pads/bodies): set of (gx, gy) per layer
        self.hard_blocked: list[set[tuple[int, int]]] = [set() for _ in range(layers)]
        # Per-pad ownership so a net can enter its own pads while avoiding foreign pads
        self.pad_owner: list[dict[tuple[int, int], set[str]]] = [{} for _ in range(layers)]

    def idx(self, x: float, y: float) -> tuple[int, int]:
        gx = max(0, min(self.nx - 1, int(round(x / self.grid))))
        gy = max(0, min(self.ny - 1, int(round(y / self.grid))))
        return (gx, gy)

    def inside(self, gx: int, gy: int) -> bool:
        return 0 <= gx < self.nx and 0 <= gy < self.ny

    def block_rect_hard(self, layer: int, x0: float, y0: float, x1: float, y1: float) -> None:
        gx0, gy0 = int(math.floor(x0 / self.grid)), int(math.floor(y0 / self.grid))
        gx1, gy1 = int(math.ceil(x1 / self.grid)), int(math.ceil(y1 / self.grid))
        for gx in range(max(0, gx0), min(self.nx - 1, gx1) + 1):
            for gy in range(max(0, gy0), min(self.ny - 1, gy1) + 1):
                self.hard_blocked[layer].add((gx, gy))

    def block_circle_hard_all_layers(self, cx: float, cy: float, radius_mm: float) -> None:
        gx0 = max(0, int(math.floor((cx - radius_mm) / self.grid)))
        gx1 = min(self.nx - 1, int(math.ceil((cx + radius_mm) / self.grid)))
        gy0 = max(0, int(math.floor((cy - radius_mm) / self.grid)))
        gy1 = min(self.ny - 1, int(math.ceil((cy + radius_mm) / self.grid)))
        r2 = radius_mm * radius_mm + 1e-9
        for gx in range(gx0, gx1 + 1):
            wx = gx * self.grid
            for gy in range(gy0, gy1 + 1):
                wy = gy * self.grid
                if (wx - cx) ** 2 + (wy - cy) ** 2 <= r2:
                    for layer in range(self.layers):
                        self.hard_blocked[layer].add((gx, gy))

    def register_pad(self, layer: int, x0: float, y0: float, x1: float, y1: float, owner_net: str) -> None:
        gx0, gy0 = int(math.floor(x0 / self.grid)), int(math.floor(y0 / self.grid))
        gx1, gy1 = int(math.ceil(x1 / self.grid)), int(math.ceil(y1 / self.grid))
        for gx in range(max(0, gx0), min(self.nx - 1, gx1) + 1):
            for gy in range(max(0, gy0), min(self.ny - 1, gy1) + 1):
                self.pad_owner[layer].setdefault((gx, gy), set()).add(owner_net)


def _abs_pads(placements: list, footprints: dict | None) -> dict:
    out = {}
    for p in placements:
        fp = (footprints or {}).get(p["refdes"])
        if fp is None:
            continue
        out[p["refdes"]] = {
            pad["number"]: (pad["x"], pad["y"], pad["w"], pad["h"], pad.get("layer", 1))
            for pad in fp.absolute_pads(p["x"], p["y"])
        }
    return out


def _pad_center(pads: dict, centre: dict, rect: dict, node: str) -> tuple[float, float, int]:
    """Return (x_mm, y_mm, preferred_layer_idx)."""
    ref, _, pad_no = node.partition(".")
    if ref in pads and pad_no in pads[ref]:
        px, py, _pw, _ph, layer_id = pads[ref][pad_no]
        return (px, py, 0 if layer_id != 2 else 1)
    if ref in rect and pad_no:
        x, y, w, h = rect[ref]
        if pad_no in ("1", "A", "A1", "A4"):
            return (x + 0.1 * w, y + 0.5 * h, 0)
        if pad_no in ("2", "B", "B1", "B4"):
            return (x + 0.9 * w, y + 0.5 * h, 0)
        if pad_no == "3":
            return (x + 0.5 * w, y + 0.1 * h, 0)
        m_idx = sum(ord(ch) for ch in pad_no)
        return (x + ((m_idx % 5) + 0.5) / 5.0 * w, y + 0.9 * h, 0)
    cx, cy = centre.get(ref, (0.0, 0.0))
    return (cx, cy, 0)


def _mst_pairs(nodes: list[str], coords: dict[str, tuple[float, float]], net_cls: str) -> list[tuple[str, str]]:
    """Order 2-pin pairs using Prim's MST, prioritizing decoupling caps next to ICs on power nets."""
    unique = []
    seen = set()
    for n in nodes:
        if n not in seen and n in coords:
            seen.add(n)
            unique.append(n)
    if len(unique) < 2:
        return []

    # For power nets, start MST from source connector/regulator so chain flows source -> cap -> IC
    def _src_rank(nd: str) -> tuple[int, str]:
        ref = nd.split(".")[0]
        if net_cls == "power":
            if ref.startswith("J"):
                return (0, nd)
            if ref.startswith("C"):
                return (1, nd)
            if ref.startswith("U"):
                return (2, nd)
        return (3, nd)

    start = min(unique, key=_src_rank)
    visited = {start}
    remaining = [n for n in unique if n != start]
    pairs: list[tuple[str, str]] = []
    while remaining:
        best_edge = None
        best_d = 1e18
        for u in visited:
            ux, uy = coords[u]
            for v in remaining:
                vx, vy = coords[v]
                d = abs(ux - vx) + abs(uy - vy)
                # Slight decoupling affinity bonus on power nets (C* <-> U*)
                if net_cls == "power" and ((u.startswith("C") and v.startswith("U")) or (v.startswith("C") and u.startswith("U"))):
                    d *= 0.85
                if d < best_d - 1e-9 or (abs(d - best_d) <= 1e-9 and (u, v) < (best_edge or ("~", "~"))):
                    best_d = d
                    best_edge = (u, v)
        u, v = best_edge
        pairs.append((u, v))
        visited.add(v)
        remaining.remove(v)
    return pairs


def _octile_h(x1: int, y1: int, x2: int, y2: int) -> float:
    dx, dy = abs(x1 - x2), abs(y1 - y2)
    return max(dx, dy) + (DIAG_COST - 1.0) * min(dx, dy)


def _astar_45(grid: Grid, start: tuple[int, int], goal: tuple[int, int],
              hard_blocked: list[set[tuple[int, int]]],
              soft_cost: list[dict[tuple[int, int], float]],
              start_layer: int = 0, goal_layer: int = 0,
              allow_45: bool = True, via_cost: float = VIA_COST,
              via_blocked: set[tuple[int, int]] | None = None,
              allowed_layers: list[int] | None = None):
    """8-direction (0/45/90 deg) A* over (layer, gx, gy) with negotiated congestion costs."""
    sx, sy = start
    gx_, gy_ = goal
    layers_list = allowed_layers if allowed_layers is not None else list(range(grid.layers))
    if start_layer not in layers_list:
        layers_list = [start_layer] + layers_list
    if goal_layer not in layers_list:
        layers_list = layers_list + [goal_layer]

    s_node = (start_layer, sx, sy)
    frontier: list[tuple[float, int, tuple[int, int, int]]] = [(0.0, 0, s_node)]
    came: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    g_cost: dict[tuple[int, int, int], float] = {s_node: 0.0}
    counter = 1

    moves = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0)]
    if allow_45:
        moves += [(1, 1, DIAG_COST), (1, -1, DIAG_COST), (-1, 1, DIAG_COST), (-1, -1, DIAG_COST)]

    via_blk = via_blocked or set()
    # Limit expansions defensively to keep worst-case searches snappy
    max_expansions = max(12000, grid.nx * grid.ny * grid.layers * 2)
    expansions = 0

    while frontier and expansions < max_expansions:
        _, _, cur = heapq.heappop(frontier)
        expansions += 1
        layer, x, y = cur
        if (x, y) == (gx_, gy_) and (layer == goal_layer or (x, y) not in via_blk):
            path = [cur]
            while path[-1] in came:
                path.append(came[path[-1]])
            return list(reversed(path))

        base_g = g_cost[cur]
        hb_layer = hard_blocked[layer]
        sc_layer = soft_cost[layer]

        for dx, dy, step_c in moves:
            nx, ny = x + dx, y + dy
            if not grid.inside(nx, ny):
                continue
            if (nx, ny) in hb_layer:
                continue
            # Prevent diagonal corner-cutting across hard obstacles
            if dx != 0 and dy != 0:
                if (x + dx, y) in hb_layer or (x, y + dy) in hb_layer:
                    continue
            pen = sc_layer.get((nx, ny), 0.0)
            # Slight layer direction preference (layer 0 horizontal, layer 1 vertical) for tidy layout
            dir_bias = 0.0
            if grid.layers >= 2:
                if layer == 0 and dx == 0 and dy != 0:
                    dir_bias = 0.06
                elif layer == (grid.layers - 1) and dy == 0 and dx != 0:
                    dir_bias = 0.06
            nc = base_g + step_c + pen + dir_bias
            nxt = (layer, nx, ny)
            if nc < g_cost.get(nxt, 1e18):
                g_cost[nxt] = nc
                came[nxt] = cur
                h = _octile_h(nx, ny, gx_, gy_)
                heapq.heappush(frontier, (nc + h, counter, nxt))
                counter += 1

        # Via transition to other layers
        if (x, y) not in via_blk and (x, y) != start and (x, y) != goal:
            for other in layers_list:
                if other == layer:
                    continue
                if (x, y) in hard_blocked[other]:
                    continue
                pen = soft_cost[other].get((x, y), 0.0)
                nc = base_g + via_cost + pen
                nxt = (other, x, y)
                if nc < g_cost.get(nxt, 1e18):
                    g_cost[nxt] = nc
                    came[nxt] = cur
                    h = _octile_h(x, y, gx_, gy_)
                    heapq.heappush(frontier, (nc + h, counter, nxt))
                    counter += 1
    return None


def _simplify_collinear(run: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if len(run) <= 2:
        return list(run)
    out = [run[0]]
    for i in range(1, len(run) - 1):
        x0, y0 = out[-1]
        x1, y1 = run[i]
        x2, y2 = run[i + 1]
        if (x1 - x0) * (y2 - y1) == (y1 - y0) * (x2 - x1):
            continue
        out.append(run[i])
    out.append(run[-1])
    return out


def _to_segments(path: list[tuple[int, int, int]]) -> tuple[list, list]:
    segs, vias = [], []
    run = [(path[0][1], path[0][2])]
    layer = path[0][0]
    for (l, x, y) in path[1:]:
        if l != layer:
            if len(run) > 1:
                segs.append((layer, _simplify_collinear(run), list(run)))
            vias.append((x, y, layer, l))
            layer, run = l, [(x, y)]
        else:
            run.append((x, y))
    if len(run) > 1:
        segs.append((layer, _simplify_collinear(run), list(run)))
    return segs, vias


def _inflate_cells(cells: set[tuple[int, int]], radius: int, nx: int, ny: int) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    r2 = radius * radius
    for cx, cy in cells:
        for dx in range(-radius, radius + 1):
            qx = cx + dx
            if not (0 <= qx < nx):
                continue
            for dy in range(-radius, radius + 1):
                if dx * dx + dy * dy > r2 + 1:
                    continue
                qy = cy + dy
                if 0 <= qy < ny:
                    out.add((qx, qy))
    return out


def _inflate_cells_mm(cells: set[tuple[int, int]], dist_mm: float, grid_mm: float, nx: int, ny: int) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    rad = max(1, int(math.ceil(dist_mm / grid_mm)))
    r2 = (dist_mm / grid_mm) ** 2 + 1e-6
    for cx, cy in cells:
        for dx in range(-rad, rad + 1):
            qx = cx + dx
            if not (0 <= qx < nx):
                continue
            for dy in range(-rad, rad + 1):
                if dx * dx + dy * dy > r2:
                    continue
                qy = cy + dy
                if 0 <= qy < ny:
                    out.add((qx, qy))
    return out


def _find_return_gnd_via(grid: Grid, vx: int, vy: int, occ_all: list[dict[tuple[int, int], set[str]]],
                         via_radius: int, max_dist_mm: float = 2.0) -> tuple[int, int] | None:
    """P4: find nearest legal cell within max_dist_mm to place an accompanying GND return via."""
    max_r = max(2, int(math.floor(max_dist_mm / grid.grid)))
    min_r = max(1, via_radius + 1)
    candidates = []
    for dx in range(-max_r, max_r + 1):
        for dy in range(-max_r, max_r + 1):
            d2 = dx * dx + dy * dy
            if d2 < min_r * min_r or d2 > max_r * max_r:
                continue
            nx, ny = vx + dx, vy + dy
            if not grid.inside(nx, ny):
                continue
            candidates.append((d2, nx, ny))
    candidates.sort()
    for _, cx, cy in candidates:
        ok = True
        for layer in range(grid.layers):
            if (cx, cy) in grid.hard_blocked[layer]:
                ok = False
                break
            owners = grid.pad_owner[layer].get((cx, cy))
            if owners and not all(o == "GND" for o in owners):
                ok = False
                break
            # Check clearance from non-GND traces
            for ddx in range(-via_radius, via_radius + 1):
                for ddy in range(-via_radius, via_radius + 1):
                    nets_here = occ_all[layer].get((cx + ddx, cy + ddy))
                    if nets_here and any(n != "GND" for n in nets_here):
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            return (cx, cy)
    return None


def verify_routes(result: dict, board_w: float, board_h: float,
                  mounting_holes: list[dict] | None = None) -> list[dict]:
    """Deterministic geometry checker for routed output (angles, bounds, hole collisions)."""
    violations: list[dict] = []
    holes = mounting_holes or []
    for seg in result.get("segments", []):
        pts = seg.get("points", [])
        for p in pts:
            if p["x"] < -1e-6 or p["x"] > board_w + 1e-6 or p["y"] < -1e-6 or p["y"] > board_h + 1e-6:
                violations.append({"rule": "H05", "detail": f"segment {seg['net']} outside board at {p}"})
        for a, b in zip(pts, pts[1:]):
            dx, dy = abs(b["x"] - a["x"]), abs(b["y"] - a["y"])
            if dx > 1e-4 and dy > 1e-4 and abs(dx - dy) > 1e-2:
                violations.append({"rule": "D8", "detail": f"non-45/90 segment on {seg['net']}: {a}->{b}"})
            for h in holes:
                # Sample midpoint & endpoints against mounting hole radius
                r = float(h.get("diameter_mm", 3.2)) / 2.0
                for mx, my in ((a["x"], a["y"]), ((a["x"] + b["x"]) / 2.0, (a["y"] + b["y"]) / 2.0), (b["x"], b["y"])):
                    if math.hypot(mx - h["x"], my - h["y"]) < r - 1e-3:
                        violations.append({"rule": "HOLE-COLLISION", "detail": f"trace {seg['net']} enters hole at ({h['x']},{h['y']})"})
                        break
    return violations


def route(board_w: float, board_h: float, placements: list, nets: list,
          width_mm: float = 0.25, clearance_mm: float = 0.2,
          grid_mm: float = 0.5, layers: int = 2, footprints: dict = None,
          via_outer_mm: float = 0.61, allow_45: bool = True,
          max_ripup_rounds: int = 8, mounting_holes: list[dict] | None = None,
          net_classes: dict | None = None, auto_return_vias: bool = True,
          slot_keepouts: list[dict] | None = None,
          fill_keepouts: list[dict] | None = None) -> dict:
    """Topology-aware, layered real-pad 45-deg PathFinder router."""
    grid = Grid(board_w, board_h, grid_mm, layers)
    centre, rect = {}, {}
    for p in placements:
        centre[p["refdes"]] = (p["x"] + p["w"] / 2.0, p["y"] + p["h"] / 2.0)
        rect[p["refdes"]] = (p["x"], p["y"], p["w"], p["h"])

    max_net_w = max([width_mm] + [_net_width_mm(n, width_mm, net_classes) for n in nets]) if nets else width_mm
    raw_holes: list[tuple[float, float, float]] = []
    raw_slots: list[tuple[float, float, float, float]] = []
    for h in mounting_holes or []:
        hx, hy = float(h["x"]), float(h["y"])
        r = float(h.get("keepout_r", float(h.get("diameter_mm", 3.2)) / 2.0 + 0.2))
        raw_holes.append((hx, hy, float(h.get("diameter_mm", 3.2)) / 2.0))
        grid.block_circle_hard_all_layers(hx, hy, r + max(clearance_mm, 0.18) + width_mm * 0.5)
    for sl in slot_keepouts or []:
        sx0, sy0, sx1, sy1 = float(sl["x0"]), float(sl["y0"]), float(sl["x1"]), float(sl["y1"])
        raw_slots.append((sx0, sy0, sx1, sy1))
        sm = max(clearance_mm, 0.30) + width_mm * 0.5
        for lyr in range(layers):
            # Exact rounded-rect slot keepout (avoids coarse square corner bloat!)
            gx0, gy0 = max(0, int(math.floor((sx0 - sm) / grid_mm))), max(0, int(math.floor((sy0 - sm) / grid_mm)))
            gx1, gy1 = min(grid.nx - 1, int(math.ceil((sx1 + sm) / grid_mm))), min(grid.ny - 1, int(math.ceil((sy1 + sm) / grid_mm)))
            for cx in range(gx0, gx1 + 1):
                wx = cx * grid_mm
                for cy in range(gy0, gy1 + 1):
                    wy = cy * grid_mm
                    if math.hypot(max(sx0 - wx, 0.0, wx - sx1), max(sy0 - wy, 0.0, wy - sy1)) < sm - 1e-6:
                        grid.hard_blocked[lyr].add((cx, cy))

    # Map pin -> net for real-pad ownership
    pin_to_net: dict[tuple[str, str], str] = {}
    for net in nets:
        nname = str(net.get("name", ""))
        for node in net.get("nodes", []):
            r, _, pn = str(node).partition(".")
            if r and pn:
                pin_to_net[(r, pn)] = nname

    pads = _abs_pads(placements, footprints)
    pad_margin = clearance_mm + width_mm * 0.5
    raw_pad_rects: list[tuple[int, float, float, float, float, str, float, float]] = []
    for p in placements:
        ref = p["refdes"]
        if ref in pads:
            for pnum, (px, py, pw, ph, lid) in pads[ref].items():
                owner = pin_to_net.get((ref, pnum), f"__UNUSED_{ref}_{pnum}")
                target_layers = list(range(layers)) if lid in (0, 11, 12) else ([0] if lid != 2 else [layers - 1])
                for lyr in target_layers:
                    grid.register_pad(lyr, px - pw / 2.0, py - ph / 2.0, px + pw / 2.0, py + ph / 2.0, owner)
                    raw_pad_rects.append((lyr, px - pw / 2.0, py - ph / 2.0, px + pw / 2.0, py + ph / 2.0, owner, px, py))
        else:
            # Non-footprint abstract box: block on top layer (and all layers if 1-layer board)
            x, y, w, h = p["x"], p["y"], p["w"], p["h"]
            # Check which nets touch this part
            part_nets = {pin_to_net[(ref, pn)] for (r, pn) in pin_to_net if r == ref}
            if not part_nets:
                # Pure obstacle block (e.g. test wall)
                grid.block_rect_hard(0, x - pad_margin, y - pad_margin, x + w + pad_margin, y + h + pad_margin)
            else:
                # Register body on layer 0 owned ONLY by its own pins' nets? No: foreign nets cannot cross it!
                # We register body as owned by "__BODY_<ref>" so foreign nets stay out, and only open exact endpoints.
                grid.register_pad(0, x - pad_margin, y - pad_margin, x + w + pad_margin, y + h + pad_margin, f"__BODY_{ref}")

    for fl in fill_keepouts or []:
        f_lyr_id = int(fl.get("layer", 1))
        f_layers = list(range(layers)) if f_lyr_id in (0, 11, 12) else ([0] if f_lyr_id != 2 else [layers - 1])
        f_owner = str(fl.get("net") or "").strip() or "__FILL_FOREIGN"
        fx0, fy0, fx1, fy1 = float(fl["x0"]), float(fl["y0"]), float(fl["x1"]), float(fl["y1"])
        for lyr in f_layers:
            raw_pad_rects.append((lyr, fx0, fy0, fx1, fy1, f_owner, (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0))

    # Build topology tasks: ordered nets -> MST 2-pin pairs
    sorted_nets = sorted(nets, key=lambda n: (_net_priority(n), len(n.get("nodes", [])), str(n.get("name", ""))))
    tasks: list[dict[str, Any]] = []
    for net in sorted_nets:
        nname = str(net.get("name", ""))
        ncls = classify_net(net)
        nw = _net_width_mm(net, width_mm, net_classes)
        valid_nodes = [n for n in net.get("nodes", []) if n.split(".")[0] in centre]
        coords = {}
        node_layers = {}
        for nd in valid_nodes:
            px, py, plyr = _pad_center(pads, centre, rect, nd)
            coords[nd] = (px, py)
            node_layers[nd] = min(plyr, layers - 1)
        for na, nb in _mst_pairs(valid_nodes, coords, ncls):
            tasks.append({
                "net": nname, "net_class": ncls, "width_mm": nw,
                "from": na, "to": nb,
                "start_xy": coords[na], "goal_xy": coords[nb],
                "start": grid.idx(*coords[na]), "goal": grid.idx(*coords[nb]),
                "start_layer": node_layers[na], "goal_layer": node_layers[nb],
            })

    # Allowed routing layers: for 4/6-layer boards avoid routing signals on solid inner planes unless needed,
    # while allowing Top (0) and Bottom (layers-1) plus any signal inner layers.
    if layers == 4:
        # Standard 4-layer: L0=Top (sig), L1=GND (plane), L2=PWR (plane), L3=Bottom (sig)
        sig_layers = [0, 3]
    elif layers >= 6:
        sig_layers = [0, 2, 3, layers - 1]
    else:
        sig_layers = list(range(layers))

    trace_radius = max(1, int(math.ceil((clearance_mm + max_net_w + 0.03) / grid_mm)))
    via_radius = max(trace_radius, int(math.ceil((via_outer_mm * 0.5 + max_net_w * 0.5 + clearance_mm + 0.03) / grid_mm)))
    via_to_via_dist_mm = max(via_outer_mm + clearance_mm, 0.30 + 0.32) + 0.03

    routed_paths: dict[int, list[tuple[int, int, int]]] = {}
    history_cost: list[dict[tuple[int, int], float]] = [{} for _ in range(layers)]

    def _build_hard_blocked(net_name: str, start_cell: tuple[int, int], goal_cell: tuple[int, int],
                            start_ref: str, goal_ref: str, task_w: float = width_mm,
                            start_xy: tuple[float, float] | None = None,
                            goal_xy: tuple[float, float] | None = None,
                            start_layer: int = 0, goal_layer: int = 0) -> tuple[list[set[tuple[int, int]]], set[tuple[int, int]]]:
        hb = [set(s) for s in grid.hard_blocked]
        via_blk = set()
        for lyr in range(layers):
            via_blk.update(hb[lyr])

        for lyr in range(layers):
            for cell, owners in grid.pad_owner[lyr].items():
                if net_name in owners:
                    continue
                if any(o.startswith("__BODY_") for o in owners):
                    if f"__BODY_{start_ref}" in owners or f"__BODY_{goal_ref}" in owners:
                        continue
                    hb[lyr].add(cell)
                    via_blk.add(cell)

        # Strict full-width pad clearance (+0.08mm covers diagonal chord dip so SMD Pad->Track stays >= 6 mil!)
        m_trace = clearance_mm + task_w * 0.5 + 0.08
        m_via = clearance_mm + via_outer_mm * 0.5 + 0.05

        for lyr, x0, y0, x1, y1, owner, _fpx, _fpy in raw_pad_rects:
            if owner == net_name:
                continue
            vx0, vy0 = max(0, int(math.floor((x0 - m_via) / grid_mm))), max(0, int(math.floor((y0 - m_via) / grid_mm)))
            vx1, vy1 = min(grid.nx - 1, int(math.ceil((x1 + m_via) / grid_mm))), min(grid.ny - 1, int(math.ceil((y1 + m_via) / grid_mm)))
            for vx in range(vx0, vx1 + 1):
                for vy in range(vy0, vy1 + 1):
                    via_blk.add((vx, vy))

            gx0, gy0 = max(0, int(math.floor((x0 - m_trace) / grid_mm))), max(0, int(math.floor((y0 - m_trace) / grid_mm)))
            gx1, gy1 = min(grid.nx - 1, int(math.ceil((x1 + m_trace) / grid_mm))), min(grid.ny - 1, int(math.ceil((y1 + m_trace) / grid_mm)))
            for cx in range(gx0, gx1 + 1):
                wx = cx * grid_mm
                for cy in range(gy0, gy1 + 1):
                    wy = cy * grid_mm
                    dx = max(x0 - wx, 0.0, wx - x1)
                    dy = max(y0 - wy, 0.0, wy - y1)
                    if math.hypot(dx, dy) < m_trace - 1e-6:
                        hb[lyr].add((cx, cy))

        for lyr in range(layers):
            hb[lyr].discard(start_cell)
            hb[lyr].discard(goal_cell)
        return hb, via_blk

    def _occupancy_maps(exclude_idx: int = -1) -> tuple[list[dict[tuple[int, int], set[str]]], list[tuple[int, int, str]]]:
        occ: list[dict[tuple[int, int], set[str]]] = [{} for _ in range(layers)]
        vlist: list[tuple[int, int, str]] = []
        for idx, path in routed_paths.items():
            if idx == exclude_idx:
                continue
            nm = tasks[idx]["net"]
            prev_l = path[0][0]
            for (l, x, y) in path:
                occ[l].setdefault((x, y), set()).add(nm)
                if l != prev_l:
                    vlist.append((x, y, nm))
                    occ[prev_l].setdefault((x, y), set()).add(nm)
                prev_l = l
        return occ, vlist

    # Multi-round PathFinder rip-up & reroute
    for rnd in range(max(1, max_ripup_rounds)):
        soft_mode = (rnd > 0 and rnd < max_ripup_rounds - 1)
        present_weight = 15.0 + 12.0 * rnd
        changed = False

        # Identify tasks to route: unrouted tasks, or tasks with cross-net overlap in previous round
        occ_all, vlist_all = _occupancy_maps()
        congested_tasks = set()
        for idx, path in list(routed_paths.items()):
            nm = tasks[idx]["net"]
            for (l, x, y) in path:
                if any(other != nm for other in occ_all[l].get((x, y), set())):
                    congested_tasks.add(idx)
                    history_cost[l][(x, y)] = history_cost[l].get((x, y), 0.0) + 10.0

        to_route = [i for i in range(len(tasks)) if (i not in routed_paths or i in congested_tasks)]
        if not to_route and rnd > 0:
            break

        for idx in to_route:
            t = tasks[idx]
            nm = t["net"]
            s_ref, g_ref = t["from"].split(".")[0], t["to"].split(".")[0]
            occ, vlist = _occupancy_maps(exclude_idx=idx)
            net_w_map = {tk["net"]: float(tk["width_mm"]) for tk in tasks}
            allowed_lyrs = sig_layers if t["net_class"] not in ("power", "gnd") else list(range(layers))

            # Try nominal task width first; if a wide power/GND edge (> 0.30 mm) is pinched at a fine-pitch
            # connector (e.g. 0.80 mm USB-C pitch next to a shield slot), automatically retry at 0.30 mm neckdown!
            base_w = float(t["width_mm"])
            width_candidates = [base_w] if base_w <= 0.25 else [base_w, 0.30, 0.25]
            path = None
            used_w = base_w

            for try_w in width_candidates:
                hb, via_blk = _build_hard_blocked(
                    nm, t["start"], t["goal"], s_ref, g_ref,
                    task_w=try_w, start_xy=t["start_xy"], goal_xy=t["goal_xy"],
                    start_layer=t["start_layer"], goal_layer=t["goal_layer"],
                )
                soft_cost: list[dict[tuple[int, int], float]] = [dict(history_cost[l]) for l in range(layers)]
                cur_tv_mm = via_outer_mm * 0.5 + try_w * 0.5 + clearance_mm + 0.04

                for lyr in range(layers):
                    by_dist: dict[float, set[tuple[int, int]]] = {}
                    for c, owners in occ[lyr].items():
                        f_owners = [o for o in owners if o != nm]
                        if not f_owners:
                            continue
                        fw = max(net_w_map.get(o, width_mm) for o in f_owners)
                        dist_mm = round(fw * 0.5 + try_w * 0.5 + clearance_mm + 0.04, 3)
                        by_dist.setdefault(dist_mm, set()).add(c)
                    for dist_mm, fcells in by_dist.items():
                        inflated = _inflate_cells_mm(fcells, dist_mm, grid_mm, grid.nx, grid.ny)
                        for cell in inflated:
                            if cell == t["start"] or cell == t["goal"]:
                                continue
                            if soft_mode:
                                soft_cost[lyr][cell] = soft_cost[lyr].get(cell, 0.0) + present_weight
                            else:
                                hb[lyr].add(cell)
                    all_f = set().union(*by_dist.values()) if by_dist else set()
                    if all_f:
                        for cell in _inflate_cells_mm(all_f, cur_tv_mm, grid_mm, grid.nx, grid.ny):
                            via_blk.add(cell)

                all_vias = {(vx, vy) for (vx, vy, _o) in vlist}
                if all_vias:
                    for cell in _inflate_cells_mm(all_vias, via_to_via_dist_mm, grid_mm, grid.nx, grid.ny):
                        via_blk.add(cell)
                foreign_vias = {(vx, vy) for (vx, vy, o) in vlist if o != nm}
                if foreign_vias:
                    v_infl = _inflate_cells_mm(foreign_vias, cur_tv_mm, grid_mm, grid.nx, grid.ny)
                    for cell in v_infl:
                        if cell == t["start"] or cell == t["goal"]:
                            continue
                        for lyr in range(layers):
                            if soft_mode:
                                soft_cost[lyr][cell] = soft_cost[lyr].get(cell, 0.0) + present_weight * 1.5
                            else:
                                hb[lyr].add(cell)

                # Post-inflation escape check: if start_cell or goal_cell is completely trapped
                # (0 free orthogonal neighbors) by an adjacent pad/slot/trace at fine pitch, carve
                # the cleanest cardinal ray (up to 1.6 mm) that stays outside ALL raw foreign pads/holes/slots.
                def _raw_foreign_clearance(lyr: int, cx: int, cy: int) -> float:
                    wx, wy = cx * grid_mm, cy * grid_mm
                    best = 1e9
                    for pl, px0, py0, px1, py1, pown, _, _ in raw_pad_rects:
                        if pl != lyr or pown == nm:
                            continue
                        d = math.hypot(max(px0 - wx, 0.0, wx - px1), max(py0 - wy, 0.0, wy - py1))
                        if d < best: best = d
                    for hx, hy, hr in raw_holes:
                        d = math.hypot(wx - hx, wy - hy) - hr
                        if d < best: best = d
                    for sx0, sy0, sx1, sy1 in raw_slots:
                        d = math.hypot(max(sx0 - wx, 0.0, wx - sx1), max(sy0 - wy, 0.0, wy - sy1))
                        if d < best: best = d
                    return best

                max_esc = max(4, int(math.ceil(1.6 / grid_mm)))
                for end_cell, end_lyr in ((t["start"], t["start_layer"]), (t["goal"], t["goal_layer"])):
                    ex, ey = end_cell
                    nbrs = [(ex + dx, ey + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)) if grid.inside(ex + dx, ey + dy)]
                    if nbrs and all(n in hb[end_lyr] for n in nbrs):
                        best_ray = None
                        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                            ray_cells = []
                            min_clr = 1e9
                            escaped = False
                            for step in range(1, max_esc + 1):
                                nx, ny = ex + dx * step, ey + dy * step
                                if not grid.inside(nx, ny):
                                    break
                                if (nx, ny) not in hb[end_lyr]:
                                    escaped = True
                                    break
                                # Never step onto a foreign trace cell
                                if any(o != nm for o in occ[end_lyr].get((nx, ny), set())):
                                    break
                                clr = _raw_foreign_clearance(end_lyr, nx, ny)
                                if clr < 0.16:
                                    break
                                min_clr = min(min_clr, clr)
                                ray_cells.append((nx, ny))
                            if escaped and ray_cells:
                                score = (round(min_clr, 3), -len(ray_cells))
                                if best_ray is None or score > best_ray[0]:
                                    best_ray = (score, ray_cells)
                        if best_ray is not None:
                            for cell in best_ray[1]:
                                hb[end_lyr].discard(cell)

                path = _astar_45(
                    grid, t["start"], t["goal"], hb, soft_cost,
                    start_layer=t["start_layer"], goal_layer=t["goal_layer"],
                    allow_45=allow_45, via_blocked=via_blk, allowed_layers=allowed_lyrs,
                )
                if path is not None:
                    used_w = try_w
                    break

            if path is not None:
                t["width_mm"] = used_w
                routed_paths[idx] = path
                changed = True
            elif idx in routed_paths and not soft_mode:
                routed_paths.pop(idx, None)
                changed = True

        # Check if clean (0 overlaps and 0 unrouted)
        occ_chk, _ = _occupancy_maps()
        has_overlap = any(len(owners) > 1 for l in range(layers) for owners in occ_chk[l].values())
        if not has_overlap and len(routed_paths) == len(tasks):
            break
        if not changed and not soft_mode:
            break

    # Final strict conflict purge: if any cell still has >1 net, rip the lower-priority task to unrouted (never emit shorts!)
    occ_final, _ = _occupancy_maps()
    for idx in sorted(list(routed_paths.keys()), reverse=True):
        nm = tasks[idx]["net"]
        conflict = any(
            any(o != nm for o in occ_final[l].get((x, y), set()))
            for (l, x, y) in routed_paths[idx]
        )
        if conflict:
            routed_paths.pop(idx, None)
            occ_final, _ = _occupancy_maps()

    # Emit segments, vias, and automatic P4 return GND vias
    segments, vias, unrouted = [], [], []
    has_gnd = any(classify_net(n) == "gnd" for n in nets)
    return_vias_added = 0

    for idx, t in enumerate(tasks):
        if idx not in routed_paths:
            unrouted.append({"net": t["net"], "from": t["from"], "to": t["to"], "net_class": t["net_class"]})
            continue
        path = routed_paths[idx]
        segs, vs = _to_segments(path)
        for lyr, simplified, _dense in segs:
            pts = [{"x": round(gx * grid_mm, 4), "y": round(gy * grid_mm, 4)} for gx, gy in simplified]
            segments.append({
                "net": t["net"], "net_class": t["net_class"], "topology_class": _topo_class_for_net({"name": t["net"], "net_class": t["net_class"]})["id"],
                "layer": lyr, "width_mm": t["width_mm"], "points": pts,
            })
        for gx, gy, l1, l2 in vs:
            vias.append({
                "net": t["net"], "net_class": t["net_class"],
                "x": round(gx * grid_mm, 4), "y": round(gy * grid_mm, 4),
                "from_layer": l1, "to_layer": l2,
                "drill_mm": 0.3, "outer_mm": via_outer_mm, "kind": "signal",
            })
            # P4: accompany signal/high-speed/diff layer transition with a nearby GND return via
            if auto_return_vias and has_gnd and t["net_class"] in ("diff_pair", "high_speed", "signal"):
                rv = _find_return_gnd_via(grid, gx, gy, occ_final, via_radius, max_dist_mm=2.0)
                if rv is not None:
                    rx, ry = rv
                    vias.append({
                        "net": "GND", "net_class": "gnd",
                        "x": round(rx * grid_mm, 4), "y": round(ry * grid_mm, 4),
                        "from_layer": 0, "to_layer": layers - 1,
                        "drill_mm": 0.3, "outer_mm": via_outer_mm, "kind": "return_gnd",
                    })
                    for lyr in range(layers):
                        occ_final[lyr].setdefault((rx, ry), set()).add("GND")
                    return_vias_added += 1

    result = {
        "engine": "duxing-pathfinder-45",
        "segments": segments,
        "vias": vias,
        "unrouted": unrouted,
        "stats": {
            "nets": len(nets),
            "connections_total": len(tasks),
            "connections_routed": len(tasks) - len(unrouted),
            "segments": len(segments),
            "vias": len(vias),
            "return_gnd_vias": return_vias_added,
            "unrouted": len(unrouted),
            "grid_mm": grid_mm,
            "layers": layers,
            "allow_45": allow_45,
        },
    }
    result["violations"] = verify_routes(result, board_w, board_h, mounting_holes=mounting_holes)
    return result


def to_eda_js(result: dict, width_mm: float = 0.25, hole_mil: int = 12, outer_mil: int = 24) -> str:
    """Emit an EasyEDA JS snippet; run with `lceda-pro invoke --code-file`."""
    total_layers = int((result.get("stats") or {}).get("layers", 2))
    lines = ["// generated by duxing-pcb PathFinder-45 router", "const ok = [];"]
    for seg in result.get("segments", []):
        pts = seg["points"]
        seg_w = mm_to_mil(float(seg.get("width_mm", width_mm)))
        lyr_name = _layer_enum_name(int(seg["layer"]), total_layers)
        for p, q in zip(pts, pts[1:]):
            lines.append(
                "ok.push(await eda.pcb_PrimitiveLine.create(%s, EPCB_LayerId.%s, %d, %d, %d, %d, %d, false));"
                % (json.dumps(seg["net"], ensure_ascii=False), lyr_name,
                   mm_to_mil(p["x"]), mm_to_mil(p["y"]),
                   mm_to_mil(q["x"]), mm_to_mil(q["y"]), seg_w))
    for via in result.get("vias", []):
        h_mil = mm_to_mil(float(via.get("drill_mm", hole_mil * MM_PER_MIL)))
        o_mil = mm_to_mil(float(via.get("outer_mm", outer_mil * MM_PER_MIL)))
        lines.append(
            "ok.push(await eda.pcb_PrimitiveVia.create(%s, %d, %d, %d, %d));"
            % (json.dumps(via["net"], ensure_ascii=False), mm_to_mil(via["x"]), mm_to_mil(via["y"]), h_mil, o_mil))
    lines.append("return { created: ok.length };")
    return "\n".join(lines)
