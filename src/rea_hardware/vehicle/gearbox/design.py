"""Two-stage 10:1 helical gearbox concept: layout, load spectrum, ISO 6336 / ISO 281 ratings, shafts, losses,
thermal, packaging options and mass properties (DESIGN.md S12, phase 1).

Coordinates: vehicle axes, mm (x forward from the rear contact patch, y left, z up, ground z = 0), reference
configuration of frame_p1.yaml. The gearbox sits on the left (+y) side of the rear wheel; the case floor is the drum
brake panel (TVS Jupiter-style unit swing).
"""

from __future__ import annotations

import dataclasses
import math
from functools import cache
from pathlib import Path

import numpy as np
import yaml

from . import iso281 as B
from . import iso6336 as I

HERE = Path(__file__).resolve().parent
CFG_PATH = HERE / "gearbox.yaml"
G = 9.81


@cache
def cfg() -> dict:
    return yaml.safe_load(CFG_PATH.read_text())


def _key(part_no: str) -> str:
    return part_no.rstrip("LR")


def gear_data(part_no: str) -> dict:
    d = dict(cfg()["gears"][_key(part_no)])
    d["part_no"] = part_no
    d["hand"] = part_no[-1]
    return d


# ---------------------------------------------------------------------------------------------- ISO pairs
def khg_pair(pin_no: str, whl_no: str, q_iso: int = 6, sigma_scale: float = 1.0) -> I.Pair:
    """ISO 6336 model of a KHK KHG pair (transverse module, alpha_t 20 deg, beta 21.5 deg)."""
    c = cfg()
    kc = c["khg_common"]
    m = c["material"]
    p_, w_ = gear_data(pin_no), gear_data(whl_no)
    beta = math.radians(kc["beta_deg"])
    at = math.radians(kc["alpha_t_deg"])
    an = math.atan(math.tan(at) * math.cos(beta))
    mt = p_["mt"]
    mn = mt * math.cos(beta)
    rk = m["rack"]
    rack = I.Rack(haP=rk["haP_t"] * mt / mn, hfP=rk["hfP_t"] * mt / mn, rhofP=rk["rhofP_n"])

    def gear(d, hand):
        return I.Gear(z=d["z"], x=0.0, b=float(d["b"]), da=float(d["da"]), material=m["iso_class"],
                      sigma_hlim=m["sigma_hlim"] * sigma_scale, sigma_flim=m["sigma_flim"] * sigma_scale,
                      rz_flank=m["rz_flank_um"], rz_root=m["rz_root_um"], q_iso=q_iso, hand=hand)

    return I.Pair(gear(p_, p_["hand"]), gear(w_, w_["hand"]), mn=mn, alpha_n=an, beta=beta, rack=rack,
                  a=mt * (p_["z"] + w_["z"]) / 2)


def pairs() -> list[I.Pair]:
    return [khg_pair(s["pinion"], s["wheel"]) for s in cfg()["stages"]]


def ratios() -> list[float]:
    return [p.u for p in pairs()]


# ---------------------------------------------------------------------------------------------- layout
def layout() -> dict:
    """Shaft positions (x, z) and the axial (y) stack of every part, vehicle coords, mm."""
    c = cfg()
    L = c["layout"]
    p1, p2 = pairs()
    a1, a2 = p1.aw, p2.aw
    O = np.array(L["axle_xz"], float)  # noqa: E741
    ang = math.radians(L["motor_angle_deg"])
    dMO = float(L.get("motor_distance_mm", 78.0))  # [design] folded axle -> motor distance (< a1 + a2 = 178)
    M = O + dMO * np.array([math.cos(ang), math.sin(ang)])
    # intermediate I: |I - O| = a2, |I - M| = a1, the solution above the O-M line
    e = (M - O) / dMO
    xa = (a2 ** 2 - a1 ** 2 + dMO ** 2) / (2 * dMO)
    h = math.sqrt(a2 ** 2 - xa ** 2)
    nrm = np.array([-e[1], e[0]])
    Ishaft = O + xa * e + h * nrm
    shafts = {"input": M, "intermediate": Ishaft, "output": O}
    # axial stack (y, mm): see the module notes in design docs / results.json
    y = {
        "floor_low": (37.0, 43.0),       # case floor (= drum brake panel) inside the rim radius
        "floor_high": (66.0, 72.0),      # stepped floor beside the tyre (tyre half-width 50 + 16 mm)
        "cover": (113.0, 119.0),
        "stage2_face": (45.0, 65.0), "stage2_hub": (65.0, 79.0),     # hubs outboard
        "stage1_face": (81.0, 97.0), "stage1_hub": (97.0, 110.0),    # hubs outboard
        "motor_face": 130.0,
    }
    brg = {  # shaft: [(designation, y_centre)]  inner first
        "input": [("6203", 72.0), ("6203", 118.0)],
        "intermediate": [(c["shafts"]["intermediate"]["bearings"][0], 38.0),
                         (c["shafts"]["intermediate"]["bearings"][1], 119.0)],
        "output": [("6206", 37.0), ("6205", 119.5)],
    }
    r_floor_step = 140.0  # radius from the axle inside which the low floor is allowed (rim seat 152.5 mm)
    return {"shafts": shafts, "a": [a1, a2], "y": y, "bearings": brg, "r_floor_step": r_floor_step,
            "motor_distance": dMO, "motor_angle_deg": L["motor_angle_deg"]}


