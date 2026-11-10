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
# DESIGN.md 11 (10 Nov, tyres): peak friction 0.8 dry / 0.45 wet; no MF data exists for these tyres, so every
# result is reported across a band and safety-critical ones must pass at its worst corner.  A corner scales all
# stiffnesses together (radial kz, slip Kx, cornering Ky, camber Kg: one carcass, so they move together) and the
# grip level; the surface sets the nominal peak friction.
SURFACE_MU = {"dry": 0.80, "wet": 0.45}
BAND = 0.20  # +-20 % (the owner's band is 20-25 %; pass band=0.25 for the wide band)
CORNERS = {
    "nominal": (1.0, 1.0),  # (stiffness factor sign, grip factor sign) -> 1 + sign * band
    "soft_low": (-1.0, -1.0),  # softer carcass, less grip: worst for handling and stability margins
    "stiff_high": (1.0, 1.0),  # stiffer, grippier: worst for peak loads into the frame
}


def band_overrides(raw: dict, corner: str = "nominal", surface: str = "dry", band: float = BAND,
                   rear_kz_factor: float = 1.0) -> dict:
    """``model.load`` overrides for one tyre-band corner on one surface."""
    sk, sg = CORNERS[corner]
    if corner == "nominal":
        sk = sg = 0.0
    kf, gf = 1.0 + sk * band, 1.0 + sg * band
    mu = SURFACE_MU[surface] * gf
    out = {}
    for w in ("front", "rear"):
        p = raw["tyres"][w]
        o = {"mux": mu, "muy": mu, "Kx": p["Kx"] * kf, "Ky": p["Ky"] * kf, "Kg": p["Kg"] * kf, "kz": p["kz"] * kf}
        if w == "rear":
            o["kz"] *= rear_kz_factor
        out[w] = o
    return {"tyres": out}
