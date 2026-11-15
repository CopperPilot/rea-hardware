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
    assert piv[2] < 330.0 and 300.0 < piv[0] < 420.0  # low at the frame, ~355 mm ahead of the axle (reference)
    # motor envelope (gearbox.yaml motor_envelope: OD 162) rotates with the swingarm; the frame must clear it
    dy = FR.drum_shift(spec)
    motor = np.array([pts["sa_motor"][0], 0.0, pts["sa_motor"][2]])
    assert 44.0 <= motor[0] <= 94.0 and 254.0 <= motor[2] <= 304.0  # rev 7 (12 Nov): folded gearbox motor near rear axle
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


def test_rev7_seat_height_and_upward_sweeping_tail(spec, pts):
    from rea_hardware.vehicle import model as VM
    from rea_hardware.vehicle.parity.model_geom import static_pose

    # tail sweeps continuously upward from the seat-frame hoop top (hp) to the tail end (te) and tail loop (tc)
    assert pts["te_L"][2] - pts["hp_L"][2] >= 80.0
    assert pts["tc_L"][2] > pts["te_L"][2]
    assert pts["te_L"][2] >= 740.0
    # kerb seat height hits the 770 +- 10 mm spec target
    kerb = VM.load("rough_scooter", overrides={"bodies": {"rider": {"mass": 0.0}}})
    seat_ref = kerb.hardpoints["seat"] - np.array([0.0, 0.0, 0.075])
    seat_kerb_mm = float(static_pose(kerb)["to_world"](seat_ref)[0, 2]) * 1e3
    assert abs(seat_kerb_mm - 770.0) <= 10.0


def test_rev7_shock_mount_up_and_back_and_no_extra_hoop_brace(spec, pts, bare):
    names = {m["base"] for m in bare.member_meta.values() if m["frame"]}
    assert "hoop_brace" not in names  # diagonal hoop-to-pivot braces removed (not in the reference)
    assert abs(pts["hp_L"][0] - pts["hl_L"][0]) <= 20.0  # upright hoop at the rear of the pack bay
    sn = FR.shock_names(spec)
    top, low = pts[sn["top"]], pts[sn["lower"]]
    lean = math.degrees(math.atan2(abs(top[0] - low[0]), top[2] - low[2]))
    assert lean <= 8.0  # near-upright (6.0 deg vs 15.0 deg in rev 6)
    assert top[0] <= 40.0 and top[2] >= 615.0  # shock top moved back and up
    assert pts["rt_R"][0] <= 40.0 and pts["rt_R"][2] >= 715.0  # mount box raised and moved aft


def test_rev7_taller_steering_head(spec, pts):
    s0, s1 = spec["geometry"]["head_tube_s"]
    assert s1 - s0 >= 320.0  # 350 mm steering head column (was 160 mm in rev 6)
    assert pts["ht_top"][2] >= 950.0  # top of head tube raised to ~975 mm (was 840 mm in rev 6)


def test_rev7_pack_lowered_and_switchgear_under_lid(spec, pts):
    from rea_hardware.vehicle.battery import slab as S

    L = S.build()
    top_z = L.info["envelope"]["switchgear_top_z_mm"]
    assert top_z == pytest.approx(L.info["z"]["z_lid1"])  # switchgear under the floor lid (no raised hat)
    assert abs(top_z - pts["pmf_L"][2]) <= 30.0  # within +-30 mm of the floor-rail centreline
    assert abs(top_z - spec["geometry"]["floor_z"]) <= 30.0  # within +-30 mm of the floor-rail top
    # Amphenol HVSL800022A16I receptacle + mated HVSL800062A125 plug sit in the rear under-seat bay behind the hoop
    hv = next(b for b in L.boxes if b.name == "HV_connector")
    pl = next(b for b in L.boxes if b.name == "HV_plug")
    assert hv.hi[0] <= 462.0 and pl.hi[2] == pytest.approx(356.0)


def test_rev7_motor_near_axle_and_lateral_com_balanced(spec, pts):
    from rea_hardware.vehicle.mass import budget as B

    assert 44.0 <= pts["sa_motor"][0] <= 94.0 and 254.0 <= pts["sa_motor"][2] <= 304.0  # calibrated chassis_side_render.png (69, 279 mm)
    items, _ = B.collect()
    bud = B.budget(items)
    assert bud["kerb_kg"] <= B.S2_MAX_KG + 0.5  # kerb mass ~132.4 kg with CHS 76.3 x 2.3 floor_loop (owner 12 Nov)
    assert bud["bodies"]["swingarm"]["com_mm"][1] > 100.0  # left-side swingarm CoM offset kept
    assert bud["bodies"]["chassis"]["com_mm"][1] < -5.0  # right-side pack/electronics counter-balance
    assert 0.0 < bud["com_mm"][1] < 23.0  # net kerb lateral CoM reduced from +26.8 mm to ~+21.9 mm


def test_rev7_road_peak_abuse_and_weld_life(spec):
    from rea_hardware.vehicle.structure import life as LF

    lr = LF.run_life(spec, log=lambda *a: None)
    _, best = LF.peak_envelope(lr)
    assert lr["welds"][0]["life_worst_km"] >= 100_000.0
    assert best["peak"][0]["min_SF"] >= 1.5
    assert best["abuse"][0]["min_SF"] >= 1.0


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
