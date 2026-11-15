"""Generic articulated crash-test-dummy figure (rider and pillion), posed from the replay every frame.

A 50th-percentile adult male (dynamics/occupant.py: de Leva 1996 segment lengths for 1750 mm / 75 kg, the same
numbers the dynamics uses for the leaning upper body).  The look is the generic crash-test-dummy idiom, not any
branded dummy: orange body shells, dark metal joints, a segmented neck, a ribbed (bellows) lumbar section, rib
bands on the chest jacket, and black / yellow quadrant calibration targets on the head, chest, hips and knees.

Pose, per frame (all from the replay, nothing scripted):
* pelvis, thighs, shanks and feet ride the chassis: hips at the seat H-point, feet flat on the floorboard (rider)
  or on the pillion pegs; knees from two-link IK;
* the upper body (lumbar top, chest, neck, head, shoulders) rides the dynamics ``rider`` body, i.e. the lean and
  hunch DOFs (the ribbed lumbar section stretches / bends between the pelvis and the chest);
* hands hold the grips on the steered handlebar (arm IK every frame, so the arms follow the steering).
The pillion is rigid on the chassis (no lean DOF in the dynamics), hands on his thighs, feet on the pegs.

Segment meshes are built once in a local frame (origin at the proximal joint, +z towards the distal joint,
+x forward) and placed with a 4x4 matrix per frame (``Dummy.matrices``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..dynamics.occupant import Occupant, two_link


def _pv():
    import pyvista as pv

    return pv


# ------------------------------------------------------------------------------------------- local shapes
def capsule(L, r0, r1, res=24):
    """Tapered capsule from z=0 (radius r0) to z=L (radius r1)."""
    pv = _pv()
    prof = []
    for a in np.linspace(-math.pi / 2, 0, 6):
        prof.append((r0 * math.cos(a), r0 * math.sin(a)))
    for a in np.linspace(0, math.pi / 2, 6):
        prof.append((r1 * math.cos(a), L + r1 * math.sin(a)))
    prof = np.array(prof)
    th = np.linspace(0, 2 * math.pi, res, endpoint=False)
    pts = np.array([[r * math.cos(t), r * math.sin(t), z] for t in th for r, z in prof])
    n = len(prof)
    faces = []
    for i in range(res):
        j = (i + 1) % res
        for k in range(n - 1):
            faces.append([4, i * n + k, j * n + k, j * n + k + 1, i * n + k + 1])
    return pv.PolyData(pts, np.array(faces).ravel()).compute_normals(auto_orient_normals=True)


def ellipsoid(c, rx, ry, rz, res=28):
    pv = _pv()
    s = pv.ParametricEllipsoid(rx, ry, rz, u_res=res, v_res=res, w_res=2)
    return s.translate(c, inplace=False)


def rbox(c, size, round_=0.35, res=5):
    pv = _pv()
    s = pv.ParametricSuperEllipsoid(size[0] / 2, size[1] / 2, size[2] / 2, n1=round_, n2=round_, u_res=res * 6,
                                    v_res=res * 4, w_res=2)
    return s.translate(c, inplace=False)


def quadrant_target(c, normal, r=0.032):
    """Black / yellow quadrant calibration target (two meshes), centred at c, facing ``normal``."""
    pv = _pv()
    normal = np.asarray(normal, float) / np.linalg.norm(normal)
    out = {"target_yellow": [], "target_black": []}
    for k in range(4):
        a0 = k * math.pi / 2
        pts = [[0.0, 0.0, 0.0]] + [[r * math.cos(a), r * math.sin(a), 0.0] for a in np.linspace(a0, a0 + math.pi / 2, 9)]
        faces = np.concatenate([[3, 0, i, i + 1] for i in range(1, len(pts) - 1)])
        sec = pv.PolyData(np.array(pts), faces)
        out["target_yellow" if k % 2 == 0 else "target_black"].append(sec)
    ring = pv.Disc(inner=r, outer=r * 1.18, c_res=36)
    out["target_black"].append(ring)
    res = {}
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(z, normal)
    s = np.linalg.norm(v)
    if s < 1e-9:
        R = np.eye(3) if normal[2] > 0 else np.diag([1, -1, -1])
    else:
        vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
        R = np.eye(3) + vx + vx @ vx * ((1 - normal @ z) / s**2)
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = np.asarray(c, float) + 0.0015 * normal
    for k, ms in out.items():
        m = ms[0].merge(ms[1:]) if len(ms) > 1 else ms[0]
        m = m.extract_surface() if not isinstance(m, pv.PolyData) else m
        res[k] = m.transform(T, inplace=False)
    return res


def ribbed(L, r, ribs=6, res=24, depth=0.18):
    """Bellows / ribbed cylinder along z (lumbar spine of a dummy)."""
    pv = _pv()
    zs = np.linspace(0, L, ribs * 6 + 1)
    prof = [(r * (1 - depth * 0.5 * (1 - math.cos(2 * math.pi * ribs * z / L))), z) for z in zs]
    th = np.linspace(0, 2 * math.pi, res, endpoint=False)
    pts = np.array([[rr * math.cos(t), rr * math.sin(t), z] for t in th for rr, z in prof])
    n = len(prof)
    faces = []
    for i in range(res):
        j = (i + 1) % res
        for k in range(n - 1):
            faces.append([4, i * n + k, j * n + k, j * n + k + 1, i * n + k + 1])
    return pv.PolyData(pts, np.array(faces).ravel()).compute_normals(auto_orient_normals=True)


# ------------------------------------------------------------------------------------------- the figure
@dataclass
class Segment:
    name: str
    meshes: list  # [(mesh, material tag)]
    L: float = 1.0  # reference length (for stretchy segments)
    stretch: bool = False


@dataclass
class Dummy:
    occ: Occupant = field(default_factory=Occupant)
    skin: str = "dummy_skin"
    role: str = "rider"  # rider (leaning upper body, hands on grips) or pillion (rigid, hands on thighs)
    segments: dict = field(default_factory=dict)

    def __post_init__(self):
        self._build()

    # ---------------------------------------------------------------- meshes in local segment frames
    def _build(self):
        s = self.occ.seg
        sk, jt, dk = self.skin, "dummy_joint", "dummy_dark"
        seg = {}
        Lp = s["lower_trunk"]["L"]
        # pelvis: origin at the hip-joint mid-point, z up the trunk
        pel = [(rbox([0.0, 0, Lp * 0.25], (0.20, 0.34, Lp * 1.3), 0.45), sk),
               (rbox([-0.03, 0, -0.03], (0.22, 0.30, 0.09), 0.5), sk)]
        for side in (1, -1):
            for k, m in quadrant_target([0.0, side * 0.172, 0.0], [0, side, 0]).items():
                pel.append((m, k))
        seg["pelvis"] = Segment("pelvis", pel)
        # lumbar bellows: OMPH (pelvis) -> XYPH (chest), stretches with the lean / hunch
        Ll = s["mid_trunk"]["L"]
        seg["lumbar"] = Segment("lumbar", [(ribbed(Ll, 0.075, ribs=5), dk)], L=Ll, stretch=True)
        # chest: XYPH -> CERV; jacket + rib bands + shoulder yoke + targets on both sides
        Lc = s["upper_trunk"]["L"]
        ch = [(rbox([0.0, 0, Lc * 0.5], (0.22, 0.33, Lc * 1.12), 0.55), sk),
              (rbox([-0.005, 0, Lc * 0.92], (0.16, 2 * self.occ.shoulder_half_width + 0.02, 0.07), 0.5), sk)]
        for k in range(5):
            z = Lc * (0.12 + 0.17 * k)
            ch.append((rbox([0.018, 0, z], (0.205, 0.315, 0.012), 0.4), dk))
        for side in (1, -1):
            for kk, m in quadrant_target([0.0, side * 0.168, Lc * 0.55], [0, side, 0]).items():
                ch.append((m, kk))
        seg["chest"] = Segment("chest", ch)
        # neck: segmented discs CERV -> head base
        Ln = 0.10
        nk = []
        for k in range(5):
            z0 = Ln * k / 5
            nk.append((_pv().Cylinder(center=(0, 0, z0 + Ln / 10), direction=(0, 0, 1), radius=0.042 if k % 2 else 0.036,
                                      height=Ln / 5 * 0.9, resolution=24), dk if k % 2 else jt))
        seg["neck"] = Segment("neck", nk, L=Ln, stretch=True)
        # head: skull + jaw / face plate, targets on both sides; helmet accelerometer on top
        Lh = s["head"]["L"] - Ln
        hd = [(ellipsoid([0.01, 0, Lh * 0.55], 0.098, 0.078, 0.112), sk),
              (rbox([0.07, 0, Lh * 0.30], (0.07, 0.11, 0.09), 0.6), sk),
              (rbox([0.103, 0, Lh * 0.62], (0.012, 0.09, 0.03), 0.5), dk)]  # visor-like eye band
        for side in (1, -1):
            for kk, m in quadrant_target([0.0, side * 0.079, Lh * 0.58], [0, side, 0], r=0.028).items():
                hd.append((m, kk))
        seg["head"] = Segment("head", hd)
        self.helmet_sensor_local = np.array([0.0, 0.0, Lh * 0.55 + 0.112])
        # limbs
        la, lf, lhd = s["upper_arm"]["L"], s["forearm"]["L"], s["hand"]["L"]
        lt, ls, lft = s["thigh"]["L"], s["shank"]["L"], s["foot"]["L"]
        for side, tag in ((1, "L"), (-1, "R")):
            seg[f"upper_arm_{tag}"] = Segment("upper_arm", [(capsule(la, 0.047, 0.038), sk),
                                                            (_pv().Sphere(radius=0.05, center=(0, 0, 0)), jt)], L=la)
            seg[f"forearm_{tag}"] = Segment("forearm", [(capsule(lf, 0.039, 0.030), sk),
                                                        (_pv().Sphere(radius=0.041, center=(0, 0, 0)), jt)], L=lf)
            seg[f"hand_{tag}"] = Segment("hand", [(rbox([0, 0, lhd * 0.5], (0.035, 0.08, lhd * 1.1), 0.5), dk)],
                                         L=lhd)
            th = [(capsule(lt, 0.072, 0.052), sk), (_pv().Sphere(radius=0.075, center=(0, 0, 0)), jt)]
            seg[f"thigh_{tag}"] = Segment("thigh", th, L=lt)
            sh = [(capsule(ls, 0.050, 0.038), sk), (_pv().Sphere(radius=0.056, center=(0, 0, 0)), jt)]
            for kk, m in quadrant_target([0.052, 0.0, 0.0], [1, 0, 0], r=0.028).items():  # knee target (front)
                sh.append((m, kk))
            for kk, m in quadrant_target([0.0, side * 0.058, 0.0], [0, side, 0], r=0.026).items():  # knee (side)
                sh.append((m, kk))
            seg[f"shank_{tag}"] = Segment("shank", sh, L=ls)
            ft = [(rbox([0.0, 0, lft * 0.42], (0.07, 0.10, lft * 1.02), 0.5), dk),
                  (_pv().Sphere(radius=0.04, center=(0, 0, -0.01)), jt)]
            seg[f"foot_{tag}"] = Segment("foot", ft, L=lft)
        self.segments = seg

    # ---------------------------------------------------------------- pose
    def joints(self, Mc, Mr, grips_w, hip_ref, feet_ref, hands_on_thighs=False, knee_hint=(1.0, 0.35, 0.7)):
        """World joint positions.  Mc: chassis 4x4 (reference chassis coords -> world); Mr: upper-body 4x4 (same
        reference coords -> world, from the dynamics rider body; = Mc for a rigid occupant)."""
        occ = self.occ

        def tc(p):
            return Mc[:3, :3] @ np.asarray(p, float) + Mc[:3, 3]

        def tr(p):
            return Mr[:3, :3] @ np.asarray(p, float) + Mr[:3, 3]

        axis = occ.trunk_axis()
        lm = occ.trunk_landmarks(hip_ref, axis)
        J = {"MIDH": tc(lm["MIDH"]), "OMPH": tc(lm["OMPH"]), "XYPH": tr(lm["XYPH"]), "CERV": tr(lm["CERV"])}
        J["NECK_TOP"] = tr(lm["CERV"] + 0.10 * axis)
        J["fwd_c"], J["up_c"], J["lat_c"] = Mc[:3, 0], Mc[:3, 2], Mc[:3, 1]
        J["fwd_r"], J["up_r"], J["lat_r"] = Mr[:3, 0], Mr[:3, 2], Mr[:3, 1]
        for side, tag in ((1, "L"), (-1, "R")):
            J[f"SH_{tag}"] = tr(occ.shoulder(hip_ref, axis, side))
            J[f"HIP_{tag}"] = tc(np.asarray(hip_ref) + [0.0, side * occ.hip_half_width, 0.0])
            fr = np.asarray(feet_ref, float) * [1, side, 1]
            J[f"ANK_{tag}"] = tc(fr)
            J[f"KNEE_{tag}"] = two_link(J[f"HIP_{tag}"], J[f"ANK_{tag}"], occ.seg["thigh"]["L"], occ.seg["shank"]["L"],
                                        Mc[:3, :3] @ (np.array(knee_hint) * [1.0, side, 1.0]))
            if hands_on_thighs:
                grip = J[f"HIP_{tag}"] + 0.75 * (J[f"KNEE_{tag}"] - J[f"HIP_{tag}"]) + 0.06 * J["up_c"]
            else:
                grip = np.asarray(grips_w[0 if side > 0 else 1], float)
            d = grip - J[f"SH_{tag}"]
            wrist = grip - occ.seg["hand"]["L"] * 0.55 * d / max(np.linalg.norm(d), 1e-6)
            hint = Mr[:3, :3] @ np.array([-0.10, 0.55 * side, -1.0])  # elbows down and slightly out
            J[f"EL_{tag}"] = two_link(J[f"SH_{tag}"], wrist, occ.seg["upper_arm"]["L"], occ.seg["forearm"]["L"], hint)
            J[f"WR_{tag}"] = wrist
            J[f"GRIP_{tag}"] = grip
        return J

    def matrices(self, J):
        """{segment: 4x4} from world joints."""
        out = {}

        def frame(p0, p1, lat, L=None, stretch=False):
            ez = p1 - p0
            n = np.linalg.norm(ez)
            ez = ez / max(n, 1e-9)
            ex = np.cross(lat, ez)
            ex /= max(np.linalg.norm(ex), 1e-9)
            ey = np.cross(ez, ex)
            M = np.eye(4)
            sc = n / L if (stretch and L) else 1.0
            M[:3, :3] = np.column_stack([ex, ey, ez * sc])
            M[:3, 3] = p0
            return M

        sg = self.segments
        out["pelvis"] = frame(J["MIDH"], J["MIDH"] + J["up_c"], J["lat_c"])
        out["lumbar"] = frame(J["OMPH"], J["XYPH"], J["lat_r"], sg["lumbar"].L, True)
        out["chest"] = frame(J["XYPH"], J["CERV"], J["lat_r"])
        out["neck"] = frame(J["CERV"], J["NECK_TOP"], J["lat_r"], sg["neck"].L, True)
        out["head"] = frame(J["NECK_TOP"], J["NECK_TOP"] + J["up_r"], J["lat_r"])
        for tag in ("L", "R"):
            out[f"upper_arm_{tag}"] = frame(J[f"SH_{tag}"], J[f"EL_{tag}"], J["lat_r"])
            out[f"forearm_{tag}"] = frame(J[f"EL_{tag}"], J[f"WR_{tag}"], J["lat_r"])
            out[f"hand_{tag}"] = frame(J[f"WR_{tag}"], J[f"GRIP_{tag}"] + 0.45 * (J[f"GRIP_{tag}"] - J[f"WR_{tag}"]),
                                       J["lat_r"])
            out[f"thigh_{tag}"] = frame(J[f"HIP_{tag}"], J[f"KNEE_{tag}"], J["lat_c"])
            out[f"shank_{tag}"] = frame(J[f"KNEE_{tag}"], J[f"ANK_{tag}"], J["lat_c"])
            toe = J[f"ANK_{tag}"] + 0.17 * J["fwd_c"] - 0.035 * J["up_c"]
            out[f"foot_{tag}"] = frame(J[f"ANK_{tag}"] - 0.06 * J["fwd_c"] - 0.035 * J["up_c"], toe, J["lat_c"])
        return out

    def helmet_sensor(self, M_head):
        return M_head[:3, :3] @ self.helmet_sensor_local + M_head[:3, 3]
