"""OCP (OpenCASCADE) geometry of the gearbox concept: involute helical gears (lofted twisted transverse sections),
stepped shafts, bearings, seals, the two-piece CNC 6061-T6 housing (case = drum brake panel, cover = motor side)
and a motor envelope. Everything is built directly in VEHICLE coordinates (mm, x forward, y left, z up).

Exports: STEP (named, coloured bodies), GLB (metres, glTF y-up), per-body STL, and a z-up millimetre STL of the
assembled gearbox and of the motor envelope for the mass-budget film.
"""

from __future__ import annotations

import json
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..parts import occ
from . import design as D
from .geometry import involute_outline, rotate2, twist_angle

Y = np.array([0.0, 1.0, 0.0])

MATERIALS = {  # density g/cm^3, PBR colour
    "scm440_ground": {"density": 7.85, "rgb": [0.72, 0.72, 0.74], "metallic": 1.0, "roughness": 0.25,
                      "note": "SCM440 QT, induction-hardened ground teeth, black-oxide body (KHK KHG)"},
    "steel_42crmo4": {"density": 7.85, "rgb": [0.55, 0.56, 0.58], "metallic": 1.0, "roughness": 0.35,
                      "note": "42CrMo4+QT shafts"},
    "bearing_steel": {"density": 7.81, "rgb": [0.80, 0.80, 0.82], "metallic": 1.0, "roughness": 0.15,
                      "note": "100Cr6 bearing rings (catalogue mass used for the budget)"},
    "al6061_anod": {"density": 2.70, "rgb": [0.20, 0.21, 0.23], "metallic": 0.6, "roughness": 0.45,
                    "note": "EN AW-6061-T6, hard anodised (outside)"},
    "al6061_bare": {"density": 2.70, "rgb": [0.78, 0.79, 0.80], "metallic": 1.0, "roughness": 0.3,
                    "note": "EN AW-6061-T6 cover, machined finish"},
    "fkm": {"density": 1.9, "rgb": [0.35, 0.12, 0.08], "metallic": 0.0, "roughness": 0.7, "note": "FKM lip seal"},
    "motor_env": {"density": 0.0, "rgb": [0.15, 0.35, 0.65], "metallic": 0.3, "roughness": 0.5,
                  "note": "motor envelope (not part of the gearbox mass)"},
}


@dataclass
class Body:
    name: str
    shape: object
    material: str
    group: str  # case / cover / gear / shaft / bearing / seal / motor
    explode: float = 0.0  # y offset (mm) at full explode


# ---------------------------------------------------------------------------------------------- gears
KEYS = [(17.0, 5.0, 2.3), (22.0, 6.0, 2.8), (30.0, 8.0, 3.3), (38.0, 10.0, 3.3), (44.0, 12.0, 3.3)]  # DIN 6885 A
WEB_POCKETS = {"KHG2-60": (36.0, 50.0, 5.0), "KHG2.5-60": (41.0, 62.0, 6.0)}  # (r_in, r_out, depth per side), mm


def key_for(bore: float) -> tuple[float, float]:
    for dmax, w, t2 in KEYS:
        if bore <= dmax:
            return w, t2
    return KEYS[-1][1], KEYS[-1][2]


