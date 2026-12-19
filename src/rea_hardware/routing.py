"""Routing as a layout engineer does it: a plan first, then planes, fan-out, critical nets, tuning, the rest.

Why this module exists (v170, tau-zero 4 Dec 2026). Across the studio's boards the high-speed routing looked
autorouted: staircases, diagonals across BGA fields, the two halves of a differential pair on different layers, and
serpentines bolted onto wandering tracks. The causes were in the pipeline, not in the agents' effort:

1. The only routing strategy was "FreeRouting on the whole board" (``route.autoroute_board``), run before fix turns,
   sometimes from bare pads. FreeRouting has no differential pairs, no length matching and no layer discipline, and
   its result was kept whenever the count of unconnected items dropped, even when DRC errors went from 0 to 205.
2. Length tuning then added serpentines to whatever FreeRouting left (``tune``), so the bumps sat on staircases.
3. Nothing checked, before days of routing, that the escape was possible: on tau-zero a hard-coded 0.20 mm
   hole-to-copper rule left a 0.09 mm channel between the 0.65 mm-pitch BGA vias for 0.10 mm DDR tracks.
4. No gate looked at the geometry. Gates measured lengths and impedance only, so agents optimised those numbers.

This module gives the pipeline and the agents the pieces of a human workflow:

- ``load`` reads a board into one model (pads with absolute positions, tracks, vias, zones, the outline, the rules).
- ``unroute`` removes tracks and vias (all, or some nets), keeping footprints and zones.
- ``escape`` does the channel arithmetic for every area-array part with the board's real rules: which escape
  (surface, dog-bone, via-in-pad) fits, how many tracks pass a channel, how many signal layers the rings need,
  and, when nothing fits, the smallest rule change that would.
- ``fanout`` places a regular dog-bone or via-in-pad fan-out on a BGA.
- ``quality`` measures what a reviewer calls an autorouted look, per net and per group: off-45 segments, acute
  bends, staircases, tiny jogs, detours, pair halves apart or on different layers, vias, meander share.
- ``draft_plan`` / ``check_plan`` handle ``rea/routing-plan.yaml``: the order, the layer of every group, the
  fan-out, and which steps are done (``plan_progress``).
"""

from __future__ import annotations

import fnmatch
import json
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from types import SimpleNamespace
from pathlib import Path

import yaml

from . import hispeed
from . import sexpr as sx

PLAN_FILE = "routing-plan.yaml"
# The order of a routing plan. Each step must be done before the next starts (check_plan / plan_progress).
STEPS = ("plan", "planes", "fanout", "critical", "tune", "rest", "pours", "review")
STEP_TEXT = {
    "plan": "rules and escape checked (`rea-hw escape`), layer of every high-speed group chosen",
    "planes": "reference planes and power pours in (a zone on every plane layer of the stackup)",
    "fanout": "every BGA fanned out in a regular pattern (`rea-hw fanout`)",
    "critical": "high-speed groups routed in the plan's order with `rea-hw hs-route` (no tuning yet)",
    "tune": "length/delay tuning on the finished topology (`.copperpilot/skills/length-tune/`)",
    "rest": "the remaining nets routed (`rea-hw route`, high-speed nets locked)",
    "pours": "zones refilled, ground stitching beside every high-speed layer change",
    "review": "`board.route_quality`, `board.high_speed`, `board.ddr` and DRC pass",
}
BGA_KEEPOUT = 0.8  # mm round an area-array part's balls: breakout copper there is exempt from geometry checks
PAD_EXIT = 0.5  # mm: segments this short touching a pad or via are breakout stubs, exempt from jog checks


# --------------------------------------------------------------------------------------------------- board model
@dataclass
class Pad:
    ref: str
    num: str
    net: str
    x: float
    y: float
    w: float
    h: float
    rot: float
    shape: str
    kind: str  # smd | thru_hole | np_thru_hole | connect
    layers: list[str]
    drill: float = 0.0
    prims: list = field(default_factory=list)  # custom pads: ("poly", [(x, y)...], width) etc., in the pad's frame
    slot_length: float = 0.0  # major drill dimension of an oval hole
    corner_ratio: float | None = None
    slot_axis: str | None = None  # drill major axis in pad-local coordinates
    drill_offset: tuple[float, float] = (0., 0.)
    has_padstack: bool = False

    def slot_centerline(self):
        """Board coordinates of a plated slot, without inferring its axis from the land."""
        if not self.slot_length or self.slot_axis not in {"x", "y"}:
            raise ValueError(f"missing slot orientation on {self.ref}.{self.num}")
        if self.drill_offset != (0., 0.) or self.has_padstack:
            raise ValueError(f"offset or per-layer padstack on {self.ref}.{self.num} needs separate review")
        half = (self.slot_length - self.drill) / 2
        angle = math.radians((90. if self.slot_axis == "y" else 0.) - self.rot)
        dx, dy = half * math.cos(angle), half * math.sin(angle)
        return ((self.x - dx, self.y - dy), (self.x + dx, self.y + dy))

    def geom(self, grow: float = 0.0):
        from shapely.affinity import rotate as srot
        from shapely.affinity import translate
        from shapely.geometry import Point, Polygon, box
        from shapely.ops import unary_union

        if self.shape == "custom" and self.prims:
            # v180: a custom pad's copper is its primitives, not its anchor (TYPEC2's VBUS pads read as 5 um dots
            # and hs-route ran HTX2_P straight across one: a short)
            parts = [Point(0, 0).buffer(max(self.w, self.h) / 2, 8)]
            for kind, data, width in self.prims:
                if kind == "poly" and len(data) >= 3:
                    parts.append(Polygon(data).buffer(width / 2, 4) if width else Polygon(data))
                elif kind == "rect":
                    (x0, y0), (x1, y1) = data
                    parts.append(box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)).buffer(width / 2, 4))
                elif kind == "circle":
                    (cx, cy), (ex, ey) = data
                    parts.append(Point(cx, cy).buffer(math.dist((cx, cy), (ex, ey)) + width / 2, 16))
            g = translate(unary_union(parts), self.x, self.y)
            if grow:
                g = g.buffer(grow, 8)
            return srot(g, -self.rot, origin=(self.x, self.y)) if self.rot % 360 else g
        if self.shape in ("circle",) or (self.shape == "oval" and abs(self.w - self.h) < 1e-6):
            return Point(self.x, self.y).buffer(self.w / 2 + grow, 16)
        if self.shape == "oval":
            r = min(self.w, self.h) / 2
            dx, dy = (self.w / 2 - r, 0) if self.w > self.h else (0, self.h / 2 - r)
            from shapely.geometry import LineString

            g = LineString([(self.x - dx, self.y - dy), (self.x + dx, self.y + dy)]).buffer(r + grow, 8)
        else:
            g = box(self.x - self.w / 2, self.y - self.h / 2, self.x + self.w / 2, self.y + self.h / 2)
            if grow:
                g = g.buffer(grow, 8, join_style=2 if self.shape == "rect" else 1)
        return srot(g, -self.rot, origin=(self.x, self.y)) if self.rot % 360 else g

    def on(self, layer: str) -> bool:
        return any(lay == layer or lay == "*.Cu" or (lay == "F&B.Cu" and layer in ("F.Cu", "B.Cu"))
                   for lay in self.layers)


@dataclass
class Track:
    net: str
    layer: str
    w: float
    a: tuple[float, float]
    b: tuple[float, float]
    uuid: str = ""

    @property
    def length(self) -> float:
        return math.dist(self.a, self.b)


@dataclass
class Via:
    net: str
    x: float
    y: float
    size: float
    drill: float
    layers: tuple[str, str] = ("F.Cu", "B.Cu")
    uuid: str = ""


@dataclass
class Board:
    path: Path
    copper: list[str]
    pads: list[Pad]
    tracks: list[Track]
    vias: list[Via]
    zones: list[tuple]  # (layer, net, polygon, rule) as hispeed.load_zones
    outline: object  # shapely polygon (or None)
    rules: dict
    stack: hispeed.Stack
    footprints: dict[str, tuple[float, float, float, str]] = field(default_factory=dict)  # ref -> (x, y, rot, layer)
    power_layers: set[str] = field(default_factory=set)  # layers the board's layer table types "power"

    def nets(self) -> set[str]:
        return {p.net for p in self.pads if p.net} | {t.net for t in self.tracks if t.net}

    def span(self, v: Via) -> list[str]:
        """Copper layers a via connects (through vias: all)."""
        if v.layers[0] not in self.copper or v.layers[1] not in self.copper:
            return list(self.copper)
        i, j = sorted((self.copper.index(v.layers[0]), self.copper.index(v.layers[1])))
        return self.copper[i:j + 1]


def _uuid(node) -> str:
    return str(sx.value(sx.child(node, "uuid"), 1, ""))


def _net_of(node, names) -> str:
    n = sx.child(node, "net")
    if n is None or len(n) < 2:
        return ""
    v = str(n[1])
    return names.get(v, v) if len(n) == 2 else str(n[2])


def _outline(root):
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    lines = []
    for kind in ("gr_line", "gr_arc", "gr_rect", "gr_poly", "gr_circle"):
        for g in sx.children(root, kind):
            if str(sx.value(sx.child(g, "layer"), 1, "")) != "Edge.Cuts":
                continue
            if kind == "gr_poly":
                pts = sx.child(g, "pts")
                xy = [(sx.num(q, 1), sx.num(q, 2)) for q in sx.children(pts, "xy")] if pts is not None else []
                if len(xy) >= 3:
                    lines.append(LineString(xy + xy[:1]))
                continue
            if kind == "gr_circle":
                c, e = sx.child(g, "center"), sx.child(g, "end")
                from shapely.geometry import Point

                r = math.dist((sx.num(c, 1), sx.num(c, 2)), (sx.num(e, 1), sx.num(e, 2)))
                lines.append(Point(sx.num(c, 1), sx.num(c, 2)).buffer(r, 32).exterior)
                continue
            s, e = sx.child(g, "start"), sx.child(g, "end")
            if s is None or e is None:
                continue
            a, b = (sx.num(s, 1), sx.num(s, 2)), (sx.num(e, 1), sx.num(e, 2))
            if kind == "gr_rect":
                lines.append(LineString([a, (b[0], a[1]), b, (a[0], b[1]), a]))
            elif kind == "gr_arc" and sx.child(g, "mid") is not None:
                m = sx.child(g, "mid")
                lines.append(LineString(_arc_points(a, (sx.num(m, 1), sx.num(m, 2)), b)))
            else:
                lines.append(LineString([a, b]))
    if not lines:
        return None
    polys = list(polygonize(unary_union(lines)))
    return max(polys, key=lambda p: p.area) if polys else None


def _arc_points(a, m, b, n: int = 12):
    (x1, y1), (x2, y2), (x3, y3) = a, m, b
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [a, b]
    ux = ((x1 ** 2 + y1 ** 2) * (y2 - y3) + (x2 ** 2 + y2 ** 2) * (y3 - y1) + (x3 ** 2 + y3 ** 2) * (y1 - y2)) / d
    uy = ((x1 ** 2 + y1 ** 2) * (x3 - x2) + (x2 ** 2 + y2 ** 2) * (x1 - x3) + (x3 ** 2 + y3 ** 2) * (x2 - x1)) / d
    r = math.dist((ux, uy), a)
    t1, t2, t3 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))

    def norm(t):
        return (t - t1) % (2 * math.pi)

    sweep = norm(t3)
    if norm(t2) > sweep:  # the arc goes the other way round
        sweep -= 2 * math.pi
    pts = [(ux + r * math.cos(t1 + sweep * i / n), uy + r * math.sin(t1 + sweep * i / n)) for i in range(n + 1)]
    pts[0], pts[-1] = tuple(a), tuple(b)  # exact ends, so the outline closes
    return pts


def project_rules(pro: Path | None) -> dict:
    """Board minimums and every net class from a .kicad_pro."""
    out = {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.4, "min_through_hole_diameter": 0.2,
           "min_hole_clearance": 0.25, "min_hole_to_hole": 0.25, "min_copper_edge_clearance": 0.3,
           "min_via_annular_width": 0.05, "classes": {}, "patterns": []}
    if pro is None or not Path(pro).exists():
        return out
    d = json.loads(Path(pro).read_text())
    r = d.get("board", {}).get("design_settings", {}).get("rules", {})
    out.update({k: v for k, v in r.items() if isinstance(v, (int, float))})
    ns = d.get("net_settings", {})
    out["classes"] = {c.get("name"): c for c in ns.get("classes", [])}
    out["patterns"] = ns.get("netclass_patterns") or []
    return out


def net_class(rules: dict, net: str) -> dict:
    """The net class a net belongs to (first matching pattern, by KiCad's priority), else Default."""
    classes = rules.get("classes", {})
    hits = [p["netclass"] for p in rules.get("patterns", [])
            if fnmatch.fnmatchcase(net, p.get("pattern", "")) or fnmatch.fnmatchcase(hispeed.bare(net), p.get("pattern", ""))]
    hits = [h for h in hits if h in classes]
    if hits:
        return min((classes[h] for h in hits), key=lambda c: c.get("priority", 1 << 31))
    return classes.get("Default", {"name": "Default", "track_width": 0.2, "clearance": 0.2, "via_diameter": 0.6,
                                   "via_drill": 0.3})


