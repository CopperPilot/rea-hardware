"""Decoupling capacitors next to the pins they serve (v183).

Tau-zero, 8 Dec 2026: of the board's 60 decoupling capacitors on the SoC (U1) and DRAM (UD1) rails, most sat 5 to 33 mm
from the nearest ball of their rail (VDD_SYS 0.1 uF caps 26 and 33 mm away, DRAM caps on the far side of the board).
A cap that far away does nothing at the frequencies it is there for (its loop inductance is the trace's), and the In4
power islands, which only cover the balls they feed, could not reach it: 25 of the 93 unconnected items after routing
were those caps and their rails. No gate looked at it.

``audit`` measures it: for every two-pad capacitor between a rail and GND whose rail feeds an area array, the distance
from its rail pad to the nearest ball of that rail. ``place`` moves the ones further than ``limit`` (same side, same
footprint) to the closest free spot round that ball: pads clear of every other net's copper, courtyard clear of every
other courtyard on the side, and a way to the rail (inside the rail's inner-layer pour, or within reach of one of its
fan-out vias), never in the channel between two packages that share high-speed nets. Every move is logged.
"""

from __future__ import annotations

import json
import os
import math
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import hispeed
from . import routing as rt

GND = re.compile(r"(^|/)(GND|VSS|AGND|DGND)$", re.I)
RAIL = re.compile(r"(^|/)(\+|VDD|VCC)", re.I)
LIMIT_MM = 3.0  # a decoupling cap further than this from its rail's nearest ball is flagged
VIA_IN_PAD = os.environ.get("REA_DECAP_VIA_IN_PAD", "1") != "0"


@dataclass
class Cap:
    ref: str
    rail: str
    side: str
    x: float
    y: float
    rot: float
    ball: tuple  # (array ref, ball number, x, y) nearest ball of the rail
    dist: float  # rail pad to that ball, mm


@dataclass
class DecapReport:
    caps: list[Cap] = field(default_factory=list)
    far: list[Cap] = field(default_factory=list)
    moved: list[tuple] = field(default_factory=list)  # (ref, rail, (x0, y0), (x1, y1), rot, before mm, after mm)
    stuck: list[tuple] = field(default_factory=list)  # (ref, rail, dist, why)
    serving: dict = field(default_factory=dict)  # cap -> the other IC it sits at (a regulator's output cap)

    def summary(self, limit: float = LIMIT_MM) -> str:
        lines = [f"decoupling: {len(self.caps)} caps on area-array rails, {len(self.far)} further than {limit:g} mm "
                 f"from their rail's nearest ball"]
        for ref, rail, a, b, rot, d0, d1 in self.moved:
            lines.append(f"  moved {ref} ({hispeed.bare(rail)}) {d0:.1f} -> {d1:.1f} mm: ({a[0]:.2f},{a[1]:.2f}) -> "
                         f"({b[0]:.2f},{b[1]:.2f}) rot {rot:g}")
        for ref, rail, d, why in self.stuck:
            lines.append(f"  kept {ref} ({hispeed.bare(rail)}) at {d:.1f} mm: {why}")
        return "\n".join(lines)