def gear_solid(part_no: str, centre_xz, y_face0: float, hub_outboard: bool = True, bore: float | None = None,
               n_sec: int = 5, integral: bool = False):
    """KHG gear with its hub, re-bore and keyway (DIN 6885), axis along +y. y_face0 = inboard end of the toothed
    face. The 60-tooth wheels get turned web pockets (secondary operation on the soft web only; rim >= 1.7 x tooth
    depth under the root so Y_B = 1 still holds)."""
    g = D.gear_data(part_no)
    kc = D.cfg()["khg_common"]
    out = involute_outline(g["z"], g["mt"], kc["alpha_t_deg"], g["da"], n_flank=6, n_tip=2, n_root=3)
    secs = []
    for k in range(n_sec):
        s = g["b"] * k / (n_sec - 1)
        p = rotate2(out, twist_angle(s, g["d"], kc["beta_deg"], g["hand"]))
        secs.append(np.c_[p, np.full(len(p), s)])
    teeth = occ.loft(secs, ruled=True)
    R = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    if integral:  # toothed band of an integral pinion shaft: no hub, no bore (the shaft body stops at the faces)
        return occ.transform(teeth, R, (centre_xz[0], y_face0, centre_xz[1]))
    hub0 = g["b"] if hub_outboard else -g["hub_w"]
    hub = occ.cyl(g["hub_d"] / 2, g["hub_w"], (0, 0, hub0))
    s = occ.fuse(teeth, hub)
    bd = bore or g["bore"]
    L = g["b"] + g["hub_w"]
    z0 = min(0.0, hub0)
    key_w, key_t2 = key_for(bd)
    s = occ.cut(s, occ.cyl(bd / 2, L + 4, (0, 0, z0 - 2)))
    s = occ.cut(s, occ.box((-key_w / 2, bd / 2 - 1.0, z0 - 2), (key_w / 2, bd / 2 + key_t2, z0 + L + 2)))
    wp = WEB_POCKETS.get(D._key(part_no))
    if wp:
        ri, ro, dp = wp
        s = occ.cut(s, occ.tube(ro, ri, dp + 0.01, (0, 0, -0.01)))
        s = occ.cut(s, occ.tube(ro, ri, dp + 0.01, (0, 0, g["b"] - dp)))
    # local (gear) frame: z = axis -> vehicle +y ; x -> vehicle x ; y -> vehicle -z
    R = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    return occ.transform(s, R, (centre_xz[0], y_face0, centre_xz[1]))


def _gear_job(args):
    part_no, cxz, y0, outboard, bore, *rest = args
    from OCP.BinTools import BinTools

    sh = gear_solid(part_no, cxz, y0, outboard, bore, integral=bool(rest and rest[0]))
    import io

    buf = io.BytesIO()
    BinTools.Write_s(sh, buf)
    return buf.getvalue()


def _from_bytes(b):
    import io

    from OCP.BinTools import BinTools
    from OCP.TopoDS import TopoDS_Shape

    sh = TopoDS_Shape()
    BinTools.Read_s(sh, io.BytesIO(b))
    return sh


# ---------------------------------------------------------------------------------------------- shafts, bearings
def stepped_shaft(cxz, segments):
    """segments: [(y0, y1, diameter)] along +y at (x, z)."""
    sh = None
    for y0, y1, d in segments:
        c = occ.cyl(d / 2, y1 - y0, (cxz[0], y0, cxz[1]), Y)
        sh = c if sh is None else occ.fuse(sh, c)
    return sh


def bearing_rings(cxz, yc, b):
    d, Dd, B_ = b["d"], b["D"], b["B"]
    pitch = (d + Dd) / 2
    t = (Dd - d) / 2
    inner = occ.tube(d / 2 + 0.28 * t, d / 2, B_, (cxz[0], yc - B_ / 2, cxz[1]), Y)
    outer = occ.tube(Dd / 2, Dd / 2 - 0.28 * t, B_, (cxz[0], yc - B_ / 2, cxz[1]), Y)
    balls = occ.tube(pitch / 2 + 0.22 * t, pitch / 2 - 0.22 * t, B_ * 0.6, (cxz[0], yc - 0.3 * B_, cxz[1]), Y)
    return occ.fuse(inner, outer, balls)


# ---------------------------------------------------------------------------------------------- housing
def _hull(circles, n=48):
    """Convex hull (x, z) of circles [(cx, cz, r)], counter-clockwise."""
    from scipy.spatial import ConvexHull

    pts = []
    for cx, cz, r in circles:
        t = np.linspace(0, 2 * math.pi, n, endpoint=False)
        pts.append(np.c_[cx + r * np.cos(t), cz + r * np.sin(t)])
    P = np.vstack(pts)
    h = ConvexHull(P)
    return P[h.vertices]


def _prism_xz(poly_xz, y0, y1):
    """Extrude an (x, z) polygon along +y from y0 to y1 (vehicle coords)."""
    fr = occ.ax2((0, y0, 0), (0, 1, 0), (1, 0, 0))  # local u -> x, local v -> z x u ... = -z
    uv = [(x, -z) for x, z in poly_xz]
    return occ.prism(uv, y1 - y0, fr)


def housing_circles(offset: float):
    lay = D.layout()
    S = lay["shafts"]
    st = D.cfg()["stages"]
    r_out = D.gear_data(st[1]["wheel"])["da"] / 2
    r_int = D.gear_data(st[0]["wheel"])["da"] / 2
    r_in = 34.0  # input: motor spigot / bearing boss region
    return [(S["output"][0], S["output"][1], r_out + offset), (S["intermediate"][0], S["intermediate"][1], r_int + offset),
            (S["input"][0], S["input"][1], r_in + offset)]


