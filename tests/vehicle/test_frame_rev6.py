"""Rev-6 "EL layout" frame (DESIGN.md s11 reference parity): members, shock placement, motor / pack clearances."""

import math

import numpy as np
import pytest

from rea_hardware.vehicle.model import shock as SH
from rea_hardware.vehicle.model.hardpoints import ShockGeometry
from rea_hardware.vehicle.structure import frame as FR
from rea_hardware.vehicle.structure import run_phase1 as P1


@pytest.fixture(scope="module")
def spec():
    return P1.load(P1.P1_YAML)


@pytest.fixture(scope="module")
def pts(spec):
    return FR._resolve_points(spec)[0]


@pytest.fixture(scope="module")
def bare(spec):
    return FR.build_vehicle(spec, occupants=(), running_gear=False)


def test_el_layout_members_exist(bare):
    names = {m["base"] for m in bare.member_meta.values() if m["frame"]}
    # one down tube on the centre plane, the floor rails as one U loop, the seat-frame hoop, risers, tail subframe
    for n in ("head_tube", "down_tube", "floor_loop", "hoop_leg", "hoop_cross", "riser", "seat_rail", "tail_cross",
              "tail_loop", "pivot_cross", "pivot_lug", "shock_lug"):
        assert n in names, n
    assert "down_tube" in bare.member_elems  # single (not _L / _R)
    assert "down_tube_L" not in bare.member_elems
    # the rev-4 truss members are gone
    assert not names & {"lower_chord", "upper_chord", "diag_front", "strut", "shock_strut"}


def test_down_tube_is_the_large_section(bare):
    m = bare.model
    od = {mem: m.elements[e[0]].sec.dims[0] for mem, e in bare.member_elems.items()
          if bare.member_meta[mem]["frame"] and m.elements[e[0]].sec.kind == "circ_tube"}
    assert od["down_tube"] >= max(v for k, v in od.items() if k not in ("down_tube", "floor_loop")) - 1e-9


def test_floor_rails_low_and_pack_bay_flat(spec, pts):
    zf = spec["geometry"]["floor_z"]
    for k in ("pmf_L", "pmr_L", "hl_L", "rj_L", "pv_L"):
        assert pts[k][2] == pytest.approx(pts["pmf_L"][2])  # level rails
    od = spec["sections"]["floor_loop"]["od"]
    assert pts["pmf_L"][2] + od / 2 == pytest.approx(zf, abs=0.5)  # floor level = rail top
    assert zf < 330.0  # low floor (EL reference ~300 mm)


def test_shock_near_vertical_behind_axle_on_the_right(spec, pts):
    sn = FR.shock_names(spec)
    top, low = pts[sn["top"]], pts[sn["lower"]]
    axle = pts["rwc"]
    assert sn["side"] == "R" and low[1] < 0 and top[1] < 0  # right (-y), owner 10 Nov night; gear case on the left
    assert -40.0 < low[0] - axle[0] < 0.0  # lower eye just behind the axle
    lean = math.degrees(math.atan2(abs(top[0] - low[0]), top[2] - low[2]))
    assert lean <= 20.0  # near vertical (15 deg: DESIGN.md s12)
    assert top[2] > axle[2] + 250  # top eye up on the tail mount box


def test_motion_ratio_and_stroke(spec, pts):
    s = P1.shock_summary(spec)
    sh = SH.rear_shock()
    assert 0.95 <= s["mean_motion_ratio"] <= 0.995  # catalogue note: <= 0.995 for 100 mm of wheel travel
    assert s["stroke_for_travel_mm"] <= sh["stroke_mm"]
    sn = FR.shock_names(spec)
    L = np.linalg.norm(pts[sn["top"]] - pts[sn["lower"]])
    assert L == pytest.approx(sh["eye_to_eye_mm"], abs=1.0)  # frame eyes at the shock's extended length


def test_pivot_low_and_clear_of_motor_over_travel(spec, pts):
    piv = 0.5 * (pts["pivot_L"] + pts["pivot_R"])
    assert piv[2] < 330.0 and 300.0 < piv[0] < 420.0  # low at the frame, ~340 mm ahead of the axle (reference)
    # motor envelope (gearbox.yaml motor_envelope: OD 162) rotates with the swingarm; the frame must clear it
    # gearbox results: motor axis (143, 324.5), face y 130 .. 250 for the old drum plane; follows the drum plane
    dy = FR.drum_shift(spec)
    motor = np.array([142.9, 0.0, 324.5])
    y_lo, y_hi, r_m = 130.0 + dy, 250.0 + dy, 81.0
    sn = FR.shock_names(spec)
    sg = ShockGeometry(piv * 1e-3, pts[sn["top"]] * 1e-3, pts[sn["lower"]] * 1e-3, pts["rwc"] * 1e-3)
    bare = FR.build_vehicle(spec, occupants=(), running_gear=False)
    m = bare.model
    X, R = [], []
    for e in bare.frame_elements:
        el = m.elements[e]
        for t in np.linspace(0, 1, 5):
            X.append((m.nodes[el.i] + t * (m.nodes[el.j] - m.nodes[el.i])) * 1e3)
            R.append(el.sec.outer_radius * 1e3)
    X, R = np.array(X), np.array(R)
    worst = 1e9
    for w in np.linspace(-0.01, 0.10, 12):
        th = sg.theta_for_travel(w)
        c, s = math.cos(th), math.sin(th)
        rel = motor - piv
        mc = piv + np.array([c * rel[0] + s * rel[2], 0.0, -s * rel[0] + c * rel[2]])
        radial = np.hypot(X[:, 0] - mc[0], X[:, 2] - mc[2]) - r_m - R
        lateral = np.maximum(y_lo - (X[:, 1] + R), (X[:, 1] - R) - y_hi)
        clr = np.where(lateral > 0, np.where(radial > 0, np.hypot(lateral, radial), lateral), radial)
        worst = min(worst, float(clr.min()))
    assert worst >= 10.0, worst


def test_drum_plane_follows_catalogue(spec, pts):
    raw = FR.load_spec(P1.P1_YAML)
    dy = FR.drum_shift(raw)
    assert dy == pytest.approx(FR.drum_plane(raw) - raw["geometry"]["drum_plane_ref"])
    ref = raw["points"]["sa_motor"]["xyz"]
    assert pts["sa_motor"][1] == pytest.approx(ref[1] + dy)


def test_pack_slab_between_rails(spec):
    from pathlib import Path
    import json

    p = P1.RUNS / "battery" / "results.json"
    if not Path(p).exists():
        pytest.skip("phase-1b battery run not present")
    r = json.loads(Path(p).read_text())
    boxes = [b for b in r["layout"]["boxes"] if b["group"] == "enclosure"]
    if not boxes:
        pytest.skip("no enclosure boxes in the battery results")
    half_inner = spec["points"]["pmf"]["xyz"][1] - spec["sections"]["floor_loop"]["od"] / 2
    for b in boxes:
        assert max(abs(b["lo"][1]), abs(b["hi"][1])) < half_inner
    assert r["clearances"]["all_ok"]