def audit(bd: rt.Board, limit: float = LIMIT_MM) -> DecapReport:
    rep = DecapReport()
    balls: dict[str, list] = {}
    arr_refs = {a.ref for a in rt.arrays(bd)}
    for a in rt.arrays(bd):
        for p in a.pads:
            if p.net and RAIL.search(p.net):
                balls.setdefault(p.net, []).append((a.ref, p.num, p.x, p.y))
    by: dict[str, list] = {}
    for p in bd.pads:
        # Stencil-only apertures have no electrical terminal, even on split-paste footprints.
        if not any(layer.endswith(".Cu") for layer in p.layers):
            continue
        by.setdefault(p.ref, []).append(p)
    for ref, ps in sorted(by.items()):
        if not ref.startswith("C") or len(ps) != 2:
            continue
        nets = [p.net or "" for p in ps]
        rail = next((n for n in nets if n in balls), None)
        if rail is None or not any(GND.search(n) for n in nets):
            continue
        rp = next(p for p in ps if p.net == rail)
        b = min(balls[rail], key=lambda q: math.dist((q[2], q[3]), (rp.x, rp.y)))
        fp = bd.footprints.get(ref, (0, 0, 0, "F.Cu"))
        c = Cap(ref, rail, fp[3], fp[0], fp[1], fp[2], b, math.dist((b[2], b[3]), (rp.x, rp.y)))
        # a cap right at another IC's pin of the rail (a regulator's output, an LDO) is that part's: leave it
        if any(q.net == rail and q.ref not in arr_refs and q.ref[:1] in "UQL" and
               math.dist((q.x, q.y), (rp.x, rp.y)) <= limit for q in bd.pads):
            rep.serving[ref] = next(q.ref for q in bd.pads if q.net == rail and q.ref not in arr_refs and
                                    q.ref[:1] in "UQL" and math.dist((q.x, q.y), (rp.x, rp.y)) <= limit)
            continue
        rep.caps.append(c)
        if c.dist > limit:
            rep.far.append(c)
    rep.far.sort(key=lambda c: -c.dist)
    return rep


_COURTYARDS = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
mm = pcbnew.ToMM
out = {}
for f in b.GetFootprints():
    side = "B" if f.IsFlipped() else "F"
    L = b.GetLayerID(side + ".CrtYd")
    sp = f.GetCourtyard(L)
    pts = []
    if sp.OutlineCount():
        o = sp.Outline(0)
        pts = [(mm(o.CPoint(j).x), mm(o.CPoint(j).y)) for j in range(o.PointCount())]
    if not pts:
        bb = f.GetBoundingBox(False)
        pts = [(mm(bb.GetX()), mm(bb.GetY())), (mm(bb.GetRight()), mm(bb.GetY())),
               (mm(bb.GetRight()), mm(bb.GetBottom())), (mm(bb.GetX()), mm(bb.GetBottom()))]
    p = f.GetPosition()
    out[f.GetReference()] = {"side": side, "poly": pts, "at": [mm(p.x), mm(p.y)], "rot": f.GetOrientationDegrees()}
json.dump(out, open(sys.argv[2], "w"))
"""

_MOVE = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
for ref, x, y, rot in json.load(open(sys.argv[2])):
    f = b.FindFootprintByReference(ref)
    f.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
    f.SetOrientationDegrees(rot)
b.Save(sys.argv[1])
"""


def courtyards(pcb: Path) -> dict:
    from .route import kicad_python

    with tempfile.TemporaryDirectory(prefix="rea-cy-") as td:
        sc, js = Path(td) / "c.py", Path(td) / "c.json"
        sc.write_text(_COURTYARDS)
        subprocess.run([kicad_python(), str(sc), str(pcb), str(js)], capture_output=True, timeout=600)
        return json.loads(js.read_text()) if js.exists() else {}


def _gap_boxes(bd: rt.Board):
    """The channels between two area arrays that share nets (the high-speed lanes run there)."""
    from shapely.geometry import box

    arrs = rt.arrays(bd)
    out = []
    for i, a in enumerate(arrs):
        na = {p.net for p in a.pads if p.net and not RAIL.search(p.net) and not GND.search(p.net)}
        for b in arrs[i + 1:]:
            if len(na & {p.net for p in b.pads if p.net}) < 4:
                continue
            ax0, ay0, ax1, ay1 = a.bbox
            bx0, by0, bx1, by1 = b.bbox
            if ax1 < bx0 or bx1 < ax0:  # side by side: the channel between their facing edges
                x0, x1 = (ax1, bx0) if ax1 < bx0 else (bx1, ax0)
                out.append(box(x0, max(ay0, by0), x1, min(ay1, by1)).buffer(0.3))
            elif ay1 < by0 or by1 < ay0:
                y0, y1 = (ay1, by0) if ay1 < by0 else (by1, ay0)
                out.append(box(max(ax0, bx0), y0, min(ax1, bx1), y1).buffer(0.3))
    return out


