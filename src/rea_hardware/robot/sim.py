"""MuJoCo backend: builds the model from a RobotDescription, applies JointCommands through the actuator models,
and records the humanoid-oss run log. Import needs ``mujoco`` (optional extra ``robot``).

Per control tick (1 kHz, the physics step):
  1. state()                         -> RobotState (what a hardware state estimator would give), with the
                                        commanded velocity in ``extra['cmd_vel']`` and the e-stop flag
  2. controller(state)                -> JointCommand
  3. tau_cmd = MIT law (joint space)  -> motor_tau_cmd (ankle pitch / roll -> motors A / B)
  4. clamp each motor to its torque-speed envelope at the bus voltage, derated by its winding temperature
     -> motor_tau -> MuJoCo ctrl
  5. mj_step; advance the actuator temperatures (machine/actuator.py MotorBank); log a sample every
     ``record_every`` ticks

E-stop (owner decision: damp, then cut): at the trigger the drives switch to damping (kp = 0, tau_ff = 0,
kd = ``estop_kd_scale`` x the stand-controller kd of each joint group) after ``estop_damp_latency_s``; the
controller's command is ignored from then on. After
``estop_cut_delay_s`` the main contactor opens: every motor torque is zero and the bus capacitance discharges
through the drives' standby load (time constant ``bus_bleed_tau_s``).

Bus power = actuator mechanical power + copper loss + drag, through gear and driver efficiency, plus actuator
standby and the electronics load (``electronics_w``). With ``SimConfig.battery`` (rev 2) the bus is a 12S pack:
open-circuit voltage from the state of charge, sag over the pack resistance, and a regen clamp that caps the bus at
``regen_clamp_v`` (the excess goes to the brake resistor and is logged); without it, a fixed voltage source.

Platform tilt is applied by rotating the gravity vector. For a rigid plate under rigid feet with Coulomb
friction this is the same as tilting the plate. External pushes are forces at the torso ``push`` site.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from ..machine.actuator import MotorBank
from ..machine.runlog import LogRecorder, RunLog
from .controller import Controller, JointCommand, RobotState
from .description import RobotDescription
from .log import schema
from .mjcf import FLOOR_FRICTION, build_mjcf

G = 9.81


def _mj():
    try:
        import mujoco
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise ImportError("robot simulation needs MuJoCo: pip install 'rea-hardware[robot]'") from e
    return mujoco


def quat_to_R(q) -> np.ndarray:
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def tilted_gravity(pitch_deg: float = 0.0, roll_deg: float = 0.0) -> np.ndarray:
    """Gravity in the plate frame for a plate tilted toes-up by ``pitch_deg`` (gravity then pulls toward the
    heels, -x) and left-side-up by ``roll_deg`` (pulls toward -y)."""
    p, r = math.radians(pitch_deg), math.radians(roll_deg)
    g = np.array([-math.sin(p) * math.cos(r), -math.sin(r), -math.cos(p) * math.cos(r)])
    return G * g / np.linalg.norm(g)


def add_point_mass(mj, m, d, body: str, kg: float, pos_local=(0.0, 0.0, 0.0)) -> None:
    """Add a point mass to ``body`` of model ``m`` at ``pos_local`` (body frame): COM shift + parallel-axis inertia
    (diagonal approximation in the body's inertial frame)."""
    b = mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, body)
    m0, c0 = float(m.body_mass[b]), m.body_ipos[b].copy()
    p = np.asarray(pos_local, float)
    m1 = m0 + kg
    c1 = (m0 * c0 + kg * p) / m1
    d0, d1 = c0 - c1, p - c1
    add = m0 * (d0 @ d0) - m0 * d0 ** 2 + kg * (d1 @ d1) - kg * d1 ** 2
    m.body_mass[b] = m1
    m.body_ipos[b] = c1
    m.body_inertia[b] += np.abs(add)
    mj.mj_setConst(m, mj.MjData(m))  # scratch data: mj_setConst overwrites the state it is given


