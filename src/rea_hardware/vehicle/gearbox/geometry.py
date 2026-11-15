"""Involute helical gear geometry in numpy: transverse tooth outline, twisted sections, triangle meshes.

A gear is described in its transverse plane (KHG gears are specified in the transverse / rotating plane): module mt,
pressure angle alpha_t, teeth z, profile shift 0, tip diameter da, root diameter df = d - 2.5 mt (full depth 2.25 mt
plus clearance; KHK "standard full depth"), helix angle beta at the reference circle. The flank is the true
involute of the base circle from max(rb, rf) to ra; below the base circle (z < ~17) a radial line joins the root
circle (the generated trochoid fillet is not modelled; it only affects the CAD, the rating uses ISO 6336-3).
The helix: a transverse section at axial position s is rotated by s tan(beta) / r (r = reference radius),
sign by hand (R: right hand, +, L: -).
"""

from __future__ import annotations

import math

import numpy as np


def involute_outline(z: int, mt: float, alpha_t_deg: float, da: float, df: float | None = None,
                     n_flank: int = 9, n_tip: int = 3, n_root: int = 4) -> np.ndarray:
    """Closed transverse outline (N, 2), counter-clockwise, tooth 0 centred on +x."""
    a = math.radians(alpha_t_deg)
    d = z * mt
    _r, rb, ra = d / 2, d / 2 * math.cos(a), da / 2
    rf = (df if df is not None else d - 2.5 * mt) / 2
    inv = lambda x: math.tan(x) - x  # noqa: E731
    psi = math.pi / (2 * z)  # half tooth angle at the reference circle (x = 0, zero backlash)
    r0 = max(rb, rf)
    rs = np.linspace(r0, ra, n_flank)
    half = np.array([psi + inv(a) - inv(math.acos(min(1.0, rb / q))) for q in rs])  # half angle at radius q
    pts = []
    pitch = 2 * math.pi / z
    for k in range(z):
        c = k * pitch
        # right flank (lower angle side) going outward
        right = [(q * math.cos(c - h), q * math.sin(c - h)) for q, h in zip(rs, half, strict=True)]
        tip = [(ra * math.cos(c + t), ra * math.sin(c + t)) for t in np.linspace(-half[-1], half[-1], n_tip + 2)[1:-1]]
        left = [(q * math.cos(c + h), q * math.sin(c + h)) for q, h in zip(rs[::-1], half[::-1], strict=True)]
        pts += right + tip + left
        # root land to the next tooth's right flank
        a0 = c + half[0]
        a1 = c + pitch - half[0]
        if rf < r0:
            pts.append((rf * math.cos(a0), rf * math.sin(a0)))
            for t in np.linspace(a0, a1, n_root + 2)[1:-1]:
                pts.append((rf * math.cos(t), rf * math.sin(t)))
            pts.append((rf * math.cos(a1), rf * math.sin(a1)))
        else:
            for t in np.linspace(a0, a1, n_root + 2)[1:-1]:
                pts.append((rf * math.cos(t), rf * math.sin(t)))
    return np.array(pts)


def twist_angle(s: float, d: float, beta_deg: float, hand: str) -> float:
    """Section rotation (rad) at axial distance s for a helix of beta at the reference diameter d."""
    sgn = 1.0 if hand.upper().startswith("R") else -1.0
    return sgn * s * math.tan(math.radians(beta_deg)) / (d / 2)


def rotate2(p: np.ndarray, ang: float) -> np.ndarray:
    c, s = math.cos(ang), math.sin(ang)
    return p @ np.array([[c, s], [-s, c]])


def gear_mesh_arrays(z, mt, alpha_t_deg, da, beta_deg, b, hand, bore, n_sec=7, df=None):
    """Triangle mesh (V, F) of the toothed ring (teeth + web to the bore) in the gear frame:
    axis = +z, face from z = 0 to b. Section rotation follows the helix."""
    out = involute_outline(z, mt, alpha_t_deg, da, df)
    n = len(out)
    d = z * mt
    secs = []
    for k in range(n_sec):
        s = b * k / (n_sec - 1)
        p = rotate2(out, twist_angle(s, d, beta_deg, hand))
        secs.append(np.c_[p, np.full(n, s)])
    V = [np.vstack(secs)]
    F = []
    for k in range(n_sec - 1):
        o0, o1 = k * n, (k + 1) * n
        for i in range(n):
            j = (i + 1) % n
            F.append((o0 + i, o0 + j, o1 + j))
            F.append((o0 + i, o1 + j, o1 + i))
    # end faces: annulus between the outline and the bore circle (fan through matched angles)
    nb = 96
    base = n_sec * n
    th = np.linspace(0, 2 * math.pi, nb, endpoint=False)
    rb_ = bore / 2
    for (zz, sec, flip) in ((0.0, secs[0], True), (b, secs[-1], False)):
        ring = np.c_[rb_ * np.cos(th), rb_ * np.sin(th), np.full(nb, zz)]
        V.append(ring)
        ang_o = np.arctan2(sec[:, 1], sec[:, 0]) % (2 * math.pi)
        # map each outline point to the nearest bore point by angle; stitch triangles
        idx = np.round(ang_o / (2 * math.pi) * nb).astype(int) % nb
        for i in range(n):
            j = (i + 1) % n
            oi, oj = (0 if zz == 0 else (n_sec - 1) * n) + i, (0 if zz == 0 else (n_sec - 1) * n) + j
            bi, bj = base + idx[i], base + idx[j]
            tri = [(oi, oj, bj), (oi, bj, bi)] if bi != bj else [(oi, oj, bj)]
            for t in tri:
                F.append(t[::-1] if flip else t)
        base += nb
    # bore cylinder
    b0 = n_sec * n
    b1 = b0 + nb
    for i in range(nb):
        j = (i + 1) % nb
        F.append((b0 + i, b1 + i, b1 + j))
        F.append((b0 + i, b1 + j, b0 + j))
    return np.vstack(V), np.array(F)


def frame_matrix(origin, axis) -> np.ndarray:
    """4x4 transform from a local frame (z = axis) to world."""
    z = np.asarray(axis, float)
    z = z / np.linalg.norm(z)
    ref = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 0, 1.0])
    x = ref - z * (ref @ z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2], T[:3, 3] = x, y, z, origin
    return T