def lean_clearance(y: float, z: float, lean_deg: float, crown_r: float = 51.0) -> float:
    """Height (mm) of a point (y, z) above the ground at a lean angle, for a round-crown rear tyre (crown radius
    51 mm, catalogue.yaml rear_tyre). Positive = clear. Leaning towards +y."""
    a = math.radians(lean_deg)
    return -math.sin(a) * y + math.cos(a) * (z - crown_r) + crown_r


def lean_limit(y: float, z: float, crown_r: float = 51.0) -> float:
    lo, hi = 0.0, 89.0
    for _ in range(60):
        m = 0.5 * (lo + hi)
        if lean_clearance(y, z, m, crown_r) > 0:
            lo = m
        else:
            hi = m
    return 0.5 * (lo + hi)


# ---------------------------------------------------------------------------------------------- spectrum
SEGMENTS = ("idc_urban", "cruise_60", "wot_launch_0_60", "hill")


def _run_segment(name: str, two_up: bool) -> dict:
    """Run one powertrain segment; returns motor torque / speed time series and the distance."""
    from ..powertrain.cycles import IDC_PERIOD_S, idc_accel, idc_speed
    from ..powertrain.motor import MotorParams
    from ..powertrain.sim import Sim, SimConfig
    from ..powertrain.vehicle import VehicleParams

    vp = VehicleParams(two_up=two_up)
    mp = MotorParams()
    t_peak = float(cfg()["input"]["T_peak_motor"])
    mp = dataclasses.replace(mp, i_phase_max_a=t_peak / (1.5 * mp.pole_pairs * mp.flux_wb))
    dt = 0.01
    grade = 0.0
    if name == "hill":
        grade = 12.0 if two_up else 16.0
    cfg_ = SimConfig(vehicle=vp, motor=mp, soc0=0.8, t_amb_c=30.0, dt=dt, record_dt=dt, grade_deg=grade)
    s = Sim(cfg_)
    if name == "idc_urban":
        while s.t < IDC_PERIOD_S:
            v_ref = float(idc_speed(s.t + dt))
            s.step("speed", v_ref, idc_accel(s.t), v_ref=v_ref)
    elif name == "cruise_60":
        s.v = 60 / 3.6
        while s.t < 60.0:
            s.step("speed", 60 / 3.6, 0.0)
    elif name == "wot_launch_0_60":
        phase = "wot"
        t_stop = None
        while s.t < 60.0:
            if phase == "wot":
                s.step("wot")
                if s.v >= 60 / 3.6:
                    phase = "brake"
            elif phase == "brake":
                s.step("decel", 4.0)
                if s.v <= 0.05:
                    phase, t_stop = "stop", s.t
            else:
                s.step("off")
                if s.t - t_stop > 3.0:
                    break
    elif name == "hill":
        while s.t < 40.0 and s.x < 200.0:
            s.step("wot")
    a = s.arrays()
    return {"T": a["t_motor"], "n": a["motor_rpm"], "dt": dt, "km": s.x / 1000.0, "v_kmh": a["v_kmh"],
            "p_gear": a["p_gear"], "grade_deg": grade, "two_up": two_up}


@cache
def segments() -> dict:
    return {(n, tu): _run_segment(n, tu) for n in SEGMENTS for tu in (False, True)}


def mission_weights(severity: str = "nominal") -> dict:
    """Distance (km) of each (segment, two_up) over the life."""
    c = cfg()
    m = c["mission"]
    shares = dict(m["distance_shares"])
    if severity != "nominal":
        shares.update(m["severity_range"][severity])
        rest = 1.0 - sum(shares[k] for k in ("wot_launch_0_60", "hill"))
        base = m["distance_shares"]["idc_urban"] + m["distance_shares"]["cruise_60"]
        for k in ("idc_urban", "cruise_60"):
            shares[k] = m["distance_shares"][k] / base * rest
    life = c["input"]["life_km"]
    w = {}
    for n in SEGMENTS:
        for tu, f in ((False, m["solo_share"]), (True, 1 - m["solo_share"])):
            w[(n, tu)] = life * shares[n] * f
    return w


