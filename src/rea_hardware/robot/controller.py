"""The interface between test scenarios and controllers. The simulator and the hardware runner both use it.

A scenario runner calls a :class:`Controller` once per control tick with a :class:`RobotState` and applies the
returned :class:`JointCommand` with the per-joint law that the RobStride MIT mode also uses on hardware
([A] 1.1, "MIT mode"):

    tau_joint = kp * (q_des - q) + kd * (qd_des - qd) + tau_ff          (joint space, 26 joints)

The backend then maps joint torques to the 26 motors (ankle pitch / roll -> motors A / B through the linkage)
and clamps each motor to its torque-speed envelope at the present bus voltage. What the controller asked for
is logged as the *demand* (``tau_cmd``, ``motor_tau_cmd``). What the actuators delivered is logged as ``tau`` /
``motor_tau``. Torque sizing therefore sees the demand even when an actuator saturates.

Controllers in this package:
* :class:`HoldController`: fixed PD posture (used for the joint sweeps).
* ``stand.StandController``: quasi-static balance (PD posture + contact-force feed-forward + COM / torso
  feedback), used by T0.4 tilt and T0.5 push.

Walking controllers (MPC + whole-body QP, and an RL policy; SPEC owner decision) will implement the same protocol.
They are not written yet. A controller may keep its own model (for example the generated MJCF) for kinematics.
On hardware it gets the same RobotState fields from the joint encoders, IMU and foot sensors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import numpy as np


@dataclass
class RobotState:
    t: float
    q: np.ndarray  # (26,) joint positions, rad, joint-index order
    qd: np.ndarray  # (26,) rad/s
    base_pos: np.ndarray  # (3,) pelvis origin, m, platform/world frame
    base_quat: np.ndarray  # (4,) w x y z
    base_linvel: np.ndarray  # (3,) world frame
    base_angvel: np.ndarray  # (3,) world frame
    gravity: np.ndarray  # (3,) gravity vector in the platform/world frame (tilt shows up here), m/s^2
    foot_force: np.ndarray  # (2,) normal force left, right, N
    bus_v: float = 44.4
    extra: dict = field(default_factory=dict)


@dataclass
class JointCommand:
    q_des: np.ndarray
    qd_des: np.ndarray
    kp: np.ndarray
    kd: np.ndarray
    tau_ff: np.ndarray

    def torque(self, q: np.ndarray, qd: np.ndarray) -> np.ndarray:
        """The MIT-mode law, evaluated on the backend at the control rate."""
        return self.kp * (self.q_des - q) + self.kd * (self.qd_des - qd) + self.tau_ff

    @classmethod
    def zeros(cls, n: int) -> JointCommand:
        z = np.zeros(n)
        return cls(z.copy(), z.copy(), z.copy(), z.copy(), z.copy())


@runtime_checkable
class Controller(Protocol):
    name: str

    def reset(self, state: RobotState, params: dict) -> None:
        """Called once before the first tick with the initial state and the scenario's params."""

    def __call__(self, state: RobotState) -> JointCommand:
        """One control tick (1 kHz in sim; SPEC: 1 kHz joint loop)."""


class HoldController:
    """PD to a fixed posture with optional per-joint targets that the scenario changes over time."""

    name = "hold"

    def __init__(self, q_des: np.ndarray, kp: np.ndarray, kd: np.ndarray, tau_ff: np.ndarray | None = None):
        self.cmd = JointCommand(np.array(q_des, float), np.zeros(len(q_des)), np.array(kp, float),
                                np.array(kd, float), np.zeros(len(q_des)) if tau_ff is None else np.array(tau_ff))

    def reset(self, state: RobotState, params: dict) -> None:
        pass

    def __call__(self, state: RobotState) -> JointCommand:
        return self.cmd