def _primitives(pad) -> list:
    """A custom pad's copper shapes (gr_poly, gr_rect, gr_circle), in the pad's own frame."""
    prim = sx.child(pad, "primitives")
    if prim is None:
        return []
    out = []
    for q in prim[1:]:
        if not isinstance(q, list) or not q:
            continue
        w = sx.num(sx.child(q, "width"), 1, 0.0)
        if q[0] == "gr_poly":
            pts = sx.child(q, "pts")
            xy = [(float(t[1]), float(t[2])) for t in (pts or [])[1:] if isinstance(t, list) and t and t[0] == "xy"]
            out.append(("poly", xy, w))
        elif q[0] == "gr_rect":
            a, b = sx.child(q, "start"), sx.child(q, "end")
            out.append(("rect", ((sx.num(a, 1), sx.num(a, 2)), (sx.num(b, 1), sx.num(b, 2))), w))
        elif q[0] == "gr_circle":
            a, b = sx.child(q, "center"), sx.child(q, "end")
            out.append(("circle", ((sx.num(a, 1), sx.num(a, 2)), (sx.num(b, 1), sx.num(b, 2))), w))
    return out


def load(pcb: str | Path, pro: str | Path | None = None) -> Board:
    pcb = Path(pcb)
    root = sx.load(pcb)
    names = hispeed._net_names(root)
    st = hispeed.load_stack(root)
    copper = st.copper or ["F.Cu", "B.Cu"]
    pads: list[Pad] = []
    fps = {}
    for fp in sx.children(root, "footprint"):
        at = sx.child(fp, "at")
        fx, fy, fr = sx.num(at, 1), sx.num(at, 2), sx.num(at, 3)
        ref = next((str(q[2]) for q in sx.children(fp, "property") if len(q) > 2 and str(q[1]) == "Reference"), "?")
        fps[ref] = (fx, fy, fr, str(sx.value(sx.child(fp, "layer"), 1, "F.Cu")))
        c, s = math.cos(math.radians(fr)), math.sin(math.radians(fr))
        for p in sx.children(fp, "pad"):
            pat = sx.child(p, "at")
            px, py = sx.num(pat, 1), sx.num(pat, 2)
            size = sx.child(p, "size")
            lay = sx.child(p, "layers")
            dr = sx.child(p, "drill")
            drill = slot_length = 0.0
            axis, offset = None, (0., 0.)
            if dr is not None and len(dr) > 1:
                vals = [float(x) for x in dr[1:] if isinstance(x, (int, float)) or _isnum(x)]
                drill = min(vals) if vals else 0.0
                if str(dr[1]) == "oval" and len(vals) == 2:
                    slot_length = max(vals)
                    axis = "x" if vals[0] > vals[1] else "y"
                if off := sx.child(dr, "offset"):
                    offset = sx.num(off), sx.num(off, 2)
            pads.append(Pad(ref, str(p[1]), _net_of(p, names), fx + px * c + py * s, fy - px * s + py * c,
                            sx.num(size, 1), sx.num(size, 2, sx.num(size, 1)),
                            sx.num(pat, 3) if len(pat) > 3 else fr, str(p[3]) if len(p) > 3 else "rect",
                            str(p[2]) if len(p) > 2 else "smd",
                            [str(x) for x in lay[1:]] if lay is not None else [], drill, _primitives(p), slot_length,
                            sx.num(sx.child(p, "roundrect_rratio")) if sx.child(p, "roundrect_rratio") else None,
                            axis, offset, sx.child(p, "padstack") is not None))
    tracks = []
    for t in sx.children(root, "segment"):
        a, b = sx.child(t, "start"), sx.child(t, "end")
        tracks.append(Track(_net_of(t, names), str(sx.value(sx.child(t, "layer"), 1, "")),
                            sx.num(sx.child(t, "width"), 1), (sx.num(a, 1), sx.num(a, 2)), (sx.num(b, 1), sx.num(b, 2)),
                            _uuid(t)))
    for t in sx.children(root, "arc"):  # arcs as chords through their midpoint (two straight pieces)
        a, m, b = sx.child(t, "start"), sx.child(t, "mid"), sx.child(t, "end")
        pts = _arc_points((sx.num(a, 1), sx.num(a, 2)), (sx.num(m, 1), sx.num(m, 2)), (sx.num(b, 1), sx.num(b, 2)), 4)
        for p, q in zip(pts, pts[1:], strict=False):
            tracks.append(Track(_net_of(t, names), str(sx.value(sx.child(t, "layer"), 1, "")),
                                sx.num(sx.child(t, "width"), 1), p, q, _uuid(t) + ":arc"))
    vias = []
    for v in sx.children(root, "via"):
        at = sx.child(v, "at")
        lay = sx.child(v, "layers")
        ls = tuple(str(x) for x in lay[1:3]) if lay is not None and len(lay) >= 3 else ("F.Cu", "B.Cu")
        vias.append(Via(_net_of(v, names), sx.num(at, 1), sx.num(at, 2), sx.num(sx.child(v, "size"), 1),
                        sx.num(sx.child(v, "drill"), 1), ls, _uuid(v)))
    pro = Path(pro) if pro else pcb.with_suffix(".kicad_pro")
    st.planes = hispeed.load_planes(root, copper)
    power = st.power_layers.intersection(copper)
    return Board(pcb, copper, pads, tracks, vias, hispeed.load_zones(root, copper), _outline(root),
                 project_rules(pro if pro.exists() else None), st, fps, power)


def _isnum(x) -> bool:
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------------------------------- BGAs
@dataclass
class Array:
    """An area-array footprint (BGA/LGA): its balls on a grid, ring by ring from the outside."""
    ref: str
    pitch: float
    ball: float
    pads: list[Pad]
    ring: dict[int, int]  # id(pad) -> ring index (0 = outermost row of the occupied grid)
    centre: tuple[float, float]
    bbox: tuple[float, float, float, float]
    cols: int = 0
    rows: int = 0

    def region(self, margin: float = BGA_KEEPOUT):
        """The ball field: every ball grown by ``margin`` (gaps between ball groups wider than twice the margin, such
        as the empty middle of an LPDDR4 package, stay outside)."""
        key = round(margin, 3)
        cache = self.__dict__.setdefault("_region", {})
        if key not in cache:
            from shapely.geometry import Point
            from shapely.ops import unary_union

            cache[key] = unary_union([Point(p.x, p.y).buffer(margin, 8) for p in self.pads])
        return cache[key]

    def channels(self, ring: int) -> int:
        """Channels between the balls (or vias) of ring ``ring`` all round the array."""
        return max(0, 2 * (self.cols - 1 - 2 * ring) + 2 * (self.rows - 1 - 2 * ring))

    def kind(self, net: str) -> str:
        return net_kind(net)


def net_kind(net: str) -> str:
    """gnd | power | signal | nc from the net name."""
    if not net or net.startswith("unconnected-") or "NC" == hispeed.bare(net).upper():
        return "nc"
    b = hispeed.bare(net).upper()
    if b in ("GND", "VSS", "AGND", "DGND", "PGND", "GNDA", "GNDD") or b.startswith("GND") or b.startswith("VSS"):
        return "gnd"
    if b.startswith("+") or re.match(r"^(V(DD|CC|BAT|BUS|SYS|IN|REF|IO|CORE|DRAM|Q)|VDDQ|AVDD|DVDD|PVDD)", b) \
            or re.search(r"(^|_)(VDD|VCC)", b) or re.match(r"^\d+V\d*", b):
        return "power"
    return "signal"


def arrays(bd: Board) -> list[Array]:
    out = []
    by: dict[str, list[Pad]] = defaultdict(list)
    for p in bd.pads:
        by[p.ref].append(p)
    for ref, ps in by.items():
        if len(ps) < 36:
            continue
        xs = sorted({round(p.x, 3) for p in ps})
        ys = sorted({round(p.y, 3) for p in ps})
        if len(xs) < 6 or len(ys) < 6:
            continue
        steps = Counter(round(b - a, 3) for a, b in zip(xs, xs[1:], strict=False) if b - a > 0.05)
        steps.update(round(b - a, 3) for a, b in zip(ys, ys[1:], strict=False) if b - a > 0.05)
        if not steps:
            continue
        pitch = steps.most_common(1)[0][0]
        x0, y0 = min(xs), min(ys)
        cols, rows = round((max(xs) - x0) / pitch) + 1, round((max(ys) - y0) / pitch) + 1
        if len(ps) < 0.35 * cols * rows or cols * rows > 40000:
            continue
        grid = {}
        for p in ps:
            grid[(round((p.x - x0) / pitch), round((p.y - y0) / pitch))] = p
        # ring = distance (in balls) to the nearest edge of the occupied grid
        ring = {}
        for (i, j), p in grid.items():
            ring[id(p)] = min(i, j, cols - 1 - i, rows - 1 - j)
        ball = Counter(round(min(p.w, p.h), 3) for p in ps).most_common(1)[0][0]
        out.append(Array(ref, pitch, ball, ps, ring, ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
                         (min(xs), min(ys), max(xs), max(ys)), cols, rows))
    return out


def escape_layers(arr: Array, signals: dict[int, int], start_ring: int, per_top: int, per_inner: int,
                  layers: int) -> tuple[int, int]:
    """Fluid escape model: (layers used, signals left over). The top layer escapes ring 0 straight out and deeper
    rings through the gaps between ring-0..r-1 balls (``per_top`` tracks per gap); each further layer escapes rings
    through the gaps between the fan-out vias (``per_inner``). A signal of ring r uses one track through every ring
    boundary j < r, and boundary j has ``channels(j) * per`` tracks. Power and ground balls need no channel."""
    left = {r: n for r, n in signals.items() if n}
    used_layers = 0
    for li in range(layers + 1):
        if not any(left.values()):
            break
        per = per_top if li == 0 else per_inner
        cap = {j: arr.channels(j) * per for j in range(max(left) + 1)}
        took = 0
        for r in sorted(left):
            if li == 0 and r < start_ring:
                take = left[r] if r == 0 else min([left[r]] + [cap[j] for j in range(r)])
            elif li == 0:
                take = 0
            else:
                take = min([left[r]] + [cap[j] for j in range(r)]) if r else left[r]
            take = max(0, take)
            for j in range(r):
                cap[j] -= take
            left[r] -= take
            took += take
        if took:
            used_layers = li
    return used_layers, sum(left.values())


def in_bga(arrs: list[Array], x: float, y: float, margin: float = BGA_KEEPOUT) -> Array | None:
    """The area-array part whose ball field (balls grown by ``margin``) holds the point, else None."""
    from shapely.geometry import Point

    for a in arrs:
        x0, y0, x1, y1 = a.bbox
        if not (x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin):
            continue
        if a.region(margin).contains(Point(x, y)):
            return a
    return None


# --------------------------------------------------------------------------------------------------- escape
def _channel(pitch: float, body: float, drill: float, clr: float, hole_clr: float) -> float:
    """Width left for a track between two copper features ``pitch`` apart, each ``body`` wide with a ``drill``
    hole (0 if none): copper keeps ``clr`` to the body and ``hole_clr`` to the hole edge."""
    keep = max(body / 2 + clr, (drill / 2 + hole_clr) if drill else 0.0)
    return round(pitch - 2 * keep, 4)


