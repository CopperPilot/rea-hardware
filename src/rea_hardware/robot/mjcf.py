"""RobotDescription -> MJCF (MuJoCo XML) text. Pure string generation: no mujoco import needed.

Model choices (all documented in docs/robot.md):

* Bodies follow the link tree; every frame stays aligned with the world at zero pose and joint axes carry the
  frame rolls (hip pitch 25 deg, shoulder pitch 15 deg). Inertials are written explicitly from the mass items
  (``inertiafromgeom="false"``); geoms are collision / visual primitives only.
* Contacts: every robot geom collides with the floor, none with each other (contype 2 / conaffinity 1 against a
  floor with contype 1 / conaffinity 1 + 2). Self-collision needs CAD geometry, which does not exist yet.
* 24 direct motors (``<motor joint=...>``, gear 1, joint-space torque) and, per ankle, two motors on fixed tendons
  over (ankle_pitch, ankle_roll) with coefficients (d_p / r, +-d_r / r): the equivalent linear map of the RSU
  linkage (SPEC 3.1). Motor ctrlrange = vendor peak torque; the speed-dependent envelope is applied by the
  simulator each step (robot/sim.py).
* Joint armature = reflected rotor inertia, a placeholder (U); the ankle joints get the two RS06 rotors through
  the linkage ratio.
* Sites: ``imu`` on the pelvis (SPEC 8 location), ``{side}_sole`` at the sole centre of each foot,
  ``{side}_sole_{fl,fr,bl,br}`` at the four sole corners (where corner load cells sit; the whole-body QP puts its
  contact forces there), ``push`` on the torso (external push point, moved per scenario).
* ``training=True`` writes the reduced model the RL trainer runs in MJX: only the feet collide (pyramidal cones,
  cheaper on the GPU), and the ankle pitch / roll joints get direct joint motors. The trainer maps joint torque to
  the two ankle motors and back through the same linear linkage map and clamps the motors itself
  (robot/rl/env.py), so the actuator limits are the same as in the full model.
"""

from __future__ import annotations

from xml.sax.saxutils import quoteattr

import numpy as np

from .description import RobotDescription

FLOOR_FRICTION = (0.8, 0.02, 0.001)  # Prop: rubber sole on a dry plate (sliding, torsional, rolling)
COLOURS = {"structure": "0.70 0.72 0.75 1", "foot": "0.25 0.25 0.28 1", "head": "0.9 0.9 0.92 1",
           "torso": "0.85 0.86 0.88 1"}


def _f(x, n=6) -> str:
    return " ".join(f"{float(v):.{n}g}" for v in np.atleast_1d(x))


def _geom(name: str, s: dict, rgba: str, collide: bool = True) -> str:
    common = (f'name={quoteattr(name)} rgba="{rgba}" contype="{2 if collide else 0}" '
              f'conaffinity="{1 if collide else 0}"')
    if s["type"] == "box":
        return f'<geom {common} type="box" pos="{_f(s["center"])}" size="{_f(np.asarray(s["size"]) / 2)}"/>'
    if s["type"] == "capsule":
        a, b = np.asarray(s["from"]), np.asarray(s["to"])
        if np.linalg.norm(b - a) < 1e-9:
            return f'<geom {common} type="sphere" pos="{_f(a)}" size="{_f(s["radius"])}"/>'
        return f'<geom {common} type="capsule" fromto="{_f(np.r_[a, b])}" size="{_f(s["radius"])}"/>'
    if s["type"] == "sphere":
        return f'<geom {common} type="sphere" pos="{_f(s["center"])}" size="{_f(s["radius"])}"/>'
    raise ValueError(s["type"])


def _armature(desc: RobotDescription, joint) -> float:
    if joint.actuator != "linkage":
        return float(getattr(desc.actuators[joint.actuator], "armature", 0.0))
    # two RS06 rotors reflected through the linkage: sum over motors of armature * coef^2
    a = float(getattr(desc.actuators["RS06"], "armature", 0.0))
    B = desc.ankle_matrix()
    row = 0 if joint.group == "ankle_pitch" else 1
    return a * float(B[row, 0] ** 2 + B[row, 1] ** 2)


def sole_corners(desc: RobotDescription) -> dict[str, list[float]]:
    """Sole corner points in the foot frame (m): front / back x left / right of the foot box's bottom face."""
    p = desc.params
    cx, L, W, z = p["foot_center_x_m"], p["foot_length_m"], p["foot_width_m"], -p["ankle_to_sole_m"]
    return {"fl": [cx + L / 2, W / 2, z], "fr": [cx + L / 2, -W / 2, z],
            "bl": [cx - L / 2, W / 2, z], "br": [cx - L / 2, -W / 2, z]}


