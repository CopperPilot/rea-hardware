"""JLCPCB first-order geometry screens. All dimensions in mm.

Source: https://jlcpcb.com/pcb-impedance-calculator (10L HDI, 1.6 mm)
and help/article/{hdi-pcb-capabilities-faq,via-in-pad-pofv-guide}.
A stack match checks dimensions only. CAM and assembly need separate evidence.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely import LineString, Point, STRtree


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stack: Literal["JLCH10161HN1-1078", "JLCH101611N1-1078"]
    front_bgas: dict[str, int] = Field(min_length=1)


def screen(board, profile, res):
    half = profile.stack == "JLCH10161HN1-1078"
    outer, core, pp, center, inner = (
        (.0784, .25, .0708, .0708, .0152) if half else (.071, .2, .074, .178, .030))
    expected = [outer, core, pp, core, center, core, pp, core, outer]
    gaps = [g for g, _ in board.stack.gaps]
    copper = [board.stack.cu_t.get(layer) for layer in board.copper]
    res.metrics.update(stack=profile.stack, gaps_mm=gaps, expected_mm=expected, copper_mm=copper)
    if gaps != expected or copper != [.035] + [inner]*8 + [.035]:
        res.error("Stack dimensions differ from calculator", profile.stack)
    pads = [p for p in board.pads if p.kind == "smd" and p.on("F.Cu")]
    tree = STRtree([p.geom() for p in pads])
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
                   or v.drill < outer or v.size + 1e-8 < v.drill + .15)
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
