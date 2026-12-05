# -*- coding: utf-8 -*-
"""Deterministic maze router whose output maps 1:1 onto EasyEDA primitives.

EasyEDA facts this file depends on (verified via `lceda-pro doc api`):
  * pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, width, locked)
  * pcb_PrimitiveVia.create(net, x, y, holeDiameter, diameter, ...)
  * coordinates are in **mil**, layers are EPCB_LayerId enum values

Routing model: uniform grid, two layers, 8-way moves disabled (orthogonal only,
because EasyEDA traces are polylines), via cost in grid steps. Deterministic.
"""
from __future__ import annotations

import heapq

MM_PER_MIL = 0.0254
VIA_COST = 6.0  # grid steps equivalent


def mm_to_mil(v: float) -> int:
    return int(round(v / MM_PER_MIL))


class Grid:
    def __init__(self, w_mm: float, h_mm: float, grid_mm: float, layers: int):
        self.grid = grid_mm
        self.nx = int(w_mm // grid_mm) + 1
        self.ny = int(h_mm // grid_mm) + 1
        self.layers = layers
        self.blocked = [set() for _ in range(layers)]

    def idx(self, x: float, y: float) -> tuple:
        return (int(round(x / self.grid)), int(round(y / self.grid)))

    def inside(self, gx: int, gy: int) -> bool:
        return 0 <= gx < self.nx and 0 <= gy < self.ny

    def block_rect(self, layer: int, x0: float, y0: float, x1: float, y1: float) -> None:
        gx0, gy0 = self.idx(x0, y0)
        gx1, gy1 = self.idx(x1, y1)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                self.blocked[layer].add((gx, gy))


def _blocked_for(grid: Grid, used: dict, net: str, radius: int) -> list:
    """Cells blocked for this net: parts + every other net's cells widened by radius."""
    blocked = [set(g) for g in grid.blocked]
    for layer in range(grid.layers):
        for (gx, gy), owner in used[layer].items():
            if owner == net:
                continue
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    blocked[layer].add((gx + dx, gy + dy))
    return blocked


def _astar(grid: Grid, start, goal, blocked: list):
    """A* over (layer, gx, gy). Returns list of (layer, gx, gy) or None."""
    sx, sy = start
    gx_, gy_ = goal
    frontier = [(0.0, (0, sx, sy))]
    came = {}
    cost = {(0, sx, sy): 0.0}

    def h(layer, x, y):
        return abs(x - gx_) + abs(y - gy_)

    while frontier:
        _, cur = heapq.heappop(frontier)
        layer, x, y = cur
        if (x, y) == (gx_, gy_):
            path = [cur]
            while path[-1] in came:
                path.append(came[path[-1]])
            return list(reversed(path))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if not grid.inside(nx, ny):
                continue
            if (nx, ny) in blocked[layer]:
                continue
            nxt = (layer, nx, ny)
            nc = cost[cur] + 1.0
            if nc < cost.get(nxt, 1e18):
                cost[nxt] = nc
                came[nxt] = cur
                heapq.heappush(frontier, (nc + h(layer, nx, ny), nxt))
        # layer switch via
        for other in range(grid.layers):
            if other == layer:
                continue
            if (x, y) in blocked[other]:
                continue
            nxt = (other, x, y)
            nc = cost[cur] + VIA_COST
            if nc < cost.get(nxt, 1e18):
                cost[nxt] = nc
                came[nxt] = cur
                heapq.heappush(frontier, (nc + h(other, x, y), nxt))
    return None


def _to_segments(path, grid_mm):
    """Collapse the path into straight segments; split at layer changes."""
    segs, vias = [], []
    run = [(path[0][1], path[0][2])]
    layer = path[0][0]
    for (l, x, y) in path[1:]:
        if l != layer:
            if len(run) > 1:
                segs.append((layer, run))
            vias.append((x, y, layer, l))
            layer, run = l, [(x, y)]
        else:
            run.append((x, y))
    if len(run) > 1:
        segs.append((layer, run))
    return segs, vias


def _pad_center(pads: dict, centre: dict, node: str) -> tuple:
    """Absolute pin position: the pad when known, otherwise the part centre."""
    ref, _, pad_no = node.partition(".")
    if ref in pads and pad_no in pads[ref]:
        px, py, _pw, _ph = pads[ref][pad_no]
        return (px, py)
    return centre.get(ref, (0.0, 0.0))


def _abs_pads(placements: list, footprints: dict) -> dict:
    """refdes -> {pad_number: (x, y, w, h)} in board coordinates."""
    out = {}
    for p in placements:
        fp = (footprints or {}).get(p["refdes"])
        if fp is None:
            continue
        cx = p["x"] + p["w"] / 2
        cy = p["y"] + p["h"] / 2
        out[p["refdes"]] = {pad["number"]: (pad["x"], pad["y"], pad["w"], pad["h"])
                            for pad in fp.absolute_pads(cx, cy)}
    return out


def route(board_w: float, board_h: float, placements: list, nets: list,
          width_mm: float = 0.25, clearance_mm: float = 0.3,
          grid_mm: float = 1.0, layers: int = 2, footprints: dict = None) -> dict:
    """Route every net pad-to-pad when footprints are known, else centre-to-centre."""
    grid = Grid(board_w, board_h, grid_mm, layers)
    centre = {}
    rect = {}
    for p in placements:
        cx = p["x"] + p["w"] / 2
        cy = p["y"] + p["h"] / 2
        centre[p["refdes"]] = (cx, cy)
        rect[p["refdes"]] = (p["x"], p["y"], p["w"], p["h"])
        pad = clearance_mm + width_mm / 2
        for layer in range(layers):
            grid.block_rect(layer, p["x"] - pad, p["y"] - pad,
                            p["x"] + p["w"] + pad, p["y"] + p["h"] + pad)

    pads = _abs_pads(placements, footprints)
    used = {i: {} for i in range(layers)}
    radius = max(1, int((clearance_mm + width_mm) // grid_mm) + 1)
    segments, vias, unrouted = [], [], []
    for net in nets:
        raw = [n for n in net.get("nodes", []) if n.split(".")[0] in centre]
        for na, nb in zip(raw, raw[1:]):
            a, b = na.split(".")[0], nb.split(".")[0]
            pin_a = _pad_center(pads, centre, na)
            pin_b = _pad_center(pads, centre, nb)
            start = grid.idx(*pin_a)
            goal = grid.idx(*pin_b)
            # open the two pads and the strip from pad to part body so the trace can
            # escape; everything else (courtyards, other nets) stays blocked
            for ref in (a, b):
                x, y, w, h = rect[ref]
                pad = clearance_mm + width_mm / 2
                for layer in range(layers):
                    for gx in range(int((x - pad) // grid_mm), int((x + w + pad) // grid_mm) + 2):
                        for gy in range(int((y - pad) // grid_mm), int((y + h + pad) // grid_mm) + 2):
                            grid.blocked[layer].discard((gx, gy))
            blocked = _blocked_for(grid, used, net.get("name"), radius)
            for layer in range(layers):
                blocked[layer].discard(start)
                blocked[layer].discard(goal)
            path = _astar(grid, start, goal, blocked)
            if path is None:
                unrouted.append({"net": net.get("name"), "from": a, "to": b})
                continue
            segs, vs = _to_segments(path, grid_mm)
            for layer, run in segs:
                pts = [{"x": gx * grid_mm, "y": gy * grid_mm} for gx, gy in run]
                segments.append({"net": net.get("name"), "layer": layer, "points": pts})
                for gx, gy in run:
                    used[layer][(gx, gy)] = net.get("name")
            for gx, gy, l1, l2 in vs:
                vias.append({"net": net.get("name"), "x": gx * grid_mm, "y": gy * grid_mm,
                             "from_layer": l1, "to_layer": l2})
                used[l1][(gx, gy)] = net.get("name")
                used[l2][(gx, gy)] = net.get("name")

    return {"segments": segments, "vias": vias, "unrouted": unrouted,
            "stats": {"nets": len(nets), "segments": len(segments), "vias": len(vias),
                      "unrouted": len(unrouted), "grid_mm": grid_mm, "layers": layers}}


def to_eda_js(result: dict, width_mm: float = 0.25, hole_mil: int = 12,
              outer_mil: int = 24) -> str:
    """Emit an EasyEDA JS snippet; run it with `lceda-pro invoke --code-file`."""
    LAYER = {0: "TOP", 1: "BOTTOM"}
    lines = ["// generated by duxing-pcb router", "const ok = [];"]
    width_mil = mm_to_mil(width_mm)
    for seg in result["segments"]:
        pts = seg["points"]
        for p, q in zip(pts, pts[1:]):
            lines.append(
                "ok.push(await eda.pcb_PrimitiveLine.create(%r, EPCB_LayerId.%s, %d, %d, %d, %d, %d, false));"
                % (seg["net"], LAYER.get(seg["layer"], "TOP"),
                   mm_to_mil(p["x"]), mm_to_mil(p["y"]),
                   mm_to_mil(q["x"]), mm_to_mil(q["y"]), width_mil))
    for via in result["vias"]:
        lines.append(
            "ok.push(await eda.pcb_PrimitiveVia.create(%r, %d, %d, %d, %d));"
            % (via["net"], mm_to_mil(via["x"]), mm_to_mil(via["y"]), hole_mil, outer_mil))
    lines.append("return { created: ok.length };")
    return "\n".join(lines)