def place(pcb: str | Path, limit: float = LIMIT_MM, dry_run: bool = False, radius: float = 6.0,
          step: float = 0.1, reach: float = 1.2) -> DecapReport:
    """Move every decoupling cap further than ``limit`` from its rail's nearest ball to the closest legal spot."""
    from shapely.affinity import rotate, translate
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    pcb = Path(pcb)
    bd = rt.load(pcb)
    rep = audit(bd, limit)
    if not rep.far:
        return rep
    cy = courtyards(pcb)
    R = bd.rules
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    zones = hispeed.load_zones(rt.sx.load(pcb), bd.copper)
    inner = bd.copper[1:-1]
    region: dict[str, list] = {}
    for L, net, poly, rule in zones:
        if not rule and net and L in inner:
            region.setdefault(net, []).append(poly)
    regions = {n: unary_union(v).buffer(-0.3) for n, v in region.items()}
    outline = bd.outline.buffer(-0.5) if bd.outline is not None else None
    gaps = unary_union(_gap_boxes(bd)) if _gap_boxes(bd) else None
    vias_by: dict[str, list] = {}
    for v in bd.vias:
        vias_by.setdefault(v.net, []).append((v.x, v.y))
    pads_by: dict[str, list] = {}
    for p in bd.pads:
        pads_by.setdefault(p.ref, []).append(p)

    # obstacles per side: other footprints' courtyards, other copper on that side's outer layer, every via/hole
    def side_obstacles(side: str, skip: set[str]):
        L = "F.Cu" if side == "F" else "B.Cu"
        cyards, copper, cnet = [], [], []
        for ref, d in cy.items():
            if d["side"] == side and ref not in skip and len(d["poly"]) >= 3:
                cyards.append(Polygon(d["poly"]).buffer(0))
        for p in bd.pads:
            if p.ref not in skip and p.on(L):
                copper.append(p.geom())
                cnet.append(p.net)
        for t in bd.tracks:
            if t.layer == L:
                copper.append(LineString([t.a, t.b]).buffer(t.w / 2, 4))
                cnet.append(t.net)
        for v in bd.vias:
            copper.append(Point(v.x, v.y).buffer(max(v.size / 2, v.drill / 2 + hole_clr - clr), 12))
            # v185: a cap pad may sit on a via of its own net (filled and capped via-in-pad, the spec's POFV): under a
            # BGA the fan-out vias leave no free spot, and a cap on its rail's and GND's vias has no trace at all
            cnet.append(v.net if VIA_IN_PAD else None)
        return cyards, copper, cnet

    placed: dict[str, Polygon] = {}
    copper_added: list = []
    moves = []
    vals = values(pcb)
    for c in sorted(rep.far, key=lambda c: c.dist):  # the nearest first: they need the fewest spots
        ps = pads_by[c.ref]
        cyd = cy.get(c.ref)
        if not cyd:
            rep.stuck.append((c.ref, c.rail, c.dist, "no courtyard"))
            continue
        cyards, copper, cnet = side_obstacles(cyd["side"], {c.ref} | set(placed))
        copper += [g for g, _ in copper_added]
        cnet += [n for _, n in copper_added]
        cyards += list(placed.values())
        ctree, ptree = STRtree(cyards), STRtree(copper)
        ax, ay = cyd["at"]
        base = translate(Polygon(cyd["poly"]).buffer(0), -ax, -ay)
        rail_pad = next(p for p in ps if p.net == c.rail)
        bx, by = c.ball[2], c.ball[3]
        def at(p, x, y, d_rot):
            dx, dy = p.x - ax, p.y - ay
            r = math.radians(d_rot)
            return (x + dx * math.cos(r) + dy * math.sin(r), y - dx * math.sin(r) + dy * math.cos(r))

        # v185: a bulk cap (> 1 uF) may sit further out (board.decoupling allows 12 mm); search twice as far
        uf = microfarads(vals.get(c.ref, ""))
        rad = radius * 2 if uf is not None and uf > HF_MAX_UF else radius
        n = int(rad / step)
        cands = []
        for d_rot in (0.0, 90.0):
            for i in range(-n, n + 1):
                for j in range(-n, n + 1):
                    x, y = bx + i * step, by + j * step
                    rx, ry = at(rail_pad, x, y, d_rot)
                    dd = math.dist((rx, ry), (bx, by))
                    if dd <= min(rad, c.dist - 0.5):
                        cands.append((dd, x, y, d_rot, rx, ry))
        cands.sort()
        best = None
        reg = regions.get(c.rail)
        rvias = vias_by.get(c.rail, [])
        # v184: a ball of the rail counts as a way in too (its fan-out via lands beside it). Before, a rail with no
        # inner-layer pour and no vias yet (tau-zero's VDD18_LPDDR on an unrouted board) had nowhere to go, and its
        # two caps stayed 5.9 and 31 mm away
        rballs = [(q.x, q.y) for q in bd.pads if q.net == c.rail and q.ref == c.ball[0]]
        for dd, x, y, d_rot, rx, ry in cands:
            if not ((reg is not None and reg.contains(Point(rx, ry)))
                    or any(math.dist((rx, ry), v) <= reach for v in rvias)
                    or any(math.dist((rx, ry), q) <= (3.0 if rad > radius else reach) for q in rballs)):
                continue  # a bulk cap may be 3 mm from a ball: its own via reaches the rail's plane area
            court = translate(rotate(base, -d_rot, origin=(0, 0)), x, y)
            if outline is not None and not outline.contains(court):
                continue
            if gaps is not None and court.intersects(gaps):
                continue
            if any(court.intersects(cyards[k]) for k in ctree.query(court)):
                continue
            ok = True
            for p in ps:
                px, py = at(p, x, y, d_rot)
                g = translate(rotate(translate(p.geom(), -p.x, -p.y), -d_rot, origin=(0, 0)), px, py)
                gg = g.buffer(clr)
                if any((cnet[k] is None or cnet[k] != p.net) and gg.intersects(copper[k]) for k in ptree.query(gg)):
                    ok = False
                    break
            if ok:
                best = (dd, x, y, d_rot, court)
                break
        if best is None:
            rep.stuck.append((c.ref, c.rail, c.dist, "no free spot nearer its pins (courtyards, copper, lanes)"))
            continue
        dd, x, y, d_rot, court = best
        rot = (cyd["rot"] + d_rot) % 360
        placed[c.ref] = court
        for p in ps:  # later caps see this one's new copper
            p.x, p.y = at(p, x, y, d_rot)
            p.rot = (p.rot + d_rot) % 360
        copper_added.extend((p.geom(), p.net) for p in ps)
        moves.append((c.ref, round(x, 4), round(y, 4), rot))
        rep.moved.append((c.ref, c.rail, (ax, ay), (x, y), rot, c.dist, dd))
    if moves and not dry_run:
        from .route import kicad_python

        # tracks and vias already on the old pads would dangle; the caps are moved before routing
        with tempfile.TemporaryDirectory(prefix="rea-mv-") as td:
            sc, js = Path(td) / "m.py", Path(td) / "m.json"
            sc.write_text(_MOVE)
            js.write_text(json.dumps(moves))
            r = subprocess.run([kicad_python(), str(sc), str(pcb), str(js)], capture_output=True, text=True,
                               timeout=600)
            if r.returncode:
                raise RuntimeError(f"moving caps failed: {r.stderr[-1500:]}")
    return rep


