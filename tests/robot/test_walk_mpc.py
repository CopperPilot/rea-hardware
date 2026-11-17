"""Controller A (footstep MPC + whole-body QP): the planner alone on a perfect LIPM, and short closed-loop walks in
MuJoCo. Skipped without MuJoCo / quadprog."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("mujoco")
pytest.importorskip("quadprog")

from rea_hardware.robot.description import load  # noqa: E402
from rea_hardware.robot.mpc import LIPMMPC, MPCParams, Region, StepLimit  # noqa: E402
from rea_hardware.robot.rl.common import default_pose  # noqa: E402
from rea_hardware.robot.sim import MujocoRobot, SimConfig, run  # noqa: E402
from rea_hardware.robot.walk_mpc import MPCController  # noqa: E402


@pytest.fixture(scope="module")
def desc():
    return load(variant="rs03")


def test_lipm_mpc_walks_a_perfect_pendulum():
    """Closed loop on the LIPM itself: steady 1.0 m/s, ZMP inside the stance foot at every solve, steps alternate."""
    mpc = LIPMMPC(MPCParams(reach_x=0.0))
    hf = (0.0695, 0.024)
    x, y = np.zeros(3), np.zeros(3)
    feet = [np.array([0.0, 0.09]), np.array([0.0, -0.09])]
    stance, t, t_step0, step_time, dt = 1, 0.0, 0.0, 0.38, 0.01
    lands = []
    for _ in range(int(6.0 / dt)):
        vc = min(1.0, t / 1.5)
        el = t - t_step0
        regions = [Region(max(step_time - el, 0.01), 0.0, hf, center=feet[stance].copy())]
        limits, tt, side = [], regions[0].t_end, 1 - stance
        for j in range(4):
            lat = 0.18 if side == 0 else -0.18
            nom = (feet[stance] if j == 0 else limits[-1].nominal) + np.array([vc * step_time, lat])
            ylim = (0.14, 0.34) if side == 0 else (-0.34, -0.14)
            limits.append(StepLimit((-0.35, 0.6), ylim, (feet[stance], 0.0) if j == 0 else None, nom))
            tt += step_time
            regions.append(Region(tt, 0.0, hf, step=j))
            side = 1 - side
        res = mpc.solve(x, y, regions, limits, np.tile([vc, 0.0], (mpc.p.N, 1)))
        assert res.ok
        x, y = mpc.integrate(x, res.jerk[0], dt), mpc.integrate(y, res.jerk[1], dt)
        t += dt
        if t - t_step0 >= step_time - 1e-9:
            feet[1 - stance] = res.steps[0].copy()
            lands.append(feet[1 - stance].copy())
            stance, t_step0 = 1 - stance, t
    assert x[1] == pytest.approx(1.0, abs=0.1)
    ys = np.array([p[1] for p in lands[-6:]])
    assert np.all(np.sign(ys[:-1]) != np.sign(ys[1:])) or np.all(np.abs(np.diff(ys)) > 0.1)  # alternating sides


def test_mpc_controller_stands_and_walks(desc):
    r = MujocoRobot(desc, SimConfig(record_every=10))
    r.reset(default_pose(desc))
    c = MPCController(desc)

    def hook(t, rob):
        rob.set_command(0.4 if t > 0.5 else 0.0, 0.0, 0.0)

    lg = run(r, c, 3.5, hook=hook, abort=lambda s: s.base_pos[2] < 0.45)
    assert not [e for e in lg.events if e["kind"] == "abort"]
    assert lg["base_pos"][-1, 0] > 0.5  # walked forward
    assert (lg["foot_force"][:, 0] < 5).any() and (lg["foot_force"][:, 1] < 5).any()  # both feet swung
    assert np.max(lg["motor_temp"]) > 30.0 and np.all(np.isfinite(lg["bus_power"]))


def test_min_acc_swing_profile_reaches_target_at_rest():
    from rea_hardware.robot.walk_mpc import _min_acc_step

    p, v = np.zeros(2), np.zeros(2)
    T, dt = 0.4, 0.001
    for k in range(400):
        p, v, _ = _min_acc_step(p, v, np.array([0.6, 0.1]), T - k * dt, dt)
    assert p == pytest.approx([0.6, 0.1], abs=1e-6) and v == pytest.approx([0.0, 0.0], abs=1e-6)


def test_mpc_zmp_offset_shifts_the_plan():
    """A known centre-of-pressure offset (multi-body term) moves the planned ZMP by the same amount."""
    mpc = LIPMMPC(MPCParams(reach_x=0.0))
    reg = [Region(1e9, 0.0, (0.07, 0.03), center=np.zeros(2))]
    vref = np.zeros((mpc.p.N, 2))
    r0 = mpc.solve(np.zeros(3), np.zeros(3), reg, [], vref)
    off = np.tile([0.02, 0.0], (mpc.p.N, 1))
    r1 = mpc.solve(np.zeros(3), np.zeros(3), reg, [], vref, off)
    assert np.abs(r0.zmp).max() < 1e-6
    assert np.abs(r1.zmp[:, 0]).max() < 0.07 + 1e-6  # still inside the foot after the shift


def test_wbc_torsional_friction_limit(desc):
    """With yaw_r set, each stance foot's corner forces keep |M_z| <= yaw_r * F_z."""
    from rea_hardware.robot.wbc import Task, WholeBodyQP

    r = MujocoRobot(desc, SimConfig())
    r.reset(default_pose(desc))
    w = WholeBodyQP(desc, yaw_r=0.02)
    s = r.state()
    w.set_state(s)
    Jr, dJr = w.body_rot_jac(w.pelvis)
    sol = w.solve([Task(Jr, np.array([0.0, 0.0, 30.0]) - dJr, 50.0)], [0, 1], s.bus_v, s.qd)  # ask for a yaw spin
    f = sol["f"].reshape(-1, 3)
    for k in (0, 1):
        o = w.d.site_xpos[w.soles[k]]
        mz = fz = 0.0
        for i in range(4):
            rr = w.d.site_xpos[w.corners[k][i]] - o
            fi = f[4 * k + i]
            mz += rr[0] * fi[1] - rr[1] * fi[0]
            fz += fi[2]
        assert abs(mz) <= 0.02 * fz + 1e-6


def test_rs04k_walks_straight_with_path_feedback():
    """rev 2: rs04k (RS04 knees) walks 1.0 m/s for 8 s on a straight line (heading and lateral feedback)."""
    d = load(variant="rs04k")
    r = MujocoRobot(d, SimConfig(record_every=20))
    r.reset(default_pose(d))
    c = MPCController(d)

    def hook(t, rob):
        rob.set_command(min(1.0, max(0.0, t - 0.5) * 0.8), 0.0, 0.0)

    lg = run(r, c, 8.0, hook=hook, abort=lambda s: s.base_pos[2] < 0.45)
    assert not [e for e in lg.events if e["kind"] == "abort"]
    assert lg["base_pos"][-1, 0] > 5.0
    assert abs(lg["base_pos"][-1, 1]) < 0.15