def per_channel(channel: float, w: float, clr: float) -> int:
    """How many tracks of width ``w`` pass a channel (each with ``clr`` between them)."""
    if channel + 1e-6 < w:
        return 0
    return int((channel - w + 1e-6) // (w + clr)) + 1


def escape(bd: Board, groups: list | None = None) -> dict:
    """Channel arithmetic for every area-array part with this board's rules and net classes."""
    R = bd.rules
    clr = float(R.get("min_clearance", 0.1))
    hole_clr = float(R.get("min_hole_clearance", 0.25))
    min_track = float(R.get("min_track_width", 0.1))
    min_via, min_drill = float(R.get("min_via_diameter", 0.4)), float(R.get("min_through_hole_diameter", 0.2))
    min_ring = float(R.get("min_via_annular_width", 0.05))
    hs_nets = set()
    widths = {}
    for g in groups or []:
        for n in hispeed.match(sorted(bd.nets()), g.nets):
            hs_nets.add(n)
            c = net_class(R, n)
            widths[g.name] = float(c.get("track_width") or min_track)
    out = {"rules": {"clearance": clr, "hole_clearance": hole_clr, "track": min_track, "via": min_via,
                     "drill": min_drill}, "arrays": [], "problems": [], "notes": []}
    signal_layers = [L for L in bd.copper if not _is_plane(bd, L)]
    for a in arrays(bd):
        via_d = max(min_via, min_drill + 2 * min_ring)
        drill = min_drill
        p, b = a.pitch, a.ball
        surface = _channel(p, b, 0, clr, hole_clr)
        vip_inner = _channel(p, via_d, drill, clr, hole_clr)
        vip_top = _channel(p, max(b, via_d), drill, clr, hole_clr)
        diag = p * math.sqrt(2) / 2
        dog_ok = diag - via_d / 2 - b / 2 >= clr - 1e-6 and diag - drill / 2 - b / 2 >= hole_clr - 1e-6
        inner = vip_inner  # dog-bone vias sit on the same pitch: the inner channel is the same
        w_sig = min([widths[g] for g in widths] + [min_track]) if widths else min_track
        a_nets = {pd.net for pd in a.pads}
        hs_here = sorted(hs_nets & a_nets)
        need_w = max([float(net_class(R, n).get("track_width") or min_track) for n in hs_here], default=min_track)
        rings = defaultdict(lambda: Counter())
        for pd in a.pads:
            rings[a.ring[id(pd)]][net_kind(pd.net)] += 1
        deepest = max((r for r, c in rings.items() if c["signal"]), default=-1)
        top_tracks = per_channel(surface, w_sig, clr)
        inner_tracks = per_channel(inner, need_w, clr)
        neck0 = per_channel(inner, min_track, clr)
        inner_layers_n = max(0, len([L for L in signal_layers if L not in (bd.copper[0], bd.copper[-1])]))
        sig = {r: c["signal"] for r, c in rings.items()}
        # top escapes the outer two rings (playbook: row 1 straight out, row 2 between row-1 balls); the inner
        # signal layers and B.Cu take the rest at one track (necked if need be) per channel
        used, left = escape_layers(a, sig, 2, top_tracks, max(inner_tracks, neck0), inner_layers_n + 1)
        layers_needed = used if not left else math.inf
        row = {"ref": a.ref, "pitch": p, "ball": b, "balls": len(a.pads), "rings": len(rings),
               "signal_rings": deepest + 1, "signals_per_ring": {r: c["signal"] for r, c in sorted(rings.items())},
               "via": [via_d, drill], "dog_bone_fits": dog_ok, "channels": {
                   "surface": surface, "between_vias_inner": inner, "between_vias_top_vip": vip_top},
               "tracks_per_channel": {"surface": top_tracks, "inner": inner_tracks}, "hs_track": need_w,
               "layers_used_for_escape": layers_needed if layers_needed != math.inf else None,
               "inner_signal_layers": inner_layers_n}
        out["arrays"].append(row)
        neck = neck0  # tracks at the board minimum (neck-down inside the field)
        row["tracks_per_channel"]["inner_necked"] = neck
        if deepest >= 2 and inner_tracks == 0 and neck == 0:
            need_hc = round((p - min_track) / 2 - drill / 2 - 0.005, 3)
            need_vd = round(p - min_track - 2 * clr - 0.01, 3)
            out["problems"].append(
                f"{a.ref} ({p} mm pitch): no track, not even the {min_track} mm minimum, passes between two fan-out "
                f"vias ({via_d}/{drill} mm) on an inner layer: the channel is {inner} mm (copper clearance {clr}, hole "
                f"clearance {hole_clr}). Rings 1-{deepest} carry signals, so they cannot escape. Smallest changes "
                f"that open one track per channel: hole-to-copper clearance <= {need_hc} mm (check the fab's "
                f"capability), or a via pad <= {need_vd} mm with a laser microvia (HDI)")
        elif deepest >= 2 and inner_tracks == 0:
            margin = round(inner - min_track, 3)
            out["notes"].append(
                f"{a.ref} ({p} mm pitch): the {need_w} mm high-speed tracks do not pass between fan-out vias (inner "
                f"channel {inner} mm); neck down to {min_track} mm inside the ball field only (margin {margin} mm), "
                "then widen to the class width at the field edge"
                + (". The margin is under 0.02 mm: a hole-to-copper clearance the fab allows below "
                   f"{hole_clr} mm would make this robust" if margin < 0.02 else ""))
        if left and (inner_tracks or neck0):
            out["problems"].append(
                f"{a.ref}: {left} signal balls cannot escape at one track per channel on the top layer, "
                f"{inner_layers_n} inner signal layer(s) and B.Cu: move nets to other balls, use more layers, "
                "or a finer via technology (HDI)")
        if not dog_ok:
            out["notes"].append(f"{a.ref}: a {via_d}/{drill} mm via does not fit between four {b} mm balls: fan out "
                                "with via-in-pad (filled and capped)")
    # v183 (11 Dec): layer headroom. Tau-zero's SoC escape needed both inner signal layers of its 6-layer stack, the
    # same layers its LPDDR4 lanes cross to the DRAM on; every route from the SoC to the board edges then had to cross
    # that corridor too. No router setting moved it (rip-up, reserved exits, 4-30 FreeRouting passes: 66-76 signal
    # links left). With 2 more signal layers (10 layers, 2 inner layers spare) it fell to 36, high-speed 62 -> 70/75.
    arrs = arrays(bd)
    for row in out["arrays"]:
        used, inner_n = row["layers_used_for_escape"], row["inner_signal_layers"]
        if used is None:
            continue
        row["escape_headroom"] = inner_n - used
        mem = [b.ref for b in arrs if b.ref != row["ref"] and len(
            {p.net for p in b.pads if p.net} & {p.net for a in arrs if a.ref == row["ref"] for p in a.pads}
            & hs_nets) >= 16]
        if inner_n - used <= 0 and mem:
            out["notes"].append(
                f"{row['ref']}: its escape needs {used} of the {inner_n} inner signal layer(s), the same layers the "
                f"memory lanes to {', '.join(mem)} must cross, and every other route out of {row['ref']} crosses them "
                "too: no layer is left for the crossing. Expect the whole-board routing to stall well short of done "
                "(tau-zero, 6 layers: 66-76 links left whatever the router did; 10 layers with 2 spare inner layers: "
                "36). Add two signal layers (each next to a plane) before routing, or ask for them if the stackup is "
                "fixed by the spec")
    return out


def _is_plane(bd: Board, layer: str) -> bool:
    """A plane layer: an inner layer whose zones cover most of the board, or a layer the board's layer table calls
    power. Ground pours on the outer layers are not planes (the outer layers carry the parts and the breakout)."""
    if layer in bd.power_layers:
        return True
    if layer in (bd.copper[0], bd.copper[-1]):
        return False
    plane = bd.stack.planes.get(layer)
    if plane is None or bd.outline is None:
        return False
    try:
        return plane.intersection(bd.outline).area >= 0.6 * bd.outline.area
    except Exception:  # noqa: BLE001 - a broken zone outline is not a plane
        return False


def plane_layers(bd: Board) -> list[str]:
    return [L for L in bd.copper if _is_plane(bd, L)]


# --------------------------------------------------------------------------------------------------- unroute
_UNROUTE = r"""
import sys, fnmatch, pcbnew
pcb, pats, keep_zones = sys.argv[1], [p for p in sys.argv[2].split(",") if p], sys.argv[3] == "1"
b = pcbnew.LoadBoard(pcb)
n = 0
for t in list(b.GetTracks()):
    net = t.GetNetname()
    bare = net.rsplit("/", 1)[-1]
    if pats and not any(fnmatch.fnmatchcase(net, p) or fnmatch.fnmatchcase(bare, p) for p in pats):
        continue
    b.Remove(t)
    n += 1
if not keep_zones:
    for z in list(b.Zones()):
        if not z.GetIsRuleArea():
            b.Remove(z)
b.Save(pcb)
print(n)
"""


def unroute(pcb: str | Path, nets: list[str] | None = None, keep_zones: bool = True) -> int:
    """Remove every track, arc and via (or those of ``nets``: names or globs), keeping footprints and zones.
    Returns how many were removed. A copy of the board is kept as ``<name>.pre-unroute.kicad_pcb`` next to it."""
    import shutil
    import subprocess
    import tempfile

    from .route import kicad_python

    pcb = Path(pcb).resolve()
    shutil.copy2(pcb, pcb.with_name(pcb.stem + ".pre-unroute.kicad_pcb"))
    with tempfile.TemporaryDirectory(prefix="rea-unroute-") as td:
        script = Path(td) / "unroute.py"
        script.write_text(_UNROUTE)
        p = subprocess.run([kicad_python(), str(script), str(pcb), ",".join(nets or []), "1" if keep_zones else "0"],
                           capture_output=True, text=True, timeout=600)
    if p.returncode:
        raise RuntimeError(f"unroute failed: {p.stderr[-800:]}")
    # the count is the last line that is a number: KiCad's Python can print a SWIG "memory leak of type 'PCB_VIA *'"
    # warning at exit, after the board is saved (the studio VM, 5 Dec 2026)
    return next((int(x) for x in reversed(p.stdout.split()) if x.isdigit()), 0)


# --------------------------------------------------------------------------------------------------- fan-out
GAP_INWARD = os.environ.get("REA_FANOUT_GAP_INWARD", "1") != "0"
# v185: 1+N+1 HDI. GND balls and GND pads drop to the GND plane under them by a laser microvia in the pad (the spec's
# fab.hdi decides; the flows set REA_HDI_GND=1). JLCPCB laser vias: 0.10 mm hole, pad hole + 0.15 mm.
HDI_GND = os.environ.get("REA_HDI_GND", "0") != "0"
MICRO_VIA = (0.25, 0.10)


def gnd_plane_below(bd: "Board", net: str = "GND") -> dict[str, str]:
    """{outer layer: the adjacent inner layer} where that inner layer carries a zone of ``net`` (F.Cu -> In1.Cu)."""
    out = {}
    if len(bd.copper) < 4:
        return out
    full = next((n for n in bd.nets() if hispeed.bare(n) == net), net)
    for side, inner in ((bd.copper[0], bd.copper[1]), (bd.copper[-1], bd.copper[-2])):
        if any(z[0] == inner and z[1] == full for z in bd.zones):
            out[side] = inner
    return out


def gnd_microvias(pcb: str | Path, net: str = "GND", reach: float = 0.6, dry_run: bool = False) -> dict:
    """v185 (1+N+1 HDI): a laser microvia in every surface SMD pad of ``net`` that has no via of its net within
    ``reach``: the pad meets the plane right under it (F.Cu -> In1.Cu, B.Cu -> In8.Cu). Nothing on any other layer is
    touched, so it costs no routing room (a through-via plane tap blocks all ten layers)."""
    pcb = Path(pcb)
    bd = load(pcb)
    below = gnd_plane_below(bd, net)
    full = next((n for n in bd.nets() if hispeed.bare(n) == net), net)
    have = [(v.x, v.y) for v in bd.vias if v.net == full]
    items, placed = [], []
    for p in bd.pads:
        if p.net != full or p.kind != "smd":
            continue
        side = "F.Cu" if p.on("F.Cu") else ("B.Cu" if p.on("B.Cu") else None)
        if side not in below or min(p.w, p.h) < MICRO_VIA[0] + 0.05:
            continue
        if any(math.dist((p.x, p.y), h) <= reach for h in have):
            continue
        hole_clr = float(bd.rules.get("min_hole_clearance", 0.2))
        clr = float(bd.rules.get("min_clearance", 0.1))
        from shapely.geometry import Point

        c = Point(p.x, p.y)
        if any(q.net != full and q.on(side) and q.geom().distance(c) < max(MICRO_VIA[1] / 2 + hole_clr,
                                                                          MICRO_VIA[0] / 2 + clr) - 1e-6
               for q in bd.pads if abs(q.x - p.x) < 2 and abs(q.y - p.y) < 2):
            continue  # another net's pad too close to the laser hole (a QFN's pins round its GND pad)
        lay = (side, below[side]) if side == bd.copper[0] else (below[side], side)
        items.append(via_sexpr(full, p.x, p.y, MICRO_VIA[0], MICRO_VIA[1], lay, micro=True))
        have.append((p.x, p.y))
        placed.append(f"{p.ref}.{p.num}")
    if items and not dry_run:
        insert_items(pcb, items)
    return {"placed": len(placed), "pads": placed[:20]}


def fanout_plan(bd: Board, ref: str, style: str = "auto", surface_rings: int = 2, via: float | None = None,
                drill: float | None = None, nets: list[str] | None = None, vip_fallback: bool = False,
                via_nets: set[str] | None = None) -> dict:
    """Where the fan-out vias and stubs of one BGA go. ``style``: dogbone | vip | auto (dog-bone when the via fits
    between four balls, else via-in-pad). Signal balls in the outer ``surface_rings`` rings get no via: they escape on
    the top layer. Ground and power balls always get a via (to their plane). Dog-bone vias point away from the
    package centre (each quadrant outwards), so the vias form a regular grid with open channels. A ball whose four
    diagonals are all blocked (bottom-side decoupling under the package) gets a via in its pad when
    ``vip_fallback`` (the fab fills and caps vias: POFV), else it is reported in ``skipped``."""
    arr = next((a for a in arrays(bd) if a.ref == ref), None)
    if arr is None:
        raise ValueError(f"{ref} is not an area-array footprint on {bd.path.name}")
    R = bd.rules
    via = via or max(float(R.get("min_via_diameter", 0.4)),
                     float(R.get("min_through_hole_diameter", 0.2)) + 2 * float(R.get("min_via_annular_width", 0.05)))
    drill = drill or float(R.get("min_through_hole_diameter", 0.2))
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    diag = arr.pitch * math.sqrt(2) / 2
    dog_ok = diag - via / 2 - arr.ball / 2 >= clr - 1e-6 and diag - drill / 2 - arr.ball / 2 >= hole_clr - 1e-6
    if style == "auto":
        style = "dogbone" if dog_ok else "vip"
    if style == "dogbone" and not dog_ok:
        raise ValueError(f"a {via}/{drill} mm via does not fit between {ref}'s balls ({arr.pitch} mm pitch, {arr.ball} "
                         f"mm balls, clearance {clr}, hole clearance {hole_clr}): use --style vip or a smaller via")
    from shapely.geometry import Point
    from shapely.strtree import STRtree

    existing = {(round(v.x, 3), round(v.y, 3)) for v in bd.vias}
    taken = [(v.x, v.y) for v in bd.vias]
    # other parts' copper on any layer (a through via touches all of them): bottom-side decoupling under the BGA
    others = [q for q in bd.pads if q.ref != ref]
    geoms = [q.geom() for q in others]
    # v181: other nets' tracks too (a through via meets every layer). On a partly routed board the fan-out put DQ11's
    # via on a GND track and CA1's on the ODT track: shorts (Antmicro lpddr4-testbed bench)
    from shapely.geometry import LineString

    others += [SimpleNamespace(net=t.net) for t in bd.tracks]
    geoms += [LineString([t.a, t.b]).buffer(t.w / 2, 4) for t in bd.tracks]
    tree = STRtree(geoms) if geoms else None
    hole_to_hole = float(R.get("min_hole_to_hole", 0.25))

    def clear(x, y, net):
        if any(math.dist((x, y), t) < max(via + clr, drill + hole_to_hole) - 1e-6 for t in taken):
            return False
        if tree is None:
            return True
        c = Point(x, y)
        for i in tree.query(c.buffer(via / 2 + clr + 0.5)):
            q = others[int(i)]
            if q.net == net and q.net:
                continue
            d = geoms[int(i)].distance(c)
            if d < via / 2 + clr - 1e-6 or d < drill / 2 + hole_clr - 1e-6:
                return False
        return True

    vias, stubs, skipped = [], [], []
    cx, cy = arr.centre
    ball_xy = {(round(q.x, 2), round(q.y, 2)) for q in arr.pads}
    plane_below = gnd_plane_below(bd)

    def occupied(x, y) -> bool:
        return any(abs(x - bx) < 0.05 and abs(y - by) < 0.05 for bx, by in ball_xy)
    want = set(hispeed.match(sorted(bd.nets()), nets)) if nets else None
    # v176: both halves of a differential pair leave the same way. A pair with one ball in the surface rings and one
    # deeper got a via on one half only (tau-zero HTX2_P/N), so the halves could never run together on one layer.
    deep = {p.net for p in arr.pads if p.net and arr.ring[id(p)] >= surface_rings}
    pp, _ = hispeed.pairs(sorted({p.net for p in arr.pads if p.net and net_kind(p.net) == "signal"}))
    partner = {a: b for a, b in pp} | {b: a for a, b in pp}
    for p in arr.pads:
        k = net_kind(p.net)
        if k == "nc" or (want is not None and p.net not in want):
            continue
        if k == "signal" and arr.ring[id(p)] < surface_rings and partner.get(p.net) not in deep \
                and p.net not in (via_nets or ()):
            continue
        if HDI_GND and k == "gnd" and plane_below.get("F.Cu" if p.on("F.Cu") else "B.Cu") and not any(
                q.ref != ref and q.net != p.net and q.on("F.Cu" if p.on("F.Cu") else "B.Cu")
                and q.geom().distance(Point(p.x, p.y)) < max(MICRO_VIA[1] / 2 + hole_clr, MICRO_VIA[0] / 2 + clr)
                for q in others if hasattr(q, "geom") and abs(q.x - p.x) < 1.5 and abs(q.y - p.y) < 1.5):
            # v185 (1+N+1 HDI, owner approved 16 Dec): a GND ball drops to the GND plane right under it by a laser
            # microvia in its pad; no through via, so the inner layers under the BGA stay free
            side = "F.Cu" if p.on("F.Cu") else "B.Cu"
            vias.append({"net": p.net, "x": round(p.x, 4), "y": round(p.y, 4), "size": MICRO_VIA[0],
                         "drill": MICRO_VIA[1], "ball": p.num, "layers": (side, plane_below[side]) if side == "F.Cu"
                         else (plane_below[side], side), "micro": True})
            continue
        if style == "vip":
            cands = [(p.x, p.y)]
        else:
            sx_, sy_ = (1 if p.x >= cx else -1), (1 if p.y >= cy else -1)
            if GAP_INWARD:
                # v185: a ball beside an empty gap inside the package (an LPDDR4's centre column / middle rows) puts its
                # via into the gap: it leaves the field interior free, and the gap is a channel. tau-zero: the DRAM's
                # inner columns, vias pointing outward, sealed DQ17/18/21 in on every run
                px_, py_ = axis_pitches(arr)
                if not occupied(p.x - sx_ * px_, p.y) and not occupied(p.x - 2 * sx_ * px_, p.y) and \
                        any(abs(q.x - (p.x - 3 * sx_ * px_)) < 1e-3 or abs(q.x - (p.x - 4 * sx_ * px_)) < 1e-3
                            for q in arr.pads):
                    sx_ = -sx_
                if not occupied(p.x, p.y - sy_ * py_) and not occupied(p.x, p.y - 2 * sy_ * py_) and \
                        any(abs(q.y - (p.y - 3 * sy_ * py_)) < 1e-3 for q in arr.pads):
                    sy_ = -sy_
            h = arr.pitch / 2
            # outward first (vias form a regular grid with open channels), then the other three diagonals
            cands = [(p.x + a * h, p.y + b * h) for a, b in ((sx_, sy_), (sx_, -sy_), (-sx_, sy_), (-sx_, -sy_))]
            if vip_fallback:
                cands.append((p.x, p.y))
        spot = next(((x, y) for x, y in cands
                     if (round(x, 3), round(y, 3)) not in existing and clear(x, y, p.net)), None)
        if spot is None:
            skipped.append(p.num)
            continue
        x, y = spot
        taken.append((x, y))
        vias.append({"net": p.net, "x": round(x, 4), "y": round(y, 4), "size": via, "drill": drill, "ball": p.num})
        if style == "dogbone" and (x, y) != (p.x, p.y):
            stubs.append({"net": p.net, "a": (round(p.x, 4), round(p.y, 4)), "b": (round(x, 4), round(y, 4)),
                          "layer": "F.Cu" if p.on("F.Cu") else "B.Cu"})
    return {"ref": ref, "style": style, "via": [via, drill], "vias": vias, "stubs": stubs, "skipped": skipped}


def axis_pitches(a: Array) -> tuple[float, float]:
    """(pitch along X, pitch along Y) of an area array: an LPDDR4 FBGA-200 is 0.8 x 0.65 mm, not square."""
    def step(vals):
        v = sorted({round(x, 3) for x in vals})
        d = [round(b - c, 3) for c, b in zip(v, v[1:], strict=False) if b - c > 0.2]
        return min(d) if d else a.pitch

    rot = [(p.x, p.y) for p in a.pads]
    return step(x for x, _ in rot), step(y for _, y in rot)


def orientation_findings(bd: Board) -> list[tuple[str, str, str, str]]:
    """A rectangular-pitch BGA whose wide channels (between its rows of fan-out vias) do not point at the part it
    talks to: every track to that part must cross the tight direction. v176: Antmicro routes its LPDDR4 lanes out
    along the package's 0.8 mm direction (0.25 mm between vias at a 0.20 mm hole rule); tau-zero's DRAM faces its
    SoC with the 0.65 mm direction (0.10 mm between vias), and its byte lanes never fitted."""
    arrs = arrays(bd)
    out = []
    for a in arrs:
        px, py = axis_pitches(a)
        if abs(px - py) < 0.05:
            continue
        mine = {p.net for p in a.pads if p.net and net_kind(p.net) == "signal"}
        best, other = 0, None
        for b in arrs:
            if b is a:
                continue
            n = len(mine & {p.net for p in b.pads})
            if n > best:
                best, other = n, b
        if other is None or best < 8:
            continue
        dx, dy = other.centre[0] - a.centre[0], other.centre[1] - a.centre[1]
        along_x = abs(dx) >= abs(dy)
        wide_toward = py > px if along_x else px > py  # rows spaced wide = channels running toward the partner
        if not wide_toward:
            tight, wide = (py, px) if along_x else (px, py)
            out.append(("warning", f"{a.ref}'s balls are {px:g} mm apart along X and {py:g} mm along Y; {other.ref} "
                        f"({best} shared nets) lies along {'X' if along_x else 'Y'}, so every track between them "
                        f"crosses {a.ref}'s tight {tight:g} mm rows instead of running down its {wide:g} mm channels",
                        a.ref, f"rotate {a.ref} by 90 degrees so its wide channels point at {other.ref} (then re-plan "
                        "the lanes), or plan the lanes around the package"))
    return out


def lane_via_nets(bd: Board, plan: dict | None, groups: list) -> set[str]:
    """Nets whose planned layers do not include the BGA's own outer layer: every ball of theirs gets a fan-out via,
    surface rings too, so the whole lane leaves on its inner layer (v176; Antmicro's LPDDR4 boards give every DQ ball
    a via, while our surface-ring rule split each lane over F.Cu and an inner layer: 55% on the main layer)."""
    if not plan:
        return set()
    arrs = arrays(bd)
    sides = set(_array_side(bd, arrs).values())
    nets = sorted(bd.nets())
    out: set[str] = set()
    for o in plan.get("order") or []:
        g = next((x for x in groups if x.name == o.get("group")), None)
        layers = set(o.get("layers") or [])
        if g is None or not layers or layers & sides:
            continue
        out |= set(hispeed.match(nets, g.nets))
    # opt-in: on tau-zero 10L the 24 extra outer-ring vias joined RESET but took channels from the SDIO/UART nets
    # (27-31 unconnected vs 21, x2 each)
    return out | down_via_nets(bd, groups) if os.environ.get("REA_DOWN_VIAS", "0") != "0" else out


def down_via_nets(bd: Board, groups: list | None = None) -> set[str]:
    """v183 (14 Dec): signal nets of a BGA ball whose every other pad is on the far side of the board. They change
    layer anyway, so the ball takes its dog-bone via even in a surface ring, before routing fills the space between
    the balls. Tau-zero 10L: RESET (A16, to RS7/RS1/CS3 underneath) and PF2 (K1, to RS4) were outer-ring balls left to
    escape on the top; their top-layer exit was taken, and once routed nothing could fit a via between the balls
    (``route.rescue_fanout`` found all 8 such balls blocked)."""
    arrs = arrays(bd)
    if not arrs:
        return set()
    side = _array_side(bd, arrs)
    hs = {n for g in groups or [] for n in hispeed.match(sorted(bd.nets()), g.nets)}
    pads_of: dict[str, list] = {}
    for p in bd.pads:
        if p.net:
            pads_of.setdefault(p.net, []).append(p)
    out: set[str] = set()
    for a in arrs:
        top = side[a.ref]
        for b in a.pads:
            n = b.net
            if not n or n in hs or n in out or re.search(r"GND|^\+|VCC|VDD", n, re.I):
                continue
            rest = [q for q in pads_of.get(n, []) if q.ref != a.ref]
            if rest and all(q.kind != "thru_hole" and not q.on(top) for q in rest):
                out.add(n)
    return out


def fanout(pcb: str | Path, ref: str, style: str = "auto", surface_rings: int = 2, via: float | None = None,
           drill: float | None = None, nets: list[str] | None = None, stub_width: float | None = None,
           vip_fallback: bool = False, via_nets: set[str] | None = None) -> dict:
    """Place the fan-out of ``fanout_plan`` on the board (text edit of the s-expression, like ``tune``)."""
    pcb = Path(pcb)
    bd = load(pcb)
    plan = fanout_plan(bd, ref, style, surface_rings, via, drill, nets, vip_fallback, via_nets)
    w = stub_width or float(bd.rules.get("min_track_width", 0.1))
    items = [via_sexpr(v["net"], v["x"], v["y"], v["size"], v["drill"], v.get("layers", ("F.Cu", "B.Cu")),
                       v.get("micro", False)) for v in plan["vias"]]
    items += [segment_sexpr(s["net"], s["a"], s["b"], w, s["layer"]) for s in plan["stubs"]]
    insert_items(pcb, items)
    plan["added"] = {"vias": len(plan["vias"]), "stubs": len(plan["stubs"])}
    return plan


def surface_stubs(pcb: str | Path, skip_nets: set[str] | None = None, past: float = 0.35,
                  dry_run: bool = False) -> dict:
    """v183 (11 Dec): reserve the way out of every outer-ring signal ball of an area array before the bulk router runs.

    Tau-zero 10L: of the 16 signal nets left, 6 were U1's outer-row balls (A12, A14, A16, A19, G21: no via, they
    leave on the top layer) sealed by FreeRouting tracks laid along the package edge before anything reached them.
    For each such ball still bare (no copper of its net touches it), a top-layer stub runs straight out of the field
    to ``past`` mm beyond its edge, if it clears every other net's copper. Returns {"stubs": n, "skipped": [...]}."""
    from shapely.geometry import LineString, Point

    pcb = Path(pcb)
    bd = load(pcb)
    R = bd.rules
    clr = float(R.get("min_clearance", 0.1))
    hole_clr = float(R.get("min_hole_clearance", 0.25))
    w = float(R.get("min_track_width", 0.1))
    skip = skip_nets or set()
    top = bd.copper[0]
    obs = [(q.geom(), q.net) for q in bd.pads if q.on(top)]
    obs += [(LineString([t.a, t.b]).buffer(t.w / 2, 4), t.net) for t in bd.tracks if t.layer == top]
    obs += [(Point(v.x, v.y).buffer(v.size / 2, 12), v.net) for v in bd.vias]
    from shapely.strtree import STRtree

    tree = STRtree([g for g, _ in obs])
    touched = {t.net for t in bd.tracks} | {v.net for v in bd.vias}
    items, skipped, n = [], [], 0
    for a in arrays(bd):
        x0, y0, x1, y1 = a.bbox
        for p in a.pads:
            if a.ring.get(id(p)) != 0 or not p.net or p.net in skip or net_kind(p.net) != "signal":
                continue
            if p.net in touched or not p.on(top):
                continue
            d = {(-1, 0): p.x - x0, (1, 0): x1 - p.x, (0, -1): p.y - y0, (0, 1): y1 - p.y}
            (dx, dy), _ = min(d.items(), key=lambda kv: kv[1])
            e = (x0 - past if dx < 0 else x1 + past if dx > 0 else p.x,
                 y0 - past if dy < 0 else y1 + past if dy > 0 else p.y)
            seg = LineString([(p.x, p.y), e])
            g = seg.buffer(w / 2 + clr - 1e-6, 4)
            if any(obs[k][1] != p.net and g.intersects(obs[k][0]) for k in tree.query(g)) or any(
                    v.net != p.net and seg.distance(Point(v.x, v.y)) < v.drill / 2 + hole_clr + w / 2 - 1e-6
                    for v in bd.vias) or any(
                    q.drill and q.net != p.net and seg.distance(Point(q.x, q.y)) < q.drill / 2 + hole_clr + w / 2 - 1e-6
                    for q in bd.pads):
                skipped.append(f"{a.ref}.{p.num}")
                continue
            items.append(segment_sexpr(p.net, (p.x, p.y), e, w, top))
            n += 1
    if items and not dry_run:
        insert_items(pcb, items)
    return {"stubs": n, "skipped": skipped}


def plane_taps(pcb: str | Path, nets: list[str] | None = None, dry_run: bool = False,
               reach: tuple[float, ...] = (0.3, 0.45, 0.6, 0.8, 1.0, 1.3), escape_power: bool = True) -> dict:
    """v183: a via to its plane for every surface pad of a plane net (GND and the rails poured on an inner layer).

    Tau-zero after the In4 power split (7 Dec): 151 power and the GND items still unconnected were mostly decoupling
    and regulator pads with no via, so the plane under them could not reach them. For each such pad without a via of
    its net close by, try spots round the pad (8 directions, growing distance) that lie inside its net's inner-layer
    zone and clear every other net's copper on every layer (copper clearance and hole clearance, exact geometry);
    place the via and a short stub on the pad's layer. Returns {"vias": [...], "skipped": [(ref.pad, net), ...]}."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    pcb = Path(pcb)
    bd = load(pcb)
    root = sx.load(pcb)
    zones = hispeed.load_zones(root, bd.copper)
    inner = bd.copper[1:-1]
    region: dict[str, list] = {}
    for L, net, poly, rule in zones:
        if not rule and net and L in inner:
            region.setdefault(net, []).append(poly)
    want = set(hispeed.match(sorted(bd.nets()), nets)) if nets else set(region)
    regions = {n: unary_union(v).buffer(-0.3) for n, v in region.items() if n in want}
    R = bd.rules
    drill = float(R.get("min_through_hole_diameter", 0.2))
    via = max(float(R.get("min_via_diameter", 0.4)), drill + 2 * float(R.get("min_via_annular_width", 0.05)))
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    h2h = float(R.get("min_hole_to_hole", 0.25))
    w = max(float(R.get("min_track_width", 0.1)), 0.2)
    arr_refs = {a.ref for a in arrays(bd)}
    obs, onet, olay = [], [], []
    for q in bd.pads:
        obs.append(q.geom())
        onet.append(q.net)
        olay.append(None if q.kind in ("thru_hole", "np_thru_hole") else set(q.layers))
    for t in bd.tracks:
        obs.append(LineString([t.a, t.b]).buffer(t.w / 2, 4))
        onet.append(t.net)
        olay.append({t.layer})
    holes = [((v.x, v.y), v.drill) for v in bd.vias] + [((q.x, q.y), q.drill) for q in bd.pads if q.drill]
    own_holes = [(v.x, v.y, v.net) for v in bd.vias]  # a stub may end on a via of its own net
    for v in bd.vias:
        obs.append(Point(v.x, v.y).buffer(v.size / 2, 12))
        onet.append(v.net)
        olay.append(None)
    tree = STRtree(obs)
    added, skipped = [], []

    def ok_via(c: Point, net: str) -> bool:
        for (hx, hy), hd in holes:
            if math.dist((c.x, c.y), (hx, hy)) < hd / 2 + drill / 2 + h2h - 1e-6:
                return False
        for i in tree.query(c.buffer(via / 2 + max(clr, hole_clr) + 0.05)):
            if onet[int(i)] == net and net:
                continue
            d = obs[int(i)].distance(c)
            if d < via / 2 + clr - 1e-6 or d < drill / 2 + hole_clr - 1e-6:
                return False
        if any(n != net and g.distance(c) < via / 2 + clr - 1e-6 for g, n, _L in added_segs):
            return False
        return all(c.distance(Point(x, y)) >= via + clr - 1e-6 for x, y, _ in added_pts)

    def ok_stub(seg, layer: str, net: str, width: float | None = None) -> bool:
        width = width or w
        g = seg.buffer(width / 2, 4)
        for i in tree.query(g.buffer(clr)):
            k = int(i)
            if onet[k] == net and net:
                continue
            if olay[k] is not None and layer not in olay[k]:
                continue
            if obs[k].distance(seg) < width / 2 + clr - 1e-6:
                return False
        for g2, n2, L2 in added_segs:  # this pass's own stubs and vias
            if n2 != net and (L2 is None or L2 == layer) and g2.distance(seg) < width / 2 + clr - 1e-6:
                return False
        # a hole keeps the hole clearance from the stub, not just the copper clearance from its pad (7 Dec: a GND
        # stub 0.175 mm from HTX1_P's via drill against a 0.20 mm rule)
        for (hx, hy), hd in holes:
            if hd and seg.distance(Point(hx, hy)) < hd / 2 + width / 2 + hole_clr - 1e-6 and not any(
                    math.dist((hx, hy), (x, y)) < 1e-3 for x, y, n in added_pts + own_holes if n == net):
                return False
        return True

    added_pts: list = []
    added_segs: list = []  # (geometry, net, layer or None for a via) placed by this pass
    tied: list = []
    # v183 (10 Dec): a power pin of a fine-pitch part with no plane to reach also gets its stub and via first.
    # Tau-zero's PMIC (U2, 0.4 mm QFN): its +5V, +1V8 and VDD_SYS pins had no via, and the signals routed before them
    # took the only way out, between the pins (7 +5V items left unconnected).
    fine: set[int] = set()
    centre: dict[str, tuple] = {}
    if escape_power and not nets:
        rail = re.compile(r"(^|/)(\+|VDD|VCC|VBUS)|_?5V\b", re.I)
        # v183 (11 Dec): opt-in, the signal pins of fine-pitch ICs too (tau-zero 10L: the PMIC's PMU_SCK, AP_RESET_N,
        # GPO, RTCLDO were sealed in the same way its power pins had been)
        sig_too = os.environ.get("REA_FINE_ESCAPE", "0") != "0"
        touched = {t.net for t in bd.tracks} | {v.net for v in bd.vias}
        cnt: dict[str, int] = defaultdict(int)
        for q in bd.pads:
            cnt[q.net] += 1
        by_ref: dict[str, list] = defaultdict(list)
        for q in bd.pads:
            by_ref[q.ref].append(q)
        for ref, qs in by_ref.items():
            if ref in arr_refs:
                continue
            centre[ref] = (sum(q.x for q in qs) / len(qs), sum(q.y for q in qs) / len(qs))
            for q in qs:
                if (q.net and q.kind == "smd" and (rail.search(q.net) or (
                        sig_too and ref.startswith("U") and net_kind(q.net) == "signal" and q.net not in touched
                        and cnt[q.net] >= 2 and not q.net.lower().startswith("unconnected")))
                        and any(o is not q and o.net != q.net and math.dist((o.x, o.y), (q.x, q.y)) < 0.65 for o in qs)):
                    fine.add(id(q))
    for p in bd.pads:
        if (p.net not in regions and id(p) not in fine) or p.kind != "smd" or p.ref in arr_refs:
            continue
        reg = regions.get(p.net)
        pg = p.geom()
        if any(v.net == p.net and pg.distance(Point(v.x, v.y)) < 1.0 for v in bd.vias) or any(
                n == p.net and pg.distance(Point(x, y)) < 1.0 for x, y, n in added_pts):
            continue
        layer = "F.Cu" if "F.Cu" in p.layers else "B.Cu"
        ext = max(p.w, p.h) / 2
        best = None
        for reg in ([reg, None] if reg is not None and id(p) in fine else [reg]):  # its plane, else a plain escape
            if best:
                break
            if reg is None:  # a fine-pitch pin escapes straight out of its package, never in front of its neighbours
                cx, cy = centre[p.ref]
                ddx, ddy = p.x - cx, p.y - cy
                angles = [0.0 if ddx >= 0 else math.pi] if abs(ddx) >= abs(ddy) else [
                    math.pi / 2 if ddy >= 0 else -math.pi / 2]
            else:
                angles = [k * math.pi / 4 for k in range(8)]
            for r in reach:
                for a in angles:
                    c = Point(p.x + (ext + via / 2 + r) * math.cos(a), p.y + (ext + via / 2 + r) * math.sin(a))
                    if (reg is not None and not reg.contains(c)) or not ok_via(c, p.net):
                        continue
                    seg = LineString([(p.x, p.y), (c.x, c.y)])
                    sw = max(min(w, min(p.w, p.h)), float(R.get("min_track_width", 0.1))) if reg is None else w
                    if ok_stub(seg, layer, p.net, sw):
                        best = (c, seg, sw)
                        break
                if best:
                    break
        if best is None:
            # under a BGA there is no room for a via of its own: tie the pad to the nearest via of its net (a ball's
            # fan-out via), if the straight stub is clear (decoupling between via rows)
            near = sorted(((pg.distance(Point(v.x, v.y)), i) for i, v in enumerate(bd.vias) if v.net == p.net))
            tie = None
            for d, i in near[:4]:
                v = bd.vias[i]
                if d > 1.6:
                    break
                seg = LineString([(p.x, p.y), (v.x, v.y)])
                tie = next(({"net": p.net, "pad": f"{p.ref}.{p.num}", "via": (v.x, v.y), "layer": layer, "w": ww}
                            for ww in (w, float(R.get("min_track_width", 0.1))) if ok_stub(seg, layer, p.net, ww)),
                           None)
                if tie:
                    break
            if tie:
                tied.append(tie)
                added_segs.append((LineString([(p.x, p.y), tie["via"]]).buffer(tie["w"] / 2, 4), p.net, layer))
            else:
                skipped.append((f"{p.ref}.{p.num}", hispeed.bare(p.net)))
            continue
        c, seg, sw = best
        added_segs.append((seg.buffer(sw / 2, 4), p.net, layer))
        added_segs.append((c.buffer(via / 2, 12), p.net, None))
        added_pts.append((c.x, c.y, p.net))
        holes.append(((c.x, c.y), drill))
        added.append({"net": p.net, "x": round(c.x, 4), "y": round(c.y, 4), "pad": f"{p.ref}.{p.num}", "layer": layer,
                      "w": sw})
    items = []
    if not dry_run and added:
        for a in added:
            q = next(pp for pp in bd.pads if f"{pp.ref}.{pp.num}" == a["pad"])
            items.append(via_sexpr(a["net"], a["x"], a["y"], via, drill))
            items.append(segment_sexpr(a["net"], (q.x, q.y), (a["x"], a["y"]), a.get("w", w), a["layer"]))
    if not dry_run and tied:
        for a in tied:
            q = next(pp for pp in bd.pads if f"{pp.ref}.{pp.num}" == a["pad"])
            items.append(segment_sexpr(a["net"], (q.x, q.y), a["via"], a["w"], a["layer"]))
    if not dry_run and (added or tied):
        insert_items(pcb, items)
    return {"vias": added, "tied": tied, "skipped": skipped}


_FILLS = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
mm = pcbnew.ToMM
out = []
for z in b.Zones():
    if z.GetIsRuleArea() or not z.GetNetname():
        continue
    for L in z.GetLayerSet().CuStack():
        sp = z.GetFilledPolysList(L)
        for i in range(sp.OutlineCount()):
            o = sp.Outline(i)
            out.append([z.GetNetname(), b.GetLayerName(L), [(mm(o.CPoint(j).x), mm(o.CPoint(j).y)) for j in range(o.PointCount())]])
json.dump(out, open(sys.argv[2], "w"))
"""


def filled_zones(pcb: str | Path) -> list[tuple]:
    """The zones' filled islands after a refill, as ``hispeed.load_zones`` tuples (layer, net, polygon, ""): what is
    really connected, where the outline would join pieces a route has cut apart."""
    import subprocess
    import tempfile

    from shapely.geometry import Polygon

    from .route import kicad_python

    pcb = Path(pcb)
    with tempfile.TemporaryDirectory(prefix="rea-fills-") as td:
        sc, js, cp = Path(td) / "f.py", Path(td) / "f.json", Path(td) / pcb.name
        sc.write_text(_FILLS)
        cp.write_bytes(pcb.read_bytes())
        if pcb.with_suffix(".kicad_pro").exists():
            (Path(td) / (pcb.stem + ".kicad_pro")).write_bytes(pcb.with_suffix(".kicad_pro").read_bytes())
        subprocess.run([kicad_python(), str(sc), str(cp), str(js)], capture_output=True, timeout=1800)
        data = json.loads(js.read_text()) if js.exists() else []
    out = []
    for net, L, pts in data:
        if len(pts) >= 3:
            g = Polygon(pts).buffer(0)
            if not g.is_empty:
                out.append((L, net, g, ""))
    return out


def stitch_pours(pcb: str | Path, dry_run: bool = False, min_area: float = 0.5) -> dict:
    """v183: a via in every zone island that has none of its net: an outer-layer GND pour cut into pieces by routing
    is only connected if a via ties each piece to the plane (tau-zero, 7 Dec: 9 GND items left after routing, all
    B.Cu/F.Cu pour islands). Fills the zones (KiCad), then for each filled island of a plane net with no via or
    through-hole pad of its net inside, places a via at the first point (grid search from the island's centre) that
    lies inside the net's inner-layer zone and clears every other net's copper (copper and hole clearance)."""
    import subprocess
    import tempfile

    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    from .route import kicad_python

    pcb = Path(pcb)
    with tempfile.TemporaryDirectory(prefix="rea-stitch-") as td:
        sc, js = Path(td) / "f.py", Path(td) / "f.json"
        sc.write_text(_FILLS)
        cp = Path(td) / pcb.name
        cp.write_bytes(pcb.read_bytes())
        for ext in (".kicad_pro",):
            if pcb.with_suffix(ext).exists():
                (Path(td) / (pcb.stem + ext)).write_bytes(pcb.with_suffix(ext).read_bytes())
        subprocess.run([kicad_python(), str(sc), str(cp), str(js)], capture_output=True, timeout=1800)
        fills = json.loads(js.read_text()) if js.exists() else []
    bd = load(pcb)
    root = sx.load(pcb)
    inner = bd.copper[1:-1]
    region: dict[str, list] = {}
    for L, net, poly, rule in hispeed.load_zones(root, bd.copper):
        if not rule and net and L in inner:
            region.setdefault(net, []).append(poly)
    regions = {n: unary_union(v).buffer(-0.3) for n, v in region.items()}
    R = bd.rules
    drill = float(R.get("min_through_hole_diameter", 0.2))
    via = max(float(R.get("min_via_diameter", 0.4)), drill + 2 * float(R.get("min_via_annular_width", 0.05)))
    clr, hole_clr = float(R.get("min_clearance", 0.1)), float(R.get("min_hole_clearance", 0.25))
    h2h = float(R.get("min_hole_to_hole", 0.25))
    obs, onet = [], []
    for q in bd.pads:
        obs.append(q.geom())
        onet.append(q.net)
    for t in bd.tracks:
        obs.append(LineString([t.a, t.b]).buffer(t.w / 2, 4))
        onet.append(t.net)
    for v in bd.vias:
        obs.append(Point(v.x, v.y).buffer(v.size / 2, 12))
        onet.append(v.net)
    tree = STRtree(obs)
    holes = [((v.x, v.y), v.drill) for v in bd.vias] + [((q.x, q.y), q.drill) for q in bd.pads if q.drill]
    added: list[dict] = []
    skipped = 0
    for net, L, pts in fills:
        if net not in regions or len(pts) < 3:
            continue
        isl = Polygon(pts).buffer(0)
        if isl.area < min_area:
            continue
        mine = [Point(v.x, v.y) for v in bd.vias if v.net == net] + [
            Point(q.x, q.y) for q in bd.pads if q.net == net and q.kind == "thru_hole"] + [
            Point(a["x"], a["y"]) for a in added if a["net"] == net]
        if any(isl.contains(m) for m in mine):
            continue
        spot = isl.buffer(-(via / 2 + 0.02))
        if spot.is_empty:
            skipped += 1
            continue
        c = spot.representative_point()
        cands = [c]
        x0, y0, x1, y1 = spot.bounds
        k = 0.05  # islands between connector pins are under a millimetre wide
        xs = [x0 + k * i for i in range(int((x1 - x0) / k) + 1)]
        ys = [y0 + k * j for j in range(int((y1 - y0) / k) + 1)]
        cands += sorted((Point(x, y) for x in xs for y in ys), key=lambda q: q.distance(c))
        done = False
        for q in cands[:20000]:
            if not spot.contains(q) or not regions[net].contains(q):
                continue
            if any(math.dist((q.x, q.y), hp) < hd / 2 + drill / 2 + h2h - 1e-6 for hp, hd in holes):
                continue
            ok = True
            for i in tree.query(q.buffer(via / 2 + max(clr, hole_clr) + 0.05)):
                if onet[int(i)] == net:
                    continue
                d = obs[int(i)].distance(q)
                if d < via / 2 + clr - 1e-6 or d < drill / 2 + hole_clr - 1e-6:
                    ok = False
                    break
            if ok:
                added.append({"net": net, "x": round(q.x, 4), "y": round(q.y, 4), "layer": L})
                holes.append(((q.x, q.y), drill))
                obs.append(q.buffer(via / 2, 12))
                onet.append(net)
                tree = STRtree(obs)
                done = True
                break
        if not done:
            skipped += 1
    if added and not dry_run:
        insert_items(pcb, [via_sexpr(a["net"], a["x"], a["y"], via, drill) for a in added])
    return {"vias": added, "skipped": skipped}


def _new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())