# --------------------------------------------------------------------------- v184: connection and coverage
# tau-zero review (16 Dec): "the decoupling capacitors do not appear to be routed according to standard practice".
# 44 of its 65 cap GND pads had no GND via within 1 mm (they reached ground through a long run of bottom pour), and
# the DRAM's 1.8 V rail had its two caps 11.7 and 36 mm away. The distance gate only looked at the rail pad's distance
# to a ball, with a 10 mm error threshold, and never at how either pad reaches its plane.
PAD_VIA_MM = 0.7  # pad centre to the via that takes it to its plane (0402: the via just off the pad's end)
HF_MAX_UF = 1.0  # caps up to this value are high-frequency decoupling: they must sit at the balls
HF_LIMIT_MM = 3.0
BULK_LIMIT_MM = 12.0
BALLS_PER_CAP = 8  # a rail with n balls wants ceil(n / 8) caps within COVER_MM of its balls
COVER_MM = 5.0

_UNITS = {"p": 1e-6, "n": 1e-3, "u": 1.0, "µ": 1.0, "m": 1e3}


def microfarads(value: str) -> float | None:
    """'100nF' -> 0.1, '4.7uF' -> 4.7, '4u7' -> 4.7; None if not a capacitance."""
    v = (value or "").strip().replace("μ", "u").replace("µ", "u")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([pnum])F?", v, re.I) or re.fullmatch(r"(\d+)([pnum])(\d+)F?", v, re.I)
    if not m:
        return None
    if len(m.groups()) == 3:
        num = float(f"{m.group(1)}.{m.group(3)}")
    else:
        num = float(m.group(1))
    return num * _UNITS[m.group(2).lower()]


