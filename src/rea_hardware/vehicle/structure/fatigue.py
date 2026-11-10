"""Weld fatigue of the frame on a synthetic road-load history (phase 0).

Pipeline:
1. ISO 8608 single-track road profiles (classes B / C / D) + discrete events (IRC:99 speed humps, potholes).
2. Front and rear quarter-car models (sprung / unsprung, linear spring + damper, bump stop, tyre lift-off)
   give the dynamic tyre force increments dFf(t), dFr(t) at each contact patch. The rear sees the front's road
   delayed by wheelbase / speed. Pitch coupling between the axles is ignored.
3. Frame stress at every weld hot spot (element ends at frame junctions, 24 points round each tube) is a
   linear combination sigma(t) = a * dFf(t) + b * dFr(t) of two unit inertia-relief load cases (quasi-static:
   the history's content is well below the frame's first elastic mode). Braking events add 0 -> peak cycles
   from the scaled 1 g braking case.
4. Rainflow counting (``rainflow`` package) of the normal-stress history at each point, IIW S-N curve
   (FAT class at 2e6 cycles, m = 3 down to the knee at 1e7 cycles, m = 22 below, as recommended by IIW 2016 for
   variable amplitude), Palmgren-Miner damage per km; life = D_allow / D_per_km with IIW's D_allow = 0.5.

Assumptions are collected in MISSION and reported with the result.
"""

from __future__ import annotations

import numpy as np
import rainflow

from . import beam as B
from . import frame as FR
from . import loadcases as LC

G = B.G0

# ISO 8608 Table: geometric mean Gd(n0) [m^3] at n0 = 0.1 cycle/m, waviness w = 2
ISO8608_GD = {"A": 16e-6, "B": 64e-6, "C": 256e-6, "D": 1024e-6, "E": 4096e-6}

MISSION = {
    "description": "2-up GVW throughout; Indian urban/peri-urban mix per km",
    "segments": [  # (road class, length m, speed km/h)
        ("B", 500.0, 40.0),
        ("C", 350.0, 35.0),
        ("D", 150.0, 25.0),
    ],
    "humps_per_km": 3,  # IRC:99 hump: 3.7 m chord, 100 mm high, at 20 km/h
    "hump_speed_kmh": 20.0,
    "potholes_per_km": 1,  # 500 mm long x 100 mm deep (with rounded edges) at 30 km/h
    "pothole_speed_kmh": 30.0,
    "brakings_per_km": 4,  # stops at 0.5 g
    "braking_g": 0.5,
    "realisations": 3,  # independent road realisations averaged
    "D_allow": 0.5,  # IIW recommended Miner sum for variable amplitude (steel welds)
    "gamma_Mf": 1.0,
}


