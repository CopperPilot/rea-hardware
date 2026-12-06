"""Exact BGA escapes on the inner layers (v181).

On an inner layer a dog-bone fan-out leaves only vias, half a pitch off the ball lattice: every ball row and every ball
column is then a straight channel through the array. At 0.65 mm pitch with 0.25/0.15 mm vias and a 0.20 mm hole rule,
a 0.09 mm track on a ball row clears the vias above and below it by 5 um. The grid router cannot find a 5 um slot (its
cells are 25 um and its safety margin 19 um), so on tau-zero 22 of the 23 DRAM and SoC balls it called "walled in"
still had such a channel free (routing study, 5 Dec 2026).

This module lays each lane ball's escape on its channel centreline and checks it with exact geometry: from the ball's
fan-out via to the (empty, on this layer) ball position, then straight along the row or column to just outside the
ball field, in the direction of the net's other end. The most constrained balls choose first, and every escape is an
obstacle for the next. hs-route then connects escape end to escape end, outside the ball fields where there is room
(it treats a dangling track end of the net as a terminal).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import hispeed
from . import routing as rt

ESC_MARGIN = 0.5  # mm past the ball field's edge where an escape ends
AWAY_COST = 1.5  # mm an escape leaving the field away from the net's other end counts extra (v182)
NARROW_COST = float(__import__("os").environ.get("REA_ESC_NARROW_COST", "3.0"))  # mm: escaping across a
# rectangular-pitch BGA's narrow channels counts this much extra (v182)
TOL = 1e-4  # mm of rounding tolerance in the exact checks


@dataclass
class Escape:
    net: str
    ref: str
    layer: str
    pts: list[tuple[float, float]]
    width: float


def _obstacles(bd: rt.Board, layer: str):
    """(geometry, net, kind, size) of everything a track on ``layer`` must clear: vias (copper and drill), pads on the
    layer (and plated holes), tracks on the layer."""
    from shapely.geometry import LineString, Point

    out = []
    for v in bd.vias:
        if layer in bd.span(v):
            out.append((Point(v.x, v.y), v.net, "via", (v.size, v.drill)))
    for p in bd.pads:
        if p.on(layer) or p.kind == "thru_hole":
            out.append((p.geom(), p.net, "pad", (0.0, p.drill)))
    for t in bd.tracks:
        if t.layer == layer:
            out.append((LineString([t.a, t.b]).buffer(t.w / 2, 4), t.net, "track", (0.0, 0.0)))
    return out


def _clear(path, net: str, w: float, obs, tree, clr: float, hole_clr: float) -> bool:
    from shapely.geometry import LineString

    ln = LineString(path)
    for i in tree.query(ln.buffer(w / 2 + max(clr, hole_clr) + 0.5)):
        g, onet, kind, (size, drill) = obs[int(i)]
        if onet == net and onet:
            continue
        d = ln.distance(g)
        if kind == "via":
            if d < size / 2 + w / 2 + clr - TOL or d < drill / 2 + w / 2 + hole_clr - TOL:
                return False
        else:
            if d < w / 2 + clr - TOL:
                return False
            if drill and d < drill / 2 + w / 2 + hole_clr - TOL:
                return False
    return True


def plan_escapes(bd: rt.Board, groups: list, plan: dict, skip_nets: set[str] | None = None,
                 direction: dict | None = None) -> list[Escape]:
    """Escapes for every ball of every planned group whose planned layers are not the BGA's own outer layer.
    ``direction`` {ref: (dx, dy)}: at that part, only escapes leaving its ball field that way (the rescue tries
    each in turn); elsewhere the shortest way out first, toward the net's other end breaking ties."""
    from shapely.strtree import STRtree

    arrs = rt.arrays(bd)
    if not arrs or not plan:
        return []
    R = bd.rules
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    w = float(R.get("min_track_width", 0.1))
    sides = {a.ref: (bd.copper[0] if any(p.on(bd.copper[0]) for p in a.pads) else bd.copper[-1]) for a in arrs}
    nets_all = sorted(bd.nets())
    by = {g.name: g for g in groups}
    want = []  # (net, array, ball, via, layers)
    for o in plan.get("order") or []:
        g = by.get(o.get("group"))
        if g is None:
            continue
        for net in hispeed.match(nets_all, g.nets):
            if skip_nets and net in skip_nets:
                continue
            for a in arrs:
                layers = [L for L in (o.get("layers") or []) if L != sides[a.ref] and L in bd.copper]
                if not layers:
                    continue
                for b in a.pads:
                    if b.net != net:
                        continue
                    v = min((v for v in bd.vias if v.net == net and math.dist((v.x, v.y), (b.x, b.y)) < 0.8),
                            key=lambda v: math.dist((v.x, v.y), (b.x, b.y)), default=None)
                    if v is not None:
                        want.append((net, a, b, v, layers))
    if not want:
        return []
    obs_by = {L: _obstacles(bd, L) for L in {L for *_, ls in want for L in ls}}
    trees = {L: STRtree([g for g, *_ in o]) for L, o in obs_by.items()}

    def options(net, a, b, v, layers):
        x0, y0, x1, y1 = a.bbox
        far = [(p.x, p.y) for p in bd.pads if p.net == net and p.ref != a.ref]
        tx, ty = (sum(x for x, _ in far) / len(far) - b.x, sum(y for _, y in far) / len(far) - b.y) if far else (0, 0)
        tn = math.hypot(tx, ty) or 1.0
        out = []
        px, py = pitches[a.ref]
        for L in layers:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if direction and a.ref in direction and (dx, dy) != tuple(direction[a.ref]):
                    continue
                e = (x1 + ESC_MARGIN if dx > 0 else x0 - ESC_MARGIN if dx < 0 else b.x,
                     y1 + ESC_MARGIN if dy > 0 else y0 - ESC_MARGIN if dy < 0 else b.y)
                path = [(v.x, v.y), (b.x, b.y), e]
                if _clear(path, net, w, obs_by[L], trees[L], clr, hole_clr):
                    toward = (dx * tx + dy * ty) / tn
                    # v182: the shortest way out of the field first (a long escape walls in the balls it passes),
                    # with leaving away from the net's other end worth AWAY_COST mm
                    # v182: along the wide channels first (between via columns 0.8 mm apart a track has 80 um to
                    # spare; between rows 0.65 mm apart, 5 um): Antmicro's LPDDR4 lanes leave that way and turn
                    # outside the field
                    perp, other = (py, px) if dx else (px, py)
                    narrow = NARROW_COST if perp < other - 0.05 else 0.0
                    out.append((math.dist((b.x, b.y), e) + AWAY_COST * (1 - toward) + narrow, layers.index(L), L,
                                path))
        return sorted(out)

    pitches = {a.ref: rt.axis_pitches(a) for a in arrs}
    cands = [(options(*x), x) for x in want]
    placed: list[Escape] = []
    from shapely.geometry import LineString

    for opts, (net, a, _b, _v, _layers) in sorted(cands, key=lambda c: len(c[0])):
        for *_k, L, path in opts:
            # re-check against the escapes placed since the options were computed
            ok = all(LineString(path).distance(LineString(e.pts)) >= w + clr - TOL
                     for e in placed if e.layer == L and e.net != net)
            if ok:
                placed.append(Escape(net, a.ref, L, path, w))
                break
    return placed


def write_escapes(pcb, bd: rt.Board, escapes: list[Escape]) -> set[str]:
    """Put the escapes on the board file (and on ``bd``); returns their uuids."""
    import re

    items, uids = [], set()
    for e in escapes:
        for a, b in zip(e.pts, e.pts[1:], strict=False):
            if math.dist(a, b) < 1e-6:
                continue
            sx_ = rt.segment_sexpr(e.net, a, b, e.width, e.layer)
            uids.add(re.search(r'\(uuid "([^"]+)"\)', sx_).group(1))
            items.append(sx_)
            bd.tracks.append(rt.Track(e.net, e.layer, e.width, tuple(a), tuple(b)))
    if items:
        rt.insert_items(pcb, items)
    return uids
