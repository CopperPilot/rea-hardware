"""Motorcycle Magic Formula tyre (steady state) used with first-order relaxation states.

Structure after Sharp, Evangelou & Limebeer (2004), "Advances in the modelling of motorcycle dynamics",
Multibody System Dynamics 12:251-283, and Pacejka (2012) ch. 11:

    Fx0 = Dx sin(Cx atan(Bx k - Ex (Bx k - atan(Bx k))))
    Fy0 = Dy sin(Cy atan(By a - Ey (By a - atan(By a))) + Cg atan(Bg g - Eg (Bg g - atan(Bg g))))
    Fx  = Fx0 cos(Cxa atan(Bxa a)),   Fy = Fy0 cos(Cyk atan(Byk k))           (combined slip)
    Mz  = -t(a) Fy_slip + ktw Fz g                                             (aligning + twisting)

with D = mu Fz (mu load-sensitive), B = K / (C mu) so that the slope at the origin is the normalized slip /
cornering / camber stiffness K times Fz.  Slip k and a are the relaxed (transient) slips, see multibody.py.
Parameters are dimensionless, so a parameter set scales with load.  See data/rough_scooter.yaml for provenance.
"""

from __future__ import annotations

from math import atan, cos, sin


class MFTyre:
    def __init__(self, prm: dict):
        self.p = dict(prm)
        q = self.p
        self.Fz0 = q["Fz0"]

    def forces(self, Fz: float, kappa: float, alpha: float, gamma: float, Vx: float):
        """Return (Fx, Fy, Mz, Fy_camber_part) in the contact frame (x forward, y left, z road normal)."""
        q = self.p
        if Fz <= 0.0:
            return 0.0, 0.0, 0.0, 0.0
        dfz = (Fz - self.Fz0) / self.Fz0
        mux = q["mux"] * (1 + q["dmu"] * dfz)
        muy = q["muy"] * (1 + q["dmu"] * dfz)
        Cx, Cy, Cg = q["Cx"], q["Cy"], q["Cg"]
        Bx = q["Kx"] / (Cx * mux)
        By = q["Ky"] / (Cy * muy)
        Bg = q["Kg"] / (Cg * muy) if Cg > 0 else 0.0
        bk = Bx * kappa
        Fx0 = mux * Fz * sin(Cx * atan(bk - q["Ex"] * (bk - atan(bk))))
        ba = By * alpha
        bg = Bg * gamma
        phi_a = Cy * atan(ba - q["Ey"] * (ba - atan(ba)))
        phi_g = Cg * atan(bg - q["Eg"] * (bg - atan(bg))) if Cg > 0 else 0.0
        Dy = muy * Fz
        Fy0 = Dy * sin(phi_a + phi_g)
        Fyg = Dy * sin(phi_g)
        Gxa = cos(q["Cxa"] * atan(q["Bxa"] * alpha))
        Gyk = cos(q["Cyk"] * atan(q["Byk"] * kappa))
        Fx = Fx0 * Gxa
        Fy = Fy0 * Gyk
        Fy_slip = Fy - Fyg * Gyk
        t = q["t0"] * cos(atan(q["Bt"] * alpha))
        Mz = -t * Fy_slip + q["ktw"] * Fz * gamma
        return Fx, Fy, Mz, Fyg * Gyk


