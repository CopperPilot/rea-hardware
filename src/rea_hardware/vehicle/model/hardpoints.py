"""Frame hardpoints for the dynamics model, read from the frame definition (single source of truth).

The phase-1 frame (``structure/frame_p1.yaml``) defines the swingarm pivot, the shock eyes and the steering axis.
``frame_geometry`` resolves those points with the same code the structure model uses (``structure.frame``), so the
dynamics, the frame FEM and the renderer all see one set of numbers.  Nothing is copied into the dynamics YAML:
``rough_scooter.yaml`` names the frame file in ``geometry.frame`` and ``model.build`` takes the geometry from here.

Reference configuration: the frame points are taken to be at the dynamics reference configuration (both
suspensions topped out, tyres unloaded, chassis level), the same convention as ``rough_scooter.yaml`` [ASSUMED:
the frame YAML does not state a ride height; the rear axle there is at the unloaded tyre radius].

Rear suspension kinematics (``ShockGeometry``): unit-swing swingarm rotating about the pivot's y axis (+ = wheel
up), the shock between a top eye fixed on the frame and a lower eye on the swingarm.  Shock compression ``s`` and
its derivative follow exactly from the eye positions, so the motion ratio ``ds / d(wheel travel)`` and its
progression are geometric results, not inputs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PKG = Path(__file__).resolve().parent.parent  # rea_hardware/vehicle
MM = 1e-3


def resolve_frame_path(ref: str | Path) -> Path:
    p = Path(ref)
    if p.is_absolute() and p.exists():
        return p
    for base in (PKG, PKG / "structure", PKG / "data"):
        if (base / p).exists():
            return base / p
    raise FileNotFoundError(f"frame definition {ref!r} not found (looked under {PKG})")


def frame_points(ref: str | Path) -> tuple[dict, dict, dict]:
    """(points in metres, steering-axis info, frame spec) for a frame YAML (structure.frame conventions)."""
    import yaml

    from ..structure import frame as FR

    spec = yaml.safe_load(resolve_frame_path(ref).read_text())
    pts_mm, info = FR._resolve_points(spec)
    return {k: np.asarray(v, float) * MM for k, v in pts_mm.items()}, info, spec


def frame_geometry(ref: str | Path) -> dict:
    """The hardpoints the dynamics needs, in metres, vehicle axes (x fwd from the rear contact, y left, z up)."""
    from ..structure import frame as FR

    pts, info, spec = frame_points(ref)
    a = np.asarray(info["axis"], float)  # up the steering axis
    ground = np.asarray(info["steer_axis_ground_mm"], float) * MM
    piv_l, piv_r = pts["pivot_L"], pts["pivot_R"]
    sn = FR.shock_names(spec)
    top, low = pts[sn["top"]], pts[sn["lower"]]
    rear_axle = pts["rwc"]
    return {
        "source": str(resolve_frame_path(ref)),
        "frame_name": spec.get("name"), "frame_revision": spec.get("revision"),
        "steer_ground": ground, "steer_dir": a, "rake": float(math.atan2(-a[0], a[2])),
        "head_tube_bottom": pts["ht_bot"], "head_tube_top": pts["ht_top"],
        "pivot": 0.5 * (piv_l + piv_r), "pivot_half_span": float(abs(piv_l[1] - piv_r[1]) / 2),
        "shock_top": top, "shock_lower": low, "rear_axle_frame": rear_axle,
        "wheelbase_frame": float(spec["geometry"]["wheelbase"]) * MM,
    }


# ----------------------------------------------------------------------------------------------- shock kinematics
def _rot_y(th):
    c, s = math.cos(th), math.sin(th)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


@dataclass
class ShockGeometry:
    """Swingarm about ``pivot`` (rotation about +y, + = wheel up), shock ``top`` (frame) to ``lower`` (swingarm).
    All points in metres at the reference configuration (swing = 0, shock at ``eye_to_eye`` if given)."""

    pivot: np.ndarray
    top: np.ndarray
    lower: np.ndarray
    axle: np.ndarray

    def __post_init__(self):
        self.pivot = np.asarray(self.pivot, float)
        self.top = np.asarray(self.top, float)
        self.lower = np.asarray(self.lower, float)
        self.axle = np.asarray(self.axle, float)
        self.L0 = float(np.linalg.norm(self.top - self.lower))
        # only the x-z components rotate; the y offset of the eyes stays
        self._rl = self.lower - self.pivot
        self._ra = self.axle - self.pivot

    def lower_at(self, th: float) -> np.ndarray:
        return self.pivot + _rot_y(th) @ self._rl

    def axle_at(self, th: float) -> np.ndarray:
        return self.pivot + _rot_y(th) @ self._ra

    def wheel_travel(self, th: float) -> float:
        """Vertical rise of the axle relative to the chassis (m)."""
        return float(self.axle_at(th)[2] - self.axle[2])

    def compression(self, th: float) -> tuple[float, float]:
        """(shock compression s = L0 - L, ds/dth)."""
        c, s = math.cos(th), math.sin(th)
        rx, ry, rz = self._rl
        lx = self.pivot[0] + c * rx + s * rz
        lz = self.pivot[2] - s * rx + c * rz
        dx, dy, dz = self.top[0] - lx, self.top[1] - (self.pivot[1] + ry), self.top[2] - lz
        L = math.sqrt(dx * dx + dy * dy + dz * dz)
        # d(lower)/dth = (-s rx + c rz, 0, -c rx - s rz); dL/dth = -(d . dlower)/L
        dlx, dlz = -s * rx + c * rz, -c * rx - s * rz
        dL = -(dx * dlx + dz * dlz) / L
        return self.L0 - L, -dL

    def dwheel_dth(self, th: float) -> float:
        c, s = math.cos(th), math.sin(th)
        rx, _, rz = self._ra
        return -c * rx - s * rz

    def motion_ratio(self, th: float) -> float:
        """Instantaneous ds / d(wheel travel)."""
        return self.compression(th)[1] / self.dwheel_dth(th)

    def theta_for_travel(self, w: float) -> float:
        """Swing angle giving a vertical wheel travel w (m)."""
        from scipy.optimize import brentq

        return float(brentq(lambda t: self.wheel_travel(t) - w, -0.6, 0.8))

    def table(self, travel: float, n: int = 21) -> dict:
        """Wheel travel, swing angle, shock compression and motion ratio over 0..travel."""
        ws = np.linspace(0.0, travel, n)
        th = np.array([self.theta_for_travel(w) for w in ws])
        s = np.array([self.compression(t)[0] for t in th])
        mr = np.array([self.motion_ratio(t) for t in th])
        return {"wheel_travel_m": ws, "swing_rad": th, "shock_compression_m": s, "motion_ratio": mr,
                "mean_motion_ratio": float(s[-1] / travel), "progression": float(mr[-1] / mr[0]),
                "eye_to_eye_ref_m": self.L0}

    def summary(self, travel: float) -> dict:
        t = self.table(travel)
        return {"eye_to_eye_ref_mm": 1e3 * self.L0, "mean_motion_ratio": t["mean_motion_ratio"],
                "mr_start": float(t["motion_ratio"][0]), "mr_end": float(t["motion_ratio"][-1]),
                "progression": t["progression"], "stroke_for_travel_mm": 1e3 * float(t["shock_compression_m"][-1])}
