"""Weld joints of the frame: topology, hot-spot stress concentration factors and the hot-spot stress operator.

Joint topology (from the beam model): every frame node where two or more frame members meet is a joint. The chord
is the member that runs through the node (largest OD if several); every member that ends at the node is a brace
welded onto it (fish-mouth / coped end for a tube, fillet-welded root for a plate). Bends are parent-metal hot spots.

Hot-spot stresses at tube-to-tube welds (the method of DNV-RP-C203 "Fatigue design of offshore steel structures",
section 3.3 and Appendix B, and IIW 2016 "Recommendations for fatigue design of welded joints and components",
Hobbacher, section 3.3 "structural hot-spot stress"):
- brace nominal stresses at the joint: axial sigma_x, in-plane bending sigma_my, out-of-plane bending sigma_mz (from
  the beam model's member end forces);
- Efthymiou parametric SCFs for simple T/Y joints (Efthymiou 1988, as tabulated in DNV-RP-C203 Table B-1): axial
  (crown and saddle), in-plane bending (crown), out-of-plane bending (saddle), on the chord side and on the brace side;
- superposition round the intersection at 8 points (DNV-RP-C203 eq. 3.3.1-3.3.8):
  sigma(psi) = SCF_ax(psi) sigma_x + SCF_ipb cos(psi) sigma_my + SCF_opb sin(psi) sigma_mz, with
  SCF_ax(psi) = SCF_crown cos^2 + SCF_saddle sin^2 (the 45-degree points get the mean, as in DNV);
- on the chord side the chord's own nominal stress (axial + bending, from the beam model) at the matching chord surface
  point is added with SCF 1.0;
- the alpha (chord length) terms of the crown formulas are set to zero (alpha = 12): they represent the chord's beam
  bending under the brace load, which the beam model already carries explicitly;
- parameters are clamped to the formulas' validity range (8 <= gamma <= 32, 0.2 <= beta <= 1, 0.2 <= tau <= 1,
  20 deg <= theta <= 90 deg). Thin frame tubes have gamma < 8; clamping up to 8 is conservative (SCFs grow with
  gamma). A floor of 1.5 is applied to every SCF (DNV-RP-C203 practice for tubular joints).

Classes (S-N curves at 2e6 cycles):
- tube-to-tube fillet-welded joints: structural hot-spot stress, FAT 90 (IIW 2016 Table 3.3: load-carrying fillet
  welds; equal to the DNV-RP-C203 T curve in air: log a = 12.164, m = 3). The frame is e-coated and powder coated,
  so the in-air curve applies.
- plate lugs / gussets welded to tubes: nominal stress, FAT 71 (IIW 2016 Table 4.1, transverse load-carrying
  full-penetration T-joint / gusset on a tube; toe), on the lug root stress and on the tube's nominal stress.
- gusseted nodes (crotch gusset plates welded to both tubes, spec['gussets']): the plate carries the brace load into
  the chord over its length, so the unreinforced-joint SCFs no longer apply; brace and chord are checked on their
  nominal stress at the node with FAT 63 (IIW 2016 Table 4.1, longitudinal attachment on the surface, l <= 300 mm,
  toe at the gusset end). A shell-FE hot-spot check of these nodes is the follow-up.
- bends (no weld): nominal bending x ASME B31.3 in-plane SIF (i = 0.9 / h^(2/3)) on FAT 125 (IIW longitudinal
  automatic seam weld: ERW tube seam may sit at the bend).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import frame as FR

FAT_TUBE_HS = 90.0
FAT_PLATE = 71.0
FAT_BEND = 125.0
FAT_GUSSET = 63.0
SCF_MIN = 1.5
ALPHA = 12.0
PSI = np.radians(np.arange(8) * 45.0)


# ----------------------------------------------------------------------------------------------- SCFs
def efthymiou_ty(beta: float, gamma: float, tau: float, theta_deg: float, alpha: float = ALPHA) -> dict:
    """Efthymiou SCFs for a simple T/Y joint, chord ends fixed (DNV-RP-C203 Table B-1, eqs. 1-4, 7-10).
    Returns dict with chord / brace SCFs for axial (crown, saddle), IPB (crown) and OPB (saddle), and the clamped
    parameters actually used."""
    b = float(np.clip(beta, 0.2, 1.0))
    g = float(np.clip(gamma, 8.0, 32.0))
    t = float(np.clip(tau, 0.2, 1.0))
    th = float(np.clip(theta_deg, 20.0, 90.0))
    s = np.sin(np.radians(th))
    a = float(np.clip(alpha, 4.0, 40.0))
    ch_saddle_ax = g * t**1.1 * (1.11 - 3 * (b - 0.52) ** 2) * s**1.6
    ch_crown_ax = g**0.2 * t * (2.65 + 5 * (b - 0.65) ** 2) + t * b * (0.25 * a - 3) * s
    br_saddle_ax = 1.3 + g * t**0.52 * a**0.1 * (0.187 - 1.25 * b**1.1 * (b - 0.96)) * s ** (2.7 - 0.01 * a)
    br_crown_ax = 3 + g**1.2 * (0.12 * np.exp(-4 * b) + 0.011 * b * b - 0.045) + b * t * (0.1 * a - 1.2)
    ch_ipb = 1.45 * b * t**0.85 * g ** (1 - 0.68 * b) * s**0.7
    br_ipb = 1 + 0.65 * b * t**0.4 * g ** (1.09 - 0.77 * b) * s ** (0.06 * g - 1.16)
    ch_opb = g * t * b * (1.7 - 1.05 * b**3) * s**1.6
    br_opb = t**-0.54 * g**-0.05 * (0.99 - 0.47 * b + 0.08 * b**4) * ch_opb
    raw = {"chord": {"ax_crown": ch_crown_ax, "ax_saddle": ch_saddle_ax, "ipb": ch_ipb, "opb": ch_opb},
           "brace": {"ax_crown": br_crown_ax, "ax_saddle": br_saddle_ax, "ipb": br_ipb, "opb": br_opb}}
    out = {side: {k: float(max(SCF_MIN, v)) for k, v in d.items()} for side, d in raw.items()}
    out["params"] = {"beta": b, "gamma": g, "tau": t, "theta_deg": th, "alpha": a,
                     "raw": {"beta": beta, "gamma": gamma, "tau": tau, "theta_deg": theta_deg},
                     "clamped": bool(abs(b - beta) > 1e-9 or abs(g - gamma) > 1e-9 or abs(t - tau) > 1e-9
                                     or abs(th - theta_deg) > 1e-9)}
    return out


# ----------------------------------------------------------------------------------------------- topology
@dataclass
class Brace:
    joint: int  # node id
    member: str  # brace member name
    elem: int  # brace element at the node
    end: int  # which end of that element is at the node
    chord: str | None
    chord_elems: list = field(default_factory=list)  # [(elem, end)] chord element ends at the node
    kind: str = "tube"  # tube | plate | mitre | gusset
    toe_mm: float = 0.0  # gusseted: the weld toe (gusset end) sits this far from the node along each tube
    theta_deg: float = 90.0
    scf: dict | None = None
    fat: float = FAT_TUBE_HS
    weld_id: str = ""


@dataclass
class Joint:
    node: int
    xyz_mm: list
    members: list
    chord: str | None
    braces: list
    jid: str = ""


def _member_nodes(veh: FR.Vehicle, mem: str):
    m = veh.model
    eids = veh.member_elems[mem]
    ends = (m.elements[eids[0]].i, m.elements[eids[-1]].j)
    allnodes = {n for e in eids for n in (m.elements[e].i, m.elements[e].j)}
    return ends, allnodes


def _sec_od(sec):
    return sec.dims[0] if sec.kind in ("circ_tube", "circ_solid") else max(sec.dims[0], sec.dims[1])


def frame_joints(veh: FR.Vehicle) -> list[Joint]:
    m = veh.model
    frame_members = [k for k, v in veh.member_meta.items() if v["frame"]]
    at_node: dict[int, list] = {}
    info = {}
    for mem in frame_members:
        ends, allnodes = _member_nodes(veh, mem)
        info[mem] = (ends, allnodes)
        for nd in allnodes:
            at_node.setdefault(nd, []).append(mem)
    joints = []
    for nd, mems in sorted(at_node.items()):
        if len(mems) < 2:
            continue
        sec = {mm: m.elements[veh.member_elems[mm][0]].sec for mm in mems}
        through = [mm for mm in mems if nd not in info[mm][0]]
        tubes = [mm for mm in mems if sec[mm].kind in ("circ_tube", "rect_tube")]
        if through:
            chord = max(through, key=lambda mm: (sec[mm].kind != "rect_solid", _sec_od(sec[mm])))
        elif tubes:
            chord = max(tubes, key=lambda mm: _sec_od(sec[mm]))
        else:
            chord = max(mems, key=lambda mm: _sec_od(sec[mm]))
        braces = []
        chord_elems = [(e, 0 if m.elements[e].i == nd else 1) for e in veh.member_elems[chord]
                       if nd in (m.elements[e].i, m.elements[e].j)]
        for mm in mems:
            if mm == chord:
                continue
            ends_here = [(e, 0 if m.elements[e].i == nd else 1) for e in veh.member_elems[mm]
                         if nd in (m.elements[e].i, m.elements[e].j)]
            for e, end in ends_here:  # a second through member: one brace per side
                braces.append(Brace(nd, mm, e, end, chord, chord_elems))
        joints.append(Joint(nd, (m.nodes[nd] * 1e3).round(1).tolist(), mems, chord, braces))
    gus = gusseted_members(veh)
    for k, j in enumerate(joints):
        j.jid = f"J{k + 1:02d}"
        for b_i, b in enumerate(j.braces):
            b.weld_id = f"{j.jid}{chr(ord('a') + b_i)}"
            _classify(veh, b)
            g, leg = gus.get(j.node, (set(), 0.0))
            if b.kind in ("tube", "mitre") and veh.member_meta[b.member]["base"] in g and \
                    veh.member_meta[b.chord]["base"] in g:
                b.kind = "gusset"
                b.fat = FAT_GUSSET
                b.toe_mm = leg
    return joints


def gusseted_members(veh: FR.Vehicle) -> dict[int, tuple]:
    """node id -> (base names of the members joined by crotch gusset plates there, gusset leg mm)."""
    out: dict[int, tuple] = {}
    for g in veh.spec.get("gussets", []) or []:
        names = [f"{g['node']}_L", f"{g['node']}_R"] if g.get("mirror") else [g["node"]]
        leg = float(np.min(np.atleast_1d(g.get("leg", 0.0))))
        for nm in names:
            if nm in veh.nid:
                cur = out.setdefault(veh.nid[nm], (set(), leg))
                cur[0].update(g["between"])
                out[veh.nid[nm]] = (cur[0], min(cur[1], leg))
    return out


def walk(veh: FR.Vehicle, member: str, node: int, first_elem: int, dist_mm: float):
    """(element, end) on ``member`` about ``dist_mm`` from ``node`` along the tube, starting with ``first_elem``
    (an element at the node). Returns the element end nearest to that distance."""
    m = veh.model
    eids = veh.member_elems[member]
    k = eids.index(first_elem)
    step = 1 if m.elements[first_elem].i == node else -1
    cur, acc = node, 0.0
    best = (first_elem, 0 if m.elements[first_elem].i == node else 1)
    while 0 <= k < len(eids):
        el = m.elements[eids[k]]
        nxt = el.j if el.i == cur else el.i
        if nxt == cur or cur not in (el.i, el.j):
            break
        acc += np.linalg.norm(m.nodes[nxt] - m.nodes[cur]) * 1e3
        best = (eids[k], 1 if el.j == nxt else 0)
        if acc >= dist_mm:
            break
        cur = nxt
        k += step
    return best


def _axis(m, e, from_node):
    el = m.elements[e]
    a, b = (el.i, el.j) if el.i == from_node else (el.j, el.i)
    d = m.nodes[b] - m.nodes[a]
    return d / np.linalg.norm(d)


def _classify(veh: FR.Vehicle, br: Brace):
    m = veh.model
    bsec = m.elements[br.elem].sec
    if br.chord is None or not br.chord_elems:
        br.kind = "free"
        return
    csec = m.elements[br.chord_elems[0][0]].sec
    bvec = _axis(m, br.elem, br.joint)
    cvec = _axis(m, br.chord_elems[0][0], br.joint)
    cosang = abs(float(bvec @ cvec))
    br.theta_deg = float(np.degrees(np.arccos(np.clip(cosang, 0, 1))))
    if bsec.kind == "rect_solid" or csec.kind != "circ_tube":
        br.kind = "plate"
        br.fat = FAT_PLATE
        return
    if bsec.kind != "circ_tube":
        br.kind = "plate"
        br.fat = FAT_PLATE
        return
    D, T = csec.dims
    d, t = bsec.dims
    if br.theta_deg < 15.0:
        br.kind = "mitre"  # (near-)collinear end-to-end joint: no Efthymiou formula
    br.scf = efthymiou_ty(d / D, D / (2 * T), t / T, max(br.theta_deg, 20.0))
    br.fat = FAT_TUBE_HS


# ----------------------------------------------------------------------------------------------- operator
@dataclass
class HotSpots:
    """Linear operator: hot-spot stress (Pa) at every point = rows of a sparse-ish map from element end forces.

    For a set of element end-force arrays (one per load case / channel), stresses() returns (n_points, n_cases).
    """
    labels: list  # per point: dict(weld_id, member, chord, side, psi_deg, kind, fat, joint, xyz_mm)
    terms: list  # per point: list of (elem, end, coeff6) ; stress = sum coeff6 . internal(elem, end)

    def stresses(self, fe_list) -> np.ndarray:
        out = np.zeros((len(self.labels), len(fe_list)))
        for c, fe in enumerate(fe_list):
            for p, terms in enumerate(self.terms):
                s = 0.0
                for e, end, coeff in terms:
                    sgn = -1.0 if end == 0 else 1.0
                    s += sgn * float(coeff @ fe[e, 6 * end:6 * end + 6])
                out[p, c] = s
        return out

    def matrix(self, n_elem: int):
        """Dense (n_points x 12 n_elem) map from the flattened element end-force array (fe.ravel())."""
        import scipy.sparse as sp

        rows, cols, vals = [], [], []
        for p, terms in enumerate(self.terms):
            for e, end, coeff in terms:
                sgn = -1.0 if end == 0 else 1.0
                for k in range(6):
                    if coeff[k] != 0.0:
                        rows.append(p)
                        cols.append(12 * e + 6 * end + k)
                        vals.append(sgn * coeff[k])
        return sp.csr_matrix((vals, (rows, cols)), shape=(len(self.terms), 12 * n_elem))


def _stress_coeff(m, e, u_dir):
    """coeff6 so that sigma = coeff6 . (N, Vy, Vz, T, My, Mz) at the outer fibre in direction u_dir."""
    el = m.elements[e]
    R, _ = m._elem_data(el)
    sec = el.sec
    ul = R @ u_dir
    if sec.kind in ("circ_tube", "circ_solid"):
        r = sec.dims[0] / 2
        nrm = np.hypot(ul[1], ul[2]) or 1.0
        y, z = r * ul[1] / nrm, r * ul[2] / nrm
    else:
        y = np.sign(ul[1]) * sec.dims[0] / 2 if abs(ul[1]) > 1e-9 else 0.0
        z = np.sign(ul[2]) * sec.dims[1] / 2 if abs(ul[2]) > 1e-9 else 0.0
    return np.array([1 / sec.A, 0, 0, 0, z / sec.Iy, -y / sec.Iz])


def build_hotspots(veh: FR.Vehicle, joints: list[Joint], include_bends: bool = True) -> HotSpots:
    m = veh.model
    labels, terms = [], []
    for j in joints:
        for br in j.braces:
            if br.kind == "free":
                continue
            bvec = _axis(m, br.elem, br.joint)
            cvec = _axis(m, br.chord_elems[0][0], br.joint)
            npl = np.cross(cvec, bvec)
            if np.linalg.norm(npl) < 1e-6:  # collinear: any perpendicular
                npl = np.cross(bvec, [0, 0, 1.0]) if abs(bvec[2]) < 0.9 else np.cross(bvec, [1.0, 0, 0])
            npl /= np.linalg.norm(npl)
            eip = np.cross(npl, bvec)
            eip /= np.linalg.norm(eip)
            # chord-surface direction facing the brace
            dc = bvec - (bvec @ cvec) * cvec
            dc = dc / np.linalg.norm(dc) if np.linalg.norm(dc) > 1e-6 else eip
            base = {"weld_id": br.weld_id, "joint": j.jid, "member": br.member, "chord": br.chord, "kind": br.kind,
                    "fat": br.fat, "xyz_mm": j.xyz_mm, "theta_deg": br.theta_deg}
            if br.kind in ("tube", "mitre"):
                scf = br.scf
                beta = scf["params"]["beta"]
                for side in ("brace", "chord"):
                    S = scf[side]
                    for psi in PSI:
                        cps, sps = np.cos(psi), np.sin(psi)
                        sax = S["ax_crown"] * cps**2 + S["ax_saddle"] * sps**2
                        # brace nominal pieces: axial, in-plane bending (at e_ip), out-of-plane bending (at n_p)
                        c_ax = np.array([1 / m.elements[br.elem].sec.A, 0, 0, 0, 0, 0])
                        c_ip = _stress_coeff(m, br.elem, eip) - c_ax
                        c_op = _stress_coeff(m, br.elem, npl) - c_ax
                        coeff = sax * c_ax + S["ipb"] * cps * c_ip + S["opb"] * sps * c_op
                        if side == "brace":
                            labels.append({**base, "side": "brace", "psi_deg": float(np.degrees(psi))})
                            terms.append([(br.elem, br.end, coeff)])
                        else:
                            phi = np.arcsin(min(beta * abs(sps), 0.999)) * np.sign(sps)
                            udir = np.cos(phi) * dc + np.sin(phi) * npl
                            for ce, cend in br.chord_elems:
                                labels.append({**base, "side": f"chord@{ce}", "psi_deg": float(np.degrees(psi))})
                                terms.append([(br.elem, br.end, coeff), (ce, cend, _stress_coeff(m, ce, udir))])
            else:  # plate lug (root) / gusseted node (at the gusset toe): nominal stresses on brace and tube
                be, bend = br.elem, br.end
                chord_ends = list(br.chord_elems)
                if br.kind == "gusset" and br.toe_mm > 0:
                    be, bend = walk(veh, br.member, br.joint, br.elem, br.toe_mm)
                    chord_ends = [walk(veh, br.chord, br.joint, ce, br.toe_mm) for ce, _ in br.chord_elems]
                    base["toe_mm"] = br.toe_mm
                R, _ = m._elem_data(m.elements[be])
                for k in range(8):
                    psi = k * np.pi / 4
                    ud = np.cos(psi) * R[1] + np.sin(psi) * R[2]
                    labels.append({**base, "side": "brace", "psi_deg": float(np.degrees(psi))})
                    terms.append([(be, bend, _stress_coeff(m, be, ud))])
                for ce, cend in chord_ends:
                    Rc, _ = m._elem_data(m.elements[ce])
                    for k in range(8):
                        psi = k * np.pi / 4
                        ud = np.cos(psi) * Rc[1] + np.sin(psi) * Rc[2]
                        labels.append({**base, "side": f"chord@{ce}", "psi_deg": float(np.degrees(psi))})
                        terms.append([(ce, cend, _stress_coeff(m, ce, ud))])
    if include_bends:
        for mem, meta in veh.member_meta.items():
            if not meta["frame"] or not meta.get("bends"):
                continue
            for b in meta["bends"]:
                # arc elements of this bend: those with kflex == b['kflex'] whose midpoints lie on the arc
                vip = np.asarray(b["vip_mm"]) * 1e-3
                arc = [e for e in veh.member_elems[mem] if m.elements[e].kflex > 1.0 + 1e-9
                       and np.linalg.norm(0.5 * (m.nodes[m.elements[e].i] + m.nodes[m.elements[e].j]) - vip)
                       < (b["tangent_mm"] + b["clr_mm"]) * 1e-3]
                if not arc:
                    arc = [e for e in veh.member_elems[mem]
                           if np.linalg.norm(0.5 * (m.nodes[m.elements[e].i] + m.nodes[m.elements[e].j]) - vip)
                           < (b["tangent_mm"] + 0.5 * b["clr_mm"]) * 1e-3]
                e = arc[len(arc) // 2]
                R, _ = m._elem_data(m.elements[e])
                for k in range(8):
                    psi = k * np.pi / 4
                    ud = np.cos(psi) * R[1] + np.sin(psi) * R[2]
                    c = _stress_coeff(m, e, ud)
                    c[4:] *= b["sif"]
                    labels.append({"weld_id": f"B-{mem}-{b['vertex'] or b['index']}", "joint": "bend", "member": mem,
                                   "chord": None, "kind": "bend", "fat": FAT_BEND, "side": "parent",
                                   "psi_deg": float(np.degrees(psi)),
                                   "xyz_mm": (0.5 * (m.nodes[m.elements[e].i] + m.nodes[m.elements[e].j]) * 1e3)
                                   .round(1).tolist(), "theta_deg": b["angle_deg"]})
                    terms.append([(e, 0, c)])
    return HotSpots(labels, terms)
