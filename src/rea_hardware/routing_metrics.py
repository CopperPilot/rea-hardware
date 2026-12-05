"""Routing metrics an engineer reads off a layout (v176).

Calibrated on four open boards routed by Antmicro (lpddr4-testbed, lpddr4-test-board, rdimm-ddr4-tester,
jetson-orin-baseboard; Apache-2.0) against three of our own (the autorouted RK3588 SBC, tau-zero's studio board,
our router on the stripped lpddr4-testbed). The study (5 Dec 2026, /media/NG/hs-routing-2026-12-04/reference)
found what separates them:

- every net runs at 0/45/90 degrees or on arcs (0% odd angles on all Antmicro nets; up to 81% on autorouted ones);
- a byte lane stays on one layer outside the ball field (73-100% vs 32-56%), with the same vias on every net;
- pairs run coupled end to end (72-99% of the length beside the partner vs 0-37%);
- no loops or hairpins: routed length without meanders is at most ~1.35x the octilinear minimum (ours 1.6-2.3x);
- the width changes once, at the ball-field edge (0-1 jumps per net vs up to 6);
- length tuning is grouped serpentines (alternating U-turns), 20-55% of a net, legs 1.2-2.8 W apart, never isolated
  tall "teeth".

What does NOT separate them, and so is no gate: bends per 10 mm (tuned pairs reach 14), meander share (good boards
reach 55-85%), 3 W spacing (Antmicro packs LPDDR4 lanes at ~1 W).

Arcs: ``routing.load`` reads an arc as two chords whose uuids end in ":arc"; a joint at an arc is a smooth bend.
"""

from __future__ import annotations

import math
import statistics as stt
from collections import defaultdict
from dataclasses import dataclass, field

K = 3  # coordinate rounding (um) for joining track ends


def _k(p) -> tuple[float, float]:
    return (round(p[0], K), round(p[1], K))


def heading(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def turn(h1: float, h2: float) -> float:
    return (h2 - h1 + 180) % 360 - 180


def octile(a, b) -> float:
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)


def mst_octile(points) -> float:
    pts = list({_k(p) for p in points})
    if len(pts) < 2:
        return 0.0
    inside, dist, total = {0}, {i: octile(pts[0], pts[i]) for i in range(1, len(pts))}, 0.0
    while dist:
        j = min(dist, key=dist.get)
        total += dist.pop(j)
        inside.add(j)
        for k in dist:
            dist[k] = min(dist[k], octile(pts[j], pts[k]))
    return total


def is_arc(t) -> bool:
    return str(getattr(t, "uuid", "")).endswith(":arc")


def chains(tracks) -> list[list[tuple]]:
    """Polylines of one net on one layer: lists of (a, b, track) in order, split where three or more ends meet.
    Zero-length pieces (KiCad's tuner leaves them) are dropped: they would fake branch points."""
    tracks = [t for t in tracks if t.length > 1e-3]
    adj = defaultdict(list)
    for i, t in enumerate(tracks):
        adj[_k(t.a)].append(i)
        adj[_k(t.b)].append(i)
    used, out = set(), []
    starts = [p for p, v in adj.items() if len(v) != 2] + list(adj)
    for s in starts:
        for i in list(adj[s]):
            if i in used:
                continue
            line, p = [], s
            while i is not None and i not in used:
                used.add(i)
                t = tracks[i]
                a, b = (t.a, t.b) if _k(t.a) == p else (t.b, t.a)
                line.append((a, b, t))
                p = _k(b)
                nxt = [j for j in adj[p] if j not in used] if len(adj[p]) == 2 else []
                i = nxt[0] if nxt else None
            out.append(line)
    return out


@dataclass
class UTurns:
    """U-turn structure of one polyline: serpentine groups (>= 2 alternating U-turns) and isolated U-turns."""
    meander_mm: float = 0.0
    groups: int = 0
    bumps: int = 0
    isolated: list[float] = field(default_factory=list)  # leg length (mm) of each isolated U-turn
    regions: list[tuple[int, int]] = field(default_factory=list)  # (first, last) segment index of each group


