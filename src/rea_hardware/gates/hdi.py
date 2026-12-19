"""JLCPCB first-order geometry screens. All dimensions in mm.

Source: https://jlcpcb.com/pcb-impedance-calculator (10L HDI, 1.6 mm)
and help/article/{hdi-pcb-capabilities-faq,via-in-pad-pofv-guide}.
A stack match checks dimensions only. CAM and assembly need separate evidence.
"""
from math import cos, hypot, radians, sin
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely import LineString, Point, STRtree


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stack: Literal["JLCH10161HN1-1078", "JLCH101611N1-1078", "JLCH101611N1-1078D"]
    front_bgas: dict[str, int] = Field(min_length=1)


def dimensions(stack):
    """Calculator gap and copper thicknesses in mm. No laminate Dk is implied."""
    outer, core, pp, center, inner = {
        "JLCH10161HN1-1078": (.0784, .25, .0708, .0708, .0152),
        "JLCH101611N1-1078": (.071, .2, .074, .178, .030),
        # Three plies per prepreg separation, 71 + 104 + 71 µm.
        "JLCH101611N1-1078D": (.071, .10, .246, .246, .030),
    }[stack]
    return [outer, core, pp, core, center, core, pp, core, outer], [.035] + [inner]*8 + [.035]


def screen(board, profile, res):
    expected, weights = dimensions(profile.stack)
    _blind_clearance(board, res)
    _plated_slots(board, res)
    _slot_rings(board, res)
    gaps = [g for g, _ in board.stack.gaps]
    copper = [board.stack.cu_t.get(layer) for layer in board.copper]
    res.metrics.update(stack=profile.stack, gaps_mm=gaps, expected_mm=expected, copper_mm=copper)
    if gaps != expected or copper != weights:
        res.error("Stack dimensions differ from calculator", profile.stack)
    pads = [p for p in board.pads if p.kind == "smd" and p.on("F.Cu")]
    tree = STRtree([p.geom() for p in pads])
    drill_edges(board, pads, tree, res)
    undersized = []
    covered = []
    for v in board.vias:
        point = Point(v.x, v.y)
        through = v.layers == ("F.Cu", "B.Cu")
        land = [pads[i] for i in tree.query(point, predicate="intersects")]
        if through:
            bad = v.drill < .15 or v.size + 1e-8 < v.drill + .10
            if land and v.size + 1e-8 < v.drill + .15:
                # Separate nominal land support from independent via annulus.
                # Complex/rounded pads require a plotted-copper review.
                def radius(p):
                    if p.shape == "circle":
                        return p.w/2 - point.distance(Point(p.x, p.y))
                    if p.shape == "rect":
                        return point.distance(p.geom().boundary)
                    return 0

                supported = any(p.net == v.net and radius(p) + 1e-8 >= v.drill/2 + .075 for p in land)
                target = covered if supported else undersized
                target.append([v.uuid, sorted(p.ref + "." + p.num for p in land)])
        else:
            bad = (v.layers != ("F.Cu", "In1.Cu") or not .075 <= v.drill <= .125
                   or v.drill <= expected[0] or v.size + 1e-8 < v.drill + .15)
        if bad:
            res.error("Outside front-only first-order drill profile", v.uuid)
    res.metrics["filled_land_review"] = undersized
    res.metrics["host_land_support"] = covered
    if undersized:
        res.error(f"{len(undersized)} in-pad via diameters below drill + 0.15 mm. Review merged copper and mask")
    tracks = [t for t in board.tracks if t.layer == "F.Cu"]
    lines = [LineString([t.a, t.b]) for t in tracks]
    tree = STRtree(lines)
    risk = {}
    max_width = max((t.w for t in tracks), default=0) / 2
    for ref, count in profile.front_bgas.items():
        balls = [p for p in pads if p.ref == ref]
        if count <= 0 or len(balls) != count or any(p.shape != "circle" for p in balls):
            res.error("Missing or unexpected BGA geometry", ref)
            continue
        for p in balls:
            pt = Point(p.x, p.y)
            gap = min((pt.distance(lines[i]) - (p.w + tracks[i].w)/2
                       for i in tree.query(pt, predicate="dwithin", distance=p.w/2 + .1 + max_width)
                       if not p.net or tracks[i].net != p.net), default=1)
            if gap < .1 - 1e-8:
                risk[f"{ref}.{p.num}"] = round(gap, 7)
    res.metrics["bga_trace_gap_mm"] = risk
    if risk:
        res.error(f"[heuristic] {len(risk)} BGA lands below project trace gap 0.10 mm")


