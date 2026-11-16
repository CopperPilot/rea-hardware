"""humanoid-oss run-log schema (machine/runlog.py format). Sim and hardware runs write the same channels.

| channel | unit | columns | hardware source |
|---|---|---|---|
| q, qd | rad, rad/s | 26 joints | actuator encoders (ankle pitch / roll from A / B through the linkage) |
| tau_cmd | N m | 26 joints | controller output: the demand (before actuator limits) |
| tau | N m | 26 joints | delivered joint torque (sim: after the envelope clamp; hw: from motor current) |
| motor_tau_cmd, motor_tau | N m | 26 motors | per-motor demand / delivered (ankle A / B instead of pitch / roll) |
| motor_vel | rad/s | 26 motors | encoders |
| motor_current | A rms | 26 motors | phase current from torque (Kt with saturation above rated current, machine/actuator.py); hw: driver telemetry |
| motor_temp | degC | 26 motors | first-order winding temperature model (owner decision); hw: actuator thermistor |
| motor_temp_burst | degC | 26 motors | two-node winding model fitted to the vendor overload table (burst check); sim only |
| motor_loss | W | 26 motors | copper loss 3 R(T) I^2 |
| cmd_vel | m/s, rad/s | vx vy wz | commanded walking velocity (joystick / task layer) |
| base_pos, base_quat, base_linvel, base_angvel | m, -, m/s, rad/s | xyz / wxyz | state estimator (IMU + kinematics) |
| com | m | xyz | model COM at the measured joint angles |
| foot_force | N | left, right | per-foot contact sensors (owner decision: FSR / load cells) |
| foot_pos | m | lx ly lz rx ry rz | kinematics; motion capture for slip |
| cop | m | xyz | centre of pressure of both feet (optional: needs >= 3 load cells per foot) |
| gravity | m/s^2 | xyz | gravity in the platform frame (tilt plate angle; sim: the tilted gravity vector) |
| ext_force | N | xyz | push rig load cell |
| bus_voltage, bus_current, bus_power | V, A, W | - | BMS / power board |
| pack_soc, clamp_power | -, W | - | BMS state of charge; regen clamp dissipation (power board) |

Bus model in sim: with SimConfig.battery (rev 2, default) a 12S pack with sag and a regen clamp; otherwise a fixed voltage source. Power = actuator mechanical power through the
gear and driver efficiencies + copper loss (RobStride line resistance, C) + drag + standby + the electronics load
(machine/actuator.py MotorBank; estimated parameters and bands in humanoid_oss.yaml electro_thermal).
"""

from __future__ import annotations

from ..machine.runlog import ChannelSpec, LogSchema

SCHEMA_NAME = "humanoid-oss-run"
SCHEMA_VERSION = 2  # 2: motor_temp, motor_temp_burst, motor_loss, cmd_vel; electro-thermal bus power


def schema(joint_names: list[str], motor_names: list[str]) -> LogSchema:
    J, M = list(joint_names), list(motor_names)
    xyz = ["x", "y", "z"]
    ch = [
        ChannelSpec("q", "rad", J), ChannelSpec("qd", "rad/s", J),
        ChannelSpec("tau_cmd", "N m", J, doc="controller demand, joint space"),
        ChannelSpec("tau", "N m", J, doc="delivered, joint space"),
        ChannelSpec("motor_tau_cmd", "N m", M), ChannelSpec("motor_tau", "N m", M),
        ChannelSpec("motor_vel", "rad/s", M), ChannelSpec("motor_current", "A rms", M, required=False),
        ChannelSpec("motor_temp", "degC", M, required=False, doc="first-order winding temperature (sim) / thermistor (hw)"),
        ChannelSpec("motor_temp_burst", "degC", M, required=False, doc="two-node winding model (sim only)"),
        ChannelSpec("motor_loss", "W", M, required=False, doc="copper loss"),
        ChannelSpec("cmd_vel", "m/s, rad/s", ["vx", "vy", "wz"], required=False, doc="commanded velocity"),
        ChannelSpec("base_pos", "m", xyz), ChannelSpec("base_quat", "-", ["w", "x", "y", "z"]),
        ChannelSpec("base_linvel", "m/s", xyz), ChannelSpec("base_angvel", "rad/s", xyz),
        ChannelSpec("com", "m", xyz),
        ChannelSpec("foot_force", "N", ["left", "right"]),
        ChannelSpec("foot_pos", "m", ["lx", "ly", "lz", "rx", "ry", "rz"]),
        ChannelSpec("cop", "m", xyz, required=False, doc="centre of pressure of both feet (needs >= 3 load cells per foot)"),
        ChannelSpec("gravity", "m/s^2", xyz),
        ChannelSpec("ext_force", "N", xyz),
        ChannelSpec("bus_voltage", "V"), ChannelSpec("bus_current", "A"), ChannelSpec("bus_power", "W"),
        ChannelSpec("pack_soc", "-"), ChannelSpec("clamp_power", "W"),
    ]
    return LogSchema(SCHEMA_NAME, SCHEMA_VERSION, ch)
