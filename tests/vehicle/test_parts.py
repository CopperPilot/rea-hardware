"""Bought-part catalogue (vehicle/data/parts): runs without a CAD kernel.

Schema, sources and confidence, the owner's decisions, cross-part interface agreement (tyre/rim, disc/wheel/
caliper/fork, axle/hub/bearings, bar/clamps, mirrors/threads, drum/shoes), and the generated mass properties
within each part's catalogue tolerance. The CAD geometry itself is tested in test_parts_cad.py.
"""

from __future__ import annotations

import numpy as np
import pytest

from rea_hardware.vehicle.parts import catalogue as C

CAT = C.catalogue()
KEYS = list(CAT)


def dims(k):
    return CAT[k]["dims"]


def iface(k, n):
    return CAT[k]["interfaces"][n]


# ============================================================================================== catalogue layer


def test_catalogue_schema():
    req = {"kind", "name", "fits", "oem_pn", "sources", "confidence", "measured_from", "material", "mass", "dims",
           "interfaces"}
    mats = C.materials()
    for k, e in CAT.items():
        assert req <= set(e), (k, req - set(e))
        assert e["confidence"] in C.CONFIDENCE, k
        assert e["sources"], k
        assert e["material"] in mats, k
        m = e["mass"]
        assert m["kg"] > 0 and 0 < m["tol"] <= 0.30 and m["basis"] in ("catalogue", "shipping", "estimate"), k
        if "range" in m:
            assert m["range"][0] <= m["kg"] <= m["range"][1], k
        for n, i in e["interfaces"].items():
            assert isinstance(i, dict | int | float), (k, n)
    for name, mat in mats.items():
        assert mat["density"] > 0 and len(mat["base_color"]) == 3, name
        assert 0 <= mat["metallic"] <= 1 and 0 <= mat["roughness"] <= 1, name
    assert C._load("catalogue.yaml")["open_questions"]


def test_owner_decisions_recorded():
    """DESIGN.md section 11: tyres, pressures, wheel sizes, disc / drum sizes, fork travel."""
    ft, rt = CAT["front_tyre"], CAT["rear_tyre"]
    assert "CEAT" in ft["name"] and "90/90-14" in ft["name"] and ft["ratings"]["load_index"] == 52
    assert "MRF" in rt["name"] and "100/90-12" in rt["name"] and rt["ratings"]["load_index"] == 59
    assert ft["ratings"]["pressure_psi"] == {"solo": 26, "two_up": 26}
    assert rt["ratings"]["pressure_psi"] == {"solo": 30, "two_up": 36}
    assert dims("front_tyre")["od"] == 518.0  # ISO 5751
    assert dims("rear_tyre")["od"] == 486.0 and dims("rear_tyre")["slr"] == 226.0  # MRF data book
    assert dims("front_disc")["od"] == 220.0
    assert dims("rear_drive_hub")["drum"]["id"] == 130.0 == dims("rear_brake_shoes")["drum_id"]
    assert dims("front_fork")["travel"] == 90.0


def test_tyre_rim_fit():
    """Tyres sit on their rims: bead diameter, bead spacing = rim width, flange data, ETRTO permitted rim range."""
    permitted = {"front_tyre": (1.85, 2.50), "rear_tyre": (2.15, 2.75)}  # ETRTO / ISO 5751 (catalogue note)
    for t, w in (("front_tyre", "front_wheel"), ("rear_tyre", "rear_wheel")):
        td, wd = dims(t), dims(w)
        assert td["bead_seat_diameter"] == wd["bead_seat_diameter"]
        assert td["bead_width"] == pytest.approx(wd["rim_width_in"] * 25.4, abs=0.1)
        assert td["rim_flange"] == [wd["flange_height"], wd["rim_wall"]]
        lo, hi = permitted[t]
        assert lo <= wd["rim_width_in"] <= hi
        # OD consistent with the size designation (bias, nominal aspect 0.90)
        assert td["od"] == pytest.approx(td["bead_seat_diameter"] + 2 * 0.9 * td["section_width"], abs=3.0)
        # bead toe clears the rim's bead-seat hump
        assert td["bead_width"] / 2 - td["t_bead"] > td["bead_width"] / 2 - wd["bead_seat_width"] - 1.5


def test_front_brake_interfaces_agree():
    w, d, c, f = dims("front_wheel"), dims("front_disc"), dims("front_caliper"), dims("front_fork")
    dm = w["disc_mount"]
    assert (dm["pcd"], dm["bolts"]) == (d["pcd"], d["bolts"])
    assert dm["face_y"] == d["face_y"]
    assert d["bolt_hole_d"] > dm["hole_d"]  # clearance hole in the disc over the M6 thread
    assert c["disc_y"] == pytest.approx(d["face_y"] + d["thickness"] / 2)
    assert c["disc_thickness"] == d["thickness"]
    # pad track inside the friction ring
    ring = iface("front_disc", "friction_ring")
    assert ring["r_in"] < c["pad_radius"] < ring["r_out"]
    # caliper mount bolts (wheel frame) == fork caliper lugs (steer frame) through the nominal rake
    from rea_hardware.vehicle.parts.assembly import wheel_to_steer

    R, t = wheel_to_steer()
    for pw, pf in zip(c["mount_bolts"], f["caliper_lugs"], strict=True):
        assert R @ np.asarray(pw) + t == pytest.approx(np.asarray(pf), abs=0.05)
    assert iface("front_caliper", "mount_bolts")["at"] == c["mount_bolts"]
    assert iface("front_fork", "caliper_mount")["at"] == f["caliper_lugs"]


