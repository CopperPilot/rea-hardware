"""Phase-1 hardware in the dynamics: frame hardpoints, rear-shock motion ratio, lumped frame compliance."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics import linear
from rea_hardware.vehicle.dynamics.multibody import IX, NQ, Vehicle
from rea_hardware.vehicle.events import decay
from rea_hardware.vehicle.events.stability import classify
from rea_hardware.vehicle.model.hardpoints import ShockGeometry, frame_points
from rea_hardware.vehicle.paths import RUNS
from rea_hardware.vehicle.structure import frame as FR

EXPORT = RUNS / "structure" / "export"  # frame in geometry.frame (rev 6)


@pytest.fixture(scope="module")
def m():
    return vm.load("rough_scooter")


# ----------------------------------------------------------------------------------------------- hardpoints
def test_geometry_comes_from_the_frame(m):
    pts, info, spec = frame_points(m.raw["geometry"]["frame"])
    pts_mm, _ = FR._resolve_points(spec)
    hp = m.hardpoints
    piv = 0.5 * (pts_mm["pivot_L"] + pts_mm["pivot_R"]) * 1e-3
    assert np.allclose(hp["pivot"], piv, atol=1e-9)  # the dynamics pivot IS the frame pivot (no offset)
    sn = FR.shock_names(spec)  # rev 6: left-hand shock (geometry.shock)
    assert np.allclose(hp["shock_top"], pts_mm[sn["top"]] * 1e-3)
    assert np.allclose(hp["shock_lower"], pts_mm[sn["lower"]] * 1e-3)
    g = m.raw["geometry"]
    assert g["wheelbase"] == pytest.approx(spec["geometry"]["wheelbase"] * 1e-3)
    assert g["rake_deg"] == pytest.approx(spec["geometry"]["rake_deg"])
    # the steering axis passes through the frame's head-tube axis: A and the head-tube bearings are collinear
    a = np.asarray(info["axis"])
    for p in (pts_mm["ht_bot"], pts_mm["ht_top"]):
        d = p * 1e-3 - hp["steer_point"]
        assert np.linalg.norm(d - (d @ a) * a) < 1e-6
    assert np.allclose(hp["steer_dir"], a, atol=1e-9)
    # trail from the frame's axis-ground point and wheelbase
    assert g["trail"] == pytest.approx(info["steer_axis_ground_mm"][0] * 1e-3 - g["wheelbase"], abs=1e-9)
    assert "swingarm_pivot" not in g.get("superseded", {})  # nothing typed in the parameter file any more


# ----------------------------------------------------------------------------------------------- motion ratio
def test_shock_kinematics_derivatives():
    sg = ShockGeometry([0.4, 0, 0.25], [0.421, -0.125, 0.4415], [0.13, -0.115, 0.286], [0.0, 0.0, 0.2424])
    for th in (0.0, 0.1, 0.2):
        h = 1e-6
        s1, ds = sg.compression(th)
        s2, _ = sg.compression(th + h)
        assert ds == pytest.approx((s2 - s1) / h, rel=1e-4)
        w1, w2 = sg.wheel_travel(th), sg.wheel_travel(th + h)
        assert sg.dwheel_dth(th) == pytest.approx((w2 - w1) / h, rel=1e-4)
    assert sg.compression(0.0)[0] == 0.0 and sg.wheel_travel(0.0) == 0.0


def test_rear_motion_ratio_fits_the_catalogue_shock(m):
    """Rev 6 near-vertical shock: mean motion ratio ~0.99 (<= 0.995) so 100 mm of wheel travel fits the Öhlins
    HO 227 99.5 mm stroke, slightly rising."""
    sh = m.raw["suspension"]["rear"]["shock"]
    sg = ShockGeometry(m.hardpoints["pivot"], sh["top_eye"], sh["lower_eye"], m.hardpoints["rear_axle"])
    s = sg.summary(m.raw["suspension"]["rear"]["travel"])
    assert 0.97 <= s["mean_motion_ratio"] <= 0.995
    assert 1.0 <= s["progression"] <= 1.10  # rising rate, not falling
    assert s["stroke_for_travel_mm"] <= sh["stroke"] * 1e3 + 0.5
    assert s["eye_to_eye_ref_mm"] == pytest.approx(sh["eye_to_eye"] * 1e3, abs=1.0)  # topped out at the reference


def test_shock_force_is_virtual_work_consistent(m):
    """Generalized force on swing = -F_shock ds/dswing: check against a finite-difference spring energy."""
    veh = Vehicle(m)
    k, F0 = veh.shock_prm["rate"], veh.shock_prm["preload"]

    def energy(th):
        s, _, _ = veh.shock_state(th)
        return F0 * s + 0.5 * k * s * s

    th = 0.12
    s, _, ds = veh.shock_state(th)
    Q = -(F0 + k * s) * ds
    h = 1e-6
    assert Q == pytest.approx(-(energy(th + h) - energy(th - h)) / (2 * h), rel=1e-5)


# ----------------------------------------------------------------------------------------------- compliance
def test_compliance_fit_reproduces_the_frame_fem(m):
    fc = m.raw["frame_compliance"]
    fem, lump = fc["check"]["fem"], fc["check"]["lumped"]
    for k in ("head_lateral_N_per_mm", "head_torsion_roll_kNm_per_deg", "pivot_y_N_per_mm",
              "pivot_axis_yaw_Nm_per_deg"):  # fitted exactly
        assert lump[k] == pytest.approx(fem[k], rel=1e-6), k
    for k in ("pivot_axis_roll_Nm_per_deg", "head_twist_about_steer_axis_kNm_per_deg"):  # not fitted: check
        assert lump[k] == pytest.approx(fem[k], rel=0.25), k
    h = fc["hinges"]
    assert 0.0 < h["twist_z"] < 0.77 and 0.4 < h["bend_x"] < 1.2


def test_compliance_values_match_the_structure_export(m):
    p = EXPORT / "stiffness.json"
    if not p.exists():
        pytest.skip("structure export not present")
    exp = json.loads(p.read_text())
    for k, v in m.raw["frame_compliance"]["stiffness"].items():
        assert v == pytest.approx(exp[k], rel=2e-3), k


def _lateral(veh, v, x0):
    A, keep, _ = linear.reduced_A(veh, v, veh.rolling_state(v, x0))
    weave, wobble, _ = classify(A, keep)
    return weave, wobble


def test_compliance_rigid_limit(m):
    """Locked hinges = rigid frame; very stiff hinges converge to it; nominal stiffness is a real change."""
    v = 60 / 3.6
    rigid = Vehicle(m, frame_compliance=False)
    assert {IX["twist"], IX["bend"]} <= set(rigid.locked)
    x0 = rigid.static_equilibrium(v)[:NQ]
    w_r = _lateral(rigid, v, x0)
    w_s = _lateral(Vehicle(m, frame_compliance=True, frame_stiffness_scale=1e4), v, x0)
    w_c = _lateral(Vehicle(m, frame_compliance=True), v, x0)
    for a, b in zip(w_r, w_s, strict=True):
        assert b["f_Hz"] == pytest.approx(a["f_Hz"], rel=2e-3)
        assert b["zeta"] == pytest.approx(a["zeta"], abs=2e-3)
    assert abs(w_c[1]["f_Hz"] - w_r[1]["f_Hz"]) > 0.02 or abs(w_c[1]["zeta"] - w_r[1]["zeta"]) > 0.005


def test_benchmark_has_no_frame_compliance():
    b = Vehicle(vm.load("benchmark_bicycle"), locked=("fork", "swing"))
    assert not b.frame_compliance and {IX["twist"], IX["bend"]} <= set(b.locked)


def test_decay_estimator():
    t = np.arange(0, 3, 1e-3)
    f0, z0 = 8.0, 0.12
    wn = 2 * math.pi * f0 / math.sqrt(1 - z0**2)
    y = np.where(t > 1.0, np.exp(-z0 * wn * (t - 1.0)) * np.sin(2 * math.pi * f0 * (t - 1.0)), 0.0)
    y += 0.02 * np.sin(2 * math.pi * 0.7 * t)  # slow weave-like drift outside the band
    f, z, _ = decay(t, y, 1.05)
    assert f == pytest.approx(f0, rel=0.03) and z == pytest.approx(z0, rel=0.15)