# 12S Li-ion open-circuit voltage per cell vs state of charge (typical NMC curve, U; 3.0 V empty, 4.2 V full)
_OCV_SOC = np.array([0.0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])
_OCV_V = np.array([3.00, 3.30, 3.45, 3.55, 3.62, 3.68, 3.74, 3.82, 3.90, 3.98, 4.08, 4.20])


def ocv_cell(soc: float) -> float:
    return float(np.interp(soc, _OCV_SOC, _OCV_V))


def soc_from_ocv(v_cell: float) -> float:
    return float(np.interp(v_cell, _OCV_V, _OCV_SOC))


@dataclass
class SimConfig:
    timestep: float = 0.001
    bus_v: float = 44.4
    friction: tuple = FLOOR_FRICTION
    floating: bool = True
    record_every: int = 4  # log at 250 Hz
    base_height: float | None = None  # pelvis start height (fixed base: where it is welded)
    thermal_model: str = "first_order"  # logged motor_temp; motor_temp_burst always uses the two-node model
    initial_temp_c: float | None = None  # None: ambient
    electronics_w: float | None = None  # None: description value
    estop_damp_latency_s: float = 0.002  # Prop: one 1 kHz cycle + CAN frame to every drive
    estop_cut_delay_s: float = 0.5  # Prop: fixed delay before the contactor opens (owner decision: damp then cut)
    estop_kd_scale: float = 4.0  # Prop: damping kd = 4 x the stand kd (legs 20-24, arms 8, wrist 4 N m s/rad); T0.3
    contactor_open_s: float = 0.015  # P: typical DC contactor drop-out time
    bus_bleed_tau_s: float = 0.3  # U: bus capacitance x standby load (capacitance not in the research)
    bus_safe_v: float = 24.0  # Prop: "bus below a safe level"
    # rev 2 battery model (SPEC §5): 12S Li-ion, 6 Ah proposal. Pack resistance and the OCV curve are typical
    # high-rate Li-ion values, not measured (U); the clamp onset is the SPEC proposal.
    battery: bool = True
    pack_ah: float = 6.0  # Prop: SPEC §5
    pack_r_ohm: float = 0.06  # U: ~12S2P of 25 mOhm-class high-rate cells plus wiring
    initial_soc: float | None = None  # None: from bus_v on the OCV curve
    regen_clamp_v: float = 52.0  # Prop: SPEC §5