def test_steering_and_axle_interfaces_agree():
    f, w = dims("front_fork"), dims("front_wheel")
    assert f["axle_d"] == w["hub"]["axle_d"] == w["hub"]["bearings"]["id"] == iface("front_fork", "axle")["dia"]
    ax = iface("front_fork", "axle")
    assert ax["at"] == [f["bridge_offset"] + f["axle_lug_offset"], 0, -f["axle_to_bridge"]]
    # wheel hub + two spacers fill the fork's axle-lug gap
    lug_in = f["c2c"] / 2 - f["axle_lug_width"] / 2
    assert ax["lug_inner_y"] == [-lug_in, lug_in]
    assert lug_in > w["hub"]["y_max"] and -lug_in < w["hub"]["y_min"]
    # wheel + tyre clear the sliders
    assert dims("front_tyre")["section_width"] / 2 + 8 < f["c2c"] / 2 - f["slider_od"] / 2
    # head bearings on the stem
    assert dims("steering_bearing_lower")["bore"] == f["lower_cone_od"] > f["stem_od"]
    assert dims("steering_bearing_upper")["bore"] >= f["stem_od"]
    assert dims("steering_bearing_upper")["thread"] == f["stem_thread"]
    # handlebar clamp bore takes the stem
    assert iface("handlebar", "stem_clamp")["bore"] == f["stem_od"]


def test_controls_interfaces_agree():
    bar = dims("handlebar")["bar_od"]
    for k in ("front_master_cylinder", "cbs_lever", "switch_left", "switch_right"):
        assert dims(k)["bar_d"] == bar, k
    # mirrors: left = RH thread on the left perch, right = LH thread on the right master cylinder
    assert iface("mirror_left", "thread")["thread"] == "M10x1.25 RH"
    assert iface("cbs_lever", "mirror_boss")["thread"] == "M10x1.25"
    assert iface("mirror_right", "thread")["thread"] == iface("front_master_cylinder", "mirror_boss")["thread"]
    assert iface("mirror_right", "thread")["thread"].endswith("LH")
    # clamps sit on the straight end section of the bar, inboard of the grips, without overlapping
    w, gl = dims("handlebar")["width"] / 2, dims("handlebar")["grip_len"]
    spans = sorted([(iface("handlebar", "lever_left")["at"][1], 24 / 2), (iface("handlebar", "switch_left")["at"][1],
                    dims("switch_left")["size"][1] / 2), (w - gl / 2, gl / 2)])
    for (y0, h0), (y1, h1) in zip(spans[:-1], spans[1:], strict=True):
        assert y0 + h0 <= y1 - h1, spans
    assert spans[0][0] - spans[0][1] >= 115  # straight from y = 115 (chassis._bar_path)


def test_rear_wheel_brake_interfaces_agree():
    """Grom wheel disc bosses = drive-hub flange; drum = shoes; the splined sleeve passes the wheel's hub bore."""
    w, h, s = dims("rear_wheel"), dims("rear_drive_hub"), dims("rear_brake_shoes")
    dm, fl, dr, sl, sp = w["disc_mount"], h["flange"], h["drum"], h["sleeve"], h["spline"]
    assert (dm["pcd"], dm["bolts"], dm["face_y"]) == (fl["pcd"], fl["bolts"], fl["face_y"])
    assert fl["hole_d"] > 8.0 > dm["hole_d"]                       # M8 clearance in the hub, tapped in the wheel
    assert fl["spigot_d"] > iface("rear_wheel", "disc_mount")["spigot_d"] == w["hub"]["od"]
    assert s["drum_id"] == dr["id"] == iface("rear_drive_hub", "drum")["id"]
    y_mid = fl["face_y"] + fl["thickness"] + dr["back_wall"] + dr["depth"] / 2
    assert s["centre_y"] == pytest.approx(y_mid) == iface("rear_drive_hub", "drum")["at"][1]
    assert s["lining_width"] < dr["depth"]
    # sleeve through the empty bearing seats / hub cavity, spline inside the wheel hub
    assert sl["od"] < w["hub"]["bearings"]["od"] - 5.0
    assert sl["y_min"] == w["hub"]["y_min"] and w["hub"]["y_min"] <= sp["y_max"] - sp["length"]
    assert sp["minor_d"] == pytest.approx(sp["major_d"] - 2 * sp["module"])
    assert sp["teeth"] == iface("rear_drive_hub", "spline")["teeth"]
    assert sl["shaft_clear_d"] / 2 < sl["od"] / 2 - 2.0


