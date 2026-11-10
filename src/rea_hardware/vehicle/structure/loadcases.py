"""DESIGN.md S11 static load cases, modal analysis and result summaries for the scooter beam model.

Static cases use inertia relief: contact-patch forces + gravity are applied, the unbalanced part is reacted by
d'Alembert inertia of the whole vehicle (so a 3 g front bump also pitches and heaves the vehicle, and 1 g braking
decelerates it), and a statically determinate 3-2-1 support at the contact patches removes rigid-body motion
(reactions come out ~0). The torsion case is a classic bench test: frame clamped at the swingarm pivots, a pure
roll couple applied to the head tube.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import beam as B
from . import frame as FR

G = B.G0


@dataclass
class CaseResult:
    name: str
    description: str
    u: np.ndarray
    stress: dict
    accel: np.ndarray | None
    fe_local: dict
    reactions: np.ndarray
    loads: dict


def gravity(model: B.Model, gvec=(0.0, 0.0, -G)):
    """Point-mass gravity as nodal loads + beam self-weight as element UDLs (exact fixed-end recovery)."""
    gvec = np.asarray(gvec, float)
    F = np.zeros(model.ndof)
    for nd, mass, _ in model.point_masses:
        F[6 * nd:6 * nd + 3] += mass * gvec
    udl = {ei: e.mat.rho * e.sec.A * gvec for ei, e in enumerate(model.elements) if e.mass}
    # point masses on rigid-link slaves: loads on slave dofs are carried by T^T into the master
    return F, udl


def contact_loads(veh: FR.Vehicle, front=(0.0, 0.0, 0.0), rear=(0.0, 0.0, 0.0)):
    F = np.zeros(veh.model.ndof)
    F[6 * veh.contact["front"]:6 * veh.contact["front"] + 3] += front
    F[6 * veh.contact["rear"]:6 * veh.contact["rear"] + 3] += rear
    return F


def solve_case(veh: FR.Vehicle, name, description, F, udl, KM, inertia_relief=True, fixed=None, loads=None):
    K, M = KM
    m = veh.model
    if inertia_relief:
        r = m.solve_static(F, elem_udl=udl, inertia_relief=True, ir_supports=veh.ir_supports(), K=K, M=M)
    else:
        r = m.solve_static(F, fixed=fixed, elem_udl=udl, K=K, M=M)
    st = m.element_stresses(r["u"], r["fe_local"])
    return CaseResult(name, description, r["u"], st, r["accel"], r["fe_local"], r["reactions"], loads or {})


def cg_accel(veh, accel, M=None):
    """Acceleration of the centre of mass (m/s^2) from the inertia-relief rigid-body acceleration."""
    m = veh.model
    if M is None:
        _, M = m.assemble()
    a_field = m.rigid_body_modes() @ accel
    f = M @ a_field
    tot = m.total_mass(M)
    return np.array([f[k::6].sum() for k in range(3)]) / tot


def static_cases(veh2: FR.Vehicle, veh1: FR.Vehicle, spec: dict | None = None) -> list[CaseResult]:
    """veh2: 2-up GVW model, veh1: rider-only model (pillion step-on)."""
    spec = spec or veh2.spec
    KM2 = veh2.model.assemble()
    KM1 = veh1.model.assemble()
    mp = FR.mass_properties(veh2)
    W, Wf, Wr = mp["mass"] * G, mp["Wf"], mp["Wr"]
    L = spec["geometry"]["wheelbase"] * FR.MM
    h = mp["cg"][2]
    Fg, udl = gravity(veh2.model)
    out = []

    def add(name, desc, front, rear, loads=None):
        F = Fg + contact_loads(veh2, front, rear)
        out.append(solve_case(veh2, name, desc, F, udl, KM2, loads=loads or {"front": front, "rear": rear}))

    add("bump_front_3g", "3 g vertical bump at the front contact (3 x static front load), rear static, gravity;"
        " inertia relief (heave + pitch)", (0, 0, 3 * Wf), (0, 0, Wr))
    add("bump_rear_3g", "3 g vertical bump at the rear contact (3 x static rear load), front static, gravity;"
        " inertia relief", (0, 0, Wf), (0, 0, 3 * Wr))
    add("vertical_3g", "3 g vertical at both contacts (3 g heave, also covers the 1.41 g in-plane load of a"
        " balanced 45-deg lean turn)", (0, 0, 3 * Wf), (0, 0, 3 * Wr))
    # 1 g braking: load transfer; if the rear would go negative (stoppie limit) it is set to zero
    mu = 1.0
    Nf = W * (mp["cg"][0] + mu * h) / L
    Nr = W - Nf
    note = ""
    if Nr < 0:
        Nf, Nr = W, 0.0
        note = " (rear unloads fully: stoppie limit, residual pitch reacted by inertia)"
    add("braking_1g", "1 g braking at 2-up GVW: ideal distribution Fx = -mu Fz per wheel, load transfer with"
        f" CoM height {h * 1e3:.0f} mm{note}", (-mu * Nf, 0, Nf), (-mu * Nr, 0, Nr))
    add("cornering_1g", "1 g lateral at both contact patches (proportional to static axle load), upright"
        " vehicle; lateral + roll inertia relief (conservative vs a balanced leaned turn)",
        (0, Wf, Wf), (0, Wr, Wr))
    # pillion step-on: rider aboard, pillion's full weight x 2 (dynamic) on the left footpeg tip
    mp1 = FR.mass_properties(veh1)
    Fg1, udl1 = gravity(veh1.model)
    P = 2.0 * spec["occupants"]["pillion"]["kg"] * G
    peg = veh1.nid["peg_tip_L"]
    Fp = np.zeros(veh1.model.ndof)
    Fp[6 * peg + 2] = -P
    xp = veh1.model.nodes[peg][0]
    W1 = mp1["mass"] * G
    Ftot = W1 + P
    xc = (W1 * mp1["cg"][0] + P * xp) / Ftot
    Nf1 = Ftot * xc / L
    Nr1 = Ftot - Nf1
    F1 = Fg1 + Fp + contact_loads(veh1, (0, 0, Nf1), (0, 0, Nr1))
    out.append(solve_case(veh1, "pillion_step_on", f"rider aboard; pillion steps on the left footpeg with"
                          f" 2 x body weight ({P:.0f} N) vertical at the peg tip; wheels react the vertical"
                          " load, the roll moment is reacted by roll inertia", F1, udl1, KM1,
                          loads={"peg_N": P, "front": (0, 0, Nf1), "rear": (0, 0, Nr1)}))
    # torsion bench test: clamp the frame at both pivot bracket ends, pure roll couple at the head tube
    ht = [veh2.nid["ht_bot"], veh2.nid["ht_top"]]
    Tq = float(Wf * 1.0 * np.mean(veh2.model.nodes[ht][:, 2]))  # 1 g lateral at the front contact x head height
    Ft = np.zeros(veh2.model.ndof)
    for nd in ht:
        Ft[6 * nd + 3] = Tq / 2
    fixed = np.concatenate([6 * veh2.nid[f"pivot_{s}"] + np.arange(6) for s in "LR"])
    out.append(solve_case(veh2, "torsion", f"bench torsion: frame clamped at the swingarm pivots, {Tq:.0f} Nm"
                          " roll couple at the head tube (= 1 g lateral at the front contact x head height)",
                          Ft, None, KM2, inertia_relief=False, fixed=fixed, loads={"torque_Nm": Tq}))
    return out


# ------------------------------------------------------------------------------------------- summaries
def member_summary(veh: FR.Vehicle, res: CaseResult, gamma: float = 1.5):
    m = veh.model
    rows = []
    for mem, eids in veh.member_elems.items():
        vm = res.stress["vm"][eids].max(1)
        k = int(vm.argmax())
        e = m.elements[eids[k]]
        smax = float(vm[k])
        fy = e.mat.fy
        rows.append({"member": mem, "group": veh.member_meta[mem]["group"], "section": e.sec.name,
                     "material": e.mat.name, "vm_max_MPa": smax / 1e6, "fy_MPa": fy / 1e6,
                     "SF_yield": fy / smax if smax > 0 else np.inf,
                     "pass": bool(smax <= fy / gamma),
                     "at_mm": (0.5 * (m.nodes[e.i] + m.nodes[e.j]) * 1e3).round(0).tolist()})
    rows.sort(key=lambda r: r["SF_yield"])
    return rows


def elastic_deformation(veh: FR.Vehicle, u: np.ndarray, nodes=None):
    """Frame deformation after removing the best-fit rigid motion of the frame nodes (m). Returns per-node
    vectors for ``nodes`` (default frame nodes) and the rigid fit parameters."""
    m = veh.model
    nodes = veh.frame_nodes() if nodes is None else np.asarray(nodes)
    X = m.nodes[nodes]
    U = np.column_stack([u[6 * nodes + k] for k in range(3)])
    c = X.mean(0)
    # u = t + w x (x - c)  ->  linear least squares in (t, w)
    A = np.zeros((3 * len(nodes), 6))
    r = X - c
    for i in range(len(nodes)):
        A[3 * i:3 * i + 3, :3] = np.eye(3)
        rx, ry, rz = r[i]
        A[3 * i:3 * i + 3, 3:] = np.array([[0, rz, -ry], [-rz, 0, rx], [ry, -rx, 0]])
    sol, *_ = np.linalg.lstsq(A, U.ravel(), rcond=None)
    rigid = (A @ sol).reshape(-1, 3)
    return nodes, U - rigid, sol, c


def elastic_field(veh: FR.Vehicle, u: np.ndarray) -> np.ndarray:
    """Whole-model displacement minus the frame's best-fit rigid motion (for rendering), shape (n, 3)."""
    m = veh.model
    _, _, sol, c = elastic_deformation(veh, u)
    t, w = sol[:3], sol[3:]
    U = np.column_stack([u[k::6] for k in range(3)])
    return U - (t + np.cross(w, m.nodes - c))


