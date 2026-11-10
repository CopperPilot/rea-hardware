"""Build a beam model of the scooter (frame + running gear + masses + occupants) from a frame YAML.

See rough_frame.yaml for the schema. Everything in the YAML is mm / kg / N; the model is SI.

Modelling choices (phase 0):
- Steering locked by the rider: the steerer sits in the head tube on two bearing springs (translations stiff,
  rotations free) and the top bearing carries a steer-lock rotational spring.
- Fork: crown + two legs; each leg is a stanchion and a slider joined by an axial spring along the steering axis
  (the fork spring), stiff in every other direction (bushing overlap).
- Swingarm: pinned to the pivot brackets (rotation about y free) and held by one axial shock spring on the right.
- Wheels: point masses (with spin inertia) at the wheel centres on the axles. Each tyre is a spring between the
  ground contact node and a ground-level node rigidly attached to the wheel centre (coincident nodes keep the
  spring rotation-invariant so inertia relief is exact). Wheel spin is locked through the tyre spring, which is
  how brake torque reaches the fork / swingarm.
- Pack and motor are rigid bodies (point mass + inertia). The pack sits on four bolted bushings; the motor is
  rigidly linked to the swingarm. Riders are rigid bodies on contact springs (seat foam / feet).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from . import beam as B

MM = 1e-3
HERE = Path(__file__).resolve().parent
DEFAULT_YAML = HERE / "rough_frame.yaml"

K_STIFF = 1.0e9  # N/m, "rigid" translational coupling
KR_STIFF = 1.0e7  # Nm/rad


@dataclass
class Vehicle:
    model: B.Model
    spec: dict
    points: dict[str, np.ndarray]  # named positions (m)
    nid: dict[str, int]  # named node ids
    member_elems: dict[str, list[int]] = field(default_factory=dict)
    member_meta: dict[str, dict] = field(default_factory=dict)
    mass_items: dict[str, float] = field(default_factory=dict)
    contact: dict[str, int] = field(default_factory=dict)
    wheel_centre: dict[str, int] = field(default_factory=dict)
    occupants: tuple = ()
    derived: dict = field(default_factory=dict)

    @property
    def frame_elements(self) -> list[int]:
        return [e for m, ids in self.member_elems.items() if self.member_meta[m]["frame"] for e in ids]

    def frame_nodes(self) -> np.ndarray:
        els = self.model.elements
        return np.unique([n for e in self.frame_elements for n in (els[e].i, els[e].j)])

    def elements_of_group(self, group: str) -> list[int]:
        return [e for m, ids in self.member_elems.items() if self.member_meta[m]["group"] == group for e in ids]

    def ir_supports(self) -> np.ndarray:
        """Statically determinate 3-2-1 support set for inertia relief (contact nodes + tyre roll spring)."""
        r, f = self.contact["rear"], self.contact["front"]
        return np.r_[6 * r + np.array([0, 1, 2, 3]), 6 * f + np.array([1, 2])]


def load_spec(path: Path | str | None = None) -> dict:
    return yaml.safe_load(Path(path or DEFAULT_YAML).read_text())


def _axis(spec):
    g = spec["geometry"]
    eps = np.radians(g["rake_deg"])
    R = g["front_tyre_radius"]
    d = g["fork_offset"]
    trail = (R * np.sin(eps) - d) / np.cos(eps)
    ground = np.array([g["wheelbase"] + trail, 0.0, 0.0])
    a = np.array([-np.sin(eps), 0.0, np.cos(eps)])  # up the steering axis
    n = np.array([np.cos(eps), 0.0, np.sin(eps)])  # forward, normal to the axis in the x-z plane
    return ground, a, n, trail


def derived_points(spec) -> tuple[dict[str, np.ndarray], dict]:
    """Points on the steering axis, fork and wheels (mm)."""
    g = spec["geometry"]
    ground, a, n, trail = _axis(spec)
    d = g["fork_offset"]
    hy = np.array([0.0, g["fork_leg_half_track"], 0.0])
    on = lambda s: ground + s * a  # noqa: E731
    s_axle = float((np.array([g["wheelbase"], 0, g["front_tyre_radius"]]) - ground) @ a)
    p = {
        "ht_bot": on(g["head_tube_s"][0]),
        "ht_top": on(g["head_tube_s"][1]),
        "ht_dt": on(g["down_tube_s"]),
        "ht_gusset": on(g["gusset_s"]),
        "crown_c": on(g["fork_crown_s"]),
        "bar": on(g["handlebar_s"]),
        "fwc": np.array([g["wheelbase"], 0.0, g["front_tyre_radius"]]),
        "rwc": np.array([0.0, 0.0, g["rear_tyre_radius"]]),
    }
    hb = np.array([0.0, g.get("hub_bearing_half_span", 50.0), 0.0])
    for side, sgn in (("L", 1), ("R", -1)):
        p[f"fbr_{side}"] = p["fwc"] + sgn * hb
        p[f"rbr_{side}"] = p["rwc"] + sgn * hb
        p[f"crown_{side}"] = on(g["fork_crown_s"]) + d * n + sgn * hy
        p[f"fs_up_{side}"] = on(g["fork_slider_s"]) + d * n + sgn * hy
        p[f"fax_{side}"] = on(s_axle) + d * n + sgn * hy
    info = {"trail_mm": float(trail), "steer_axis_ground_mm": ground.tolist(), "axis": a, "normal": n,
            "s_axle_mm": s_axle}
    return p, info


def _resolve_points(spec) -> tuple[dict[str, np.ndarray], dict]:
    pts, info = derived_points(spec)
    for name, v in spec["points"].items():
        xyz = np.asarray(v["xyz"], float)
        if v.get("mirror"):
            pts[f"{name}_L"] = xyz
            pts[f"{name}_R"] = xyz * np.array([1, -1, 1])
        else:
            pts[name] = xyz
    return pts, info


def build_vehicle(spec: dict | None = None, occupants=("rider", "pillion"), running_gear: bool = True,
                  max_len_mm: float = 30.0, shear: bool = True,
                  include_balance: bool = True, _skip_susp: bool = False) -> Vehicle:
    """Build the beam model.

    occupants: subset of spec['occupants'] keys to include.
    running_gear: include fork, swingarm, wheels, motor and tyres (False -> bare frame + frame-mounted masses).
    The tyre contact nodes are free: statics uses inertia relief with Vehicle.ir_supports(); a vehicle-on-ground
    modal fixes them with ground_fixed_dofs().
    """
    spec = spec or load_spec()
    pts_mm, info = _resolve_points(spec)
    m = B.Model()
    veh = Vehicle(m, spec, {k: v * MM for k, v in pts_mm.items()}, {}, occupants=tuple(occupants), derived=info)
    coord_reg: dict[tuple, int] = {}

    def node_at(xyz_mm, name=None, group="") -> int:
        key = tuple(np.round(np.asarray(xyz_mm, float), 3))
        if name and name in veh.nid:
            return veh.nid[name]
        if key in coord_reg:
            nd = coord_reg[key]
        else:
            nd = m.add_node(np.asarray(xyz_mm, float) * MM, group=group)
            coord_reg[key] = nd
        if name:
            veh.nid[name] = nd
            m.node_tags[name] = nd
        return nd

    def unique_node(name, xyz_mm, group="") -> int:
        nd = m.add_node(np.asarray(xyz_mm, float) * MM, tag=name, group=group)
        veh.nid[name] = nd
        return nd

    rg_groups = {"fork", "swingarm"}
    # coincident partner nodes (separate dofs) for joints
    if running_gear:
        unique_node("st_bot", pts_mm["ht_bot"], "fork")
        unique_node("st_top", pts_mm["ht_top"], "fork")
        for s in ("L", "R"):
            unique_node(f"fs_lo_{s}", pts_mm[f"fs_up_{s}"], "fork")
            unique_node(f"sa_piv_{s}", pts_mm[f"pivot_{s}"], "swingarm")
        unique_node("fhub", pts_mm["fwc"], "wheel")
        unique_node("rhub", pts_mm["rwc"], "wheel")

    sections = {}
    for sname, sv in spec["sections"].items():
        sections[sname] = (B.section_from_spec(sv), B.MATERIALS[sv["material"]], sv.get("why", ""))

    def tok(t, side):
        if isinstance(t, (list, tuple)):
            return None, np.asarray(t, float) * (np.array([1, -1, 1]) if side == "R" else 1)
        name = t
        if side and (f"{t}_{side}" in pts_mm or f"{t}_{side}" in veh.nid):
            name = f"{t}_{side}"
        if name in veh.nid:  # pre-made partner nodes
            return name, m.nodes[veh.nid[name]] / MM
        if name not in pts_mm:
            raise KeyError(f"unknown point '{t}'")
        return name, pts_mm[name]

    # ---- members
    for mem in spec["members"]:
        group = mem.get("group", "frame")
        if not running_gear and group in rg_groups:
            continue
        sec, mat, why = sections[mem["section"]]
        sides = ("L", "R") if mem.get("side") == "both" else ("",)
        for side in sides:
            mname = f"{mem['name']}_{side}" if side else mem["name"]
            path = [tok(t, side) for t in mem["path"]]
            nodes = [node_at(xyz, name, group) for name, xyz in path]
            ref = mem.get("ref")
            eids = []
            for a_, b_ in zip(nodes[:-1], nodes[1:], strict=True):
                n0 = len(m.elements)
                m.mesh_polyline([m.nodes[a_], m.nodes[b_]], sec, mat, max_len=max_len_mm * MM, ref=ref,
                                member=mname, group=group, start_node=a_, end_node=b_, shear=shear)
                eids += list(range(n0, len(m.elements)))
            veh.member_elems[mname] = eids
            veh.member_meta[mname] = {"section": mem["section"], "section_name": sec.name, "material": mat.name,
                                      "frame": bool(mem.get("frame", False)), "group": group, "why": why,
                                      "base": mem["name"]}

    nid = veh.nid
    g = spec["geometry"]
    susp = spec["suspension"]
    _, a_ax, n_ax, _ = _axis(spec)

    # ---- masses (kerb)
    def spread(names, kg):
        ids = [nid[nm] if nm in nid else node_at(pts_mm[nm], nm) for nm in names]
        for nd in ids:
            m.add_point_mass(nd, kg / len(ids))

    def box_inertia(kg, box_mm):
        a, b, c = np.asarray(box_mm, float) * MM
        return kg / 12 * np.array([b * b + c * c, a * a + c * c, a * a + b * b])

    masses = spec["masses"]
    rg_mass_items = {"motor_gearbox", "rear_wheel", "front_wheel", "fork_extra"}
    for key, mv in masses.items():
        if key == "balance":
            continue
        if not running_gear and key in rg_mass_items:
            continue
        kg = float(mv["kg"])
        veh.mass_items[key] = kg
        if "mounts" in mv:  # rigid body on bushings
            cg = unique_node(f"{key}_cg", mv["at"], "mass")
            m.add_point_mass(cg, kg, box_inertia(kg, mv["box"]))
            for k, mt in enumerate(mv["mounts"]):
                frame_nd = node_at(mt)
                sl = unique_node(f"{key}_mount{k}", mt, "mass")
                m.add_rigid(cg, sl)
                m.add_spring(sl, frame_nd, [5e6, 5e6, 5e6, 0, 0, 0], name=f"{key}_bush{k}")
        elif "node" in mv and "at" in mv:  # rigid body rigidly linked to a node
            cg = unique_node(f"{key}_cg", mv["at"], "mass")
            m.add_rigid(nid[mv["node"]], cg)
            m.add_point_mass(cg, kg, box_inertia(kg, mv["box"]))
        elif "node" in mv:
            nd = nid.get(mv["node"])
            if nd is None:  # bare frame: the item's carrier is not modelled -> nearest frame node
                fn = veh.frame_nodes()
                nd = int(fn[np.linalg.norm(m.nodes[fn] - pts_mm[mv["node"]] * MM, axis=1).argmin()])
            m.add_point_mass(nd, kg, mv.get("inertia", (0, 0, 0)))
        elif "spread" in mv:
            spread(mv["spread"], kg)

    # structural mass so far (beams), then the balance to hit the kerb target
    struct = sum(e.mat.rho * e.sec.A * np.linalg.norm(m.nodes[e.j] - m.nodes[e.i]) for e in m.elements)
    veh.mass_items["structure_beams"] = float(struct)
    if include_balance and masses.get("balance"):
        kerb_target = float(spec.get("kerb_kg", 129.0))
        if running_gear:
            bal = kerb_target - sum(veh.mass_items.values())
        else:  # bare frame keeps the same balance as the full model (frame-mounted items)
            full = build_vehicle(spec, occupants=(), running_gear=True, max_len_mm=max_len_mm, include_balance=False)
            bal = kerb_target - sum(full.mass_items.values())
        if bal < 0:
            raise ValueError(f"mass budget exceeds the kerb target by {-bal:.1f} kg")
        fn = veh.frame_nodes()
        for nd in fn:
            m.add_point_mass(nd, bal / len(fn))
        veh.mass_items["balance"] = float(bal)

    # ---- joints / suspension / tyres
    if running_gear and not _skip_susp:
        R_ax = np.vstack([n_ax, [0, 1, 0], a_ax])
        m.add_spring(nid["ht_bot"], nid["st_bot"], [K_STIFF] * 3 + [0, 0, 0], R=R_ax, name="lower_bearing")
        m.add_spring(nid["ht_top"], nid["st_top"], [K_STIFF] * 3 + [0, 0, susp["steer_lock_rate"]], R=R_ax,
                     name="upper_bearing")
        # static axle loads at 2-up GVW for spring sizing (same masses, both occupants aboard)
        pre = build_vehicle(spec, occupants=("rider", "pillion"), running_gear=True, max_len_mm=max_len_mm,
                            _skip_susp=True)
        mp = mass_properties(pre)
        Wf, Wr = mp["Wf"], mp["Wr"]
        eps = np.radians(g["rake_deg"])
        k_fork_axis = susp["bump_g"] * Wf * np.cos(eps) / (susp["front_travel"] * MM)  # both legs
        k_rear_wheel = susp["bump_g"] * Wr / (susp["rear_travel"] * MM)
        R_fork = np.vstack([a_ax, n_ax, [0, 1, 0]])
        for s in ("L", "R"):
            m.add_spring(nid[f"fs_up_{s}"], nid[f"fs_lo_{s}"], [k_fork_axis / 2, 1e8, 1e8, 1e6, 1e6, 1e6],
                         R=R_fork, name=f"fork_spring_{s}")
            m.add_spring(nid[f"pivot_{s}"], nid[f"sa_piv_{s}"], [K_STIFF, K_STIFF, K_STIFF, KR_STIFF, 0.0,
                                                                  KR_STIFF], name=f"pivot_{s}")
        # shock lower eye: rigid lug off the right arm
        arm_nd = _nearest_member_node(m, veh.member_elems["swingarm_right"], pts_mm["sa_shock_R"] * MM)
        eye = nid["sa_shock_R"] if "sa_shock_R" in nid else None
        if eye is None or eye == arm_nd:
            eye = unique_node("shock_eye", pts_mm["sa_shock_R"], "swingarm")
            m.add_rigid(arm_nd, eye)
        top = nid["shock_top_R"]
        mr = _motion_ratio(m.nodes[eye], m.nodes[top], m.nodes[nid["sa_piv_R"]], m.nodes[nid["rwc"]])
        k_shock = k_rear_wheel / mr**2
        m.add_spring(top, eye, [k_shock, 0, 0, 0, 0, 0], name="shock", axial_only=True)
        veh.derived.update(k_fork_axis=k_fork_axis, k_front_wheel_vertical=k_fork_axis * np.cos(eps) ** 2,
                           k_rear_wheel=k_rear_wheel, shock_motion_ratio=mr, k_shock=k_shock,
                           shock_length_mm=float(np.linalg.norm(m.nodes[eye] - m.nodes[top]) / MM),
                           Wf_sizing=Wf, Wr_sizing=Wr)
        # wheels: rigid hub on two bearings (translations stiff, rotations free) on the axle; spin is held by the
        # brake (front: caliper on the left slider; rear: drum / gearbox on the left arm) as a rotational spring
        for hub, br, brake in (("fhub", "fbr", "fax_L"), ("rhub", "rbr", "sa_axle_L")):
            for s in ("L", "R"):
                sl = unique_node(f"{hub}_b{s}", pts_mm[f"{br}_{s}"], "wheel")
                m.add_rigid(nid[hub], sl)
                m.add_spring(sl, nid[f"{br}_{s}"], [K_STIFF] * 3 + [0, 0, 0], name=f"{hub}_bearing_{s}")
            m.add_spring(nid[hub], nid[brake], [0, 0, 0, 0, KR_STIFF, 0], name=f"{hub}_brake")
        # tyres
        for axle, wc, kt in (("front", "fhub", susp["tyre_rate_front"]), ("rear", "rhub", susp["tyre_rate_rear"])):
            w = nid[wc]
            gp = m.nodes[w] * np.array([1, 1, 0])
            c = m.add_node(gp, tag=f"contact_{axle}", group="ground")
            wg = m.add_node(gp, tag=f"wheel_ground_{axle}", group="wheel")
            m.add_rigid(w, wg)
            # tyre: radial kt; long./lat. carcass stiffness; roll/yaw small (the vertical contact force does the
            # work); spin locked (rolling resistance / braking go through the brake spring)
            m.add_spring(c, wg, [2.0e5, 1.2e5, kt, 1.0e4, 1.0e6, 1.0e3], name=f"tyre_{axle}")
            veh.contact[axle] = c
            veh.wheel_centre[axle] = w

    # ---- occupants
    for occ in occupants:
        ov = spec["occupants"][occ]
        kg = float(ov["kg"])
        cg = unique_node(f"{occ}_cg", ov["at"], "occupant")
        m.add_point_mass(cg, kg, box_inertia(kg, (400, 450, 900)))
        for k, cn in enumerate(ov["contacts"]):
            fnode = nid[cn] if cn in nid else node_at(pts_mm[cn], cn)
            sl = unique_node(f"{occ}_c{k}", m.nodes[fnode] / MM, "occupant")
            m.add_rigid(cg, sl)
            kx, ky, kz = ov["k"]
            m.add_spring(sl, fnode, [kx, ky, kz, 0, 0, 0], name=f"{occ}_contact{k}")
        veh.mass_items[occ] = kg

    return veh


def ground_fixed_dofs(veh: Vehicle) -> np.ndarray:
    return np.concatenate([6 * c + np.arange(6) for c in veh.contact.values()])


def _nearest_member_node(m: B.Model, eids, xyz) -> int:
    nodes = np.unique([n for e in eids for n in (m.elements[e].i, m.elements[e].j)])
    d = np.linalg.norm(m.nodes[nodes] - xyz, axis=1)
    return int(nodes[d.argmin()])


def _motion_ratio(eye, top, pivot, axle) -> float:
    """d(shock length) / d(wheel vertical travel) for a small swingarm rotation about the y-axis at the pivot."""
    dth = 1e-5
    w = np.array([0.0, 1.0, 0.0])
    d_eye = np.cross(w * dth, eye - pivot)
    d_axle = np.cross(w * dth, axle - pivot)
    e = (top - eye) / np.linalg.norm(top - eye)
    return float(abs(-(e @ d_eye)) / abs(d_axle[2]))


def mass_properties(veh: Vehicle):
    """Total mass, centre of mass, static axle loads (from the assembled mass matrix)."""
    m = veh.model
    _, M = m.assemble()
    tot = m.total_mass(M)
    # first moments from the translational mass: sum m_i x_i
    ux = np.zeros(m.ndof)
    ux[2::6] = 1.0
    f = M @ ux  # nodal vertical "weights" (consistent; beam moments ignored for CoM)
    w = f[2::6]
    cg = (w[:, None] * m.nodes).sum(0) / w.sum()
    L = veh.spec["geometry"]["wheelbase"] * MM
    Wf = tot * B.G0 * cg[0] / L
    Wr = tot * B.G0 - Wf
    return {"mass": tot, "cg": cg, "Wf": Wf, "Wr": Wr, "front_fraction": Wf / (tot * B.G0)}
