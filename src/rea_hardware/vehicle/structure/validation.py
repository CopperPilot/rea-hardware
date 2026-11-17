"""Closed-form validation numbers for the report (the pass/fail assertions live in
tests/vehicle/test_structure_beam.py; this module only reports the errors)."""

from __future__ import annotations

import numpy as np

from . import beam as B

STEEL = B.MATERIALS["STEEL"]


def _beam(L, n, sec, shear):
    m = B.Model()
    ids = m.mesh_polyline([[0, 0, 0], [L, 0, 0]], sec, STEEL, max_len=L / n, shear=shear)
    return m, ids


def cantilever_static():
    sec = B.circ_tube(0.0318, 0.002)
    L, P = 1.0, 500.0
    out = {}
    for shear in (False, True):
        m, ids = _beam(L, 20, sec, shear)
        F = np.zeros(m.ndof)
        F[6 * ids[-1] + 2] = -P
        r = m.solve_static(F, fixed=6 * ids[0] + np.arange(6))
        exact = P * L**3 / (3 * STEEL.E * sec.Iy) + (P * L / (STEEL.G * sec.Asz) if shear else 0)
        st = m.element_stresses(r["u"])
        s_exact = P * L * sec.dims[0] / 2 / sec.Iy
        out["timoshenko" if shear else "euler_bernoulli"] = {
            "tip_mm": float(-r["u"][6 * ids[-1] + 2] * 1e3), "tip_exact_mm": float(exact * 1e3),
            "tip_err": float(-r["u"][6 * ids[-1] + 2] / exact - 1),
            "root_stress_MPa": float(st["sigma_max"][0, 0] / 1e6), "root_stress_exact_MPa": float(s_exact / 1e6),
            "stress_err": float(st["sigma_max"][0, 0] / s_exact - 1)}
    return out


def portal_frame():
    h, L, H = 3.0, 4.0, 10e3
    sc, sb = B.rect_solid(0.2, 0.3), B.rect_solid(0.2, 0.4)
    m = B.Model()
    a, d = m.add_node([0, 0, 0]), m.add_node([L, 0, 0])
    b, c = m.add_node([0, 0, h]), m.add_node([L, 0, h])
    m.mesh_polyline([[0, 0, 0], [0, 0, h]], sc, STEEL, max_len=h / 12, ref=(-1, 0, 0), start_node=a, end_node=b,
                    shear=False, member="col_L")
    m.mesh_polyline([[0, 0, h], [L, 0, h]], sb, STEEL, max_len=L / 12, start_node=b, end_node=c, shear=False)
    m.mesh_polyline([[L, 0, 0], [L, 0, h]], sc, STEEL, max_len=h / 12, ref=(-1, 0, 0), start_node=d, end_node=c,
                    shear=False)
    F = np.zeros(m.ndof)
    F[6 * b] = H
    r = m.solve_static(F, fixed=np.r_[6 * a + np.arange(6), 6 * d + np.arange(6)])
    Ic, Ib, E = sc.Iy, sb.Iy, STEEL.E
    k = (Ib / L) / (Ic / h)
    sway = H * h**3 * (2 + 3 * k) / (12 * E * Ic * (1 + 6 * k))
    aa = 2 * E * Ic / h
    psi = sway / h
    th = 3 * aa * psi / (2 * aa + 6 * E * Ib / L)
    mb = abs(aa * (th - 3 * psi))
    st = m.element_stresses(r["u"])
    col = [i for i, e in enumerate(m.elements) if e.member == "col_L"]
    ux = 0.5 * (r["u"][6 * b] + r["u"][6 * c])
    return {"sway_mm": float(ux * 1e3), "sway_exact_mm": float(sway * 1e3), "sway_err": float(ux / sway - 1),
            "base_moment_kNm": float(abs(st["internal"][col[0], 0, 4]) / 1e3), "base_moment_exact_kNm": mb / 1e3,
            "base_moment_err": float(abs(st["internal"][col[0], 0, 4]) / mb - 1),
            "note": "slope-deflection closed form ignores axial shortening of the columns"}


def modes():
    sec = B.rect_tube(0.03, 0.05, 0.002)
    out = {}

    def zmodes(m, fixed, n=14):
        f, phi = m.solve_modal(n, fixed=fixed)
        sel = []
        for c in range(phi.shape[1]):
            t = np.array([np.sum(phi[k::6, c] ** 2) for k in range(3)])
            r = sum(np.sum(phi[k::6, c] ** 2) for k in range(3, 6))
            if t.sum() <= 1e-9 * (t.sum() + r):
                continue  # torsion: its translations are roundoff, and their "direction" depends on the BLAS build
            if t.argmax() == 2 and t[2] > 0.9 * t.sum():
                sel.append(f[c])
        return np.array(sel[:3])

    c_EI = np.sqrt(STEEL.E * sec.Iy / (STEEL.rho * sec.A))
    for shear in (False, True):
        L = 1.0 if not shear else 2.0
        m, ids = _beam(L, 40, sec, shear)
        fz = zmodes(m, 6 * ids[0] + np.arange(6))
        beta = np.array([1.875104, 4.694091, 7.854757])
        ex = beta**2 / (2 * np.pi * L**2) * c_EI
        out[f"cantilever_{'timo' if shear else 'eb'}_L{L:g}"] = {"fe_Hz": fz.tolist(), "exact_Hz": ex.tolist(),
                                                                  "err": (fz / ex - 1).tolist()}
        L = 1.5
        m, ids = _beam(L, 40, sec, shear)
        fz = zmodes(m, np.r_[6 * ids[0] + np.array([0, 1, 2, 3]), 6 * ids[-1] + np.array([1, 2])])
        nn = np.arange(1, 4)
        ex = (nn * np.pi) ** 2 / (2 * np.pi * L**2) * c_EI
        if shear:
            ex = ex / np.sqrt(1 + (nn * np.pi / L) ** 2 * STEEL.E * sec.Iy / (STEEL.G * sec.Asz))
        out[f"simply_supported_{'timo' if shear else 'eb'}"] = {"fe_Hz": fz.tolist(), "exact_Hz": ex.tolist(),
                                                                 "err": (fz / ex - 1).tolist()}
    return out


def mass_check():
    sec = B.circ_tube(0.0318, 0.002)
    m, ids = _beam(1.3, 13, sec, True)
    m.add_point_mass(ids[5], 2.5)
    exact = STEEL.rho * sec.A * 1.3 + 2.5
    return {"total_kg": m.total_mass(), "exact_kg": exact, "err": m.total_mass() / exact - 1}


def run_all():
    return {"cantilever_static": cantilever_static(), "portal_frame": portal_frame(), "modes": modes(),
            "mass": mass_check()}