def spectrum(severity: str = "nominal", torque_scale: float = 1.0, t_bin: float = 0.25,
             n_bin: float = 250.0) -> dict:
    """Motor-shaft load spectrum over the life: bins of (torque, speed) with input-shaft revolutions.
    Returns {'drive': [(T, n, revs)], 'coast': [...], 'km': life, 'revs_total'}."""
    segs = segments()
    w = mission_weights(severity)
    acc = {"drive": {}, "coast": {}}
    for key, sg in segs.items():
        reps = w[key] / max(sg["km"], 1e-9)
        T = sg["T"] * torque_scale
        n = np.abs(sg["n"])
        revs = n / 60.0 * sg["dt"] * reps
        for flank, sel in (("drive", T > 0.05), ("coast", T < -0.05)):
            tb = np.ceil(np.abs(T[sel]) / t_bin) * t_bin  # bin upper edge (conservative)
            nb = (np.floor(n[sel] / n_bin) + 0.5) * n_bin
            for tt, nn, rr in zip(tb, nb, revs[sel], strict=True):
                k = (round(float(tt), 3), float(nn))
                acc[flank][k] = acc[flank].get(k, 0.0) + float(rr)
    out = {f: sorted((k[0], k[1], v) for k, v in d.items()) for f, d in acc.items()}
    out["km"] = cfg()["input"]["life_km"]
    out["revs_total"] = sum(v for f in ("drive", "coast") for *_, v in out[f])
    out["severity"] = severity
    out["torque_scale"] = torque_scale
    return out


def stage_bins(bins, stage: int, eta: float = 0.99):
    """Motor-shaft bins -> pinion bins of the given stage (torque x u1 eta, speed / u1, pinion revs / u1)."""
    if stage == 0:
        return bins
    u1 = pairs()[0].u
    return [(T * u1 * eta, n / u1, N / u1) for T, n, N in bins]


# ---------------------------------------------------------------------------------------------- ratings
def nu40() -> float:
    return float(cfg()["oil"]["nu40"])


def _shaft_support(stage: int) -> dict:
    # pinion shaft bearing span and gear offset for K_Hbeta method C (s = offset of the gear from mid-span)
    lay = layout()
    shaft = ("input", "intermediate")[stage]
    (_, y1), (_, y2) = lay["bearings"][shaft]
    yg = np.mean(lay["y"]["stage1_face" if stage == 0 else "stage2_face"])
    # pinion shaft body diameter under the pinion (integral pinion shafts, gearbox.yaml shafts.*.d_pinion_body)
    d_sh = float(cfg()["shafts"][shaft].get("d_pinion_body", (17.0, 22.0)[stage]))
    return {"l_span": abs(y2 - y1), "s_offset": abs(yg - 0.5 * (y1 + y2)), "d_shaft": d_sh, "K_prime": 0.8}


def rate_peak(T_motor: float, n_motor: float, static: bool = False, KA: float = 1.0) -> list[dict]:
    """Both stages at a motor torque / speed (KA = 1: the torque is already the peak)."""
    out = []
    for k, p in enumerate(pairs()):
        T1 = T_motor * (1.0 if k == 0 else pairs()[0].u * 0.99)
        n1 = n_motor / (1.0 if k == 0 else pairs()[0].u)
        lc = I.LoadCase(T1=T1, n1=max(n1, 1.0), KA=KA, nu40=nu40(), static=static, **_shaft_support(k))
        out.append(I.rate(p, lc))
    return out


def damage(severity="nominal", torque_scale=1.0, YM=0.85) -> dict:
    sp = spectrum(severity, torque_scale)
    KA = cfg()["mission"]["KA"]
    res = []
    for k, p in enumerate(pairs()):
        tmpl = I.LoadCase(T1=1, n1=1, **_shaft_support(k))
        dd = I.miner_damage(p, stage_bins(sp["drive"], k), KA=KA, nu40=nu40(), lc_template=tmpl, YM=YM)
        dc = I.miner_damage(p, stage_bins(sp["coast"], k), KA=KA, nu40=nu40(), lc_template=tmpl, YM=YM)
        res.append({"drive_flank": dd["H"], "coast_flank": dc["H"],
                    "root": [dd["F"][i] + dc["F"][i] for i in (0, 1)]})
    life = cfg()["input"]["life_km"]

    def km(D):
        return math.inf if D <= 0 else life / D

    table = []
    for k, r in enumerate(res):
        for g in (0, 1):
            table.append({"stage": k + 1, "gear": ("pinion", "wheel")[g],
                          "D_flank": r["drive_flank"][g], "D_coast_flank": r["coast_flank"][g], "D_root": r["root"][g],
                          "life_km_flank": km(max(r["drive_flank"][g], r["coast_flank"][g])),
                          "life_km_root": km(r["root"][g])})
    return {"severity": severity, "torque_scale": torque_scale, "YM": YM, "KA": KA, "table": table,
            "min_life_km": min(min(t["life_km_flank"], t["life_km_root"]) for t in table),
            "revs_input": sp["revs_total"]}


