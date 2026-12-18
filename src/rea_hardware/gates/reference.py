"""Project critical trace centerlines onto selected saved KiCad reference fills."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import LineString, Point, Polygon, STRtree, clip_by_rect, get_parts, line_merge, union_all
from shapely.ops import nearest_points

from .. import sexpr as sx


class PourGuard(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    coplanar_widths: float = Field(gt=0)
    adjacent_mm: float = Field(gt=0)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    layers: dict[str, str] = Field(min_length=1)
    net: str = Field(default="GND", min_length=1)
    extra_nets: list[str] = Field(default_factory=list)
    via_exit_mm: float = Field(ge=0)
    max_gap_mm: float = Field(ge=0)
    local_pours: PourGuard | None = None

    @model_validator(mode="after")
    def valid(self):
        if any(not k or not v or k == v for k, v in self.layers.items()):
            raise ValueError("Select a distinct reference layer for each signal layer")
        if any(not n for n in self.extra_nets) or len(set(self.extra_nets)) != len(self.extra_nets):
            raise ValueError("Extra nets must be nonempty and unique")
        return self


def filled_planes(root, net, wanted=None):
    """Read the selected net's saved fills, skipping explicitly isolated islands."""
    shapes = defaultdict(list)
    for zone in sx.children(root, "zone"):
        if sx.zone_net(zone) != net or sx.child(zone, "keepout") is not None:
            continue
        for fill in sx.children(zone, "filled_polygon"):
            layer = sx.value(sx.child(fill, "layer")) or sx.value(sx.child(zone, "layer"))
            if not layer or (wanted is not None and layer not in wanted):
                continue
            if "island" in fill[1:] or sx.value(sx.child(fill, "island"), default=None) in ("yes", "true"):
                continue
            pts = sx.child(fill, "pts")
            if pts is None or any(sx.head(p) != "xy" or len(p) != 3 for p in pts[1:]):
                raise ValueError(f"Unsupported fill contour on {layer}")
            xy = [(float(x), float(y)) for _, x, y in pts[1:]]
            if len(xy) < 3 or not all(isfinite(v) for pt in xy for v in pt):
                raise ValueError(f"Malformed fill on {layer}")
            # KiCad fractures a hole into the outer contour with a doubled
            # bridge. Unwind it without taking the convex hull or exterior.
            raw = Polygon(xy)
            copper = raw.buffer(0)
            if copper.is_empty or not copper.is_valid or abs(raw.area - copper.area) > 1e-6:
                raise ValueError(f"Could not reconstruct {net} fill on {layer}")
            shapes[layer].append(copper)
    return {layer: union_all(items) for layer, items in shapes.items()}


def _pieces(geom):
    if geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type == "Point":
        return []
    return [piece for part in get_parts(geom) for piece in _pieces(part)]


def _measure(board, net, tracks, planes, cfg):
    length = uncovered = outside = longest = 0.0
    worst = None
    per_layer = {}
    for layer, lines in sorted(tracks.items()):
        ref = cfg.layers[layer]
        track = union_all(lines)
        x0, y0, x1, y1 = track.bounds
        # Clip with a border so the newly introduced edge never lies on a trace.
        local = clip_by_rect(planes[ref], x0 - 0.1, y0 - 0.1, x1 + 0.1, y1 + 0.1)
        if not local.is_valid:
            local = local.buffer(0)
        gaps = track.difference(local)
        exit_regions = [
            Point(v.x, v.y).buffer(cfg.via_exit_mm, quad_segs=32)
            for v in board.vias
            if v.net == net and layer in board.span(v) and ref in board.span(v)
        ]
        unmasked = gaps.difference(union_all(exit_regions)) if exit_regions else gaps
        runs = _pieces(line_merge(unmasked))
        length += track.length
        uncovered += gaps.length
        outside += unmasked.length
        a, b = sorted((board.copper.index(layer), board.copper.index(ref)))
        per_layer[layer] = dict(
            reference=ref,
            intervening_layers=board.copper[a + 1 : b],
            length_mm=round(track.length, 6),
            uncovered_mm=round(gaps.length, 6),
            away_from_vias_mm=round(unmasked.length, 6),
        )
        for run in runs:
            if run.length > longest:
                longest = run.length
                worst = dict(
                    layer=layer,
                    reference=ref,
                    start_mm=[round(v, 6) for v in run.coords[0]],
                    end_mm=[round(v, 6) for v in run.coords[-1]],
                )
    return dict(
        length_mm=round(length, 6),
        uncovered_mm=round(uncovered, 6),
        away_from_vias_mm=round(outside, 6),
        longest_gap_mm=round(longest, 6),
        worst=worst,
        layers=per_layer,
    )


