"""humanoid-oss in MuJoCo: model compile, actuation path, run log, metrics and short Tier 0 runs.
Skipped when MuJoCo (the optional ``robot`` extra) is not installed."""

from __future__ import annotations

import json

import numpy as np
import pytest

mujoco = pytest.importorskip("mujoco")

from rea_hardware.machine.runlog import LogRecorder, RunLog  # noqa: E402
from rea_hardware.machine.scenario import load_scenario  # noqa: E402
from rea_hardware.robot import metrics as RM  # noqa: E402
from rea_hardware.robot import tier0 as T  # noqa: E402
from rea_hardware.robot.controller import Controller, HoldController, JointCommand  # noqa: E402
from rea_hardware.robot.description import load  # noqa: E402
from rea_hardware.robot.log import schema  # noqa: E402
from rea_hardware.robot.sim import MujocoRobot, SimConfig, run  # noqa: E402
from rea_hardware.robot.stand import StandController  # noqa: E402


@pytest.fixture(scope="module")
def desc():
    return load(variant="rs03")


def test_model_compiles_and_matches_description(desc):
    r = MujocoRobot(desc)
    assert r.m.nu == 26 and r.m.njnt == 27 and r.m.ntendon == 4
    assert r.total_mass == pytest.approx(desc.total_mass(), rel=1e-9)
    r.reset(np.zeros(26), on_floor=False)
    roll = desc.mass_rollup()
    assert np.allclose(r.d.subtree_com[r.pelvis] * 1e3, roll["com_mm"], atol=0.1)


def test_ankle_motors_drive_pitch_and_roll(desc):
    r = MujocoRobot(desc, SimConfig(floating=False, base_height=1.6))
    r.reset(np.zeros(26), on_floor=False)
    ip, ir = r.ankles[0]
    tau_j = np.zeros(26)
    tau_j[ip], tau_j[ir] = 30.0, -12.0
    tm = r.joint_to_motor(tau_j)
    assert np.allclose(r.motor_to_joint(tm), tau_j)
    r.d.ctrl[:] = 0
    r.d.ctrl[r.aid] = tm
    mujoco.mj_forward(r.m, r.d)
    assert r.d.qfrc_actuator[r.dadr[ip]] == pytest.approx(30.0, rel=1e-5)
    assert r.d.qfrc_actuator[r.dadr[ir]] == pytest.approx(-12.0, rel=1e-5)


def test_actuator_clamp_and_demand_logged(desc):
    r = MujocoRobot(desc, SimConfig(floating=False, base_height=1.6))
    r.reset(np.zeros(26), on_floor=False)
    st = r.state()
    cmd = JointCommand.zeros(26)
    cmd.tau_ff[3] = 100.0  # knee demand above the RS03 peak
    out = r.apply(cmd, st)
    assert out["tau_cmd"][3] == 100.0 and out["motor_tau"][3] == pytest.approx(60.0)


def test_stand_log_schema_and_roundtrip(desc, tmp_path):
    r = MujocoRobot(desc)
    r.reset(r.pose_vector(desc.poses["stand"]))
    c = StandController(desc)
    assert isinstance(c, Controller) and isinstance(HoldController(np.zeros(26), np.zeros(26), np.zeros(26)), Controller)
    lg = run(r, c, 1.5, meta={"scenario": "test"})
    assert lg.validate(r.schema) == []
    w = lg.window(1.0, None)
    assert w["foot_force"].sum(axis=1).mean() == pytest.approx(r.total_mass * 9.81, rel=0.03)
    assert RM.first_failure(lg, 0.5)["t"] is None
    back = RunLog.load(lg.save(tmp_path / "stand.npz"))
    assert back.meta["controller"] == c.name and np.allclose(back["q"], lg["q"])
    assert back.validate(schema(desc.joint_names, [m.name for m in desc.motors])) == []


def test_failure_metric_on_synthetic_log():
    t = np.arange(0, 1.0, 0.01)
    n = len(t)
    rec = LogRecorder()
    for k in range(n):
        ff = [300.0, 0.0 if t[k] > 0.6 else 300.0]
        rec.add(t[k], {"base_quat": [1, 0, 0, 0], "gravity": [0, 0, -9.81], "base_pos": [0, 0, 0.7],
                       "foot_pos": [0, 0.08, 0, 0, -0.08, 0], "foot_force": ff})
    f = RM.first_failure(rec.to_log())
    assert f["reason"] == "foot lift" and f["t"] == pytest.approx(0.61, abs=0.011)


