"""Vehicle geometry for the renderer: frame, bought parts, running gear, trim and body panels.

Everything is built in chassis coordinates at the reference configuration (x forward, y left, z up, origin on the
ground under the rear axle, metres) and assigned to the rigid body that carries it; the renderer moves each body
with its recorded pose.  Sources, best first (``VehicleLook.frame_source`` / ``parts_source``):

* **Frame** - the phase-1 structure export (STL / GLB / VTP mesh in metres or millimetres, same axes) found at
  ``$REA_FRAME_MESH`` or under ``<run>/../structure/export*/frame*.{glb,stl,vtp,ply,obj}`` or
  ``src/rea_hardware/vehicle/structure/export*/``; else tube sweeps of the member centre-lines in
  ``structure/rough_frame.yaml`` (the phase-0 rough frame, real section diameters).
* **Bought parts** - the parts catalogue under ``src/rea_hardware/vehicle/data/parts/``: any ``*.yaml`` entry with
  ``mesh`` (path relative to the yaml), ``material`` (a tag of ``assets.MATERIALS``), ``body`` (chassis / steer /
  forklow / fwheel / rwheel / swingarm; guessed from the name if absent) and a placement ``position`` [m] plus
  optional ``rotation_deg`` (x, y, z) or a 4x4 ``matrix``.  A catalogue part replaces the stand-in with the same
  ``role`` (tyre_front, rim_front, disc_front, fork, shock, motor, handlebar, headlamp, seat, ...).
* **Stand-ins** - parametric models of every role, sized from the vehicle parameters, clearly named ``standin:*``.

Body panels are their own group so ``VehicleLook.body_panels`` can make them opaque, glass, hidden or sectioned.
"""

from __future__ import annotations

import glob
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REPO_VEHICLE = Path(__file__).resolve().parent.parent
PARTS_DIR = REPO_VEHICLE / "data" / "parts"


@dataclass
class Part:
    name: str
    mesh: object  # pyvista.PolyData in reference chassis coordinates
    material: str = "default"
    body: str = "chassis"
    group: str = "running"  # frame / running / trim / panel / sensor
    role: str = ""
    source: str = "standin"
    opacity: float = 1.0
    color: str | None = None  # overrides the material colour


@dataclass
class VehicleGeometry:
    parts: list = field(default_factory=list)
    shock: dict = field(default_factory=dict)  # top eye (chassis), bottom eye (swingarm), radii, free length
    sources: dict = field(default_factory=dict)  # what was loaded from where (for the HUD / report)
    points: dict = field(default_factory=dict)  # named reference points (grips, floor, pegs, seat ...)

    def by_body(self):
        out = {}
        for p in self.parts:
            out.setdefault(p.body, []).append(p)
        return out


# ------------------------------------------------------------------------------------------- primitives
def _pv():
    import pyvista as pv

    return pv


def tube(p0, p1, r, n=24, cap=True):
    pv = _pv()
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    L = float(np.linalg.norm(d))
    return pv.Cylinder(center=(p0 + p1) / 2, direction=d / max(L, 1e-9), radius=r, height=L, resolution=n,
                       capping=cap)


def polyline_tube(pts, r, n=20):
    pv = _pv()
    pts = np.asarray(pts, float)
    poly = pv.lines_from_points(pts)
    return poly.tube(radius=r, n_sides=n, capping=True)


def box(lo, hi):
    return _pv().Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))


def rounded_box(c, size, r, res=6):
    """Superquadric-ish rounded box (seat, cases)."""
    pv = _pv()
    sq = pv.ParametricSuperEllipsoid(xradius=size[0] / 2, yradius=size[1] / 2, zradius=size[2] / 2, n1=r, n2=r,
                                     u_res=res * 6, v_res=res * 4, w_res=2)
    return sq.translate(c, inplace=False)


def revolve_profile(prof, centre, axis="y", res=96):
    """Revolve an (r, a) profile (radius, axial offset) about an axis through ``centre``."""
    pv = _pv()
    prof = np.asarray(prof, float)
    th = np.linspace(0, 2 * math.pi, res, endpoint=False)
    n = len(prof)
    pts = []
    for t in th:
        c, s = math.cos(t), math.sin(t)
        for r, a in prof:
            if axis == "y":
                pts.append([r * c, a, r * s])
            else:
                pts.append([r * c, r * s, a])
    pts = np.array(pts) + np.asarray(centre, float)
    faces = []
    for i in range(res):
        j = (i + 1) % res
        for k in range(n - 1):
            a, b, c2, d = i * n + k, j * n + k, j * n + k + 1, i * n + k + 1
            faces.append([4, a, b, c2, d])
    return pv.PolyData(pts, np.array(faces).ravel()).compute_normals(auto_orient_normals=False, split_vertices=True,
                                                                     feature_angle=50)