class MujocoRobot:
    def __init__(self, desc: RobotDescription, cfg: SimConfig | None = None, mass_scale: float = 1.0):
        mj = _mj()
        self.mj = mj
        self.desc = desc
        self.cfg = cfg or SimConfig()
        self.xml = build_mjcf(desc, floating=self.cfg.floating, timestep=self.cfg.timestep,
                              floor_friction=self.cfg.friction, base_height=self.cfg.base_height)
        self.m = mj.MjModel.from_xml_string(self.xml)
        if mass_scale != 1.0:  # randomised trials: scale every body's mass and inertia
            self.m.body_mass[:] *= mass_scale
            self.m.body_inertia[:] *= mass_scale
        self.d = mj.MjData(self.m)
        self.jnames = desc.joint_names
        self.n = len(self.jnames)
        jid = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_JOINT, n) for n in self.jnames]
        self.qadr = np.array([self.m.jnt_qposadr[i] for i in jid])
        self.dadr = np.array([self.m.jnt_dofadr[i] for i in jid])
        self.motors = desc.motors
        self.mnames = [mo.name for mo in self.motors]
        self.aid = np.array([mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_ACTUATOR, n) for n in self.mnames])
        self.mspec = [desc.actuators[mo.actuator] for mo in self.motors]
        self.peak = np.array([a.peak_torque for a in self.mspec])
        self.w0_per_v = np.array([a.no_load_speed(1.0) for a in self.mspec])
        self.knee = np.array([a.knee_fraction for a in self.mspec])
        self.bank = MotorBank(self.mspec, model=self.cfg.thermal_model)
        self.bank_burst = MotorBank(self.mspec, model="two_node")
        self.estop_kd = self.cfg.estop_kd_scale * np.array([desc.gains[j.group][1] for j in desc.joints], float)
        self.electronics_w = (desc.raw.get("electronics_w", 0.0) if self.cfg.electronics_w is None
                              else self.cfg.electronics_w)
        self.B = desc.ankle_matrix()
        self.Binv = np.linalg.inv(self.B)
        # ankle slots: joint indices of (pitch, roll) == motor indices of (A, B), per side
        self.ankles = [(self.jnames.index(f"{s}_ankle_pitch"), self.jnames.index(f"{s}_ankle_roll"))
                       for s in ("left", "right")]
        self.pelvis = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "pelvis")
        self.torso = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "torso")
        self.feet = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"{s}_foot") for s in ("left", "right")]
        self.soles = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_SITE, f"{s}_sole") for s in ("left", "right")]
        self.push_site = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_SITE, "push")
        self.total_mass = float(self.m.body_subtreemass[0])
        self.ext_force = np.zeros(3)
        self.cmd_vel = np.zeros(3)
        self.payload_kg = 0.0
        self.payload: dict = {}  # body -> (kg, pos): what the task layer tells the controller it carries
        self.schema = schema(self.jnames, self.mnames)
        self._last = None
        self._clear_estop()

    # ------------------------------------------------------------------ pose
    def pose_vector(self, pose: dict | None) -> np.ndarray:
        """Joint vector from a {group or joint name: rad} dict (group values apply to both sides)."""
        q = np.zeros(self.n)
        for k, v in (pose or {}).items():
            for i, j in enumerate(self.desc.joints):
                if j.name == k or j.group == k:
                    q[i] = v
        return q

    def reset(self, q: np.ndarray | None = None, on_floor: bool = True, clearance: float = 0.0005):
        mj = self.mj
        mj.mj_resetData(self.m, self.d)
        if q is not None:
            self.d.qpos[self.qadr] = q
        if self.cfg.floating and on_floor:
            mj.mj_kinematics(self.m, self.d)
            zmin = min(self.d.site_xpos[s][2] for s in self.soles)
            self.d.qpos[2] -= zmin - clearance
        mj.mj_forward(self.m, self.d)
        self.ext_force[:] = 0
        self.cmd_vel[:] = 0
        self._last = None
        self.bank.reset(self.cfg.initial_temp_c)
        self.bank_burst.reset(self.cfg.initial_temp_c)
        self._clear_estop()

    def _clear_estop(self):
        self.estop_t: float | None = None
        self.bus_live = True
        self.v_bus = self.cfg.bus_v
        self.soc = self.cfg.initial_soc if self.cfg.initial_soc is not None else soc_from_ocv(self.cfg.bus_v / 12.0)
        self.clamp_w = 0.0
        self.estop_events: list[tuple[float, str]] = []

    def set_gravity(self, g: np.ndarray):
        self.m.opt.gravity[:] = g

    def set_push(self, force: np.ndarray, site_pos: np.ndarray | None = None):
        """Constant external force (world frame) at the torso push site (moved to ``site_pos`` if given, torso
        frame)."""
        if site_pos is not None:
            self.m.site_pos[self.push_site] = site_pos
        self.ext_force = np.asarray(force, float).copy()

    def set_command(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0):
        """Commanded walking velocity (heading frame: vx forward, vy left, wz yaw rate) for the controller."""
        self.cmd_vel[:] = (vx, vy, wz)

    def add_payload(self, body: str, kg: float, pos_local=(0.0, 0.0, 0.0)):
        """Add a point mass to ``body`` at ``pos_local`` (body frame): COM shift + parallel-axis inertia (diagonal
        approximation in the body's inertial frame). Used for the 2 kg-per-arm carry (owner decision)."""
        add_point_mass(self.mj, self.m, self.d, body, kg, pos_local)
        self.payload_kg += kg
        self.payload[body] = (self.payload.get(body, (0.0, None))[0] + kg, tuple(pos_local))
        self.total_mass = float(self.m.body_subtreemass[0])

    def trigger_estop(self):
        if self.estop_t is None:
            self.estop_t = float(self.d.time)
            self.estop_events.append((self.estop_t, "estop_trigger"))

    @property
    def estop_phase(self) -> str:
        """'run', 'pending' (triggered, drives not yet damping), 'damp' or 'cut'."""
        if self.estop_t is None:
            return "run"
        dt = self.d.time - self.estop_t
        if dt < self.cfg.estop_damp_latency_s:
            return "pending"
        if dt < self.cfg.estop_cut_delay_s + self.cfg.contactor_open_s:
            return "damp"
        return "cut"

    def _apply_push(self):
        self.d.xfrc_applied[:] = 0
        if np.any(self.ext_force):
            p = self.d.site_xpos[self.push_site]
            c = self.d.xipos[self.torso]
            self.d.xfrc_applied[self.torso, :3] = self.ext_force
            self.d.xfrc_applied[self.torso, 3:] = np.cross(p - c, self.ext_force)

    # ------------------------------------------------------------------ state
    def foot_contacts(self) -> tuple[np.ndarray, np.ndarray]:
        """(normal force per foot (2,), centre of pressure of both feet (3,), world). The CoP is what corner load
        cells under each foot would give (owner decision: per-foot contact sensors; CoP needs >= 3 cells)."""
        mj = self.mj
        out = np.zeros(2)
        f6 = np.zeros(6)
        mom = np.zeros(3)
        for k in range(self.d.ncon):
            c = self.d.contact[k]
            b1, b2 = self.m.geom_bodyid[c.geom1], self.m.geom_bodyid[c.geom2]
            for i, fb in enumerate(self.feet):
                if fb in (b1, b2):
                    mj.mj_contactForce(self.m, self.d, k, f6)
                    out[i] += abs(f6[0])
                    mom += abs(f6[0]) * c.pos
        tot = out.sum()
        cop = mom / tot if tot > 1e-6 else np.full(3, np.nan)
        return out, cop

    def foot_forces(self) -> np.ndarray:
        return self.foot_contacts()[0]

    def state(self) -> RobotState:
        d = self.d
        q, qd = d.qpos[self.qadr].copy(), d.qvel[self.dadr].copy()
        if self.cfg.floating:
            quat = d.qpos[3:7].copy()
            R = quat_to_R(quat)
            base = (d.qpos[:3].copy(), quat, d.qvel[:3].copy(), R @ d.qvel[3:6])  # free-joint w is body-local
        else:
            base = (d.xpos[self.pelvis].copy(), np.array([1.0, 0, 0, 0]), np.zeros(3), np.zeros(3))
        ff, cop = self.foot_contacts()
        return RobotState(float(d.time), q, qd, *base, gravity=self.m.opt.gravity.copy(),
                          foot_force=ff, bus_v=self.v_bus,
                          extra={"cop": cop, "cmd_vel": self.cmd_vel.copy(), "estop": self.estop_t is not None,
                                 "motor_temp": self.bank.temp.copy(), "payload": dict(self.payload)})

    # ------------------------------------------------------------------ actuation
    def joint_to_motor(self, tau_joint: np.ndarray) -> np.ndarray:
        """Joint-space torques -> 26 motor torques (ankle pitch / roll slots become motors A / B)."""
        tm = np.array(tau_joint, float)
        for ip, ir in self.ankles:
            tm[[ip, ir]] = self.Binv @ tau_joint[[ip, ir]]
        return tm

    def motor_to_joint(self, tau_motor: np.ndarray) -> np.ndarray:
        tj = np.array(tau_motor, float)
        for ip, ir in self.ankles:
            tj[[ip, ir]] = self.B @ tau_motor[[ip, ir]]
        return tj

    def motor_velocity(self, qd: np.ndarray) -> np.ndarray:
        wm = np.array(qd, float)
        for ip, ir in self.ankles:
            wm[[ip, ir]] = self.B.T @ qd[[ip, ir]]
        return wm

    def motor_limits(self, tm_cmd: np.ndarray, wm: np.ndarray, bus_v: float) -> np.ndarray:
        """Per-motor |tau| limit: torque-speed envelope (machine/actuator.py) x temperature derating."""
        w0 = self.w0_per_v * bus_v
        wk = self.knee * w0
        aw = np.abs(wm)
        lim = np.where(aw <= wk, self.peak, self.peak * (w0 - aw) / np.maximum(w0 - wk, 1e-9))
        lim = np.clip(lim, 0.0, self.peak)
        lim = np.where(tm_cmd * wm < 0, self.peak, lim)
        return lim * self.bank.derate()

    def apply(self, cmd: JointCommand, st: RobotState) -> dict:
        phase = self.estop_phase
        if phase in ("damp", "cut"):
            tau_cmd = -self.estop_kd * st.qd if phase == "damp" else np.zeros(self.n)
        else:
            tau_cmd = cmd.torque(st.q, st.qd)
        tm_cmd = self.joint_to_motor(tau_cmd)
        wm = self.motor_velocity(st.qd)
        lim = self.motor_limits(tm_cmd, wm, st.bus_v)
        tm = np.clip(tm_cmd, -lim, lim) if self.bus_live else np.zeros(self.n)
        self.d.ctrl[self.aid] = tm
        self._last = {"tau_cmd": tau_cmd, "motor_tau_cmd": tm_cmd, "motor_tau": tm, "motor_vel": wm,
                      "tau": self.motor_to_joint(tm)}
        return self._last

    def step(self):
        self._apply_push()
        self.mj.mj_step(self.m, self.d)
        dt = self.m.opt.timestep
        if self._last is not None:
            self.bank.step(self._last["motor_tau"], self._last["motor_vel"], dt)
            self.bank_burst.step(self._last["motor_tau"], self._last["motor_vel"], dt)
            if self.cfg.battery and self.bus_live:
                self._battery_step(dt)
        if self.estop_t is not None:
            t = self.d.time - self.estop_t
            names = [e[1] for e in self.estop_events]
            if t >= self.cfg.estop_damp_latency_s and "damping_active" not in names:
                self.estop_events.append((self.estop_t + self.cfg.estop_damp_latency_s, "damping_active"))
            if t >= self.cfg.estop_cut_delay_s and "contactor_command" not in names:
                self.estop_events.append((self.estop_t + self.cfg.estop_cut_delay_s, "contactor_command"))
            t_open = self.cfg.estop_cut_delay_s + self.cfg.contactor_open_s
            if t >= t_open:
                if self.bus_live:
                    self.bus_live = False
                    self.estop_events.append((self.estop_t + t_open, "contactor_open"))
                self.v_bus = self.cfg.bus_v * math.exp(-(t - t_open) / self.cfg.bus_bleed_tau_s)
                if self.v_bus <= self.cfg.bus_safe_v and "bus_safe" not in names:
                    self.estop_events.append((float(self.d.time), "bus_safe"))

    def _battery_step(self, dt: float):
        """Pack sag and regen clamp (rev 2). Bus power from the last command at the present bus voltage; the pack
        current follows from P = V I with V = OCV - I R; regen above the clamp is burnt in the brake resistor."""
        a = self._last
        p = float(self.bank.power(a["motor_tau"], a["motor_vel"], self.v_bus)["bus_power"]) + self.electronics_w
        ocv = 12.0 * ocv_cell(self.soc)
        r = self.cfg.pack_r_ohm
        disc = ocv * ocv - 4.0 * r * p
        i = (ocv - math.sqrt(disc)) / (2.0 * r) if disc > 0 else ocv / (2.0 * r)  # brown-out: max-power point
        v = ocv - i * r
        self.clamp_w = 0.0
        if v > self.cfg.regen_clamp_v:  # regen: the clamp holds the bus and takes what the pack can't
            v = self.cfg.regen_clamp_v
            i_pack = (ocv - v) / r
            self.clamp_w = max(0.0, -p - v * (-i_pack))
            i = i_pack
        self.v_bus = v
        self.soc = min(1.0, max(0.0, self.soc - i * dt / (3600.0 * self.cfg.pack_ah)))

    # ------------------------------------------------------------------ logging
    def sample(self, st: RobotState) -> dict:
        a = self._last
        if self.bus_live:
            pw = self.bank.power(a["motor_tau"], a["motor_vel"], st.bus_v)
            p_bus = pw["bus_power"] + self.electronics_w
            cur = pw["current"]
        else:
            p_bus, cur = 0.0, np.zeros(self.n)
            pw = {"p_cu": np.zeros(self.n)}
        sol = np.concatenate([self.d.site_xpos[s] for s in self.soles])
        return {"q": st.q, "qd": st.qd, "tau_cmd": a["tau_cmd"], "tau": a["tau"], "motor_tau_cmd": a["motor_tau_cmd"],
                "motor_tau": a["motor_tau"], "motor_vel": a["motor_vel"], "motor_current": cur,
                "motor_temp": self.bank.temp.copy(), "motor_temp_burst": self.bank_burst.temp.copy(),
                "motor_loss": pw["p_cu"],
                "base_pos": st.base_pos, "base_quat": st.base_quat, "base_linvel": st.base_linvel,
                "base_angvel": st.base_angvel, "com": self.d.subtree_com[self.pelvis].copy(),
                "foot_force": st.foot_force, "foot_pos": sol, "cop": st.extra["cop"], "gravity": st.gravity,
                "ext_force": self.ext_force, "cmd_vel": self.cmd_vel.copy(),
                "bus_voltage": self.v_bus, "bus_current": p_bus / max(self.v_bus, 1e-6) if self.bus_live else 0.0,
                "bus_power": p_bus, "pack_soc": self.soc, "clamp_power": self.clamp_w}