# ---------------------------------------------------------------------------------------------- forces / bearings
def mesh_forces(p: I.Pair, T1: float) -> dict:
    Ft = 2000 * T1 / p.dw(0)
    Fr = Ft * math.tan(p.alpha_wt)
    Fa = Ft * math.tan(p.beta)  # x = 0: beta_w = beta
    return {"Ft": Ft, "Fr": Fr, "Fa": Fa}


def _unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def shaft_loads(T_motor: float, Fz_wheel: float = 0.0, Fx_wheel: float = 0.0) -> dict:
    """Bearing reactions (radial magnitude, axial) on every shaft for a motor torque, plus the rear wheel load
    share reaching the output shaft. Shafts turn about +y (output, input) / -y (intermediate) when driving
    forward. Wheel loads: the axle is also held by the right swingarm arm at y = -110 (frame_p1.yaml); the output
    shaft's inner bearing takes the left share of a load at the tyre centre (y = 0)."""
    lay = layout()
    S = {k: np.array([v[0], 0.0, v[1]]) for k, v in lay["shafts"].items()}
    p1, p2 = pairs()
    u1 = p1.u
    T2 = T_motor * u1 * 0.99
    f1, f2 = mesh_forces(p1, T_motor), mesh_forces(p2, T2)
    yax = np.array([0, 1.0, 0])
    ys = lay["y"]
    y1 = float(np.mean(ys["stage1_face"]))
    y2 = float(np.mean(ys["stage2_face"]))
    loads = {k: [] for k in S}  # (point, force)

    def mesh(drv, drn, f, yplane, r_drv, sign_drv):
        e = _unit(S[drn] - S[drv])  # driver -> driven
        # tangential on the driven gear: drives it in its rotation sense (driven turns -sign_drv about y)
        t_dn = -sign_drv * np.cross(yax, -e)
        pc = S[drv] + e * r_drv + np.array([0, yplane, 0])
        Fdn = f["Ft"] * t_dn + f["Fr"] * e
        Fdr = -Fdn
        sa = 1.0 if sign_drv > 0 else -1.0
        loads[drn].append((pc, Fdn + sa * f["Fa"] * yax))
        loads[drv].append((pc, Fdr - sa * f["Fa"] * yax))

    mesh("input", "intermediate", f1, y1, p1.dw(0) / 2, +1)
    mesh("intermediate", "output", f2, y2, p2.dw(0) / 2, -1)
    (_, yi), (_, yo) = lay["bearings"]["output"]
    share_left = 110.0 / (110.0 + yi)  # simply supported between the inner bearing and the right arm
    loads["output"].append((S["output"] + np.array([0, yi, 0]), share_left * np.array([Fx_wheel, 0, Fz_wheel])))
    out = {}
    for k, ld in loads.items():
        (bA, yA), (bB, yB) = lay["bearings"][k]
        A = S[k] + np.array([0, yA, 0])
        S[k] + np.array([0, yB, 0])
        Fs = sum(f for _, f in ld)
        Ms = sum(np.cross(pt - A, f) for pt, f in ld)
        # reaction at B (radial only): (B - A) x RB = -Ms (x, z components)
        L = yB - yA
        # (0, L, 0) x (Rx, 0, Rz) = (L Rz, 0, -L Rx)
        RBz = -Ms[0] / L
        RBx = Ms[2] / L
        RB = np.array([RBx, 0, RBz])
        RA = -Fs - RB
        out[k] = {"A": {"bearing": bA, "Fr": float(math.hypot(RA[0], RA[2])), "Fa": float(abs(RA[1]))},
                  "B": {"bearing": bB, "Fr": float(math.hypot(RB[0], RB[2])), "Fa": 0.0}}
    return out