def housing(clear=4.0, wall=6.0):
    lay = D.layout()
    y = lay["y"]
    S = lay["shafts"]
    O = S["output"]  # noqa: E741
    bdat = D.cfg()["bearings"]
    H_out = _hull(housing_circles(clear + wall))
    H_in = _hull(housing_circles(clear))
    H_fl = _hull(housing_circles(clear + wall + 9.0))
    y_split = y["cover"][0]
    ylo, yhi = y["floor_low"], y["floor_high"]
    r_step = lay["r_floor_step"]
    # ---- case
    case = _prism_xz(H_out, ylo[0], y_split)
    case = occ.fuse(case, _prism_xz(H_fl, y_split - 7.0, y_split))  # split flange
    cutter = occ.cut(_prism_xz(H_fl, ylo[0] - 20, yhi[0]), occ.cyl(r_step, 200, (O[0], ylo[0] - 30, O[1]), Y))
    case = occ.cut(case, cutter)
    cav = _prism_xz(H_in, ylo[1], y_split + 1)
    cav_step = occ.cut(_prism_xz(H_fl, ylo[1], yhi[1]), occ.cyl(r_step - wall, 200, (O[0], 0, O[1]), Y))
    cav = occ.cut(cav, cav_step)
    case = occ.cut(case, cav)
    # bearing bosses on the case side (protruding towards the wheel) and seats
    seats = []
    for sh in ("input", "intermediate", "output"):
        (bn, yc), _ = lay["bearings"][sh]
        b = bdat[bn]
        y0, y1 = yc - b["B"] / 2, yc + b["B"] / 2
        c = S[sh]
        case = occ.fuse(case, occ.cyl(b["D"] / 2 + 7, (y1 + 2) - (y0 - 2), (c[0], y0 - 2, c[1]), Y))
        seats.append(occ.cyl(b["D"] / 2, y1 - y0 + 0.01, (c[0], y0, c[1]), Y))
        # shoulder / shaft hole through the boss
        seats.append(occ.cyl(b["D"] / 2 - 3.5, 40, (c[0], y0 - 20, c[1]), Y))
    # output shaft exit + seal bore on the wheel side (30 x 47 x 7 seal ahead of the bearing)
    seats.append(occ.cyl(47 / 2, 7.01, (O[0], lay["bearings"]["output"][0][1] - 8 - 7 - 1, O[1]), Y))
    case = occ.fuse(case, occ.cyl(47 / 2 + 6, 9, (O[0], lay["bearings"]["output"][0][1] - 8 - 9, O[1]), Y))
    # drum brake panel features (inside the drum, r < 65): anchor pin + cam spindle bosses
    for ang, r_ in ((200.0, 9.0), (20.0, 10.0)):
        a = math.radians(ang)
        p = O + 48 * np.array([math.cos(a), math.sin(a)])
        case = occ.fuse(case, occ.cyl(r_, ylo[0] - 22 + 0.01, (p[0], 22, p[1]), Y))
        seats.append(occ.cyl(r_ - 4, 40, (p[0], 10, p[1]), Y))
    # swingarm mounting lugs (3 x M8) at the front of the case, towards the pivot
    M = S["input"]
    np.array([1.0, 0.0])
    lugs = [M + np.array([38.0, -30.0]), M + np.array([38.0, 26.0]),
            S["intermediate"] + np.array([20.0, 70.0])]
    for p in lugs:
        case = occ.fuse(case, occ.cyl(10, y_split - 7 - yhi[0], (p[0], yhi[0], p[1]), Y))
        seats.append(occ.cyl(6.8 / 2, 200, (p[0], 0, p[1]), Y))  # M8 tapped (drill 6.8)
    case = occ.cut_many(case, seats)
    # drain plug M12 at the bottom of the output pocket
    case = occ.cut(case, occ.cyl(5.1, 30, (O[0] - 40, 55, O[1] - 95), (0, 0, 1)))
    # flange bolts (M6) around the split flange
    bolts = _bolt_points(H_fl, H_out, pitch=55.0)
    case = occ.cut_many(case, [occ.cyl(2.5, 15, (bx, y_split - 14, bz), Y) for bx, bz in bolts])  # M6 drill 5.0
    # ---- cover
    cover = occ.fuse(_prism_xz(H_out, y_split, y["cover"][1]), _prism_xz(H_fl, y_split, y_split + 7.0))
    cseats = []
    for sh in ("input", "intermediate", "output"):
        _, (bn, yc) = lay["bearings"][sh]
        b = bdat[bn]
        y0, y1 = yc - b["B"] / 2, yc + b["B"] / 2
        c = S[sh]
        cover = occ.fuse(cover, occ.cyl(b["D"] / 2 + 7, (y1 + 2) - y_split, (c[0], y_split, c[1]), Y))
        cseats.append(occ.cyl(b["D"] / 2, y1 - y0 + 0.01, (c[0], y0, c[1]), Y))
        if sh == "input":  # shaft + 17 x 30 x 6 seal through the cover to the motor
            cseats.append(occ.cyl(30 / 2, 50, (c[0], y1 - 0.5, c[1]), Y))
        else:
            cseats.append(occ.cyl(b["D"] / 2 - 3.5, 50, (c[0], y0 - 5, c[1]), Y))
    # motor spigot / flange ring around the input + 4 x M6 on PCD 100 (motor flange: open question)
    c = S["input"]
    cover = occ.fuse(cover, occ.tube(56, 38, y["motor_face"] - y["cover"][1],
                                     (c[0], y["cover"][1], c[1]), Y))
    for k in range(4):
        a = math.radians(45 + 90 * k)
        cseats.append(occ.cyl(2.5, 40, (c[0] + 50 * math.cos(a), y_split, c[1] + 50 * math.sin(a)), Y))
    cseats += [occ.cyl(3.3, 15, (bx, y_split - 1, bz), Y) for bx, bz in bolts]  # M6 clearance 6.6
    # fill / level plug M12 on the cover at the oil level
    cseats.append(occ.cyl(5.1, 20, (O[0] + 60, y_split - 2, O[1] - 60), Y))
    cover = occ.cut_many(cover, cseats)
    # inside pocket of the cover (keeps the wall at 6 mm under the flange)
    return case, cover, {"H_out": H_out, "H_in": H_in, "H_fl": H_fl, "bolts": bolts, "lugs": [p.tolist() for p in lugs]}