def helix(p0, p1, r_coil, wire, turns, n=360):
    """Coil spring from p0 to p1 (tube along a helix)."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    L = np.linalg.norm(d)
    ez = d / L
    ex = np.cross(ez, [0.0, 1.0, 0.0]) if abs(ez[1]) < 0.9 else np.cross(ez, [1.0, 0.0, 0.0])
    ex /= np.linalg.norm(ex)
    ey = np.cross(ez, ex)
    t = np.linspace(0, 1, n)
    a = 2 * math.pi * turns * t
    pts = p0 + np.outer(t * L, ez) + r_coil * (np.outer(np.cos(a), ex) + np.outer(np.sin(a), ey))
    return polyline_tube(pts, wire, n=10)


def merge(meshes):
    pv = _pv()
    meshes = [m for m in meshes if m is not None and m.n_points]
    if not meshes:
        return None
    out = meshes[0].copy()
    for m in meshes[1:]:
        out = out.merge(m)
    return out.extract_surface() if hasattr(out, "extract_surface") and not isinstance(out, pv.PolyData) else out


# ------------------------------------------------------------------------------------------- wheels
def tyre_mesh(centre, R, section_w, rim_r, n_tread=40):
    """Motorcycle tyre: revolved round-crown profile + tread grooves (dark blocks) so the spin reads on camera."""
    pv = _pv()
    rho = section_w / 2
    prof = []
    for a in np.linspace(-math.pi / 2, math.pi / 2, 25):  # crown arc
        prof.append([R - rho + rho * math.cos(a), rho * math.sin(a)])
    prof = [[rim_r + 0.004, -rho * 0.82]] + [[R - rho * 0.9, -rho * 0.98]] + prof + [[R - rho * 0.9, rho * 0.98],
                                                                                         [rim_r + 0.004, rho * 0.82]]
    prof = sorted(prof, key=lambda p: p[1])
    body = revolve_profile(prof, centre, "y", res=120)
    grooves = []
    for k in range(n_tread):
        a = 2 * math.pi * k / n_tread
        for side in (-1, 1):
            g = pv.Box(bounds=(-0.006, 0.006, -0.008, 0.008, -0.022, 0.022))
            g.rotate_y(-math.degrees(a), inplace=True)
            off = np.array([math.cos(a), 0.0, math.sin(a)]) * (R - 0.004)
            g.translate(np.asarray(centre) + off + np.array([0, side * rho * 0.42, 0]), inplace=True)
            grooves.append(g)
    sidewall = []
    for side in (-1, 1):  # light sidewall band with gaps: a rotation cue on the dark tyre
        for k in range(8):
            a0 = 2 * math.pi * k / 8
            arc = [np.asarray(centre) + np.array([math.cos(a) * (R - rho * 0.95), side * (rho * 0.93),
                                                  math.sin(a) * (R - rho * 0.95)])
                   for a in np.linspace(a0, a0 + 0.45, 8)]
            sidewall.append(polyline_tube(arc, 0.0035, n=6))
    return body, merge(grooves), merge(sidewall)


def rim_mesh(centre, rim_r, width, spokes=5, hub_r=0.055):
    """Cast alloy rim: rim band (with flanges), hub, Y-spokes."""
    pv = _pv()
    c = np.asarray(centre, float)
    band = revolve_profile([[rim_r - 0.012, -width / 2], [rim_r + 0.006, -width / 2], [rim_r, -width / 2 + 0.01],
                            [rim_r, width / 2 - 0.01], [rim_r + 0.006, width / 2], [rim_r - 0.012, width / 2],
                            [rim_r - 0.016, 0.0], [rim_r - 0.012, -width / 2]], c, "y", res=96)
    hub = pv.Cylinder(center=c, direction=(0, 1, 0), radius=hub_r, height=width * 0.9, resolution=40)
    sp = []
    for k in range(spokes):
        a = 2 * math.pi * k / spokes
        for da in (-0.13, 0.13):
            e0 = np.array([math.cos(a), 0, math.sin(a)])
            e1 = np.array([math.cos(a + da), 0, math.sin(a + da)])
            sp.append(tube(c + hub_r * 0.8 * e0, c + (rim_r - 0.012) * e1, 0.011, 12))
    valve = tube(c + np.array([0, 0, rim_r - 0.01]), c + np.array([0, 0, rim_r + 0.02]), 0.004, 8)
    return band, merge([hub] + sp), valve


def disc_mesh(centre, r_out, r_in, y, holes=18):
    """Brake disc with a ring of drilled holes (dark dots: a second spin cue)."""
    pv = _pv()
    c = np.asarray(centre, float) + np.array([0, y, 0])
    disc = pv.Disc(center=c, inner=r_in, outer=r_out, normal=(0, 1, 0), r_res=2, c_res=96).extrude((0, 0.004, 0),
                                                                                                   capping=True)
    dots = []
    for k in range(holes):
        a = 2 * math.pi * k / holes
        rr = 0.5 * (r_out + r_in)
        p = c + np.array([math.cos(a) * rr, 0.0045, math.sin(a) * rr])
        dots.append(pv.Disc(center=p, inner=0, outer=0.0045, normal=(0, 1, 0), c_res=12))
        dots.append(pv.Disc(center=p - np.array([0, 0.0049, 0]), inner=0, outer=0.0045, normal=(0, 1, 0), c_res=12))
    carrier = []
    for k in range(5):
        a = 2 * math.pi * k / 5 + 0.3
        carrier.append(tube(c + 0.045 * np.array([math.cos(a), 0, math.sin(a)]) + [0, 0.002, 0],
                            c + (r_in + 0.006) * np.array([math.cos(a), 0, math.sin(a)]) + [0, 0.002, 0], 0.008, 8))
    return disc.extract_surface(), merge(dots), merge(carrier)


# ------------------------------------------------------------------------------------------- frame
def frame_tubes(spec_path=None):
    """Tube sweeps of the rough frame's members (frame: true) from rough_frame.yaml; (mesh, info)."""
    import yaml

    from ..structure import frame as FR

    spec = yaml.safe_load(Path(spec_path or FR.DEFAULT_YAML).read_text())
    pts, _ = FR._resolve_points(spec)
    secs = spec["sections"]
    meshes = []
    names = []
    for mem in spec["members"]:
        if not mem.get("frame"):
            continue
        sec = secs[mem["section"]]
        sides = ("L", "R") if mem.get("side") == "both" else ("",)
        for s in sides:
            chain = []
            for p in mem["path"]:
                if isinstance(p, list):
                    xyz = np.asarray(p, float)
                    if s == "R":
                        xyz = xyz * [1, -1, 1]
                else:
                    key = f"{p}_{s}" if s and f"{p}_{s}" in pts else p
                    xyz = pts[key]
                chain.append(np.asarray(xyz, float) * 1e-3)
            if sec["shape"] in ("rect_solid", "rect_tube"):
                r = 0.5 * min(sec.get("b", 30), sec.get("h", 30)) * 1e-3
            else:
                r = 0.5 * sec.get("od", sec.get("d", 25.0)) * 1e-3
            r = max(r, 0.004)
            meshes.append(_bent_tube(chain, r, sec.get("od", 30) * 2e-3))
            names.append(mem["name"] + (f"_{s}" if s else ""))
    head = [pts["ht_bot"] * 1e-3, pts["ht_top"] * 1e-3]
    return merge(meshes), {"source": f"rough_frame.yaml rev {spec.get('revision')} (tube centre-lines)",
                           "members": names, "head_tube": head, "points_mm": {k: v.tolist() for k, v in pts.items()}}


def _bent_tube(chain, r, clr):
    """Polyline with rounded bends (bend radius ~2 x OD) swept as a tube."""
    chain = [np.asarray(c, float) for c in chain]
    if len(chain) == 2:
        return tube(chain[0], chain[1], r, 22)
    out = [chain[0]]
    for i in range(1, len(chain) - 1):
        a, b, c = chain[i - 1], chain[i], chain[i + 1]
        u = (a - b) / np.linalg.norm(a - b)
        w = (c - b) / np.linalg.norm(c - b)
        cosang = float(np.clip(u @ w, -1, 1))
        ang = math.acos(cosang)
        if ang > math.radians(170):
            out.append(b)
            continue
        t = min(clr / math.tan(ang / 2), 0.45 * np.linalg.norm(a - b), 0.45 * np.linalg.norm(c - b))
        p0, p1 = b + u * t, b + w * t
        for s in np.linspace(0, 1, 7):  # quadratic Bezier through the corner
            out.append((1 - s) ** 2 * p0 + 2 * (1 - s) * s * b + s * s * p1)
    out.append(chain[-1])
    return polyline_tube(np.array(out), r, n=20)


