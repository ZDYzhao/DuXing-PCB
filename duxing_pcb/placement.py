# -*- coding: utf-8 -*-
"""Deterministic rule-greedy + simulated-annealing placement with hole keepouts & edge pinning."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import random

from . import rules as _rules
from .spec import parse_connector_faces

GROUP_ORDER = ["connector", "power", "mcu", "analog", "digital", "other"]
DEFAULT_SIZE = 3.0


@dataclass
class Part:
    refdes: str
    w: float = DEFAULT_SIZE
    h: float = DEFAULT_SIZE
    group: str = "other"
    x: float = 0.0
    y: float = 0.0
    reason: str = ""
    edge: str = ""

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


@dataclass
class Board:
    w: float
    h: float
    margin: float = 1.0


def parse_netlist(data: dict) -> tuple[Board, list, list]:
    b = data.get("board") or {}
    board = Board(float(b.get("w", 50)), float(b.get("h", 50)), float(b.get("margin", 1.0)))
    parts = [Part(c["refdes"], float(c.get("w", DEFAULT_SIZE)), float(c.get("h", DEFAULT_SIZE)),
                  c.get("group", "other"), edge=str(c.get("edge", "")).lower())
             for c in data.get("components", [])]
    return board, parts, data.get("nets", [])


def default_mounting_holes(board: Board, hole_groups: list[dict] | None,
                           keepout_margin: float = 0.8) -> list[dict]:
    if not hole_groups:
        return []
    holes = []
    for g in hole_groups:
        cnt = int(g.get("count", 0))
        dia = float(g.get("diameter_mm", 3.2))
        r = dia / 2.0
        inset = max(board.margin + r + 0.5, dia)
        corners = [
            (inset, inset),
            (board.w - inset, inset),
            (inset, board.h - inset),
            (board.w - inset, board.h - inset),
        ]
        for i in range(min(cnt, len(corners))):
            cx, cy = corners[i]
            holes.append({"x": round(cx, 3), "y": round(cy, 3),
                          "diameter_mm": dia, "keepout_r": round(r + keepout_margin, 3)})
    return holes


def _overlaps(a: Part, b: Part, clearance: float) -> bool:
    return not (a.x + a.w + clearance <= b.x or b.x + b.w + clearance <= a.x or
                a.y + a.h + clearance <= b.y or b.y + b.h + clearance <= a.y)


def _overlaps_hole(p: Part, hole: dict) -> bool:
    cx, cy, r = hole["x"], hole["y"], hole["keepout_r"]
    nx = max(p.x, min(cx, p.x + p.w))
    ny = max(p.y, min(cy, p.y + p.h))
    dx, dy = cx - nx, cy - ny
    return (dx * dx + dy * dy) < (r * r - 1e-9)


def _inside(p: Part, board: Board) -> bool:
    m = board.margin
    return p.x >= m - 1e-9 and p.y >= m - 1e-9 and p.x + p.w <= board.w - m + 1e-9 and p.y + p.h <= board.h - m + 1e-9


def _edge_ok(p: Part, board: Board, edge: str, tol: float = 1.5) -> bool:
    if not edge:
        return True
    m = board.margin
    if edge == "left":
        return p.x <= m + tol
    if edge == "right":
        return (p.x + p.w) >= (board.w - m - tol)
    if edge == "top":
        return p.y <= m + tol
    if edge == "bottom":
        return (p.y + p.h) >= (board.h - m - tol)
    return True


def _net_of(nets: list, refdes: str) -> list:
    return [n for n in nets if any(node.split(".")[0] == refdes for node in n.get("nodes", []))]


def _pin_xy(part: Part, node: str, footprints: dict) -> tuple:
    ref, _, pad_no = node.partition(".")
    fp = (footprints or {}).get(ref)
    if fp is not None and pad_no:
        pad = fp.pad_by_number(pad_no)
        if pad is not None:
            return (part.x + (pad.x - fp.bbox_min_x), part.y + (pad.y - fp.bbox_min_y))
    return (part.cx, part.cy)


def _hpwl(part: Part, placed: list, nets: list, footprints: dict = None) -> float:
    total = 0.0
    by_ref = {p.refdes: p for p in placed}
    for net in _net_of(nets, part.refdes):
        pts = []
        for node in net.get("nodes", []):
            ref = node.split(".")[0]
            if ref == part.refdes:
                pts.append(_pin_xy(part, node, footprints))
            elif ref in by_ref:
                pts.append(_pin_xy(by_ref[ref], node, footprints))
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total




def _topology_penalty(part: Part, placed: list, nets: list) -> float:
    """Compute P5 (decoupling proximity), T3 (thermal >= 5 mm) and P10 (power vs analog) penalty."""
    pen = 0.0
    cx, cy = part.x + part.w / 2.0, part.y + part.h / 2.0
    is_cap = part.refdes.upper().startswith("C")
    is_hot = part.group in ("power", "driver")
    is_sens = part.group == "analog" or part.refdes.upper().startswith(("Y", "X"))
    for q in placed:
        if q.refdes == part.refdes:
            continue
        qx, qy = q.x + q.w / 2.0, q.y + q.h / 2.0
        dist = math.hypot(cx - qx, cy - qy)
        if is_cap and q.refdes.upper().startswith("U"):
            shared_pwr = any(
                any(n.split(".")[0] == part.refdes for n in net.get("nodes", []))
                and any(n.split(".")[0] == q.refdes for n in net.get("nodes", []))
                and _rules.classify_net(net.get("name", ""), net.get("net_class")).get("loop_domain") in ("power", "power_noisy", "analog_quiet")
                for net in nets
            )
            if shared_pwr and dist > 2.5:
                pen += (dist - 2.5) * 2.0
        q_hot = q.group in ("power", "driver")
        q_sens = q.group == "analog" or q.refdes.upper().startswith(("Y", "X"))
        if ((is_sens and q_hot) or (is_hot and q_sens)) and dist < 5.0:
            pen += (5.0 - dist) * 4.0
    return pen


def _total_hpwl(placed: list, nets: list, footprints: dict = None) -> float:
    by_ref = {p.refdes: p for p in placed}
    total = 0.0
    for net in nets:
        pts = [_pin_xy(by_ref[n.split(".")[0]], n, footprints) for n in net.get("nodes", []) if n.split(".")[0] in by_ref]
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total


def _anneal(board: Board, placed: list, nets: list, clearance: float,
            seed: int, iters: int, footprints: dict = None,
            holes: list[dict] | None = None) -> None:
    rng = random.Random(seed)
    if not placed:
        return
    holes = holes or []
    cur = _total_hpwl(placed, nets, footprints)
    best = cur
    best_pos = [(p.x, p.y) for p in placed]
    t = max(cur * 0.2, 1.0)
    alpha = 0.995
    for _ in range(iters):
        p = rng.choice(placed)
        ox, oy = p.x, p.y
        if p.edge == "left":
            nx, ny = board.margin, round(rng.uniform(board.margin, max(board.margin, board.h - board.margin - p.h)), 2)
        elif p.edge == "right":
            nx, ny = round(board.w - board.margin - p.w, 2), round(rng.uniform(board.margin, max(board.margin, board.h - board.margin - p.h)), 2)
        elif p.edge == "top":
            nx, ny = round(rng.uniform(board.margin, max(board.margin, board.w - board.margin - p.w)), 2), board.margin
        elif p.edge == "bottom":
            nx, ny = round(rng.uniform(board.margin, max(board.margin, board.w - board.margin - p.w)), 2), round(board.h - board.margin - p.h, 2)
        else:
            nx = round(rng.uniform(board.margin, max(board.margin, board.w - board.margin - p.w)), 2)
            ny = round(rng.uniform(board.margin, max(board.margin, board.h - board.margin - p.h)), 2)
        p.x, p.y = nx, ny
        if (any(q is not p and _overlaps(p, q, clearance) for q in placed)
                or any(_overlaps_hole(p, h) for h in holes) or not _inside(p, board)):
            p.x, p.y = ox, oy
            t *= alpha
            continue
        cand = _total_hpwl(placed, nets, footprints)
        delta = cand - cur
        if delta <= 0 or rng.random() < math.exp(-delta / max(t, 1e-6)):
            cur = cand
            if cur < best:
                best = cur
                best_pos = [(q.x, q.y) for q in placed]
        else:
            p.x, p.y = ox, oy
        t *= alpha
    for q, (bx, by) in zip(placed, best_pos):
        q.x, q.y = bx, by


def place(board: Board, parts: list, nets: list, clearance: float = 0.3,
          step: float = 1.0, solver: str = "greedy", seed: int = 0,
          iters: int = 2000, footprints: dict = None,
          brief: dict | None = None) -> dict:
    if solver not in ("greedy", "anneal"):
        raise ValueError("solver must be greedy or anneal, got %r" % solver)
    conn_faces = parse_connector_faces((brief or {}).get("connector_faces"))
    default_conn_edge = next(iter(conn_faces.values()), "") if conn_faces else ""
    holes = default_mounting_holes(board, (brief or {}).get("mounting_holes")) if brief else []

    work_parts = []
    for p in parts:
        cp = replace(p)
        fp = (footprints or {}).get(cp.refdes)
        if fp is not None:
            cp.w, cp.h = fp.courtyard_w, fp.courtyard_h
        if not cp.edge and cp.group == "connector" and default_conn_edge:
            cp.edge = default_conn_edge
        work_parts.append(cp)

    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    queue = sorted(work_parts, key=lambda p: (order.get(p.group, 99), -p.w * p.h, p.refdes))
    placed: list[Part] = []
    violations: list[dict] = []

    for part in queue:
        best = None
        if part.edge == "left":
            xs = [board.margin]
        elif part.edge == "right":
            xs = [round(board.w - board.margin - part.w, 4)]
        else:
            xs, xv = [], board.margin
            while xv + part.w <= board.w - board.margin + 1e-9:
                xs.append(xv)
                xv += step
        if part.edge == "top":
            ys = [board.margin]
        elif part.edge == "bottom":
            ys = [round(board.h - board.margin - part.h, 4)]
        else:
            ys, yv = [], board.margin
            while yv + part.h <= board.h - board.margin + 1e-9:
                ys.append(yv)
                yv += step

        for y in ys:
            for x in xs:
                cand = Part(part.refdes, part.w, part.h, part.group, x, y, edge=part.edge)
                if not _inside(cand, board):
                    continue
                if any(_overlaps(cand, q, clearance) for q in placed):
                    continue
                if any(_overlaps_hole(cand, h) for h in holes):
                    continue
                score = _hpwl(cand, placed, nets, footprints)
                if best is None or score < best[0] - 1e-9:
                    best = (score, x, y)
        if best is None:
            violations.append({"refdes": part.refdes, "kind": "no_free_space",
                               "detail": "no position satisfies outline + clearance + hole keepouts"})
            continue
        score, x, y = best
        part.x, part.y = x, y
        part.reason = "group=%s, hpwl=%.2f%s" % (part.group, score, (", edge=" + part.edge) if part.edge else "")
        placed.append(part)

    if solver == "anneal":
        _anneal(board, placed, nets, clearance, seed, iters, footprints, holes=holes)
        for p in placed:
            p.reason = "group=%s, annealed(seed=%d)%s" % (p.group, seed, (", edge=" + p.edge) if p.edge else "")

    for p in placed:
        if not _inside(p, board):
            violations.append({"refdes": p.refdes, "kind": "outside_board", "detail": "check margin"})
        if p.edge and not _edge_ok(p, board, p.edge):
            violations.append({"refdes": p.refdes, "kind": "edge_violation", "detail": f"expected {p.edge} edge"})
        for h in holes:
            if _overlaps_hole(p, h):
                violations.append({"refdes": p.refdes, "kind": "mounting_hole_collision",
                                   "detail": f"overlaps mounting hole at ({h['x']},{h['y']})"})

    used_area = sum(p.w * p.h for p in placed)
    board_area = max(board.w * board.h, 1e-9)
    return {
        "board": {"w": board.w, "h": board.h, "margin": board.margin},
        "mounting_holes": holes,
        "placements": [{"refdes": p.refdes, "x": round(p.x, 2), "y": round(p.y, 2),
                        "w": p.w, "h": p.h, "group": p.group, "edge": p.edge, "reason": p.reason} for p in placed],
        "stats": {"requested": len(parts), "placed": len(placed), "solver": solver,
                  "total_hpwl": round(_total_hpwl(placed, nets, footprints), 2),
                  "coverage_ratio": round(used_area / board_area, 3)},
        "violations": violations,
    }