def run(robot: MujocoRobot, controller: Controller, duration: float, params: dict | None = None,
        hook: Callable[[float, MujocoRobot], None] | None = None, meta: dict | None = None,
        abort: Callable[[RobotState], bool] | None = None) -> RunLog:
    """Run ``controller`` for ``duration`` s. ``hook(t, robot)`` sets the scenario inputs (tilt, push, command,
    e-stop) before each tick. ``abort(state)`` ends the run early (an obvious fall); the metrics are computed from
    the log either way."""
    rec = LogRecorder(robot.schema, {"source": "sim", "simulator": "mujoco", "controller": controller.name,
                                     "robot": robot.desc.name, "variant": robot.desc.variant,
                                     "bus_v": robot.cfg.bus_v, "timestep": robot.cfg.timestep,
                                     "thermal_model": robot.cfg.thermal_model, "payload_kg": robot.payload_kg,
                                     "electronics_w": robot.electronics_w, **(meta or {})})
    st = robot.state()
    controller.reset(st, params or {})
    n = int(round(duration / robot.cfg.timestep))
    for k in range(n + 1):
        if hook is not None:
            hook(robot.d.time, robot)
        st = robot.state()
        cmd = controller(st)
        robot.apply(cmd, st)
        if k % robot.cfg.record_every == 0:
            rec.add(st.t, robot.sample(st))
        if abort is not None and abort(st):
            rec.add(st.t, robot.sample(st))
            rec.event(st.t, "abort")
            break
        robot.step()
    for t, kind in robot.estop_events:
        rec.event(t, kind)
    return rec.to_log()
