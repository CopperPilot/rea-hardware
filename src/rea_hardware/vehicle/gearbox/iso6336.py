"""Load capacity of external cylindrical involute gears, ISO 6336:2019 parts 1, 2, 3 and 6 (open implementation).

Methods used (the standard's names):
  - ISO 6336-1: K_v method B (subcritical / main-resonance ranges, solid gear blanks), K_Hbeta method C
    (Fbeta_x from the shaft-deflection approximation with the helix slope deviation as the mesh misalignment),
    K_Halpha / K_Falpha method B, mesh stiffness c' / c_gamma by the single-stiffness formula (method B).
  - ISO 6336-2 method B: Z_H, Z_E, Z_eps, Z_beta, Z_B/Z_D, Z_L, Z_v, Z_R, Z_W = Z_X = 1, life factor Z_NT.
  - ISO 6336-3 method B: Y_F, Y_S (virtual spur gear, 30 deg tangent, load at the outer point of single contact),
    Y_beta (2019 form, including the 1/cos^3 beta term), Y_B = Y_DT = 1, Y_deltarelT, Y_RrelT, Y_X, life factor Y_NT.
  - ISO 6336-6: Palmgren-Miner damage from a load spectrum on the same S-N curves (Z_NT, Y_NT), safety factor
    S_min = 1.

Validated in tests/vehicle/test_gearbox_iso6336.py against a freely published, complete ISO 6336:2019 calculation
report (KISSsoft Release 2020 output for a 25/68-tooth, m_n 25 helical pair, in D. Vydrzel's open-access thesis
appendix, Univ. of West Bohemia, https://dspace5.zcu.cz/bitstream/11025/44392/5/Prilohy_DP_David_Vydrzel.pdf).
The ISO/TR 6336-30:2017 example 1 inputs are public (iteh preview) but its result table is not, so it is not used.

Units: mm, N, N/mm^2 (MPa), rpm, m/s. Angles in radians unless the name ends in _deg.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

PI = math.pi


def inv(a: float) -> float:
    return math.tan(a) - a


def inv_inverse(y: float) -> float:
    """alpha with inv(alpha) = y (Newton)."""
    a = (3 * y) ** (1 / 3) if y > 0 else 0.0
    for _ in range(40):
        f = math.tan(a) - a - y
        a -= f / (math.tan(a) ** 2)
    return a


# ---------------------------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class Gear:
    z: int
    x: float = 0.0  # profile shift coefficient (normal)
    b: float = 20.0  # face width, mm
    da: float | None = None  # tip diameter (None: d + 2 mn (haP + x))
    material: str = "IF"  # ISO 6336-5 class: Eh (case carb.), IF (induction / flame), NT, V (through), ...
    sigma_hlim: float = 1100.0  # N/mm^2
    sigma_flim: float = 300.0  # N/mm^2 (nominal stress number; sigma_FE = Y_ST sigma_Flim)
    rz_flank: float = 4.0  # um
    rz_root: float = 16.0  # um
    E: float = 206_000.0
    nu: float = 0.3
    q_iso: int = 6  # ISO 1328-1 accuracy grade
    hand: str = "R"


@dataclass(frozen=True)
class Rack:
    """Basic rack of the generating tool, coefficients of m_n (ISO 53 profile A: 1.0 / 1.25 / 0.38)."""

    haP: float = 1.0
    hfP: float = 1.25
    rhofP: float = 0.38
    spr: float = 0.0  # residual undercut, mm


@dataclass(frozen=True)
class Pair:
    g1: Gear
    g2: Gear
    mn: float
    alpha_n: float  # rad
    beta: float  # rad (at the reference circle)
    rack: Rack = field(default_factory=Rack)
    a: float | None = None  # centre distance (None: from x1 + x2)
    b_eff: float | None = None  # contact face width (None: min(b1, b2))
    double_helical: bool = False  # b_eff is then the total width; eps_beta uses b/2

    # ---------------------------------------------------------------- basic geometry
    @property
    def u(self) -> float:
        return self.g2.z / self.g1.z

    @property
    def alpha_t(self) -> float:
        return math.atan(math.tan(self.alpha_n) / math.cos(self.beta))

    @property
    def mt(self) -> float:
        return self.mn / math.cos(self.beta)

    @property
    def beta_b(self) -> float:
        return math.asin(math.sin(self.beta) * math.cos(self.alpha_n))

    def d(self, k: int) -> float:
        return (self.g1, self.g2)[k].z * self.mt

    def db(self, k: int) -> float:
        return self.d(k) * math.cos(self.alpha_t)

    def da(self, k: int) -> float:
        g = (self.g1, self.g2)[k]
        return g.da if g.da is not None else self.d(k) + 2 * self.mn * (self.rack.haP + g.x)

    @property
    def alpha_wt(self) -> float:
        if self.a is not None:
            return math.acos((self.d(0) + self.d(1)) / 2 * math.cos(self.alpha_t) / self.a)
        y = inv(self.alpha_t) + 2 * math.tan(self.alpha_n) * (self.g1.x + self.g2.x) / (self.g1.z + self.g2.z)
        return inv_inverse(y)

    @property
    def aw(self) -> float:
        if self.a is not None:
            return self.a
        return (self.d(0) + self.d(1)) / 2 * math.cos(self.alpha_t) / math.cos(self.alpha_wt)

    def dw(self, k: int) -> float:
        return self.db(k) / math.cos(self.alpha_wt)

    @property
    def b(self) -> float:
        return self.b_eff if self.b_eff is not None else min(self.g1.b, self.g2.b)

    @property
    def pbt(self) -> float:
        return PI * self.mt * math.cos(self.alpha_t)

    @property
    def eps_alpha(self) -> float:
        g = (math.sqrt(self.da(0) ** 2 - self.db(0) ** 2) + math.sqrt(self.da(1) ** 2 - self.db(1) ** 2)) / 2 \
            - self.aw * math.sin(self.alpha_wt)
        return g / self.pbt

    @property
    def g_alpha(self) -> float:
        return self.eps_alpha * self.pbt

    @property
    def eps_beta(self) -> float:
        bb = self.b / 2 if self.double_helical else self.b
        return bb * math.sin(self.beta) / (PI * self.mn)

    @property
    def eps_gamma(self) -> float:
        return self.eps_alpha + self.eps_beta

    def zn(self, k: int) -> float:
        return (self.g1, self.g2)[k].z / (math.cos(self.beta_b) ** 2 * math.cos(self.beta))

    def v(self, n1_rpm: float) -> float:
        """Pitch-line velocity at the reference circle, m/s."""
        return PI * self.d(0) * n1_rpm / 60_000.0


# ---------------------------------------------------------------------------------------------- part 2 factors
def z_h(p: Pair) -> float:
    return math.sqrt(2 * math.cos(p.beta_b) * math.cos(p.alpha_wt) / (math.cos(p.alpha_t) ** 2 * math.sin(p.alpha_wt)))


def z_e(p: Pair) -> float:
    g1, g2 = p.g1, p.g2
    return math.sqrt(1 / (PI * ((1 - g1.nu ** 2) / g1.E + (1 - g2.nu ** 2) / g2.E)))


def z_eps(p: Pair) -> float:
    ea, eb = p.eps_alpha, p.eps_beta
    if eb >= 1:
        return math.sqrt(1 / ea)
    return math.sqrt((4 - ea) / 3 * (1 - eb) + eb / ea)


def z_beta(p: Pair) -> float:
    return 1 / math.sqrt(math.cos(p.beta))


def z_bd(p: Pair) -> tuple[float, float]:
    """Single pair tooth contact factors Z_B (pinion) and Z_D (wheel)."""
    ea, eb = p.eps_alpha, p.eps_beta
    r1 = math.sqrt(p.da(0) ** 2 / p.db(0) ** 2 - 1)
    r2 = math.sqrt(p.da(1) ** 2 / p.db(1) ** 2 - 1)
    z1, z2 = p.g1.z, p.g2.z
    tw = math.tan(p.alpha_wt)
    m1 = tw / math.sqrt((r1 - 2 * PI / z1) * (r2 - (ea - 1) * 2 * PI / z2))
    m2 = tw / math.sqrt((r2 - 2 * PI / z2) * (r1 - (ea - 1) * 2 * PI / z1))
    if eb >= 1:
        return 1.0, 1.0
    zb = max(1.0, m1 - eb * (m1 - 1))
    zd = max(1.0, m2 - eb * (m2 - 1))
    return zb, zd


def _czl(shlim: float) -> float:
    if shlim < 850:
        return 0.83
    if shlim > 1200:
        return 0.91
    return 0.08 * (shlim - 850) / 350 + 0.83


def z_l(shlim: float, nu40: float) -> float:
    c = _czl(shlim)
    return c + 4 * (1 - c) / (1.2 + 134 / nu40) ** 2


def z_v(shlim: float, v: float) -> float:
    c = _czl(shlim) + 0.02
    return c + 2 * (1 - c) / math.sqrt(0.8 + 32 / v)


def rho_red(p: Pair) -> float:
    """Relative radius of curvature at the pitch point (transverse section), mm."""
    r1 = 0.5 * p.db(0) * math.tan(p.alpha_wt)
    r2 = 0.5 * p.db(1) * math.tan(p.alpha_wt)
    return r1 * r2 / (r1 + r2) / math.cos(p.beta_b)


def z_r(p: Pair, shlim: float) -> float:
    rz = 0.5 * (p.g1.rz_flank + p.g2.rz_flank)
    rz10 = rz * (10 / rho_red(p)) ** (1 / 3)
    if shlim < 850:
        c = 0.15
    elif shlim > 1200:
        c = 0.08
    else:
        c = 0.32 - 0.0002 * shlim
    return (3 / rz10) ** c


# ISO 6336-2 Table 2 / ISO 6336-3 Table 3 S-N curves, (N_L, factor) knots, log-log interpolation.
ZNT_CURVES = {
    # St, V, GGG (perl., bai.), GTS (perl.), Eh, IF: only limited pitting permitted = no
    "Eh": [(1e5, 1.6), (5e7, 1.0), (1e10, 0.85)],
    "IF": [(1e5, 1.6), (5e7, 1.0), (1e10, 0.85)],
    "V": [(1e5, 1.6), (5e7, 1.0), (1e10, 0.85)],
    "NT": [(1e5, 1.3), (2e6, 1.0), (1e10, 0.85)],
}
YNT_CURVES = {
    "Eh": [(1e3, 2.5), (3e6, 1.0), (1e10, 0.85)],
    "IF": [(1e3, 2.5), (3e6, 1.0), (1e10, 0.85)],
    "V": [(1e4, 2.5), (3e6, 1.0), (1e10, 0.85)],
    "NT": [(1e3, 1.6), (3e6, 1.0), (1e10, 0.85)],
}


def _sn(curve, nl: float) -> float:
    n = np.array([c[0] for c in curve])
    f = np.array([c[1] for c in curve])
    if nl <= n[0]:
        return float(f[0])
    if nl >= n[-1]:
        return float(f[-1])
    return float(np.exp(np.interp(np.log(nl), np.log(n), np.log(f))))


def z_nt(material: str, nl: float) -> float:
    return _sn(ZNT_CURVES[material], nl)


def y_nt(material: str, nl: float) -> float:
    return _sn(YNT_CURVES[material], nl)


def cycles_for_factor(curve, f: float) -> float:
    """Inverse S-N: number of cycles at which the life factor equals f (inf below the 1e10 floor)."""
    n = np.array([c[0] for c in curve])
    fs = np.array([c[1] for c in curve])
    if f >= fs[0]:
        return float(n[0]) * (fs[0] / f) ** 50  # steep static plateau: effectively immediate failure
    if f <= fs[-1]:
        return math.inf
    lf, ln = np.log(fs[::-1]), np.log(n[::-1])
    return float(np.exp(np.interp(np.log(f), lf, ln)))


# ---------------------------------------------------------------------------------------------- part 3 factors
@dataclass
class ToothForm:
    yf: float
    ys: float
    sfn: float
    hfe: float
    rhof: float
    qs: float
    alpha_fen: float


def tooth_form(p: Pair, k: int) -> ToothForm:
    """ISO 6336-3 method B, external gear generated by a rack (load at the outer point of single contact)."""
    g = (p.g1, p.g2)[k]
    mn, an, rk = p.mn, p.alpha_n, p.rack
    hfp, rhofp = rk.hfP * mn, rk.rhofP * mn
    zn = p.zn(k)
    E = PI / 4 * mn - hfp * math.tan(an) + rk.spr / math.cos(an) - (1 - math.sin(an)) * rhofp / math.cos(an)
    G = rhofp / mn - hfp / mn + g.x
    H = 2 / zn * (PI / 2 - E / mn) - PI / 3
    th = PI / 6
    for _ in range(60):
        th = 2 * G / zn * math.tan(th) - H
    sfn = mn * (zn * math.sin(PI / 3 - th) + math.sqrt(3) * (G / math.cos(th) - rhofp / mn))
    rhof = mn * (rhofp / mn + 2 * G ** 2 / (math.cos(th) * (zn * math.cos(th) ** 2 - 2 * G)))
    # virtual gear at the outer point of single tooth contact
    dn = mn * zn
    dbn = dn * math.cos(an)
    dan = dn + p.da(k) - p.d(k)
    ean = p.eps_alpha / math.cos(p.beta_b) ** 2
    zz = g.z
    den = 2 * math.sqrt((math.sqrt((dan / 2) ** 2 - (dbn / 2) ** 2) - PI * p.d(k) * math.cos(p.beta) * math.cos(an)
                         / zz * (ean - 1)) ** 2 + (dbn / 2) ** 2)
    aen = math.acos(dbn / den)
    ge = (0.5 * PI + 2 * g.x * math.tan(an)) / zn + inv(an) - inv(aen)
    afen = aen - ge
    hfe = 0.5 * mn * ((math.cos(ge) - math.sin(ge) * math.tan(afen)) * den / mn - zn * math.cos(PI / 3 - th)
                      - G / math.cos(th) + rhofp / mn)
    yf = 6 * (hfe / mn) * math.cos(afen) / ((sfn / mn) ** 2 * math.cos(an))
    L = sfn / hfe
    qs = sfn / (2 * rhof)
    ys = (1.2 + 0.13 * L) * qs ** (1 / (1.21 + 2.3 / L))
    return ToothForm(yf, ys, sfn, hfe, rhof, qs, afen)


def y_beta(p: Pair) -> float:
    eb = min(p.eps_beta, 1.0)
    bd = min(math.degrees(p.beta), 30.0)
    return (1 - eb * bd / 120) / math.cos(math.radians(bd)) ** 3


def y_delta_rel_t(qs: float, material: str) -> float:
    """Relative notch sensitivity (ISO 6336-3, static stress-gradient method, case/surface hardened rho' = 0.003)."""
    rho_p = {"Eh": 0.0030, "IF": 0.0030, "NT": 0.1005, "V": 0.0281}.get(material, 0.0030)
    chi = (1 + 2 * qs) / 5
    chi_t = (1 + 2 * 2.5) / 5
    return (1 + math.sqrt(rho_p * chi)) / (1 + math.sqrt(rho_p * chi_t))


def y_r_rel_t(rz: float, material: str) -> float:
    if material in ("Eh", "IF", "V"):
        return 1.674 - 0.529 * (rz + 1) ** 0.1 if rz > 1 else 1.12
    return 4.299 - 3.259 * (rz + 1) ** 0.0058


def y_x(mn: float, material: str) -> float:
    if material in ("Eh", "IF", "NT"):
        return min(1.0, max(0.8, 1.05 - 0.01 * mn))
    return min(1.0, max(0.85, 1.03 - 0.006 * mn))


# ---------------------------------------------------------------------------------------------- part 1 factors
def iso1328(d: float, b: float, mn: float, q: int) -> dict:
    """ISO 1328-1:1995 tolerances (um) for grade q (JIS B 1702-1:1998 uses the same grades)."""
    f = 2 ** ((q - 5) / 2)
    r = lambda x: round(x * 2) / 2  # noqa: E731 - rounded to 0.5 um (grades 5-)
    return {
        "fpt": r(f * (0.3 * (mn + 0.4 * math.sqrt(d)) + 4)),
        "ffa": r(f * (2.5 * math.sqrt(mn) + 0.17 * math.sqrt(d) + 0.5)),
        "fHb": r(f * (0.07 * math.sqrt(d) + 0.45 * math.sqrt(b) + 3)),
        "Fb": r(f * (0.1 * math.sqrt(d) + 0.63 * math.sqrt(b) + 4.2)),
    }


def single_stiffness(p: Pair) -> float:
    """c' (N/mm/um), ISO 6336-1 method B for solid steel gears, basic rack correction C_B."""
    zn1, zn2 = p.zn(0), p.zn(1)
    x1, x2 = p.g1.x, p.g2.x
    q = (0.04723 + 0.15551 / zn1 + 0.25791 / zn2 - 0.00635 * x1 - 0.11654 * x1 / zn1 - 0.00193 * x2
         - 0.24188 * x2 / zn2 + 0.00529 * x1 ** 2 + 0.00182 * x2 ** 2)
    cth = 1 / q
    cm, cr = 0.8, 1.0
    cb = (1 + 0.5 * (1.2 - p.rack.hfP)) * (1 - 0.02 * (20 - math.degrees(p.alpha_n)))
    return cth * cm * cr * cb * math.cos(p.beta)


def mesh_stiffness(p: Pair) -> float:
    """c_gamma_alpha (N/mm/um)."""
    return single_stiffness(p) * (0.75 * p.eps_alpha + 0.25)


@dataclass
class LoadCase:
    T1: float  # pinion torque, N m
    n1: float  # pinion speed, rpm
    KA: float = 1.0
    nu40: float = 100.0  # mm^2/s
    life_cycles: tuple[float, float] | None = None  # (N_L1, N_L2) for Z_NT / Y_NT (None: endurance at 1e10)
    static: bool = False  # use the static (N_L <= 1e5 / 1e3) life factors
    # misalignment / support (method C): pinion bearing span l, offset s, shaft dia
    K_prime: float = 0.48
    l_span: float = 60.0
    s_offset: float = 0.0
    d_shaft: float = 20.0
    reverse_bending_YM: float = 1.0
    S_Hmin: float = 1.0
    S_Fmin: float = 1.0


def k_v(p: Pair, Ft: float, KA: float, n1: float) -> tuple[float, dict]:
    """ISO 6336-1 method B (solid gears, rho = 7.83e-6 kg/mm^3)."""
    rho = 7.83e-6
    dm1 = 0.5 * (p.da(0) + p.d(0) - 2.5 * p.mn + 2 * p.g1.x * p.mn)  # mean of tip and root, approx
    dm2 = 0.5 * (p.da(1) + p.d(1) - 2.5 * p.mn + 2 * p.g2.x * p.mn)
    m1 = PI / 8 * rho * dm1 ** 4 / p.db(0) ** 2
    m2 = PI / 8 * rho * dm2 ** 4 / p.db(1) ** 2
    mred = m1 * m2 / (m1 + m2)
    cg = mesh_stiffness(p)
    nE1 = 30_000 / (PI * p.g1.z) * math.sqrt(cg / mred)
    N = n1 / nE1
    tol1 = iso1328(p.d(0), p.g1.b, p.mn, p.g1.q_iso)
    tol2 = iso1328(p.d(1), p.g2.b, p.mn, p.g2.q_iso)
    fpb = max(tol1["fpt"], tol2["fpt"]) * math.cos(p.alpha_t)
    ffa = max(tol1["ffa"], tol2["ffa"])
    hardened = p.g1.material in ("Eh", "IF", "NT")
    ya = 0.075 * fpb if hardened else 160 / p.g1.sigma_hlim * fpb
    yf = ya
    cp = single_stiffness(p)
    load = max(Ft * KA / p.b, 50.0)  # ISO: if F_t K_A / b < 50 N/mm, use 50
    Bp = cp * (fpb - ya) / load
    Bf = cp * (ffa - yf) / load
    Ca = 0.0  # no tip relief on catalogue gears
    Bk = abs(1 - cp * Ca / load)
    eg = p.eps_gamma
    if eg <= 2:
        cv1, cv2, cv3 = 0.32, 0.34, 0.23
        cv5, cv6, cv7 = 0.47, 0.47, 0.75
    else:
        cv1, cv2, cv3 = 0.32, 0.57 / (eg - 0.3), 0.096 / (eg - 1.56)
        cv5, cv6 = 0.47, 0.12 / (eg - 1.74)
        cv7 = 1.0 if eg <= 2.5 else 0.125 * math.sin(PI * (eg - 2)) + 0.875
    cv4 = 0.90 if eg <= 2 else (0.57 - 0.05 * eg) / (eg - 1.44)
    K = cv1 * Bp + cv2 * Bf + cv3 * Bk
    ns = 0.5 + 0.35 * math.sqrt(load / 100) if load < 100 else 0.85
    if N <= ns:
        kv = N * K + 1
        rng = "subcritical"
    elif N <= 1.15:
        kv = cv1 * Bp + cv2 * Bf + cv4 * Bk + 1
        rng = "main resonance"
    elif N < 1.5:
        kvs = cv1 * Bp + cv2 * Bf + cv4 * Bk + 1
        kvh = cv5 * Bp + cv6 * Bf + cv7
        kv = kvh + (kvs - kvh) / 0.35 * (1.5 - N)
        rng = "intermediate"
    else:
        kv = cv5 * Bp + cv6 * Bf + cv7
        rng = "supercritical"
    return min(kv, 2.0), {"N": N, "nE1_rpm": nE1, "range": rng, "c_prime": cp, "c_gamma": cg, "fpb": fpb,
                          "ffa": ffa, "Bp": Bp, "Bf": Bf, "Bk": Bk}


def k_h_beta(p: Pair, Ft: float, KA: float, KV: float, lc: LoadCase) -> tuple[float, float, dict]:
    """Method C: F_betax = 1.33 f_sh + f_ma, f_ma = f_Hbeta (no lead adjustment), running-in y_beta."""
    Fm = Ft * KA * KV
    w = Fm / p.b
    d1 = p.d(0)
    gam = (abs(1 + lc.K_prime * lc.l_span * lc.s_offset / d1 ** 2 * (d1 / lc.d_shaft) ** 4 - 0.3) + 0.3) \
        * (p.b / d1) ** 2
    fsh = w * 0.023 * gam
    fma = max(iso1328(d1, p.g1.b, p.mn, p.g1.q_iso)["fHb"], iso1328(p.d(1), p.g2.b, p.mn, p.g2.q_iso)["fHb"])
    fbx = max(1.33 * fsh + fma, 0.005 * w)
    yb = min(0.15 * fbx, 6.0) if p.g1.material in ("Eh", "IF", "NT") else min(320 / p.g1.sigma_hlim * fbx, 25.6)
    fby = fbx - yb
    cgb = 0.85 * mesh_stiffness(p)
    r = fby * cgb / (2 * w)
    khb = 1 + r if r <= 1 else math.sqrt(2 * fby * cgb / w)
    h = p.mn * (p.rack.haP + p.rack.hfP)
    bh = p.b / h
    nf = bh ** 2 / (1 + bh + bh ** 2)
    kfb = khb ** nf
    return khb, kfb, {"fsh": fsh, "fma": fma, "Fbx": fbx, "Fby": fby, "NF": nf}


def k_h_alpha(p: Pair, Ft: float, KA: float, KV: float, KHb: float) -> tuple[float, float]:
    fth = Ft * KA * KV * KHb
    tol = iso1328(max(p.d(0), p.d(1)), p.b, p.mn, max(p.g1.q_iso, p.g2.q_iso))
    fpb = tol["fpt"] * math.cos(p.alpha_t)
    ya = 0.075 * fpb
    cg = mesh_stiffness(p)
    eg = p.eps_gamma
    if eg <= 2:
        k = eg / 2 * (0.9 + 0.4 * cg * (fpb - ya) / (fth / p.b))
    else:
        k = 0.9 + 0.4 * math.sqrt(2 * (eg - 1) / eg) * cg * (fpb - ya) / (fth / p.b)
    ze = z_eps(p)
    kh = min(max(k, 1.0), eg / (p.eps_alpha * ze ** 2))
    kf = min(max(k, 1.0), eg / (0.25 * p.eps_alpha + 0.75))
    return kh, kf


# ---------------------------------------------------------------------------------------------- rating
def rate(p: Pair, lc: LoadCase, K: dict | None = None) -> dict:
    """Full rating of a pair for one load case. K may override any of KV, KHb, KFb, KHa, KFa (tests)."""
    K = dict(K or {})
    Ft = 2000 * lc.T1 / p.d(0)
    v = p.v(lc.n1)
    kv_info = {}
    KV = K.get("KV")
    if KV is None:
        KV, kv_info = k_v(p, Ft, lc.KA, lc.n1)
    if "KHb" in K:
        KHb, KFb, kb_info = K["KHb"], K.get("KFb", K["KHb"]), {}
    else:
        KHb, KFb, kb_info = k_h_beta(p, Ft, lc.KA, KV, lc)
    if "KHa" in K:
        KHa, KFa = K["KHa"], K.get("KFa", K["KHa"])
    else:
        KHa, KFa = k_h_alpha(p, Ft, lc.KA, KV, KHb)
    ZH, ZE, Zeps, Zb = z_h(p), z_e(p), z_eps(p), z_beta(p)
    ZB, ZD = z_bd(p)
    sh0 = ZH * ZE * Zeps * Zb * math.sqrt(Ft / (p.d(0) * p.b) * (p.u + 1) / p.u)
    kfac = math.sqrt(lc.KA * KV * KHb * KHa)
    shw = sh0 * kfac
    out = {"Ft": Ft, "v": v, "KA": lc.KA, "KV": KV, "KHb": KHb, "KFb": KFb, "KHa": KHa, "KFa": KFa,
           "ZH": ZH, "ZE": ZE, "Zeps": Zeps, "Zbeta": Zb, "ZB": ZB, "ZD": ZD, "sigma_H0": sh0, "sigma_Hw": shw,
           "eps_alpha": p.eps_alpha, "eps_beta": p.eps_beta, "kv_info": kv_info, "kb_info": kb_info, "gears": []}
    yb = y_beta(p)
    out["Ybeta"] = yb
    for k, g in enumerate((p.g1, p.g2)):
        tf = tooth_form(p, k)
        sH = (ZB, ZD)[k] * shw
        if lc.static:
            znt, ynt = z_nt(g.material, 1e5), y_nt(g.material, 1e3)
        elif lc.life_cycles is None:
            znt, ynt = z_nt(g.material, 1e10), y_nt(g.material, 1e10)
        else:
            znt, ynt = z_nt(g.material, lc.life_cycles[k]), y_nt(g.material, lc.life_cycles[k])
        ZL, ZV = z_l(g.sigma_hlim, lc.nu40), z_v(g.sigma_hlim, v)
        ZR = z_r(p, g.sigma_hlim)
        if lc.static:  # ISO 6336-2: at the static stress the lubricant/roughness/speed factors are 1
            ZL = ZV = ZR = 1.0
        sHG = g.sigma_hlim * znt * ZL * ZV * ZR * 1.0 * 1.0
        sF0 = Ft / (p.b * p.mn) * tf.yf * tf.ys * yb
        sF = sF0 * lc.KA * KV * KFb * KFa
        yd = y_delta_rel_t(tf.qs, g.material)
        yr = y_r_rel_t(g.rz_root, g.material)
        yx = y_x(p.mn, g.material)
        if lc.static:  # static: Y_deltarelT from the static column is ~1, Y_RrelT = Y_X = 1
            yd = 1.0
            yr = yx = 1.0
        sFG = g.sigma_flim * 2.0 * ynt * yd * yr * yx * lc.reverse_bending_YM
        out["gears"].append({
            "z": g.z, "YF": tf.yf, "YS": tf.ys, "sFn": tf.sfn, "hFe": tf.hfe, "rhoF": tf.rhof, "qs": tf.qs,
            "sigma_H": sH, "ZNT": znt, "ZL": ZL, "ZV": ZV, "ZR": ZR, "sigma_HG": sHG, "S_H": sHG / sH,
            "sigma_F0": sF0, "sigma_F": sF, "YNT": ynt, "YdrelT": yd, "YRrelT": yr, "YX": yx, "sigma_FG": sFG,
            "S_F": sFG / sF,
        })
    return out


# ---------------------------------------------------------------------------------------------- ISO 6336-6
def miner_damage(p: Pair, bins: list[tuple[float, float, float]], KA: float = 1.0, nu40: float = 100.0,
                 lc_template: LoadCase | None = None, YM: float = 1.0) -> dict:
    """Palmgren-Miner damage per gear for (T1 N m, n1 rpm, pinion load cycles) bins, ISO 6336-6.

    The stress of every bin is computed with its own K factors; the allowable cycles come from the same S-N
    curve as Z_NT / Y_NT (the bin's stress / (sigma_lim x other factors) = life factor -> N). Each gear's cycle
    count is the pinion count / u for the wheel. Returns damage sums (1.0 = failure) for flank and root."""
    lc0 = lc_template or LoadCase(T1=1.0, n1=1.0)
    D = {"H": [0.0, 0.0], "F": [0.0, 0.0]}
    for T1, n1, N1 in bins:
        if T1 <= 0 or N1 <= 0:
            continue
        lc = replace(lc0, T1=T1, n1=max(n1, 1.0), KA=KA, nu40=nu40, life_cycles=(1e10, 1e10), reverse_bending_YM=YM)
        r = rate(p, lc)
        for k, g in enumerate((p.g1, p.g2)):
            gr = r["gears"][k]
            n_k = N1 if k == 0 else N1 / p.u
            # factor the stress demands from the S-N curve (life factor = sigma / (limit x other factors))
            fH = gr["sigma_H"] / (gr["sigma_HG"] / gr["ZNT"])
            fF = gr["sigma_F"] / (gr["sigma_FG"] / gr["YNT"])
            D["H"][k] += n_k / cycles_for_factor(ZNT_CURVES[g.material], fH)
            D["F"][k] += n_k / cycles_for_factor(YNT_CURVES[g.material], fF)
    return D
