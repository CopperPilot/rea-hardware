"""Mass budget items and roll-ups shared by every machine (scooter, robot).

An :class:`Item` is one line of a mass budget: nominal mass with a [low, high] range, a CoM, an inertia about its
own CoM, the subsystem (row of the budget table) and the body that carries it (a dynamics body of the vehicle, a link
of the robot). :func:`combine` sums items with the parallel-axis theorem; :func:`rollup` gives the totals, the
independent-error band and the per-subsystem and per-body rows.

Units: CoM in **mm**, mass in kg, inertia in kg m^2 about the item's own CoM (the vehicle's convention; the robot
converts its metre geometry when it builds items). Moved here from vehicle/mass/budget.py, which re-exports
``Item``, ``box_inertia``, ``rod_inertia`` and ``combine``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Item:
    name: str
    subsystem: str
    body: str
    kg: float
    lo: float
    hi: float
    com: np.ndarray  # mm
    inertia: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))  # kg m^2 about own CoM
    basis: str = "estimate"
    source: str = ""

    def row(self) -> dict:
        return {"name": self.name, "subsystem": self.subsystem, "body": self.body, "kg": round(self.kg, 3),
                "range_kg": [round(self.lo, 3), round(self.hi, 3)], "com_mm": np.round(self.com, 1).tolist(),
                "basis": self.basis, "source": self.source}


def box_inertia(m: float, box_mm) -> np.ndarray:
    """Uniform box [dx, dy, dz] mm about its centre, axes along the box edges."""
    a, b, c = (np.asarray(box_mm, float) * 1e-3)
    return m / 12.0 * np.diag([b * b + c * c, a * a + c * c, a * a + b * b])


def rod_inertia(m: float, p0, p1) -> np.ndarray:
    """Slender rod between p0 and p1 (mm) about its centre."""
    d = (np.asarray(p1, float) - np.asarray(p0, float)) * 1e-3
    L2 = float(d @ d)
    if L2 == 0:
        return np.zeros((3, 3))
    t = d / math.sqrt(L2)
    return m * L2 / 12.0 * (np.eye(3) - np.outer(t, t))


def _axis_frame(axis) -> np.ndarray:
    """Columns: two unit vectors normal to ``axis`` and the axis itself."""
    t = np.asarray(axis, float)
    t = t / np.linalg.norm(t)
    a = np.array([1.0, 0, 0]) if abs(t[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(t, a)
    u /= np.linalg.norm(u)
    return np.column_stack([u, np.cross(t, u), t])


def cylinder_inertia(m: float, radius_mm: float, length_mm: float, axis=(0, 0, 1)) -> np.ndarray:
    """Solid cylinder about its centre; ``axis`` is the cylinder axis (any direction)."""
    r, L = radius_mm * 1e-3, length_mm * 1e-3
    ia = 0.5 * m * r * r
    it = m * (3 * r * r + L * L) / 12.0
    R = _axis_frame(axis)
    return R @ np.diag([it, it, ia]) @ R.T


def capsule_inertia(m: float, radius_mm: float, p0, p1) -> np.ndarray:
    """Solid capsule (cylinder p0-p1 plus hemispherical caps, uniform density) about its centre."""
    d = (np.asarray(p1, float) - np.asarray(p0, float)) * 1e-3
    L = float(np.linalg.norm(d))
    r = radius_mm * 1e-3
    if L == 0:
        return 0.4 * m * r * r * np.eye(3)
    vc, vh = math.pi * r * r * L, 4.0 / 3.0 * math.pi * r ** 3
    mc, mh = m * vc / (vc + vh), m * vh / (vc + vh)  # cylinder / both caps
    ia = 0.5 * mc * r * r + 0.4 * mh * r * r
    # transverse: cylinder + two hemispheres (each 0.259 m r^2 about its own CoM, CoM 3r/8 from the flat face)
    it = mc * (3 * r * r + L * L) / 12.0 + mh * (0.4 * r * r + L * L / 4.0 + 3.0 * L * r / 8.0)
    R = _axis_frame(d)
    return R @ np.diag([it, it, ia]) @ R.T


def combine(items) -> tuple[float, np.ndarray, np.ndarray]:
    """(mass kg, CoM mm, inertia about the CoM kg m^2)."""
    items = list(items)
    m = sum(i.kg for i in items)
    if m <= 0:
        return 0.0, np.zeros(3), np.zeros((3, 3))
    c = sum(i.kg * i.com for i in items) / m
    J = np.zeros((3, 3))
    for i in items:
        d = (i.com - c) * 1e-3
        J += i.inertia + i.kg * (float(d @ d) * np.eye(3) - np.outer(d, d))
    return m, c, J


def item_from_yaml(d: dict) -> Item:
    """One budget line from YAML: name, kg, range [lo, hi], at [x, y, z] mm, optional box [dx, dy, dz] mm,
    body, subsystem, basis, source."""
    com = np.asarray(d["at"], float)
    J = box_inertia(d["kg"], d["box"]) if "box" in d else np.zeros((3, 3))
    lo, hi = d.get("range", [d["kg"], d["kg"]])
    return Item(d["name"], d["subsystem"], d["body"], float(d["kg"]), float(lo), float(hi), com, J,
                d.get("basis", "estimate"), " ".join(str(d.get("source", "")).split()))


def _r(a, n=4):
    return np.round(np.asarray(a, float), n).tolist()


def sigma_kg(items) -> float:
    """Independent-error band: each item uniform on [lo, hi] -> sigma = (hi - lo) / sqrt(12), summed in quadrature."""
    return math.sqrt(sum(((i.hi - i.lo) / math.sqrt(12)) ** 2 for i in items))


def subsystem_rows(items, total_kg: float | None = None) -> list[dict]:
    """One row per subsystem (mass, range, CoM, share of the total, bases), heaviest first."""
    items = list(items)
    tot = total_kg if total_kg is not None else sum(i.kg for i in items)
    subs: dict[str, list[Item]] = {}
    for i in items:
        subs.setdefault(i.subsystem, []).append(i)
    rows = []
    for s, its in subs.items():
        m, c, _ = combine(its)
        rows.append({"subsystem": s, "kg": round(m, 3), "range_kg": [round(sum(i.lo for i in its), 3),
                                                                     round(sum(i.hi for i in its), 3)],
                     "com_mm": _r(c, 1), "share": round(m / tot, 4) if tot else 0.0,
                     "basis": sorted({i.basis for i in its})})
    rows.sort(key=lambda r: -r["kg"])
    return rows


def body_rows(items, bodies) -> dict[str, dict]:
    """Mass, CoM, inertia about the body CoM and range for each named body."""
    items = list(items)
    out = {}
    for b in bodies:
        its = [i for i in items if i.body == b]
        m, c, J = combine(its)
        out[b] = {"mass": round(m, 3), "com_mm": _r(c, 1), "inertia_kgm2": _r(J, 4),
                  "range_kg": [round(sum(i.lo for i in its), 3), round(sum(i.hi for i in its), 3)]}
    return out


def rollup(items, bodies=None) -> dict:
    """Totals (nominal, range, sigma, CoM, inertia) + subsystem rows + body rows (``bodies`` defaults to every
    body named by the items, in first-seen order)."""
    items = list(items)
    m, c, J = combine(items)
    if bodies is None:
        bodies = list(dict.fromkeys(i.body for i in items))
    return {"total_kg": round(m, 3), "range_kg": [round(sum(i.lo for i in items), 3),
                                                  round(sum(i.hi for i in items), 3)],
            "sigma_kg": round(sigma_kg(items), 3), "com_mm": _r(c, 1), "inertia_kgm2": _r(J, 4),
            "subsystems": subsystem_rows(items, m), "bodies": body_rows(items, bodies)}