def bearing_lives(severity="nominal", torque_scale=1.0, fd_road=1.2) -> dict:
    """ISO 281 L10 over the life spectrum for every bearing (km and hours). The wheel load is the static rear
    load (solo 62 %, 2-up 67 % of the mass, ESTIMATE from the structure model's 2-up front fraction 0.33) times a
    road factor fd_road (ESTIMATE 1.1-1.3); drive force from the motor torque."""
    from ..powertrain.vehicle import VehicleParams

    bdat = cfg()["bearings"]
    sp = spectrum(severity, torque_scale)
    life_km = cfg()["input"]["life_km"]
    m = cfg()["mission"]
    vs, vd = VehicleParams(), VehicleParams(two_up=True)
    fz = (m["solo_share"] * vs.mass * 0.62 + (1 - m["solo_share"]) * vd.mass * 0.67) * G * fd_road
    r_w = vs.r_rear * 1000
    u = 10.0
    u1 = pairs()[0].u
    speed_ratio = {"input": 1.0, "intermediate": 1 / u1, "output": 1 / u}
    acc = {}
    for flank, bins in (("drive", sp["drive"]), ("coast", sp["coast"])):
        for T, _n, N in bins:
            Tm = T if flank == "drive" else -T
            fx = Tm * u * 0.97 / r_w * 1000
            L = shaft_loads(Tm, Fz_wheel=fz, Fx_wheel=fx)
            for sh, d in L.items():
                for pos in ("A", "B"):
                    b = bdat[d[pos]["bearing"]]
                    P = B.equivalent_load(d[pos]["Fr"], d[pos]["Fa"], b["C0"], b["f0"])
                    acc.setdefault((sh, pos), ([], []))
                    acc[(sh, pos)][0].append(P)
                    acc[(sh, pos)][1].append(N * speed_ratio[sh])
    out = {}
    for (sh, pos), (P, N) in acc.items():
        bname = layout()["bearings"][sh][0 if pos == "A" else 1][0]
        b = bdat[bname]
        Pm = B.mean_load(P, N)
        L10 = B.l10(b["C"], Pm)  # Mrev
        revs_life = sum(N) / 1e6
        out[f"{sh}_{pos}"] = {"bearing": bname, "C": b["C"], "P_mean_N": Pm, "L10_Mrev": L10,
                              "revs_needed_Mrev": revs_life, "L10_km": life_km * L10 / revs_life,
                              "ok": bool(L10 >= revs_life)}
    return out


# ---------------------------------------------------------------------------------------------- shafts
def shaft_checks(T_motor: float) -> dict:
    """Peak static check (von Mises at the most loaded section, keyway / spline Kt included) and the output
    spline shear at the minor diameter. 42CrMo4+QT Rp0.2 650 MPa (ESTIMATE, the lower end of EN 10083-3 values
    for 16-40 mm sections, 650-750)."""
    rp = 650.0
    L = shaft_loads(T_motor)
    lay = layout()
    res = {}
    d_sec = {"input": 17.0, "intermediate": 22.0, "output": 30.0}
    T_sh = {"input": T_motor, "intermediate": T_motor * pairs()[0].u * 0.99, "output": T_motor * 10 * 0.98}
    for sh, dd in L.items():
        (_, yA), (_, yB) = lay["bearings"][sh]
        R = max(dd["A"]["Fr"], dd["B"]["Fr"])
        M = R * abs(yB - yA) / 4  # conservative: max reaction x quarter span
        d = d_sec[sh]
        sb = 32 * M / (math.pi * d ** 3)
        tt = 16 * T_sh[sh] * 1e3 / (math.pi * d ** 3)
        kt = 2.0  # keyway (estimate 1.6-2.2)
        svm = math.sqrt((kt * sb) ** 2 + 3 * (kt * tt) ** 2)
        res[sh] = {"d": d, "T_Nm": T_sh[sh], "M_Nmm": M, "sigma_vm_MPa": svm, "SF_yield": rp / svm}
    sp = cfg()["shafts"]["output"]["spline"]
    dmin = sp["minor_d"]
    tau = 16 * T_sh["output"] * 1e3 / (math.pi * dmin ** 3)
    res["output_spline"] = {"minor_d": dmin, "T_Nm": T_sh["output"], "tau_MPa": tau,
                            "SF_shear_yield": rp / math.sqrt(3) / tau,
                            "status": cfg()["shafts"]["output"]["spline_status"]}
    return res


# ---------------------------------------------------------------------------------------------- losses / thermal
def oil_nu(t_c: float) -> float:
    """Kinematic viscosity (mm^2/s) by Walther / ASTM D341 through nu40 and nu100 (75W-90: ~100 and ~15)."""
    n40, n100 = nu40(), 15.0
    T1, T2 = 313.15, 373.15
    a1, a2 = math.log10(math.log10(n40 + 0.7)), math.log10(math.log10(n100 + 0.7))
    b = (a1 - a2) / (math.log10(T2) - math.log10(T1))
    a = a1 + b * math.log10(T1)
    return 10 ** (10 ** (a - b * math.log10(t_c + 273.15))) - 0.7