def deflection_summary(veh: FR.Vehicle, res: CaseResult):
    nodes, d, _, _ = elastic_deformation(veh, res.u)
    mag = np.linalg.norm(d, axis=1)
    k = int(mag.argmax())
    m = veh.model
    out = {"frame_elastic_max_mm": float(mag[k] * 1e3),
           "at_mm": (m.nodes[nodes[k]] * 1e3).round(0).tolist()}
    # head tube relative to the pivots (the wobble/weave-relevant compliance): the rotation difference is free
    # of rigid motion; the translation is taken from the elastic field (best-fit frame rigid motion removed)
    nid = veh.nid
    U = elastic_field(veh, res.u)
    u6 = lambda n: res.u[6 * nid[n]:6 * nid[n] + 6]  # noqa: E731
    piv = 0.5 * (u6("pivot_L") + u6("pivot_R"))
    htm = 0.5 * (u6("ht_bot") + u6("ht_top"))
    rel_t = 0.5 * (U[nid["ht_bot"]] + U[nid["ht_top"]]) - 0.5 * (U[nid["pivot_L"]] + U[nid["pivot_R"]])
    out["head_vs_pivot_mm"] = (rel_t * 1e3).round(3).tolist()
    out["head_vs_pivot_rot_deg"] = np.degrees(htm[3:] - piv[3:]).round(4).tolist()
    if res.name == "torsion":
        out["torsional_stiffness_kNm_per_deg"] = float(res.loads["torque_Nm"] / 1e3 / abs(np.degrees(htm[3] - piv[3])))
    if res.accel is not None:
        a = cg_accel(veh, res.accel)
        out["cg_accel_g"] = (a / G).round(3).tolist()
    # contact-node vertical motion = suspension + tyre compression (absolute)
    return out