def build_mjcf(desc: RobotDescription, floating: bool = True, timestep: float = 0.001,
               floor_friction=FLOOR_FRICTION, base_height: float | None = None, training: bool = False) -> str:
    """MJCF text. ``floating``: free-floating pelvis (else the pelvis is fixed in the world at its zero-pose
    height, for joint sweeps). ``base_height`` overrides the pelvis start height. ``training``: the reduced MJX
    model for RL training (see the module docstring)."""
    p = desc.params
    children: dict[str, list] = {}
    for j in desc.joints:
        children.setdefault(j.parent, []).append(j)
    z0 = p["pelvis_height_m"] if base_height is None else base_height

    def body(link_name: str, pos, joint, indent: int) -> list[str]:
        pad = " " * indent
        lk = desc.link(link_name)
        m, c, J = desc.link_inertial(link_name)
        out = [f'{pad}<body name="{link_name}" pos="{_f(pos)}">']
        if joint is None:
            if floating:
                out.append(f'{pad}  <freejoint name="root"/>')
        else:
            lo, hi = joint.range
            out.append(f'{pad}  <joint name="{joint.name}" type="hinge" axis="{_f(joint.axis)}" range="{_f([lo, hi])}" '
                       f'armature="{_armature(desc, joint):.5g}" damping="0.05" frictionloss="0.0"/>')
        fi = [J[0, 0], J[1, 1], J[2, 2], J[0, 1], J[0, 2], J[1, 2]]
        out.append(f'{pad}  <inertial pos="{_f(c)}" mass="{m:.6g}" fullinertia="{_f(fi, 8)}"/>')
        colour = COLOURS["foot"] if lk.foot else COLOURS.get(link_name, COLOURS["structure"])
        if link_name == "head":
            colour = COLOURS["head"]
        out.append(f"{pad}  " + _geom(f"{link_name}_geom", lk.shape, colour, collide=lk.foot or not training))
        if link_name == "pelvis":
            out.append(f'{pad}  <site name="imu" pos="0.0762 0 -0.0884" size="0.01"/>')  # SPEC 8 (C location)
        if link_name == "torso":
            out.append(f'{pad}  <site name="push" pos="0.07 0 0.12" size="0.012" rgba="1 0.2 0.2 1"/>')
        if lk.foot:
            side = lk.side
            out.append(f'{pad}  <site name="{side}_sole" pos="{_f([p["foot_center_x_m"], 0, -p["ankle_to_sole_m"]])}" '
                       f'size="0.01"/>')
            for k, c in sole_corners(desc).items():
                out.append(f'{pad}  <site name="{side}_sole_{k}" pos="{_f(c)}" size="0.005"/>')
        for cj in children.get(link_name, []):
            out += body(cj.child, cj.pos, cj, indent + 2)
        out.append(f"{pad}</body>")
        return out

    lines = [f'<mujoco model={quoteattr(desc.name + "-" + desc.variant)}>',
             '  <compiler angle="radian" inertiafromgeom="false" autolimits="true"/>',
             (f'  <option timestep="{timestep}" integrator="implicitfast" gravity="0 0 -9.81" cone="elliptic" '
              'impratio="10"/>' if not training else
              f'  <option timestep="{timestep}" integrator="Euler" gravity="0 0 -9.81" cone="pyramidal" '
              'iterations="4" ls_iterations="8"/>'),
             '  <size memory="20M"/>',
             # MuJoCo takes the larger friction of the two geoms in a contact: give the robot the floor's value
             f'  <default><geom friction="{_f(floor_friction)}"/></default>',
             '  <visual><global offwidth="1280" offheight="720"/></visual>',
             "  <asset>",
             '    <texture name="grid" type="2d" builtin="checker" rgb1="0.82 0.84 0.86" rgb2="0.74 0.76 0.78" '
             'width="512" height="512"/>',
             '    <material name="grid" texture="grid" texrepeat="8 8" reflectance="0.05"/>',
             "  </asset>",
             "  <worldbody>",
             '    <light pos="0 -2 4" dir="0 0.4 -1" directional="true"/>',
             f'    <geom name="floor" type="plane" size="10 10 0.1" material="grid" contype="1" conaffinity="3" '
             f'friction="{_f(floor_friction)}"/>']
    lines += body("pelvis", [0.0, 0.0, z0], None, 4)
    lines.append("  </worldbody>")

    # ankle linkage tendons + actuators
    tendons, acts = [], []
    for mo in desc.motors:
        a = desc.actuators[mo.actuator]
        rng = f'ctrlrange="{-a.peak_torque:g} {a.peak_torque:g}"'
        if training and len(mo.joints) > 1:  # ankle: a joint motor per ankle joint (A slot -> pitch, B -> roll)
            jn = mo.joints[0] if mo.name.endswith("_A") else mo.joints[1]
            acts.append(f'    <motor name="{mo.name}" joint="{jn}" gear="1" ctrlrange="-250 250"/>')
            continue
        if len(mo.joints) == 1:
            acts.append(f'    <motor name="{mo.name}" joint="{mo.joints[0]}" gear="1" {rng}/>')
        else:
            tendons.append(f'    <fixed name="{mo.name}">')
            for jn, c in zip(mo.joints, mo.coefs, strict=True):
                tendons.append(f'      <joint joint="{jn}" coef="{c:.6g}"/>')
            tendons.append("    </fixed>")
            acts.append(f'    <motor name="{mo.name}" tendon="{mo.name}" gear="1" {rng}/>')
    if tendons:
        lines += ["  <tendon>"] + tendons + ["  </tendon>"]
    lines += ["  <actuator>"] + acts + ["  </actuator>"]
    lines.append("</mujoco>")
    return "\n".join(lines) + "\n"
