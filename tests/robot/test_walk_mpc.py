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
