"""Bought-part CAD models (vehicle/parts): need OCP (the `cad` extra); skipped otherwise.

Every model builds valid solids, its geometry matches the catalogue dimensions, masses match the catalogue and
the committed mass_properties.yaml, interfaces are coaxial / aligned on the geometry, and the front corner,
rear wheel and handlebar group assemble without interference. Catalogue-only checks: test_parts.py.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

occ = pytest.importorskip("OCP") and pytest.importorskip("rea_hardware.vehicle.parts.occ")

from rea_hardware.vehicle.parts import catalogue as C  # noqa: E402

CAT = C.catalogue()
KEYS = list(CAT)


def dims(k):
    return CAT[k]["dims"]


def iface(k, n):
    return CAT[k]["interfaces"][n]


@pytest.fixture(scope="module")
def models():
    from concurrent.futures import ThreadPoolExecutor

    from rea_hardware.vehicle.parts.build import build

    with ThreadPoolExecutor(1) as ex:  # OCC booleans are already parallel; keep test memory predictable
        return dict(zip(KEYS, ex.map(build, KEYS), strict=True))


def _empty(shape, p):
    return not occ.inside(shape, p)


def _solid(shape, p):
    return occ.inside(shape, p)


def test_every_model_builds_valid(models):
    for k, m in models.items():
        assert m.bodies, k
        for b in m.bodies:
            assert occ.is_valid(b.shape), (k, b.name)
            assert occ.volume(b.shape) > 0, (k, b.name)


def test_cad_masses_match_catalogue_and_committed_file(models):
    mp = C.mass_properties()
    for k, m in models.items():
        r = m.mass_properties()
        cm = CAT[k]["mass"]
        assert abs(r["mass_kg"] / cm["kg"] - 1) <= cm["tol"], (k, r["mass_kg"], cm)
        assert r["mass_kg"] == pytest.approx(mp[k]["mass_kg"], rel=5e-3), f"{k}: regenerate mass_properties.yaml"
        assert r["com_mm"] == pytest.approx(np.asarray(mp[k]["com_mm"]), abs=0.5), k


def test_tyre_dimensions_and_tread(models):
    for k in ("front_tyre", "rear_tyre"):
        d, m = dims(k), models[k]
        lo, hi = m.bbox()
        assert hi[0] - lo[0] == pytest.approx(d["od"], abs=0.5), k
        assert hi[2] - lo[2] == pytest.approx(d["od"], abs=0.5), k
        assert hi[1] - lo[1] == pytest.approx(d["section_width"], abs=2.5), k
        tyre = m.body("tyre").shape
        # a tread groove is cut (probe 1.5 mm under the crown inside the first shoulder groove) ...
        r, a, th = m.features["groove_probe"]
        assert _empty(tyre, (r * math.cos(math.radians(th)), a, r * math.sin(math.radians(th)))), k
        # ... but rubber is there between pitches and on the crown centre
        assert _solid(tyre, (0, 0, d["od"] / 2 - 2.0)) or _solid(tyre, (0, 0, -(d["od"] / 2 - 2.0))), k
        # hollow: the inside of the carcass is air
        assert _empty(tyre, (0, 0, d["od"] / 2 - d["t_crown"] - 10)), k
        # bead seats on the rim diameter, spaced by the rim width
        R = d["bead_seat_diameter"] / 2
        assert _solid(tyre, (0, d["bead_width"] / 2 - 3, R + 1.0)), k
        assert _empty(tyre, (0, 0, R + 1.0)), k


def test_wheel_dimensions_and_bores(models):
    for k in ("front_wheel", "rear_wheel"):
        d, m = dims(k), models[k]
        lo, hi = m.bbox()
        assert hi[0] - lo[0] == pytest.approx(d["bead_seat_diameter"] + 2 * d["flange_height"], abs=0.5), k
        w = m.body("wheel").shape
        h = d["rim_width_in"] * 25.4 / 2
        assert _solid(w, (0, h - 6, d["bead_seat_diameter"] / 2 - 1.0)), k      # bead seat
        assert _solid(w, (0, 0, d["bead_seat_diameter"] / 2 - d["well_depth"] - 1.0)), k  # drop-centre well
        assert _solid(w, (0, h + 1.0, d["bead_seat_diameter"] / 2 + 5.0)), k   # flange
        assert _empty(w, (0, 0, 0)), k                                        # axle / spline bore
    for k in ("front_wheel", "rear_wheel"):  # both wheels: bearing seats + tapped disc bosses on the published PCD
        fw = models[k].body("wheel").shape
        hub, dm = dims(k)["hub"], dims(k)["disc_mount"]
        b = hub["bearings"]
        assert _empty(fw, (b["od"] / 2 - 0.5, hub["y_max"] - 1, 0)), k
        assert _solid(fw, (b["od"] / 2 + 2, hub["y_max"] - 1, 0)), k
        for i in range(dm["bolts"]):  # threaded bosses on the disc PCD, faces at face_y
            th = math.radians(90 + 360 * i / dm["bolts"])
            e = np.array([math.cos(th), 0, math.sin(th)])
            c = np.array([dm["pcd"] / 2 * math.cos(th), dm["face_y"] - 3, dm["pcd"] / 2 * math.sin(th)])
            assert _empty(fw, c), (k, i)
            assert _solid(fw, c + (dm["hole_d"] / 2 + 2) * e), (k, i)
            assert _empty(fw, c + np.array([0, 3.5, 0]) + 5 * e), (k, i)  # boss face


def test_drive_hub_drum_and_spline(models):
    d, m = dims("rear_drive_hub"), models["rear_drive_hub"]
    fl, dr, sl, sp = d["flange"], d["drum"], d["sleeve"], d["spline"]
    hub, liner = m.body("drive_hub").shape, m.body("drum_liner").shape
    y_mid = m.features["drum_mid_y"]
    assert y_mid == pytest.approx(iface("rear_drive_hub", "drum")["at"][1])
    assert _empty(hub, (dr["id"] / 2 - 1, y_mid, 0)) and _empty(liner, (dr["id"] / 2 - 1, y_mid, 0))  # drum open
    assert _solid(liner, (dr["id"] / 2 + 1, y_mid, 0))                 # braking surface is the iron liner
    assert _solid(hub, (dr["id"] / 2 + dr["liner"] + 1, y_mid, 0))
    for i in range(fl["bolts"]):                                        # clearance holes on the wheel PCD
        th = math.radians(90 + 360 * i / fl["bolts"])
        e = np.array([math.cos(th), 0, math.sin(th)])
        c = fl["pcd"] / 2 * e + [0, fl["face_y"] + fl["thickness"] / 2, 0]
        assert _empty(hub, c) and _solid(hub, c + (fl["hole_d"] / 2 + 2) * e), i
    ym = (sl["y_min"] + sp["y_max"]) / 2                                # spline: teeth between minor and major
    r_mid = (sp["minor_d"] + sp["major_d"]) / 4
    n = 8 * sp["teeth"]
    hits = sum(_solid(hub, (r_mid * math.cos(a), ym, r_mid * math.sin(a)))
               for a in np.linspace(0, 2 * math.pi, n, endpoint=False))
    assert 0.25 * n <= hits <= 0.75 * n
    assert _empty(hub, (0, ym, sp["minor_d"] / 2 - 0.3)) and _solid(hub, (0, ym, sp["major_d"] / 2 + 1.0))


def test_disc_and_caliper_geometry(models):
    d, m = dims("front_disc"), models["front_disc"]
    lo, hi = m.bbox()
    assert hi[0] - lo[0] == pytest.approx(d["od"], abs=0.2)
    assert hi[1] - lo[1] == pytest.approx(d["thickness"], abs=0.01) and lo[1] == pytest.approx(d["face_y"], abs=0.01)
    disc = m.body("disc").shape
    assert _empty(disc, (0, d["face_y"] + 2, d["bore"] / 2 - 1)) and _solid(disc, (0, d["face_y"] + 2, d["bore"] / 2 + 1))
    for i in range(d["bolts"]):
        th = math.radians(90 + 360 * i / d["bolts"])
        assert _empty(disc, (d["pcd"] / 2 * math.cos(th), d["face_y"] + 2, d["pcd"] / 2 * math.sin(th)))
    c = models["front_caliper"]
    br = c.body("caliper_bracket").shape
    for p in dims("front_caliper")["mount_bolts"]:
        p = np.asarray(p)
        assert _empty(br, p - [0, 4, 0])                                         # bolt hole
        assert _solid(br, p - [0, 4, 0] + [dims("front_caliper")["bolt_d"] / 2 + 3, 0, 0])
    # pads face the disc friction faces
    yo = occ.bbox(c.body("pad_out").shape)[0][1]
    yi = occ.bbox(c.body("pad_in").shape)[1][1]
    assert yi < d["face_y"] < d["face_y"] + d["thickness"] < yo


def test_fork_geometry(models):
    d, m = dims("front_fork"), models["front_fork"]
    ax = np.asarray(iface("front_fork", "axle")["at"], float)
    axle = m.body("axle").shape
    assert _solid(axle, ax) and _solid(axle, ax + [0, d["c2c"] / 2, 0]) and _solid(axle, ax - [0, d["c2c"] / 2, 0])
    for s, nm in ((1, "left"), (-1, "right")):
        st = m.body(f"stanchion_{nm}").shape
        lo, hi = occ.bbox(st)
        assert hi[0] - lo[0] == pytest.approx(d["stanchion_d"], abs=0.05)
        assert (lo[1] + hi[1]) / 2 == pytest.approx(s * d["c2c"] / 2, abs=0.05)
        assert hi[2] == pytest.approx(0.0, abs=0.05)                              # bridge top face
    bs = m.body("bridge_stem").shape
    assert occ.bbox(bs)[1][2] == pytest.approx(d["stem_len"], abs=0.05)
    assert _empty(bs, (0, 0, 100)) and _solid(bs, (d["stem_od"] / 2 - 1, 0, 100))     # hollow stem
    # caliper lugs: tapped holes on the interface points, material around them
    sl = m.body("slider_left").shape
    for p in map(np.asarray, d["caliper_lugs"]):
        assert _empty(sl, p + [0, 5, 0]) and _solid(sl, p + [6, 5, 0])
    # travel fits: stanchion engaged in the slider over more than the travel
    top = m.features["slider_top_z"]
    assert top - occ.bbox(m.body("stanchion_left").shape)[0][2] > d["travel"]


def test_shock_geometry(models):
    d, m = dims("rear_shock"), models["rear_shock"]
    for n, b in (("lower_eye", "damper_body"), ("upper_eye", "top_mount")):
        p = np.asarray(iface("rear_shock", n)["at"], float)
        sh = m.body(b).shape
        assert _empty(sh, p), n                                  # eye bore (bush inside)
        assert _solid(sh, p + [d["eye_od"] / 2 - 1, 0, 0]), n
        bush = m.body("bush_" + n.split("_")[0]).shape
        assert _empty(bush, p) and _solid(bush, p + [d["eye_id"] / 2 + 0.7, 0, 0])
    lo, hi = m.bbox()
    assert hi[2] - lo[2] == pytest.approx(d["eye_to_eye"] + d["eye_od"], abs=0.5)
    sp = occ.bbox(m.body("spring").shape)
    assert sp[1][0] - sp[0][0] == pytest.approx(d["spring_mean_d"] + d["spring_wire_d"], abs=1.0)


def test_head_bearings(models):
    for k in ("steering_bearing_upper", "steering_bearing_lower"):
        d, m = dims(k), models[k]
        lo, hi = m.bbox()
        assert hi[0] - lo[0] == pytest.approx(d["od"], abs=0.05), k
        assert _empty(m.body("cone").shape, (d["bore"] / 2 - 0.2, 0, -1)), k
        assert _solid(m.body("cone").shape, (d["bore"] / 2 + 0.5, 0, -2)), k
        assert _solid(m.body("cup").shape, (d["od"] / 2 - 0.5, 0, 2)), k


def test_seat_stands_mirrors(models):
    d, m = dims("seat"), models["seat"]
    cl, ch = occ.bbox(m.body("cushion").shape)
    assert ch[0] - cl[0] == pytest.approx(d["length"], abs=12)
    assert ch[1] - cl[1] == pytest.approx(d["width_rider"], abs=3)
    for n in ("h_point_rider", "h_point_pillion"):
        p = np.asarray(iface("seat", n)["at"], float)
        assert _solid(m.body("cushion").shape, p - [0, 0, 4]) and _empty(m.body("cushion").shape, p + [0, 0, 6]), n
    for k in ("side_stand", "centre_stand"):
        lo, _ = models[k].bbox()
        feet = iface(k, "foot" if k == "side_stand" else "feet")["at"]
        zf = min(f[2] for f in feet) if isinstance(feet[0], list) else feet[2]
        assert lo[2] == pytest.approx(zf, abs=1.5), k                            # feet are the lowest points
    assert models["side_stand"].features["foot"] == pytest.approx(iface("side_stand", "foot")["at"], abs=0.2)
    for k in ("mirror_left", "mirror_right"):
        st = models[k].body("stem").shape
        assert _solid(st, (0, 0, -8)), k                                            # M10 stud
        s = 1 if dims(k)["side"] == "left" else -1
        lo, hi = models[k].bbox()
        assert (hi[1] if s > 0 else -lo[1]) > 200, k                              # head outboard


def _clashes(groups):
    out = []
    flat = [(k, b) for k, m in groups for b in m.bodies if b.material not in ("fork_oil", "switch_internals")]
    for i, (k1, b1) in enumerate(flat):
        for k2, b2 in flat[i + 1:]:
            if k1 != k2:
                v = occ.volume(occ.common(b1.shape, b2.shape))
                if v > 1.0:
                    out.append((k1, b1.name, k2, b2.name, round(v)))
    return out


def test_front_corner_assembles_without_interference():
    from rea_hardware.vehicle.parts.assembly import front_corner

    assert _clashes(front_corner()) == []


def test_rear_wheel_tyre_and_shoes_without_interference(models):
    assert _clashes([("rear_tyre", models["rear_tyre"]), ("rear_wheel", models["rear_wheel"]),
                     ("rear_drive_hub", models["rear_drive_hub"]),
                     ("rear_brake_shoes", models["rear_brake_shoes"])]) == []
    assert _clashes([("front_tyre", models["front_tyre"]), ("front_wheel", models["front_wheel"])]) == []


def test_handlebar_group_assembles():
    from rea_hardware.vehicle.parts.build import build

    groups = [("handlebar", build("handlebar"))]
    for k, n in (("switch_left", "switch_left"), ("switch_right", "switch_right"), ("cbs_lever", "lever_left"),
                 ("front_master_cylinder", "master_cylinder_right")):
        m = build(k)
        for b in m.bodies:
            b.shape = occ.translate(b.shape, iface("handlebar", n)["at"])
        groups.append((k, m))
    assert _clashes(groups) == []


def test_exports(tmp_path):
    import trimesh

    from rea_hardware.vehicle.parts.build import build

    m = build("front_disc")
    paths = m.export(tmp_path)
    assert paths["step"].stat().st_size > 10_000 and "COLOUR_RGB" in paths["step"].read_text()
    scene = trimesh.load(paths["glb"])
    geom = next(iter(scene.geometry.values()))
    mat = geom.visual.material
    assert mat.metallicFactor == pytest.approx(1.0) and mat.roughnessFactor == pytest.approx(0.28)
    assert (tmp_path / "stl" / "front_disc__disc.stl").stat().st_size > 1000
    # GLB is metres, y-up: disc OD 0.22 m in the x-y (vertical) plane
    ext = geom.bounds[1] - geom.bounds[0]
    assert ext[0] == pytest.approx(0.22, abs=1e-3) and ext[1] == pytest.approx(0.22, abs=1e-3)
