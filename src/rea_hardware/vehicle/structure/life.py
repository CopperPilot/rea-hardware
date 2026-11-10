"""Phase-1 weld fatigue on the agreed mission, and the peak road-load envelope (D7 humps / D8 potholes) at the tyre
uncertainty corners.

Load channels (per vehicle configuration, solo or 2-up), each a unit load at a contact patch solved with inertia
relief on the beam model:
- front_axial: along the steering axis (what the fork spring / damper / stops pass);
- front_normal: normal to the steering axis in the x-z plane (passes through the fork bushings in bending, unfiltered);
- rear_z: vertical at the rear contact (through the swingarm lever into the shock and the pivot);
- rear_x: longitudinal at the rear contact (straight into the pivot; edge strikes).
Histories come from mission.run_profile (quarter car + rigid-ring envelope). Stress at a hot spot is linear in the
channels: sigma_p(t) = sum_c A[p, c] h_c(t); A comes from joints.HotSpots.

S-N: hot-spot / nominal FAT class per point (joints.py); m = 3 to 1e7 cycles. Two variable-amplitude conventions,
the governing (shorter) life is reported:
- IIW 2016: slope m2 = 22 below the knee at 1e7, Miner sum D = 0.5;
- DNV-RP-C203 (T / D curves in air): slope m2 = 5 below the knee at 1e7, Miner sum D = 1.0.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import rainflow

from . import beam as B
from . import frame as FR
from . import joints as JT
from . import loadcases as LC
from . import mission as MS

G = B.G0
CHANNELS = ("front_axial", "front_normal", "rear_z", "rear_x")
DECIM = 5  # 2 kHz quarter-car -> 400 Hz for rainflow


# ----------------------------------------------------------------------------------------------- unit cases
def _axis_vectors(spec):
    eps = np.radians(spec["geometry"]["rake_deg"])
    a = np.array([-np.sin(eps), 0.0, np.cos(eps)])
    n = np.array([np.cos(eps), 0.0, np.sin(eps)])
    return eps, a, n


def unit_cases(veh: FR.Vehicle, mission: MS.Mission | None = None):
    """Element end-force arrays (n_el x 12) and displacements for the unit channels, the static state, a stop and
    a launch. Returns dict name -> (u, fe)."""
    mission = mission or MS.Mission()
    m = veh.model
    K, M = m.assemble()
    sup = veh.ir_supports()
    _, a, n = _axis_vectors(veh.spec)
    out = {}
    vecs = {"front_axial": (a, None), "front_normal": (n, None), "rear_z": (None, (0, 0, 1.0)),
            "rear_x": (None, (1.0, 0, 0))}
    for name, (fv, rv) in vecs.items():
        F = LC.contact_loads(veh, fv if fv is not None else (0, 0, 0), rv if rv is not None else (0, 0, 0))
        r = m.solve_static(F, inertia_relief=True, ir_supports=sup, K=K, M=M)
        out[name] = (r["u"], m.element_forces(r["u"], r["fe_local"]))
    mp = FR.mass_properties(veh)
    Fg, udl = LC.gravity(m)
    F0 = Fg + LC.contact_loads(veh, (0, 0, mp["Wf"]), (0, 0, mp["Wr"]))
    r0 = m.solve_static(F0, elem_udl=udl, inertia_relief=True, ir_supports=sup, K=K, M=M)
    out["static"] = (r0["u"], m.element_forces(r0["u"], r0["fe_local"]))
    W, L, h = mp["mass"] * G, veh.spec["geometry"]["wheelbase"] * 1e-3, mp["cg"][2]
    bg = mission.braking_g
    Nf = W * (mp["cg"][0] + bg * h) / L
    Nr = W - Nf
    F = Fg + LC.contact_loads(veh, (-bg * Nf, 0, Nf), (-bg * Nr, 0, Nr))
    r = m.solve_static(F, elem_udl=udl, inertia_relief=True, ir_supports=sup, K=K, M=M)
    out["stop"] = (r["u"] - r0["u"], m.element_forces(r["u"], r["fe_local"]) - out["static"][1])
    Fx = mission.launch_motor_Nm * veh.spec.get("motor", {}).get("ratio", 10.0) / (
        veh.spec["geometry"]["rear_tyre_radius"] * 1e-3)
    ax = Fx / (mp["mass"])
    Nr2 = mp["Wr"] + mp["mass"] * ax * h / L
    Nf2 = W - Nr2
    F = Fg + LC.contact_loads(veh, (0, 0, Nf2), (Fx, 0, Nr2))
    r = m.solve_static(F, elem_udl=udl, inertia_relief=True, ir_supports=sup, K=K, M=M)
    out["launch"] = (r["u"] - r0["u"], m.element_forces(r["u"], r["fe_local"]) - out["static"][1])
    return out


def channel_histories(veh: FR.Vehicle, res: dict, pf: MS.AxleParams, pr: MS.AxleParams) -> np.ndarray:
    """(4, T) channel histories (N, increments from static) from a mission.run_profile result."""
    eps, _, _ = _axis_vectors(veh.spec)
    f, r = res["front"], res["rear"]
    Wf = (pf.ms + pf.mu) * G
    fa = f["Fs"] / np.cos(eps)
    fn = f["Ft"] * np.sin(eps) + f["Fx"] * np.cos(eps) - Wf * np.sin(eps)
    return np.vstack([fa, fn, r["Fs"], r["Fx"]])


# ----------------------------------------------------------------------------------------------- S-N
def damage(ranges_mpa: np.ndarray, counts: np.ndarray, fat: float, m2: float) -> float:
    s = np.maximum(np.asarray(ranges_mpa, float), 1e-12)
    N_knee = 1e7
    s_knee = fat * (2e6 / N_knee) ** (1 / 3)
    N = np.where(s >= s_knee, 2e6 * (fat / s) ** 3, N_knee * (s_knee / s) ** m2)
    return float(np.sum(np.asarray(counts) / N))


def _reversals(x: np.ndarray) -> np.ndarray:
    x = x[np.r_[True, np.diff(x) != 0]]
    if len(x) < 3:
        return x
    d = np.diff(x)
    keep = np.r_[True, d[1:] * d[:-1] < 0, True]
    return x[keep]


def _cycles(sig_mpa: np.ndarray):
    rv = _reversals(sig_mpa)
    if len(rv) < 3:
        return np.zeros(0), np.zeros(0)
    cyc = np.array([(r, c) for r, c in rainflow.count_cycles(rv)])
    return cyc[:, 0], cyc[:, 1]


_PIECES = None


def _init_worker(pieces):
    global _PIECES
    _PIECES = pieces


def _point_damage(args):
    """Worker: damage per km (IIW, DNV) for one point over all pieces and tyre combos of one configuration."""
    coeff, fat, stop_range = args
    out = {}
    for combo, plist in _PIECES.items():
        d_iiw = d_dnv = 0.0
        by_src = {}
        for label, weight, H in plist:
            sig = (coeff @ H) / 1e6
            r, c = _cycles(sig)
            if len(r) == 0:
                continue
            di = weight * damage(r, c, fat, 22.0)
            dd = weight * damage(r, c, fat, 5.0)
            d_iiw += di
            d_dnv += dd
            src = label.split("_")[0]
            by_src[src] = by_src.get(src, 0.0) + dd
        if stop_range[0] > 0:
            di = damage(np.array([stop_range[1]]), np.array([stop_range[0]]), fat, 22.0)
            dd = damage(np.array([stop_range[1]]), np.array([stop_range[0]]), fat, 5.0)
            d_iiw += di
            d_dnv += dd
            by_src["stops"] = by_src.get("stops", 0.0) + dd
        out[combo] = (d_iiw, d_dnv, by_src)
    return out


# ----------------------------------------------------------------------------------------------- runner
TYRE_COMBOS = {"nominal": (1.0, 1.0), "soft": (0.75, 0.75), "stiff": (1.25, 1.25), "soft_f_stiff_r": (0.75, 1.25),
               "stiff_f_soft_r": (1.25, 0.75)}


def config_vehicle(spec, config):
    return FR.build_vehicle(spec, occupants=("rider",) if config == "solo" else ("rider", "pillion"))


def mission_histories(veh: FR.Vehicle, config: str, mission: MS.Mission, log=print):
    """Channel histories for every mission piece, realisation and tyre scale. Returns
    {combo: [(label, weight per km, H (4 x T))]} at 400 Hz, plus event histories at 2 kHz for the peak envelope."""
    L = veh.spec["geometry"]["wheelbase"] * 1e-3
    scales = sorted({s for c in TYRE_COMBOS.values() for s in c})
    per_scale = {}  # scale -> list of (label, weight, front(2 x T), rear(2 x T), full-rate H)
    for s in scales:
        pf, pr = MS.axle_set(veh, config, s, s)
        lst = []
        for real in range(mission.realisations):
            for label, w, x, z, v in MS.mission_pieces(veh.spec, mission, seed=real):
                if real > 0 and not label.startswith("road"):
                    continue  # discrete events are deterministic
                res = MS.run_profile(x, z, v, pf, pr, L, mission.dt)
                H = channel_histories(veh, res, pf, pr)
                ww = w / mission.realisations if label.startswith("road") else w
                lst.append((label, ww, H, res, (pf, pr)))
        per_scale[s] = lst
    pieces = {}
    for combo, (sf, sr) in TYRE_COMBOS.items():
        plist = []
        for (label, w, Hf, _, _), (_, _, Hr, _, _) in zip(per_scale[sf], per_scale[sr], strict=True):
            H = np.vstack([Hf[:2], Hr[2:]])[:, ::DECIM]
            plist.append((label, w, H))
        pieces[combo] = plist
    return pieces, per_scale


def run_life(spec: dict, mission: MS.Mission | None = None, top_global: int = 400, per_weld: int = 3, log=print,
             workers: int | None = None):
    mission = mission or MS.Mission()
    results = {"configs": {}, "mission": mission.as_dict()}
    point_D = {}  # point index -> combo -> [d_iiw, d_dnv, by_src]
    hs = None
    for config, share in mission.configs.items():
        veh = config_vehicle(spec, config)
        joints = JT.frame_joints(veh)
        hs_c = JT.build_hotspots(veh, joints)
        if hs is None:
            hs, joints0 = hs_c, joints
        Hm = hs_c.matrix(len(veh.model.elements))
        uc = unit_cases(veh, mission)
        A = np.column_stack([Hm @ uc[c][1].ravel() for c in CHANNELS])  # (P, 4) Pa per N
        s_stop = Hm @ uc["stop"][1].ravel()
        s_launch = Hm @ uc["launch"][1].ravel()
        stop_rng = np.abs(s_stop - s_launch) / 1e6
        log(f"  {config}: {len(hs_c.labels)} hot-spot points on {sum(len(j.braces) for j in joints)} welds; "
            "simulating the mission ...")
        pieces, per_scale = mission_histories(veh, config, mission, log)
        fat = np.array([lab["fat"] for lab in hs_c.labels])
        # proxy damage (m = 3 on peak-to-peak of each piece + RMS for roads) to pick the points worth rainflow
        prox = np.zeros(len(fat))
        for label, w, H in pieces["stiff"] + pieces["nominal"]:
            S = A @ H / 1e6
            if label.startswith("road"):
                rms = S.std(1)
                ncyc = H.shape[1] / 400.0 * 8.0  # ~8 cycles/s
                prox += w * ncyc * (2.8 * rms / fat) ** 3
            else:
                prox += w * ((S.max(1) - S.min(1)) / fat) ** 3
        prox += mission.stops_per_km * (stop_rng / fat) ** 3
        sel = set(np.argsort(prox)[::-1][:top_global].tolist())
        by_weld = {}
        for p, lab in enumerate(hs_c.labels):
            by_weld.setdefault(lab["weld_id"], []).append(p)
        for _, ps in by_weld.items():
            ps = sorted(ps, key=lambda p: -prox[p])
            sel.update(ps[:per_weld])
        sel = sorted(sel)
        args = [(A[p], fat[p], (mission.stops_per_km, stop_rng[p])) for p in sel]
        nw = workers or max(1, min(22, (os.cpu_count() or 2) - 2))
        with ProcessPoolExecutor(nw, initializer=_init_worker, initargs=(pieces,)) as ex:
            res = list(ex.map(_point_damage, args, chunksize=4))
        for p, r in zip(sel, res, strict=True):
            d = point_D.setdefault(p, {})
            for combo, (di, dd, src) in r.items():
                cur = d.setdefault(combo, [0.0, 0.0, {}])
                cur[0] += share * di
                cur[1] += share * dd
                for k, v in src.items():
                    cur[2][f"{config}:{k}"] = cur[2].get(f"{config}:{k}", 0.0) + share * v
        # peak envelope bookkeeping
        results["configs"][config] = {"share": share, "n_points": len(hs_c.labels), "evaluated": len(sel),
                                      "unit": uc, "per_scale": per_scale, "veh": veh, "A": A}
    # lives per point
    pts = []
    for p, d in point_D.items():
        row = dict(hs.labels[p])
        row["index"] = p
        lives = {}
        for combo, (di, dd, src) in d.items():
            li = mission.D_allow_iiw / di if di > 0 else np.inf
            ld = mission.D_allow_dnv / dd if dd > 0 else np.inf
            lives[combo] = {"life_km": float(min(li, ld)), "life_iiw_km": float(li), "life_dnv_km": float(ld),
                            "share_dnv": {k: float(v / dd) for k, v in src.items()} if dd > 0 else {}}
        row["lives"] = lives
        row["life_nominal_km"] = lives["nominal"]["life_km"]
        worst = min(lives, key=lambda c: lives[c]["life_km"])
        row["life_worst_km"] = lives[worst]["life_km"]
        row["worst_combo"] = worst
        pts.append(row)
    pts.sort(key=lambda r: r["life_worst_km"])
    # per weld (worst point)
    welds = {}
    for r in pts:
        w = welds.get(r["weld_id"])
        if w is None or r["life_worst_km"] < w["life_worst_km"]:
            welds[r["weld_id"]] = r
    results["points"] = pts
    results["welds"] = sorted(welds.values(), key=lambda r: r["life_worst_km"])
    results["joints"] = joints0
    results["hotspots"] = hs
    return results


# ----------------------------------------------------------------------------------------------- peak envelope
def _section_groups(m, elems):
    groups = {}
    for e in elems:
        groups.setdefault(id(m.elements[e].sec), []).append(e)
    return groups


def vm_elements(m, elems, internal: np.ndarray) -> np.ndarray:
    """Max von Mises (Pa) at both ends of ``elems`` for internal forces (len(elems), 2, 6) -> (len(elems), 2)."""
    out = np.zeros((len(elems), 2))
    pos = {e: k for k, e in enumerate(elems)}
    for _, es in _section_groups(m, elems).items():
        sec = m.elements[es[0]].sec
        pts = sec.perimeter_points()
        idx = [pos[e] for e in es]
        f = internal[idx]  # (g, 2, 6)
        N, Vy, Vz, Tq, My, Mz = (f[..., k][..., None] for k in range(6))
        sig = N / sec.A + My * pts[:, 1] / sec.Iy - Mz * pts[:, 0] / sec.Iz
        if sec.kind == "circ_tube":  # vectorised Section.shear_stress
            od, t = sec.dims
            th = np.arctan2(pts[:, 1], pts[:, 0])
            tau = Tq * (od / 2) / sec.J + (-Vy * np.sin(th) + Vz * np.cos(th)) / (np.pi * (od - t) / 2 * t)
        else:
            tau = np.zeros_like(sig)
            for a in range(f.shape[0]):
                for b in range(2):
                    tau[a, b] = sec.shear_stress(pts, f[a, b, 1], f[a, b, 2], f[a, b, 3])
        out[idx] = np.sqrt(sig**2 + 3 * tau**2).max(-1)
    return out


def internal_from_fe(fe: np.ndarray, elems) -> np.ndarray:
    f = fe[elems].reshape(len(elems), 2, 6).copy()
    f[:, 0, :] *= -1.0
    return f


def peak_envelope(life_res: dict, gamma: float = 1.5, log=print):
    """Min SF on yield over the D7 hump and D8 pothole histories, every tyre corner, both configurations.

    Candidate instants per run: extremes of each channel and of the suspension force. Returns rows per instant with
    the frame min SF, sorted; bottomed-suspension instants are flagged (abuse, judged at SF >= 1.0)."""
    rows = []
    best = {}
    for config, cr in life_res["configs"].items():
        veh = cr["veh"]
        m = veh.model
        elems = veh.frame_elements
        uc = cr["unit"]
        Ifr = {c: internal_from_fe(uc[c][1], elems) for c in (*CHANNELS, "static")}
        fy = np.array([m.elements[e].mat.fy for e in elems])
        for s, lst in cr["per_scale"].items():
            for label, _, H, res, (pf, pr) in lst:
                if label.startswith("road"):
                    continue
                ks = set()
                for c in range(4):
                    ks.add(int(H[c].argmax()))
                    ks.add(int(H[c].argmin()))
                for k in sorted(ks):
                    internal = Ifr["static"] + sum(H[c, k] * Ifr[ch] for c, ch in enumerate(CHANNELS))
                    vm = vm_elements(m, elems, internal).max(1)
                    sf = fy / np.maximum(vm, 1.0)
                    j = int(sf.argmin())
                    xf, xr = res["front"]["x"][k], res["rear"]["x"][k]
                    bott = bool(xf > pf.travel - 1e-4 or xr > pr.travel - 1e-4)
                    row = {"config": config, "event": label, "tyre_scale": s, "t_s": k * (1 / 2000.0),
                           "channels_N": H[:, k].tolist(), "min_SF": float(sf[j]),
                           "member": m.elements[elems[j]].member, "bottomed": bott,
                           "front_travel_used": float(xf / pf.travel), "rear_travel_used": float(xr / pr.travel)}
                    rows.append(row)
                    key = ("abuse" if bott else "peak")
                    if key not in best or row["min_SF"] < best[key][0]["min_SF"]:
                        best[key] = (row, config, H[:, k].copy())
    rows.sort(key=lambda r: r["min_SF"])
    return rows, best


def case_from_channels(veh: FR.Vehicle, uc: dict, h: np.ndarray, name: str, description: str):
    """A LC.CaseResult for static + sum h_c * unit_c (for rendering and member summaries)."""
    m = veh.model
    u = uc["static"][0] + sum(h[c] * uc[ch][0] for c, ch in enumerate(CHANNELS))
    fe = uc["static"][1] + sum(h[c] * uc[ch][1] for c, ch in enumerate(CHANNELS))
    ne = len(m.elements)
    internal = internal_from_fe(fe, list(range(ne)))
    vm = vm_elements(m, list(range(ne)), internal)
    st = {"vm": vm, "internal": internal}
    _, a, n = _axis_vectors(veh.spec)
    front = (h[0] * a + h[1] * n).tolist()
    rear = [h[3], 0.0, h[2]]
    mp = FR.mass_properties(veh)
    loads = {"front": (np.array(front) + np.array([0, 0, mp["Wf"]])).tolist(),
             "rear": (np.array(rear) + np.array([0, 0, mp["Wr"]])).tolist()}
    return LC.CaseResult(name, description, u, st, None, {}, np.zeros(m.ndof), loads)
