"""Pieces the RL trainer (JAX / MJX, robot/rl/env.py) and the policy runner (numpy, robot/rl/policy.py) share, so
the policy sees the same observation and drives the same actuator limits in training and in the scored runs.

Everything here is written for an array module ``xp`` (numpy or jax.numpy).

Observation (52 values, what hardware also has; all in the pelvis / IMU frame):
    gyro (3) x 0.25 | gravity direction (3) | base linear velocity from the state estimator (3) x 0.5 |
    command vx, vy, wz (3) | 12 leg joint angles - default (12) | 12 leg joint rates (12) x 0.05 |
    last action (12) | gait clock sin / cos (2) | foot contact left / right from the per-foot sensors (2)
Action (12): leg joint position targets, q_des = q_default + ACTION_SCALE * a, run through the MIT-mode PD law on
the drives at 1 kHz (sim: every physics step). Waist, arms and head hold the default posture with PD.
"""

from __future__ import annotations

import math

import numpy as np

from ..description import LEG_GROUPS, RobotDescription

OBS_SIZE = 52
ACT_SIZE = 12
ACTION_SCALE = 0.5  # rev 2 (rev 1: 0.25 allowed only +-0.25 rad about the default pose: too little stride)
POLICY_DT = 0.02  # 50 Hz policy (SPEC Open Q16: rates chosen per controller in sim)

# PD gains used by the RL policy (Prop). Stiff enough that the default pose stands passively (ankle pitch kp >
# m g h / 2 per ankle, about 100 N m/rad), which the policy needs early in training.
RL_GAINS = {"hip_pitch": (200, 4.0), "hip_roll": (150, 3.0), "hip_yaw": (100, 2.5), "knee": (200, 5.0),
            "ankle_pitch": (200, 4.0), "ankle_roll": (80, 2.0), "waist_roll": (200, 4.0), "waist_yaw": (200, 4.0),
            "shoulder_pitch": (60, 2.0), "shoulder_roll": (60, 2.0), "shoulder_yaw": (40, 1.0), "elbow": (40, 1.0),
            "wrist_roll": (20, 0.5), "head_pitch": (20, 0.5), "head_yaw": (5, 0.2)}


def default_pose(desc: RobotDescription) -> np.ndarray:
    """Standing pose (desc.poses['stand']) with the arms slightly out from the body."""
    q = np.zeros(len(desc.joints))
    st = desc.poses["stand"]
    for i, j in enumerate(desc.joints):
        q[i] = st.get(j.group, st.get(j.name, 0.0))
        if j.group == "shoulder_roll":
            q[i] = 0.15 if j.side == "left" else -0.15
    return q


def leg_index(desc: RobotDescription) -> np.ndarray:
    return np.array([i for i, j in enumerate(desc.joints) if j.group in LEG_GROUPS])


def gains(desc: RobotDescription) -> tuple[np.ndarray, np.ndarray]:
    kp = np.array([RL_GAINS[j.group][0] for j in desc.joints], float)
    kd = np.array([RL_GAINS[j.group][1] for j in desc.joints], float)
    return kp, kd


def motor_table(desc: RobotDescription) -> dict[str, np.ndarray]:
    """Per motor slot (26, joint-index order; the ankle pitch / roll slots are motors A / B): peak torque, no-load
    speed per volt, knee fraction. Used for the envelope clamp in JAX and numpy."""
    peak, w0v, knee = [], [], []
    for mo in desc.motors:
        a = desc.actuators[mo.actuator]
        peak.append(a.peak_torque)
        w0v.append(a.no_load_rpm * 2 * math.pi / 60 / a.rated_voltage)
        knee.append(a.knee_fraction)
    return {"peak": np.array(peak), "w0_per_v": np.array(w0v), "knee": np.array(knee)}


def ankle_slots(desc: RobotDescription) -> list[tuple[int, int]]:
    jn = desc.joint_names
    return [(jn.index(f"{s}_ankle_pitch"), jn.index(f"{s}_ankle_roll")) for s in ("left", "right")]


def envelope_limit(xp, tau, w, peak, w0, knee):
    """Largest |tau| available per motor (vectorised machine/actuator.py ActuatorSpec.torque_limit)."""
    wk = knee * w0
    aw = xp.abs(w)
    lim = xp.where(aw <= wk, peak, peak * (w0 - aw) / xp.maximum(w0 - wk, 1e-6))
    lim = xp.clip(lim, 0.0, peak)
    braking = tau * w < 0
    return xp.where(braking, peak, lim)


def gait_frequency(xp, cmd):
    """Gait-clock frequency (full cycle, Hz) for a command: faster cadence at higher speed (Prop)."""
    v = xp.sqrt(cmd[..., 0] ** 2 + cmd[..., 1] ** 2)
    return 1.4 + 0.6 * xp.clip(v / 2.5, 0.0, 1.0)


def observation(xp, gyro_b, grav_b, vel_b, cmd, q_leg_rel, qd_leg, last_act, phase, contact):
    return xp.concatenate([gyro_b * 0.25, grav_b, vel_b * 0.5, cmd, q_leg_rel, qd_leg * 0.05, last_act,
                           xp.stack([xp.sin(phase), xp.cos(phase)], -1), contact], -1)