def uturns(line, w: float) -> UTurns:
    """A U-turn is a run of same-sign turns totalling >= 150 degrees within 40 W of path; two or more alternating
    U-turns close together are a serpentine (tuning), a lone one is a hairpin or a tooth."""
    out = UTurns()
    if len(line) < 3:
        return out
    seglen = [math.dist(a, b) for a, b, _ in line]
    hs = [heading(a, b) for a, b, _ in line]
    tr = [turn(hs[k - 1], hs[k]) for k in range(1, len(line))]
    runs, k = [], 0
    while k < len(tr):
        if abs(tr[k]) < 1:
            k += 1
            continue
        s0, tot = k, 0.0
        while k < len(tr) and abs(tr[k]) >= 1 and (tr[k] > 0) == (tr[s0] > 0) and sum(seglen[s0 + 1:k + 1]) < 40 * w:
            tot += tr[k]
            k += 1
        runs.append((s0, k, tot))
    us = [r for r in runs if abs(r[2]) >= 150]
    groups, cur = [], []
    for r in us:
        if cur and (r[2] > 0) != (cur[-1][2] > 0) and sum(seglen[cur[-1][1]:r[0] + 1]) < max(6.0, 60 * w):
            cur.append(r)
        else:
            groups.append(cur)
            cur = [r]
    groups.append(cur)
    for g in groups:
        if not g:
            continue
        if len(g) >= 2:
            a0, a1 = g[0][0], g[-1][1]
            out.meander_mm += sum(seglen[a0:a1 + 1])
            out.groups += 1
            out.bumps += len(g)
            out.regions.append((a0, a1))
        else:
            s0, s1, _ = g[0]
            before = seglen[s0] if s0 < len(seglen) else 0.0
            after = seglen[s1] if s1 < len(seglen) else 0.0
            out.isolated.append(min(before, after))
    return out


def staircases(line, short: float = 1.0) -> int:
    """Runs of 3+ consecutive short straight segments whose turns alternate (L,R,L): the autorouter's staircase.
    Arc joints are smooth bends, not staircase steps; turns above 100 degrees belong to meanders."""
    n, run = 0, 0
    for k in range(1, len(line) - 1):
        a, b, t0 = line[k - 1]
        _, c, t1 = line[k]
        _, d, t2 = line[k + 1]
        if is_arc(t0) or is_arc(t1) or is_arc(t2):
            run = 0
            continue
        x = turn(heading(a, b), heading(b, c))
        y = turn(heading(b, c), heading(c, d))
        if abs(x) < 1 or abs(y) < 1 or abs(x) > 100 or abs(y) > 100:
            run = 0
            continue
        if (x > 0) != (y > 0) and math.dist(b, c) < short:
            run += 1
            if run == 2:
                n += 1
        else:
            run = 0
    return n


def off_octilinear(t, tol: float = 2.0) -> bool:
    """A straight segment (not an arc chord) at an angle other than 0/45/90 degrees."""
    if is_arc(t) or t.length < 0.05:
        return False
    a = heading(t.a, t.b) % 45
    return min(a, 45 - a) > tol


@dataclass
class NetMetrics:
    net: str
    length: float = 0.0
    vias: int = 0
    layers: dict = field(default_factory=dict)
    out_length: float = 0.0  # outside the ball fields' neck zone
    width_out: float | None = None
    width_in: float | None = None
    off45_mm: float = 0.0
    off45: int = 0
    acute: int = 0
    staircases: int = 0
    hairpins: int = 0  # isolated U-turns with legs >= 1 mm outside the ball field
    teeth: int = 0  # isolated U-turns whose legs are taller than 15 W (stub-like tuning)
    meander_mm: float = 0.0
    meander_groups: int = 0
    meander_bumps: int = 0
    meander_in_field_mm: float = 0.0
    width_jumps: int = 0
    detour: float | None = None
    min_route: float = 0.0
    bends_per_10mm: float = 0.0
    pad_points: int = 0