def values(pcb: str | Path) -> dict[str, str]:
    from . import sexpr as sx

    root = sx.parse(Path(pcb).read_text())
    out = {}
    for fp in sx.children(root, "footprint"):
        props = {str(p[1]): str(p[2]) for p in sx.children(fp, "property") if len(p) > 2}
        if props.get("Reference"):
            out[props["Reference"]] = props.get("Value", "")
    return out


def _reaches(bd: rt.Board, v: rt.Via, net: str) -> bool:
    """The via lands on a layer where ``net`` has a zone (its plane or pour)."""
    lo, hi = sorted((bd.copper.index(v.layers[0]), bd.copper.index(v.layers[1])))
    span = set(bd.copper[lo:hi + 1])
    if not any(z[1] == net for z in bd.zones):
        return True  # a rail with no plane (routed as tracks): the via at the pad is its way to the balls
    return any(z[1] == net and z[0] in span for z in bd.zones)


def _entry(bd, pad, via, layer, fills):
    """Require a continuous pad-to-via branch inside the local search disk."""
    from shapely import LineString, Point, get_parts, union_all

    from .gates.dc_drop import land_polygon

    start = land_polygon(pad)
    target = Point(via.x, via.y).buffer(via.size / 2, 16)
    if start.intersection(target).area > 0:
        return True
    disk = Point(pad.x, pad.y).buffer(PAD_VIA_MM, 32)
    copper = [
        LineString([t.a, t.b]).buffer(t.w / 2, 8)
        for t in bd.tracks
        if t.net == pad.net and t.layer == layer and LineString([t.a, t.b]).distance(disk) < t.w / 2
    ]
    copper.extend(g for level, n, g, _ in fills if n == pad.net and level == layer and g.intersects(disk))
    if not copper:
        return False
    for part in get_parts(union_all(copper).intersection(disk)):
        if part.intersection(target).area > 0 and part.intersection(start).area > 0:
            return True
    return False


