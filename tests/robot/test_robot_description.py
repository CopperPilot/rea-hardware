"""humanoid-oss description and MJCF text: SPEC numbers survive the YAML -> model path (no MuJoCo needed)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from rea_hardware.machine.scenario import load_dir
from rea_hardware.robot.description import load
from rea_hardware.robot.mjcf import build_mjcf
from rea_hardware.robot.tier0 import SCENARIOS


@pytest.fixture(scope="module")
def a():
    return load(variant="rs03")


@pytest.fixture(scope="module")
def aplus():
    return load(variant="rs04")


def test_joint_table(a):
    assert len(a.joints) == 26 and [j.index for j in a.joints] == list(range(26))
    names = a.joint_names
    assert names[0] == "left_hip_pitch" and names[6] == "right_hip_pitch" and names[12] == "waist_roll"
    assert names[19] == "right_shoulder_pitch" and names[25] == "head_yaw"
    # mirrored ranges (SPEC 3: right hip roll -100..+60, right shoulder roll -142..+13)
    assert a.joint("right_hip_roll").range_deg == (-100.0, 60.0)
    assert a.joint("right_shoulder_roll").range_deg == (-142.0, 13.0)
    assert a.joint("right_hip_pitch").range_deg == (-168.0, 146.0)
    # hip-pitch frame rolled 25 deg, mirrored on the right
    lh, rh = a.joint("left_hip_pitch").axis, a.joint("right_hip_pitch").axis
    assert math.isclose(math.degrees(math.atan2(lh[2], lh[1])), 25.0, abs_tol=1e-9)
    assert np.allclose(rh, lh * [1, 1, -1])


def test_actuator_sets(a, aplus):
    assert a.actuator_counts() == {"RS03": 14, "RS06": 11, "RS05": 1}
    assert aplus.actuator_counts() == {"RS04": 4, "RS03": 10, "RS06": 11, "RS05": 1}
    assert len(a.motors) == 26
    assert [m.name for m in a.motors if m.group == "ankle_motor"] == ["left_ankle_A", "left_ankle_B",
                                                                       "right_ankle_A", "right_ankle_B"]


def test_mass_budget_matches_spec(a, aplus):
    # SPEC 4: Option A 27.4-32.5 kg, midpoint 29.9; A+ 29.5-34.8, midpoint 32.2
    ra, rp = a.mass_rollup(), aplus.mass_rollup()
    assert ra["total_kg"] == pytest.approx(29.9, abs=0.05)
    assert rp["total_kg"] == pytest.approx(32.2, abs=0.1)
    assert ra["range_kg"] == pytest.approx([27.4, 32.5], abs=0.1)
    assert rp["range_kg"] == pytest.approx([29.5, 34.8], abs=0.1)
    subs = {s["subsystem"]: s["kg"] for s in ra["subsystems"]}
    assert subs["actuators"] == pytest.approx(19.67, abs=0.01)  # SPEC 4: 19.28-20.07 kg
    assert ra["limbs"]["left_leg"] == ra["limbs"]["right_leg"]


def test_geometry_targets(a):
    p = a.params
    assert p["pelvis_height_m"] + p["head_yaw_z_m"] + p["head_top_m"] == pytest.approx(1.230, abs=0.001)
    org = a.link_origins()
    assert org["left_foot"][1] == pytest.approx(0.0863, abs=1e-4)  # 173 mm foot spacing
    assert org["left_hip_pitch_link"][2] - org["left_shank"][2] == pytest.approx(0.291, abs=1e-6)  # thigh
    assert org["left_shank"][2] - org["left_ankle_cross"][2] == pytest.approx(0.310, abs=1e-6)  # shank


def test_actuator_envelope_matches_spec(a):
    rs03, rs06 = a.actuators["RS03"], a.actuators["RS06"]
    assert rs03.no_load_speed(44.4) == pytest.approx(19.4, abs=0.05)  # SPEC 3
    assert rs03.no_load_speed(36.0) == pytest.approx(15.7, abs=0.05)
    assert rs06.no_load_speed(44.4) == pytest.approx(46.5, abs=0.05)
    cap = a.ankle_capability()  # SPEC 3.1
    assert cap["pitch_peak_nm"] == pytest.approx(111, abs=0.5)
    assert cap["roll_peak_nm"] == pytest.approx(74, abs=0.5)
    assert cap["pitch_no_load_rad_s_nominal"] == pytest.approx(30.1, abs=0.1)


def test_ankle_map_inverse(a):
    B = a.ankle_matrix()
    tau = np.array([40.0, -10.0])
    tm = np.linalg.solve(B, tau)
    assert np.allclose(B @ tm, tau)
    assert np.allclose(np.linalg.solve(B, [111.17647, 0.0]), [36.0, 36.0], atol=1e-3)  # both motors at peak


def test_mjcf_text(a):
    x = build_mjcf(a)
    assert x.count("<motor ") == 26 and x.count("<fixed ") == 4 and x.count('type="hinge"') == 26
    assert "<freejoint" in x and "<freejoint" not in build_mjcf(a, floating=False)
    assert 'name="left_sole"' in x and 'name="imu"' in x


def test_scenarios_tier0():
    sc = load_dir(SCENARIOS, tier=0)
    assert [s.id for s in sc] == [f"T0.{i}" for i in range(1, 9)]
    stubs = {s.id for s in sc if not s.runnable}
    assert stubs == {"T0.3", "T0.6", "T0.7", "T0.8"}
    assert all(s.needs for s in sc if not s.runnable)
    assert all(s.criteria for s in sc if s.runnable)
