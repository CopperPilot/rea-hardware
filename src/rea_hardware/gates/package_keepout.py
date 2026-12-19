"""Register top-view package drawings to named contacts and inspect saved front copper.

Graphics digitized from an undimensioned figure are engineering screens.
A clear projection cannot certify component or fab tolerances.
"""

from __future__ import annotations

import math
from collections import Counter
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import LineString, MultiPoint, Point, Polygon, STRtree
from shapely.affinity import rotate, translate

from .. import sexpr as sx

XY = tuple[float, float]


class Drawing(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    lcsc: str = Field(pattern="^C[0-9]+$")
    source: str = Field(min_length=1)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    basis: Literal["graphic", "dimensions"]
    margin_mm: float = Field(ge=0)
    grid: dict[str, XY] = Field(min_length=3)
    regions: dict[str, list[XY]] = Field(min_length=1)

    @model_validator(mode="after")
    def check_map(self):
        points = set(self.grid.values())
        if (
            not all(self.grid)
            or len(points) != len(self.grid)
            or not MultiPoint(list(points)).convex_hull.area
        ):
            raise ValueError("Specify unique, non-collinear numbered contacts")
        for key, poly in self.regions.items():
            if not key or len(poly) < 3 or not Polygon(poly).is_valid or not Polygon(poly).area:
                raise ValueError(f"Invalid keep-out polygon {key}")
        return self


def _register(board, ref, drawing):
    pads = [p for p in board.pads if p.ref == ref and p.num]
    if not all(p.kind == "smd" and p.on("F.Cu") for p in pads) or Counter(p.num for p in pads) != Counter(
        drawing.grid.keys()
    ):
        raise ValueError("Numbered front SMD lands differ from drawing")
    actual = {p.num: complex(p.x, p.y) for p in pads}
    grid = {pin: complex(*xy) for pin, xy in drawing.grid.items()}
    a, b = max(combinations(grid, 2), key=lambda x: abs(grid[x[1]] - grid[x[0]]))
    rotation = (actual[b] - actual[a]) / (grid[b] - grid[a])
    if not abs(rotation):
        raise ValueError("Coincident registration pads")
    rotation /= abs(rotation)  # only rigid rotations, no mirroring or pitch fitting

    def transform(z):
        return actual[a] + rotation * (z - grid[a])

    residual = max(abs(transform(z) - actual[k]) for k, z in grid.items())
    if residual > 0.00100001:
        raise ValueError(f"Named pad registration error {residual:.6f} mm")
    regions = {}
    for key, pts in drawing.regions.items():
        coords = [transform(complex(*p)) for p in pts]
        regions[key] = Polygon([(z.real, z.imag) for z in coords])
    return regions, residual


def _obstacles(board, root, layer="F.Cu"):
    """Exact radial distances from tracks, via lands and round pads."""
    layers_for = {layer, "*.Cu"}
    if layer in ("F.Cu", "B.Cu"):
        layers_for.add("F&B.Cu")
    for t in board.tracks:
        if t.layer == layer:
            yield LineString([t.a, t.b]), t.w / 2, "track", t.uuid, t.net
    for v in board.vias:
        if layer in board.span(v):
            yield Point(v.x, v.y), v.size / 2, "via", v.uuid, v.net
    for p in board.pads:
        if not p.on(layer) or p.kind == "np_thru_hole":
            continue
        if p.has_padstack or p.shape not in {"rect", "roundrect", "circle", "custom", "oval"}:
            raise ValueError(f"Unsupported {layer} land on {p.ref}.{p.num}")
        if p.shape == "custom":
            # Enclose either circular or rectangular anchor and expand each
            # artwork polygon by its exact stroke radius when measuring gaps.
            ident = f"{p.ref}.{p.num}"
            yield Point(p.x, p.y), math.hypot(p.w, p.h) / 2, "anchor", ident, p.net
            for kind, pts, width in p.prims:
                if kind != "poly" or len(pts) < 3 or not Polygon(pts).is_valid:
                    raise ValueError(f"Unsupported custom land on {ident}")
                shape = translate(rotate(Polygon(pts), -p.rot, origin=(0, 0)), p.x, p.y)
                yield shape, width / 2, "pad", ident, p.net
            continue
        if p.shape == "circle":
            shape, radius = Point(p.x, p.y), p.w / 2
        else:
            # The rectangular envelope of rounded corners is conservative.
            # Bound the sagitta of p.geom()'s 8-chord quarter-circle caps.
            radius = min(p.w, p.h) / 2 * (1 - math.cos(math.pi / 32)) if p.shape == "oval" else 0.0
            shape = p.geom()
        yield shape, radius, "pad", f"{p.ref}.{p.num}", p.net
    for owner in [root, *sx.children(root, "footprint")]:
        for element in sx.children(owner):
            kind = sx.head(element)
            if kind == "via" and sx.child(element, "padstack"):
                raise ValueError("Unsupported via padstack")
            if (
                kind == "pad"
                and element[3] == "custom"
                and set((sx.child(element, "layers") or [])[1:]) & layers_for
            ):
                prims = sx.child(element, "primitives")
                if (
                    not prims
                    or len(prims) < 2
                    or any(
                        sx.head(g) != "gr_poly"
                        or sx.child(g, "stroke") is not None
                        or not (pts := sx.child(g, "pts"))
                        or len(pts) < 4
                        or any(sx.head(pt) != "xy" for pt in pts[1:])
                        for g in prims[1:]
                    )
                ):
                    raise ValueError(f"Unsupported {layer} custom primitive")
            if sx.value(sx.child(element, "layer")) == layer and (
                kind in ("arc", "bezier", "dimension", "image", "table") or kind.startswith(("gr_", "fp_"))
            ):
                raise ValueError(f"Unsupported {layer} object {kind}")
        for zone in sx.children(owner, "zone"):
            if sx.child(zone, "keepout") is not None:
                continue
            layers = (sx.child(zone, "layers") or sx.child(zone, "layer") or [])[1:]
            if not set(layers) & layers_for:
                continue
            if owner is not root:
                raise ValueError("Unsupported footprint copper zone")
            found = False
            for fill in sx.children(zone, "filled_polygon"):
                if (sx.value(sx.child(fill, "layer")) or sx.value(sx.child(zone, "layer"))) != layer:
                    continue
                pts = sx.child(fill, "pts")
                if not pts or len(pts) < 4 or any(len(t) != 3 or sx.head(t) != "xy" for t in pts[1:]):
                    raise ValueError("Malformed saved fill")
                raw = Polygon([(float(x), float(y)) for _, x, y in pts[1:]])
                # KiCad fractures an interior hole using a doubled segment.
                shape = raw.buffer(0)
                if shape.is_empty or abs(raw.area - shape.area) > 1e-6:
                    raise ValueError("Cannot reconstruct saved fill")
                found = True
                yield shape, 0.0, "zone", sx.value(sx.child(zone, "uuid")), sx.zone_net(zone)
            if not found:
                raise ValueError("Missing saved fill")


def check(board, root, footprints, drawings, res):
    metrics = res.metrics["package_keepouts"] = {}
    fitted = [fp for fp in footprints if not fp.dnp]
    try:
        objects = list(_obstacles(board, root))
    except ValueError as exc:
        res.error(f"[evidence] Cannot screen package keep-outs. {exc}")
        return
    tree = STRtree([u[0] for u in objects])
    largest = max((q[1] for q in objects), default=0.0)
    for ref, drawing in drawings.items():
        codes = [
            {fp.fields.get(f, "").strip().upper() for f in ("LCSC", "LCSC Part", "LCSC Part #")} - {""}
            for fp in fitted
            if fp.ref == ref and fp.layer == "F.Cu"
        ]
        if codes != [{drawing.lcsc}]:
            res.error("[evidence] Missing, ambiguous or changed keep-out assignment", ref)
            continue
        try:
            areas, registration = _register(board, ref, drawing)
        except ValueError as exc:
            res.error("[evidence] " + str(exc), ref)
            continue
        m = metrics[ref] = dict(
            source=drawing.source,
            sha256=drawing.sha256,
            basis=drawing.basis,
            lcsc=drawing.lcsc,
            registration_mm=round(registration, 7),
            margin_mm=drawing.margin_mm,
            pins=len(drawing.grid),
            regions={},
        )
        for key, area in areas.items():
            # A nearest centreline supplies a finite upper bound on the minimum gap.
            ix = tree.nearest(area)
            reach = area.distance(objects[ix][0]) + largest + drawing.margin_mm + 0.001
            hits = []
            minimum = math.inf
            for i in tree.query(area.buffer(reach).envelope):
                g, radius, kind, ident, net = objects[i]
                dist = g.distance(area) - radius
                gap = max(0.0, dist)
                minimum = min(minimum, gap)
                if dist <= 1e-9 or gap + 1e-9 < drawing.margin_mm:
                    hits.append(
                        dict(kind=kind, id=ident, net=net, gap_mm=round(gap, 7), contact=dist <= 1e-9)
                    )
            hits.sort(key=lambda h: (h["kind"], str(h["id"])))
            m["regions"][key] = dict(bounds_mm=list(area.bounds), gap_mm=round(minimum, 7), findings=hits)
            if hits:
                category = (
                    "requirement"
                    if drawing.basis == "dimensions" and any(h["contact"] for h in hits)
                    else "heuristic"
                )
                res.error(
                    f"[{category}] {len(hits)} front copper features inside package exclusion or review margin",
                    f"{ref} area {key}",
                    "Check the source drawing and reroute the affected contacts",
                )