def mesh_loss(p: I.Pair, T1: float, n1: float, t_oil: float) -> float:
    """Load-dependent mesh loss (W), ISO/TR 14179-2 style: P = P_in mu_mz H_V, Ohlendorf gear loss factor H_V
    and the Schlenk mean coefficient of friction (mineral-oil factor X_L = 1, conservative for a synthetic)."""
    if T1 <= 0 or n1 <= 0:
        return 0.0
    P = T1 * n1 * math.pi / 30
    rb1, rb2 = p.db(0) / 2, p.db(1) / 2
    ra1, ra2 = p.da(0) / 2, p.da(1) / 2
    rw1, rw2 = p.dw(0) / 2, p.dw(1) / 2
    e1 = (math.sqrt(ra1 ** 2 - rb1 ** 2) - rw1 * math.sin(p.alpha_wt)) / p.pbt
    e2 = (math.sqrt(ra2 ** 2 - rb2 ** 2) - rw2 * math.sin(p.alpha_wt)) / p.pbt
    hv = math.pi * (p.u + 1) / (p.g1.z * p.u * math.cos(p.beta_b)) * (1 - p.eps_alpha + e1 ** 2 + e2 ** 2)
    Ft = 2000 * T1 / p.dw(0)
    Fbt = Ft / math.cos(p.alpha_t)
    v = p.v(n1)
    vsum = 2 * v * math.sin(p.alpha_wt)
    rhoc = I.rho_red(p)
    eta = oil_nu(t_oil) * 0.86  # mPa s
    ra = 0.5  # um, ground flanks (estimate)
    mu = 0.048 * (Fbt / p.b / (vsum * rhoc)) ** 0.2 * eta ** -0.05 * ra ** 0.25
    mu = min(max(mu, 0.02), 0.10)
    return P * mu * hv


def no_load_loss(n_motor: float, scale: float = 1.0) -> dict:
    """Churning + bearing drag + seals, W (ESTIMATES): churning and drag as in powertrain/drive.py GearboxParams
    (t_drag_in 0.03 N m, k_churn 2e-8 W/(rad/s)^3 at the input; ASSUMED there); lip-seal friction 0.03 N m per
    seal at the input (FKM, 17 mm: ESTIMATE 0.02-0.06 N m)."""
    from ..powertrain.drive import GearboxParams

    gp = GearboxParams()
    w = abs(n_motor) * math.pi / 30
    churn = gp.k_churn * w ** 3 * scale
    drag = gp.t_drag_in_nm * w * scale
    seal = 0.03 * w + 0.05 * w / 10
    return {"churn": churn, "bearing_drag": drag, "seals": seal}


def losses(T_motor: float, n_motor: float, t_oil: float = 80.0) -> dict:
    p1, p2 = pairs()
    m1 = mesh_loss(p1, T_motor, n_motor, t_oil)
    m2 = mesh_loss(p2, T_motor * p1.u * 0.99, n_motor / p1.u, t_oil)
    nl = no_load_loss(n_motor)
    tot = m1 + m2 + sum(nl.values())
    pin = max(T_motor * n_motor * math.pi / 30, 1e-9)
    return {"mesh1": m1, "mesh2": m2, **nl, "total": tot, "P_in": pin, "eta": 1 - tot / pin if pin > 1 else None}


def dissipation_coeff(area_m2: float, v_kmh: float, t_oil: float, t_amb: float) -> float:
    """W/K from the housing: natural 7 W/m^2K + flat-plate forced convection at 35 % of vehicle speed (the same
    model as powertrain/drive.py) + radiation (emissivity from gearbox.yaml)."""
    from ..powertrain.pack import flat_plate_h

    eps = cfg()["housing"]["emissivity"]
    tm = 0.5 * (t_oil + t_amb) + 273.15
    hr = 4 * eps * 5.67e-8 * tm ** 3
    hf = flat_plate_h(0.35 * v_kmh / 3.6, 0.25)
    return (7.0 + hf + hr) * area_m2


