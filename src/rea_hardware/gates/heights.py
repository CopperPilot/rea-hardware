"""board.height_zones: parts under an overhead part (a camera on standoffs, a module) stay below their height limit.

KiCad has no component-height rule, so this measures what KiCad exports: the populated board's 3D model, cut to each
zone's footprint, gives the tallest geometry there. Three ways to fail, each a different hole in the net:

- geometry in the zone above the limit (a tall part, or a neighbour's model leaning over the edge);
- a footprint whose courtyard enters the zone but has no 3D model: its height is unknown, so it cannot pass;
- a 0 mm zone without a KiCad keepout rule area forbidding footprints over it (KiCad's own DRC then catches a part
  dropped there while the board is edited, not only this gate after the fact).
"""

from __future__ import annotations

import math
import tempfile
from pathlib import Path

from .. import kicad
from .. import sexpr as sx
from . import Context, GateResult, NotApplicable, Skip, gate
from .electrical import per_board

EPS_MM = 0.02


def _xf(at: tuple[float, float, float], pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Footprint-local points to board coords (KiCad: rotation counter-clockwise on screen, y down)."""
    x, y, rot = at
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    return [(x + px * c + py * s, y - px * s + py * c) for px, py in pts]


def _local_points(node) -> list[tuple[float, float]]:
    if node[0] == "fp_circle":
        c, e = sx.child(node, "center"), sx.child(node, "end")
        if c and e:
            cx, cy = sx.num(c, 1), sx.num(c, 2)
            r = math.hypot(sx.num(e, 1) - cx, sx.num(e, 2) - cy)
            return [(cx - r, cy - r), (cx + r, cy + r), (cx - r, cy + r), (cx + r, cy - r)]
    pts = []
    for key in ("start", "end", "mid"):
        n = sx.child(node, key)
        if n:
            pts.append((sx.num(n, 1), sx.num(n, 2)))
    poly = sx.child(node, "pts")
    if poly:
        pts += [(sx.num(xy, 1), sx.num(xy, 2)) for xy in sx.children(poly, "xy")]
    return pts


def footprint_extents(pcb: Path) -> dict[str, dict]:
    """ref -> {side, bbox (board coords, KiCad frame), models, courtyard: bool}. The courtyard when drawn, else the
    pads' extent."""
    root = sx.load(pcb)
    out: dict[str, dict] = {}
    for fp in sx.children(root, "footprint"):
        ref = sx.prop(fp, "Reference") or ""
        at = sx.child(fp, "at")
        pose = (sx.num(at, 1), sx.num(at, 2), sx.num(at, 3, 0.0))
        layer = str(sx.value(sx.child(fp, "layer"), 1, "F.Cu"))
        side = "bottom" if layer.startswith("B.") else "top"
        cy = []
        for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
            for g in sx.children(fp, kind):
                if str(sx.value(sx.child(g, "layer"), 1, "")).endswith("CrtYd"):
                    cy += _local_points(g)
        pts = list(cy)
        if not pts:
            for pad in sx.children(fp, "pad"):
                pa, size = sx.child(pad, "at"), sx.child(pad, "size")
                if pa and size:
                    px, py, w, h = sx.num(pa, 1), sx.num(pa, 2), sx.num(size, 1), sx.num(size, 2)
                    pts += [(px - w / 2, py - h / 2), (px + w / 2, py + h / 2)]
        if not pts:
            continue
        b = _xf(pose, pts)
        xs, ys = [p[0] for p in b], [p[1] for p in b]
        models = [str(m[1]) for m in sx.children(fp, "model") if len(m) > 1 and sx.value(sx.child(m, "hide"), 1)
                  not in ("yes",)]
        out[ref or f"?{len(out)}"] = {"side": side, "bbox": (min(xs), min(ys), max(xs), max(ys)), "models": models,
                                      "courtyard": bool(cy), "lib_id": str(sx.value(fp, 1, "")),
                                      "flat": not models and _flat(str(sx.value(fp, 1, "")))}
    return out


def _flat(lib_id: str) -> bool:
    """Footprints with nothing above the copper: holes, fiducials, test points, logos, net ties."""
    low = lib_id.lower()
    return any(k in low for k in ("mountinghole", "fiducial", "testpoint", "logo", "nettie", "net_tie"))


def keepouts(pcb: Path) -> list[dict]:
    """KiCad rule areas that forbid footprints: {layers, bbox} in board (KiCad) coords."""
    out = []
    for z in sx.children(sx.load(pcb), "zone"):
        ko = sx.child(z, "keepout")
        if not ko or str(sx.value(sx.child(ko, "footprints"), 1, "allowed")) != "not_allowed":
            continue
        layers = [str(v) for v in (sx.child(z, "layers") or [])[1:]] or [str(sx.value(sx.child(z, "layer"), 1, ""))]
        pts = []
        for poly in sx.children(z, "polygon"):
            p = sx.child(poly, "pts")
            if p:
                pts += [(sx.num(xy, 1), sx.num(xy, 2)) for xy in sx.children(p, "xy")]
        if pts:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            out.append({"layers": layers, "bbox": (min(xs), min(ys), max(xs), max(ys)),
                        "name": str(sx.value(sx.child(z, "name"), 1, ""))})
    return out


def overlaps(a, b) -> bool:
    return a[0] < b[2] - EPS_MM and b[0] < a[2] - EPS_MM and a[1] < b[3] - EPS_MM and b[1] < a[3] - EPS_MM


def covers(outer, inner) -> bool:
    return (outer[0] <= inner[0] + EPS_MM and outer[1] <= inner[1] + EPS_MM and outer[2] >= inner[2] - EPS_MM
            and outer[3] >= inner[3] - EPS_MM)


def layer_side(layers: list[str], side: str) -> bool:
    want = "F.Cu" if side == "top" else "B.Cu"
    return any(l_ in (want, "*.Cu", "F&B.Cu") for l_ in layers)


def bodies_in(mesh, rect_xy, z_top: float, side: str, z_bottom: float = 0.0) -> list[tuple[float, tuple]]:
    """[(height above the top / below the bottom surface, body centroid xy)] for every body of the mesh cut to the
    vertical prism over rect_xy ([x0, y0, x1, y1] in the mesh frame), tallest first."""
    import trimesh

    x0, y0, x1, y1 = rect_xy
    m = mesh
    for normal, origin in (((1, 0, 0), (x0, 0, 0)), ((-1, 0, 0), (x1, 0, 0)), ((0, 1, 0), (0, y0, 0)),
                           ((0, -1, 0), (0, y1, 0))):
        if m is None or len(m.faces) == 0:
            return 0.0
        m = trimesh.intersections.slice_mesh_plane(m, normal, origin)
    if m is None or len(m.faces) == 0:
        return []
    out = []
    for b in m.split(only_watertight=False):
        z = b.vertices[:, 2]
        h = float(z.max()) - z_top if side == "top" else z_bottom - float(z.min())
        if h > EPS_MM:
            c = b.vertices[:, :2].mean(axis=0)
            out.append((h, (float(c[0]), float(c[1]))))
    return sorted(out, reverse=True)


def tallest_in(mesh, rect_xy, z_top: float, side: str, z_bottom: float = 0.0) -> float:
    found = bodies_in(mesh, rect_xy, z_top, side, z_bottom)
    return found[0][0] if found else 0.0


@gate("board.height_zones", "electrical", "Parts under an overhead part stay below the zone's height limit")
def height_zones_gate(ctx: Context, res: GateResult) -> None:
    if not any(bs and bs.height_zones for _, _, bs, _ in ctx.boards(apply_filter=False)):
        raise NotApplicable("no height zones in the spec")
    per_board(ctx, res, lambda r, bid, proj, bs, layers: _zones(ctx, r, bid, proj, bs))


def _zones(ctx: Context, res, bid: str, proj, bs) -> None:
    import trimesh

    from ..mech import pcba_mesh

    if bs is None or not bs.height_zones:
        raise NotApplicable("no height zones on this board")
    board = kicad.load_board(proj.pcb)
    if not board.outline_bbox:
        raise Skip("board has no outline")
    ox, oy = board.outline_bbox[:2]
    fps = footprint_extents(proj.pcb)
    kos = keepouts(proj.pcb)
    path, _ = pcba_mesh(ctx.workspace, ctx.build, project=proj, tag=bid)
    full = trimesh.load(path, force="mesh")
    with tempfile.TemporaryDirectory() as td:  # the bare board fixes the export frame and the surface height
        bare = Path(td) / "bare.stl"
        kicad.export_3d(proj, bare, "stl", ["--no-components"])
        bb = trimesh.load(bare, force="mesh").bounds
    # world = (kx - ox + bx0, -(ky - oy) + by1)
    bx0, by1, z_top, z_bot = float(bb[0][0]), float(bb[1][1]), float(bb[1][2]), float(bb[0][2])
    report = []
    for z in bs.height_zones:
        r = [float(v) for v in z.rect_mm]
        zk = (ox + r[0], oy + r[1], ox + r[2], oy + r[3])  # KiCad frame
        world = (zk[0] - ox + bx0, -(zk[3] - oy) + by1, zk[2] - ox + bx0, -(zk[1] - oy) + by1)
        allowed = set(z.allow_refs)
        inside = sorted(ref for ref, f in fps.items() if f["side"] == z.side and overlaps(f["bbox"], zk))

        def owner(xy, inside=inside):  # mesh frame -> KiCad frame, then the footprint whose extent holds it
            kx, ky = xy[0] - bx0 + ox, -(xy[1] - by1) + oy
            hits = [ref for ref in inside if fps[ref]["bbox"][0] - 0.3 <= kx <= fps[ref]["bbox"][2] + 0.3
                    and fps[ref]["bbox"][1] - 0.3 <= ky <= fps[ref]["bbox"][3] + 0.3]
            return hits[0] if len(hits) == 1 else (min(hits, key=lambda r_: (fps[r_]["bbox"][2] - fps[r_]["bbox"][0])
                                                        * (fps[r_]["bbox"][3] - fps[r_]["bbox"][1])) if hits else "?")

        found = [(h, owner(xy)) for h, xy in bodies_in(full, world, z_top, z.side, z_bot)]
        counted = [(h, ref) for h, ref in found if ref not in allowed]
        tall, who = counted[0] if counted else (0.0, "")
        row = {"zone": z.id, "side": z.side, "limit_mm": z.max_height_mm, "tallest_mm": round(tall, 3),
               "tallest_ref": who, "footprints": inside, "allowed": sorted(allowed)}
        where = f"{z.id} ({z.side}, {r[0]:.1f},{r[1]:.1f}-{r[2]:.1f},{r[3]:.1f} mm)"
        over: dict[str, float] = {}
        for h, ref in counted:
            if h > z.max_height_mm + EPS_MM:
                over[ref] = max(over.get(ref, 0.0), h)
        for ref, h in sorted(over.items(), key=lambda kv: -kv[1]):
            res.error(f"{where}: {ref if ref != '?' else 'geometry'} is {h:.2f} mm tall, limit {z.max_height_mm} mm "
                      f"({z.reason or 'spec'})", ref, "move it out of the zone, or use a lower-profile part")
        for ref in inside:
            f = fps[ref]
            if ref in allowed or f["flat"]:
                continue
            if z.max_height_mm <= EPS_MM:
                res.error(f"{where}: {ref} is inside a no-parts zone", ref, "move it out of the zone")
            elif not f["models"]:
                res.error(f"{where}: {ref} has no 3D model, so its height under the limit cannot be checked", ref,
                          "give the footprint its real 3D model (rea-hw lcsc-part, or a STEP from the datasheet)")
        if z.max_height_mm <= EPS_MM and not any(layer_side(k["layers"], z.side) and covers(k["bbox"], zk)
                                                  for k in kos):
            res.error(f"{where}: no KiCad keepout rule area forbids footprints over it", z.id,
                      "draw a rule area (keepout: footprints not allowed) on that side covering the zone, so KiCad's "
                      "DRC enforces it too")
        report.append(row)
    res.metrics["zones"] = report
    res.evidence.append(str(Path(path).name))

