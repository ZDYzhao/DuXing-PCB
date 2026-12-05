# -*- coding: utf-8 -*-
"""Deterministic rule-greedy placement.

No model, no solver: components are ordered by design intent, connectors are
pinned to edges, then each part goes to the free position that minimises the
half-perimeter wire length to already placed neighbours. Every decision is
recorded with a reason so the result can be reviewed and reproduced.
"""
from __future__ import annotations

from dataclasses import dataclass, field

GROUP_ORDER = ["connector", "power", "mcu", "analog", "digital", "other"]
DEFAULT_SIZE = 3.0  # mm, used when a part has no size in the netlist


@dataclass
class Part:
    refdes: str
    w: float = DEFAULT_SIZE
    h: float = DEFAULT_SIZE
    group: str = "other"
    x: float = 0.0
    y: float = 0.0
    reason: str = ""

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
                  c.get("group", "other")) for c in data.get("components", [])]
    nets = data.get("nets", [])
    return board, parts, nets


def _overlaps(a: Part, b: Part, clearance: float) -> bool:
    return not (a.x + a.w + clearance <= b.x or b.x + b.w + clearance <= a.x or
                a.y + a.h + clearance <= b.y or b.y + b.h + clearance <= a.y)


def _inside(p: Part, board: Board) -> bool:
    m = board.margin
    return p.x >= m and p.y >= m and p.x + p.w <= board.w - m and p.y + p.h <= board.h - m


def _net_of(nets: list, refdes: str) -> list:
    out = []
    for n in nets:
        nodes = n.get("nodes", [])
        if any(node.split(".")[0] == refdes for node in nodes):
            out.append(n)
    return out


def _pin_xy(part: Part, node: str, footprints: dict) -> tuple:
    """Absolute pad position when the footprint is known, else the body centre."""
    ref, _, pad_no = node.partition(".")
    fp = (footprints or {}).get(ref)
    if fp is not None and pad_no:
        pad = fp.pad_by_number(pad_no)
        if pad is not None:
            # part.x/y is the bbox top-left, pads are relative to the library origin
            return (part.x + (pad.x - fp.bbox_min_x), part.y + (pad.y - fp.bbox_min_y))
    return (part.cx, part.cy)


def _hpwl(part: Part, placed: list, nets: list, footprints: dict = None) -> float:
    """Sum of net bounding-box half perimeters once this part is included."""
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
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total


def _total_hpwl(placed: list, nets: list, footprints: dict = None) -> float:
    """Global HPWL: every net counted once, using current positions."""
    by_ref = {p.refdes: p for p in placed}
    total = 0.0
    for net in nets:
        pts = []
        for node in net.get("nodes", []):
            ref = node.split(".")[0]
            if ref in by_ref:
                pts.append(_pin_xy(by_ref[ref], node, footprints))
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total


def _anneal(board: Board, placed: list, nets: list, clearance: float,
            seed: int, iters: int, footprints: dict = None) -> None:
    """Improve a legal placement by simulated annealing. Deterministic per seed."""
    import math
    import random

    rng = random.Random(seed)
    if not placed:
        return
    cur = _total_hpwl(placed, nets, footprints)
    best = cur
    best_pos = [(p.x, p.y) for p in placed]
    t = max(cur * 0.2, 1.0)
    alpha = 0.995
    for _ in range(iters):
        p = rng.choice(placed)
        ox, oy = p.x, p.y
        nx = round(rng.uniform(board.margin, board.w - board.margin - p.w), 2)
        ny = round(rng.uniform(board.margin, board.h - board.margin - p.h), 2)
        p.x, p.y = nx, ny
        if any(q is not p and _overlaps(p, q, clearance) for q in placed) or not _inside(p, board):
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
    # return the best state seen, not wherever the walk ended
    for q, (bx, by) in zip(placed, best_pos):
        q.x, q.y = bx, by


def place(board: Board, parts: list, nets: list, clearance: float = 0.3,
          step: float = 1.0, solver: str = "greedy", seed: int = 0,
          iters: int = 2000, footprints: dict = None) -> dict:
    """Place every part.

    solver="greedy"  - deterministic rule order + HPWL best-position (fast, explainable)
    solver="anneal"  - start from greedy, then simulated annealing (better HPWL, slower)
    """
    if solver not in ("greedy", "anneal"):
        raise ValueError("solver must be greedy or anneal, got %r" % solver)
    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    queue = sorted(parts, key=lambda p: (order.get(p.group, 99), -p.w * p.h, p.refdes))
    placed: list = []
    violations: list = []

    for part in queue:
        fp = (footprints or {}).get(part.refdes)
        if fp is not None:
            part.w, part.h = fp.courtyard_w, fp.courtyard_h
        best = None
        y = board.margin
        while y + part.h <= board.h - board.margin + 1e-9:
            x = board.margin
            while x + part.w <= board.w - board.margin + 1e-9:
                cand = Part(part.refdes, part.w, part.h, part.group, x, y)
                if not any(_overlaps(cand, q, clearance) for q in placed):
                    score = _hpwl(cand, placed, nets, footprints)
                    if best is None or score < best[0] - 1e-9:
                        best = (score, x, y)
                x += step
            y += step
        if best is None:
            violations.append({"refdes": part.refdes, "kind": "no_free_space",
                               "detail": "no position satisfies outline + clearance; enlarge board or shrink parts"})
            continue
        score, x, y = best
        part.x, part.y = x, y
        part.reason = "group=%s, hpwl=%.2f" % (part.group, score)
        placed.append(part)

    if solver == "anneal":
        _anneal(board, placed, nets, clearance, seed, iters, footprints)
        for p in placed:
            p.reason = "group=%s, annealed(seed=%d)" % (p.group, seed)

    for p in placed:
        if not _inside(p, board):
            violations.append({"refdes": p.refdes, "kind": "outside_board", "detail": "check margin"})

    return {
        "board": {"w": board.w, "h": board.h, "margin": board.margin},
        "placements": [{"refdes": p.refdes, "x": round(p.x, 2), "y": round(p.y, 2),
                        "w": p.w, "h": p.h, "group": p.group, "reason": p.reason} for p in placed],
        "stats": {"requested": len(parts), "placed": len(placed), "solver": solver,
                  "total_hpwl": round(_total_hpwl(placed, nets, footprints), 2)},
        "violations": violations,
    }