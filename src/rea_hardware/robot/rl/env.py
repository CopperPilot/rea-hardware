"""Velocity-command locomotion environment for humanoid-oss in MJX (JAX), for PPO training (robot/rl/train.py).
Needs the optional ``robot-rl`` extra (jax, mujoco-mjx, brax).

* Model: the reduced training MJCF (robot/mjcf.py ``training=True``): only the feet collide; the ankle pitch and
  roll joints carry joint motors and the env maps them through the linkage to motors A / B and back.
* Actuation every physics step (4 ms): MIT-mode PD to the policy's targets, then each of the 26 motors is clamped
  to its torque-speed envelope at the episode's bus voltage (common.envelope_limit, same numbers as
  machine/actuator.py), then scaled by the episode's motor-strength factor.
* Domain randomisation (owner decision: mass, friction, latency, motor strength), per environment:
  floor friction 0.4-1.0; every body's mass and inertia x0.9-1.1 plus a torso payload of -1..+2 kg; motor strength
  x0.85-1.10; actuation latency 0-20 ms (0-5 physics steps holding the previous target); bus voltage 36-50.4 V
  (empty to full: the envelope shrinks with it); observation noise; random pushes (velocity kicks up to 0.4 m/s
  every 5-10 s).
* Commands vx -0.5..2.6 m/s, vy +-0.4 m/s, wz +-1.2 rad/s (15 % zero), resampled every 4-8 s.
* Reward (per 20 ms step): alive bonus, velocity tracking, yaw-rate tracking, gait-clock foot-height tracking, upright, small
  costs on vertical / roll-pitch rates, torque, mechanical power, action rate, foot slip, hip roll / yaw posture,
  envelope saturation; -100 x dt on a fall. Weights in ``REWARD``.
"""

from __future__ import annotations

import math

import jax
import jax.numpy as jnp
import mujoco
import numpy as np
from brax.envs.base import Env, State
from mujoco import mjx

from ..description import RobotDescription
from ..mjcf import build_mjcf
from . import common as C

REWARD = {"track_lin": 2.0, "track_ang": 1.0, "feet_phase": 1.0, "upright": 0.5, "alive": 0.5, "lin_vel_z": -0.5,
          "ang_vel_xy": -0.02, "torque": -1e-5, "power": -5e-5, "action_rate": -0.01, "slip": -0.2,
          "pose": -0.5, "saturation": -0.2, "stand_still": -0.5, "termination": -100.0}

DEFAULTS = {"sim_dt": 0.004, "n_substeps": 5, "episode_s": 20.0, "vx": (-0.5, 2.6), "vy": (-0.4, 0.4),
            "wz": (-1.2, 1.2), "zero_cmd_p": 0.15, "cmd_s": (4.0, 8.0), "push_s": (5.0, 10.0), "push_mps": 0.4,
            "friction": (0.4, 1.0), "mass_scale": (0.9, 1.1), "payload_kg": (-1.0, 2.0), "strength": (0.85, 1.10),
            "latency_steps": (0, 5), "bus_v": (36.0, 50.4), "swing_height_m": 0.08, "obs_noise": 1.0}