# ------------------------------------------------------------------------------------------ uncertainty band
# DESIGN.md 11 (10 Nov, tyres): no Magic Formula data exists for these tyres and no paid papers / tests, so every
# parameter carries an open-literature band.  Every event can run at the nominal set and at band corners;
# safety-critical results (wobble / weave, braking, lean clearance, frame peak loads) are judged at the worst corner,
# everything else is reported across the band.
#
# Band per parameter (applied to both tyres).  ("abs", lo, hi): the band is the interval itself and the nominal in
# rough_scooter.yaml is its midpoint; ("rel", r): nominal x (1 -+ r).
#   kz       vertical stiffness: nominal 110 kN/m front at 26 psi, 125 kN/m rear at 30 psi (owner, 10 Nov; the same
#            numbers as structure/vehicle_p1.yaml); band +-20 % (owner's band 20-25 %; the structure runs +-25 %).
#   Ky       cornering stiffness / Fz: 11-15.5 /rad (owner's band).
#   Kg       camber stiffness / Fz: 0.9-1.3 /rad (owner's band).
#   sigma_a  lateral relaxation length: 54-96 mm (owner's band).
#   fr       rolling resistance: 9-14 N/kN (owner's band).
#   Kx       longitudinal slip stiffness: +-20 % [ASSUMED: no band given; moves with the carcass].
#   mu       grip level about the surface value: +-20 % [ASSUMED: kept from the phase-1 renderer work; the owner
#            gave surface values only, so this is an open question].
SURFACE_MU = {"dry": 0.80, "wet": 0.45, "painted": 0.40, "gravel": 0.35}  # owner, 10 Nov (painted = wet markings)
BANDS = {
    "kz": ("rel", 0.20),
    "Kx": ("rel", 0.20),
    "Ky": ("abs", 11.0, 15.5),
    "Kg": ("abs", 0.9, 1.3),
    "sigma_a": ("abs", 0.054, 0.096),
    "fr": ("abs", 0.009, 0.014),
    "mu": ("rel", 0.20),
}
BAND = 0.20  # relative half-width of the "rel" parameters (callers may pass band= to widen it)
# Named corners: +1 = top of the band, -1 = bottom, 0 = nominal.  "soft" = soft, lagging carcass: low stiffnesses,
# long relaxation length, high rolling resistance, low grip.
_SOFT = {"kz": -1, "Kx": -1, "Ky": -1, "Kg": -1, "sigma_a": +1, "fr": +1, "mu": -1}
CORNERS = {
    "nominal": {},
    "soft_low": _SOFT,  # worst for handling margins and grip-limited events
    "stiff_high": {k: -v for k, v in _SOFT.items()},  # worst for peak loads into the frame
}
# Parameters that set the lateral (weave / wobble) eigenvalues: the stability check runs all 2^3 corners of these.
STABILITY_PARAMS = ("Ky", "Kg", "sigma_a")


def band_value(nominal: float, param: str, sign: int, band: float | None = None) -> float:
    spec = BANDS[param]
    if sign == 0:
        return nominal
    if spec[0] == "rel":
        r = spec[1] if band is None else band
        return nominal * (1.0 + sign * r)
    return spec[2] if sign > 0 else spec[1]


def corner_overrides(raw: dict, signs: dict, surface: str = "dry", band: float | None = None,
                     rear_kz_factor: float = 1.0) -> dict:
    """``model.load`` overrides for an arbitrary band corner {param: -1 / 0 / +1} on one surface."""
    out = {}
    for w in ("front", "rear"):
        p = raw["tyres"][w]
        mu = band_value(SURFACE_MU[surface], "mu", signs.get("mu", 0), band)
        o = {"mux": mu, "muy": mu}
        for k in ("kz", "Kx", "Ky", "Kg", "sigma_a", "fr"):
            o[k] = band_value(p[k], k, signs.get(k, 0), band)
        if w == "rear":
            o["kz"] *= rear_kz_factor
        out[w] = o
    return {"tyres": out}


def band_overrides(raw: dict, corner: str = "nominal", surface: str = "dry", band: float | None = None,
                   rear_kz_factor: float = 1.0) -> dict:
    """``model.load`` overrides for one named tyre-band corner on one surface."""
    return corner_overrides(raw, CORNERS[corner], surface, band, rear_kz_factor)


def stability_corners() -> dict:
    """All 2^3 corners of the parameters that set weave / wobble, e.g. {'Ky+ Kg- sigma_a+': {...}}."""
    import itertools

    out = {}
    for signs in itertools.product((-1, 1), repeat=len(STABILITY_PARAMS)):
        d = dict(zip(STABILITY_PARAMS, signs, strict=True))
        out[" ".join(f"{k}{'+' if v > 0 else '-'}" for k, v in d.items())] = d
    return out