def _bolt_points(H_fl, H_out, pitch=55.0):
    """Points along the flange mid-line (between the outer wall and the flange edge), every <= pitch mm."""
    from shapely.geometry import Polygon

    mid = Polygon(H_out).buffer(4.5).exterior
    n = max(6, int(math.ceil(mid.length / pitch)))
    return [(mid.interpolate(k / n, normalized=True).x, mid.interpolate(k / n, normalized=True).y) for k in range(n)]


# ---------------------------------------------------------------------------------------------- assembly
def build(workers: int = 4) -> list[Body]:
    lay = D.layout()
    S = lay["shafts"]
    y = lay["y"]
    st = D.cfg()["stages"]
    bdat = D.cfg()["bearings"]
    sp = D.cfg()["shafts"]["output"]["spline"]
    shc = D.cfg()["shafts"]
    integ = [s_.get("pinion_form") == "integral_shaft" for s_ in st]
    d_in, d_im = float(shc["input"].get("d_pinion_body", 17.0)), float(shc["intermediate"].get("d_gear_seat", 22.0))
    jobs = [
        (st[0]["pinion"], tuple(S["input"]), y["stage1_face"][0], True, 17.0, integ[0]),
        (st[0]["wheel"], tuple(S["intermediate"]), y["stage1_face"][0], True, d_im, False),
        (st[1]["pinion"], tuple(S["intermediate"]), y["stage2_face"][0], True, d_im, integ[1]),
        (st[1]["wheel"], tuple(S["output"]), y["stage2_face"][0], True, 32.0, False),
    ]
    with ProcessPoolExecutor(workers) as ex:
        gb = list(ex.map(_gear_job, jobs))
    bodies = []
    ex_gear = {0: 95.0, 1: 95.0, 2: 55.0, 3: 55.0}
    for k, ((pn, *_), b) in enumerate(zip(jobs, gb, strict=True)):
        name = f"pinion_teeth_{pn}" if jobs[k][5] else f"gear_{pn}"
        bodies.append(Body(name, _from_bytes(b), "scm440_ground", "gear", ex_gear[k]))
    case, cover, info = housing()
    bodies.append(Body("case_6061", case, "al6061_anod", "case", 0.0))
    bodies.append(Body("cover_6061", cover, "al6061_bare", "cover", 190.0))
    # shafts
    (bi, yi0), (_, yi1) = lay["bearings"]["input"]
    f1, f2 = y["stage1_face"], y["stage2_face"]
    dj_in = float(shc["input"]["d_bearing"])
    seg_in = [(yi0 - 6, yi0 + 6, dj_in)]
    if integ[0]:  # integral stage-1 pinion: shaft body around the toothed band (band is its own body)
        seg_in += [(yi0 + 6, f1[0], d_in), (f1[1], yi1 - 6, d_in)]
    else:
        seg_in += [(yi0 + 6, yi1 - 6, dj_in)]
    seg_in += [(yi1 - 6, yi1 + 6, dj_in), (yi1 + 6, y["motor_face"] + 22, 15.0)]
    bodies.append(Body("shaft_input", stepped_shaft(S["input"], seg_in), "steel_42crmo4", "shaft", 130.0))
    (_, ym0), (_, ym1) = lay["bearings"]["intermediate"]
    dj = float(shc["intermediate"]["d_bearing"])
    seg_im = [(ym0 - 7.5, min(ym0 + 7.5, f2[0]) if integ[1] else ym0 + 7.5, dj)]
    if integ[1]:
        seg_im += [(f2[1], ym1 - 7.5, d_im)] if ym0 + 7.5 >= f2[0] else [(ym0 + 7.5, f2[0], d_im), (f2[1], ym1 - 7.5, d_im)]
    else:
        seg_im += [(ym0 + 7.5, ym1 - 7.5, d_im)]
    seg_im += [(ym1 - 7.5, ym1 + 7.5, dj)]
    bodies.append(Body("shaft_intermediate", stepped_shaft(S["intermediate"], seg_im), "steel_42crmo4", "shaft",
                       130.0))
    (_, yo0), (_, yo1) = lay["bearings"]["output"]
    bodies.append(Body("shaft_output", stepped_shaft(S["output"], [
        (-34.0 - 12, -34.0, 14.0),             # M14 x 1.5 thread for the castle nut (wheel outboard face)
        (-34.0, sp["length"] - 34.0, sp["major_d"]),  # spline into the Jupiter hub (ESTIMATE, measure)
        (sp["length"] - 34.0, yo0 - 8, 26.0),  # seal journal
        (yo0 - 8, yo0 + 8, 30.0), (yo0 + 8, yo1 - 7.5, 32.0), (yo1 - 7.5, yo1 + 7.5, 25.0)]),
                       "steel_42crmo4", "shaft", 130.0))
    # bearings
    for sh in ("input", "intermediate", "output"):
        for j, (bn, yc) in enumerate(lay["bearings"][sh]):
            bodies.append(Body(f"bearing_{sh}_{'AB'[j]}_{bn}", bearing_rings(S[sh], yc, bdat[bn]), "bearing_steel",
                               "bearing", 130.0 + (35.0 if j else -25.0)))
    # seals
    c = S["input"]
    bodies.append(Body("seal_input_17x30x6", occ.tube(15, 8.5, 6, (c[0], lay["bearings"]["input"][1][1] + 6.5, c[1]), Y),
                       "fkm", "seal", 215.0))
    bodies.append(Body("seal_output_30x47x7", occ.tube(23.5, 13, 7, (S["output"][0], yo0 - 16, S["output"][1]), Y),
                       "fkm", "seal", -60.0))
    # motor envelope
    me = D.cfg()["motor_envelope"]
    mot = occ.fuse(occ.cyl(me["od"] / 2, me["length"], (c[0], y["motor_face"], c[1]), Y),
                   occ.cyl(30, 6, (c[0], y["motor_face"] - 0.0, c[1]), Y))
    bodies.append(Body("motor_envelope_QS138_rewind", mot, "motor_env", "motor", 300.0))
    return bodies, info


