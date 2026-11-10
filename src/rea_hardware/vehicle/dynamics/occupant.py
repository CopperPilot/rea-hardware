"""Seated occupant (rider / pillion) anthropometry: segment lengths, masses, CoMs and inertias.

Segment parameters are de Leva (1996), "Adjustments to Zatsiorsky-Seluyanov's segment inertia parameters",
J. Biomechanics 29(9):1223-1230, Table 4 (males): mass fraction of body mass, CoM position as a fraction of the
segment length from the first (cranial / proximal) landmark, and radii of gyration as fractions of the segment
length about the sagittal (x, front-back), transverse (y, side-side) and longitudinal (along the segment) axes.
De Leva's reference male is 73.0 kg / 1741 mm; we scale lengths to the occupant's stature and masses to his mass.

The occupant is a generic 50th-percentile adult male (1750 mm, 75 kg = the DESIGN.md event rider).  The same
numbers drive both the dynamics (upper-body mass properties for the lean / hunch DOFs) and the rendered dummy
(segment lengths), so what is drawn is what is simulated.

Seated posture: H-point (hip joint centre) on the seat, trunk tilted ``trunk_tilt`` forward of vertical, arms to
the grips, feet on the floorboard.  The *upper body* that leans on the hip joint is head + neck, upper and mid
trunk and both arms (49.1 % of body mass).  The lower trunk (pelvis), thighs, shanks and feet stay on the seat.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# name: (mass fraction, CoM fraction from first landmark, r_sag, r_trans, r_long, length [mm] for the 1741 mm male)
DE_LEVA_MALE = {
    "head": (0.0694, 0.5002, 0.303, 0.315, 0.261, 242.9),  # VERT -> CERV (head + neck)
    "upper_trunk": (0.1596, 0.5066, 0.505, 0.320, 0.465, 242.1),  # CERV -> XYPH
    "mid_trunk": (0.1633, 0.4502, 0.482, 0.383, 0.468, 215.5),  # XYPH -> OMPH
    "lower_trunk": (0.1117, 0.6115, 0.615, 0.551, 0.587, 145.7),  # OMPH -> MIDH
    "upper_arm": (0.0271, 0.5772, 0.285, 0.269, 0.158, 281.7),  # SJC -> EJC
    "forearm": (0.0162, 0.4574, 0.276, 0.265, 0.121, 268.9),  # EJC -> WJC
    "hand": (0.0061, 0.7900, 0.628, 0.513, 0.401, 86.2),  # WJC -> MET3
    "thigh": (0.1416, 0.4095, 0.329, 0.329, 0.149, 422.2),  # HJC -> KJC
    "shank": (0.0433, 0.4459, 0.255, 0.249, 0.103, 434.0),  # KJC -> LMAL
    "foot": (0.0137, 0.4415, 0.257, 0.245, 0.124, 258.1),  # HEEL -> TTIP
}
DE_LEVA_STATURE = 1.741
UPPER = ("head", "upper_trunk", "mid_trunk", "upper_arm", "forearm", "hand")  # arms counted twice (L + R)


@dataclass
class Occupant:
    mass: float = 75.0
    stature: float = 1.75
    trunk_tilt_deg: float = 8.0  # forward tilt of the trunk axis from vertical (upright commuter posture)
    shoulder_half_width: float = 0.195  # shoulder joint centres from the mid-plane (biacromial ~ 0.40 m)
    hip_half_width: float = 0.085  # hip joint centres from the mid-plane
    name: str = "50th-percentile male"
    seg: dict = field(init=False)

    def __post_init__(self):
        k = self.stature / DE_LEVA_STATURE
        self.seg = {n: {"m": v[0] * self.mass, "c": v[1], "r": np.array(v[2:5]), "L": v[5] * 1e-3 * k}
                    for n, v in DE_LEVA_MALE.items()}

    # ------------------------------------------------------------------ landmarks along the trunk
    def trunk_axis(self, extra_tilt=0.0):
        a = math.radians(self.trunk_tilt_deg) + extra_tilt
        return np.array([math.sin(a), 0.0, math.cos(a)])

    def trunk_landmarks(self, hip, axis):
        """Distances up the trunk axis from the hip joint centre (MIDH): OMPH, XYPH, CERV, VERT."""
        s = self.seg
        d = {"MIDH": 0.0}
        d["OMPH"] = s["lower_trunk"]["L"]
        d["XYPH"] = d["OMPH"] + s["mid_trunk"]["L"]
        d["CERV"] = d["XYPH"] + s["upper_trunk"]["L"]
        d["VERT"] = d["CERV"] + s["head"]["L"]
        return {k: np.asarray(hip, float) + v * axis for k, v in d.items()}

    def shoulder(self, hip, axis, side):
        lm = self.trunk_landmarks(hip, axis)
        return lm["CERV"] - 0.055 * axis + np.array([0.0, side * self.shoulder_half_width, 0.0])

    # ------------------------------------------------------------------ mass properties
    @staticmethod
    def _seg_inertia(m, L, r, R):
        """Segment inertia about its CoM in world axes; R columns = segment (sagittal, transverse, long) axes."""
        Il = m * (r * L) ** 2
        return R @ np.diag(Il) @ R.T

    @staticmethod
    def _frame_along(d, lateral=np.array([0.0, 1.0, 0.0])):
        ez = d / np.linalg.norm(d)
        ex = np.cross(lateral, ez)
        if np.linalg.norm(ex) < 1e-6:
            ex = np.array([1.0, 0.0, 0.0])
        ex /= np.linalg.norm(ex)
        ey = np.cross(ez, ex)
        return np.column_stack([ex, ey, ez])

    def upper_body(self, hip, grips):
        """Mass, CoM and inertia (about the CoM, chassis axes) of the leaning upper body with hands on ``grips``
        (two points, left and right) at the reference posture."""
        s = self.seg
        axis = self.trunk_axis()
        lm = self.trunk_landmarks(hip, axis)
        Rt = self._frame_along(axis)
        items = []
        for n, top in (("head", "VERT"), ("upper_trunk", "CERV"), ("mid_trunk", "XYPH")):
            g = s[n]
            items.append((g["m"], lm[top] - g["c"] * g["L"] * axis, self._seg_inertia(g["m"], g["L"], g["r"], Rt)))
        for side, grip in zip((1, -1), grips, strict=True):
            sh = self.shoulder(hip, axis, side)
            el, wr = self.arm_pose(sh, np.asarray(grip, float), side)
            for n, a, b in (("upper_arm", sh, el), ("forearm", el, wr), ("hand", wr, np.asarray(grip, float))):
                g = s[n]
                d = b - a
                L = max(np.linalg.norm(d), 1e-3)
                items.append((g["m"], a + g["c"] * d, self._seg_inertia(g["m"], g["L"], g["r"], self._frame_along(d / L))))
        m = sum(i[0] for i in items)
        c = sum(i[0] * i[1] for i in items) / m
        I = np.zeros((3, 3))  # noqa: E741
        for mi, ci, Ii in items:
            d = ci - c
            I += Ii + mi * (d @ d * np.eye(3) - np.outer(d, d))
        return m, c, I

    # ------------------------------------------------------------------ limb inverse kinematics
    def arm_pose(self, shoulder, grip, side):
        """Elbow and wrist for a hand gripping at ``grip`` (wrist is a hand-length short of the grip, elbows out)."""
        s = self.seg
        d = grip - shoulder
        wrist = grip - s["hand"]["L"] * 0.55 * d / max(np.linalg.norm(d), 1e-6)
        bend = np.array([-0.35, 0.55 * side, -1.0])  # elbows down, slightly out
        elbow = two_link(shoulder, wrist, s["upper_arm"]["L"], s["forearm"]["L"], bend)
        return elbow, wrist

    def leg_pose(self, hip, ankle, side):
        s = self.seg
        knee = two_link(hip, ankle, s["thigh"]["L"], s["shank"]["L"], np.array([1.0, 0.15 * side, 0.6]))
        return knee


def two_link(a, c, L1, L2, hint):
    """Middle joint b with |b-a| = L1, |c-b| = L2, bending towards ``hint`` (clamped when out of reach)."""
    a, c = np.asarray(a, float), np.asarray(c, float)
    d = c - a
    D = float(np.linalg.norm(d))
    D = min(max(D, abs(L1 - L2) + 1e-4), L1 + L2 - 1e-4)
    e = d / max(np.linalg.norm(d), 1e-9)
    x = (L1 * L1 - L2 * L2 + D * D) / (2 * D)
    h = math.sqrt(max(L1 * L1 - x * x, 0.0))
    n = hint - (hint @ e) * e
    nn = np.linalg.norm(n)
    n = n / nn if nn > 1e-9 else np.array([0.0, 0.0, 1.0])
    return a + x * e + h * n


def split_rider(m_tot, c_tot, I_tot, m_up, c_up, I_up):
    """Remove the upper body (m_up, c_up, I_up about its CoM) from a lumped body (m_tot, c_tot, I_tot about its
    CoM).  Returns the remainder (mass, CoM, inertia about its CoM): remainder + upper body == lumped body."""
    m_r = m_tot - m_up
    c_r = (m_tot * c_tot - m_up * c_up) / m_r

    def sh(m, d):
        return m * (d @ d * np.eye(3) - np.outer(d, d))

    I_r = I_tot - (I_up + sh(m_up, c_up - c_tot)) - sh(m_r, c_r - c_tot)
    return m_r, c_r, I_r
