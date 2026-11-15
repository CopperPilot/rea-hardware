"""Lumped frame compliance between the steering head (front frame) and the rear frame (chassis).

Classic lumped-flexibility treatment of wobble and weave (Sharp 1971; Sharp & Alstead 1980; Spierings 1981;
Cossalter 2006, "Motorcycle Dynamics" ch. 6 and 8): the steering head is carried on the rear frame by elastic
hinges with lumped stiffness.  Two hinges (dynamics DOFs ``twist`` and ``bend``, codegen.py) between the chassis
and the front frame (steered assembly, fork and front wheel):

- ``twist``: rotation about an axis in the plane of symmetry, along the chassis x axis (frame torsion), through a
  point at height ``z_t``;
- ``bend``: rotation about a vertical axis (frame lateral bending in plan view) through a point at ``x_b``.

The four parameters (K_t, z_t, K_b, x_b) are fitted EXACTLY to four numbers from the frame FEM export
(``structure/export.py::stiffnesses``, pivots clamped for the head values, head tube clamped for the pivot values):

- head-tube torsion about x                -> K_t (the bend hinge has no x component)
- swingarm-pivot yaw (opposite x forces)   -> K_b (the twist hinge has no z component)
- head-tube lateral force                  } -> z_t, x_b  (two lever arms: u = d_t^2 / K_t + d_b^2 / K_b)
- swingarm-pivot lateral force (both lugs) }

and checked against the two FEM numbers not used in the fit (pivot-axis roll, head twist about the steering axis),
see ``predict``.  The frame mass belongs to the chassis (front frame massless); fork and swingarm compliances are
not part of the frame export (bought fork, cast swingarm) and are not modelled [open question].
Structural damping: ``damping_ratio`` of critical on each hinge, with the effective inertia about it from the mass
matrix at the reference [ASSUMED 2 %: a generic value for welded steel structures; no damping measurement exists].
"""

from __future__ import annotations

import math

import numpy as np

DEG = math.pi / 180.0


def _hinges(prm: dict):
    """[(axis unit vector, point (m), stiffness N m/rad)] for twist and bend."""
    bt, bb = prm.get("twist_axis_angle", 0.0), prm.get("bend_axis_tilt", 0.0)
    at = np.array([math.cos(bt), 0.0, math.sin(bt)])
    ab = np.array([-math.sin(bb), 0.0, math.cos(bb)])
    pt = np.array([prm.get("twist_x", 0.0), 0.0, prm["twist_z"]])
    pb = np.array([prm["bend_x"], 0.0, prm.get("bend_z", 0.0)])
    return [(at, pt, prm["K_twist"]), (ab, pb, prm["K_bend"])]


def response(prm: dict, X, force=(0, 0, 0), moment=(0, 0, 0)):
    """Displacement and rotation (relative, front vs rear frame) at point X for a wrench applied at X."""
    X, F, M = (np.asarray(v, float) for v in (X, force, moment))
    u = np.zeros(3)
    w = np.zeros(3)
    for a, p, K in _hinges(prm):
        th = a @ (M + np.cross(X - p, F)) / K
        u += th * np.cross(a, X - p)
        w += th * a
    return u, w


def predict(prm: dict, head, pivot, steer_dir) -> dict:
    """The stiffness.json quantities the lumped model reproduces (same units as the export)."""
    es = np.asarray(steer_dir, float)
    out = {}
    u, _ = response(prm, head, force=(0, 1, 0))
    out["head_lateral_N_per_mm"] = 1.0 / (u[1] * 1e3)
    _, w = response(prm, head, moment=(1, 0, 0))
    out["head_torsion_roll_kNm_per_deg"] = DEG / w[0] / 1e3
    _, w = response(prm, head, moment=es)
    out["head_twist_about_steer_axis_kNm_per_deg"] = DEG / (w @ es) / 1e3
    u, _ = response(prm, pivot, force=(0, 1, 0))
    out["pivot_y_N_per_mm"] = 1.0 / (u[1] * 1e3)
    _, w = response(prm, pivot, moment=(1, 0, 0))
    out["pivot_axis_roll_Nm_per_deg"] = DEG / w[0]
    _, w = response(prm, pivot, moment=(0, 0, 1))
    out["pivot_axis_yaw_Nm_per_deg"] = DEG / w[2]
    return out


def fit(stiff: dict, head, pivot) -> dict:
    """Twist / bend hinge parameters from the frame FEM stiffnesses (see module docstring)."""
    from scipy.optimize import least_squares

    head, pivot = np.asarray(head, float), np.asarray(pivot, float)
    Kt = stiff["head_torsion_roll_kNm_per_deg"] * 1e3 / DEG
    Kb = stiff["pivot_axis_yaw_Nm_per_deg"] / DEG
    ch = 1.0 / (stiff["head_lateral_N_per_mm"] * 1e3)
    cp = 1.0 / (stiff["pivot_y_N_per_mm"] * 1e3)

    def res(v):
        zt, xb = v
        return [((head[2] - zt) ** 2 / Kt + (head[0] - xb) ** 2 / Kb) / ch - 1.0,
                ((pivot[2] - zt) ** 2 / Kt + (pivot[0] - xb) ** 2 / Kb) / cp - 1.0]

    # root with the twist axis below the head and the bend axis ahead of the pivot (the physical branch)
    sol = least_squares(res, x0=[0.5 * (head[2] + pivot[2]) - 0.2, head[0] - 0.05],
                        bounds=([0.0, pivot[0]], [head[2], head[0] + 0.5]))
    zt, xb = sol.x
    return {"K_twist": float(Kt), "twist_z": float(zt), "twist_x": float(head[0]), "twist_axis_angle": 0.0,
            "K_bend": float(Kb), "bend_x": float(xb), "bend_z": float(head[2]), "bend_axis_tilt": 0.0,
            "fit_residual": float(np.abs(sol.fun).max())}