def find_frame_export(hint_dirs=()):
    env = os.environ.get("REA_FRAME_MESH")
    if env and Path(env).exists():
        return Path(env)
    rank = {".stl": 0, ".vtp": 1, ".ply": 2, ".obj": 3, ".glb": 4}  # plain meshes first (glTF carries Y-up transforms)
    for d in hint_dirs:  # an explicit hint (the export of the frame the dynamics used) wins over recency
        hits = [p for ext in rank for p in glob.glob(str(Path(d) / "export" / f"frame.{ext}"))]
        if hits:
            return Path(sorted(hits, key=lambda p: rank[os.path.splitext(p)[1]])[0])
    pats = []
    for d in list(hint_dirs) + [REPO_VEHICLE / "structure", Path("/media/NG/rea-hardware/runs/mushak-phase1b/structure")]:
        d = Path(d)
        for ext in ("glb", "stl", "vtp", "ply", "obj"):
            pats += glob.glob(str(d / "**" / f"*frame*.{ext}"), recursive=True)
    rank = {".stl": 0, ".vtp": 1, ".ply": 2, ".obj": 3, ".glb": 4}  # plain meshes first (glTF carries Y-up transforms)
    pats = sorted(pats, key=lambda p: (-os.path.getmtime(os.path.dirname(p)), rank[os.path.splitext(p)[1]]))
    return Path(pats[0]) if pats else None


def load_mesh(path, scale=None):
    """Read STL / GLB / VTP / PLY / OBJ -> one PolyData in metres (mm meshes are detected by size and scaled)."""
    pv = _pv()
    m = pv.read(str(path))
    if isinstance(m, pv.MultiBlock):
        m = m.combine().extract_surface()
    if not isinstance(m, pv.PolyData):
        m = m.extract_surface()
    if scale is not None:
        m = m.scale(scale, inplace=False)
    elif max(abs(np.asarray(m.bounds))) > 20.0:  # millimetres
        m = m.scale(1e-3, inplace=False)
    return m.triangulate().compute_normals(split_vertices=True, feature_angle=40)


# ------------------------------------------------------------------------------------------- parts catalogue
PARTS_EXPORT = Path(os.environ.get("REA_PARTS_EXPORT", "/media/NG/rea-hardware/runs/mushak-phase1b/parts"))
# bodies that ride the fork lowers (the rest of the fork rides the steered upper assembly); hidden internals
FORK_LOWER = ("slider", "dust_seal", "axle", "spacer")
HIDDEN = ("oil", "spring_left", "spring_right", "piston_fluid", "internals", "damper_oil",
          # switch-cluster cable stubs: the catalogue models hang them 240 mm straight down from the bar, through the
          # rider's knees; on the vehicle the harness runs inside the bar cover (harness routing is phase 4)
          "harness_tail")


def _rot_y(deg):
    a = math.radians(deg)
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


def catalogue_mounts(hp, rake_deg):
    """Part frame -> reference chassis coordinates (R, t in metres) for every catalogue part, from the
    catalogue interfaces (vehicle/parts, data/parts/catalogue.yaml) and the model hardpoints:

    * wheel-frame parts at the axle hardpoints (front: tyre, wheel, disc, caliper; rear: tyre, wheel, shoes);
    * the fork in the steer frame, placed so its ``axle`` interface sits on the model's front axle;
    * the handlebar at the fork's ``stem_top``; levers / master cylinder / switches at the bar's interfaces;
      mirrors on the lever ``mirror_boss`` es;
    * the seat so its ``h_point_rider`` (sitting point on the cushion) lies 75 mm under the model's H-point;
    * stands at stand-in frame lugs, swung to the riding (retracted) pose.
    The rear shock is returned separately (it is stretched between its eyes every frame)."""
    from ..parts import catalogue as C

    mm = 1e-3
    r = math.radians(rake_deg)
    R_s = np.array([[math.cos(r), 0, -math.sin(r)], [0, 1, 0], [math.sin(r), 0, math.cos(r)]])  # steer -> vehicle
    I = np.eye(3)  # noqa: E741
    fa, ra = np.asarray(hp["front_axle"], float), np.asarray(hp["rear_axle"], float)
    O_s = fa - R_s @ (C.point("front_fork", "axle") * mm)
    bar_o = O_s + R_s @ (C.point("front_fork", "stem_top") * mm)

    def on_bar(name):
        return bar_o + R_s @ (C.point("handlebar", name) * mm)

    seat_t = np.asarray(hp["seat"], float) - np.array([0, 0, 0.075]) - C.point("seat", "h_point_rider") * mm
    M = {
        "front_tyre": (I, fa, "fwheel"), "front_wheel": (I, fa, "fwheel"), "front_disc": (I, fa, "fwheel"),
        "front_caliper": (I, fa, "forklow"), "rear_tyre": (I, ra, "rwheel"), "rear_wheel": (I, ra, "rwheel"),
        "rear_drive_hub": (I, ra, "rwheel"),
        "rear_brake_shoes": (I, ra, "swingarm"), "front_fork": (R_s, O_s, "steer"), "handlebar": (R_s, bar_o, "steer"),
        "switch_left": (R_s, on_bar("switch_left"), "steer"), "switch_right": (R_s, on_bar("switch_right"), "steer"),
        "cbs_lever": (R_s, on_bar("lever_left"), "steer"),
        "front_master_cylinder": (R_s, on_bar("master_cylinder_right"), "steer"),
        "seat": (I, seat_t, "chassis"),
        "side_stand": (_rot_y(80.0), np.array([0.60, 0.150, 0.215]), "chassis"),
        "centre_stand": (_rot_y(85.0), np.array([0.40, 0.0, 0.205]), "chassis"),
    }
    for side, lever in (("left", "cbs_lever"), ("right", "front_master_cylinder")):
        Rl, tl, _ = M[lever]
        # mirror thread axis vertical in vehicle axes (rotated by the rake the heads would sit at the shoulders)
        M[f"mirror_{side}"] = (I, tl + Rl @ (C.point(lever, "mirror_boss") * mm), "steer")
    pts = {"grip_L": on_bar("grip_left"), "grip_R": on_bar("grip_right"),
           "pillion_sit": seat_t + C.point("seat", "h_point_pillion") * mm,
           "rider_sit": seat_t + C.point("seat", "h_point_rider") * mm,
           "shock_length": float(np.linalg.norm(C.point("rear_shock", "upper_eye") - C.point("rear_shock", "lower_eye"))
                                 * mm)}
    return M, pts


