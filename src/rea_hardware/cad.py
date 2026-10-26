"""Small parametric CAD kit on manifold3d (always-manifold booleans; failures raise, never pass silently).

Enclosure generators written by agents import this so a case is ~100 lines of intent, not a CAD
engine. Everything is in millimetres in rea's world frame (see spec.py): X right, Y up, Z out of
the board's front face; the board occupies X 0..W, Y -H..0, Z 0..t.

    from rea_hardware import cad
    shell = cad.rounded_box(70, 86, 9, r=4, at=(-3.5, -83, 0))
    shell = shell - cad.rounded_box(66, 82, 9, r=3, at=(-1.5, -81, -1.6))   # hollow, open at the back
    shell = shell - cad.slot(14.6, -61, w=20, h=7, depth=20, r=1)            # cut through the front
    cad.export(shell, "case/out/front_shell.stl")
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, JoinType, Manifold, Mesh

Solid = Manifold


def _seg(r: float) -> int:
    return max(24, min(96, int(2 * math.pi * max(r, 0.5) / 0.6)))


def box(w: float, h: float, d: float, at=(0.0, 0.0, 0.0)) -> Manifold:
    """Axis-aligned box with its minimum corner at ``at``."""
    return Manifold.cube((w, h, d)).translate(tuple(at))


def rounded_rect(w: float, h: float, r: float) -> CrossSection:
    r = max(0.0, min(r, w / 2 - 1e-3, h / 2 - 1e-3))
    if r <= 1e-3:
        return CrossSection.square((w, h))
    return CrossSection.square((w - 2 * r, h - 2 * r)).translate((r, r)).offset(r, JoinType.Round, 2.0, _seg(r))


def rounded_box(w: float, h: float, d: float, r: float = 0.0, at=(0.0, 0.0, 0.0), r_edge: float = 0.0) -> Manifold:
    """Box with rounded vertical corners (radius ``r``); optional rounded top/bottom edges (``r_edge``)."""
    if r_edge > 0:
        core = Manifold.extrude(rounded_rect(w - 2 * r_edge, h - 2 * r_edge, max(r - r_edge, 0.01)), max(d - 2 * r_edge, 0.01))
        body = Manifold.minkowski_sum(core.translate((r_edge, r_edge, r_edge)), Manifold.sphere(r_edge, 16))
        return body.translate(tuple(at))
    return Manifold.extrude(rounded_rect(w, h, r), d).translate(tuple(at))


def cylinder(r: float, h: float, at=(0.0, 0.0, 0.0), axis: str = "z") -> Manifold:
    c = Manifold.cylinder(h, r, r, _seg(r))
    if axis == "x":
        c = c.rotate((0, 90, 0))
    elif axis == "y":
        c = c.rotate((-90, 0, 0))
    return c.translate(tuple(at))


def slot(cx: float, cy: float, w: float, h: float, depth: float = 50.0, r: float = 0.0, z0: float = -25.0) -> Manifold:
    """Rounded-rectangle prism centred on (cx, cy), spanning z0..z0+depth (default: through everything)."""
    return Manifold.extrude(rounded_rect(w, h, r), depth).translate((cx - w / 2, cy - h / 2, z0))


def hole(cx: float, cy: float, d: float, depth: float = 50.0, z0: float = -25.0) -> Manifold:
    return cylinder(d / 2, depth, at=(cx, cy, z0))


def edge_cut(axis: str, center: float, z: float, w: float, h: float, side: str, envelope: tuple, r: float = 0.0,
             reach: float = 8.0) -> Manifold:
    """Opening through a side wall (USB port, slide switch, button). ``axis`` = wall normal ('x' or 'y').
    ``side`` = 'min' or 'max'; ``envelope`` = (xmin, ymin, xmax, ymax) of the outer shell; ``center`` is the
    position along the wall, ``z`` the opening centre height, ``w`` x ``h`` the opening size."""
    xmin, ymin, xmax, ymax = envelope
    prism = Manifold.extrude(rounded_rect(w, h, r), reach * 2)
    if axis == "y":  # top/bottom wall, opening faces +/-Y
        wall = ymax if side == "max" else ymin
        return prism.rotate((90, 0, 0)).translate((center - w / 2, wall + reach, z - h / 2))
    wall = xmax if side == "max" else xmin
    return prism.rotate((90, 0, 90)).translate((wall - reach, center - w / 2, z - h / 2))


def button_cap(shape: str, size: tuple, height: float, flange: float = 0.8, flange_t: float = 0.8,
               at=(0.0, 0.0, 0.0), r: float = 0.6) -> Manifold:
    """Button with a retaining flange at its base. ``shape``: 'round' (size=(d,)), 'rect' (w,h), 'cross' (span, arm)."""
    cx, cy, z = at
    if shape == "round":
        d = size[0]
        cap = cylinder(d / 2, height, at=(cx, cy, z + flange_t))
        base = cylinder(d / 2 + flange, flange_t, at=(cx, cy, z))
    elif shape == "rect":
        w, h = size
        cap = slot(cx, cy, w, h, depth=height, r=r, z0=z + flange_t)
        base = slot(cx, cy, w + 2 * flange, h + 2 * flange, depth=flange_t, r=r + flange, z0=z)
    elif shape == "cross":
        span, arm = size
        cap = slot(cx, cy, span, arm, depth=height, r=r, z0=z + flange_t) + slot(cx, cy, arm, span, depth=height, r=r, z0=z + flange_t)
        base = slot(cx, cy, span + 2 * flange, span + 2 * flange, depth=flange_t, r=span / 2, z0=z)
    else:
        raise ValueError(f"unknown button shape {shape}")
    return cap + base


def standoff(cx: float, cy: float, z0: float, z1: float, od: float, id_: float = 0.0) -> Manifold:
    lo, hi = min(z0, z1), max(z0, z1)
    s = cylinder(od / 2, hi - lo, at=(cx, cy, lo))
    if id_ > 0:
        s = s - cylinder(id_ / 2, hi - lo + 2, at=(cx, cy, lo - 1))
    return s


def grooves(x0: float, y0: float, count: int, pitch: float, w: float, length: float, depth: float, z: float,
            vertical: bool = True, r: float = 0.0) -> Manifold:
    """A row of shallow grooves (grip texture) cut ``depth`` into a face at height z (cut from z-depth..z+1)."""
    out = Manifold()
    for i in range(count):
        if vertical:
            cx, cy, ww, hh = x0 + i * pitch, y0, w, length
        else:
            cx, cy, ww, hh = x0, y0 + i * pitch, length, w
        out = out + slot(cx, cy, ww, hh, depth=depth + 1.0, r=r, z0=z - depth)
    return out


def hull(*parts: Manifold) -> Manifold:
    """Convex hull of solids: blend between shapes (a rounded slab at the front and a taller one at the back is a
    wedge; a footprint and a smaller top is a tapered or bevelled body)."""
    return Manifold.batch_hull(list(parts))


def loft(sections: list, at=(0.0, 0.0, 0.0)) -> Manifold:
    """Convex body through horizontal rounded-rectangle sections ``[(z, w, h, r), ...]`` or
    ``[(z, w, h, r, cx, cy), ...]`` (centred at cx, cy; default 0, 0): tapered sides, broad bevels, domed tops,
    a watch case that narrows towards the back."""
    slabs = []
    for sec in sections:
        z, w, h, r = sec[:4]
        cx, cy = (list(sec[4:6]) + [0.0, 0.0])[:2]
        slabs.append(Manifold.extrude(rounded_rect(w, h, r), 1e-3).translate((cx - w / 2, cy - h / 2, z)))
    return Manifold.batch_hull(slabs).translate(tuple(at))


def wedge(w: float, d: float, h_front: float, h_back: float, r: float = 0.0, at=(0.0, 0.0, 0.0),
          bevel: float = 0.0) -> Manifold:
    """A sloped body (desk keyboard, console): ``w`` wide along X, ``d`` deep along Y (front at y=0), top rising
    from ``h_front`` to ``h_back`` (Z up). ``r`` rounds the plan-view corners; ``bevel`` chamfers the top edge."""
    t = 1e-3
    parts = []
    for y, h in ((0.0, h_front), (d - t, h_back)):
        x0, w_ = 0.0, w
        base = Manifold.extrude(rounded_rect(w_, t, 0.0), max(h - bevel, t)).translate((x0, y, 0.0))
        parts.append(base)
        if bevel > 0:
            parts.append(Manifold.extrude(rounded_rect(w - 2 * bevel, t, 0.0), t).translate((bevel, y, h - t)))
    body = Manifold.batch_hull(parts)
    if r > 0:  # round the plan-view corners by intersecting with a rounded prism
        body = body ^ Manifold.extrude(rounded_rect(w, d, r), max(h_front, h_back) + 1)
    return body.translate(tuple(at))


def union(*parts: Manifold) -> Manifold:
    return Manifold.batch_boolean(list(parts), _op("Add")) if len(parts) > 1 else parts[0]


def _op(name: str):
    from manifold3d import OpType

    return getattr(OpType, name)


def to_trimesh(solid: Manifold) -> trimesh.Trimesh:
    status = solid.status()
    if str(status) not in ("Error.NoError", "NoError") and "NoError" not in str(status):
        raise RuntimeError(f"manifold error: {status}")
    m: Mesh = solid.to_mesh()
    verts = np.asarray(m.vert_properties)[:, :3]
    faces = np.asarray(m.tri_verts)
    tm = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    if len(tm.faces) == 0:
        raise RuntimeError("empty solid (a boolean removed everything?)")
    return tm


def export(solid: Manifold | trimesh.Trimesh, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tm = solid if isinstance(solid, trimesh.Trimesh) else to_trimesh(solid)
    if not tm.is_watertight:
        raise RuntimeError(f"{path.name}: result is not watertight")
    tm.export(path)
    return path


def from_trimesh(tm: trimesh.Trimesh) -> Manifold:
    return Manifold(Mesh(vert_properties=np.asarray(tm.vertices, np.float32), tri_verts=np.asarray(tm.faces, np.uint32)))


def board_frame(spec_path: str | Path = "rea/spec.yaml") -> dict:
    """Read the board/envelope numbers an enclosure needs from the spec (single source of truth)."""
    import yaml

    s = yaml.safe_load(Path(spec_path).read_text())
    b, e = s["board"], s["envelope"]
    return {"board_w": b["width_mm"], "board_h": b["height_mm"], "board_t": s.get("fab", {}).get("thickness_mm", 1.6),
            "env_w": e["width_mm"], "env_h": e["height_mm"], "env_d": e["depth_mm"],
            "corner_r": e.get("corner_radius_mm", 0.0), "front_origin": e.get("front_origin_world_mm", [0, 0, 0]),
            "placement": {p["ref"]: p for p in b.get("placement", [])}, "holes": b.get("mounting_holes", []),
            "purchased": {p["id"]: p for p in s.get("purchased", [])}, "spec": s}


def loop(center, inner_a: float, inner_b: float, thickness: float, width: float, axis: str = "y",
         segments: int = 96) -> Manifold:
    """Elliptical ring (wrist strap, lanyard, handle). The ring lies in the plane perpendicular to ``axis``
    and is ``width`` deep along ``axis``. ``inner_a``/``inner_b`` are the inner half-widths along the
    plane's first/second axes: axis='y' -> plane X-Z (a along X, b along Z).

    A wrist band whose pod faces +Z with the strap running along X: ``loop((cx, cy, z_wrist_centre),
    inner_a=32, inner_b=26, thickness=2.5, width=strap_w, axis='y')`` - the ring passes through both ends of
    the pod and closes underneath (-Z) around the wrist."""
    outer = CrossSection.circle(1.0, segments).scale((inner_a + thickness, inner_b + thickness))
    inner = CrossSection.circle(1.0, segments).scale((inner_a, inner_b))
    ring = Manifold.extrude(outer - inner, width).translate((0, 0, -width / 2))
    if axis == "y":
        ring = ring.rotate((90, 0, 0))   # plane X-Z, depth along Y
    elif axis == "x":
        ring = ring.rotate((0, 90, 0))   # plane Y-Z (a along -Z... b along Y), depth along X
    return ring.translate(tuple(center))


def bend(solid: Manifold, radius: float, axis: str = "x", center: float = 0.0, z0: float = 0.0,
         max_edge: float = 1.0) -> Manifold:
    """Curve a solid around a cylinder so it hugs a wrist/arm (or any curved surface).

    The solid's coordinate along ``axis`` ('x' or 'y'), measured from ``center``, becomes arc length on a
    circle of ``radius`` whose axis is parallel to the other in-plane axis and lies ``radius`` below the
    plane z = ``z0`` (i.e. the part curves down on both sides, like a band module on a wrist). The mesh is
    refined first so the curve is smooth."""
    s = solid.refine_to_length(max_edge)

    def warp(p):
        x, y, z = p
        u = (x if axis == "x" else y) - center
        r = radius + (z - z0)
        theta = u / radius
        nu = center + r * math.sin(theta)
        nz = z0 - radius + r * math.cos(theta)
        return (nu, y, nz) if axis == "x" else (x, nu, nz)

    return s.warp(warp)


def text(s: str, size: float, at=(0.0, 0.0, 0.0), depth: float = 0.4, font: str = "DejaVu Sans",
         halign: str = "center") -> Manifold:
    """Extruded text (keycap legends, panel labels). ``size`` is the cap height in mm; the text sits on the XY
    plane at ``at`` (centre of the line when halign='center') and extrudes +Z by ``depth``. Union it onto a
    surface to emboss, subtract it to engrave."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath

    if not s.strip():
        return Manifold()
    tp = TextPath((0, 0), s, size=size * 1.4, prop=FontProperties(family=font))
    polys = [np.asarray(p, float) for p in tp.to_polygons() if len(p) >= 3]
    if not polys:
        return Manifold()
    from manifold3d import FillRule

    cs = CrossSection([p[:-1] if np.allclose(p[0], p[-1]) else p for p in polys], FillRule.EvenOdd)
    xmin, ymin, xmax, ymax = cs.bounds()
    dx = -(xmin + xmax) / 2 if halign == "center" else -xmin
    dy = -(ymin + ymax) / 2
    solid = Manifold.extrude(cs.translate((dx, dy)), depth)
    return solid.translate(tuple(at))