def _blind_clearance(board, res):
    """Screen laser holes against the outline and all vias on this front-only profile."""
    minima = {}
    blind = ("F.Cu", "In1.Cu")
    for i, v in enumerate(board.vias):
        if v.layers != blind:
            continue
        pt = Point(v.x, v.y)
        edge = pt.distance(board.outline.boundary) - v.drill / 2
        minima["edge"] = min(edge, minima.get("edge", edge))
        if not board.outline.covers(pt) or edge < .35 - 1e-8:
            res.error("Blind hole violates 0.35 mm routed edge allowance", v.uuid)
        for j, u in enumerate(board.vias):
            if u.layers == blind and j <= i:
                continue
            same = bool(v.net) and v.net == u.net
            label, limit = ("same_net", .13) if same else ("different_net", .24)
            gap = hypot(v.x - u.x, v.y - u.y) - (v.drill + u.drill) / 2
            minima[label] = min(gap, minima.get(label, gap))
            if gap < limit - 1e-8:
                res.error(f"Blind via hole spacing {gap:.4f} below {limit} mm", f"{v.uuid}/{u.uuid}")
    res.metrics["blind_clearance_mm"] = {k: round(x, 6) for k, x in minima.items()}


def _plated_slots(board, res):
    """JLC multilayer plated slots, https://jlcpcb.com/capabilities/Capabilities?type=1."""
    slots = []
    for p in board.pads:
        if p.kind != "thru_hole" or not p.slot_length:
            continue
        slots.append({"pad": f"{p.ref}.{p.num}", "width_mm": p.drill, "length_mm": p.slot_length})
        if p.drill < .35 or p.slot_length + 1e-9 < 2*p.drill:
            res.error(f"Plated slot {p.drill:g} x {p.slot_length:g} mm outside JLC guidance",
                      f"{p.ref}.{p.num}", "Check tab fit, minimum 0.35 mm width and length at least twice width")
    res.metrics["plated_slots"] = slots


def _slot_rings(board, res):
    """JLCPCB PTH annular ring, multilayer 1 oz, https://jlcpcb.com/capabilities/Capabilities?type=1.

    A slot is the union of drill discs along its centre line. A concentric
    oval, round or rectangular land is convex, so the worst inset is at one
    of that line's two endpoints. Rotation of the entire pad cancels out.
    """
    rings = []
    for p in board.pads:
        if p.kind != "thru_hole" or not p.slot_length:
            continue
        key = f"{p.ref}.{p.num}"
        try:
            p.slot_centerline()  # require supported registration
        except ValueError as exc:
            res.error(str(exc), key)
            continue
        if p.shape not in {"rect", "oval", "circle"} or (p.shape == "circle" and p.w != p.h):
            res.error("Unsupported plated-slot land shape", key)
            continue
        # Swapped drill and land axes must not appear to have a healthy ring.
        along, across = (p.w, p.h) if p.slot_axis == "x" else (p.h, p.w)
        side = (across - p.drill) / 2
        end = (along - p.slot_length) / 2
        ring = min(side, end)
        rings.append(dict(pad=key, drill_axis=p.slot_axis, end_mm=round(end, 7),
                          side_mm=round(side, 7), minimum_mm=round(ring, 7)))
        if ring + 1e-8 < .15:
            res.error(f"[requirement] {ring:.4f} mm plated slot ring below 0.15 mm minimum", key)
        elif ring + 1e-8 < .20:
            res.warn(f"[recommendation] {ring:.4f} mm plated slot ring below 0.20 mm target", key)
    res.metrics["plated_slot_rings"] = rings


def _inside(p, v):
    """Signed distance to nominal copper boundary, positive inside the land."""
    dx, dy = v.x - p.x, v.y - p.y
    if p.shape == "circle":
        return p.w/2 - hypot(dx, dy)
    if p.shape in ("rect", "roundrect", "oval"):
        ratio = .5 if p.shape == "oval" else 0 if p.shape == "rect" else p.corner_ratio
        if ratio is None or not 0 <= ratio <= .5:
            raise ValueError(f"Missing or invalid corner ratio for {p.ref}.{p.num}")
        radius = min(p.w, p.h)*ratio
        angle = radians(p.rot)
        x = abs(dx*cos(angle) - dy*sin(angle)) - p.w/2 + radius
        y = abs(dx*sin(angle) + dy*cos(angle)) - p.h/2 + radius
        return radius - hypot(max(x, 0), max(y, 0)) - min(max(x, y), 0)
    point = Point(v.x, v.y)
    geom = p.geom()
    return point.distance(geom.boundary) if geom.covers(point) else -point.distance(geom)


def drill_edges(board, pads, tree, res):
    """Top-side individual land screen, independent of merged copper and via caps."""
    rows = []
    for v in board.vias:
        if "F.Cu" not in v.layers:
            continue
        # A polygonal circle/oval approximation can miss shallow intersections.
        for i in tree.query(Point(v.x, v.y).buffer(v.drill/2).envelope):
            p = pads[i]
            d = _inside(p, v)
            if abs(d) < v.drill/2 - 1e-8:
                rows.append(dict(pad=f"{p.ref}.{p.num}", via=v.uuid, x=v.x, y=v.y,
                                 center_inside=d >= 0, crossing_mm=round(v.drill/2-abs(d), 7),
                                 same_net=bool(v.net and v.net == p.net), shape=p.shape))
    res.metrics["drill_edge_crossings"] = sorted(rows, key=lambda r: (r["pad"], r["via"]))
    if rows:
        res.error(f"[heuristic] {len(rows)} drill circles cross individual top SMD land edges",
                  "F.Cu", "Review fill, merged copper and mask before accepting these locations")