def catalogue_parts(hp, rake_deg, export=PARTS_EXPORT):
    """Parts (with the catalogue's PBR materials) placed on the bodies, shock pieces (shock-local, +z from the
    lower eye), reference points, notes."""
    from . import assets

    parts, shock, notes = [], [], []
    if not export.exists():
        return parts, shock, {}, [f"no parts export at {export}: stand-ins used"]
    try:
        mounts, pts = catalogue_mounts(hp, rake_deg)
    except Exception as e:  # noqa: BLE001
        return parts, shock, {}, [f"catalogue unreadable ({e}): stand-ins used"]
    for key in list(mounts) + ["rear_shock"]:
        js = export / f"{key}.json"
        if not js.exists():
            notes.append(f"{key}: not exported")
            continue
        info = json.loads(js.read_text())
        for b in info["bodies"]:
            name = b["name"]
            if any(h in name for h in HIDDEN):
                continue
            stl = export / b["stl"]
            if not stl.exists():
                continue
            mesh = load_mesh(stl, scale=1e-3 if info.get("units", "mm").startswith("mm") else None)
            tag = f"cat:{key}:{name}"
            col = "#%02x%02x%02x" % tuple(int(255 * min(max(c, 0.0), 1.0) ** (1 / 2.2)) for c in b["base_color"])
            assets.MATERIALS[tag] = dict(color=col, metallic=float(b.get("metallic", 0.0)),
                                         roughness=float(b.get("roughness", 0.5)))
            if key == "rear_shock":
                # rigid with whichever eye it sits nearer (this unit is mounted body-down); the spring stretches
                zc = 0.5 * (mesh.bounds[4] + mesh.bounds[5])
                role = "spring" if name == "spring" else ("top" if zc > 0.5 * pts["shock_length"] else "bottom")
                # the catalogue model has its piggyback reservoir on local +x; the renderer maps local y to the
                # vehicle's lateral axis, so turn the unit about its axis to put the reservoir OUTBOARD on whichever
                # side the frame mounts the shock (catalogue: ~35 mm side clearance needed)
                low = hp.get("shock_lower")
                if low is not None:
                    mesh = mesh.rotate_z(90.0 if float(low[1]) >= 0 else -90.0, point=(0, 0, 0), inplace=False)
                shock.append((role, mesh, tag))
                continue
            R, t, body = mounts[key]
            if key == "front_fork" and any(s in name for s in FORK_LOWER):
                body = "forklow"
            T = np.eye(4)
            T[:3, :3], T[:3, 3] = R, t
            parts.append(Part(f"{key}:{name}", mesh.transform(T, inplace=False), tag, body, group="running",
                              role=key, source=f"catalogue:{key} ({info.get('key')})"))
    return parts, shock, pts, notes
