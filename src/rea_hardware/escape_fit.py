"""Bounded small placement trials with topology-preserving copper motion.

Generate a local linear program. The variables are footprint and copper point
translations, in mm. The constraints are conservative at the closest points of
the original shapes. New closest features, net classes, zones and courtyards
must be checked by KiCad. Keep the original board immutable.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

from . import routing as rt
from . import sexpr as sx

XY = tuple[float, float]
_BEND_WEIGHT = 1000.


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    region_mm: tuple[float, float, float, float]
    moves_mm: dict[str, XY] = Field(min_length=1)
    movable: set[str] = Field(default_factory=set)
    travel_mm: PositiveFloat = .4
    nets: set[str] | None = None
    layers: set[str] | None = None
    lock_uuids: set[str] = Field(default_factory=set)
    pairs: list[tuple[str, str]] = Field(default_factory=list)
    loads: dict[str, list[tuple[str, str]]] = Field(default_factory=dict)
    copper_gap_mm: PositiveFloat
    hole_gap_mm: PositiveFloat
    net_clearance_mm: dict[str, PositiveFloat] = Field(default_factory=dict)
    pad_to_track_mm: dict[str, PositiveFloat] = Field(default_factory=dict)
    via_shift_mm: float = Field(ge=0, default=0)
    # Overrides on particular contacts, e.g. {"U3":{"DQ0":0.012}}.
    via_offsets_mm: dict[str, dict[str, float]] = Field(default_factory=dict)
    endpoint_shift_mm: float = Field(ge=0, default=0)
    ball_pivots: dict[str, str] = Field(default_factory=dict)
    ball_track_mm: dict[str, PositiveFloat] = Field(default_factory=dict)
    land_margin_mm: dict[str, PositiveFloat] = Field(default_factory=dict)
    protect_drills: set[str] = Field(default_factory=set)
    ball_drill_margin_mm: dict[str, PositiveFloat] = Field(default_factory=dict)
    max_bend_deg: float = Field(default=0., ge=0, le=2.)
    bend_nets: set[str] | None = None
    h616: bool = False
    copper_pairs: list[tuple[str, str]] = Field(default_factory=list)
    max_skew_mm: PositiveFloat | None = None
    skew_floor_ps: PositiveFloat = .01
    return_net: str = Field(default="GND", min_length=1)

    @model_validator(mode="after")
    def valid(self):
        x0, y0, x1, y1 = self.region_mm
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Empty motion region")
        if self.movable & self.moves_mm.keys():
            raise ValueError("Requested moves and free footprints must be disjoint")
        if any(max(map(abs, p)) > self.travel_mm for p in self.moves_mm.values()):
            raise ValueError("Requested move exceeds travel")
        if any(v < 0 for ns in self.via_offsets_mm.values() for v in ns.values()):
            raise ValueError("Via offsets must be nonnegative")
        if self.ball_pivots.keys() - self.ball_track_mm.keys() or any(not v.strip() for v in self.ball_pivots.values()):
            raise ValueError("Each pivot needs a targeted ball and track UUID")
        legs = [n for pair in self.pairs + self.copper_pairs for n in pair]
        if len(legs) != len(set(legs)):
            raise ValueError("Pair legs must be distinct")
        if self.loads.keys() - {p for p, n in self.pairs}:
            raise ValueError("Unknown pair in load map")
        return self

    def inside(self, xy):
        x0, y0, x1, y1 = self.region_mm
        return x0 < xy[0] < x1 and y0 < xy[1] < y1


def _locks(path):
    refs, ids = set(), set()
    for item in sx.children(sx.load(path)):
        kind = sx.head(item)
        if kind not in ("footprint", "arc", "segment", "via"):
            continue
        flag = sx.child(item, "locked")
        if flag is None and "locked" not in item[1:]:
            continue
        if sx.value(flag, 1) == "no":
            continue
        if kind == "footprint":
            refs.update(str(p[2]) for p in sx.children(item, "property") if p[1] == "Reference")
        else:
            ids.add(str(sx.value(sx.child(item, "uuid"), 1, "")))
    return refs, ids


class _Model:
    def __init__(self):
        self.ids = {}
        self.bounds, self.cost, self.rows, self.limits, self.labels = [], [], [], [], []

    def limit(self, row, maximum, label):
        self.rows.append(row)
        self.limits.append(maximum)
        self.labels.append(label)

    def point(self, key, travel, weight, fixed=None):
        if key in self.ids:
            return self.ids[key]
        i = self.ids[key] = len(self.bounds)
        # Two signed displacements and the two magnitudes for the L1 cost.
        self.bounds.extend([(x, x) for x in fixed] if fixed is not None else [(-travel, travel)]*2)
        self.cost.extend([0., 0.])
        for j in (i, i + 1):
            k = len(self.bounds)
            self.bounds.append((0, travel))
            self.cost.append(weight)
            for sign in (1, -1):
                self.limit([(j, sign), (k, -1)], 0, "travel")
        return i

    def solve(self, seconds):
        import numpy as np
        from scipy.optimize import linprog
        from scipy.sparse import coo_matrix, eye, hstack

        started = time.monotonic()
        i, j, v = zip(*((r, c, x) for r, row in enumerate(self.rows) for c, x in row), strict=False)
        matrix = coo_matrix((v, (i, j)), shape=(len(self.rows), len(self.bounds))).tocsr()
        solution = linprog(self.cost, A_ub=matrix, b_ub=self.limits, bounds=self.bounds,
                           options={"time_limit": seconds})
        if not solution.success:
            report = {"status": "timeout" if solution.status == 1 else "blocked",
                      "reason": solution.message, "next": "Reduce the displacement or free a neighboring bend"}
            remaining = seconds - (time.monotonic()-started)
            if solution.status == 2 and remaining > 0:
                # A slack solve locates conflicting constraints. It may never supply motion.
                count = len(self.rows)
                diagnosis = linprog([0.]*len(self.bounds) + [1.]*count, b_ub=self.limits,
                                    A_ub=hstack([matrix, -eye(count)]),
                                    bounds=self.bounds + [(0, None)]*count, options={"time_limit": remaining})
                if diagnosis.success:
                    slack = diagnosis.x[len(self.bounds):]
                    report["conflicts"] = [dict(constraint=self.labels[k], residual=float(slack[k]))
                                           for k in np.argsort(-slack)[:12] if slack[k] > 1e-7]
            return report
        active = np.argsort(solution.ineqlin.marginals)
        limiting = list(dict.fromkeys(self.labels[i] for i in active
                                     if self.labels[i] != "travel" and solution.ineqlin.marginals[i] < -1e-5))
        moves = []
        for key, idx in self.ids.items():
            offset = [round(float(x)*1e6) for x in solution.x[idx:idx+2]]
            if any(offset):
                moves.append([key, offset])
        return {"status": "proposed", "motion_nm": moves, "binding": limiting[:12],
                "constraints": len(self.rows), "variables": len(self.cost)}


@dataclass
class _Item:
    kind: str
    name: str
    shape: object
    ids: tuple[int, ...]
    net: str
    layers: set[str]
    radius: float
    hole: float = 0.
    circle: tuple[float, float, float] | None = None

    def weights(self, p):
        if len(self.ids) == 1:
            return [(self.ids[0], 1.)]
        f = self.shape.project(p, normalized=True)
        return [(self.ids[0], 1-f), (self.ids[1], f)]


def _hold(lp, i, terms, allowance, label):
    for axis in (0, 1):
        for sign in (-1, 1):
            lp.limit([(i+axis, sign)] + [(v+axis, -w*sign) for v, w in terms], allowance, label)


def _separate(lp, a, b, distance, gap, label):
    from shapely.ops import nearest_points

    x, y = nearest_points(a.shape, b.shape)
    norm = ((y.x-x.x)/distance, (y.y-x.y)/distance)
    row = [(j+axis, w*norm[axis]*sign) for obj, p, sign in [(a, x, 1), (b, y, -1)]
           for j, w in obj.weights(p) for axis in (0, 1)]
    lp.limit(row, max(0, distance-gap), label)


def _pivot_normal(t, centre, radius, nx, ny):
    """Support the required circle with the nearer tangent from the more distant endpoint."""
    far = max((t.a, t.b), key=lambda p: math.dist(p, centre))
    dx, dy = far[0]-centre[0], far[1]-centre[1]
    distance = math.hypot(dx, dy)
    if distance <= radius:
        raise ValueError(f"Neither endpoint of {t.uuid} can anchor the requested tangent")
    angle = math.atan2(dy, dx)
    offset = math.acos(radius/distance)
    candidates = [(math.cos(angle+s*offset), math.sin(angle+s*offset)) for s in (-1, 1)]
    return max(candidates, key=lambda n: nx*n[0]+ny*n[1])


def _ball_clearance(board, cfg, lp=None, nodes=None):
    """Exact circular F.Cu pad-to-foreign-track goals, including existing shortfalls.

    Both endpoints stay on the outside of the separating line normal to the
    original closest point. The condition is sufficient for the whole segment,
    including when the closest point slides. Re-measure on the saved board.
    """
    from shapely import LineString, Point, STRtree

    if not cfg.ball_track_mm:
        return {}
    tracks = [t for t in board.tracks if t.layer == "F.Cu"]
    lines = [LineString((t.a, t.b)) for t in tracks]
    tree = STRtree(lines)
    width = max((t.w for t in tracks), default=0.)
    measured = {}
    pivots = set()
    for pad in board.pads:
        key = f"{pad.ref}.{pad.num}"
        if key not in cfg.ball_track_mm:
            continue
        if (key in measured or not pad.on("F.Cu") or pad.shape != "circle"
                or pad.w != pad.h or pad.kind != "smd" or not pad.num):
            raise ValueError(f"Expected one round front SMD land for {key}")
        goal = cfg.ball_track_mm[key]
        centre = Point(pad.x, pad.y)
        reach = pad.w/2 + width/2 + goal + 2*math.sqrt(2)*cfg.travel_mm
        best = None
        for i in tree.query(centre, predicate="dwithin", distance=reach):
            line, t = lines[i], tracks[i]
            if pad.net and t.net == pad.net:
                continue
            if t.uuid.endswith(":arc") or t.length <= 0:
                raise ValueError(f"Expected straight copper near {key}")
            distance = centre.distance(line)
            if distance == 0.:
                raise ValueError(f"Foreign trace crosses {key}")
            clearance = distance - (pad.w+t.w)/2
            if best is None or clearance < best["gap_mm"]:
                best = dict(gap_mm=clearance, net=t.net, uuid=t.uuid)
            if lp is None or clearance > goal + 2*math.sqrt(2)*cfg.travel_mm:
                continue
            point = line.interpolate(line.project(centre))
            nx, ny = (point.x-pad.x)/distance, (point.y-pad.y)/distance
            # Reserve two nm for rounding a recovered gap. A locked,
            # already conforming track may lie exactly on the limit.
            target = (min(goal+.000002, clearance) if clearance >= goal-1e-9 else goal+.000002)
            if cfg.ball_pivots.get(key) == t.uuid:
                if clearance >= goal - 1e-9 or key in pivots:
                    raise ValueError(f"Expected one deficient pivot track for {key}")
                pivots.add(key)
                # Shortening a tilted segment reduces the transverse cost
                # by up to tan(max_bend) per unit of longitudinal travel.
                # Keep the solver from consuming the whole travel allowance.
                penalty = _BEND_WEIGHT * math.tan(math.radians(cfg.max_bend_deg))
                for endpoint in (t.a, t.b):
                    for axis in (2, 3):
                        lp.cost[nodes[endpoint]+axis] += penalty
                nx, ny = _pivot_normal(t, (pad.x, pad.y), target+(pad.w+t.w)/2, nx, ny)
            for xy in (t.a, t.b):
                a, b = lp.ids[pad.ref], nodes[xy]
                row = [(a, nx), (a+1, ny), (b, -nx), (b+1, -ny)]
                projection = nx*(xy[0]-pad.x) + ny*(xy[1]-pad.y)
                lp.limit(row, projection-(pad.w+t.w)/2-target, f"{key} / {t.net} {t.uuid}")
        measured[key] = best
    if missing := cfg.ball_track_mm.keys() - measured.keys():
        raise ValueError(f"Missing ball target {sorted(missing)}")
    if lp is not None and (missing := cfg.ball_pivots.keys() - pivots):
        raise ValueError(f"Missing nearby pivot track for {sorted(missing)}")
    return measured


def _rect_contacts(board, cfg):
    """Terminating centreline points and drills covered by named rectangular lands."""
    from collections import Counter

    from shapely import Point

    if not cfg.land_margin_mm:
        return
    # Include a bend inside a pad only when a via terminates there. An
    # intermediate vertex is not the end of a trace entering the pad.
    degree = Counter((t.net, t.layer, xy) for t in board.tracks for xy in (t.a, t.b))
    found = set()
    for p in board.pads:
        key = f"{p.ref}.{p.num}"
        if key not in cfg.land_margin_mm:
            continue
        if p.shape != "rect" or p.kind != "smd" or key in found or not p.net:
            raise ValueError(f"Expected one rectangular SMD land with net at {key}")
        found.add(key)
        g = p.geom()
        hits = {}
        for t in board.tracks:
            if t.net == p.net and p.on(t.layer):
                for point in [t.a, t.b]:
                    if degree[t.net, t.layer, point] == 1 and g.covers(Point(point)):
                        if t.uuid.endswith(":arc"):
                            raise ValueError(f"Arc on requested land {key}")
                        hits[point] = 0.
        for v in board.vias:
            if (v.net == p.net and any(p.on(layer) for layer in board.span(v))
                    and g.covers(Point(v.x, v.y))):
                hits[(v.x, v.y)] = max(hits.get((v.x, v.y), 0.), v.drill/2)
        if not hits:
            raise ValueError(f"Missing drill or terminating track endpoint on {key}")
        for point, radius in hits.items():
            yield key, p, point, radius
    if missing := cfg.land_margin_mm.keys() - found:
        raise ValueError(f"Unknown land {sorted(missing)}")


def _rect_rows(board, lp, cfg, nodes):
    for key, p, point, radius in _rect_contacts(board, cfg):
        i, j = lp.ids[p.ref], nodes[point]
        theta = math.radians(p.rot)
        c, s = math.cos(theta), math.sin(theta)
        for a, b, width in [(c, -s, p.w), (s, c, p.h)]:
            delta = (point[0]-p.x)*a + (point[1]-p.y)*b
            available = width/2 - radius - cfg.land_margin_mm[key]
            for sign in (-1., 1.):
                lp.limit([(i,-sign*a), (i+1,-sign*b), (j,sign*a), (j+1,sign*b)],
                         available-sign*delta, f"{key} / {p.net} land margin")


def _margins(board, cfg, motion):
    """Audit the original contact identities at the exact post-save displacements."""
    from shapely import Point

    delta = {tuple(key) if isinstance(key, list) else key: v for key, v in motion}
    out = {}
    for key, p, point, radius in _rect_contacts(board, cfg):
        px, py = delta.get(p.ref, (0, 0))
        x, y = delta.get(point, (0, 0))
        g = p.geom()
        q = Point(point[0] + (x-px)*1e-6, point[1] + (y-py)*1e-6)
        gap = g.boundary.distance(q) - radius if g.covers(q) else -g.distance(q)-radius
        out[key] = min(out.get(key, math.inf), round(gap, 7))
    return out


def _constrain(lp, cfg, a, b):
    from shapely import Point

    if not a.layers & b.layers or a.ids == b.ids:
        return
    label = f"{a.name} / {b.name}"
    distance = a.shape.distance(b.shape)
    same = a.net and a.net == b.net
    if (same and a.circle and a.name in cfg.ball_drill_margin_mm and b.kind == "via" and not distance):
        x, y, radius = a.circle
        delta = (b.shape.x-x, b.shape.y-y)
        current = math.hypot(*delta)
        goal = radius - b.hole - cfg.ball_drill_margin_mm[a.name]
        # Center offsets lie in an inscribed polygon. Where existing margin is
        # already low, include the original offset as a vertex so it can only improve.
        bound = max(current, goal) * math.cos(math.pi/16)
        for k in range(16):
            angle = math.atan2(delta[1], delta[0]) + (2*k+1)*math.pi/16
            normal = (math.cos(angle), math.sin(angle))
            row = [(j+axis, sign * normal[axis]) for j, sign in [(a.ids[0], -1), (b.ids[0], 1)]
                   for axis in (0, 1)]
            lp.limit(row, max(0., bound - sum(u*v for u, v in zip(delta, normal, strict=False))), label)
    if a.kind == "pad" and b.kind == "via" and same and a.name in cfg.protect_drills:
        if distance == 0:
            margin = a.shape.boundary.distance(b.shape) - b.hole
            _hold(lp, a.ids[0], b.weights(b.shape), max(0, margin-.003)/math.sqrt(2), label)
        elif distance < b.hole+2*cfg.travel_mm:
            _separate(lp, a, b, distance, b.hole+.0015, label)
    if same and distance <= a.radius + b.radius + .0001:
        if a.kind == "pad" and b.kind in ("via", "track"):
            offset = (cfg.via_offsets_mm.get(a.name, {}).get(b.net, cfg.via_shift_mm)
                      if b.kind == "via" else cfg.endpoint_shift_mm)
            for xy, j in zip(b.shape.coords, b.ids, strict=False):
                if a.shape.distance(Point(xy)) <= .001:
                    _hold(lp, j, [(a.ids[0], 1.)], offset, label)
        elif "track" in (a.kind, b.kind):
            for obj, other in [(a, b), (b, a)]:
                if other.kind == "pad" or obj.kind == "pad":
                    continue
                for xy, j in zip(obj.shape.coords, obj.ids, strict=False):
                    p = Point(xy)
                    if j not in other.ids and other.shape.distance(p) <= .01:
                        _hold(lp, j, other.weights(p), 0., label)
        return
    if distance < 1e-8:
        return
    gap = a.hole + b.hole + cfg.hole_gap_mm if a.hole and b.hole else 0.
    if not same:
        gap = max(gap, a.radius + b.radius + max(cfg.copper_gap_mm,
                  cfg.net_clearance_mm.get(a.net, 0.), cfg.net_clearance_mm.get(b.net, 0.)))
        for obj, other in [(a, b), (b, a)]:
            if obj.hole:
                gap = max(gap, obj.hole + other.radius + cfg.hole_gap_mm)
            if obj.kind == "pad" and other.kind == "track":
                gap = max(gap, other.radius + cfg.pad_to_track_mm.get(obj.name, 0.))
            if cfg.h616 and obj.kind == other.kind == "track":
                from .gates.critical import h616_track_gap
                req = h616_track_gap(obj.net, other.net, 2*obj.radius)
                if req:
                    gap = max(gap, obj.radius + other.radius + req + .002)
    if gap and distance < gap + 2*math.sqrt(2)*cfg.travel_mm:
        _separate(lp, a, b, distance, gap, label)


def _loads(tree, net):
    from .gates import ddr

    traces = {}
    ddr.paths(tree, net, traces=traces)
    pins = [p for p in tree.pads if p.net == net and p.dram]
    if not pins or len(pins) != len(traces) or set(traces) != {f"{p.ref}.{p.number}" for p in pins}:
        raise ValueError(f"Missing or ambiguous DDR endpoints on {net}")
    return traces


def _pair_map(tree, cfg):
    for p, n in cfg.pairs:
        plus, minus = _loads(tree, p), _loads(tree, n)
        mapping = cfg.loads.get(p)
        if not mapping and len(plus) == len(minus) == 1:
            mapping = [(next(iter(plus)), next(iter(minus)))]
        if (not mapping or sorted(a for a, _ in mapping) != sorted(plus)
                or sorted(b for _, b in mapping) != sorted(minus)):
            raise ValueError(f"Match every receiver once for {p}/{n}: {sorted(plus)}, {sorted(minus)}")
        for a, b in mapping:
            yield f"{p}/{n} {a}/{b}", plus[a], minus[b]


def _derivative(nodes, first, second, label):
    derivative = []
    for polarity, route in [(1, first), (-1, second)]:
        for a, b, slope in route:
            length = math.dist(a, b)
            if not length:
                continue
            if not slope or a not in nodes or b not in nodes:
                raise ValueError(f"Unsupported delay path on {label}")
            for axis in (0, 1):
                scale = polarity * (b[axis]-a[axis]) * slope / length
                derivative.extend([(nodes[a]+axis, -scale), (nodes[b]+axis, scale)])
    return derivative


def _pair_rows(lp, board, nodes, cfg):
    """Target zero skew at every matched load using the planar length derivative."""
    from .gates import ddr

    if not cfg.pairs and not cfg.copper_pairs:
        return
    # Locked legs can retain tiny residuals from coordinate quantization.
    # Re-measure them after the solve without forcing motion on fixed copper.
    def fixed(segments):
        return all(lp.bounds[nodes[p]+axis] == (0., 0.)
                   for a, b, _ in segments for p in (a, b) for axis in (0, 1))

    tree = ddr.load(board.path)
    for label, (plen, positive, first), (nlen, negative, second) in _pair_map(tree, cfg):
        derivative = _derivative(nodes, first, second, label)
        if fixed(first) and fixed(second):
            continue
        for sign in (1, -1):
            lp.limit([(j, sign*v) for j, v in derivative], sign*(negative-positive), label)

        if cfg.max_skew_mm:
            # Barrel lengths remain unchanged.
            row = _derivative(nodes, [(a,b,1.) for a,b,_ in first], [(a,b,1.) for a,b,_ in second], label)
            for sign in (1, -1):
                lp.limit([(j, sign*v) for j, v in row], cfg.max_skew_mm - min(cfg.max_skew_mm / 10, 0.00002) + sign*(nlen-plen),
                         label + " path length")

    # On point-to-point pairs also protect the independent total-copper estimate.
    # Pads and via disks can include short stubs omitted by the pin-path model.
    for p, n in cfg.pairs + cfg.copper_pairs:
        a, b = ddr.measure(tree, p), ddr.measure(tree, n)
        if not a or not b or not math.isfinite(a.ps-b.ps):
            raise ValueError(f"Missing stack or pair delay on {p}/{n}")
        if (p,n) in cfg.pairs and (len(a.paths) != 1 or len(b.paths) != 1):
            continue
        goal = 0. if (p,n) in cfg.copper_pairs else max(cfg.skew_floor_ps, abs(a.ps - b.ps))
        # Leave a small internal reserve for nanometre coordinate rounding.
        goal -= min(goal / 10, .0001)
        first, second = ([(s.a, s.b, ddr.ps_per_mm(tree.st, s.layer, s.width))
                          for s in tree.segs if s.net == leg] for leg in (p, n))
        label = f"{p}/{n} total copper"
        derivative = _derivative(nodes, first, second, label)
        if fixed(first) and fixed(second):
            continue
        for sign in (1, -1):
            lp.limit([(j, sign*v) for j, v in derivative], goal+sign*(b.ps-a.ps), label)


def _slope(lp, t, i, j, max_bend_deg):
    if not t.length:
        return
    x, y = ((z-a)/t.length for a, z in zip(t.a, t.b, strict=False))
    tilt = math.tan(math.radians(max_bend_deg))
    if tilt:
        # Discourage transverse motion so only geometrically necessary bends tilt.
        k = len(lp.bounds)
        lp.bounds.append((0., None))
        lp.cost.append(_BEND_WEIGHT)
        for s in (-1, 1):
            lp.limit([(i, s*y), (i+1, -s*x), (j, -s*y), (j+1, s*x), (k, -1)], 0., t.net)
    for sign in (1, -1):
        u, v = sign*y + tilt*x, -sign*x + tilt*y
        lp.limit([(i, u), (i+1, v), (j, -u), (j+1, -v)], t.length*tilt, t.net)
    lp.limit([(i, x), (i+1, y), (j, -x), (j+1, -y)], max(0., t.length-.01), t.net)


def _plan(board, cfg, seconds):
    from shapely import LineString, Point, STRtree, box

    if cfg.copper_gap_mm < board.rules.get("min_clearance", 0.) or (
            cfg.hole_gap_mm < max(board.rules.get("min_hole_clearance", 0.),
                                  board.rules.get("min_hole_to_hole", 0.))):
        raise ValueError("The search may not lower the project clearance floors")
    fps = board.footprints
    allowed = cfg.movable | cfg.moves_mm.keys()
    referenced = (allowed | cfg.protect_drills | cfg.pad_to_track_mm.keys()
                  | cfg.via_offsets_mm.keys() | cfg.ball_drill_margin_mm.keys())
    if referenced - fps.keys():
        raise ValueError(f"Missing footprint {sorted(referenced-fps.keys())}")
    refs, locked = _locks(board.path)
    if refs & allowed:
        raise ValueError(f"Footprint locked {sorted(refs & allowed)}")
    if cfg.layers is not None and (not cfg.layers or cfg.layers - set(board.copper)):
        raise ValueError("Invalid copper layer list")
    items = board.tracks + board.vias
    if cfg.lock_uuids - {t.uuid for t in items}:
        raise ValueError("Requested lock absent from source")
    nets = {t.net for t in items}
    if cfg.nets is not None and (not cfg.nets or cfg.nets - nets):
        raise ValueError("Target nets missing or empty")
    if cfg.bend_nets is not None and cfg.bend_nets - nets:
        raise ValueError("Unknown bend net")
    for ref in allowed:
        if not cfg.inside(fps[ref][:2]):
            raise ValueError(f"Footprint outside motion region {ref}")
    for ref, overrides in cfg.via_offsets_mm.items():
        if overrides.keys() - {p.net for p in board.pads if p.ref == ref}:
            raise ValueError(f"Missing contact on {ref}")
    locked |= cfg.lock_uuids
    fixed = set()
    for t in items:
        via = isinstance(t, rt.Via)
        span = set(board.span(t)) if via else {t.layer}
        if (t.uuid in locked or t.uuid.endswith(":arc") or cfg.nets is not None and t.net not in cfg.nets
                or cfg.layers is not None and not span <= cfg.layers):
            fixed.update([(t.x, t.y)] if via else [t.a, t.b])
    lp, obs, nodes = _Model(), [], {}
    width = max((t.w for t in board.tracks), default=0.)
    largest = max([cfg.hole_gap_mm, cfg.copper_gap_mm, 4*width if cfg.h616 else 0.,
                   *cfg.pad_to_track_mm.values(), *cfg.net_clearance_mm.values()])
    reach = 2*math.sqrt(2)*cfg.travel_mm + largest
    region = box(*cfg.region_mm).buffer(reach)
    via = max((v.size for v in board.vias), default=0.)

    def node(xy):
        if xy not in nodes:
            allowed_point = cfg.inside(xy) and xy not in fixed
            nodes[xy] = lp.point(xy, cfg.travel_mm if allowed_point else 0., .1)
        return nodes[xy]

    for ref in fps:
        lp.point(ref, cfg.travel_mm if ref in allowed else 0., 20., cfg.moves_mm.get(ref))
    for pad in board.pads:
        if not pad.num and pad.kind != "np_thru_hole" and not any(pad.on(layer) for layer in board.copper):
            continue
        shape = pad.geom()
        if not region.intersects(shape) and pad.ref not in allowed:
            continue
        layers = {layer for layer in board.copper if pad.on(layer)}
        if pad.kind == "np_thru_hole":
            layers = set(board.copper)
        if layers:
            if pad.kind != "np_thru_hole":
                circle = (pad.x, pad.y, pad.w/2) if pad.shape == "circle" else None
                if not circle and pad.ref in cfg.ball_drill_margin_mm and pad.num:
                    raise ValueError(f"Expected circular lands on {pad.ref}")
                obs.append(_Item("pad", pad.ref, shape, (lp.ids[pad.ref],), pad.net, layers, 0.,
                                 circle=circle))
            if pad.drill:
                # Drill clearance starts at the hole, not at the perimeter of the copper.
                # Bound oval slots by the major diameter. KiCad checks their exact profile.
                obs.append(_Item("hole", pad.ref, Point(pad.x, pad.y), (lp.ids[pad.ref],),
                                 pad.net, set(board.copper), 0., max(pad.drill, pad.slot_length)/2))
    for v in board.vias:
        pos = (v.x, v.y)
        i = node(pos)
        lp.cost[i+2:i+4] = [1., 1.]
        point = Point(pos)
        if region.distance(point) <= v.size/2:
            obs.append(_Item("via", v.net, point, (i,), v.net, set(board.span(v)), v.size/2, v.drill/2))
    for t in board.tracks:
        i, j = node(t.a), node(t.b)
        bend = cfg.max_bend_deg if cfg.bend_nets is None or t.net in cfg.bend_nets else 0.
        if lp.bounds[i][1] or lp.bounds[j][1]:
            _slope(lp, t, i, j, bend)
        g = LineString((t.a, t.b))
        if t.length and region.distance(g) <= t.w/2:
            obs.append(_Item("track", t.net, g, (i, j), t.net, {t.layer}, t.w/2))
    _ball_clearance(board, cfg, lp, nodes)
    _rect_rows(board, lp, cfg, nodes)
    _pair_rows(lp, board, nodes, cfg)
    index = STRtree([o.shape for o in obs])
    for i, obj in enumerate(obs):
        for j in index.query(obj.shape, predicate="dwithin", distance=reach+max(via, width)):
            if i < j:
                _constrain(lp, cfg, obj, obs[j])
    return lp.solve(seconds)


def _fills(path, ground):
    """Saved KiCad zone fills, including antipads. Only the named return net."""
    from shapely import Polygon, union_all

    shapes = {}
    for zone in sx.children(sx.load(path), "zone"):
        net = sx.value(sx.child(zone, "net_name"), 1) or sx.value(sx.child(zone, "net"), 1)
        if net != ground:
            continue
        for island in sx.children(zone, "filled_polygon"):
            layer = sx.value(sx.child(island, "layer"), 1)
            points = [(sx.num(pt, 1), sx.num(pt, 2))
                      for pt in sx.children(sx.child(island, "pts"), "xy")]
            if layer and len(points) >= 3:
                shapes.setdefault(layer, []).append(Polygon(points).buffer(0))
    return {name: union_all(zones) for name, zones in shapes.items()}


def _projection(segs, net, layer, plane):
    """Lineal ground support. Include via antipads and avoid short-trace sampling bias."""
    from shapely import LineString

    if plane is None:
        return None
    routes = [LineString((s.a, s.b)) for s in segs if s.net == net and s.layer == layer]
    length = sum(g.length for g in routes)
    if not length:
        return None
    uncovered = sum(g.difference(plane).length for g in routes)
    return {"share": round(1 - uncovered / length, 7), "uncovered_mm": round(uncovered, 7)}


def _measure(board, cfg):
    """Comparison metrics only. No package, field solver or timing signoff."""
    from . import hispeed as hs
    from . import routing_metrics as rm
    from .gates import ddr

    result = {"vias": len(board.vias), "tracks": len(board.tracks),
              "length_mm": round(sum(t.length for t in board.tracks), 6),
              "pins_ps": {}, "pairs": {}}
    if not cfg.pairs and not cfg.copper_pairs:
        return result
    tree = ddr.load(board.path)
    for key, (plen, a, _), (nlen, b, _) in _pair_map(tree, cfg):
        result["pins_ps"][key] = {"positive": a, "negative": b, "skew": a-b,
                                   "path_mm": [plen, nlen], "skew_mm": plen-nlen}
    field = rt.neck_zone(rt.arrays(board))
    fills = _fills(board.path, cfg.return_net)
    for p, n in cfg.pairs + cfg.copper_pairs:
        legs = [ddr.measure(tree, net) for net in (p, n)]
        if any(not leg or not leg.main or not math.isfinite(leg.ps) for leg in legs):
            raise ValueError(f"Missing measurement for {p}/{n}")
        layer, width = legs[0].main
        gap = hs.pair_gap(tree.segs, p, n, layer)
        spans = {}
        for net in (p, n):
            for signal in sorted({s.layer for s in tree.segs if s.net == net}):
                spans[f"{net} {signal}"] = {
                    ref: _projection(tree.segs, net, signal, fills.get(ref))
                    for ref in hs.reference_layers(tree.st, signal)}
        result["pairs"][p] = {
            "negative": n, "length_mm": [leg.mm for leg in legs], "vias": [len(leg.vias) for leg in legs],
            "route_skew_ps": legs[0].ps - legs[1].ps,
            "dominant_traces": [leg.main for leg in legs], "sample_gap_mm": gap,
            "approx_diff_ohm": hs.zdiff(tree.st, layer, width, gap) if gap is not None else None,
            "outside_field": rm.spacing(board, [p, n], field),
            "return_fill": spans}
    return result


def _regressions(before, after, cfg):
    for key, row in before["pins_ps"].items():
        if cfg.max_skew_mm and abs(after["pins_ps"][key]["skew_mm"]) > cfg.max_skew_mm:
            yield key + " path length"
        if abs(after["pins_ps"][key]["skew"]) > max(cfg.skew_floor_ps, abs(row["skew"])) + 1e-6:
            yield key
    for key, row in before["pairs"].items():
        if abs(after["pairs"][key]["route_skew_ps"]) > max(cfg.skew_floor_ps, abs(row["route_skew_ps"])) + 1e-6:
            yield key + " route skew"


def _verify_motion(src, dest, motion):
    """Post-save audit of every original location, layer, net, width, drill and span."""
    from collections import Counter

    offsets = {tuple(key) if isinstance(key, list) else key: delta for key, delta in motion}

    def nm(xy, delta=(0, 0)):
        return tuple(round(n*1e6) + d for n, d in zip(xy, delta, strict=False))

    def inventory(b, moves):
        def pos(xy):
            return nm(xy, moves.get(xy, (0, 0)))
        tracks = Counter((t.uuid, t.net, t.layer, t.w, pos(t.a), pos(t.b)) for t in b.tracks)
        vias = Counter((v.uuid, v.net, v.layers, v.size, v.drill, pos((v.x, v.y))) for v in b.vias)
        parts = {ref: (nm(xy[:2], moves.get(ref, (0, 0))), *xy[2:]) for ref, xy in b.footprints.items()}
        pins = Counter((p.ref, p.num, p.net, p.w, p.h, p.kind, p.shape, p.drill, tuple(p.layers))
                       for p in b.pads)
        return b.copper, tracks, vias, parts, pins

    if inventory(src, offsets) != inventory(dest, {}):
        raise ValueError("Reloaded board differs from the planned translation")