def _routed_exit(bd, pad, via, side, fills):
    """Find actual off-side copper reaching another contact, rejecting dangling stubs."""
    from shapely import LineString, Point, get_parts, union_all

    from .gates.dc_drop import land_polygon

    center = Point(via.x, via.y)
    for layer in bd.span(via):
        if layer == side:
            continue
        paths = [
            LineString([t.a, t.b]).buffer(t.w / 2, 8)
            for t in bd.tracks
            if t.net == pad.net and t.layer == layer
        ]
        paths.extend(g for level, n, g, _ in fills if n == pad.net and level == layer)
        for other in bd.pads:
            if other is not pad and other.net == pad.net and other.on(layer):
                paths.append(land_polygon(other))
        if not paths:
            continue
        for region in get_parts(union_all(paths)):
            if region.distance(center) >= via.size / 2:
                continue
            for v in bd.vias:
                if (
                    v is not via
                    and v.net == pad.net
                    and layer in bd.span(v)
                    and region.distance(Point(v.x, v.y)) < v.size / 2
                ):
                    return layer
            for p in bd.pads:
                if (
                    p is not pad
                    and p.net == pad.net
                    and p.on(layer)
                    and region.intersection(land_polygon(p)).area > 0
                ):
                    return layer
    return None


def pad_vias(
    bd: rt.Board, rep: DecapReport, *, fills=None, evidence=None
) -> list[tuple[str, str, float | None]]:
    """Caps without a nearby useful via. Placement checks can omit actual fills.

    On a board with explicit plane roles, a local reinforcement on a routed
    layer does not turn the whole net into a plane. Verify both sides of
    each such connection, including rails made entirely from tracks.
    """
    from shapely.geometry import Point

    zoned = {net for _, net, _, rule in bd.zones if not rule}
    plane = {net for layer, net, _, rule in bd.zones if not rule and layer in bd.power_layers}
    by_net = {}
    for v in bd.vias:
        if any(lay not in bd.copper for lay in v.layers):
            continue
        if fills is None:
            if not _reaches(bd, v, v.net):
                continue
        elif v.net in plane or (not bd.power_layers and v.net in zoned):
            center = Point(v.x, v.y)
            if not any(
                net == v.net
                and layer in bd.span(v)
                and (not bd.power_layers or layer in bd.power_layers)
                and geom.distance(center) < v.size / 2
                for layer, net, geom, _ in fills
            ):
                continue
        by_net.setdefault(v.net, []).append(v)
    out = []
    caps = {c.ref for c in rep.caps}
    for p in bd.pads:
        if p.ref not in caps or not p.net:
            continue
        routed = bool(bd.power_layers) and p.net not in plane
        choices = sorted(
            (
                (math.dist((v.x, v.y), (p.x, p.y)), v)
                for v in by_net.get(p.net, [])
                if fills is None or any(p.on(layer) for layer in bd.span(v))
            ),
            key=lambda a: a[0],
        )
        accepted = False
        for distance, v in choices:
            if distance > PAD_VIA_MM:
                break
            exit_layer = None
            if fills is not None and bd.power_layers:
                sides = [layer for layer in bd.span(v) if p.on(layer) and _entry(bd, p, v, layer, fills)]
                if not sides:
                    continue
                if routed:
                    for side in sides:
                        exit_layer = _routed_exit(bd, p, v, side, fills)
                        if exit_layer:
                            break
                    if not exit_layer:
                        continue
            if evidence is not None:
                evidence[f"{p.ref}.{p.num}"] = dict(
                    net=p.net, via_mm=[v.x, v.y], distance_mm=round(distance, 6), exit_layer=exit_layer
                )
            accepted = True
            break
        if not accepted:
            beyond = next((d for d, _ in choices if d > PAD_VIA_MM), None)
            out.append((p.ref, p.net, beyond if not choices or choices[0][0] > PAD_VIA_MM else None))
    return out