def test_shock_geometry_consistent():
    d = dims("rear_shock")
    assert iface("rear_shock", "upper_eye")["at"][2] - iface("rear_shock", "lower_eye")["at"][2] == d["eye_to_eye"]
    assert iface("rear_shock", "stroke")["mm"] == d["stroke"]
    assert iface("rear_shock", "stroke")["preload_range_mm"] == d["preload_range_mm"]
    lo, hi = d["preload_range_mm"]
    assert lo <= d["preload_set_mm"] <= hi
    # spring must not go solid within the stroke even at full preload: free - preload - stroke > solid length
    solid = (d["spring_turns"] + 1) * d["spring_wire_d"]
    assert d["spring_free_len"] - hi - d["stroke"] > solid
    # rate of the modelled helix ~ the published initial rate (G = 79.3 GPa, active = total - 1.5 closed turns)
    k = 79300 * d["spring_wire_d"] ** 4 / (8 * d["spring_mean_d"] ** 3 * (d["spring_turns"] - 1.5))
    assert k == pytest.approx(d["spring_rate_n_per_mm"], rel=0.15)


def test_rear_shock_meets_reference_requirement():
    """DESIGN.md s11 reference parity: one near-vertical shock, MR ~1.0, 100 mm of wheel travel -> about 100 mm of
    stroke (at least 95), eye-to-eye 320-360, adjustable preload, all published (catalogue confidence)."""
    e, d = CAT["rear_shock"], dims("rear_shock")
    assert e["confidence"] in ("catalogue", "drawing", "vendor_cad")
    assert {"eye_to_eye", "stroke", "spring_rate_n_per_mm", "preload_range_mm"} <= set(e["measured_from"])
    assert 320 <= d["eye_to_eye"] <= 360 and d["stroke"] >= 95
    assert d["preload_range_mm"][1] > d["preload_range_mm"][0] >= 0
    lo, hi = d["spring_rate_range_n_per_mm"]
    assert lo == d["spring_rate_n_per_mm"] <= hi


def test_rear_shock_stroke_fits_reference_layout():
    """At the reference layout (MR <= 0.995 at the frame's eyes) the stroke covers 100 mm of wheel travel."""
    assert dims("rear_shock")["stroke"] >= 0.995 * 100.0 - 1e-9


def test_rear_shock_stroke_covers_wheel_travel():
    """The dynamics' shock eyes (rough_scooter, frame rev 6, near-vertical shock at MR ~0.99) fit 100 mm of wheel
    travel into the catalogue stroke (Öhlins HO 227, 99.5 mm)."""
    from rea_hardware.vehicle import model as vm
    from rea_hardware.vehicle.model.hardpoints import ShockGeometry

    m = vm.load("rough_scooter")
    sh = m.raw["suspension"]["rear"]["shock"]
    sg = ShockGeometry(m.hardpoints["pivot"], sh["top_eye"], sh["lower_eye"], m.hardpoints["rear_axle"])
    need = sg.summary(m.raw["suspension"]["rear"]["travel"])["stroke_for_travel_mm"]
    assert dims("rear_shock")["stroke"] >= need - 0.5


def test_released_frame_shock_stroke_covers_wheel_travel():
    """frame_p1.yaml rev 4 eyes (MR 0.86, 86 mm for 100 mm of travel) fit the Öhlins HO 227 stroke (99.5 mm).
    Was an expected failure with the 42 mm Ntorq-class shock (open question rear_shock_stroke, closed)."""

    from rea_hardware.vehicle.model.hardpoints import ShockGeometry, frame_geometry

    g = frame_geometry("structure/frame_p1.yaml")
    sg = ShockGeometry(g["pivot"], g["shock_top"], g["shock_lower"], np.array([0.0, 0.0, 0.2424]))
    assert dims("rear_shock")["stroke"] >= sg.summary(0.100)["stroke_for_travel_mm"]


def test_generated_mass_properties_within_catalogue_tolerance():
    mp = C.mass_properties()
    assert set(mp) == set(KEYS), "run: python -m rea_hardware.vehicle.parts build"
    for k, r in mp.items():
        cm = CAT[k]["mass"]
        assert abs(r["mass_kg"] / cm["kg"] - 1) <= cm["tol"], (k, r["mass_kg"], cm["kg"])
        J = np.asarray(r["inertia_kgm2"])
        assert np.allclose(J, J.T, atol=1e-9) and np.all(np.linalg.eigvalsh(J) > 0), k
        assert sum(b["mass_kg"] for b in r["bodies"].values()) == pytest.approx(r["mass_kg"], rel=1e-3)
    # wheels + tyres: spin inertia in the range the phase-0 dynamics assumed (rough_scooter.yaml, +/- 40 %)
    import yaml

    rough = yaml.safe_load((C.DATA.parent / "rough_scooter.yaml").read_text())["wheels"]
    for end, parts in (("front", ("front_tyre", "front_wheel", "front_disc")), ("rear", ("rear_tyre", "rear_wheel"))):
        iyy = sum(mp[p]["inertia_kgm2"][1][1] for p in parts)
        assert 0.6 * rough[end]["Iyy"] < iyy < 1.4 * rough[end]["Iyy"], (end, iyy)
