"""Gearbox concept checks: ratio, layout geometry, S12 marks, spectrum life, bearings, packaging, thermal, CAD."""

from __future__ import annotations

import math

import numpy as np
import pytest

from rea_hardware.vehicle.gearbox import design as D


def test_ratio_and_catalogue_parts():
    assert np.prod(D.ratios()) == pytest.approx(10.0, abs=1e-9)
    for s in D.cfg()["stages"]:
        a, b = D.gear_data(s["pinion"]), D.gear_data(s["wheel"])
        assert a["mt"] == b["mt"] and a["hand"] != b["hand"]  # same module, opposite hands (KHK note 3)


def test_layout_centre_distances():
    lay = D.layout()
    S = lay["shafts"]
    a1, a2 = lay["a"]
    assert a1 == pytest.approx(78.0) and a2 == pytest.approx(100.0)
    assert np.linalg.norm(S["input"] - S["intermediate"]) == pytest.approx(a1, abs=1e-6)
    assert np.linalg.norm(S["intermediate"] - S["output"]) == pytest.approx(a2, abs=1e-6)
    assert S["output"].tolist() == [0.0, 242.0]


def test_s12_static_marks():
    t = D.ratings_table()
    assert t["S12"]["S_H_min"] >= 1.1
    assert t["S12"]["S_F_min"] >= 1.4
    assert t["S12"]["pass"]


def test_packaging_lean_clearance():
    p = D.packaging_options()
    assert p["A_compact_moved_motor"]["lean_clear_40deg_mm"] > 0
    assert p["A_compact_moved_motor"]["case_lean_clear_40deg_mm"] > 0
    assert p["B_idler_motor_at_x300"]["lean_clear_40deg_mm"] < 0  # why the motor has to move
    # the tyre contact point itself is on the ground at any lean
    assert D.lean_clearance(51 * math.sin(math.radians(30)), 51 - 51 * math.cos(math.radians(30)), 30.0) == \
        pytest.approx(0.0, abs=1e-9)


def test_spline_flagged():
    sc = D.shaft_checks(16.0)
    assert "MUST BE MEASURED" in sc["output_spline"]["status"]
    assert sc["output_spline"]["SF_shear_yield"] > 1.4


def test_spectrum_life_and_bearings():
    d = D.damage("nominal", 1.0)
    assert d["min_life_km"] >= 100_000.0
    # owner, phase-1 review: 22.5 N m (the rating) on the same mission must also give >= 100,000 km
    assert D.damage("nominal", 22.5 / 16.0)["min_life_km"] >= 100_000.0
    sp = D.spectrum()
    assert max(T for T, _, _ in sp["drive"]) <= 16.0 + 0.25 + 1e-9  # motor option A peak (bin upper edge)
    b = D.bearing_lives("nominal", 1.0)
    assert all(v["L10_km"] >= 100_000.0 for v in b.values())


def test_thermal_within_oil_limit():
    th = D.thermal(area_m2=0.148, c_th=4500.0, t_amb=40.0)
    assert th["pass"]
    assert th["points"]["top_speed_7900rpm_solo"]["n_motor"] == pytest.approx(7900.0)
    eta = th["points"]["cruise_60_solo"]["eta"]
    assert 0.93 < eta < 0.995


@pytest.mark.slow
def test_cad_masses(tmp_path):
    from rea_hardware.vehicle.gearbox import cad

    bodies, info = cad.build()
    props = {p["name"]: p for p in cad.body_props(bodies)}
    for b in bodies:
        if b.group == "gear" and b.name.startswith("pinion_teeth_"):
            # integral pinion shaft: toothed band only (no hub / bore), below the catalogue blank with its hub
            key = D._key(b.name.replace("pinion_teeth_", ""))
            assert 0.3 * D.cfg()["gears"][key]["kg"] < props[b.name]["mass_kg"] < D.cfg()["gears"][key]["kg"]
        elif b.group == "gear":
            key = D._key(b.name.replace("gear_", ""))
            cat = D.cfg()["gears"][key]["kg"]
            # pockets and re-bores only remove material: CAD between 65 % and 105 % of the catalogue blank
            assert 0.65 * cat < props[b.name]["mass_kg"] < 1.05 * cat
    from rea_hardware.vehicle.parts import occ

    assert occ.is_valid(next(b.shape for b in bodies if b.name == "case_6061"))
    lo, hi = occ.bbox(next(b.shape for b in bodies if b.name == "case_6061"))
    assert sorted(hi - lo)[0] <= 120.0  # JLCCNC 3-axis height
