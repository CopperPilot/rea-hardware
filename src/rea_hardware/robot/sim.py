"""MuJoCo backend: builds the model from a RobotDescription, applies JointCommands through the actuator models,
and records the humanoid-oss run log. Import needs ``mujoco`` (optional extra ``robot``).

Per control tick (1 kHz, the physics step):
  1. state()                         -> RobotState (what a hardware state estimator would give)
  2. controller(state)                -> JointCommand
  3. tau_cmd = MIT law (joint space)  -> motor_tau_cmd (ankle pitch / roll -> motors A / B)
  4. clamp each motor to its torque-speed envelope at the bus voltage -> motor_tau -> MuJoCo ctrl
  5. mj_step; log a sample every ``record_every`` ticks

Platform tilt is applied by rotating the gravity vector. For a rigid plate under rigid feet with Coulomb
friction this is the same as tilting the plate. External pushes are forces at the torso ``push`` site.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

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


@dataclass
class SimConfig:
    timestep: float = 0.001
    bus_v: float = 44.4
    friction: tuple = FLOOR_FRICTION
    floating: bool = True
    record_every: int = 4  # log at 250 Hz
    base_height: float | None = None  # pelvis start height (fixed base: where it is welded)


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
        self.schema = schema(self.jnames, self.mnames)
        self._last = None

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
        self._last = None

    def set_gravity(self, g: np.ndarray):
        self.m.opt.gravity[:] = g

    def set_push(self, force: np.ndarray, site_pos: np.ndarray | None = None):
        """Constant external force (world frame) at the torso push site (moved to ``site_pos`` if given, torso
        frame)."""
        if site_pos is not None:
            self.m.site_pos[self.push_site] = site_pos
        self.ext_force = np.asarray(force, float).copy()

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
                          foot_force=ff, bus_v=self.cfg.bus_v, extra={"cop": cop})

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

    def apply(self, cmd: JointCommand, st: RobotState) -> dict:
        tau_cmd = cmd.torque(st.q, st.qd)
        tm_cmd = self.joint_to_motor(tau_cmd)
        wm = self.motor_velocity(st.qd)
        tm = np.array([a.clamp(t, w, st.bus_v) for a, t, w in zip(self.mspec, tm_cmd, wm, strict=True)])
        self.d.ctrl[self.aid] = tm
        self._last = {"tau_cmd": tau_cmd, "motor_tau_cmd": tm_cmd, "motor_tau": tm, "motor_vel": wm,
                      "tau": self.motor_to_joint(tm)}
        return self._last

    def step(self):
        self._apply_push()
        self.mj.mj_step(self.m, self.d)

    # ------------------------------------------------------------------ logging
    def sample(self, st: RobotState) -> dict:
        a = self._last
        cur = np.array([sp.phase_current(t) if sp.kt_nm_per_arms else np.nan
                        for sp, t in zip(self.mspec, a["motor_tau"], strict=True)])
        p_mech = float(np.sum(a["motor_tau"] * a["motor_vel"]))
        p_bus = p_mech  # copper loss not modelled: RobStride phase resistance unpublished (SPEC Open Q15)
        sol = np.concatenate([self.d.site_xpos[s] for s in self.soles])
        return {"q": st.q, "qd": st.qd, "tau_cmd": a["tau_cmd"], "tau": a["tau"], "motor_tau_cmd": a["motor_tau_cmd"],
                "motor_tau": a["motor_tau"], "motor_vel": a["motor_vel"], "motor_current": cur,
                "base_pos": st.base_pos, "base_quat": st.base_quat, "base_linvel": st.base_linvel,
                "base_angvel": st.base_angvel, "com": self.d.subtree_com[self.pelvis].copy(),
                "foot_force": st.foot_force, "foot_pos": sol, "cop": st.extra["cop"], "gravity": st.gravity,
                "ext_force": self.ext_force,
                "bus_voltage": st.bus_v, "bus_current": p_bus / st.bus_v, "bus_power": p_bus}


def run(robot: MujocoRobot, controller: Controller, duration: float, params: dict | None = None,
        hook: Callable[[float, MujocoRobot], None] | None = None, meta: dict | None = None,
        abort: Callable[[RobotState], bool] | None = None) -> RunLog:
    """Run ``controller`` for ``duration`` s. ``hook(t, robot)`` sets the scenario inputs (tilt, push) before each
    tick. ``abort(state)`` ends the run early (an obvious fall); the metrics are computed from the log either way."""
    rec = LogRecorder(robot.schema, {"source": "sim", "simulator": "mujoco", "controller": controller.name,
                                     "robot": robot.desc.name, "variant": robot.desc.variant,
                                     "bus_v": robot.cfg.bus_v, "timestep": robot.cfg.timestep, **(meta or {})})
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
    return rec.to_log()