def thermal(area_m2: float, c_th: float, t_amb: float = 40.0) -> dict:
    """Steady oil temperature at operating points and the endurance transient (D5-style profile)."""
    pts = {}
    # steady points from the powertrain road load (1-up and 2-up)
    from ..powertrain.vehicle import VehicleParams, resist_forces

    def steady(v_kmh, two_up, grade=0.0):
        vp = VehicleParams(two_up=two_up)
        fr, fa, fg = resist_forces(vp, v_kmh / 3.6, t_amb, math.radians(grade))
        T_w = (fr + fa + fg) * vp.r_rear
        n_m = v_kmh / 3.6 / vp.r_rear * 10 * 30 / math.pi
        T_m = T_w / (10 * 0.97)
        t = t_amb + 20
        for _ in range(30):
            Lo = losses(T_m, n_m, t)
            t = t_amb + Lo["total"] / dissipation_coeff(area_m2, v_kmh, t, t_amb)
        return {"v_kmh": v_kmh, "T_motor": T_m, "n_motor": n_m, "loss_W": Lo["total"], "eta": Lo["eta"],
                "t_oil_C": t, "split_W": {k: round(Lo[k], 1) for k in ("mesh1", "mesh2", "churn", "bearing_drag",
                                                                         "seals")}}

    vtop = 7900 * math.pi / 30 / 10 * VehicleParams().r_rear * 3.6
    pts["cruise_60_solo"] = steady(60, False)
    pts["cruise_60_2up"] = steady(60, True)
    pts["top_speed_7900rpm_solo"] = steady(vtop, False)
    pts["climb_8deg_2up_25kmh"] = steady(25, True, 8.0)
    # IDC and the endurance profile: mean loss from the recorded segments
    segs = segments()
    for name, key in (("idc_solo", ("idc_urban", False)), ("wot_launch_2up", ("wot_launch_0_60", True))):
        sg = segs[key]
        L = [losses(max(T, 0.0), abs(n), 90.0)["total"] for T, n in zip(sg["T"][::10], sg["n"][::10], strict=True)]
        pl = float(np.mean(L))
        vm = float(np.mean(sg["v_kmh"]))
        t = t_amb + pl / dissipation_coeff(area_m2, vm, 80.0, t_amb)
        pts[name] = {"mean_loss_W": pl, "mean_v_kmh": vm, "t_oil_C": t}
    # endurance transient: repeat the WOT 0-60 + brake segment, 2-up, from a 40 C soak, 30 min
    sg = segs[("wot_launch_0_60", True)]
    L = np.array([losses(max(T, 0.0), abs(n), 90.0)["total"] for T, n in zip(sg["T"], sg["n"], strict=True)])
    vv = sg["v_kmh"]
    t_oil = t_amb
    dt = sg["dt"]
    hist = []
    for k in range(int(1800 / dt)):
        j = k % len(L)
        g = dissipation_coeff(area_m2, float(vv[j]), t_oil, t_amb)
        t_oil += (L[j] - g * (t_oil - t_amb)) * dt / c_th
        if k % 500 == 0:
            hist.append(t_oil)
    pts["endurance_launches_2up_30min"] = {"t_oil_C_end": t_oil, "t_oil_hist_5s": hist,
                                            "mean_loss_W": float(L.mean())}
    lim = 120.0
    worst = max(v.get("t_oil_C", v.get("t_oil_C_end", 0)) for v in pts.values())
    return {"t_amb_C": t_amb, "area_m2": area_m2, "c_th_J_per_K": c_th, "points": pts, "t_oil_limit_C": lim,
            "worst_C": worst, "pass": worst <= lim}


# ---------------------------------------------------------------------------------------------- options
def packaging_options(motor_len: float | None = None) -> dict:
    """Option A (compact two-stage, motor moved) vs option B (keep the frame's motor at x = 300 with a stage-2
    idler). Lean clearance checked at the outer-bottom edge of the motor and the case."""
    c = cfg()
    me = c["motor_envelope"]
    Lm = motor_len or me["length"]
    lay = layout()
    y = lay["y"]
    y_out = y["motor_face"] + Lm
    r_m = me["od"] / 2
    M = lay["shafts"]["input"]
    O = lay["shafts"]["output"]  # noqa: E741
    case_bottom_z = O[1] - (gear_data(cfg()["stages"][1]["wheel"])["da"] / 2 + 4 + 6)
    A = {"motor_xz": M.tolist(), "motor_bottom_z": M[1] - r_m, "outer_y": y_out,
         "lean_clear_40deg_mm": lean_clearance(y_out, M[1] - r_m, 40.0),
         "lean_limit_deg": lean_limit(y_out, M[1] - r_m),
         "case_lean_clear_40deg_mm": lean_clearance(y["cover"][1], case_bottom_z, 40.0),
         "meshes": 2, "a_sum_mm": sum(lay["a"])}
    Mb = np.array(c["layout"]["current_frame_motor_xz"], float)
    dist = float(np.linalg.norm(Mb - O))
    g45 = c["gears"]["KHG3-45"]
    # chain: input --(a1 78)-- intermediate --(KHG3-16 / KHG3-45 idler: 91.5)-- idler --(KHG3-45 / KHG3-48: 139.5)-- out
    a_idler = (16 + 45) * 1.5, (45 + 48) * 1.5
    reach = lay["a"][0] + sum(a_idler)
    Bopt = {"motor_xz": Mb.tolist(), "distance_to_axle_mm": dist, "reach_mm": reach, "feasible": reach >= dist,
            "extra_parts": "KHG3-45 idler + shaft + 2 x 6204", "extra_mass_kg": g45["kg"] + 0.35 + 0.6,
            "extra_mass_note": "idler 3.28 kg [cat KHK] + shaft/bearings ~0.35 + longer case ~0.6 (ESTIMATES)",
            "meshes": 3, "extra_loss_pct": "about 0.5-1 % at rated load (one more mesh)",
            "motor_bottom_z": Mb[1] - r_m, "outer_y": y_out,
            "lean_clear_40deg_mm": lean_clearance(y_out, Mb[1] - r_m, 40.0),
            "lean_limit_deg": lean_limit(y_out, Mb[1] - r_m)}
    return {"A_compact_moved_motor": A, "B_idler_motor_at_x300": Bopt,
            "recommendation": "A" if A["lean_clear_40deg_mm"] > 0 else "review"}