def iso8608_profile(length_m: float, cls: str, dx: float = 0.02, seed: int = 0, n_min=0.011, n_max=2.83):
    """Random road elevation (m) sampled every dx (m), ISO 8608 PSD Gd(n) = Gd(n0) (n / n0)^-2."""
    rng = np.random.default_rng(seed)
    N = int(np.ceil(length_m / dx))
    x = np.arange(N) * dx
    dn = 1.0 / (N * dx)
    n = np.arange(1, N // 2) * dn
    sel = (n >= n_min) & (n <= n_max)
    n = n[sel]
    Gd = ISO8608_GD[cls] * (n / 0.1) ** -2
    amp = np.sqrt(2 * Gd * dn)
    ph = rng.uniform(0, 2 * np.pi, len(n))
    # FFT synthesis
    spec = np.zeros(N // 2 + 1, complex)
    idx = np.nonzero(sel)[0] + 1
    spec[idx] = amp * np.exp(1j * ph) * N / 2
    z = np.fft.irfft(spec, n=N)
    return x, z


def hump_profile(dx=0.02, chord=3.7, height=0.10, run=10.0):
    """IRC:99 circular-arc hump centred in a flat run (m)."""
    x = np.arange(0, run, dx)
    R = (chord**2 / 4 + height**2) / (2 * height)
    xc = run / 2
    s = np.abs(x - xc)
    z = np.where(s < chord / 2, np.sqrt(np.maximum(R**2 - s**2, 0)) - (R - height), 0.0)
    return x, z


def pothole_profile(dx=0.02, length=0.5, depth=0.10, run=8.0):
    x = np.arange(0, run, dx)
    xc = run / 2
    s = np.abs(x - xc)
    edge = 0.05  # rounded edges (m)
    z = -depth * np.clip((length / 2 - s) / edge, 0, 1)
    return x, z


def enveloped(z: np.ndarray, dx: float, tyre_radius: float) -> np.ndarray:
    """Crude tyre enveloping: moving average over the ~contact length (2 sqrt(2 R d), d ~ 15 mm)."""
    L = 2 * np.sqrt(2 * tyre_radius * 0.015)
    n = max(1, int(round(L / dx)))
    k = np.ones(n) / n
    # a tyre cannot follow a pothole bottom narrower than the tread: use a max-filter style bridge
    return np.convolve(z, k, mode="same")


def quarter_car(zr: np.ndarray, dt: float, ms: float, mu: float, ks: float, cs: float, kt: float, F0: float,
                travel: float, sag: float):
    """Semi-implicit Euler quarter car. Returns the tyre force increment dF(t) = Ft - F0 (N)."""
    n = len(zr)
    zs = zu = vs = vu = 0.0
    dF = np.empty(n)
    room = travel - sag
    for i in range(n):
        comp = zu - zs  # suspension compression from static (+ = more compressed)
        Fs = ks * comp + cs * (vu - vs)
        if comp > room:  # bump stop: 10x rate
            Fs += 10 * ks * (comp - room)
        Ft = F0 + kt * (zr[i] - zu)
        if Ft < 0:
            Ft = 0.0
        au = (Ft - F0 - Fs) / mu
        as_ = Fs / ms
        vu += au * dt
        vs += as_ * dt
        zu += vu * dt
        zs += vs * dt
        dF[i] = Ft - F0
    return dF


try:  # optional JIT; the pure-Python loop is ~1 s per simulated km
    import numba

    quarter_car = numba.njit(cache=False)(quarter_car)  # type: ignore[assignment]
except ImportError:  # pragma: no cover
    pass


def road_history(veh: FR.Vehicle, seed: int = 0, mission=MISSION, dt=1 / 2000.0):
    """Concatenated (dFf, dFr) tyre-force increment histories for one km of the mission."""
    spec = veh.spec
    mp = FR.mass_properties(veh)
    susp = spec["suspension"]
    fat = spec.get("fatigue", {})
    muf = float(fat.get("unsprung_front_kg", 10.0))
    mur = float(fat.get("unsprung_rear_kg", 12.0))
    Wf, Wr = mp["Wf"], mp["Wr"]
    msf, msr = Wf / G - muf, Wr / G - mur
    d = veh.derived
    ksf, ksr = d["k_front_wheel_vertical"], d["k_rear_wheel"]
    z = susp["damping_ratio"]
    csf, csr = 2 * z * np.sqrt(ksf * msf), 2 * z * np.sqrt(ksr * msr)
    ktf, ktr = susp["tyre_rate_front"], susp["tyre_rate_rear"]
    Rf, Rr = spec["geometry"]["front_tyre_radius"] * 1e-3, spec["geometry"]["rear_tyre_radius"] * 1e-3
    trav_f = susp["front_travel"] * 1e-3 * np.cos(np.radians(spec["geometry"]["rake_deg"]))
    trav_r = susp["rear_travel"] * 1e-3
    L = spec["geometry"]["wheelbase"] * 1e-3
    pieces = []
    rng = np.random.default_rng(seed)
    segs = []
    for k, (cls, length, v) in enumerate(mission["segments"]):
        x, zr = iso8608_profile(length, cls, seed=int(rng.integers(1 << 30)))
        segs.append((x, zr, v / 3.6, f"road_{cls}", 1.0))
    # discrete events are simulated once and weighted by their rate per km (rates may be fractional)
    x, zr = hump_profile()
    segs.append((x, zr, mission["hump_speed_kmh"] / 3.6, "hump", float(mission["humps_per_km"])))
    x, zr = pothole_profile()
    segs.append((x, zr, mission["pothole_speed_kmh"] / 3.6, "pothole", float(mission["potholes_per_km"])))
    for x, zr, v, label, weight in segs:
        dx = x[1] - x[0]
        # pad so the rear wheel also crosses the whole segment
        pad = int(np.ceil(L / dx)) + 50
        zr = np.r_[np.zeros(50), zr, np.zeros(pad)]
        xs = np.arange(len(zr)) * dx
        t = np.arange(0, xs[-1] / v, dt)
        zf = np.interp(v * t, xs, enveloped(zr, dx, Rf))
        zrr = np.interp(v * t - L, xs, enveloped(zr, dx, Rr), left=0.0)
        dFf = quarter_car(zf, dt, msf, muf, ksf, csf, ktf, Wf, trav_f, (Wf - muf * G) / ksf)
        dFr = quarter_car(zrr, dt, msr, mur, ksr, csr, ktr, Wr, trav_r, (Wr - mur * G) / ksr)
        pieces.append((label, weight, dFf, dFr))
    params = {"ms_front": msf, "ms_rear": msr, "mu_front": muf, "mu_rear": mur, "ks_front": ksf, "ks_rear": ksr,
              "cs_front": csf, "cs_rear": csr, "Wf": Wf, "Wr": Wr}
    return pieces, params


def weld_hotspots(veh: FR.Vehicle):
    """(element, end) pairs at frame junctions: nodes where >= 2 frame members meet."""
    m = veh.model
    frame_els = veh.frame_elements
    members_at: dict[int, set] = {}
    for e in frame_els:
        el = m.elements[e]
        for nd in (el.i, el.j):
            members_at.setdefault(nd, set()).add(veh.member_meta[el.member]["base"] + el.member[-2:])
    junction = {nd for nd, s in members_at.items() if len(s) >= 2}
    out = []
    for e in frame_els:
        el = m.elements[e]
        if el.i in junction:
            out.append((e, 0))
        if el.j in junction:
            out.append((e, 1))
    return out


def _reversals(x: np.ndarray) -> np.ndarray:
    """Turning points (rainflow only needs these; cuts the Python work by ~100x)."""
    x = x[np.r_[True, np.diff(x) != 0]]
    if len(x) < 3:
        return x
    d = np.diff(x)
    keep = np.r_[True, d[1:] * d[:-1] < 0, True]
    return x[keep]


def iiw_damage(ranges: np.ndarray, counts: np.ndarray, fat: float, gamma=1.0):
    """Miner damage on the IIW S-N curve (stress ranges in Pa, FAT in MPa)."""
    s = np.asarray(ranges) / 1e6 * gamma
    N_knee = 1e7
    s_knee = fat * (2e6 / N_knee) ** (1 / 3)
    N = np.where(s >= s_knee, 2e6 * (fat / np.maximum(s, 1e-12)) ** 3,
                 N_knee * (s_knee / np.maximum(s, 1e-12)) ** 22)
    return float(np.sum(np.asarray(counts) / N))


def run_fatigue(veh: FR.Vehicle, mission=MISSION, top_n: int = 80):
    m = veh.model
    K, M = m.assemble()
    sup = veh.ir_supports()
    unit = {}
    for key, front in (("front", True), ("rear", False)):
        F = LC.contact_loads(veh, (0, 0, 1.0) if front else (0, 0, 0), (0, 0, 0) if front else (0, 0, 1.0))
        r = m.solve_static(F, inertia_relief=True, ir_supports=sup, K=K, M=M)
        unit[key] = m.element_normal_stress_points(r["u"], r["fe_local"])
    # braking at braking_g with ideal distribution (same as the static case, scaled)
    mp = FR.mass_properties(veh)
    W, L, h = mp["mass"] * G, veh.spec["geometry"]["wheelbase"] * 1e-3, mp["cg"][2]
    bg = mission["braking_g"]
    Nf = W * (mp["cg"][0] + bg * h) / L
    Nr = W - Nf
    Fg, udl = LC.gravity(m)
    F = Fg + LC.contact_loads(veh, (-bg * Nf, 0, Nf), (-bg * Nr, 0, Nr))
    r = m.solve_static(F, elem_udl=udl, inertia_relief=True, ir_supports=sup, K=K, M=M)
    F0 = Fg + LC.contact_loads(veh, (0, 0, mp["Wf"]), (0, 0, mp["Wr"]))
    r0 = m.solve_static(F0, elem_udl=udl, inertia_relief=True, ir_supports=sup, K=K, M=M)
    sb = m.element_normal_stress_points(r["u"], r["fe_local"])
    s0 = m.element_normal_stress_points(r0["u"], r0["fe_local"])

    spots = weld_hotspots(veh)
    a = np.concatenate([unit["front"][e][end] for e, end in spots])
    b = np.concatenate([unit["rear"][e][end] for e, end in spots])
    cbrk = np.concatenate([sb[e][end] - s0[e][end] for e, end in spots])
    owner = np.concatenate([[k] * len(unit["front"][e][end]) for k, (e, end) in enumerate(spots)])

    hist = [road_history(veh, seed=s, mission=mission)[0] for s in range(mission["realisations"])]
    params = road_history(veh, seed=0, mission=mission)[1]
    allf = np.concatenate([p[2] for h in hist for p in h])
    allr = np.concatenate([p[3] for h in hist for p in h])
    sf = np.sqrt(np.mean(allf**2))
    sr = np.sqrt(np.mean(allr**2))
    proxy = np.abs(a) * sf + np.abs(b) * sr + np.abs(cbrk) * 0.2
    cand = np.argsort(proxy)[::-1][:top_n]
    jfat = veh.spec.get("joints", {})
    default_fat = float(jfat.get("default_fat", 71))
    over = jfat.get("fat_overrides", {}) or {}
    rows = []
    for p in cand:
        e, end = spots[owner[p]]
        el = m.elements[e]
        base = veh.member_meta[el.member]["base"]
        fat = float(over.get(base, default_fat))
        by_src: dict[str, float] = {}
        dmax = 0.0
        for pieces in hist:
            for label, weight, dFf, dFr in pieces:
                sig = a[p] * dFf + b[p] * dFr
                rv = _reversals(sig)
                if len(rv) < 3:
                    continue
                cyc = np.array([(rng_, cnt) for rng_, cnt in rainflow.count_cycles(rv)])
                src = "road" if label.startswith("road") else label
                by_src[src] = by_src.get(src, 0.0) + weight * iiw_damage(cyc[:, 0], cyc[:, 1], fat,
                                                                         mission["gamma_Mf"]) / len(hist)
                dmax = max(dmax, cyc[:, 0].max())
        by_src["braking"] = iiw_damage(np.array([abs(cbrk[p])]), np.array([mission["brakings_per_km"]]), fat,
                                       mission["gamma_Mf"])
        Dkm = sum(by_src.values())
        node = el.i if end == 0 else el.j
        rows.append({"member": el.member, "FAT": fat, "at_mm": (m.nodes[node] * 1e3).round(0).tolist(),
                     "max_range_MPa": float(dmax / 1e6), "brake_range_MPa": float(abs(cbrk[p]) / 1e6),
                     "D_per_km": float(Dkm), "life_km": float(mission["D_allow"] / Dkm) if Dkm > 0 else np.inf,
                     "damage_share": {k: float(v / Dkm) for k, v in by_src.items()} if Dkm > 0 else {}})
    rows.sort(key=lambda r: r["life_km"])
    # one row per member (worst point)
    seen, worst = set(), []
    for r_ in rows:
        if r_["member"] in seen:
            continue
        seen.add(r_["member"])
        worst.append(r_)
    peak = {}
    for label, _, dFf, dFr in hist[0]:
        src = "road" if label.startswith("road") else label
        pf, pr = params["Wf"] + dFf.max(), params["Wr"] + dFr.max()
        peak[src] = (max(peak.get(src, (0, 0))[0], pf), max(peak.get(src, (0, 0))[1], pr))
    stats = {"rms_dFf_N": float(sf), "rms_dFr_N": float(sr),
             "peak_tyre_force_N": {k: [float(v[0]), float(v[1])] for k, v in peak.items()},
             "quarter_car": {k: float(v) for k, v in params.items()}}
    sample = hist[0][0]  # first road segment of the first realisation (for plots)
    return {"mission": mission, "hotspots": worst, "stats": stats, "history_sample": (sample[2], sample[3])}
