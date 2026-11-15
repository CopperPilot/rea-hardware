"""Linearized stability about upright straight running: eigenvalues, weave and capsize speeds.

The full state uses inertial velocities, so heading is not a cyclic coordinate as written.  We change variables
to the lateral velocity in the heading frame, w = dy/dt - v * yaw (exact to first order about yaw = 0), after
which x, y, yaw and the wheel spin angles drop out of every equation they do not merely integrate.  Removing
them (and any locked coordinates) leaves only the forward-speed zero eigenvalue, so capsize can be tracked
through zero by its roll participation.
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import brentq

from .multibody import IX, NQ, Vehicle

CYCLIC = ("x", "y", "yaw", "spin_f", "spin_r")


def reduced_A(veh: Vehicle, v: float, x0=None):
    """State matrix about straight running at speed v; returns (A, kept state indices, x0)."""
    x0 = veh.static_equilibrium(v, settle=0.0) if x0 is None else veh.rolling_state(v, x0[:NQ])
    A = veh.linearize(x0, eps=1e-7)
    n = A.shape[0]
    T = np.eye(n)
    T[NQ + IX["y"], IX["yaw"]] = -v
    A = T @ A @ np.linalg.inv(T)
    drop = {IX[c] for c in CYCLIC} | set(veh.locked) | {NQ + i for i in veh.locked}
    keep = [i for i in range(n) if i not in drop]
    return A[np.ix_(keep, keep)], keep, x0


def lateral_modes(veh: Vehicle, v: float, x0=None, max_abs: float = 60.0, min_part: float = 0.02):
    """Slow eigenvalues whose mode shape involves roll or steer: [(lambda, participation)]."""
    A, keep, x0 = reduced_A(veh, v, x0)
    lam, vec = np.linalg.eig(A)
    ir, isr = keep.index(IX["roll"]), keep.index(IX["steer"])
    iur, ius = keep.index(NQ + IX["roll"]), keep.index(NQ + IX["steer"])
    modes = []
    for k in range(len(lam)):
        if abs(lam[k]) > max_abs:
            continue
        e = vec[:, k] / np.abs(vec[:, k]).max()
        part = max(abs(e[ir]), abs(e[isr]), abs(e[iur]), abs(e[ius]))
        if part > min_part:
            modes.append((complex(lam[k]), float(part)))
    return modes, x0


def weave_eig(veh: Vehicle, v: float, x0=None) -> complex:
    modes, _ = lateral_modes(veh, v, x0)
    osc = [lam for lam, _ in modes if abs(lam.imag) > 0.3]
    return max(osc, key=lambda z: z.real)


def capsize_eig(veh: Vehicle, v: float, x0=None) -> float:
    modes, _ = lateral_modes(veh, v, x0)
    real = [lam.real for lam, _ in modes if abs(lam.imag) < 1e-9 and abs(lam) < 3.0]
    return min(real, key=abs)


def weave_capsize_speeds(veh: Vehicle, weave_bracket=(3.5, 5.0), capsize_bracket=(5.0, 7.0)):
    x0 = veh.static_equilibrium(0.5 * sum(weave_bracket), settle=0.0)
    vw = brentq(lambda v: weave_eig(veh, v, x0).real, *weave_bracket, xtol=1e-5)
    vc = brentq(lambda v: capsize_eig(veh, v, x0), *capsize_bracket, xtol=1e-5)
    return vw, vc