def _local_pours(board, root, selected, guard, res):
    """Check actual local fill against same-layer and adjacent-layer signal traces."""
    by_layer = defaultdict(set)
    routed = set(board.copper) - board.power_layers
    for layer, net, _, rule in board.zones:
        if not rule and layer in routed:
            if not net:
                res.error("[reference] Local pour has no net", layer)
                continue
            by_layer[net].add(layer)
    obs = res.metrics["filled_reference"]["local_pours"] = []
    tracks = [t for t in board.tracks if t.net in selected and t.length > 0]
    if not tracks:
        return
    raw = [LineString((t.a, t.b)) for t in tracks]
    idx = STRtree(raw)
    halo = (
        max(guard.adjacent_mm, max(t.w for t in tracks) * guard.coplanar_widths)
        + max(t.w for t in tracks) / 2
    )
    for net, layers in sorted(by_layer.items()):
        pours = filled_planes(root, net, layers)
        for layer in sorted(layers):
            if layer not in pours:
                res.error("[reference] Missing local fill", f"{net} on {layer}")
                continue
            g = pours[layer]
            layer_id = board.copper.index(layer)
            fails = defaultdict(list)
            row = dict(net=net, layer=layer, area_mm2=round(g.area, 6), violations=[])
            obs.append(row)
            for j in idx.query(g, predicate="dwithin", distance=halo):
                trace = tracks[j]
                offset = abs(board.copper.index(trace.layer) - layer_id)
                if trace.net == net or offset > 1:
                    continue
                limit = guard.adjacent_mm if offset else guard.coplanar_widths * trace.w
                gap = raw[j].distance(g) - trace.w / 2
                if gap + 1e-7 < limit:
                    pt, _ = nearest_points(raw[j], g)
                    xy = tuple(round(x, 6) for x in pt.coords[0])
                    fails[(trace.net, trace.layer)].append((gap - limit, gap, limit, xy))
            for (signal, on), items in sorted(fails.items()):
                _, gap, limit, where = min(items)
                row["violations"].append(
                    dict(
                        signal=signal,
                        layer=on,
                        segments=len(items),
                        min_margin_mm=round(gap - limit, 6),
                        nearest_mm=where,
                    )
                )
                res.error(
                    f"[reference] Local {net} fill on {layer} leaves {gap:.4f} mm projected clearance "
                    f"to {signal} on {on}, below {limit:.4f} mm",
                    str(where),
                    "Trim the local pour around controlled traces and check DC loss again",
                )


def check(board, cfg, nets, res):
    result = res.metrics["filled_reference"] = dict(profile=cfg.model_dump(), nets={}, filled_area_mm2={})
    missing = (set(cfg.layers) | set(cfg.layers.values())) - set(board.copper)
    if missing:
        res.error("[reference] Unknown copper layers", ", ".join(sorted(missing)))
        return
    selected = set(nets) | set(cfg.extra_nets)
    if not selected:
        res.error("[reference] No critical nets selected")
        return
    try:
        root = sx.load(board.path)
        planes = filled_planes(root, cfg.net, set(cfg.layers.values()))
        if cfg.local_pours is not None:
            _local_pours(board, root, selected, cfg.local_pours, res)
    except (TypeError, IndexError, ValueError) as e:
        res.error("[reference] Invalid saved fill", str(e))
        return
    absent = set(cfg.layers.values()) - planes.keys()
    result["filled_area_mm2"] = {layer: round(g.area, 6) for layer, g in sorted(planes.items())}
    if absent:
        res.error(
            "[reference] Missing saved reference copper",
            ", ".join(sorted(absent)),
            "Refill and save the board",
        )
        return
    paths = defaultdict(lambda: defaultdict(list))
    for t in board.tracks:
        if t.net in selected and t.length > 0:
            paths[t.net][t.layer].append(LineString((t.a, t.b)))
    for net in sorted(selected):
        if not paths[net]:
            res.error("[reference] No routed segments", net)
            continue
        if unmapped := set(paths[net]) - cfg.layers.keys():
            res.error("[reference] Missing layer assignment for " + ", ".join(sorted(unmapped)), net)
            continue
        row = _measure(board, net, paths[net], planes, cfg)
        result["nets"][net] = row
        if row["longest_gap_mm"] > cfg.max_gap_mm:
            pos = row["worst"]
            res.error(
                f"[reference] {row['longest_gap_mm']:.4f} mm projected {cfg.net} gap away from vias exceeds {cfg.max_gap_mm:g} mm screen",
                f"{net} on {pos['layer']} over {pos['reference']} at {pos['start_mm']}",
                "Inspect the reference discontinuity and return current path",
            )
