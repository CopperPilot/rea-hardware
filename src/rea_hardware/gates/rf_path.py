"""Edge-mounted chip antenna layout screen for a straight-segment top feed.

Use an absolute board window and named contacts, not a window inferred from the
current position. Keep assembly land, stack impedance and RF qualification
independent. A clean copper projection does not establish return loss.
"""

from collections import defaultdict
from math import acos, degrees, dist

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator
from shapely import LineString, Point, box, union_all
from shapely.errors import GEOSException

from .. import sexpr as sx
from .package_keepout import _obstacles
from .reference import filled_planes
from .sequence import Pin

XY = tuple[float, float]
Rect = tuple[float, float, float, float]


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    source: str = Field(min_length=1)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    antenna: str = Field(min_length=1)
    window_mm: Rect
    terminals: dict[str, tuple[str, XY]] = Field(min_length=2)
    launch_mm: dict[str, Rect] = Field(min_length=2)
    line: str = Field(min_length=1)
    endpoints: tuple[Pin, Pin]
    width_mm: PositiveFloat
    reference: str = Field(min_length=1)
    ground: str = Field(min_length=1)
    max_bend_deg: float = Field(gt=0, le=90)

    @model_validator(mode="after")
    def _validate(self):
        nets = {net for net, _ in self.terminals.values()}
        if self.ground not in nets or self.line in nets or nets != set(self.launch_mm):
            raise ValueError("Bind each launch net and keep the upstream line separate")
        if self.endpoints[0] == self.endpoints[1] or self.reference == "F.Cu":
            raise ValueError("Select distinct endpoints and a buried reference")
        for x, y, u, v in [self.window_mm, *self.launch_mm.values()]:
            if x >= u or y >= v:
                raise ValueError("Expected increasing window bounds")
        region = box(*self.window_mm)
        for pin, (net, xy) in self.terminals.items():
            if not pin or not net or not box(*self.launch_mm[net]).covers(Point(xy)):
                raise ValueError("Missing launch or misplaced terminal")
            if not region.covers(box(*self.launch_mm[net])):
                raise ValueError("Launch must lie within the window")
        return self


def _aperture(board, root, cfg, report, res):
    region = box(*cfg.window_mm)
    boundary = board.outline
    if (
        boundary is None
        or not boundary.covers(region)
        or not any(
            boundary.boundary.covers(LineString([a, b]))
            for a, b in zip(region.exterior.coords, list(region.exterior.coords)[1:], strict=False)
        )
    ):
        raise ValueError("Window no longer follows a board edge")
    pads = [p for p in board.pads if p.ref == cfg.antenna]
    if len(pads) != len(cfg.terminals) or {p.num for p in pads} != set(cfg.terminals):
        raise ValueError("Antenna contact list changed")
    for p in pads:
        net, xy = cfg.terminals[p.num]
        if p.kind != "smd" or not p.on("F.Cu") or p.net != net or dist((p.x, p.y), xy) > 1e-6:
            raise ValueError(f"Wrong antenna contact, net or location at {p.ref}.{p.num}")
    launches = {net: box(*coords) for net, coords in cfg.launch_mm.items()}
    allowed = {f"{cfg.antenna}.{num}" for num in cfg.terminals}
    rows = report["aperture"] = {}
    for layer in board.copper:
        row = rows[layer] = {"unexpected_mm2": 0.0, "conflicts": []}
        hits = []
        for primitive, radius, kind, uid, net in _obstacles(board, root, layer):
            if primitive.distance(region) > radius:
                continue
            obj = primitive.buffer(radius, 32) if radius else primitive
            part = obj.intersection(region)
            if (
                layer == "F.Cu"
                and net in launches
                and (kind == "track" or (kind == "pad" and uid in allowed))
            ):
                part = part.difference(launches[net])
            if part.area <= 1e-10:
                continue
            hits.append(part)
            row["conflicts"].append(dict(kind=kind, net=net, object=uid, area_mm2=round(part.area, 9)))
        if hits:
            row["unexpected_mm2"] = round(union_all(hits).area, 9)
            res.error(
                f"[RF] {row['unexpected_mm2']:g} mm² of unexpected copper in antenna clearance",
                layer,
                "Inspect the listed objects and refill all layers",
            )


