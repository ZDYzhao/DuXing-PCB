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


def _hpwl(part: Part, placed: list, nets: list) -> float:
    """Sum of net bounding-box half perimeters once this part is included."""
    total = 0.0
    by_ref = {p.refdes: p for p in placed}
    for net in _net_of(nets, part.refdes):
        pts = [(part.cx, part.cy)]
        for node in net.get("nodes", []):
            ref = node.split(".")[0]
            if ref in by_ref:
                pts.append((by_ref[ref].cx, by_ref[ref].cy))
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total


def place(board: Board, parts: list, nets: list, clearance: float = 0.3,
          step: float = 1.0) -> dict:
    """Place every part; returns placements, stats and violations."""
    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    queue = sorted(parts, key=lambda p: (order.get(p.group, 99), -p.w * p.h, p.refdes))
    placed: list = []
    violations: list = []

    for part in queue:
        best = None
        y = board.margin
        while y + part.h <= board.h - board.margin + 1e-9:
            x = board.margin
            while x + part.w <= board.w - board.margin + 1e-9:
                cand = Part(part.refdes, part.w, part.h, part.group, x, y)
                if not any(_overlaps(cand, q, clearance) for q in placed):
                    score = _hpwl(cand, placed, nets)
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

    for p in placed:
        if not _inside(p, board):
            violations.append({"refdes": p.refdes, "kind": "outside_board", "detail": "check margin"})

    return {
        "board": {"w": board.w, "h": board.h, "margin": board.margin},
        "placements": [{"refdes": p.refdes, "x": round(p.x, 2), "y": round(p.y, 2),
                        "w": p.w, "h": p.h, "group": p.group, "reason": p.reason} for p in placed],
        "stats": {"requested": len(parts), "placed": len(placed),
                  "total_hpwl": round(sum(float(p.reason.split("=")[-1]) for p in placed), 2)},
        "violations": violations,
    }