def _q(net: str) -> str:
    return '"' + net.replace("\\", "\\\\").replace('"', '\\"') + '"'


def segment_sexpr(net: str, a, b, w: float, layer: str) -> str:
    return (f"(segment (start {a[0]:.4f} {a[1]:.4f}) (end {b[0]:.4f} {b[1]:.4f}) (width {w:g}) (layer \"{layer}\") "
            f"(net {_q(net)}) (uuid \"{_new_uuid()}\"))")


def via_sexpr(net: str, x: float, y: float, size: float, drill: float, layers=("F.Cu", "B.Cu"),
              micro: bool = False) -> str:
    kind = "micro " if micro else ("" if tuple(layers) == ("F.Cu", "B.Cu") else "blind ")
    return (f"(via {kind}(at {x:.4f} {y:.4f}) (size {size:g}) (drill {drill:g}) (layers \"{layers[0]}\" \"{layers[1]}\") "
            f"(net {_q(net)}) (uuid \"{_new_uuid()}\"))")


def insert_items(pcb: Path, items: list[str]) -> None:
    """Append track/via s-expressions before the board's closing parenthesis. KiCad 10 names nets on each item, so
    nothing else in the file changes; older boards (numbered net table) get the net's number."""
    text = Path(pcb).read_text()
    if not items:
        return
    root_has_table = re.search(r"\(net \d+ \"", text[:200000]) is not None
    if root_has_table:
        table = {m.group(2): m.group(1) for m in re.finditer(r"\(net (\d+) \"((?:[^\"\\]|\\.)*)\"\)", text)}

        def renum(s: str) -> str:
            m = re.search(r"\(net \"((?:[^\"\\]|\\.)*)\"\)", s)
            if m and m.group(1) in table:
                return s[:m.start()] + f"(net {table[m.group(1)]})" + s[m.end():]
            return s

        items = [renum(s) for s in items]
    end = text.rstrip().rfind(")")
    sep = "\n  " if "\n" in text[-2000:] else " "
    Path(pcb).write_text(text[:end].rstrip() + sep + sep.join(items) + "\n" + text[end:])