def coverage(bd: rt.Board, rep: DecapReport, vals: dict[str, str]) -> list[tuple[str, str, int, int, int]]:
    """(array, rail, balls, caps within COVER_MM of a ball of the rail, caps wanted) for every under-covered rail."""
    out = []
    caps_by_rail: dict[str, list[Cap]] = {}
    for c in rep.caps:
        caps_by_rail.setdefault(c.rail, []).append(c)
    pad_of = {(p.ref, p.net): p for p in bd.pads}
    for a in rt.arrays(bd):
        rails: dict[str, list] = {}
        for p in a.pads:
            if p.net and RAIL.search(p.net):
                rails.setdefault(p.net, []).append(p)
        for rail, balls in rails.items():
            need = max(1, math.ceil(len(balls) / BALLS_PER_CAP))
            near = 0
            for c in caps_by_rail.get(rail, []):
                rp = pad_of.get((c.ref, rail))
                if rp and min(math.dist((b.x, b.y), (rp.x, rp.y)) for b in balls) <= COVER_MM:
                    near += 1
            if near < need:
                out.append((a.ref, rail, len(balls), near, need))
    return out


def offset_moves(rep, offsets):
    """Agent-specified small translations, with the existing side and orientation locked."""
    caps = {c.ref: c for c in rep.caps}
    moves = []
    for ref, (dx, dy) in offsets.items():
        if ref not in caps or not 0 < math.hypot(dx, dy) <= PAD_VIA_MM:
            raise ValueError(f"{ref}: expected an audited capacitor and a shift up to {PAD_VIA_MM} mm")
        c = caps[ref]
        moves.append((ref, round(c.x + dx, 6), round(c.y + dy, 6), c.rot))
    return moves


def refine(pcb, offsets, max_seconds):
    """Move only nominated capacitors. Verify fewer via misses and unchanged connectivity."""
    import shutil
    import time

    from .padbridge import opens
    from .route import kicad_python

    deadline = time.monotonic() + max_seconds
    if not math.isfinite(deadline) or max_seconds <= 0:
        raise ValueError("Provide a finite positive time budget")
    pcb = Path(pcb).resolve()
    bd = rt.load(pcb)
    rep = audit(bd)
    moves = offset_moves(rep, offsets)
    misses = pad_vias(bd, rep)
    result = dict(status="rolled back", before=misses, attempted=moves)
    with tempfile.TemporaryDirectory(dir=pcb.parent) as td:
        work = Path(td)
        trial = work / pcb.name
        for path in (pcb, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_dru")):
            if path.exists():
                shutil.copy2(path, work)
        script, plan, report = work / "move.py", work / "moves.json", work / "drc.json"
        script.write_text(_MOVE)
        plan.write_text(json.dumps(moves))

        def run(args):
            subprocess.run(args, capture_output=True, check=True, timeout=max(0, deadline - time.monotonic()))

        def verify(*args):
            run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report), *args, str(trial)])
            return json.loads(report.read_text())

        try:
            baseline = opens(verify("--refill-zones"))
            run([kicad_python(), str(script), str(trial), str(plan)])
            for options in [("--refill-zones", "--save-board"), ()]:
                drc = verify(*options)
                errors = [v for v in drc["violations"] if v["severity"] == "error"]
                if errors or opens(drc) != baseline:
                    return dict(result, reason="DRC or connectivity changed", errors=errors,
                                remaining=drc["unconnected_items"])
        except subprocess.TimeoutExpired:
            return dict(result, reason="Budget expired")
        new = rt.load(trial)
        check = audit(new)
        after = pad_vias(new, check)
        if ({c.ref for c in rep.caps} != {c.ref for c in check.caps}
                or {c.ref for c in check.far} - {c.ref for c in rep.far}
                or not {(r, n) for r, n, _ in after} < {(r, n) for r, n, _ in misses}):
            return dict(result, reason="No strict improvement in audited pads", trial=after)
        if time.monotonic() >= deadline:
            return dict(result, reason="Budget expired")
        trial.replace(pcb)
        return dict(result, status="kept", after=after, unconnected=sum(baseline.values()))