# ---------------------------------------------------------------------------------------------- properties
def body_props(bodies):
    out = []
    for b in bodies:
        rho = MATERIALS[b.material]["density"] * 1e-6
        v, c, J = occ.props_arrays(occ.volume_props(b.shape))
        out.append({"name": b.name, "material": b.material, "group": b.group, "volume_mm3": v, "mass_kg": v * rho,
                    "com_mm": c, "inertia_kgmm2": J * rho})
    return out


def oil_volume(case_shape, bodies, z_level: float) -> float:
    """Static oil volume (mm^3) inside the case cavity up to z_level minus the immersed gear volume."""
    lay = D.layout()
    y = lay["y"]
    H_in = _hull(housing_circles(4.0))
    cav = _prism_xz(H_in, y["floor_low"][1], y["cover"][0])
    lo = np.r_[H_in.min(0)]
    half = occ.box((lo[0] - 10, 0, lo[1] - 10), (H_in[:, 0].max() + 10, 200, z_level))
    v = occ.volume(occ.common(cav, half))
    for b in bodies:
        if b.group in ("gear", "shaft", "bearing"):
            v -= occ.volume(occ.common(b.shape, half))
    return v


def surface_area(shape) -> float:
    return occ.surface_props(shape).Mass()


def outer_area_m2() -> float:
    """Outside (air-side) area of the housing: hull perimeter x width + both end faces (step and bosses ignored)."""
    from shapely.geometry import Polygon

    lay = D.layout()
    y = lay["y"]
    P = Polygon(_hull(housing_circles(10.0)))
    w = y["cover"][1] - y["floor_low"][0]
    return (P.length * w + 2 * P.area) * 1e-6


