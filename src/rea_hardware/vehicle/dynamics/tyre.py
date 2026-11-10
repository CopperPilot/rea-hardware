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