def _quick(directions, max_key, max_val, kind):
    sc = load_scenario(T.SCENARIOS / ("t0_4_tilt.yaml" if kind == "tilt" else "t0_5_push.yaml"))
    sc.params[max_key] = max_val
    return sc, T.Options(quick=True, directions=directions, log=lambda s: None)


def test_tilt_holds_small_angle(desc):
    sc, opt = _quick(["toes_up"], "max_deg", 8.0, "tilt")
    r = T.t04_tilt(desc, sc, opt)
    assert r.metrics["tilt_toes_up_deg"] == pytest.approx(8.0, abs=0.1)  # reached the ramp end standing
    assert r.metrics["failure_modes"]["toes_up"] == ["reached ramp end"]
    assert r.metrics["stand_thermal_ratio_max"] < 1.0 and r.trial_count == 1


def test_push_holds_small_force(desc):
    sc, opt = _quick(["left"], "max_n", 20.0, "push")
    r = T.t05_push(desc, sc, opt)
    assert r.metrics["push_left_n"] == pytest.approx(20.0, abs=0.1)
    assert r.status == "FAIL"  # 20 N is below the 25 N pass mark: the criterion is evaluated
    assert opt.demand["push"] and opt.demand["standing"]


def test_joint_sweep_subset(desc):
    sc = load_scenario(T.SCENARIOS / "t0_2_joints.yaml")
    r = T.t02_joints(desc, sc, T.Options(joints=["left_knee", "head_yaw"], log=lambda s: None))
    assert r.metrics["joints_swept"] == 2
    assert r.metrics["range_short_deg_max"] <= 2.0 and r.metrics["sweep_saturation_frac_max"] == 0.0
    assert r.metrics["effort_margin_min"] == pytest.approx(1.0)  # RS03 60 / URDF 60: SPEC finding 1
    assert r.metrics["speed_margin_empty_min"] < 1.0  # SPEC finding 2: 15.7 rad/s at 36 V vs 18.8


def test_mass_gate_variants(desc):
    sc = load_scenario(T.SCENARIOS / "t0_1_mass.yaml")
    ra = T.t01_mass(desc, sc, T.Options())
    rp = T.t01_mass(load(variant="rs04"), sc, T.Options())
    assert ra.status == "PASS" and ra.metrics["model_com_err_mm"] < 1.0
    assert rp.status == "FAIL" and rp.metrics["mass_kg"] > 31.0  # SPEC 4: A+ misses 31 kg at midpoints


def test_cli_tier0_quick_subset(tmp_path, monkeypatch):
    """The CLI path end to end, on a reduced scenario set (1 direction, 1 joint) to stay fast."""
    from rea_hardware import cli

    orig = T.Options

    def small(**kw):
        return orig(directions=["left", "left_up"], joints=["head_yaw"], **kw)

    monkeypatch.setattr(T, "Options", small)
    rc = cli.main(["robot", "tier0", "--variant", "rs03", "--quick", "--out", str(tmp_path)])
    card = json.loads((tmp_path / "scorecard.json").read_text())
    assert rc in (0, 1)
    assert {r["id"]: r["status"] for r in card["results"]}["T0.3"] in ("PASS", "FAIL")
    assert [r["id"] for r in card["results"]] == [f"T0.{i}" for i in range(1, 9)]
    assert (tmp_path / "scorecard.md").read_text().startswith("# humanoid-oss Tier 0")
    assert (tmp_path / "humanoid_oss_rs03.xml").exists()
    groups = {r["group"] for r in card["meta"]["torque_demand"]}
    assert {"knee", "hip_pitch", "ankle_motor"} <= groups


def test_cli_mjcf(tmp_path):
    from rea_hardware import cli

    out = tmp_path / "m.xml"
    assert cli.main(["robot", "mjcf", "--variant", "rs04", "--out", str(out)]) == 0
    m = mujoco.MjModel.from_xml_path(str(out))
    assert m.nu == 26
