"""Electrostatic cross sections of uniform single and symmetric coupled PCB lines.

Solve div(epsilon grad V) = 0 on an interface-fitted rectangular mesh and
repeat in vacuum. This is a cross-section sensitivity tool. It assumes PEC
rectangular copper, isotropic dielectrics and continuous planes. Launches,
etch profiles, dispersive loss, nonuniform routing and radiation need
separate evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt
from typing import Literal

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

EPS0 = 8.8541878128e-12
C0 = 299792458.0


@dataclass(frozen=True)
class Section:
    """Dimensions in mm. A lid selects a buried trace with an upper ground.

    A guard is continuous grounded copper on the outside of each trace.
    A coating follows rectangular copper and the exposed substrate. The
    base coating can have a different thickness over the gaps.
    """

    width: float
    thickness: float
    height: float
    dk: float
    pair_gap: float | None = None
    guard_gap: float | None = None
    mask: float = 0.0
    mask_dk: float = 3.8
    mask_base: float | None = None
    lid: float | None = None
    upper_dk: float | None = None

    def __post_init__(self):
        dims = (self.width, self.thickness, self.height)
        if any(
            not isfinite(d) or d <= 0
            for d in dims + tuple(v for v in (self.pair_gap, self.guard_gap, self.lid) if v is not None)
        ):
            raise ValueError("Cross section dimensions must be positive and finite")
        if any(
            not isfinite(v) or v < 1
            for v in (self.dk, self.mask_dk, self.upper_dk if self.upper_dk is not None else 1)
        ):
            raise ValueError("Invalid dielectric constant")
        if not isfinite(self.mask) or self.mask < 0:
            raise ValueError("Invalid solder mask thickness")
        if self.mask_base is not None and (
            not self.mask
            or not isfinite(self.mask_base)
            or not 0 < self.mask_base <= self.mask + self.thickness
        ):
            raise ValueError("Mask base requires a coating and cannot exceed the coated line height")
        if (self.lid is not None and self.mask) or (self.upper_dk is not None and self.lid is None):
            raise ValueError("A buried section requires an upper dielectric and no solder mask")


def _axis(marks, step):
    """Graded cells measured from both sides of each material boundary."""
    nodes = sorted(set(round(p, 12) for p in marks))
    result = [nodes[0]]
    for a, b in zip(nodes, nodes[1:], strict=False):
        reach = 0.0
        offsets = []
        # Leave at least one full cell at the interval center.
        h = step
        while reach + h * 1.5 < (b - a) / 2:
            reach += h
            offsets.append(reach)
            h *= 1.20
        result.extend(a + v for v in offsets)
        result.append((a + b) / 2)
        result.extend(b - v for v in reversed(offsets))
        result.append(b)
    return np.array(result)


def _energy(x, y, er, bc):
    """Sheet energy integral, excluding the 1/2 and vacuum permittivity."""
    dx, dy = np.diff(x)[None, :], np.diff(y)[:, None]
    # Each cell contributes half of its conductance to each parallel edge.
    horiz = er * dy / dx / 2
    vert = er * dx / dy / 2
    gx = np.pad(horiz, ((1, 0), (0, 0))) + np.pad(horiz, ((0, 1), (0, 0)))
    gy = np.pad(vert, ((0, 0), (1, 0))) + np.pad(vert, ((0, 0), (0, 1)))
    ids = np.arange(bc.size).reshape(bc.shape)
    left = np.r_[ids[:, :-1].ravel(), ids[:-1, :].ravel()]
    right = np.r_[ids[:, 1:].ravel(), ids[1:, :].ravel()]
    conductance = np.r_[gx.ravel(), gy.ravel()]
    lap = coo_matrix(
        (
            np.r_[conductance, conductance, -conductance, -conductance],
            (np.r_[left, right, left, right], np.r_[left, right, right, left]),
        ),
        shape=(bc.size, bc.size),
    ).tocsr()
    v = bc.ravel().copy()
    unknown = np.isnan(v)
    rhs = -(lap @ np.nan_to_num(v))[unknown]
    v[unknown] = spsolve(lap[unknown][:, unknown], rhs)
    if not np.all(np.isfinite(v)) or np.min(v) < -1e-8 or np.max(v) > 1 + 1e-8:
        raise ValueError("Nonphysical electrostatic solution")
    v = v.reshape(bc.shape)
    du, dv = np.diff(v, axis=1), np.diff(v, axis=0)
    return horiz * (du[:-1] ** 2 + du[1:] ** 2) + vert * (dv[:, :-1] ** 2 + dv[:, 1:] ** 2)


def solve(section: Section, mode: Literal["single", "odd", "even"] = "single", *, resolution=24, extent=20.0):
    """Return one-conductor modal values. Differential impedance is twice odd.

    The half-domain symmetry boundary is at x=0. A single line is bisected.
    In coupled mode the domain contains one complete line. Open bounding
    edges have zero normal flux. Increase extent and resolution independently
    before interpreting tight margins.
    """
    s = section
    if mode not in ("single", "even", "odd") or ((mode == "single") != (s.pair_gap is None)):
        raise ValueError("Specify a consistent single line or pair mode")
    if (
        not isinstance(resolution, int)
        or not 4 <= resolution <= 512
        or not isfinite(extent)
        or not 3 <= extent <= 200
    ):
        raise ValueError("Invalid mesh controls")
    inner = 0.0 if mode == "single" else s.pair_gap / 2
    outer = inner + (s.width / 2 if mode == "single" else s.width)
    h = s.height
    top = h + s.thickness
    side = outer + s.guard_gap if s.guard_gap is not None else None
    far = extent * max(h, s.lid or 0, s.thickness, s.mask)
    xm = [0, inner, outer, (side or outer) + far]
    coating = s.mask_base or s.mask
    ym = [0, h, top, top + (s.lid or far)]
    if side is not None:
        xm.append(side)
    if s.mask:
        xm.extend([max(0, inner - s.mask), outer + s.mask])
        if side is not None:
            xm.append(max(0, side - s.mask))
        ym.extend([h + coating, top + s.mask])
    step = min(h, s.width, s.lid or h) / resolution
    x, y = _axis(xm, step), _axis(ym, step)
    X, Y = np.meshgrid(x, y)
    bc = np.full_like(X, np.nan)
    bc[0, :] = 0
    if s.lid is not None:
        bc[-1, :] = 0
    if mode == "odd":
        bc[:, 0] = 0
    stack = (Y >= h - 1e-12) & (Y <= top + 1e-12)
    bc[stack & (X >= inner - 1e-12) & (X <= outer + 1e-12)] = 1
    if side is not None:
        bc[stack & (X >= side - 1e-12)] = 0
    cx, cy = np.meshgrid((x[:-1] + x[1:]) / 2, (y[:-1] + y[1:]) / 2)
    er = np.ones_like(cx)
    substrate = cy < h
    er[substrate] = s.dk
    if s.lid is not None:
        er[~substrate] = s.upper_dk or s.dk
    if s.mask:
        wrapped = (cx > inner - s.mask) & (cx < outer + s.mask)
        if side is not None:
            wrapped |= cx > side - s.mask
        coated = (~substrate) & ((cy < h + coating) | (wrapped & (cy < top + s.mask)))
        er[coated] = s.mask_dk
    energy = _energy(x, y, er, bc)
    vac = _energy(x, y, np.ones_like(er), bc)
    scale = EPS0 * (2 if mode == "single" else 1)
    cap = float(energy.sum()) * scale
    air = float(vac.sum()) * scale
    if not 0 < air <= cap * (1 + 1e-9):
        raise ValueError("Invalid modal capacitance")
    z = 1 / (C0 * sqrt(cap * air))
    return dict(
        mode=mode,
        modal_ohm=z,
        cap_pF_m=cap * 1e12,
        vacuum_pF_m=air * 1e12,
        effective_dk=cap / air,
        delay_ps_mm=sqrt(cap / air) * 1e9 / C0,
        lower_energy_fraction=float(energy[substrate].sum() / energy.sum()),
        nodes=bc.size,
    )