def keycap(w_u: float = 1.0, legend: str = "", at=(0.0, 0.0, 0.0), unit: float = 18.0, height: float = 3.0,
           gap: float = 1.0, legend_size: float = 3.2, r: float = 1.2, emboss: bool = True) -> Manifold:
    """A low-profile keycap of width ``w_u`` key units (1u = ``unit`` mm pitch) with an embossed legend on top,
    centred at ``at`` (x, y = key centre, z = bottom of the cap)."""
    cx, cy, z = at
    w, h = w_u * unit - gap, unit - gap
    cap = slot(cx, cy, w, h, depth=height, r=r, z0=z)
    if legend and emboss:
        cap = cap + text(legend, legend_size, at=(cx, cy, z + height), depth=0.3)
    return cap


def keycap_legend(legend: str, at=(0.0, 0.0, 0.0), height: float = 3.0, legend_size: float = 3.2,
                  w_u: float = 1.0, unit: float = 18.0) -> Manifold | None:
    """The printed legend for ``keycap(..., emboss=False)``: a thin layer on the cap top, exported as the part's
    ``decor`` file so it renders in a contrasting colour (embossed same-colour legends are unreadable)."""
    if not legend:
        return None
    size = min(legend_size, 0.8 * (w_u * unit - 1.0) / max(1, len(legend)) * 1.6)
    cx, cy, z = at
    return text(legend, size, at=(cx, cy, z + height), depth=0.15)


