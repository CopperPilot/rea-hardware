"""Breakout planning for whole BGA fields (v183).

Tau-zero, 7 Dec 2026: after the stackup and power-plane fixes every net that still failed, DDR and SoC GPIO alike,
was "fenced" by a net routed before it. U1 has signals on 7 ball rings at 0.65 mm pitch; one track fits per channel
(a 0.09 mm track between two dog-bone vias has 5 um to spare), so its breakout alone needs all four signal layers, the
same layers the DDR uses between the packages. Routed one net at a time, the first nets take the channels and wall
the others in; no net order, layer plan or rip-up order closed it (bench, 7 Dec).

This module assigns every via-escaped signal ball of each area array an exit at once. A candidate exit is the ball's
dog-bone stub on one layer, then straight along its ball row or column to just past the field edge (the channels the
fan-out leaves open), checked with exact geometry against the copper already on the board. On an inner layer a track
along a row passes through the (empty) ball positions of that row, and each position holds one track, so the plan is
an integer program: choose at most one exit per ball, at most one exit through each ball position of each layer,
maximising the balls that get out (high-speed first, then short exits toward the net's other end). scipy's HiGHS
solves tau-zero's two packages in about a second.

The escapes are written as tracks; hs-route then routes from escape end to escape end (a dangling end of a net's own
track is one of its terminals), and the completion router joins the rest.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import hispeed
from . import routing as rt
from .escape_route import ESC_MARGIN, Escape, TOL, _clear, _obstacles

PLANE_NET = re.compile(r"(^|/)(GND|VSS|AGND|DGND)$|(^|/)\+|(^|/)(VDD|VCC)", re.I)
W_HS, W_REST = 10.0, 6.0  # value of getting one ball out (a high-speed ball first)


@dataclass
class BreakoutReport:
    escapes: list[Escape] = field(default_factory=list)
    wanted: int = 0
    stuck: list[tuple[str, str, str]] = field(default_factory=list)  # (ref.ball, net, why)
    capacity: dict = field(default_factory=dict)  # ref -> layer -> {"used": n, "positions": n}
    seconds: float = 0.0

    def summary(self) -> str:
        lines = [f"breakout: {len(self.escapes)} of {self.wanted} via-escaped signal balls get an exit"
                 f" ({self.seconds:.1f} s)"]
        for ref, per in self.capacity.items():
            cells = ", ".join(f"{L} {v['used']} exits" for L, v in per.items())
            lines.append(f"  {ref}: {cells}")
        for b, n, why in self.stuck[:20]:
            lines.append(f"  no exit: {b} {hispeed.bare(n)}: {why}")
        if len(self.stuck) > 20:
            lines.append(f"  ... {len(self.stuck) - 20} more")
        return "\n".join(lines)


def plan_breakout(bd: rt.Board, groups: list, plan: dict | None, refs: list[str] | None = None,
                  rest: bool = True, skip_nets: set[str] | None = None) -> BreakoutReport:
    """Exits for the via-escaped signal balls of the area arrays ``refs`` (all by default). High-speed balls may use
    their group's planned layers (not the package's own outer layer); other signal balls (``rest``) any signal
    layer but the package's own outer layer and the planes."""
    import time

    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import lil_matrix
    from shapely.strtree import STRtree

    t0 = time.time()
    rep = BreakoutReport()
    arrs = [a for a in rt.arrays(bd) if not refs or a.ref in refs]
    if not arrs:
        return rep
    R = bd.rules
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    w = float(R.get("min_track_width", 0.1))
    planes = set(rt.plane_layers(bd))
    signal_layers = [L for L in bd.copper if L not in planes]
    nets_all = sorted(bd.nets())
    hs_layers: dict[str, list[str]] = {}
    by = {g.name: g for g in groups}
    for o in (plan or {}).get("order") or []:
        g = by.get(o.get("group"))
        if g is None:
            continue
        for n in hispeed.match(nets_all, g.nets):
            hs_layers[n] = [L for L in (o.get("layers") or []) if L in signal_layers]
    pad_count: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            pad_count[p.net] = pad_count.get(p.net, 0) + 1
    vias_by_net: dict[str, list] = {}
    for v in bd.vias:
        vias_by_net.setdefault(v.net, []).append(v)

    # every candidate: (ball key, weight, layer, path, positions it occupies)
    cands: list[tuple] = []
    balls: list[tuple] = []  # (ref, pad, net, via, hs)
    obs_by = {L: _obstacles(bd, L) for L in signal_layers}
    trees = {L: STRtree([g for g, *_ in o]) for L, o in obs_by.items()}
    for a in arrs:
        side = bd.copper[0] if any(p.on(bd.copper[0]) for p in a.pads) else bd.copper[-1]
        px, py = rt.axis_pitches(a)
        xs = sorted({round(p.x, 3) for p in a.pads})
        ys = sorted({round(p.y, 3) for p in a.pads})
        x_lo, y_lo = xs[0], ys[0]
        x0, y0, x1, y1 = a.bbox
        rep.capacity[a.ref] = {}
        for b in a.pads:
            n = b.net
            if not n or (skip_nets and n in skip_nets) or PLANE_NET.search(n) or pad_count.get(n, 0) < 2:
                continue
            hs = n in hs_layers
            if not hs and not rest:
                continue
            v = min((v for v in vias_by_net.get(n, []) if math.dist((v.x, v.y), (b.x, b.y)) < 0.8),
                    key=lambda v: math.dist((v.x, v.y), (b.x, b.y)), default=None)
            if v is None:
                continue  # escapes on the package's own outer layer: the router's job
            layers = [L for L in (hs_layers[n] if hs else signal_layers) if L != side]
            if not layers:
                continue
            bi = len(balls)
            balls.append((a.ref, b, n, v, hs))
            far = [(p.x, p.y) for p in bd.pads if p.net == n and p.ref != a.ref]
            tx, ty = ((sum(x for x, _ in far) / len(far) - b.x, sum(y for _, y in far) / len(far) - b.y)
                      if far else (0.0, 0.0))
            tn = math.hypot(tx, ty) or 1.0
            i0, j0 = round((b.x - x_lo) / px), round((b.y - y_lo) / py)
            for L in layers:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    e = (x1 + ESC_MARGIN if dx > 0 else x0 - ESC_MARGIN if dx < 0 else b.x,
                         y1 + ESC_MARGIN if dy > 0 else y0 - ESC_MARGIN if dy < 0 else b.y)
                    path = [(v.x, v.y), (b.x, b.y), e]
                    if not _clear(path, n, w, obs_by[L], trees[L], clr, hole_clr):
                        continue
                    cells, i, j = [], i0, j0
                    while True:
                        cells.append((a.ref, L, i, j))
                        i, j = i + dx, j + dy
                        cx, cy = x_lo + i * px, y_lo + j * py
                        if not (x0 - TOL <= cx <= x1 + TOL and y0 - TOL <= cy <= y1 + TOL):
                            break
                    length = math.dist((b.x, b.y), e)
                    toward = (dx * tx + dy * ty) / tn
                    pref = 0.02 * (signal_layers.index(L) if not hs else (hs_layers[n].index(L) if L in hs_layers[n] else 3))
                    wgt = (W_HS if hs else W_REST) - 0.15 * length - 0.8 * (1 - toward) - pref
                    cands.append((bi, wgt, L, path, cells))
    rep.wanted = len(balls)
    if not cands:
        rep.stuck = [(f"{r}.{b.num}", n, "no exit clears the copper already there") for r, b, n, _, _ in balls]
        rep.seconds = time.time() - t0
        return rep
    cell_ix: dict[tuple, int] = {}
    for c in cands:
        for k in c[4]:
            cell_ix.setdefault(k, len(cell_ix))
    nv = len(cands)
    A = lil_matrix((len(balls) + len(cell_ix), nv))
    for j, (bi, _w, _L, _p, cells) in enumerate(cands):
        A[bi, j] = 1
        for k in cells:
            A[len(balls) + cell_ix[k], j] = 1
    cost = -np.array([c[1] for c in cands])
    res = milp(cost, constraints=LinearConstraint(A.tocsr(), -np.inf, 1), integrality=np.ones(nv),
               bounds=Bounds(0, 1), options={"time_limit": 60})
    chosen = set()
    if res.x is not None:
        chosen = {j for j in range(nv) if res.x[j] > 0.5}
    got = set()
    for j in sorted(chosen):
        bi, _w, L, path, _cells = cands[j]
        ref, b, n, _v, _hs = balls[bi]
        got.add(bi)
        rep.escapes.append(Escape(n, ref, L, path, w))
        per = rep.capacity[ref].setdefault(L, {"used": 0})
        per["used"] += 1
    has_opt = {c[0] for c in cands}
    for bi, (ref, b, n, _v, _hs) in enumerate(balls):
        if bi not in got:
            why = ("every exit is taken by a ball that needs it more" if bi in has_opt
                   else "no exit clears the copper already there (fan-out vias, bottom-side parts)")
            rep.stuck.append((f"{ref}.{b.num}", n, why))
    rep.seconds = time.time() - t0
    return rep
