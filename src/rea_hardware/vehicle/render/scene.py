"""Surfaces and props: Indian city road with lane markings and kerbs, painted IRC:99 hump, pothole, FS skidpad
with cones and timing lines, and a neutral studio grid (``Look.environment = "studio"``).

Every builder returns a list of ``Prop`` (mesh + PBR material, optionally a texture) in world coordinates, plus a
``height(x, y)`` function the quality gate uses to check that nothing sits below the visible surface.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import assets


@dataclass
class Prop:
    name: str
    mesh: object
    material: str = "default"
    texture: object = None
    color: str | None = None
    roughness: float | None = None
    opacity: float = 1.0
    receive_only: bool = False  # ground-like (not a shadow caster)
    lighting: bool = True


@dataclass
class Scene:
    props: list = field(default_factory=list)
    extent: tuple = (0, 1, 0, 1)
    ground_z: float = 0.0
    hump: dict | None = None
    potholes: list = field(default_factory=list)
    profile: list | None = None
    surface: str = "dry"
    kind: str = "road"
    notes: list = field(default_factory=list)

    def height(self, x, y=0.0):
        z = np.zeros_like(np.asarray(x, float))
        if self.hump:
            h = self.hump
            xc = h["x0"] + h["chord"] / 2
            R = (h["chord"] ** 2 / 4 + h["height"] ** 2) / (2 * h["height"])
            d = np.abs(np.asarray(x) - xc)
            inside = d <= h["chord"] / 2
            z = np.where(inside, np.sqrt(np.maximum(R**2 - np.minimum(d, h["chord"] / 2) ** 2, 0)) - (R - h["height"]),
                         z)
        for p in self.potholes:  # pothole floor (the rim is irregular; this is the dynamics 2D profile)
            xx = np.asarray(x, float)
            z = np.where((xx >= p["x0"]) & (xx <= p["x0"] + p["width"]), z - p["depth"], z)
        if self.profile and len(self.profile) == 2 and not self.hump and not self.potholes:
            px, pz = np.asarray(self.profile[0], float), np.asarray(self.profile[1], float)
            z = z + np.interp(np.asarray(x, float), px, pz, left=0.0, right=0.0)
        return z


def _pv():
    import pyvista as pv

    return pv


def plane(x0, x1, y0, y1, z=0.0, tile=None, res=(1, 1)):
    """Textured plane; ``tile`` = metres per texture repeat."""
    pv = _pv()
    p = pv.Plane(center=((x0 + x1) / 2, (y0 + y1) / 2, z), direction=(0, 0, 1), i_size=x1 - x0, j_size=y1 - y0,
                 i_resolution=res[0], j_resolution=res[1])
    if tile:
        pts = p.points
        p.active_texture_coordinates = np.column_stack([(pts[:, 0] - x0) / tile, (pts[:, 1] - y0) / tile])
    return p


def _stripe_texture(colors, n=8, w=256, h=64, wear=0.08, seed=1):
    """Alternating colour bands along u, with painted-on-asphalt wear (deterministic noise)."""
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.uint8)
    cols = [np.array(tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))) for c in colors]
    band = (np.arange(w) * n // w) % len(cols)
    for j in range(w):
        img[:, j] = cols[band[j]]
    noise = rng.random((h, w))
    worn = noise < wear
    img[worn] = (img[worn] * 0.45 + np.array([60, 60, 60]) * 0.55).astype(np.uint8)
    return img


# ------------------------------------------------------------------------------------------- road
def road_scene(x_lo, x_hi, surface="dry", hump=None, potholes=(), start_finish=None, studio=False):
    """Two-lane Indian city road along +x (vehicle in the left lane: traffic keeps left in India), 3.5 m lanes,
    white edge lines and a broken centre line (IRC:35), black/yellow painted kerbs, concrete footpath, trees and
    street lights for speed cues."""
    pv = _pv()
    sc = Scene(kind="studio" if studio else "road", surface=surface, hump=hump, potholes=list(potholes))
    x0, x1 = x_lo - 40.0, x_hi + 80.0
    # the vehicle drives on y = 0: put it in the left lane (lane centre y = 0, carriageway y in [-5.25, 1.75])
    yl, yr = 1.75, -5.25
    sc.extent = (x0, x1, -25.0, 25.0)
    if studio:
        sc.props += studio_floor(x0, x1, -25, 25)
    else:
        diff = assets.pbr_texture("asphalt_02", "diff")
        wet = surface == "wet"
        holes = [(p["x0"], p["width"]) for p in potholes]
        sc.props += _asphalt(x0, x1, yr - 0.6, yl + 0.6, diff, wet, holes)
        mk = "paint_white"
        # edge lines (150 mm) and broken centre line (3 m line, 4.5 m gap; IRC:35 urban)
        for y in (yl - 0.10, yr + 0.10):
            sc.props.append(Prop("edge line", _strip(x0, x1, y, 0.075), mk, roughness=0.5 if not wet else 0.2))
        dashes = [_strip(k, k + 3.0, -1.75, 0.05) for k in np.arange(math.floor(x0 / 7.5) * 7.5, x1, 7.5)]
        sc.props.append(Prop("centre line", _merge(dashes), mk, roughness=0.5 if not wet else 0.2))
        # kerbs: alternating black / yellow 1 m blocks, 150 mm high, both sides
        for y, s in ((yl + 0.6, 1), (yr - 0.6, -1)):
            ys = (y, y + 0.18 * s)
            for colr, off in (("paint_yellow", 0.0), ("paint_black", 1.0)):
                blocks = [pv.Box(bounds=(k + off, k + off + 0.98, min(ys), max(ys), 0, 0.15))
                          for k in np.arange(math.floor(x0 / 2) * 2, x1, 2.0)]
                sc.props.append(Prop("kerb", _merge(blocks), colr))
            # footpath (concrete pavers) and the verge beyond
            fp0, fp1 = (y + 0.18 * s, y + 2.6 * s)
            ftex = assets.pbr_texture("concrete_floor_worn_001", "diff")
            sc.props.append(Prop("footpath", plane(x0, x1, min(fp0, fp1), max(fp0, fp1), 0.15, tile=2.0), "kerb_concrete",
                                 texture=ftex, receive_only=True))
            gy0, gy1 = (y + 2.6 * s, y + 25 * s)
            sc.props.append(Prop("verge", plane(x0, x1, min(gy0, gy1), max(gy0, gy1), 0.10), "default",
                                 color="#7b7258", roughness=0.95, receive_only=True))
            # trees and street lights every 18 m / 30 m
            for k in np.arange(math.floor(x0 / 18) * 18, x1, 18.0):
                ty = y + 7.5 * s + 1.2 * math.sin(k)
                sc.props.append(Prop("tree trunk", pv.Cylinder(center=(k, ty, 1.3), direction=(0, 0, 1), radius=0.14,
                                                               height=2.6, resolution=12), "default", color="#5b4636",
                                     roughness=0.9))
                canopy = pv.ParametricEllipsoid(2.0, 2.0, 1.6).translate((k, ty, 3.6), inplace=False)
                sc.props.append(Prop("tree canopy", canopy, "default", color="#4f6b34", roughness=0.9))
            for k in np.arange(math.floor(x0 / 30) * 30 + 9, x1, 30.0):
                py = y + 0.8 * s
                pole = _merge([pv.Cylinder(center=(k, py, 4.0), direction=(0, 0, 1), radius=0.07, height=8.0),
                               pv.Cylinder(center=(k, py - 0.9 * s, 7.95), direction=(0, 1, 0), radius=0.05,
                                           height=1.8),
                               pv.Box(bounds=(k - 0.25, k + 0.25, py - 1.95 * s - 0.15, py - 1.95 * s + 0.15, 7.82,
                                              7.95))])
                sc.props.append(Prop("street light", pole, "steel_zinc"))
    if hump:
        sc.props += hump_props(hump, yr if not studio else -2.5, yl if not studio else 2.5)
        if not studio:
            sc.props += speed_breaker_sign(hump["x0"] - 18.0, 2.9)
    for ph in potholes:
        sc.props += pothole_props(ph)
    if start_finish:
        sc.props += timing_gates(start_finish, yl, yr)
    return sc


def _asphalt(x0, x1, y0, y1, diff, wet, holes=()):
    """Asphalt carriageway in strips (leaving rectangular gaps where potholes are drawn as their own meshes)."""
    rough = 0.28 if wet else 0.88
    col = "#5a5c60" if wet else "#ffffff"
    spans = [(x0, x1)]
    for hx, hw in holes:
        new = []
        for a, b in spans:
            if b <= hx - 0.6 or a >= hx + hw + 0.6:
                new.append((a, b))
            else:
                if a < hx - 0.6:
                    new.append((a, hx - 0.6))
                if b > hx + hw + 0.6:
                    new.append((hx + hw + 0.6, b))
        spans = new
    out = []
    for a, b in spans:
        out.append(Prop("asphalt", plane(a, b, y0, y1, 0.0, tile=4.0), "default", texture=diff, color=col,
                        roughness=rough, receive_only=True))
    if diff is None:
        out[-1].color = "#4a4c50"
    return out


def _strip(xa, xb, y, hw, z=0.002):
    return _pv().Box(bounds=(xa, xb, y - hw, y + hw, 0.0, z))


def _merge(ms):
    ms = [m for m in ms if m is not None]
    out = ms[0].copy()
    for m in ms[1:]:
        out = out.merge(m)
    return out


def hump_props(h, y0, y1):
    """IRC:99-1988 circular hump (chord 3.7 m, 100 mm), painted with alternating yellow / black bands
    (IRC:99 / IRC:35: humps to be painted in alternate black and yellow or white bands), plus its side faces."""
    pv = _pv()
    xs = np.linspace(h["x0"], h["x0"] + h["chord"], 90)
    sc = Scene(hump=h)
    zs = sc.height(xs) + 0.001
    ys = np.linspace(y0, y1, 2)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    Z = np.repeat(zs[:, None], len(ys), axis=1)
    grid = pv.StructuredGrid(X, Y, Z).extract_surface()
    pts = grid.points
    grid.active_texture_coordinates = np.column_stack([(pts[:, 1] - y0) / (y1 - y0), (pts[:, 0] - h["x0"]) / h["chord"]])
    nb = int(round((y1 - y0) / 0.6)) * 2  # 600 mm bands across the carriageway
    tex = assets.texture_from_array(_stripe_texture(["#f2c200", "#151515"], n=nb, w=1024, h=128, wear=0.06))
    grid = grid.compute_normals(auto_orient_normals=True)
    out = [Prop("IRC:99 hump", grid, "paint_yellow", texture=tex, color="#ffffff", roughness=0.55)]
    for y in (y0, y1):
        n = len(xs)
        pts = np.vstack([np.column_stack([xs, np.full(n, y), zs]), np.column_stack([xs, np.full(n, y), np.zeros(n)])])
        faces = np.concatenate([[4, i, i + 1, n + i + 1, n + i] for i in range(n - 1)])
        out.append(Prop("hump side", pv.PolyData(pts, faces), "default", color="#3a3a3a", roughness=0.9))
    return out


def speed_breaker_sign(x, y):
    """IRC:67 warning sign (red-bordered triangle) on a post: SPEED BREAKER ahead (hump pictogram)."""
    pv = _pv()
    post = pv.Cylinder(center=(x, y, 1.1), direction=(0, 0, 1), radius=0.035, height=2.2)
    s = 0.45
    tri = pv.Triangle([[x, y - s, 2.05], [x, y + s, 2.05], [x, y, 2.05 + 1.6 * s]]).extrude((0.02, 0, 0), capping=True)
    inner = pv.Triangle([[x - 0.002, y - s * 0.72, 2.11], [x - 0.002, y + s * 0.72, 2.11],
                         [x - 0.002, y, 2.05 + 1.6 * s - 0.12]])
    bump = pv.Disc(center=(x - 0.004, y, 2.15), inner=0, outer=0.12, normal=(1, 0, 0), c_res=24).clip(
        normal=(0, 0, -1), origin=(x, y, 2.15))
    return [Prop("sign post", post, "steel_zinc"), Prop("sign", tri.extract_surface(), "default", color="#c0161c",
                                                         roughness=0.4),
            Prop("sign face", inner, "paint_white"), Prop("sign glyph", bump, "paint_black")]


def pothole_props(ph, y_c=0.0, across=0.9, seed=3):
    """A real pothole: irregular rim, steep broken walls, rough bottom ``depth`` below the road, centred on the
    wheel line.  (The dynamics road is 2D: the same depth profile along x under the tyres.)"""
    pv = _pv()
    rng = np.random.default_rng(seed)
    x0, w, d = ph["x0"], ph["width"], ph["depth"]
    xc = x0 + w / 2
    n = 48
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    jag = 1 + 0.10 * np.sin(3 * a + 1.3) + 0.06 * np.sin(7 * a) + 0.04 * rng.standard_normal(n)
    rim = np.column_stack([xc + (w / 2) * np.cos(a) * jag, y_c + (across / 2) * np.sin(a) * jag, np.zeros(n)])
    floor = np.column_stack([xc + (w / 2) * 0.8 * np.cos(a) * jag, y_c + (across / 2) * 0.8 * np.sin(a) * jag,
                             -d + 0.012 * rng.standard_normal(n)])
    pts = np.vstack([rim, floor, [[xc, y_c, -d]]])
    faces = []
    for i in range(n):
        j = (i + 1) % n
        faces += [[4, i, j, n + j, n + i], [3, n + i, n + j, 2 * n]]
    hole = pv.PolyData(pts, np.concatenate([np.array(f) for f in faces])).compute_normals(auto_orient_normals=True)
    # asphalt patch around the hole (fills the gap left in the carriageway strips), with the hole cut out
    pad = 0.6
    patch = plane(x0 - pad, x0 + w + pad, -5.85, 2.35, 0.0, tile=4.0, res=(60, 160)).triangulate()
    inside = _inside_poly(patch.cell_centers().points[:, :2], rim[:, :2])
    patch = patch.extract_cells(np.flatnonzero(~inside)).extract_surface()
    diff = assets.pbr_texture("asphalt_02", "diff")
    return [Prop("asphalt patch", patch, "default", texture=diff, color="#ffffff", roughness=0.88, receive_only=True),
            Prop("pothole", hole, "default", color="#2e2b27", roughness=0.97)]


def _inside_poly(p, poly):
    x, y = p[:, 0], p[:, 1]
    inside = np.zeros(len(p), bool)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cond = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1)
        inside ^= cond
    return inside


def timing_gates(sf, yl, yr):
    """D1 start / finish: painted lines across the lane, timing-light posts (green start, red finish)."""
    pv = _pv()
    out = []
    for x, col, lab in ((sf[0], "#1e9e4a", "start"), (sf[1], "#c62828", "finish")):
        out.append(Prop(f"{lab} line", pv.Box(bounds=(x - 0.15, x + 0.15, yr, yl, 0, 0.003)), "paint_white"))
        for y in (yl + 0.35, yr - 0.35):
            out.append(Prop(f"{lab} post", pv.Cylinder(center=(x, y, 0.75), direction=(0, 0, 1), radius=0.05,
                                                       height=1.5), "default", color=col, roughness=0.4))
            out.append(Prop(f"{lab} beam", pv.Box(bounds=(x - 0.06, x + 0.06, y - 0.06, y + 0.06, 1.5, 1.62)),
                            "plastic_black"))
        out.append(Prop(f"{lab} banner", pv.Box(bounds=(x - 0.03, x + 0.03, yr - 0.35, yl + 0.35, 2.6, 3.0)),
                        "default", color=col, roughness=0.5))
        for y in (yl + 0.35, yr - 0.35):
            out.append(Prop(f"{lab} gantry", pv.Cylinder(center=(x, y, 2.3), direction=(0, 0, 1), radius=0.045,
                                                         height=1.6), "steel_zinc"))
    return out


# ------------------------------------------------------------------------------------------- skidpad
def skidpad_scene(scene, surface="dry", studio=False):
    """FS skidpad (FS-Rules D4: two 15.25 m inner circles, centres 18.25 m apart, 3 m lane): track asphalt pad,
    cones on the inner and outer circles, painted driving-line guides, timing line at the crossing and the
    entry / exit lane."""
    pv = _pv()
    R = scene.get("R", 9.125)
    sc = Scene(kind="studio" if studio else "skidpad", surface=surface)
    sc.extent = (-45, 60, -40, 40)
    if studio:
        sc.props += studio_floor(-45, 60, -40, 40)
    else:
        diff = assets.pbr_texture("asphalt_02", "diff")  # grey city asphalt reads better than the near-black track set
        wet = surface == "wet"
        sc.props.append(Prop("pad", plane(-45, 60, -40, 40, 0.0, tile=5.0), "default", texture=diff,
                             color="#f0f0f0" if not wet else "#6a6a6a", roughness=0.85 if not wet else 0.3,
                             receive_only=True))
        grass = []
        for b in ((-200, -45, -200, 200), (60, 200, -200, 200), (-45, 60, 40, 200), (-45, 60, -200, -40)):
            grass.append(plane(b[0], b[1], b[2], b[3], -0.01))
        sc.props.append(Prop("grass", _merge(grass), "default", color="#5f7a3c", roughness=0.95, receive_only=True))
    # driving-line guides (dashed white) and the timing line through the crossing
    guides = []
    for cy in (-R, R):
        for a in np.arange(0, 2 * math.pi, 2 * math.pi / 48):
            p0 = np.array([R * math.cos(a), cy + R * math.sin(a)])
            p1 = np.array([R * math.cos(a + 0.06), cy + R * math.sin(a + 0.06)])
            guides.append(_seg_strip(p0, p1, 0.05))
    sc.props.append(Prop("driving line guide", _merge(guides), "paint_white", roughness=0.6))
    sc.props.append(Prop("timing line", pv.Box(bounds=(-0.1, 0.1, -3.2, 3.2, 0, 0.003)), "paint_white"))
    sc.props.append(Prop("entry lane", _merge([_strip(-15.0, -3.0, y, 0.05) for y in (-1.5, 1.5)]), "paint_white"))
    sc.props.append(Prop("exit lane", _merge([_strip(3.0, 25.0, y, 0.05) for y in (-1.5, 1.5)]), "paint_white"))
    small, big = [], []
    for c in scene.get("cones", []):
        small.append(cone((c[0], c[1])))
    for x in (0.0,):
        for y in (-3.6, 3.6):
            big.append(cone((x, y), big=True))
    sc.props.append(Prop("cones", _merge([m for m, _ in small]), "cone_orange"))
    sc.props.append(Prop("cone bands", _merge([b for _, b in small]), "paint_white"))
    sc.props.append(Prop("timing cones", _merge([m for m, _ in big]), "cone_orange"))
    sc.props.append(Prop("timing cone bands", _merge([b for _, b in big]), "paint_white"))
    for y in (-3.9, 3.9):  # timing light posts
        sc.props.append(Prop("timing post", pv.Cylinder(center=(0, y, 0.6), direction=(0, 0, 1), radius=0.04,
                                                        height=1.2), "default", color="#1e9e4a"))
    return sc


def autocross_scene(scene, surface="dry", studio=False):
    """FS D6.1 autocross pad: asphalt pad covering the path extent, 3 m lane edge lines and cones."""
    pts = np.asarray(scene.get("path", [[0, 0], [50, 0]]), float)
    x0, x1 = float(pts[:, 0].min()) - 25.0, float(pts[:, 0].max()) + 25.0
    y0, y1 = float(pts[:, 1].min()) - 25.0, float(pts[:, 1].max()) + 25.0
    sc = Scene(kind="studio" if studio else "autocross", surface=surface)
    sc.extent = (x0, x1, y0, y1)
    if studio:
        sc.props += studio_floor(x0, x1, y0, y1)
    else:
        diff = assets.pbr_texture("asphalt_02", "diff")
        wet = surface == "wet"
        sc.props.append(Prop("pad", plane(x0, x1, y0, y1, 0.0, tile=5.0), "default", texture=diff,
                             color="#f0f0f0" if not wet else "#6a6a6a", roughness=0.85 if not wet else 0.3,
                             receive_only=True))
    guides = [_seg_strip(pts[i], pts[i + 1], 0.06) for i in range(0, len(pts) - 1, 2)]
    if guides:
        sc.props.append(Prop("centre line guide", _merge(guides), "paint_white", roughness=0.6))
    return sc


def _seg_strip(p0, p1, hw):
    pv = _pv()
    d = p1 - p0
    n = np.array([-d[1], d[0]]) / max(np.linalg.norm(d), 1e-9) * hw
    pts = np.array([[*(p0 + n), 0.002], [*(p0 - n), 0.002], [*(p1 - n), 0.002], [*(p1 + n), 0.002]])
    return pv.PolyData(pts, np.array([4, 0, 1, 2, 3]))


def cone(xy, big=False):
    """FS-style traffic cone with a reflective band: (cone mesh, band mesh)."""
    pv = _pv()
    h, r = (0.505, 0.14) if big else (0.325, 0.11)
    base = pv.Box(bounds=(xy[0] - r * 1.25, xy[0] + r * 1.25, xy[1] - r * 1.25, xy[1] + r * 1.25, 0, 0.025))
    body = pv.Cone(center=(xy[0], xy[1], 0.025 + h / 2), direction=(0, 0, 1), height=h, radius=r, resolution=24)
    band = pv.Cylinder(center=(xy[0], xy[1], 0.025 + h * 0.55), direction=(0, 0, 1), radius=r * 0.47 + 0.004,
                       height=h * 0.12, resolution=24)
    return _merge([base, body]), band


# ------------------------------------------------------------------------------------------- studio
def studio_floor(x0, x1, y0, y1, minor=0.5, major=5.0):
    """Neutral studio: warm off-white floor (the structure stills' look) with a fine engineering grid."""
    pv = _pv()
    floor = plane(x0, x1, y0, y1, 0.0)
    lines_min, lines_maj = [], []
    for x in np.arange(math.ceil(x0 / minor) * minor, x1, minor):
        (lines_maj if abs(x / major - round(x / major)) < 1e-6 else lines_min).append(
            pv.Box(bounds=(x - 0.004, x + 0.004, y0, y1, 0, 0.001)))
    for y in np.arange(math.ceil(y0 / minor) * minor, y1, minor):
        (lines_maj if abs(y / major - round(y / major)) < 1e-6 else lines_min).append(
            pv.Box(bounds=(x0, x1, y - 0.004, y + 0.004, 0, 0.001)))
    return [Prop("studio floor", floor, "default", color="#ece9e2", roughness=0.35, receive_only=True),
            Prop("grid minor", _merge(lines_min), "default", color="#d3cfc6", roughness=0.5, receive_only=True),
            Prop("grid major", _merge(lines_maj), "default", color="#b9b3a7", roughness=0.5, receive_only=True)]