def swingarm_effect(gearbox_kg: float, gearbox_com_xz, motor_kg: float) -> dict:
    """First moment of the motor + gearbox about the swingarm pivot (frame_p1.yaml pivot x 400, z 250) for the
    current frame placement (motor at x 300, gearbox 4.5 kg near the axle) and the proposed one; the effective
    mass at the axle from the swingarm-rotation inertia of these parts, m (r / L)^2 with L = pivot-axle 400 mm."""
    piv = np.array([400.0, 250.0])
    L = 400.0
    M_new = layout()["shafts"]["input"]
    gc = np.asarray(gearbox_com_xz, float)

    def eff(parts):
        return sum(m * (np.linalg.norm(np.asarray(p) - piv) / L) ** 2 for m, p in parts)

    old = [(motor_kg, (300.0, 270.0)), (4.5, (60.0, 250.0))]
    new = [(motor_kg, tuple(M_new)), (gearbox_kg, tuple(gc))]
    return {"pivot_xz": piv.tolist(), "effective_mass_at_axle_kg_old": eff(old),
            "effective_mass_at_axle_kg_new": eff(new),
            "note": "rotating (unsprung-like) mass of motor + gearbox seen at the axle; the frame model's "
                    "unsprung_rear_kg 12 and rough_scooter swingarm 20 kg / com x 270 should be updated"}


# ---------------------------------------------------------------------------------------------- summary
def ratings_table(T_rated: float | None = None) -> dict:
    c = cfg()
    T = T_rated or c["input"]["T_rated"]
    n = c["input"]["n_max_rpm"]
    long = rate_peak(T, 1000.0, static=False)  # endurance limits (N_L = 1e10), low speed (worst Z_v)
    stat = rate_peak(T, 100.0, static=True)
    peak16 = rate_peak(c["input"]["T_peak_motor"], 1000.0, static=False)
    hi = rate_peak(c["input"]["T_peak_motor"] * 0.5, n, static=False)
    rows = []
    for k, s in enumerate(c["stages"]):
        for g in (0, 1):
            pn = (s["pinion"], s["wheel"])[g]
            gd = gear_data(pn)
            rows.append({
                "stage": k + 1, "gear": ("pinion", "wheel")[g], "part_no": pn, "z": gd["z"], "mt": gd["mt"],
                "mn": round(pairs()[k].mn, 4), "b": gd["b"], "d": gd["d"], "da": gd["da"],
                "T_khk_bend_Nm": gd["T_bend"], "T_khk_surf_Nm": gd["T_surf"],
                "S_H_22p5_endurance": long[k]["gears"][g]["S_H"], "S_F_22p5_endurance": long[k]["gears"][g]["S_F"],
                "S_H_22p5_static": stat[k]["gears"][g]["S_H"], "S_F_22p5_static": stat[k]["gears"][g]["S_F"],
                "S_H_16_endurance": peak16[k]["gears"][g]["S_H"], "S_F_16_endurance": peak16[k]["gears"][g]["S_F"],
                "sigma_H_22p5": long[k]["gears"][g]["sigma_H"], "sigma_F_22p5": long[k]["gears"][g]["sigma_F"],
                "YF": long[k]["gears"][g]["YF"], "YS": long[k]["gears"][g]["YS"],
            })
    st = []
    for k in range(2):
        r = long[k]
        st.append({"stage": k + 1, "u": pairs()[k].u, "a_mm": pairs()[k].aw, "eps_alpha": r["eps_alpha"],
                   "eps_beta": r["eps_beta"], "KV_at_1000rpm": r["KV"], "KV_at_7900rpm_halfload": hi[k]["KV"],
                   "KHb": r["KHb"], "KFb": r["KFb"], "KHa": r["KHa"], "ZH": r["ZH"], "ZE": r["ZE"],
                   "Zeps": r["Zeps"], "Zbeta": r["Zbeta"], "Ybeta": r["Ybeta"], "v_7900_mps": pairs()[k].v(
                       n / (1 if k == 0 else pairs()[0].u))})
    s12_H = min(r["S_H_22p5_static"] for r in rows)
    s12_F = min(r["S_F_22p5_static"] for r in rows)
    return {"T_rated_Nm": T, "rows": rows, "stages": st,
            "S12": {"S_H_min": s12_H, "S_F_min": s12_F, "mark_H": 1.1, "mark_F": 1.4,
                    "pass": bool(s12_H >= 1.1 and s12_F >= 1.4),
                    "basis": "peak 22.5 N m at the motor, K_A = 1 (the rating torque is the peak), static life "
                             "factors (Z_NT 1.6 / Y_NT 2.5, N_L <= 1e5 / 1e3); fatigue is checked separately by the "
                             "ISO 6336-6 spectrum (life >= 100,000 km). The 'endurance' columns (22.5 N m held for "
                             "1e10 cycles) are a stricter information-only view"}}


def _dataclass_dict(o):
    return dataclasses.asdict(o) if dataclasses.is_dataclass(o) else o