def net_metrics(bd, net: str, in_field) -> NetMetrics:
    """``in_field(x, y)``: inside a ball field's neck zone (escape copper there is the breakout's, not the route's)."""
    ts = [t for t in bd.tracks if t.net == net]
    pads = [p for p in bd.pads if p.net == net]
    m = NetMetrics(net)
    m.length = round(sum(t.length for t in ts), 3)
    m.vias = sum(1 for v in bd.vias if v.net == net)
    m.pad_points = len({(p.ref, round(p.x, 1), round(p.y, 1)) for p in pads})
    if not ts:
        return m
    lay = defaultdict(float)
    for t in ts:
        lay[t.layer] += t.length
    m.layers = {k: round(v, 3) for k, v in sorted(lay.items(), key=lambda x: -x[1])}

    def mid(t):
        return ((t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2)

    out_ts = [t for t in ts if not in_field(*mid(t))]
    in_ts = [t for t in ts if in_field(*mid(t))]
    lo, li = sum(t.length for t in out_ts), sum(t.length for t in in_ts)
    m.out_length = round(lo, 3)
    m.width_out = round(sum(t.w * t.length for t in out_ts) / lo, 4) if lo else None
    m.width_in = round(sum(t.w * t.length for t in in_ts) / li, 4) if li else None
    w = m.width_out or m.width_in or 0.1
    for t in out_ts:
        if off_octilinear(t):
            m.off45 += 1
            m.off45_mm += t.length
    m.off45_mm = round(m.off45_mm, 3)
    bends = 0
    for L in lay:
        for line in chains([t for t in ts if t.layer == L]):
            for k in range(1, len(line)):
                if in_field(*line[k][0]):
                    continue
                tr = abs(turn(heading(line[k - 1][0], line[k - 1][1]), heading(line[k][0], line[k][1])))
                smooth = is_arc(line[k][2]) or is_arc(line[k - 1][2])
                if tr > 100 and not smooth:
                    m.acute += 1
                if tr > 10 and not smooth:
                    bends += 1
                if abs(line[k][2].w - line[k - 1][2].w) > 0.005:
                    m.width_jumps += 1
            m.staircases += staircases([x for x in line if not in_field(*x[0]) or not in_field(*x[1])])
            u = uturns(line, w)
            m.meander_mm += u.meander_mm
            m.meander_groups += u.groups
            m.meander_bumps += u.bumps
            for a0, a1 in u.regions:
                m.meander_in_field_mm += sum(math.dist(line[j][0], line[j][1]) for j in range(a0, min(a1 + 1, len(line)))
                                             if in_field(*line[j][0]))
            for leg in u.isolated:
                if leg >= 15 * w:
                    m.teeth += 1
                elif leg >= 1.0:
                    m.hairpins += 1
    m.meander_mm = round(m.meander_mm, 3)
    m.meander_in_field_mm = round(m.meander_in_field_mm, 3)
    m.bends_per_10mm = round(bends / max(lo, 1.0) * 10, 2)
    m.min_route = round(mst_octile([(p.x, p.y) for p in pads]), 3)
    if m.min_route > 1.0:
        m.detour = round((m.length - m.meander_mm) / m.min_route, 3)
    return m


def spacing(bd, nets: list[str], in_field, step: float = 0.1) -> dict[str, dict]:
    """Per net, along its copper outside the ball fields: the edge gap to the nearest other net on the same layer,
    and to the nearest other member of ``nets`` (the lane or pair) -> {"gap_p5", "share_mate_3w", "mate_cv"}."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree

    want = set(nets)
    by_layer = defaultdict(list)
    for t in bd.tracks:
        by_layer[t.layer].append((LineString([t.a, t.b]).buffer(t.w / 2, 4), t.net))
    for p in bd.pads:
        g = p.geom()
        for L in bd.copper:
            if p.on(L) or p.kind == "thru_hole":
                by_layer[L].append((g, p.net))
    for v in bd.vias:
        c = Point(v.x, v.y).buffer(v.size / 2, 8)
        for L in bd.span(v):
            by_layer[L].append((c, v.net))
    trees = {L: (STRtree([g for g, _ in gs]), gs) for L, gs in by_layer.items()}
    out = {}
    for net in nets:
        gaps, mates = [], []
        for t in bd.tracks:
            if t.net != net:
                continue
            mx, my = (t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2
            if in_field(mx, my) or t.layer not in trees:
                continue
            tree, gs = trees[t.layer]
            n = max(1, int(t.length / step))
            for s in range(n + 1):
                c = Point(t.a[0] + (t.b[0] - t.a[0]) * s / n, t.a[1] + (t.b[1] - t.a[1]) * s / n)
                best = same = 9.9
                for i in tree.query(c.buffer(1.5)):
                    g, gn = gs[int(i)]
                    if gn == net:
                        continue
                    d = g.distance(c) - t.w / 2
                    best = min(best, d)
                    if gn in want:
                        same = min(same, d)
                gaps.append(best)
                mates.append((same, t.w))
        if not gaps:
            continue
        gaps.sort()
        near = [s for s, w in mates if s <= 3 * w]
        out[net] = {"gap_p5": round(gaps[int(0.05 * (len(gaps) - 1))], 4),
                    "share_mate_3w": round(len(near) / len(mates), 3),
                    "mate_cv": round(stt.pstdev(near) / stt.mean(near), 3) if len(near) > 5 and stt.mean(near) > 0
                    else None}
    return out