def build(model: dict, hp: dict, look=None, run_dir=None, pillion=None) -> VehicleGeometry:
    """Geometry for one replay.  ``model`` is the parameter YAML (dict), ``hp`` the hardpoints."""
    pv = _pv()
    hp = {k: np.asarray(v, float) for k, v in hp.items()}
    wf, wr = model["wheels"]["front"], model["wheels"]["rear"]
    fa, ra, A, es, piv, rot = (hp["front_axle"], hp["rear_axle"], hp["steer_point"], hp["steer_dir"], hp["pivot"],
                               hp["rotor"])
    top = hp["head_top"]
    eo = np.array([es[2], 0.0, -es[0]])  # forward normal to the steer axis
    g = VehicleGeometry()
    P = g.parts.append

    # ---------------- catalogue parts (replace stand-ins with the same role)
    cat, cat_shock, cat_pts, notes = [], [], {}, ["parts catalogue disabled"]
    if look is None or getattr(look, "parts_source", "auto") != "standin":
        cat, cat_shock, cat_pts, notes = catalogue_parts(hp, model["geometry"]["rake_deg"])
    keys = {p.role for p in cat}
    # catalogue part key -> the stand-in roles it replaces
    replaces = {"front_tyre": ["tyre_f"], "rear_tyre": ["tyre_r"], "front_wheel": ["rim_f"],
                "rear_wheel": ["rim_r", "drum"], "front_disc": ["disc"], "front_caliper": ["calliper"],
                "front_fork": ["fork"], "handlebar": ["handlebar", "grip"], "cbs_lever": ["lever"],
                "mirror_left": ["mirror"], "seat": ["seat"], "side_stand": ["stand"]}
    have = {r for k in keys for r in replaces.get(k, [])}
    g.sources["parts"] = {"catalogue": sorted(keys) + (["rear_shock"] if cat_shock else []), "notes": notes}

    def want(role):
        return role not in have

    # ---------------- wheels (tyre, rim, disc / drum)
    for which, c, w, body in (("f", fa, wf, "fwheel"), ("r", ra, wr, "rwheel")):
        R, rho = w["radius"], w["crown_radius"]
        rim_r = R - 0.9 * 2 * rho * 0.95  # bead seat (90-series profile)
        if want(f"tyre_{which}"):
            body_m, grooves, side = tyre_mesh(c, R, 2 * rho, rim_r)
            P(Part(f"standin:tyre_{which}", body_m, "rubber", body, role=f"tyre_{which}"))
            P(Part(f"standin:tread_{which}", grooves, "rubber_grip", body, role=f"tyre_{which}", color="#060606"))
            P(Part(f"standin:sidewall_{which}", side, "plastic_grey", body, role=f"tyre_{which}", color="#8a8d91"))
        if want(f"rim_{which}"):
            band, spokes, valve = rim_mesh(c, rim_r, 2 * rho * 0.75)
            P(Part(f"standin:rim_{which}", band, "aluminium_machined", body, role=f"rim_{which}"))
            P(Part(f"standin:spokes_{which}", spokes, "aluminium_black", body, role=f"rim_{which}"))
            P(Part(f"standin:valve_{which}", valve, "steel_bright", body, role=f"rim_{which}"))
    if want("disc"):
        disc, dots, carrier = disc_mesh(fa, 0.110, 0.080, -0.058)
        P(Part("standin:disc_front (220 mm)", disc, "stainless", "fwheel", role="disc"))
        P(Part("standin:disc_holes", dots, "plastic_black", "fwheel", role="disc", color="#101010"))
        P(Part("standin:disc_carrier", carrier, "aluminium_black", "fwheel", role="disc"))
    if want("drum"):
        P(Part("standin:drum_rear (130 mm)", pv.Cylinder(center=ra + [0, -0.07, 0], direction=(0, 1, 0), radius=0.075,
                                                        height=0.045, resolution=48), "cast_iron", "swingarm",
               role="drum"))

    # ---------------- front suspension: stanchions (steer body) slide in sliders (fork lower body)
    track = 0.080
    crown_s = 0.44  # bottom bridge along the steer axis above A (rough_frame.yaml fork_crown_s 730 mm from ground)
    crown_leg = fa + crown_s * es  # legs are parallel to the steer axis, offset forward through the axle
    crown = crown_leg
    for y in (-track, track):
        off = np.array([0, y, 0])
        axle_leg = fa + off
        if want("fork"):
            P(Part("standin:stanchion", tube(axle_leg + 0.17 * es, crown_leg + off + 0.03 * es, 0.0165, 28),
                   "chrome", "steer", role="fork"))
            P(Part("standin:slider", tube(axle_leg - 0.035 * es, axle_leg + 0.27 * es, 0.0235, 32),
                   "aluminium_cast", "forklow", role="fork"))
            P(Part("standin:dust_seal", tube(axle_leg + 0.27 * es, axle_leg + 0.29 * es, 0.0215, 24), "rubber",
                   "forklow", role="fork"))
    g.points["fork_crown"] = crown
    if want("fork"):
        P(Part("standin:fork_crown", rounded_box(crown, (0.07, 2 * track + 0.07, 0.04), 0.3), "aluminium_black",
               "steer", role="fork"))
        P(Part("standin:steerer", tube(A + crown_s * es, top + 0.04 * es, 0.017, 20), "steel_e_coat", "steer",
               role="fork"))
        P(Part("standin:front_axle", tube(fa + [0, -0.10, 0], fa + [0, 0.10, 0], 0.009, 12), "steel_bright", "forklow",
               role="fork"))
        P(Part("standin:fender_front", _fender(fa, wf["radius"], 0.12), "plastic_black", "forklow", group="trim",
               role="fender"))
    if want("calliper"):
        cal_c = fa + np.array([0, -0.068, 0]) + 0.095 * (-np.array([math.cos(0.6), 0, -math.sin(0.6)]))
        P(Part("standin:calliper (2-pot)", rounded_box(cal_c, (0.045, 0.035, 0.07), 0.4, 4), "aluminium_black",
               "forklow", role="calliper"))
    # ---------------- bars, headlamp, dash
    hb = top + 0.10 * es + np.array([-0.05, 0, 0])
    gl, gr = hb + np.array([0, 0.31, 0]), hb + np.array([0, -0.31, 0])
    g.points["grip_L"], g.points["grip_R"] = gl, gr
    if want("handlebar"):
        bar = [hb + [0.02, 0.24, -0.01], hb + [0.0, 0.14, 0.0], hb + [0.01, -0.14, 0.0], hb + [0.02, -0.24, -0.01]]
        P(Part("standin:handlebar", polyline_tube(np.vstack([gl + [0.02, -0.06, -0.01], bar, gr + [0.02, 0.06, -0.01]]),
                                                  0.011), "steel_bright", "steer", role="handlebar"))
        P(Part("standin:riser", tube(top + 0.02 * es, hb, 0.018), "aluminium_black", "steer", role="handlebar"))
        for gp, s in ((gl, 1), (gr, -1)):
            P(Part("standin:grip", tube(gp - [0, 0.055 * s, 0], gp + [0, 0.065 * s, 0], 0.017, 20), "rubber_grip",
                   "steer", role="grip"))
            P(Part("standin:lever", polyline_tube([gp + [0.02, -0.07 * s, 0.01], gp + [0.07, -0.02 * s, 0.0],
                                                    gp + [0.075, 0.07 * s, -0.01]], 0.005), "aluminium_machined",
                   "steer", role="lever"))
            stem = [gp + [-0.02, -0.08 * s, 0.0], gp + [0.0, -0.06 * s, 0.22], gp + [0.04, -0.02 * s, 0.35]]
            P(Part("standin:mirror_stem", polyline_tube(stem, 0.005), "steel_e_coat", "steer", role="mirror"))
            mc = gp + [0.05, -0.02 * s, 0.38]
            P(Part("standin:mirror", rounded_box(mc, (0.03, 0.13, 0.08), 0.5), "plastic_black", "steer", role="mirror"))
    # bar centre: the catalogue handlebar's grips when present (handlebar-mounted headlamp and dash, as on the
    # reference), else the stand-in bar
    bc = 0.5 * (cat_pts["grip_L"] + cat_pts["grip_R"]) if "grip_L" in cat_pts else hb
    if want("headlamp"):
        hl = bc + 0.11 * eo + np.array([0.0, 0.0, -0.075])
        P(Part("standin:headlamp bracket", tube(bc + np.array([0.0, 0.0, -0.02]), hl - 0.03 * eo, 0.012, 16),
               "aluminium_black", "steer", group="trim", role="headlamp"))
        P(Part("standin:headlamp housing", rounded_box(hl, (0.12, 0.22, 0.13), 0.45), "plastic_black", "steer",
               group="trim", role="headlamp"))
        P(Part("standin:headlamp lens", rounded_box(hl + 0.055 * eo, (0.03, 0.19, 0.10), 0.35), "lens_clear", "steer",
               group="trim", role="headlamp"))
    if want("dash"):
        dc = bc + 0.02 * eo + np.array([0.0, 0.0, 0.06])
        P(Part("standin:7in dash", rounded_box(dc, (0.06, 0.20, 0.13), 0.4), "plastic_black", "steer", group="trim",
               role="dash"))

    # ---------------- frame
    src = getattr(look, "frame_source", "auto") if look is not None else "auto"
    hints = []
    if run_dir:  # the export of the frame file the dynamics read (structure_<suffix> for frame_p1_<suffix>.yaml)
        stem = Path(str(model["geometry"].get("frame", ""))).stem
        if stem.startswith("frame_p1_"):
            hints.append(Path(run_dir).parent / f"structure_{stem[len('frame_p1_'):]}")
        hints += [Path(run_dir).parent / "structure", Path(run_dir).parent.parent / "structure"]
    from ..paths import RUNS as _RUNS

    hints.append(_RUNS / "structure")  # the current phase (rev 6) before any older export
    fpath = find_frame_export(hints) if src != "rough" else None
    if fpath is not None:
        fm = load_mesh(fpath)
        g.sources["frame"] = f"structure export {fpath}"
        hpj = fpath.parent / "hardpoints.json"
        if hpj.exists():
            fh = json.loads(hpj.read_text())
            g.sources["frame_hardpoints"] = fh
            pv_frame = np.asarray(fh["swingarm_pivot"]["left"], float)[[0, 2]]
            off = 1000 * np.asarray([piv[0], piv[2]]) - pv_frame
            # reported, not hidden: the swingarm is drawn about the dynamics pivot
            g.sources["pivot_offset_mm"] = {"dynamics_minus_frame_xz": off.round(1).tolist(),
                                            "frame_pivot_mm": pv_frame.tolist(),
                                            "dynamics_pivot_mm": (1000 * np.array([piv[0], piv[2]])).tolist()}
    else:
        fm, finfo = frame_tubes()
        g.sources["frame"] = finfo["source"]
        g.points["frame_points_mm"] = finfo["points_mm"]
        ht = finfo["head_tube"]
        P(Part("frame:head_tube", tube(ht[0], ht[1], 0.027, 30), "steel_powder_coat", "chassis", group="frame",
               role="frame", source="rough_frame.yaml"))
    P(Part("frame", fm, "steel_powder_coat", "chassis", group="frame", role="frame",
           source=g.sources["frame"]))

    # ---------------- swingarm (unit swing: motor + gearbox case on the left, arm on the right)
    fpts = _frame_points_m(model)  # frame YAML points (metres) for the rev-6 swingarm / gear case, if available
    drive = _drive_meshes(model) if fpts is not None else None
    ys = 0.115
    if drive and (want("motor") or want("gearbox")):
        for nm, mesh, mat in drive["parts"]:
            P(Part(nm, mesh, mat, "swingarm", role="gearbox" if "gearbox" in nm else "motor", source=drive["source"]))
        g.sources["drive"] = drive["source"]
    else:
        if want("motor"):
            P(Part("standin:motor QS138-class", pv.Cylinder(center=rot + [0, 0.17, 0], direction=(0, 1, 0),
                                                            radius=0.069, height=0.12, resolution=48), "motor",
                   "swingarm", role="motor"))
            P(Part("standin:motor end cap", pv.Cylinder(center=rot + [0, 0.235, 0], direction=(0, 1, 0), radius=0.055,
                                                         height=0.012, resolution=40), "aluminium_machined", "swingarm",
                   role="motor"))
            fins = [pv.Cylinder(center=rot + [0, 0.13 + 0.012 * k, 0], direction=(0, 1, 0), radius=0.073,
                                height=0.004, resolution=48) for k in range(7)]
            P(Part("standin:motor fins", merge(fins), "aluminium_cast", "swingarm", role="motor"))
        if want("gearbox"):
            gb = [rot + [0.0, ys + 0.045, 0.0], 0.5 * (rot + ra) + [0, ys + 0.045, 0.01], ra + [0.0, ys + 0.045, 0.0]]
            P(Part("standin:gearbox case 10:1", polyline_tube(gb, 0.062, 28), "aluminium_cast", "swingarm",
                   role="gearbox"))
            P(Part("standin:gearbox cover", polyline_tube([p + [0, 0.03, 0] for p in gb], 0.05, 28),
                   "aluminium_machined", "swingarm", role="gearbox"))
    if want("swingarm"):
        if fpts is not None and "sa_jog" in fpts:
            # rev 6: cast left arm pivot -> jog -> gear-case lugs at the motor axis; right arm pivot -> axle
            pl, pr = fpts["pivot_L"], fpts["pivot_R"]
            P(Part("standin:swingarm L (cast arm to the gear case)",
                   polyline_tube([pl + [0, -0.02, 0], fpts["sa_jog"], fpts["sa_motor"] + [0.03, 0, -0.03]], 0.024),
                   "aluminium_cast", "swingarm", role="swingarm"))
            P(Part("standin:swingarm R", polyline_tube([pr + [0, 0.02, 0], 0.5 * (pr + fpts["sa_axle_R"]),
                                                       fpts["sa_axle_R"]], 0.020), "aluminium_cast", "swingarm",
                   role="swingarm"))
            P(Part("standin:swingarm pivot cross", tube(pl + [0, -0.03, 0], pr + [0, 0.03, 0], 0.030, 24),
                   "aluminium_cast", "swingarm", role="swingarm"))
            for q in (pl, pr):
                P(Part("standin:pivot bush", tube(q + [0, -0.02, 0], q + [0, 0.02, 0], 0.024, 24), "rubber",
                       "swingarm", role="swingarm"))
            # shock lower-eye lug on whichever side the frame puts the shock (geometry.shock; hardpoints.json
            # shock.side): from that side's axle support up to the eye
            el = hp.get("shock_lower")
            if el is not None:
                side = "L" if el[1] > 0 else "R"
                ax_s = fpts[f"sa_axle_{side}"]
                P(Part("standin:shock lower-eye lug", polyline_tube([ax_s + [0, 0.015 if side == "L" else -0.015, 0.02],
                                                                    el + [0, 0.0, -0.005]], 0.012), "aluminium_cast",
                       "swingarm", role="swingarm"))
                g.points["shock_side"] = side
            P(Part("standin:rear axle", tube(fpts["sa_axle_R"] + [0, -0.03, 0], fpts["sa_axle_L"] + [0, 0.02, 0], 0.011,
                                             12), "steel_bright", "swingarm", role="swingarm"))
        else:
            P(Part("standin:swingarm R", polyline_tube([piv + [0, -0.11, -0.02], 0.5 * (piv + ra) + [0, -ys, 0.0],
                                                       ra + [0.0, -ys, 0.0]], 0.022), "aluminium_cast", "swingarm",
                   role="swingarm"))
            P(Part("standin:swingarm pivot", tube(piv + [0, -0.14, 0], piv + [0, 0.14, 0], 0.028, 24),
                   "aluminium_cast", "swingarm", role="swingarm"))
            P(Part("standin:hanger link", polyline_tube([piv + [0, 0.13, 0], rot + [0.0, 0.12, 0.03]], 0.03),
                   "aluminium_cast", "swingarm", role="swingarm"))
            P(Part("standin:rear axle", tube(ra + [0, -0.13, 0], ra + [0, 0.13, 0], 0.011, 12), "steel_bright",
                   "swingarm", role="swingarm"))
        P(Part("standin:rear hugger", _fender(ra, wr["radius"], 0.11, a0=60, a1=150), "plastic_black", "swingarm",
               group="trim", role="fender"))
    # ---------------- rear shock (coil-over, drawn per frame between its eyes: see render.shock_matrices)
    fh = g.sources.get("frame_hardpoints")
    if "shock_top" in hp and "shock_lower" in hp:  # the dynamics' own eyes (model/hardpoints.py: the frame YAML)
        upper = np.asarray(hp["shock_top"], float)
        lower = np.asarray(hp["shock_lower"], float)
        if fh:  # report, do not hide, any disagreement with the structure export the frame mesh came from
            d = np.r_[np.asarray(fh["shock"]["top_eye"], float) * 1e-3 - upper,
                      np.asarray(fh["shock"]["lower_eye_on_swingarm"], float) * 1e-3 - lower]
            g.sources["shock_eye_offset_mm"] = float(1e3 * np.abs(d).max())
    elif fh:  # phase-1 frame: shock eyes from the structure export (top on the frame, lower on the swingarm)
        upper = np.asarray(fh["shock"]["top_eye"], float) * 1e-3
        lower = np.asarray(fh["shock"]["lower_eye_on_swingarm"], float) * 1e-3
    else:
        mr = model.get("suspension", {}).get("rear", {}).get("motion_ratio", 0.55)
        arm = abs(ra[0] - piv[0])
        lower = np.array([piv[0] - mr * arm, -0.115, piv[2] + 0.015])  # gives the model's motion ratio
        upper = np.array([lower[0] - 0.035, -0.115, lower[2] + 0.30])
    g.shock = {"top": upper, "bottom_ref": lower, "pivot": piv, "role": "shock",
               "length": cat_pts.get("shock_length", float(np.linalg.norm(upper - lower))),
               "parts": cat_shock or _standin_shock(float(np.linalg.norm(upper - lower))),
               "source": "catalogue:rear_shock" if cat_shock else "standin"}

    # ---------------- trim on the chassis: floor, pack, seat, controller, lamps, stand, pegs
    seat_hp = hp["seat"]
    # the H-point sits ~75 mm above the compressed cushion (catalogue seat: its h_point_rider)
    seat_top = cat_pts["rider_sit"][2] if "rider_sit" in cat_pts else seat_hp[2] - 0.075
    if "grip_L" in cat_pts:
        g.points["grip_L"], g.points["grip_R"] = cat_pts["grip_L"], cat_pts["grip_R"]
    if "pillion_sit" in cat_pts:
        g.points["pillion_hip"] = cat_pts["pillion_sit"] + np.array([0.0, 0.0, 0.075])
    fz = (fh or {}).get("floor_z_mm")
    if fz:  # rev 6: floorboard on the floor-rail tops, flat pack slab hanging between the rails
        fz = float(fz) * 1e-3
        fb_t = 0.006
        g.points["floor_z"] = fz + fb_t + 0.004  # mat top
        fx0, fx1 = 0.48, 0.97
        P(Part("standin:floorboard", rounded_box([0.5 * (fx0 + fx1), 0, fz + fb_t / 2], (fx1 - fx0, 0.44, fb_t), 0.2),
               "plastic_black", "chassis", group="trim", role="floor"))
        P(Part("standin:floor mat", box([0.56, -0.16, fz + fb_t], [0.94, 0.16, fz + fb_t + 0.004]), "rubber_grip",
               "chassis", group="trim", role="floor"))
    else:
        g.points["floor_z"] = 0.420  # floorboard top: on the phase-1 frame upper rails (footboard mounts z 350 + rail)
        P(Part("standin:floorboard", rounded_box([0.80, 0, 0.405], (0.52, 0.40, 0.024), 0.2), "plastic_black",
               "chassis", group="trim", role="floor"))
        P(Part("standin:floor mat", box([0.58, -0.15, 0.416], [0.96, 0.15, 0.420]), "rubber_grip", "chassis",
               group="trim", role="floor"))
    pack = _pack_mesh() if fz else None
    if pack is not None:
        P(Part("battery pack 16S14P (flat slab, battery export)", pack[0], "battery_pack", "chassis", group="trim",
               role="pack", source=pack[1]))
        g.sources["pack"] = pack[1]
    else:
        P(Part("standin:battery pack 16S14P", rounded_box([0.65, 0, 0.292], (0.40, 0.34, 0.11), 0.25),
               "battery_pack", "chassis", group="trim", role="pack"))
    if want("seat"):
        P(Part("standin:seat", _seat(seat_hp, seat_top), "seat_vinyl", "chassis", group="trim", role="seat"))
    ctrl_c = [0.30, 0, 0.575] if fz else [0.17, 0, 0.55]  # rev 6: under the seat between the hoop and risers
    P(Part("standin:controller + charger", rounded_box(ctrl_c, (0.22, 0.16, 0.10), 0.3), "aluminium_black",
           "chassis", group="trim", role="controller"))
    P(Part("standin:tail lamp", rounded_box([-0.27, 0, 0.70], (0.05, 0.16, 0.06), 0.4), "lens_red", "chassis",
           group="trim", role="taillamp"))
    if want("stand"):
        P(Part("standin:side stand (up)", polyline_tube([[0.62, 0.15, 0.22], [0.40, 0.17, 0.24]], 0.012),
               "steel_e_coat", "chassis", group="trim", role="stand"))
    peg = np.asarray((fh or {}).get("pillion_pegs", {}).get("peg_tip_L", [360.0, 235.0, 300.0]), float) * 1e-3
    for s in (1, -1):  # folding pillion footpegs: bracket from the frame peg stub + rubber-topped peg
        tip = peg * [1, s, 1]
        P(Part("standin:pillion peg bracket", rounded_box(tip - [0, 0.045 * s, 0.0], (0.05, 0.03, 0.035), 0.4),
               "aluminium_black", "chassis", group="trim", role="peg"))
        P(Part("standin:pillion peg", tube(tip - [0, 0.03 * s, 0], tip + [0, 0.075 * s, 0], 0.013, 16), "rubber_grip",
               "chassis", group="trim", role="peg"))
        P(Part("standin:grab rail", polyline_tube([[0.05, 0.13 * s, seat_top + 0.01], [-0.12, 0.14 * s, seat_top + 0.03],
                                                   [-0.22, 0.10 * s, seat_top + 0.03]], 0.011), "aluminium_black",
               "chassis", group="trim", role="grab_rail"))
    g.points["pegs"] = peg
    g.points["seat_top"] = seat_top

    # ---------------- body panels (stand-ins until the body CAD exists)
    pan = _panels(A, es, seat_top, floor_z=fz or None)
    for name, mesh in pan.items():
        P(Part(f"panel:{name}", mesh, "abs_gloss", "chassis", group="panel", role="panel"))

    # ---------------- sensors: seat accelerometer (chassis); the helmet one is drawn by the dummy
    sp = np.array([seat_hp[0] - 0.10, -0.150, seat_top - 0.055])  # on the seat base, right side (camera side)
    g.points["seat_sensor"] = sp
    g.sources["catalogue_parts"] = len(cat)
    g.parts.extend(cat)
    return g