def _quat_rot_T(q, v):
    """R(q)^T v for a w x y z quaternion (world -> body)."""
    w, x, y, z = q[0], q[1], q[2], q[3]
    R = jnp.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                   [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                   [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    return R.T @ v


class HumanoidJoystick(Env):
    def __init__(self, desc: RobotDescription, config: dict | None = None):
        self.cfg = {**DEFAULTS, **(config or {})}
        self.desc = desc
        xml = build_mjcf(desc, training=True, timestep=self.cfg["sim_dt"])
        self.mj_model = mujoco.MjModel.from_xml_string(xml)
        self.sys = mjx.put_model(self.mj_model)
        m = self.mj_model
        jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n) for n in desc.joint_names]
        self.qadr = jnp.array([m.jnt_qposadr[i] for i in jid])
        self.dadr = jnp.array([m.jnt_dofadr[i] for i in jid])
        self.leg = jnp.array(C.leg_index(desc))
        self.q0 = jnp.array(C.default_pose(desc))
        kp, kd = C.gains(desc)
        self.kp, self.kd = jnp.array(kp), jnp.array(kd)
        mt = C.motor_table(desc)
        self.peak, self.w0v, self.knee = (jnp.array(mt[k]) for k in ("peak", "w0_per_v", "knee"))
        self.B = jnp.array(desc.ankle_matrix())
        self.Binv = jnp.linalg.inv(self.B)
        self.ankles = C.ankle_slots(desc)
        self.lo = jnp.array([j.range[0] for j in desc.joints])
        self.hi = jnp.array([j.range[1] for j in desc.joints])
        self.torso = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "torso")
        self.corner_sites = jnp.array([[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, f"{s}_sole_{c}")
                                        for c in ("fl", "fr", "bl", "br")] for s in ("left", "right")])
        self.sole_sites = jnp.array([mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, f"{s}_sole")
                                     for s in ("left", "right")])
        # hip roll / yaw posture weights
        self.pose_w = jnp.array([1.0 if j.group in ("hip_roll", "hip_yaw") else 0.0 for j in desc.joints])
        # standing start: default pose, feet on the floor
        d = mujoco.MjData(m)
        d.qpos[np.asarray(self.qadr)] = np.asarray(self.q0)
        mujoco.mj_kinematics(m, d)
        zmin = min(d.site_xpos[int(s)][2] for s in np.asarray(self.corner_sites).ravel())
        d.qpos[2] -= zmin - 0.001
        self.qpos0 = jnp.array(d.qpos.copy())
        self.n_sub = int(self.cfg["n_substeps"])
        self.dt = self.cfg["sim_dt"] * self.n_sub

    # ------------------------------------------------------------------ brax Env API
    @property
    def observation_size(self) -> int:
        return C.OBS_SIZE

    @property
    def action_size(self) -> int:
        return C.ACT_SIZE

    @property
    def backend(self) -> str:
        return "mjx"

    # ------------------------------------------------------------------ actuation
    def _motor_map(self, tau_j):
        tm = tau_j
        for ip, ir in self.ankles:
            tm = tm.at[jnp.array([ip, ir])].set(self.Binv @ tau_j[jnp.array([ip, ir])])
        return tm

    def _joint_map(self, tm):
        tj = tm
        for ip, ir in self.ankles:
            tj = tj.at[jnp.array([ip, ir])].set(self.B @ tm[jnp.array([ip, ir])])
        return tj

    def _motor_vel(self, qd):
        wm = qd
        for ip, ir in self.ankles:
            wm = wm.at[jnp.array([ip, ir])].set(self.B.T @ qd[jnp.array([ip, ir])])
        return wm

    def actuate(self, q, qd, q_des, bus_v, strength):
        tau_j = self.kp * (q_des - q) - self.kd * qd
        tm = self._motor_map(tau_j)
        wm = self._motor_vel(qd)
        lim = C.envelope_limit(jnp, tm, wm, self.peak, self.w0v * bus_v, self.knee)
        tmc = jnp.clip(tm, -lim, lim)
        tau = self._joint_map(tmc) * strength
        sat = jnp.sum(jnp.maximum(jnp.abs(tm) - lim, 0.0) / self.peak)
        return tau, tmc, wm, sat

    # ------------------------------------------------------------------ helpers
    def _sample_cmd(self, rng):
        k1, k2, k3, k4 = jax.random.split(rng, 4)
        c = self.cfg
        cmd = jnp.array([jax.random.uniform(k1, minval=c["vx"][0], maxval=c["vx"][1]),
                         jax.random.uniform(k2, minval=c["vy"][0], maxval=c["vy"][1]),
                         jax.random.uniform(k3, minval=c["wz"][0], maxval=c["wz"][1])])
        return jnp.where(jax.random.uniform(k4) < c["zero_cmd_p"], jnp.zeros(3), cmd)

    def _feet(self, data):
        corners = data.site_xpos[self.corner_sites]  # (2, 4, 3)
        h = jnp.min(corners[..., 2], axis=1)
        return h, data.site_xpos[self.sole_sites]

    def _obs(self, data, info, rng):
        q = data.qpos[self.qadr]
        qd = data.qvel[self.dadr]
        quat = data.qpos[3:7]
        gyro = data.qvel[3:6]
        grav = _quat_rot_T(quat, jnp.array([0.0, 0.0, -1.0]))
        vel = _quat_rot_T(quat, data.qvel[0:3])
        h, _ = self._feet(data)
        contact = (h < 0.01).astype(jnp.float32)
        o = C.observation(jnp, gyro, grav, vel, info["cmd"], q[self.leg] - self.q0[self.leg], qd[self.leg],
                          info["last_act"], info["phase"], contact)
        s = self.cfg["obs_noise"]
        noise = jnp.concatenate([jnp.full(3, 0.05), jnp.full(3, 0.03), jnp.full(3, 0.05), jnp.zeros(3),
                                 jnp.full(12, 0.01), jnp.full(12, 0.05), jnp.zeros(12 + 2 + 2)])
        return o + s * noise * jax.random.uniform(rng, o.shape, minval=-1.0, maxval=1.0)

    # ------------------------------------------------------------------ reset / step
    def reset(self, rng: jax.Array) -> State:
        c = self.cfg
        rng, k1, k2, k3, k4, k5, k6, k7, k8, k9 = jax.random.split(rng, 10)
        qpos = self.qpos0
        yaw = jax.random.uniform(k1, minval=-math.pi, maxval=math.pi)
        qpos = qpos.at[3:7].set(jnp.array([jnp.cos(yaw / 2), 0.0, 0.0, jnp.sin(yaw / 2)]))
        qj = self.q0 + jax.random.uniform(k2, (len(self.desc.joints),), minval=-0.03, maxval=0.03)
        qpos = qpos.at[self.qadr].set(qj)
        data = mjx.make_data(self.sys).replace(qpos=qpos, qvel=jnp.zeros(self.sys.nv))
        data = mjx.forward(self.sys, data)
        info = {
            "rng": rng, "cmd": self._sample_cmd(k3), "last_act": jnp.zeros(C.ACT_SIZE),
            "q_des_prev": self.q0, "phase": jax.random.uniform(k4, minval=0.0, maxval=2 * math.pi),
            "cmd_timer": jax.random.uniform(k5, minval=c["cmd_s"][0], maxval=c["cmd_s"][1]),
            "push_timer": jax.random.uniform(k6, minval=c["push_s"][0], maxval=c["push_s"][1]),
            "latency": jax.random.randint(k7, (), c["latency_steps"][0], c["latency_steps"][1] + 1),
            "bus_v": jax.random.uniform(k8, minval=c["bus_v"][0], maxval=c["bus_v"][1]),
            "strength": jax.random.uniform(k9, minval=c["strength"][0], maxval=c["strength"][1]),
            "feet_prev": self._feet(data)[1],
        }
        obs = self._obs(data, info, k5)
        metrics = {f"r_{k}": jnp.zeros(()) for k in REWARD}
        return State(data, obs, jnp.zeros(()), jnp.zeros(()), metrics, info)

    def step(self, state: State, action: jax.Array) -> State:
        c = self.cfg
        info = dict(state.info)
        rng, k_cmd, k_push, k_obs, k_t1, k_t2 = jax.random.split(info["rng"], 6)
        a = jnp.clip(action, -1.0, 1.0)
        q_des = jnp.clip(self.q0.at[self.leg].add(C.ACTION_SCALE * a), self.lo, self.hi)
        q_prev = info["q_des_prev"]

        def sub(i, carry):
            data, tq, pw, sat = carry
            target = jnp.where(i < info["latency"], q_prev, q_des)
            q, qd = data.qpos[self.qadr], data.qvel[self.dadr]
            tau, tm, wm, s = self.actuate(q, qd, target, info["bus_v"], info["strength"])
            data = data.replace(ctrl=tau)
            data = mjx.step(self.sys, data)
            return data, tq + jnp.sum(jnp.square(tau)), pw + jnp.sum(jnp.abs(tm * wm)), sat + s

        data, tq, pw, sat = jax.lax.fori_loop(0, self.n_sub, sub, (state.pipeline_state, 0.0, 0.0, 0.0))
        tq, pw, sat = tq / self.n_sub, pw / self.n_sub, sat / self.n_sub

        # pushes: velocity kick of the base
        info["push_timer"] = info["push_timer"] - self.dt
        kick = jax.random.uniform(k_push, (2,), minval=-1.0, maxval=1.0)
        kick = c["push_mps"] * kick / jnp.maximum(jnp.linalg.norm(kick), 1e-6) * jax.random.uniform(k_t1)
        do_push = info["push_timer"] <= 0
        data = data.replace(qvel=data.qvel.at[0:2].add(jnp.where(do_push, kick, 0.0)))
        info["push_timer"] = jnp.where(do_push, jax.random.uniform(k_t2, minval=c["push_s"][0],
                                                                   maxval=c["push_s"][1]), info["push_timer"])
        # gait clock
        f = C.gait_frequency(jnp, info["cmd"])
        info["phase"] = jnp.mod(info["phase"] + 2 * math.pi * f * self.dt, 2 * math.pi)

        # ---------------------------------------------------------------- reward
        quat = data.qpos[3:7]
        grav = _quat_rot_T(quat, jnp.array([0.0, 0.0, -1.0]))
        vel = _quat_rot_T(quat, data.qvel[0:3])
        gyro = data.qvel[3:6]
        cmd = info["cmd"]
        q = data.qpos[self.qadr]
        h, sole = self._feet(data)
        foot_v = (sole - info["feet_prev"]) / self.dt
        contact = h < 0.01
        # gait clock: left foot swings in the first half of the cycle, right in the second; target height a sine bump
        ph = info["phase"]
        sw_l = jnp.where(ph < math.pi, jnp.sin(ph), 0.0)
        sw_r = jnp.where(ph >= math.pi, -jnp.sin(ph), 0.0)
        moving = (jnp.linalg.norm(cmd) > 0.05).astype(jnp.float32)
        h_tgt = c["swing_height_m"] * jnp.array([sw_l, sw_r]) * moving
        r = {
            "alive": jnp.ones(()),
            "track_lin": jnp.exp(-jnp.sum(jnp.square(cmd[:2] - vel[:2])) / 0.25),
            "track_ang": jnp.exp(-jnp.square(cmd[2] - gyro[2]) / 0.25),
            "feet_phase": jnp.exp(-jnp.sum(jnp.square(h - h_tgt)) / 0.002),
            "upright": jnp.exp(-jnp.sum(jnp.square(grav[:2])) / 0.02),
            "lin_vel_z": jnp.square(vel[2]),
            "ang_vel_xy": jnp.sum(jnp.square(gyro[:2])),
            "torque": tq,
            "power": pw,
            "action_rate": jnp.sum(jnp.square(a - info["last_act"])),
            "slip": jnp.sum(contact * jnp.sum(jnp.square(foot_v[:, :2]), axis=1)),
            "pose": jnp.sum(self.pose_w * jnp.square(q - self.q0)),
            "saturation": sat,
            "stand_still": (1.0 - moving) * jnp.sum(jnp.abs(q - self.q0)[self.leg]),
        }
        fall = (grav[2] > -0.6) | (data.qpos[2] < 0.45)
        r["termination"] = fall.astype(jnp.float32)
        reward = sum(REWARD[k] * v for k, v in r.items()) * self.dt
        reward = jnp.where(jnp.isfinite(reward), reward, 0.0)
        done = (fall | ~jnp.all(jnp.isfinite(data.qpos))).astype(jnp.float32)

        # ---------------------------------------------------------------- commands
        info["cmd_timer"] = info["cmd_timer"] - self.dt
        new_cmd = info["cmd_timer"] <= 0
        info["cmd"] = jnp.where(new_cmd, self._sample_cmd(k_cmd), info["cmd"])
        info["cmd_timer"] = jnp.where(new_cmd, jax.random.uniform(k_t1, minval=c["cmd_s"][0],
                                                                  maxval=c["cmd_s"][1]), info["cmd_timer"])
        info["last_act"] = a
        info["q_des_prev"] = q_des
        info["feet_prev"] = sole
        info["rng"] = rng
        obs = self._obs(data, info, k_obs)
        metrics = dict(state.metrics)
        metrics.update({f"r_{k}": v for k, v in r.items()})
        return state.replace(pipeline_state=data, obs=obs, reward=reward, done=done, metrics=metrics, info=info)


