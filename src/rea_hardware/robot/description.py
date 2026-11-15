"""Robot description: data/humanoid_oss.yaml -> joints, links, actuators and mass items (no simulator needed).

* Left-side entries are mirrored to the right (y -> -y, frame rolls negated, X / Z joint ranges flipped).
* Parameter names may stand in for numbers anywhere in a ``pos`` or shape coordinate; derived parameters (knee,
  elbow, joint heights in the torso frame) are computed in :func:`_derived`.
* Mass items (machine/mass.py ``Item``, mm) per link: the link's structural share (uniform over its shape), the
  actuators housed in it (cylinders on the joint axis, carried by the parent link of their joint; the two ankle
  motors sit on the shank), battery and electronics. Each link's inertial (mass, CoM, inertia) is their sum, and the
  same items give the expected whole-robot mass and CoM that T0.1 compares against the compiled MuJoCo model.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from ..machine.actuator import ActuatorSpec, ElectroThermal
from ..machine.mass import Item, box_inertia, capsule_inertia, combine, cylinder_inertia, rollup

DATA = Path(__file__).resolve().parent / "data"
DEFAULT_YAML = DATA / "humanoid_oss.yaml"
AXES = {"x": np.array([1.0, 0, 0]), "y": np.array([0, 1.0, 0]), "z": np.array([0, 0, 1.0])}
LEG_GROUPS = ("hip_pitch", "hip_roll", "hip_yaw", "knee", "ankle_pitch", "ankle_roll")
ARM_GROUPS = ("shoulder_pitch", "shoulder_roll", "shoulder_yaw", "elbow", "wrist_roll")


@dataclass
class Joint:
    index: int
    name: str
    group: str
    parent: str
    child: str
    pos: np.ndarray  # child origin in the parent frame, m
    axis: np.ndarray  # unit, parent frame (frames stay aligned with the world at zero pose)
    range_deg: tuple[float, float]
    effort: float  # URDF effort, N m (joint space)
    velocity: float  # URDF velocity, rad/s
    actuator: str  # actuator class key, or "linkage" (ankle pitch / roll)
    side: str | None = None

    @property
    def range(self) -> tuple[float, float]:
        return math.radians(self.range_deg[0]), math.radians(self.range_deg[1])


@dataclass
class Link:
    name: str
    parent_joint: str | None
    shape: dict
    structure_kg: float
    foot: bool = False
    side: str | None = None


@dataclass
class Motor:
    """One of the 26 motors. ``joints``/``coefs``: the joint-space torque of this motor is coef * tau_motor on each
    listed joint (direct drive: one joint, coef 1; ankle motors: pitch and roll through the linkage)."""

    name: str
    actuator: str
    joints: list[str]
    coefs: list[float]
    group: str


@dataclass
class RobotDescription:
    name: str
    variant: str
    raw: dict
    params: dict
    links: list[Link]
    joints: list[Joint]
    actuators: dict[str, ActuatorSpec]
    bus: dict
    ankle: dict
    targets: dict
    poses: dict
    gains: dict
    items: list[Item] = field(default_factory=list)  # link frame, mm

    # ------------------------------------------------------------------ lookup
    def joint(self, name: str) -> Joint:
        return next(j for j in self.joints if j.name == name)

    def link(self, name: str) -> Link:
        return next(lk for lk in self.links if lk.name == name)

    @property
    def joint_names(self) -> list[str]:
        return [j.name for j in self.joints]

    @property
    def motors(self) -> list[Motor]:
        """26 motors in joint-index order; each ankle's pitch / roll slots are its motors A and B."""
        out = []
        r = self.ankle["crank_radius_m"]
        kp, kr = self.ankle["pitch_lever_m"] / r, self.ankle["roll_lever_m"] / r
        for j in self.joints:
            if j.actuator != "linkage":
                out.append(Motor(j.name, j.actuator, [j.name], [1.0], j.group))
            elif j.group == "ankle_pitch":
                side = j.side
                pitch, roll = f"{side}_ankle_pitch", f"{side}_ankle_roll"
                out.append(Motor(f"{side}_ankle_A", "RS06", [pitch, roll], [kp, kr], "ankle_motor"))
                out.append(Motor(f"{side}_ankle_B", "RS06", [pitch, roll], [kp, -kr], "ankle_motor"))
        return out

    def actuator_for(self, j: Joint) -> ActuatorSpec | None:
        return None if j.actuator == "linkage" else self.actuators[j.actuator]

    # ------------------------------------------------------------------ ankle linkage (equivalent map)
    def ankle_matrix(self) -> np.ndarray:
        """B with [tau_pitch, tau_roll] = B @ [tau_A, tau_B] and [w_A, w_B] = B.T @ [w_pitch, w_roll]."""
        r = self.ankle["crank_radius_m"]
        kp, kr = self.ankle["pitch_lever_m"] / r, self.ankle["roll_lever_m"] / r
        return np.array([[kp, kp], [kr, -kr]])

    def ankle_capability(self) -> dict:
        """Joint-space ankle capability from 2 x RS06 (SPEC 3.1): pitch and roll peak torque and no-load speed."""
        a = self.actuators["RS06"]
        B = self.ankle_matrix()
        out = {"pitch_peak_nm": float(2 * a.peak_torque * B[0, 0]), "roll_peak_nm": float(2 * a.peak_torque * B[1, 0])}
        for tag, v in (("nominal", self.bus["nominal_v"]), ("empty", self.bus["empty_v"])):
            w = a.no_load_speed(v)
            out[f"pitch_no_load_rad_s_{tag}"] = float(w / B[0, 0])
            out[f"roll_no_load_rad_s_{tag}"] = float(w / B[1, 0])
        return out

    # ------------------------------------------------------------------ kinematics at zero pose
    def link_origins(self) -> dict[str, np.ndarray]:
        """World position (m) of every link origin at zero pose, pelvis at ``pelvis_height_m``."""
        out = {"pelvis": np.array([0.0, 0.0, self.params["pelvis_height_m"]])}
        for lk in self.links[1:]:
            j = self.joint(lk.parent_joint)
            out[lk.name] = out[j.parent] + j.pos
        return out

    # ------------------------------------------------------------------ mass
    def link_inertial(self, link: str) -> tuple[float, np.ndarray, np.ndarray]:
        """(mass kg, CoM m in the link frame, inertia kg m^2 about the CoM)."""
        m, c, J = combine(i for i in self.items if i.body == link)
        return m, c * 1e-3, J

    def world_items(self) -> list[Item]:
        org = self.link_origins()
        out = []
        for i in self.items:
            w = copy.copy(i)
            w.com = i.com + org[i.body] * 1e3
            out.append(w)
        return out

    def mass_rollup(self) -> dict:
        r = rollup(self.world_items(), [lk.name for lk in self.links])
        r["limbs"] = self.limb_masses()
        return r

    def limb_of(self, link: str) -> str:
        lk = self.link(link)
        if lk.side is None:
            return "head" if link.startswith("head") else "trunk"
        arm = any(k in link for k in ("shoulder", "arm", "hand"))
        return f"{lk.side}_{'arm' if arm else 'leg'}"

    def limb_masses(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for i in self.items:
            k = self.limb_of(i.body)
            out[k] = out.get(k, 0.0) + i.kg
        return {k: round(v, 4) for k, v in out.items()}

    def total_mass(self) -> float:
        return float(sum(i.kg for i in self.items))

    def actuator_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.motors:
            out[m.actuator] = out.get(m.actuator, 0) + 1
        return out


# ---------------------------------------------------------------------------------------------- loading
def _derived(p: dict) -> dict:
    p = dict(p)
    p["knee_dz_m"] = -(p["thigh_m"] - abs(p["hip_roll_dz_m"]) - abs(p["hip_yaw_dz_m"]))
    p["ankle_dz_m"] = -p["shank_m"]
    p["shoulder_pitch_dz_m"] = p["shoulder_pitch_z_m"] - p["waist_roll_dz_m"] - p["waist_yaw_dz_m"]
    p["shoulder_roll_dy_m"] = p["shoulder_roll_y_m"] - p["shoulder_pitch_y_m"]
    p["elbow_dz_m"] = -(p["upper_arm_m"] - abs(p["shoulder_yaw_dz_m"]))
    p["head_pitch_dz_m"] = p["head_pitch_z_m"] - p["waist_roll_dz_m"] - p["waist_yaw_dz_m"]
    p["head_yaw_dz_m"] = p["head_yaw_z_m"] - p["head_pitch_z_m"]
    p["foot_box_z_m"] = -p["ankle_to_sole_m"] + 0.5 * p["sole_plate_m"]  # foot box sits on the sole
    return p


def _num(v, p: dict) -> float:
    if isinstance(v, str):
        neg = v.startswith("-")
        x = float(p[v.lstrip("-")])
        return -x if neg else x
    return float(v)


def _vec(v, p: dict) -> np.ndarray:
    return np.array([_num(x, p) for x in v], float)


def _mirror_name(n: str) -> str:
    return n.replace("left_", "right_")


def _actuator_specs(raw: dict) -> dict[str, ActuatorSpec]:
    a = raw["actuators"]
    knee = float(a.get("knee_fraction", 0.5))
    out = {}
    for k, d in a.items():
        if not isinstance(d, dict):
            continue
        rl, rh = d["rated_nm"]
        ml, mh = d["mass_kg"]
        out[k] = ActuatorSpec(
            name=k, peak_torque=float(d["peak_nm"]), rated_torque=0.5 * (rl + rh), no_load_rpm=float(d["no_load_rpm"]),
            rated_voltage=float(d["rated_v"]), mass_kg=0.5 * (ml + mh), mass_range_kg=(ml, mh),
            rated_torque_range=(rl, rh), diameter_mm=float(d["diameter_mm"]), length_mm=float(d["length_mm"]),
            gear_ratio=float(d["ratio"]), kt_nm_per_arms=d.get("kt_nm_per_arms"), peak_current_a=d.get("peak_a"),
            rated_current_a=d.get("rated_a"), knee_fraction=knee,
            tags={"peak_torque": "C", "rated_torque": "C", "no_load_rpm": "C", "mass_kg": "C", "knee_fraction": "I",
                  "armature": "U"},
            source="humanoid-oss reference/research/actuators.md section 1.1 (RobStride)")
        out[k].armature = float(d.get("armature_kgm2", 0.0))  # type: ignore[attr-defined]
    et = raw.get("electro_thermal", {})
    dflt = et.get("defaults", {})
    for k, spec in out.items():
        e = et.get(k)
        if not e:
            continue
        kw = {**dflt, **e}
        for b in ("r_phase_band", "rth_band", "tau_th_band"):
            if b in kw:
                kw[b] = tuple(float(x) for x in kw[b])
        kw["overload_s"] = {float(t): float(s) for t, s in kw.get("overload_s", {}).items()}
        spec.thermal = ElectroThermal(**kw, tags={"r_phase_ohm": "C (line R / 2: I)", "kt_peak_fraction": "I",
                                                  "rth_k_per_w": "I", "tau_th_s": "I", "t_trip_c": "C",
                                                  "t_derate_c": "Prop", "t_ambient_c": "Prop", "standby_w": "C",
                                                  "gear_efficiency": "I", "driver_efficiency": "I"},
                                      sources={"all": "humanoid_oss.yaml electro_thermal block"})
        spec.phase_resistance_ohm = spec.thermal.r_phase_ohm
    return out


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def load(path: Path | str | None = None, variant: str = "rs03") -> RobotDescription:
    raw = yaml.safe_load(Path(path or DEFAULT_YAML).read_text())
    if variant not in raw["variants"]:
        raise ValueError(f"unknown variant {variant!r}; have {sorted(raw['variants'])}")
    p = _derived(raw["params"])
    acts = _actuator_specs(raw)
    swap = raw["variants"][variant].get("actuators", {})
    off = raw["mirror_index_offset"]

    joints: list[Joint] = []
    for d in raw["joints"]:
        roll = math.radians(_num(d.get("axis_roll_deg", 0.0), p))
        axis = _rot_x(roll) @ AXES[d["axis"]]
        act = swap.get(d["group"], d["actuator"])
        j = Joint(int(d["index"]), d["name"], d["group"], d["parent"], d["child"], _vec(d["pos"], p), axis,
                  tuple(float(x) for x in d["range_deg"]), float(d["effort"]), float(d["velocity"]), act,
                  d.get("side"))
        joints.append(j)
        if d.get("side") == "left":
            lo, hi = j.range_deg
            rng = (lo, hi) if d["axis"] == "y" else (-hi, -lo)
            pos = j.pos * [1, -1, 1]
            axis_r = _rot_x(-roll) @ AXES[d["axis"]]
            k = off["leg"] if d["group"] in LEG_GROUPS else off["arm"]
            joints.append(Joint(j.index + k, _mirror_name(j.name), j.group, _mirror_name(j.parent),
                                _mirror_name(j.child), pos, axis_r, rng, j.effort, j.velocity, act, "right"))
    joints.sort(key=lambda j: j.index)
    if [j.index for j in joints] != list(range(len(joints))):
        raise ValueError(f"joint indices must be 0..N-1, got {[j.index for j in joints]}")

    by_child = {j.child: j.name for j in joints}
    links: list[Link] = []
    for d in raw["links"]:
        shp = _resolve_shape(d["shape"], p)
        lk = Link(d["name"], by_child.get(d["name"]), shp, float(d["structure_kg"]), bool(d.get("foot")), d.get("side"))
        links.append(lk)
        if d.get("side") == "left":
            links.append(Link(_mirror_name(lk.name), by_child.get(_mirror_name(lk.name)), _mirror_shape(shp),
                              lk.structure_kg, lk.foot, "right"))
    links = _parent_first(links, joints)

    desc = RobotDescription(raw["name"], variant, raw, p, links, joints, acts, raw["bus"], raw["ankle_linkage"],
                            raw["targets"], raw["poses"], raw["gains"])
    desc.items = _mass_items(desc, raw)
    return desc


def _resolve_shape(s: dict, p: dict) -> dict:
    out = dict(s)
    for k in ("center", "from", "to", "size"):
        if k in out:
            out[k] = _vec(out[k], p).tolist()
    if "radius" in out:
        out["radius"] = _num(out["radius"], p)
    return out


def _mirror_shape(s: dict) -> dict:
    out = dict(s)
    for k in ("center", "from", "to"):
        if k in out:
            out[k] = [out[k][0], -out[k][1], out[k][2]]
    return out


def _parent_first(links: list[Link], joints: list[Joint]) -> list[Link]:
    parent = {j.child: j.parent for j in joints}
    order, seen = [], set()

    def visit(lk: Link):
        if lk.name in seen:
            return
        par = parent.get(lk.name)
        if par is not None:
            visit(next(x for x in links if x.name == par))
        seen.add(lk.name)
        order.append(lk)

    for lk in links:
        visit(lk)
    if order[0].name != "pelvis":
        raise ValueError("the first link must be the pelvis (the floating base)")
    return order


def shape_inertia(m: float, s: dict) -> tuple[np.ndarray, np.ndarray]:
    """(centre mm, inertia about the centre) of a uniform primitive."""
    if s["type"] == "box":
        return np.asarray(s["center"]) * 1e3, box_inertia(m, np.asarray(s["size"]) * 1e3)
    if s["type"] == "capsule":
        a, b = np.asarray(s["from"]) * 1e3, np.asarray(s["to"]) * 1e3
        return 0.5 * (a + b), capsule_inertia(m, s["radius"] * 1e3, a, b)
    if s["type"] == "sphere":
        r = s["radius"]
        return np.asarray(s["center"]) * 1e3, 0.4 * m * r * r * np.eye(3)
    raise ValueError(f"unknown shape type {s['type']!r}")


def _mass_items(desc: RobotDescription, raw: dict) -> list[Item]:
    items: list[Item] = []
    lo_s, hi_s = raw["mass_lines"]["structure_range_scale"]
    for lk in desc.links:
        c, J = shape_inertia(lk.structure_kg, lk.shape)
        items.append(Item(f"{lk.name} structure (frame + covers share)", "structure", lk.name, lk.structure_kg,
                          lk.structure_kg * lo_s, lk.structure_kg * hi_s, c, J, "estimate",
                          "SPEC 4 frame 4-6 kg + covers 1-2 kg (I); split between links U"))
    for j in desc.joints:
        a = desc.actuator_for(j)
        if a is None:
            continue
        # housing on the parent side of the joint, centred on the joint origin, axis along the joint axis
        items.append(Item(f"{j.name} actuator {a.name}", "actuators", j.parent, a.mass_kg, *a.mass_range_kg,
                          j.pos * 1e3, cylinder_inertia(a.mass_kg, a.diameter_mm / 2, a.length_mm, j.axis),
                          "datasheet", a.source))
    rs06 = desc.actuators["RS06"]
    for side in ("left", "right"):
        for tag, key in (("A", "motor_a_below_knee_m"), ("B", "motor_b_below_knee_m")):
            at = np.array([0.0, 0.0, -desc.ankle[key]]) * 1e3
            items.append(Item(f"{side} ankle motor {tag} RS06", "actuators", f"{side}_shank", rs06.mass_kg,
                              *rs06.mass_range_kg, at,
                              cylinder_inertia(rs06.mass_kg, rs06.diameter_mm / 2, rs06.length_mm, (0, 1, 0)),
                              "datasheet", f"{rs06.source}; position C (SPEC 3.1), axis lateral I"))
    ml = raw["mass_lines"]
    lines = [("battery", ml["battery"])] + [("electronics", e) for e in ml["electronics"]]
    for sub, d in lines:
        at = np.asarray(d["at"], float) * 1e3
        items.append(Item(f"{sub}: {d['note']}", sub, d["link"], float(d["kg"]), *map(float, d["range"]), at,
                          box_inertia(float(d["kg"]), np.asarray(d["box"]) * 1e3), "estimate", "SPEC 4 / 5 (I)"))
    return items