def _standin_shock(L):
    """Stand-in coil-over in shock-local coordinates (+z from the lower eye): (role, mesh, material)."""
    pv = _pv()
    return [("top", pv.Cylinder(center=(0, 0, L * 0.72), direction=(0, 0, 1), radius=0.022, height=L * 0.5,
                                resolution=28), "aluminium_black"),
            ("bottom", pv.Cylinder(center=(0, 0, L * 0.30), direction=(0, 0, 1), radius=0.008, height=L * 0.55,
                                   resolution=16), "chrome"),
            ("top", pv.Cylinder(center=(0, 0, L), direction=(0, 1, 0), radius=0.016, height=0.035), "steel_e_coat"),
            ("bottom", pv.Cylinder(center=(0, 0, 0), direction=(0, 1, 0), radius=0.016, height=0.035), "steel_e_coat"),
            ("spring", helix((0, 0, 0.04 * L), (0, 0, 0.90 * L), 0.033, 0.0055, 7.5), "spring_steel")]


def _fender(c, R, w, a0=20, a1=150):
    pts = []
    for a in np.radians(np.linspace(a0, a1, 24)):
        pts.append(np.asarray(c) + np.array([math.cos(a), 0, math.sin(a)]) * (R + 0.035))
    return _ribbon(pts, w)