def randomize(sys: mjx.Model, rng: jax.Array, env: HumanoidJoystick):
    """Per-environment model randomisation for brax's DomainRandomizationVmapWrapper: friction, masses, payload."""
    c = env.cfg

    @jax.vmap
    def one(key):
        k1, k2, k3 = jax.random.split(key, 3)
        mu = jax.random.uniform(k1, minval=c["friction"][0], maxval=c["friction"][1])
        friction = sys.geom_friction.at[:, 0].set(mu)
        scale = jax.random.uniform(k2, (sys.nbody,), minval=c["mass_scale"][0], maxval=c["mass_scale"][1])
        scale = scale.at[0].set(1.0)
        mass = sys.body_mass * scale
        payload = jax.random.uniform(k3, minval=c["payload_kg"][0], maxval=c["payload_kg"][1])
        mass = mass.at[env.torso].add(payload)
        inertia = sys.body_inertia * (mass / jnp.maximum(sys.body_mass, 1e-9))[:, None]
        return friction, mass, inertia

    friction, mass, inertia = one(rng)
    in_axes = jax.tree_util.tree_map(lambda x: None, sys)
    in_axes = in_axes.tree_replace({"geom_friction": 0, "body_mass": 0, "body_inertia": 0})
    sys_v = sys.tree_replace({"geom_friction": friction, "body_mass": mass, "body_inertia": inertia})
    return sys_v, in_axes
