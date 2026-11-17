"""Controller B (RL policy): the numpy policy runner, the controller wrapper, and the MJX training env's actuator
map (skips without MuJoCo / JAX)."""

from __future__ import annotations

import os

import numpy as np
import pytest

from rea_hardware.robot.description import load
from rea_hardware.robot.rl import common as C
from rea_hardware.robot.rl.policy import DEFAULT_POLICY, NumpyPolicy


@pytest.fixture(scope="module")
def desc():
    return load(variant="rs03")


def _random_policy(seed=0, sizes=(C.OBS_SIZE, 32, 32, 2 * C.ACT_SIZE)):
    rng = np.random.default_rng(seed)
    arr = {"obs_mean": rng.normal(size=sizes[0]).astype(np.float32),
           "obs_std": (1 + rng.random(sizes[0])).astype(np.float32)}
    for i in range(len(sizes) - 1):
        arr[f"w{i}"] = (0.3 * rng.normal(size=(sizes[i], sizes[i + 1]))).astype(np.float32)
        arr[f"b{i}"] = (0.1 * rng.normal(size=sizes[i + 1])).astype(np.float32)
    return arr


def test_numpy_policy_forward():
    arr = _random_policy()
    pol = NumpyPolicy(arr)
    obs = np.random.default_rng(1).normal(size=(5, C.OBS_SIZE))
    x = (obs - arr["obs_mean"]) / arr["obs_std"]
    for i in range(3):
        x = x @ arr[f"w{i}"] + arr[f"b{i}"]
        if i < 2:
            x = x / (1 + np.exp(-x))  # swish
    assert np.allclose(pol.act_batch(obs), np.tanh(x[:, :C.ACT_SIZE]), atol=1e-5)
    assert np.all(np.abs(pol.act_batch(obs)) <= 1)


def test_observation_layout(desc):
    o = C.observation(np, np.zeros(3), np.array([0, 0, -1.0]), np.zeros(3), np.array([1.0, 0, 0]), np.zeros(12),
                      np.zeros(12), np.zeros(12), np.asarray(0.0), np.ones(2))
    assert o.shape == (C.OBS_SIZE,)
    assert o[9] == 1.0 and o[-4] == 0.0 and o[-3] == 1.0  # command vx; clock sin / cos
    assert len(C.leg_index(desc)) == C.ACT_SIZE


def test_rl_controller_runs(desc, tmp_path):
    pytest.importorskip("mujoco")
    from rea_hardware.robot.rl.policy import RLController
    from rea_hardware.robot.sim import MujocoRobot, SimConfig, run

    path = DEFAULT_POLICY if DEFAULT_POLICY.exists() else tmp_path / "p.npz"
    if not DEFAULT_POLICY.exists():
        np.savez(path, **_random_policy(sizes=(C.OBS_SIZE, 16, 2 * C.ACT_SIZE)))
    r = MujocoRobot(desc, SimConfig(record_every=20))
    r.reset(C.default_pose(desc))
    c = RLController(desc, path)
    lg = run(r, c, 1.0, abort=lambda s: s.base_pos[2] < 0.4)
    assert len(lg.t) > 10 and np.all(np.isfinite(lg["tau_cmd"]))
    if DEFAULT_POLICY.exists():  # the trained policy stands with a zero command
        assert not [e for e in lg.events if e["kind"] == "abort"]


def test_training_env_actuator_map_matches_the_sim(desc):
    """The MJX env's joint -> motor map, envelope clamp and motor -> joint map equal robot/sim.py's."""
    pytest.importorskip("mujoco")
    os.environ.setdefault("JAX_PLATFORMS", "cpu")
    pytest.importorskip("jax")
    pytest.importorskip("brax")
    pytest.importorskip("mujoco.mjx")
    import jax.numpy as jnp

    from rea_hardware.robot.rl.env import HumanoidJoystick
    from rea_hardware.robot.sim import MujocoRobot, SimConfig

    env = HumanoidJoystick(desc)
    sim = MujocoRobot(desc, SimConfig())
    rng = np.random.default_rng(0)
    q = C.default_pose(desc) + 0.1 * rng.normal(size=26)
    qd = 3.0 * rng.normal(size=26)
    q_des = C.default_pose(desc) + 0.3 * rng.normal(size=26)
    tau, tm, wm, _ = env.actuate(jnp.array(q), jnp.array(qd), jnp.array(q_des), 44.4, 1.0)
    kp, kd = C.gains(desc)
    tm_ref = sim.joint_to_motor(kp * (q_des - q) - kd * qd)
    wm_ref = sim.motor_velocity(qd)
    lim = sim.motor_limits(tm_ref, wm_ref, 44.4)
    assert np.allclose(np.asarray(wm), wm_ref, atol=1e-5)
    assert np.allclose(np.asarray(tm), np.clip(tm_ref, -lim, lim), atol=1e-3)
    assert np.allclose(np.asarray(tau), sim.motor_to_joint(np.clip(tm_ref, -lim, lim)), atol=1e-3)


def test_rev2_reward_and_command_curriculum(desc):
    """Rev 2: no survival bonus; the command curriculum starts at 0-0.5 m/s forward and widens to 0-1.5 m/s with
    turning; one env step runs and reports the stepping terms."""
    pytest.importorskip("mujoco")
    os.environ.setdefault("JAX_PLATFORMS", "cpu")
    pytest.importorskip("jax")
    pytest.importorskip("brax")
    pytest.importorskip("mujoco.mjx")
    import jax

    from rea_hardware.robot.rl.env import REWARD, HumanoidJoystick

    assert "alive" not in REWARD and "upright" not in REWARD
    assert REWARD["air_time"] > 0 and REWARD["stand_still"] < 0 and REWARD["both_air"] < 0
    env = HumanoidJoystick(desc)
    assert np.allclose([float(x) for x in env.cmd_ranges(0.0)], [0.0, 0.5, 0.0, 0.0])
    lo, hi, vy, wz = (float(x) for x in env.cmd_ranges(1.0))
    assert lo <= 0.0 and hi == pytest.approx(1.5) and wz > 0.5
    cmds = np.array([np.asarray(env._sample_cmd(k, 0.0)) for k in jax.random.split(jax.random.PRNGKey(0), 64)])
    assert np.all(cmds[:, 0] >= 0) and np.all(cmds[:, 0] <= 0.5) and np.all(cmds[:, 1:] == 0)
    s = env.reset(jax.random.PRNGKey(0))
    s = env.step(s, np.zeros(C.ACT_SIZE))
    for k in ("r_air_time", "r_single_support", "r_stand_still", "level"):
        assert np.isfinite(float(s.metrics[k]))


def test_runner_uses_the_trained_action_scale(desc, tmp_path):
    from rea_hardware.robot.rl.policy import RLController

    path = tmp_path / "p.npz"
    np.savez(path, **_random_policy(sizes=(C.OBS_SIZE, 16, 2 * C.ACT_SIZE)))
    path.with_suffix(".json").write_text('{"action_scale": 0.25}')
    assert RLController(desc, path).action_scale == 0.25
