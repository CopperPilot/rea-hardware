"""Run the trained RL locomotion policy as a robot Controller, with numpy only (no JAX at run time).

``policy.npz`` holds the observation normaliser (mean, std) and the MLP weights (swish hidden layers; the last
layer gives the mean and scale of a tanh-normal; the deterministic action is tanh(mean)). ``policy.json`` holds the
training config (env randomisation, reward weights, PPO settings, gains) next to it.

:class:`RLController` runs the policy at 50 Hz from the RobotState (IMU gyro and gravity, the state estimator's base
velocity, encoders, per-foot contact sensors) and the commanded velocity in ``state.extra['cmd_vel']``; between
policy ticks the drives hold the last targets with the MIT-mode PD law at 1 kHz.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from ..controller import JointCommand, RobotState
from ..description import RobotDescription
from . import common as C

POLICY_DIR = Path(__file__).resolve().parents[1] / "data" / "policies"
DEFAULT_POLICY = POLICY_DIR / "rl_policy_rs03.npz"


def default_policy(variant: str | None = None) -> Path:
    """The packaged policy trained for ``variant`` (rl_policy_<variant>.npz) when there is one, else the rs03 one."""
    p = POLICY_DIR / f"rl_policy_{variant}.npz"
    return p if variant and p.exists() else DEFAULT_POLICY


def _swish(x):
    return x / (1.0 + np.exp(-x))


class NumpyPolicy:
    def __init__(self, arrays: dict | Path | str):
        if not isinstance(arrays, dict):
            with np.load(Path(arrays)) as z:
                arrays = {k: z[k] for k in z.files}
        self.mean = arrays["obs_mean"].astype(np.float64)
        self.std = arrays["obs_std"].astype(np.float64)
        n = len([k for k in arrays if k.startswith("w")])
        self.layers = [(arrays[f"w{i}"].astype(np.float64), arrays[f"b{i}"].astype(np.float64)) for i in range(n)]

    def act_batch(self, obs: np.ndarray) -> np.ndarray:
        x = (np.asarray(obs, np.float64) - self.mean) / self.std
        for i, (w, b) in enumerate(self.layers):
            x = x @ w + b
            if i < len(self.layers) - 1:
                x = _swish(x)
        loc = x[..., : x.shape[-1] // 2]
        return np.tanh(loc)

    def act(self, obs: np.ndarray) -> np.ndarray:
        return self.act_batch(obs[None])[0]


def _R(q) -> np.ndarray:
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class RLController:
    """Controller protocol wrapper. ``state.extra['cmd_vel']`` = (vx, vy, wz) in the heading frame."""

    name = "rl-ppo-mjx"

    def __init__(self, desc: RobotDescription, policy: Path | str | None = None, contact_n: float = 20.0):
        path = Path(policy) if policy else default_policy(desc.variant)
        if not path.exists():
            raise FileNotFoundError(f"RL policy {path} not found: train one with `rea-hw robot rl-train`")
        self.policy = NumpyPolicy(path)
        meta = path.with_suffix(".json")
        self.meta = json.loads(meta.read_text()) if meta.exists() else {}
        self.action_scale = float(self.meta.get("action_scale", C.ACTION_SCALE))  # the scale it was trained with
        self.desc = desc
        self.leg = C.leg_index(desc)
        self.q0 = C.default_pose(desc)
        self.kp, self.kd = C.gains(desc)
        self.lo = np.array([j.range[0] for j in desc.joints])
        self.hi = np.array([j.range[1] for j in desc.joints])
        self.contact_n = contact_n
        self.dt = C.POLICY_DT
        self.reset(None, {})

    def reset(self, state: RobotState | None, params: dict) -> None:
        self.t_next = -1.0
        self.phase = 0.0
        self.last_act = np.zeros(C.ACT_SIZE)
        self.q_des = self.q0.copy()
        self.t_prev = None
        self.damp = False

    def observation(self, s: RobotState, cmd: np.ndarray) -> np.ndarray:
        R = _R(s.base_quat)
        gyro = R.T @ s.base_angvel
        g = s.gravity / np.linalg.norm(s.gravity)
        grav = R.T @ g
        vel = R.T @ s.base_linvel
        contact = (np.asarray(s.foot_force) > self.contact_n).astype(float)
        return C.observation(np, gyro, grav, vel, cmd, s.q[self.leg] - self.q0[self.leg], s.qd[self.leg],
                             self.last_act, np.asarray(self.phase), contact)

    def __call__(self, s: RobotState) -> JointCommand:
        cmd = np.asarray((s.extra or {}).get("cmd_vel", np.zeros(3)), float)
        if s.t >= self.t_next - 1e-9:
            if self.t_prev is not None:
                f = float(C.gait_frequency(np, cmd))
                self.phase = (self.phase + 2 * math.pi * f * (s.t - self.t_prev)) % (2 * math.pi)
            self.t_prev = s.t
            a = self.policy.act(self.observation(s, cmd))
            self.last_act = a
            q = self.q0.copy()
            q[self.leg] += self.action_scale * a
            self.q_des = np.clip(q, self.lo, self.hi)
            self.t_next = s.t + self.dt
        n = len(self.q0)
        return JointCommand(self.q_des.copy(), np.zeros(n), self.kp, self.kd, np.zeros(n))