# ---------------------------------------------------------------------------------------------- export
def export(bodies, out: Path) -> dict:
    import trimesh
    from trimesh.visual.material import PBRMaterial

    out.mkdir(parents=True, exist_ok=True)
    (out / "stl").mkdir(exist_ok=True)
    gb = [b for b in bodies if b.group != "motor"]
    paths = {}
    paths["step_assembly"] = str(occ.write_step_coloured([(b.name, b.shape, MATERIALS[b.material]["rgb"]) for b in gb],
                                                         out / "gearbox_assembly.step", name="mushak_gearbox_10to1"))
    for b in gb:
        if b.group in ("case", "cover", "shaft") or b.group == "gear":
            occ.write_step_coloured([(b.name, b.shape, MATERIALS[b.material]["rgb"])], out / "parts" / f"{b.name}.step",
                                    name=b.name)
    R = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    scene = trimesh.Scene()
    allm, motor = [], None
    meshes = {}
    for b in bodies:
        V, F = occ.triangles(b.shape, 0.15 if b.group == "gear" else 0.4)
        meshes[b.name] = (V, F)
        m = MATERIALS[b.material]
        tm = trimesh.Trimesh(vertices=(V @ R.T) * 1e-3, faces=F, process=True)
        tm.visual = trimesh.visual.TextureVisuals(material=PBRMaterial(
            name=b.material, baseColorFactor=[*m["rgb"], 1.0], metallicFactor=m["metallic"], roughnessFactor=m["roughness"]))
        if b.group != "motor":
            scene.add_geometry(tm, node_name=b.name, geom_name=b.name)
            allm.append(trimesh.Trimesh(vertices=V, faces=F, process=False))
            trimesh.Trimesh(vertices=V, faces=F, process=False).export(out / "stl" / f"{b.name}.stl")
        else:
            motor = trimesh.Trimesh(vertices=V, faces=F, process=False)
    (out / "gearbox_assembly.glb").write_bytes(scene.export(file_type="glb"))
    paths["glb_assembly"] = str(out / "gearbox_assembly.glb")
    trimesh.util.concatenate(allm).export(out / "assembly_vehicle.stl")
    paths["assembly_vehicle_stl"] = str(out / "assembly_vehicle.stl")
    if motor is not None:
        motor.export(out / "motor_envelope_vehicle.stl")
        paths["motor_envelope_vehicle_stl"] = str(out / "motor_envelope_vehicle.stl")
    np.savez_compressed(out / "meshes.npz", **{f"{k}__V": v[0] for k, v in meshes.items()},
                        **{f"{k}__F": v[1] for k, v in meshes.items()})
    meta = [{"name": b.name, "group": b.group, "material": b.material, "explode_mm": b.explode,
             "rgb": MATERIALS[b.material]["rgb"], "metallic": MATERIALS[b.material]["metallic"],
             "roughness": MATERIALS[b.material]["roughness"]} for b in bodies]
    (out / "meshes.json").write_text(json.dumps({"units": "mm, vehicle axes (x fwd, y left, z up)", "bodies": meta},
                                                indent=1))
    paths["meshes"] = str(out / "meshes.npz")
    return paths