def _ribbon(pts, w):
    pv = _pv()
    pts = np.asarray(pts)
    n = len(pts)
    P = np.vstack([pts + [0, -w / 2, 0], pts + [0, w / 2, 0]])
    faces = []
    for i in range(n - 1):
        faces.append([4, i, i + 1, n + i + 1, n + i])
    return pv.PolyData(P, np.array(faces).ravel()).compute_normals(auto_orient_normals=True)


def _seat(hp, top):
    """Two-level seat: rider and pillion sections, cushion top at ``top``."""
    m1 = rounded_box([hp[0] - 0.05, 0, top - 0.045], (0.40, 0.29, 0.09), 0.35, 8)
    m2 = rounded_box([hp[0] - 0.36, 0, top - 0.015], (0.30, 0.26, 0.09), 0.35, 8)
    return merge([m1, m2])


def _panels(A, es, seat_top, floor_z=None):
    """Stand-in body panels: leg shield / front apron, floor side covers, rear body.  Clean shell shapes.
    ``floor_z`` (m, rev 6: the floor-rail top) sets the bottom of the leg shield and the floor skirts."""
    pv = _pv()
    out = {}
    # front apron: a curved shell around the head tube
    prof = []
    z0 = 0.38 if floor_z is None else floor_z + 0.01
    for z in np.linspace(z0, 0.92, 12):
        prof.append(z)
    pts, faces = [], []
    nu = 24
    for i, z in enumerate(prof):
        s = (z - z0) / (0.92 - z0)
        x_c = 1.08 + 0.10 * s
        half = 0.23 - 0.07 * s
        for j, u in enumerate(np.linspace(-1, 1, nu)):
            y = half * u
            x = x_c - 0.10 * (1 - u * u) * (0.6 + 0.4 * s) + 0.0
            pts.append([x, y, z])
    for i in range(len(prof) - 1):
        for j in range(nu - 1):
            a = i * nu + j
            faces.append([4, a, a + 1, a + nu + 1, a + nu])
    out["leg shield"] = pv.PolyData(np.array(pts), np.array(faces).ravel()).compute_normals()
    # floor side covers
    for s in (1, -1):
        if floor_z is None:
            out[f"floor side {'L' if s > 0 else 'R'}"] = _ribbon_v([[0.58, 0.205 * s, 0.37], [1.04, 0.205 * s, 0.37]],
                                                                 0.17, s)
        else:  # skirt outboard of the floor rails (outer face |y| 0.230), from the floor down past the rail bottom
            zt = floor_z + 0.012
            out[f"floor side {'L' if s > 0 else 'R'}"] = _ribbon_v([[0.46, 0.238 * s, zt], [1.03, 0.238 * s, zt]],
                                                                 0.095, s)
    # rear body: side panels under the seat
    for s in (1, -1):
        pts = [[0.58, 0.16 * s, seat_top - 0.09], [0.30, 0.17 * s, seat_top - 0.07], [0.02, 0.16 * s, seat_top - 0.05],
               [-0.25, 0.10 * s, seat_top - 0.04]]
        out[f"rear side {'L' if s > 0 else 'R'}"] = _ribbon_v(pts, 0.25, s, taper=True)
    return out