# ------------------------------------------------------------------------------------------- modal
GROUP_LABEL = {"frame": "frame", "fork": "fork", "swingarm": "swingarm", "mass": "pack/motor", "occupant": "riders",
               "wheel": "wheels", "ground": "ground", "": "frame"}


def describe_mode(veh: FR.Vehicle, phi: np.ndarray, M) -> str:
    """Heuristic label from kinetic-energy shares by part group and by direction on the frame."""
    m = veh.model
    ke = phi * (M @ phi)
    groups: dict[str, float] = {}
    for nd, g in enumerate(m.node_group):
        lab = GROUP_LABEL.get(g, g)
        groups[lab] = groups.get(lab, 0.0) + ke[6 * nd:6 * nd + 6].sum()
    # wheel masses sit on axle nodes: attribute axle-centre nodes to wheels
    tot = sum(max(v, 0) for v in groups.values()) or 1.0
    share = {k: v / tot for k, v in groups.items() if v / tot > 0.08}
    dom = max(share, key=share.get)
    # direction on frame nodes
    fn = veh.frame_nodes()
    _, d, sol, _ = elastic_deformation(veh, phi, fn)
    rigid_frac = 1 - np.sum(d**2) / max(np.sum(np.column_stack([phi[6 * fn + k] for k in range(3)]) ** 2), 1e-30)
    de = np.sum(d**2, axis=0)  # elastic motion by direction on the frame
    sy = de[1] / max(de.sum(), 1e-30)
    dirn = ("side-view (x-z) bending" if sy < 0.3 else "lateral bending / torsion" if sy > 0.7
            else "mixed side-view + lateral")
    # torsion indicator: correlation of lateral displacement sign with height on the frame
    if rigid_frac > 0.85:
        w = sol[3:]
        t = sol[:3]
        kind = ("pitch" if abs(w[1]) * 0.6 > np.linalg.norm(t) else "roll" if abs(w[0]) * 0.6 > np.linalg.norm(t)
                else "yaw" if abs(w[2]) * 0.6 > np.linalg.norm(t) else ["surge", "sway", "bounce"][int(np.abs(t).argmax())])
        body = f"frame rigid {kind}"
    else:
        # localise on the raw mode shape (elastic modes are already mass-orthogonal to rigid motion; removing a
        # least-squares rigid fit would move the apparent peak)
        U = np.column_stack([phi[k::6] for k in range(3)])
        mags = {}
        for mem, eids in veh.member_elems.items():
            if not veh.member_meta[mem]["frame"]:
                continue
            ns = np.unique([n for e in eids for n in (m.elements[e].i, m.elements[e].j)])
            base = veh.member_meta[mem]["base"]
            mags[base] = max(mags.get(base, 0), np.linalg.norm(U[ns], axis=1).max())
        top = sorted(mags, key=mags.get, reverse=True)[:2]
        body = f"frame {dirn}, largest at {', '.join(top)}"
    parts = ", ".join(f"{k} {100 * v:.0f}%" for k, v in sorted(share.items(), key=lambda t: -t[1]))
    if dom in ("wheels", "fork", "swingarm", "riders", "pack/motor") and share[dom] > 0.5:
        return f"{dom}-dominated ({parts}); {body}"
    return f"{body} (KE: {parts})"


def modal(veh: FR.Vehicle, n=12, fixed=None, skip_rigid=True):
    K, M = veh.model.assemble()
    f, phi = veh.model.solve_modal(n + (6 if (skip_rigid and fixed is None) else 0), fixed=fixed, K=K, M=M)
    rows = []
    for k in range(len(f)):
        if skip_rigid and fixed is None and abs(f[k]) < 0.05:
            continue
        rows.append({"f_Hz": float(f[k]), "description": describe_mode(veh, phi[:, k], M), "index": k})
    return f, phi, rows[:n]