def _polyline(traces, pads):
    adj = defaultdict(list)
    for t in traces:
        if t.a == t.b:
            raise ValueError("Degenerate RF segment")
        adj[t.a].append(t.b)
        adj[t.b].append(t.a)
    ends = [p for p, group in adj.items() if len(group) == 1]
    if len(ends) != 2 or any(len(group) > 2 for group in adj.values()):
        raise ValueError("RF line branches or lacks two endpoints")
    if not any(
        all(pad.geom().covers(Point(pt)) for pad, pt in zip(pads, ordered, strict=True))
        for ordered in (ends, ends[::-1])
    ):
        raise ValueError("RF endpoints miss declared pads")
    points = [ends[0]]
    while True:
        branch = [q for q in adj[points[-1]] if len(points) == 1 or q != points[-2]]
        if not branch:
            break
        points.append(branch[0])
    line = LineString(points)
    if len(points) != len(traces) + 1 or not line.is_simple:
        raise ValueError("Non-simple or disconnected RF path")
    bends = []
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        dot = sum((v - u) * (w - v) for u, v, w in zip(a, b, c, strict=True)) / (dist(a, b) * dist(b, c))
        bends.append((degrees(acos(min(1, max(-1, dot)))), b))
    return line, max(bends, default=(0, None))


def _line(board, root, cfg, report, res):
    if len(board.copper) < 2 or cfg.reference != board.copper[1]:
        raise ValueError("Expected an adjacent RF return layer")
    if any(sx.zone_net(z) == cfg.line for z in sx.children(root, "zone")):
        raise ValueError("RF feed requires traces only")
    pads = [p for p in board.pads if p.net == cfg.line]
    if (
        len(pads) != 2
        or {f"{p.ref}.{p.num}" for p in pads} != set(cfg.endpoints)
        or any(not p.on("F.Cu") or p.kind != "smd" for p in pads)
    ):
        raise ValueError("RF terminal inventory differs")
    tracks = [t for t in board.tracks if t.net == cfg.line]
    if any(v.net == cfg.line for v in board.vias) or any(
        t.layer != "F.Cu" or abs(t.w - cfg.width_mm) > 1e-7 for t in tracks
    ):
        raise ValueError("RF feed changed width, layer or via count")
    line, (bend, where) = _polyline(tracks, pads)
    report.update(length_mm=line.length, max_bend_deg=bend, worst_bend_mm=where)
    if bend > cfg.max_bend_deg + 0.001:
        res.error(f"[RF] Feed deflection {bend:.2f}° exceeds {cfg.max_bend_deg:g}°", str(where))
    plane = filled_planes(root, cfg.ground, {cfg.reference}).get(cfg.reference)
    if plane is None:
        raise ValueError("Missing RF return fill")
    # A same-net via barrel can pierce the reference without an antipad.
    if any(p.drill > 0 and p.drill_offset != (0.0, 0.0) for p in board.pads):
        raise ValueError("Review offset drills near the RF line")
    holes = [
        Point(v.x, v.y).buffer(v.drill / 2, 32)
        for v in board.vias
        if cfg.reference in board.span(v) and v.drill > 0
    ]
    holes.extend(
        Point(p.x, p.y).buffer(max(p.drill, p.slot_length) / 2, 32) for p in board.pads if p.drill > 0
    )
    if holes:
        plane = plane.difference(union_all(holes))
    signal = line.buffer(cfg.width_mm / 2, 32)
    uncovered = signal.difference(plane)
    margin = line.distance(plane.boundary) - cfg.width_mm / 2
    report.update(
        uncovered_mm2=round(uncovered.area, 9),
        uncovered_bounds_mm=uncovered.bounds if not uncovered.is_empty else None,
        centerline_gap_mm=line.difference(plane).length,
        edge_margin_mm=margin if plane.covers(line) else None,
    )
    if not plane.covers(line) or margin < -1e-7:
        res.error(
            f"[RF] Ground missing under {uncovered.area:.7f} mm² of feed copper",
            f"{cfg.line} over {cfg.reference}",
            "Inspect plane cutouts and nearby drills",
        )


def check(board, root, cfg, res):
    report = res.metrics["rf_path"] = {"profile": cfg.model_dump()}
    for task in (_aperture, _line):
        try:
            task(board, root, cfg, report, res)
        except (ValueError, GEOSException, IndexError, TypeError) as e:
            res.error(f"[RF] {e}", cfg.antenna)