# KiCad ships keyswitch footprints (Button_Switch_Keyboard) but no 3D models for them, which pushed agents onto
# tactile-button footprints that cannot take the keyswitch they order (desktop i8). Generate the model instead.
KEYSWITCH_CENTER = {"mx": (-2.54, -5.08)}  # switch centre in the KiCad footprint's model frame (Y up)


def keyswitch_solid(kind: str = "mx") -> Manifold:
    """The keyswitch body in the KiCad footprint's model frame (see ``keyswitch_model``)."""
    if kind not in KEYSWITCH_CENTER:
        raise ValueError(f"unknown keyswitch kind {kind!r}; known: {sorted(KEYSWITCH_CENTER)}")
    cx, cy = KEYSWITCH_CENTER[kind]
    body = box(14.0, 14.0, 5.0, at=(cx - 7.0, cy - 7.0, 0.0))
    top = rounded_box(14.6, 14.6, 6.6, r=1.0, at=(cx - 7.3, cy - 7.3, 5.0))
    stem = box(4.0, 1.3, 3.6, at=(cx - 2.0, cy - 0.65, 11.6)) + box(1.3, 4.0, 3.6, at=(cx - 0.65, cy - 2.0, 11.6))
    pins = [cylinder(0.75, 3.3, at=(x, y, -3.3)) for x, y in ((0.0, 0.0), (-6.35, -2.54))]
    posts = [cylinder(1.9, 3.0, at=(cx, cy, -3.0))] + [cylinder(0.85, 3.0, at=(cx + dx, cy, -3.0)) for dx in (-5.08, 5.08)]
    return union(body, top, stem, *pins, *posts)


def keyswitch_model(path: str | Path, kind: str = "mx") -> Path:
    """Write a STEP model of an MX-style PCB-mount keyswitch in the frame of KiCad's ``SW_Cherry_MX_*_PCB``
    footprints (bottom housing 14 x 14 x 5 mm, top housing to 11.6 mm, cross stem to 15.2 mm, pins below the board).
    Reference it from the footprint as ``${KIPRJMOD}/<path relative to the project>``. Needs the ``cad`` extra."""
    import tempfile

    from .mechfab import to_step

    solid = keyswitch_solid(kind)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "switch.stl"
        export(solid, stl)
        if not to_step(stl, path):
            raise RuntimeError("STEP export needs the cad extra (cadquery-ocp)")
    return path