def _block(text: str, uid: str) -> tuple[int, int] | None:
    """Span of the top-level item (segment, arc or via) whose uuid is ``uid``."""
    i = text.find(f'(uuid "{uid}")')
    if i < 0:
        return None
    start = max(text.rfind("(segment", 0, i), text.rfind("(via", 0, i), text.rfind("(arc", 0, i))
    if start < 0:
        return None
    depth, j = 0, start
    while j < len(text):
        c = text[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return start, j + 1
        elif c == '"':
            j = text.index('"', j + 1)
        j += 1
    return None


def remove_items(pcb: Path, uuids: set[str]) -> int:
    """Remove tracks/vias by uuid (rolls back a net whose new copper fails DRC). Text spans only: the rest of the
    file is left byte for byte."""
    text = Path(pcb).read_text()
    spans = sorted((s for s in (_block(text, u) for u in uuids) if s), reverse=True)
    for st, en in spans:
        while en < len(text) and text[en] in " \t":
            en += 1
        text = text[:st] + text[en:]
    if spans:
        Path(pcb).write_text(text)
    return len(spans)


# --------------------------------------------------------------------------------------------------- quality
def _angle(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _off45(a, b, tol: float = 1.0) -> bool:
    if math.dist(a, b) < 0.02:
        return False
    r = _angle(a, b) % 45
    return min(r, 45 - r) > tol


def _chains(tracks: list[Track], joints: set[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """Polylines of one net on one layer: segments joined end to end where exactly two of them meet and nothing else
    (pad, via) is there."""
    def k(p):
        return (round(p[0], 3), round(p[1], 3))

    deg: dict = defaultdict(list)
    for i, t in enumerate(tracks):
        deg[k(t.a)].append(i)
        deg[k(t.b)].append(i)
    used, out = set(), []
    for i, t in enumerate(tracks):
        if i in used:
            continue
        used.add(i)
        line = [t.a, t.b]
        for end in (1, 0):
            while True:
                p = k(line[-1] if end else line[0])
                nxt = [j for j in deg[p] if j not in used]
                if len(deg[p]) != 2 or not nxt or p in joints:
                    break
                j = nxt[0]
                used.add(j)
                tj = tracks[j]
                q = tj.b if k(tj.a) == p else tj.a
                if end:
                    line.append(q)
                else:
                    line.insert(0, q)
        out.append(line)
    return out


def _turns(line) -> list[float]:
    """Signed turn at each interior vertex, degrees (left positive)."""
    out = []
    for a, b, c in zip(line, line[1:], line[2:], strict=False):
        if math.dist(a, b) < 1e-6 or math.dist(b, c) < 1e-6:
            continue
        t = (_angle(b, c) - _angle(a, b) + 180) % 360 - 180
        if abs(t) > 1.0:
            out.append(t)
    return out


def _seg_turns(line) -> list[tuple[float, float, float]]:
    """(turn, length before, length after) at each interior vertex."""
    out = []
    for a, b, c in zip(line, line[1:], line[2:], strict=False):
        la, lb = math.dist(a, b), math.dist(b, c)
        if la < 1e-6 or lb < 1e-6:
            continue
        t = (_angle(b, c) - _angle(a, b) + 180) % 360 - 180
        if abs(t) > 1.0:
            out.append((t, la, lb))
    return out


def _meander_length(line, w: float) -> float:
    """Length inside serpentine bumps: runs of >= 3 successive 90-degree turns in the L,L,R,R (or R,R,L,L) pattern
    of a trombone, not the L,R,L,R of a staircase."""
    st = _seg_turns(line)
    total = 0.0
    i = 0
    while i < len(st):
        j = i
        while j + 1 < len(st) and abs(abs(st[j][0]) - 90) < 5 and abs(abs(st[j + 1][0]) - 90) < 5:
            j += 1
        if j - i >= 3:
            signs = [1 if st[x][0] > 0 else -1 for x in range(i, j + 1)]
            pairs = sum(1 for x in range(len(signs) - 1) if signs[x] == signs[x + 1])
            if pairs >= (len(signs) - 1) // 2:
                total += sum(st[x][1] for x in range(i, j + 1))
        i = j + 1
    return total


def _staircases(line, short: float) -> int:
    """Runs of 3+ consecutive short segments whose turns alternate (L,R,L or R,L,R): the router's staircase."""
    st = _seg_turns(line)
    n, run = 0, 0
    for x in range(1, len(st)):
        alt = (st[x][0] > 0) != (st[x - 1][0] > 0)
        if alt and st[x][1] < short:
            run += 1
            if run == 2:
                n += 1
        else:
            run = 0
    return n


def octile(a, b) -> float:
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)


def _mst(points) -> float:
    pts = list(points)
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


@dataclass
class NetQuality:
    net: str
    length: float = 0.0
    segments: int = 0
    layers: list[str] = field(default_factory=list)
    vias: int = 0
    off45: int = 0
    acute: int = 0
    right_angles: int = 0
    staircases: int = 0
    short_segments: int = 0
    bends_per_10mm: float = 0.0
    meander_mm: float = 0.0
    detour: float | None = None
    pad_points: int = 0
    min_route: float = 0.0


def net_quality(bd: Board, net: str, arrs: list[Array] | None = None) -> NetQuality:
    arrs = arrays(bd) if arrs is None else arrs
    ts = [t for t in bd.tracks if t.net == net]
    vs = [v for v in bd.vias if v.net == net]
    pads = [p for p in bd.pads if p.net == net]
    q = NetQuality(net)
    q.length = round(sum(t.length for t in ts), 3)
    q.segments = len(ts)
    q.layers = sorted({t.layer for t in ts})
    q.vias = len(vs)
    joints = {(round(v.x, 3), round(v.y, 3)) for v in vs} | {(round(p.x, 3), round(p.y, 3)) for p in pads}
    w = min((t.w for t in ts), default=0.1)
    bends = 0
    out_len = 0.0
    for layer in q.layers:
        lt = [t for t in ts if t.layer == layer]
        for t in lt:
            mid = ((t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2)
            if in_bga(arrs, *mid):
                continue
            out_len += t.length
            if _off45(t.a, t.b):
                q.off45 += 1
            if t.length < max(2 * t.w, 0.2) and not _touches(t, joints):
                q.short_segments += 1
        for line in _chains(lt, joints):
            mid_pts = [p for p in line[1:-1] if not in_bga(arrs, *p)]
            if not mid_pts:
                continue
            for a_, b_, c_ in zip(line, line[1:], line[2:], strict=False):
                if in_bga(arrs, *b_) or math.dist(a_, b_) < 1e-6 or math.dist(b_, c_) < 1e-6:
                    continue  # turns inside the ball field are the breakout's, not the route's
                turn = (_angle(b_, c_) - _angle(a_, b_) + 180) % 360 - 180
                if abs(turn) <= 1.0:
                    continue
                bends += 1
                if abs(turn) > 91:
                    q.acute += 1
                elif abs(abs(turn) - 90) < 1:
                    q.right_angles += 1
            q.staircases += _staircases(line, short=1.0)
            q.meander_mm += _meander_length(line, w)
    q.meander_mm = round(q.meander_mm, 2)
    q.bends_per_10mm = round(bends / max(out_len, 1.0) * 10, 2)
    q.pad_points = len(pads)
    q.min_route = round(_mst([(p.x, p.y) for p in _distinct(pads)]), 3)
    if q.min_route > 1.0 and q.length > 0:
        q.detour = round((q.length - q.meander_mm) / q.min_route, 3)
    return q


def _distinct(pads: list[Pad]) -> list[Pad]:
    """One pad per footprint position (a part's several pads on one net count as one point of the route)."""
    seen, out = set(), []
    for p in pads:
        k = (p.ref, round(p.x, 1), round(p.y, 1))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _touches(t: Track, joints) -> bool:
    return (round(t.a[0], 3), round(t.a[1], 3)) in joints or (round(t.b[0], 3), round(t.b[1], 3)) in joints


def pair_quality(bd: Board, p: str, n: str, gap_rule: float | None = None, arrs=None) -> dict:
    """How a P/N pair is routed together: the share of its length where both halves run on the same layer within
    twice the planned gap of each other (coupled), the layers each half uses, and the skew."""
    from shapely.geometry import LineString
    from shapely.ops import unary_union

    arrs = arrays(bd) if arrs is None else arrs
    tp = [t for t in bd.tracks if t.net == p]
    tn = [t for t in bd.tracks if t.net == n]
    lp, ln = sum(t.length for t in tp), sum(t.length for t in tn)
    out = {"p": p, "n": n, "layers_p": sorted({t.layer for t in tp}), "layers_n": sorted({t.layer for t in tn}),
           "skew_mm": round(abs(lp - ln), 3), "coupled": None}
    if not tp or not tn:
        return out
    w = min(t.w for t in tp + tn)
    gap = gap_rule or max(w, 0.1)
    reach = w + 2 * gap  # centre-to-centre distance still counted as coupled
    total = coupled = 0.0
    for layer in out["layers_p"]:
        other = [LineString([t.a, t.b]) for t in tn if t.layer == layer]
        og = unary_union(other) if other else None
        for t in (x for x in tp if x.layer == layer):
            steps = max(1, int(t.length / 0.25))
            for i in range(steps):
                f = (i + 0.5) / steps
                pt = (t.a[0] + f * (t.b[0] - t.a[0]), t.a[1] + f * (t.b[1] - t.a[1]))
                if in_bga(arrs, *pt):
                    continue
                total += t.length / steps
                if og is not None:
                    from shapely.geometry import Point

                    if og.distance(Point(pt)) <= reach:
                        coupled += t.length / steps
    out["coupled"] = round(coupled / total, 3) if total > 0.5 else None
    return out


NECK_ZONE_MARGIN = 1.0  # mm round a ball field's bounding box: breakout and neck-down copper (v176)


def neck_zone(arrs: list[Array], margin: float = NECK_ZONE_MARGIN):
    """``in_zone(x, y)``: inside an area-array part's bounding box grown by ``margin``. Escape copper there is the
    breakout's (necked, dense), not the route's. A box, not the balls' union: an LPDDR4's empty middle is part of it,
    so a route crossing the package necks once and widens once (v176)."""
    from shapely.geometry import Point, box
    from shapely.ops import unary_union
    from shapely.prepared import prep

    if not arrs:
        return lambda x, y: False
    u = unary_union([box(*a.bbox).buffer(margin, join_style=2) for a in arrs])
    z = prep(u.buffer(1.0, join_style=2).buffer(-1.0, join_style=2))  # v178: gaps under 2 mm between fields close
    return lambda x, y: z.contains(Point(x, y))


def _is_pair_group(g, members: list[str]) -> bool:
    prs, lone = hispeed.pairs(members)
    return g.kind == "diff_pairs" or (bool(prs) and not lone)


def quality(bd: Board, groups: list) -> dict:
    """Route-quality numbers for every high-speed group (v176: ``routing_metrics``, calibrated on Antmicro's boards).
    Per net: odd-angle length, acute bends, staircases, hairpins, teeth, width jumps, detour (meanders removed),
    meander structure. Per group: main-layer share, via spread, and for pairs the share of each half's length that
    runs beside its partner (within 3 W)."""
    from . import routing_metrics as rm

    arrs = arrays(bd)
    zone = neck_zone(arrs)
    nets = sorted(bd.nets())
    out = {"groups": {}, "board": {}}
    for g in groups:
        members = hispeed.match(nets, g.nets)
        is_pairs = _is_pair_group(g, members)
        gq = {"kind": g.kind, "nets": {}, "pairs": [], "is_pairs": is_pairs}
        for m in members:
            gq["nets"][m] = rm.net_metrics(bd, m, zone).__dict__
        routed = [m for m in members if gq["nets"][m]["length"] > 0.3]
        if is_pairs:
            prs, _ = hispeed.pairs(members)
            for pp, nn in prs:
                if pp not in routed or nn not in routed:
                    continue
                sp = rm.spacing(bd, [pp, nn], zone)
                lp, ln = gq["nets"][pp]["length"], gq["nets"][nn]["length"]
                gq["pairs"].append({"p": pp, "n": nn, "skew_mm": round(abs(lp - ln), 3),
                                    "layers_p": sorted(gq["nets"][pp]["layers"]),
                                    "layers_n": sorted(gq["nets"][nn]["layers"]),
                                    "coupled": min((sp.get(x) or {}).get("share_mate_3w", 0.0) for x in (pp, nn))
                                    if sp else None})
        vias = [gq["nets"][m]["vias"] for m in routed]
        gq["via_spread"] = (max(vias) - min(vias)) if vias else 0
        lay = Counter()
        for m in routed:
            for L, v in gq["nets"][m]["layers"].items():
                lay[L] += v
        tot = sum(lay.values())
        gq["main_layer"] = lay.most_common(1)[0][0] if lay else None
        gq["main_layer_share"] = round(lay.most_common(1)[0][1] / tot, 3) if tot else None
        gq["routed"] = len(routed)
        out["groups"][g.name] = gq
    tot = Counter()
    from . import routing_metrics as rm2

    for t in bd.tracks:
        mid = ((t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2)
        if zone(*mid):
            continue
        tot["segments"] += 1
        tot["length"] += t.length
        if rm2.off_octilinear(t):
            tot["off45"] += 1
            tot["off45_mm"] += t.length
    out["board"] = {k: round(v, 2) for k, v in tot.items()}
    return out


# thresholds (v176): calibrated so every net of Antmicro's lpddr4-testbed, lpddr4-test-board, rdimm-ddr4-tester and
# jetson-orin-baseboard passes, and our autorouted RK3588, tau-zero's studio board and our router on the stripped
# testbed fail (study: /media/NG/hs-routing-2026-12-04/reference, EXPERIMENTS.md v176)
OFF45_MAX_SHARE = 0.02  # good boards: 0% on every net; autorouted: up to 81%
HS_WARN_DETOUR = 1.6  # good: <= 1.35 on DDR, up to 1.93 on PCIe around a placement obstacle
HS_MAX_DETOUR = 2.5  # ours: 2.0-2.3 on loops round the DRAM
MAX_WIDTH_JUMPS = 2  # good: 0-2 per net; ours: up to 6 (neck, widen, neck...)
PAIR_MIN_COUPLED = 0.5  # share of each half beside its partner (3 W): good 0.6-1.0, ours 0-0.3
PAIR_WARN_COUPLED = 0.7
GROUP_MIN_LAYER_SHARE = 0.7  # a lane on its main layer: good 0.73-1.0, ours 0.32-0.66
GROUP_MAX_VIA_SPREAD = 1  # good: equal via counts; ours: 0-4 in one lane


def quality_findings(q: dict, groups: list) -> list[tuple[str, str, str, str]]:
    """(severity, message, where, fix) from ``quality``."""
    out = []
    by = {g.name: g for g in groups}
    for name, gq in q["groups"].items():
        g = by.get(name)
        routed = {n: d for n, d in gq["nets"].items() if d["length"] > 0.3}
        img = f" (picture: build/rea/routing/{name}.png)"
        for n, d in routed.items():
            b = hispeed.bare(n)
            if d["off45_mm"] > OFF45_MAX_SHARE * max(d["out_length"], 1.0):
                out.append(("error", f"{b}: {d['off45_mm']:.1f} mm in {d['off45']} segments at angles other than "
                            f"0/45/90 degrees{img}", name, "re-route it with `rea-hw hs-route` (octilinear; arcs are "
                            "fine) or straighten the run"))
            if d["acute"]:
                out.append(("error", f"{b}: {d['acute']} acute bends (sharper than 90 degrees){img}", name,
                            "re-route with two 45-degree bends or an arc instead"))
            if d["teeth"]:
                out.append(("error", f"{b}: {d['teeth']} isolated tall bumps (a single U-turn taller than 15 W acts "
                            f"as a stub){img}", name, "tune with a serpentine of several small bumps in the lane's "
                            "tuning zone (`length-tune` skill), not one tall tooth"))
            if d["hairpins"]:
                out.append(("error", f"{b}: {d['hairpins']} hairpins (the track turns back on itself outside a "
                            f"serpentine){img}", name, "rip it up (`rea-hw unroute --nets`) and route it again"))
            if d["width_jumps"] > MAX_WIDTH_JUMPS:
                out.append(("error", f"{b}: the width changes {d['width_jumps']} times outside the ball field (neck "
                            f"down once inside it, widen once at its edge){img}", name,
                            "re-route it in one width outside the ball field"))
            if d["staircases"]:
                out.append(("warning", f"{b}: {d['staircases']} staircase runs (3+ short segments turning "
                            "left/right/left)", name, ""))
            if d["detour"] and d["detour"] > HS_MAX_DETOUR:
                out.append(("error", f"{b}: routed length is {d['detour']}x the shortest octilinear path (meanders "
                            f"excluded; at most {HS_MAX_DETOUR:g}): it loops or wanders{img}", name,
                            "rip it up and route it on its planned layer along the direct corridor"))
            elif d["detour"] and d["detour"] > HS_WARN_DETOUR:
                out.append(("warning", f"{b}: routed length is {d['detour']}x the shortest octilinear path "
                            "(meanders excluded)", name, ""))
            # v178: a net to three or more balls (CA, CK and CKE to both DRAM channels) has a fan-out via at each
            # extra ball; the group's limit is per two-ended path (run 4: 12 of 22 via errors were these, 0 extra vias)
            allowed = None if g is None or g.max_vias is None else g.max_vias + max(0, d["pad_points"] - 2)
            if allowed is not None and d["vias"] > allowed:
                out.append(("error", f"{b}: {d['vias']} vias (the group allows {allowed} for its {d['pad_points']} "
                            f"ends){img}", name, "route it on its planned layer from fan-out via to fan-out via, "
                            "without extra layer changes"))
        if len(routed) >= 2 and gq["via_spread"] > GROUP_MAX_VIA_SPREAD:
            out.append(("error", f"via counts differ by {gq['via_spread']} inside the group: every net of a lane takes "
                        f"the same layer changes{img}", name, "route the lane's nets the same way (same layers, same "
                        "via count)"))
        elif len(routed) >= 2 and gq["via_spread"]:
            out.append(("warning", f"via counts differ by {gq['via_spread']} inside the group", name, ""))
        if gq["main_layer_share"] is not None and len(routed) >= 3 and not gq.get("is_pairs") \
                and gq["main_layer_share"] < GROUP_MIN_LAYER_SHARE:
            out.append(("error", f"only {gq['main_layer_share']:.0%} of the group's copper is on its main layer "
                        f"{gq['main_layer']} (a byte lane or bus runs on one layer, apart from its breakout){img}",
                        name, "rip up the nets that left the layer and route them on it"))
        for pq in gq["pairs"]:
            b = f"{hispeed.bare(pq['p'])}/{hispeed.bare(pq['n'])}"
            if pq["layers_p"] != pq["layers_n"]:
                out.append(("error", f"{b}: the halves run on different layers ({','.join(pq['layers_p'])} vs "
                            f"{','.join(pq['layers_n'])}){img}", name,
                            "route the pair together: `rea-hw hs-route --nets <P>,<N>` routes both as one pair"))
            c = pq["coupled"]
            if c is not None and c < PAIR_MIN_COUPLED:
                out.append(("error", f"{b}: the halves run side by side for only {c:.0%} of their length outside the "
                            f"ball field (at least {PAIR_MIN_COUPLED:.0%}){img}", name,
                            "route the pair together with `rea-hw hs-route`"))
            elif c is not None and c < PAIR_WARN_COUPLED:
                out.append(("warning", f"{b}: the halves run side by side for {c:.0%} of their length", name, ""))
    return out


# --------------------------------------------------------------------------------------------------- plan
def plan_path(ws: Path, board: str = "main") -> Path:
    return Path(ws) / "rea" / (PLAN_FILE if board == "main" else f"routing-plan-{board}.yaml")


def mst_octile_pads(bd: Board, nets: list[str]) -> float:
    """Sum over ``nets`` of each net's shortest octilinear tree through its pads: a lane's routed length, roughly."""
    from .routing_metrics import mst_octile

    want = set(hispeed.match(sorted(bd.nets()), nets))
    by = defaultdict(list)
    for p in bd.pads:
        if p.net in want:
            by[p.net].append((p.x, p.y))
    return sum(mst_octile(v) for v in by.values())


def deep_balls(bd: Board, nets: list[str], surface_rings: dict[str, int] | int = 2,
               arrs: list | None = None) -> list[tuple[str, str, str]]:
    """(ref, ball, net) of the group's BGA balls that cannot escape on the BGA's own outer layer: balls deeper than the
    surface rings (they leave through their fan-out via), and the surface-ring half of a pair whose other half is
    deep (fan-out gives both halves a via). v176: the drafted plan put tau-zero's BYTE1 on F.Cu only while its SoC
    balls were rings 3-4, so hs-route could never reach them ("cannot be reached on F.Cu", 32 of 44 failures)."""
    arrs = arrays(bd) if arrs is None else arrs
    want = set(hispeed.match(sorted(bd.nets()), nets))
    out = []
    for a in arrs:
        sr = surface_rings.get(a.ref, 2) if isinstance(surface_rings, dict) else surface_rings
        deep = {p.net for p in a.pads if p.net and a.ring[id(p)] >= sr}
        pp, _ = hispeed.pairs(sorted({p.net for p in a.pads if p.net}))
        partner = {x: y for x, y in pp} | {y: x for x, y in pp}
        for p in a.pads:
            if p.net in want and (a.ring[id(p)] >= sr or partner.get(p.net) in deep):
                out.append((a.ref, p.num, p.net))
    return out


def _array_side(bd: Board, arrs: list) -> dict[str, str]:
    """The outer copper layer each BGA's balls sit on."""
    return {a.ref: (bd.copper[0] if any(p.on(bd.copper[0]) for p in a.pads) else bd.copper[-1]) for a in arrs}


def _group_box(bd: Board, nets: list[str], arrs: list):
    want = set(hispeed.match(sorted(bd.nets()), nets))
    pts = [(p.x, p.y) for a in arrs for p in a.pads if p.net in want]
    if not pts:
        return None
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    return min(xs), min(ys), max(xs), max(ys)


def draft_plan(bd: Board, groups: list, board: str = "main") -> dict:
    """A first routing plan from the board itself: the stackup roles, every BGA's escape, one entry per high-speed
    group with a layer next to a ground plane, in the order a layout engineer routes them. The agent reviews it,
    fixes what the board's real constraints need, and keeps ``done`` up to date."""
    planes = plane_layers(bd)
    sig = [L for L in bd.copper if L not in planes]

    def adjacent_plane(L):
        i = bd.copper.index(L)
        return [bd.copper[j] for j in (i - 1, i + 1) if 0 <= j < len(bd.copper) and bd.copper[j] in planes]

    good = [L for L in sig if adjacent_plane(L)]
    esc = escape(bd, groups)
    order = []

    def rank(g):
        n = g.name.upper()
        if "CK" in n and "CKE" not in n:
            return 0
        if any(k in n for k in ("CA", "CMD", "ADDR", "CS", "CKE", "CTRL")):
            return 1
        if "DQS" in n or "BYTE" in n or "DQ" in n:
            return 2
        if "HDMI" in n or "TMDS" in n or "PCIE" in n or "MIPI" in n or "DSI" in n or "CSI" in n:
            return 3
        if "USB" in n:
            return 4
        return 5

    inner_good = [L for L in good if L not in (bd.copper[0], bd.copper[-1])]
    outer_good = [L for L in good if L in (bd.copper[0], bd.copper[-1])]
    # DDR: command/clock on one inner layer, byte lanes spread over the others (one lane per layer where possible,
    # each DQS pair on its lane's layer); fast serial pairs on an outer layer over ground (playbook section 2)
    cmd_layer = inner_good[-1] if len(inner_good) > 1 else (inner_good or outer_good or sig or ["F.Cu"])[0]
    lane_layers = [L for L in inner_good if L != cmd_layer] + outer_good or [cmd_layer]

    def lane_of(name: str):
        m = re.search(r"(?:BYTE|DQS|LANE|DQ)_?(\d+)", name.upper())
        return int(m.group(1)) if m else None

    lanes = sorted({x for g in groups if rank(g) == 2 and (x := lane_of(g.name)) is not None})
    # v176: a lane goes on a layer all its balls can reach (a lane with a ball below the surface rings never gets the
    # BGA's own outer layer), and lanes that share a layer should not overlap on the board.
    arrs = arrays(bd)
    side = set(_array_side(bd, arrs).values())
    lane_nets = defaultdict(list)
    for g in groups:
        if rank(g) == 2 and lane_of(g.name) is not None:
            lane_nets[lane_of(g.name)] += list(g.nets)
    lane_layer: dict[int, str] = {}
    boxes: dict[int, tuple | None] = {}

    def overlap(b1, b2) -> float:
        if not b1 or not b2:
            return 0.0
        w = min(b1[2], b2[2]) - max(b1[0], b2[0])
        h = min(b1[3], b2[3]) - max(b1[1], b2[1])
        return max(w, 0.0) * max(h, 0.0)

    # The longest lanes (those that cross under the far package) choose first and take the inner layers; a layer
    # holds at most its share of lanes, and lanes that overlap on the board do not share one. On tau-zero this puts
    # the two far-side bytes on In2 and the two near-side bytes on B.Cu, which routed 34 nets against 27-29 for a
    # count-balanced assignment (bench F1 vs T0/T1, 5 Dec).
    est = {x: mst_octile_pads(bd, lane_nets[x]) for x in lanes}
    cap = -(-len(lanes) // max(1, len(lane_layers)))
    for x in sorted(lanes, key=lambda y: -est[y]):
        boxes[x] = _group_box(bd, lane_nets[x], arrs)
        deep = bool(deep_balls(bd, lane_nets[x], 2, arrs))
        cands = [L for L in lane_layers if not (deep and L in side)] or lane_layers
        lane_layer[x] = min(cands, key=lambda L: (
            sum(overlap(boxes[x], boxes[y]) for y, M in lane_layer.items() if M == L) > 0.01,
            sum(1 for y, M in lane_layer.items() if M == L) >= cap,
            cands.index(L)))
    for g in sorted(groups, key=lambda g: (rank(g), lane_of(g.name) or 0, "DQS" not in g.name.upper())):
        r = rank(g)
        if r <= 1:
            layer, why = cmd_layer, "DDR clock and command on one layer next to a ground plane"
        elif r == 2:
            layer = lane_layer.get(lane_of(g.name), lane_layers[0])
            why = "a whole byte lane (DQ, DM and its DQS pair) on one layer next to a ground plane"
        else:
            layer = (outer_good or good or sig or ["F.Cu"])[0]
            why = "differential pairs on an outer layer over ground, no vias"
        layers = [layer]
        if r > 2 and layer in side and deep_balls(bd, list(g.nets), 2, arrs):
            other = [L for L in outer_good + inner_good if L not in side]
            if other:
                layers.append(other[0])
                why += f"; some balls are below the surface rings, so it breaks out through their vias to {other[0]}"
        if r >= 3 and cmd_layer in inner_good and cmd_layer not in layers and len(sig) >= 6:
            # v183 (11 Dec): tau-zero 10L: USB0/USB3 planned on F.Cu/B.Cu only were walled in at the SoC and the
            # USB-C connector, where both outer layers are full. The command bus layer is free away from the
            # memory corridor, and a stripline next to a plane suits a USB 2.0 / TMDS pair as well
            layers.append(cmd_layer)
            why += f"; {cmd_layer} (the command bus layer, used only between the SoC and the DRAM) where the outer layers are full"
        breakout = [] if bd.copper[0] in layers else [bd.copper[0]]  # parts and balls sit on top: escape there
        order.append({"group": g.name, "layers": layers, "escape_layers": breakout, "why": why})
    roles = {L: ("plane" if L in planes else "signal") for L in bd.copper}
    return {
        "board": board,
        "stackup": {L: {"role": roles[L], "reference": adjacent_plane(L)} for L in bd.copper},
        # v183 (11 Dec): with two inner signal layers to spare, only the outer ring escapes on top and ring 2 takes
        # vias too: tau-zero 10L, signal links left 32-36 -> 23-25 over three runs (ring 2's top-layer channels between
        # ring-1 balls were the ones the other nets' fan-out vias and tracks closed)
        "escape": [{"ref": a["ref"], "pitch": a["pitch"], "style": "dogbone" if a["dog_bone_fits"] else "vip",
                    "surface_rings": 1 if (a.get("escape_headroom") or 0) >= 2 else 2, "via": a["via"]}
                   for a in esc["arrays"]],
        "problems": esc["problems"],
        "order": order,
        "steps": {s: {"done": False, "note": STEP_TEXT[s]} for s in STEPS},
        "orientation": {},
        "notes": ["Edit this plan before routing: it is the contract the gates check (each group stays on its "
                  "layers; steps are done in order). Keep In2/In3 orthogonal when both carry signals."],
    }


def load_plan(ws: Path, board: str = "main") -> dict | None:
    p = plan_path(ws, board)
    if not p.exists():
        return None
    return yaml.safe_load(p.read_text()) or {}


def check_plan(plan: dict | None, bd: Board, groups: list) -> list[tuple[str, str, str, str]]:
    """(severity, message, where, fix): the plan is complete and sane, and the board follows it."""
    out = []
    if not groups:
        return out
    if plan is None:
        return [("error", "no routing plan: write rea/routing-plan.yaml before routing high-speed nets", "",
                 "run `rea-hw routing-plan <board>.kicad_pcb --write`, then review and edit it")]
    order = plan.get("order") or []
    named = {o.get("group") for o in order}
    for g in groups:
        if g.name not in named:
            out.append(("error", f"the plan does not route group {g.name}", "order", "add it to `order`"))
    planes = set(plane_layers(bd))
    steps = plan.get("steps") or {}
    done_flags = [bool((steps.get(s) or {}).get("done")) for s in STEPS]
    for i, s in enumerate(STEPS):
        if done_flags[i] and not all(done_flags[:i]):
            first = STEPS[done_flags.index(False)]
            out.append(("error", f"step '{s}' is marked done before '{first}'", "steps",
                        "work in the plan's order (a layout engineer routes planes, fan-out and critical nets before "
                        "the rest)"))
            break
    if (steps.get("planes") or {}).get("done") and not planes:
        out.append(("error", "step 'planes' is done but no layer carries a plane zone", "steps", "pour the planes"))
    arrs = arrays(bd)
    decided = plan.get("orientation") or {}
    for sev, msg, where, fix in orientation_findings(bd):
        # v178: a decision, not a hint. Run 4's agent never mentioned the v176 warning (or the owner's note about it).
        # A warning, not a decision the gate forces: on tau-zero, rotating UD1 routed fewer nets with hs-route
        # (25-27 vs 32, bench 5 Dec), because the corridor between the packages, not the DRAM's channels, is full.
        note = f" (plan: {str(decided[where])[:160]})" if decided.get(where) else ""
        out.append(("warning", msg + note, where, fix))
    side = _array_side(bd, arrs)
    rings = {e.get("ref"): int(e.get("surface_rings", 2)) for e in (plan.get("escape") or []) if e.get("ref")}
    for o in order:
        name = o.get("group")
        g = next((x for x in groups if x.name == name), None)
        if g is None:
            continue
        allowed = set(o.get("layers") or []) | set(o.get("escape_layers") or [])
        main = set(o.get("layers") or [])
        stuck = [(ref, ball, n) for ref, ball, n in deep_balls(bd, list(g.nets), rings, arrs) if main <= {side[ref]}]
        if main and stuck:
            show = ", ".join(f"{hispeed.bare(n)} ({ref} {ball})" for ref, ball, n in stuck[:6])
            out.append(("error", f"{name} is planned only on {', '.join(sorted(main))}, but {len(stuck)} of its balls are "
                        f"below the surface rings and leave through a fan-out via, so they cannot reach that layer: "
                        f"{show}", name, "plan this group on an inner layer or the far outer layer (its vias reach "
                        "every layer), or move those signals to surface balls"))
        for L in o.get("layers") or []:
            if L not in bd.copper:
                out.append(("error", f"{name}: layer {L} is not on this board", "order", ""))
            elif L in planes:
                out.append(("error", f"{name}: {L} is a plane layer", "order", "route signals on signal layers"))
            else:
                i = bd.copper.index(L)
                refs = [bd.copper[j] for j in (i - 1, i + 1) if 0 <= j < len(bd.copper)]
                if not any(r in planes for r in refs):
                    out.append(("warning", f"{name}: {L} has no plane next to it (no return path under the tracks)",
                                "order", "pick a layer next to a ground plane"))
        if not allowed:
            continue
        for n in hispeed.match(sorted(bd.nets()), g.nets):
            off = 0.0
            for t in bd.tracks:
                if t.net != n or t.layer in allowed:
                    continue
                mid = ((t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2)
                if not in_bga(arrs, *mid):
                    off += t.length
            if off > 0.5:
                out.append(("error", f"{hispeed.bare(n)} has {off:.1f} mm on layers the plan does not give "
                            f"{name} ({', '.join(sorted(allowed))})", name,
                            "rip it up and route it on its planned layer, or change the plan (with a reason)"))
    return out


def plan_progress(plan: dict | None) -> str:
    """The first step not done ("" when all are)."""
    if not plan:
        return "plan"
    steps = plan.get("steps") or {}
    return next((s for s in STEPS if not (steps.get(s) or {}).get("done")), "")


def hs_routed(bd: Board, groups: list) -> tuple[int, int]:
    """(routed, total) high-speed nets. A net counts as routed when all its pads are one connected piece of copper.

    v183: connectivity, not copper length. v174 counted copper beyond the fan-out stubs, so a board with exact
    breakout escapes on every ball read as 72 of 75 nets routed while KiCad found all 73 of them open (bench, 7 Dec)."""
    from .hsroute import islands

    nets = sorted(bd.nets())
    members = sorted({n for g in groups for n in hispeed.match(nets, g.nets)})
    return sum(1 for m in members if len(islands(bd, m)) == 1), len(members)
