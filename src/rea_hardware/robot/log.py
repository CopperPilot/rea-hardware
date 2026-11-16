"""humanoid-oss run-log schema (machine/runlog.py format). Sim and hardware runs write the same channels.

| channel | unit | columns | hardware source |
|---|---|---|---|
| q, qd | rad, rad/s | 26 joints | actuator encoders (ankle pitch / roll from A / B through the linkage) |
| tau_cmd | N m | 26 joints | controller output: the demand (before actuator limits) |
| tau | N m | 26 joints | delivered joint torque (sim: after the envelope clamp; hw: from motor current) |
| motor_tau_cmd, motor_tau | N m | 26 motors | per-motor demand / delivered (ankle A / B instead of pitch / roll) |
| motor_vel | rad/s | 26 motors | encoders |
| motor_current | A | 26 motors | |tau| / Kt (NaN where Kt is unpublished: RS05); hw: driver telemetry |
| base_pos, base_quat, base_linvel, base_angvel | m, -, m/s, rad/s | xyz / wxyz | state estimator (IMU + kinematics) |
| com | m | xyz | model COM at the measured joint angles |
| foot_force | N | left, right | per-foot contact sensors (owner decision: FSR / load cells) |
| foot_pos | m | lx ly lz rx ry rz | kinematics; motion capture for slip |
| cop | m | xyz | centre of pressure of both feet (optional: needs >= 3 load cells per foot) |
| gravity | m/s^2 | xyz | gravity in the platform frame (tilt plate angle; sim: the tilted gravity vector) |
| ext_force | N | xyz | push rig load cell |
| bus_voltage, bus_current, bus_power | V, A, W | - | BMS / power board |

Bus model in sim: the bus is a fixed voltage source (no pack sag yet). Power = sum of motor mechanical power
tau * w. Copper loss is added only where the phase resistance is published, and RobStride does not publish it
(SPEC Open Q15). So the logged bus power is a lower bound.
"""

from __future__ import annotations

from ..machine.runlog import ChannelSpec, LogSchema

SCHEMA_NAME = "humanoid-oss-run"
SCHEMA_VERSION = 1


def schema(joint_names: list[str], motor_names: list[str]) -> LogSchema:
    J, M = list(joint_names), list(motor_names)
    xyz = ["x", "y", "z"]
    ch = [
        ChannelSpec("q", "rad", J), ChannelSpec("qd", "rad/s", J),
        ChannelSpec("tau_cmd", "N m", J, doc="controller demand, joint space"),
        ChannelSpec("tau", "N m", J, doc="delivered, joint space"),
        ChannelSpec("motor_tau_cmd", "N m", M), ChannelSpec("motor_tau", "N m", M),
        ChannelSpec("motor_vel", "rad/s", M), ChannelSpec("motor_current", "A", M, required=False),
        ChannelSpec("base_pos", "m", xyz), ChannelSpec("base_quat", "-", ["w", "x", "y", "z"]),
        ChannelSpec("base_linvel", "m/s", xyz), ChannelSpec("base_angvel", "rad/s", xyz),
        ChannelSpec("com", "m", xyz),
        ChannelSpec("foot_force", "N", ["left", "right"]),
        ChannelSpec("foot_pos", "m", ["lx", "ly", "lz", "rx", "ry", "rz"]),
        ChannelSpec("cop", "m", xyz, required=False, doc="centre of pressure of both feet (needs >= 3 load cells per foot)"),
        ChannelSpec("gravity", "m/s^2", xyz),
        ChannelSpec("ext_force", "N", xyz),
        ChannelSpec("bus_voltage", "V"), ChannelSpec("bus_current", "A"), ChannelSpec("bus_power", "W"),
    ]
    return LogSchema(SCHEMA_NAME, SCHEMA_VERSION, ch)