def _ribbon_v(pts, h, s, taper=False):
    pv = _pv()
    pts = np.asarray(pts, float)
    n = len(pts)
    hh = np.linspace(h, h * 0.55, n) if taper else np.full(n, h)
    P = np.vstack([pts, pts - np.column_stack([np.zeros(n), np.zeros(n), hh])])
    faces = [[4, i, i + 1, n + i + 1, n + i] for i in range(n - 1)]
    return pv.PolyData(P, np.array(faces).ravel()).compute_normals()


def describe(g: VehicleGeometry) -> str:
    return json.dumps({"frame": g.sources.get("frame"), "catalogue_parts": g.sources.get("catalogue_parts", 0),
                       "parts_notes": g.sources.get("parts", {}).get("notes", [])[:5]})


# ------------------------------------------------------------------------------------------- rev-6 sources
def _frame_points_m(model: dict):
    """Frame YAML points (metres, vehicle axes, drum-plane shift applied) of the frame named in the model's
    ``geometry.frame``; None when the model names no frame or the frame has no rev-6 gear-case points."""
    ref = (model.get("geometry") or {}).get("frame")
    if not ref:
        return None
    try:
        from ..model.hardpoints import frame_points

        pts, _, _ = frame_points(ref)
    except Exception:  # noqa: BLE001
        return None
    return pts if "sa_motor" in pts else None


def _drive_meshes(model: dict):
    """Gear case (gearbox export, phase 1) + motor envelope on the left, moved in y with the frame's drum plane
    (structure.frame.drum_shift).  Returns {"parts": [(name, mesh, material)], "source"} or None."""
    from ..paths import RUNS, RUNS_P1

    d = next((q for q in (RUNS / "gearbox", RUNS_P1 / "gearbox") if (q / "assembly_vehicle.stl").exists()), None)
    if d is None:
        return None
    try:
        import yaml

        from ..model.hardpoints import resolve_frame_path
        from ..structure import frame as FR

        dy = FR.drum_shift(yaml.safe_load(resolve_frame_path(model["geometry"]["frame"]).read_text()))
    except Exception:  # noqa: BLE001
        dy = 0.0
    out = []
    fpts = _frame_points_m(model)
    for fn, nm, mat in (("assembly_vehicle.stl", "gearbox case + cover (gearbox export)", "aluminium_cast"),
                        ("motor_envelope_vehicle.stl", "motor QS138-class envelope (gearbox export)", "motor")):
        if (d / fn).exists():
            m = load_mesh(d / fn)
            dx = dz = 0.0
            if fn == "motor_envelope_vehicle.stl" and fpts is not None and "sa_motor" in fpts:
                b = m.bounds
                dx = float(fpts["sa_motor"][0]) - 0.5 * (b[0] + b[1])
                dz = float(fpts["sa_motor"][2]) - 0.5 * (b[4] + b[5])
            out.append((nm, m.translate((dx, dy * 1e-3, dz), inplace=False), mat))
    return {"parts": out, "source": f"{d} (y {dy:+.1f} mm with the drum plane)", "dy_mm": dy} if out else None


def _pack_mesh():
    """The flat-slab pack enclosure (battery export, vehicle axes) or a box from its results envelope."""
    from ..paths import RUNS

    d = RUNS / "battery"
    stl = d / "assembly_vehicle.stl"
    if stl.exists():
        return load_mesh(stl), str(stl)
    res = d / "results.json"
    if res.exists():
        env = json.loads(res.read_text()).get("envelope") or {}
        if env.get("lo") and env.get("hi"):
            return box(np.asarray(env["lo"]) * 1e-3, np.asarray(env["hi"]) * 1e-3), f"{res} envelope"
    return None
