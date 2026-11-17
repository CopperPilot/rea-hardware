"""Validation of the beam FEM (rea_hardware.vehicle.structure.beam) against closed-form results."""

import numpy as np
import pytest

from rea_hardware.vehicle.structure import beam as B

STEEL = B.MATERIALS["STEEL"]
TUBE = B.circ_tube(0.0318, 0.002)


def _cantilever(L=1.0, n=20, sec=TUBE, shear=True, axis=(1, 0, 0)):
    m = B.Model()
    pts = np.array([[0, 0, 0], np.asarray(axis, float) * L])
    ids = m.mesh_polyline(pts, sec, STEEL, max_len=L / n, shear=shear)
    fixed = np.arange(6) + 6 * ids[0]
    return m, ids, fixed


@pytest.mark.parametrize("shear", [False, True])
def test_cantilever_tip_deflection_and_root_stress(shear):
    L, P = 1.0, 500.0
    m, ids, fixed = _cantilever(L, shear=shear)
    F = np.zeros(m.ndof)
    F[6 * ids[-1] + 2] = -P
    r = m.solve_static(F, fixed=fixed)
    E, Iy = STEEL.E, TUBE.Iy
    expect = P * L**3 / (3 * E * Iy) + (P * L / (STEEL.G * TUBE.Asz) if shear else 0.0)
    tip = -r["u"][6 * ids[-1] + 2]
    assert tip == pytest.approx(expect, rel=1e-6)
    st = m.element_stresses(r["u"])
    sig_root = P * L * (TUBE.dims[0] / 2) / Iy
    assert st["sigma_max"][0, 0] == pytest.approx(sig_root, rel=1e-6)
    # tip rotation (shear does not change the end slope for a tip load in Timoshenko theory)
    assert r["u"][6 * ids[-1] + 4] == pytest.approx(P * L**2 / (2 * E * Iy), rel=1e-6)


def test_cantilever_torsion_and_axial():
    L, Tq, N = 0.8, 120.0, 3000.0
    m, ids, fixed = _cantilever(L)
    F = np.zeros(m.ndof)
    F[6 * ids[-1] + 3] = Tq
    F[6 * ids[-1] + 0] = N
    r = m.solve_static(F, fixed=fixed)
    assert r["u"][6 * ids[-1] + 3] == pytest.approx(Tq * L / (STEEL.G * TUBE.J), rel=1e-9)
    assert r["u"][6 * ids[-1] + 0] == pytest.approx(N * L / (STEEL.E * TUBE.A), rel=1e-9)
    st = m.element_stresses(r["u"])
    sig = N / TUBE.A
    tau = Tq * (TUBE.dims[0] / 2) / TUBE.J
    assert st["vm"][0, 0] == pytest.approx(np.sqrt(sig**2 + 3 * tau**2), rel=1e-6)


def test_cantilever_udl_fixed_end_moment():
    """Distributed load: root moment wL^2/2 must come out exactly with fixed-end corrections."""
    L, w = 1.2, -800.0
    m, ids, fixed = _cantilever(L, n=4)
    udl = {ei: np.array([0, 0, w]) for ei in range(len(m.elements))}
    r = m.solve_static(np.zeros(m.ndof), fixed=fixed, elem_udl=udl)
    st = m.element_stresses(r["u"], r["fe_local"])
    My_root = st["internal"][0, 0, 4]
    assert abs(My_root) == pytest.approx(abs(w) * L**2 / 2, rel=1e-9)
    E, Iy = STEEL.E, TUBE.Iy
    expect = abs(w) * L**4 / (8 * E * Iy) + abs(w) * L**2 / (2 * STEEL.G * TUBE.Asz)
    assert -r["u"][6 * ids[-1] + 2] == pytest.approx(expect, rel=1e-6)


def portal(h=3.0, L=4.0, Ic=None, Ib=None, H=10e3, shear=False, n=12):
    """Fixed-base portal frame, lateral load H at the left knee. Section: rect bar chosen per I."""
    sec_c = B.rect_solid(0.2, 0.3)
    sec_b = B.rect_solid(0.2, 0.4)
    m = B.Model()
    a = m.add_node([0, 0, 0])
    d = m.add_node([L, 0, 0])
    b_ = m.add_node([0, 0, h])
    c = m.add_node([L, 0, h])
    # local y = global y for every member so in-plane bending is about local y (depth along local z)
    m.mesh_polyline([[0, 0, 0], [0, 0, h]], sec_c, STEEL, max_len=h / n, ref=(-1, 0, 0), start_node=a,
                    end_node=b_, shear=shear, member="col_L")
    m.mesh_polyline([[0, 0, h], [L, 0, h]], sec_b, STEEL, max_len=L / n, ref=(0, 0, 1), start_node=b_,
                    end_node=c, shear=shear, member="beam")
    m.mesh_polyline([[L, 0, 0], [L, 0, h]], sec_c, STEEL, max_len=h / n, ref=(-1, 0, 0), start_node=d,
                    end_node=c, shear=shear, member="col_R")
    fixed = np.r_[np.arange(6) + 6 * a, np.arange(6) + 6 * d]
    F = np.zeros(m.ndof)
    F[6 * b_ + 0] = H
    return m, F, fixed, dict(a=a, b=b_, c=c, d=d, sec_c=sec_c, sec_b=sec_b)


def portal_closed_form(h, L, Ic, Ib, E, H):
    """Slope-deflection (no axial shortening): sway and base moment of a fixed-base portal."""
    k = (Ib / L) / (Ic / h)
    sway = H * h**3 * (2 + 3 * k) / (12 * E * Ic * (1 + 6 * k))
    a = 2 * E * Ic / h
    psi = sway / h
    theta = 3 * a * psi / (2 * a + 6 * E * Ib / L)
    m_base = a * (theta - 3 * psi)
    m_top = a * (2 * theta - 3 * psi)
    return sway, abs(m_base), abs(m_top)


def test_portal_frame_vs_slope_deflection():
    h, L, H = 3.0, 4.0, 10e3
    m, F, fixed, n = portal(h, L, H=H)
    r = m.solve_static(F, fixed=fixed)
    Ic, Ib = n["sec_c"].Iy, n["sec_b"].Iy
    sway, mb, mt = portal_closed_form(h, L, Ic, Ib, STEEL.E, H)
    ux = 0.5 * (r["u"][6 * n["b"]] + r["u"][6 * n["c"]])
    # axial shortening of columns is ignored by the hand method -> ~0.5 % here
    assert ux == pytest.approx(sway, rel=0.01)
    st = m.element_stresses(r["u"])
    col_el = [i for i, e in enumerate(m.elements) if e.member == "col_L"]
    m_base_fe = abs(st["internal"][col_el[0], 0, 4])
    assert m_base_fe == pytest.approx(mb, rel=0.01)
    # the global equilibrium: base shears sum to H
    react = r["reactions"]
    assert -(react[6 * n["a"]] + react[6 * n["d"]]) == pytest.approx(H, rel=1e-9)


def _bending_freqs(m, phi, f, comp):
    """Frequencies of modes whose dominant translation is along global ``comp``."""
    out = []
    for c in range(phi.shape[1]):
        t = np.array([np.sum(phi[k::6, c] ** 2) for k in range(3)])
        r = sum(np.sum(phi[k::6, c] ** 2) for k in range(3, 6))
        # A torsion or other pure-rotation mode has no translation, only roundoff (1e-30 against a rotation of
        # 1e4): its "dominant direction" is noise, and which axis wins depends on the BLAS build and thread count.
        if t.sum() <= 1e-9 * (t.sum() + r):
            continue
        if t.argmax() == comp and t[comp] > 0.9 * t.sum():
            out.append(f[c])
    return np.array(out)


def test_bending_filter_ignores_modes_without_translation():
    """A torsion mode whose translations are roundoff must not be read as bending along whichever axis the noise
    favours (it was, on a machine with a different OpenBLAS: 645.5 Hz reported as the third z mode)."""
    phi = np.zeros((12, 3))
    phi[2::6, 0] = 1.0  # z bending
    phi[3::6, 1] = 190.0  # torsion: rotation about x ...
    phi[2::6, 1] = 1e-15  # ... with roundoff in z
    phi[1::6, 2] = 1.0  # y bending
    assert _bending_freqs(None, phi, np.array([10.0, 20.0, 30.0]), 2).tolist() == [10.0]
    assert _bending_freqs(None, phi, np.array([10.0, 20.0, 30.0]), 1).tolist() == [30.0]


@pytest.mark.parametrize("shear,tol,L", [(False, 0.01, 1.0), (True, 0.02, 2.0)])
def test_cantilever_modes(shear, tol, L):
    """Euler-Bernoulli analytic; the Timoshenko model is checked on a slender (L/h = 40) beam."""
    sec = B.rect_tube(0.03, 0.05, 0.002)  # distinct Iy / Iz so planes separate
    m, ids, fixed = _cantilever(L, n=40, sec=sec, shear=shear)
    f, phi = m.solve_modal(12, fixed=fixed)
    fz = _bending_freqs(m, phi, f, 2)[:3]
    beta = np.array([1.875104, 4.694091, 7.854757])
    exact = beta**2 / (2 * np.pi * L**2) * np.sqrt(STEEL.E * sec.Iy / (STEEL.rho * sec.A))
    assert np.allclose(fz, exact, rtol=tol), (fz, exact)


@pytest.mark.parametrize("shear,tol", [(False, 0.01), (True, 0.01)])
def test_simply_supported_modes(shear, tol):
    L = 1.5
    sec = B.rect_tube(0.03, 0.05, 0.002)
    m = B.Model()
    ids = m.mesh_polyline([[0, 0, 0], [L, 0, 0]], sec, STEEL, max_len=L / 40, shear=shear)
    a, b = ids[0], ids[-1]
    fixed = np.r_[6 * a + np.array([0, 1, 2, 3]), 6 * b + np.array([1, 2])]
    f, phi = m.solve_modal(14, fixed=fixed)
    fz = _bending_freqs(m, phi, f, 2)[:3]
    n = np.arange(1, 4)
    exact = (n * np.pi) ** 2 / (2 * np.pi * L**2) * np.sqrt(STEEL.E * sec.Iy / (STEEL.rho * sec.A))
    if shear:
        # shear-flexible beam without rotary inertia (consistent with the mass matrix):
        # w_n^2 = w_EB^2 / (1 + (n pi / L)^2 E I / (kappa G A))
        exact = exact / np.sqrt(1 + (n * np.pi / L) ** 2 * STEEL.E * sec.Iy / (STEEL.G * sec.Asz))
    assert np.allclose(fz, exact, rtol=tol), (fz, exact)


def test_total_mass_and_free_free_rigid_modes():
    m, ids, fixed = _cantilever(1.3, n=13)
    m.add_point_mass(ids[5], 2.5)
    K, M = m.assemble()
    assert m.total_mass(M) == pytest.approx(STEEL.rho * TUBE.A * 1.3 + 2.5, rel=1e-12)
    # rigid-body modes have zero strain energy
    Rb = m.rigid_body_modes()
    assert np.abs(Rb.T @ (K @ Rb)).max() < 1e-6 * np.abs(K).max()
    f, phi = m.solve_modal(8)
    assert np.all(np.abs(f[:6]) < 1e-2) and f[6] > 1.0


def test_rigid_link_and_springs():
    """A point load on a rigid-link offset node gives tip force + moment; a spring in series adds P/k."""
    L, P, k = 1.0, 200.0, 2e5
    m, ids, fixed = _cantilever(L)
    off = m.add_node([L, 0, 0.1])
    m.add_rigid(ids[-1], off)
    base = m.add_node([L, 0, -0.2])
    m.add_spring(off, base, [0, 0, k, 0, 0, 0])
    F = np.zeros(m.ndof)
    F[6 * off + 0] = P  # axial at an offset of 0.1 m -> moment P*0.1 about y at the tip
    r = m.solve_static(F, fixed=np.r_[fixed, 6 * base + np.arange(6)])
    E, Iy = STEEL.E, TUBE.Iy
    Mtip = P * 0.1
    # tip moment My=+P*0.1 gives w = -M L^2/(2EI); spring reacts the vertical motion
    w_free = -Mtip * L**2 / (2 * E * Iy)
    kb = 3 * E * Iy / L**3 / (1 + 3 * E * Iy / (STEEL.G * TUBE.Asz * L**2))
    w = w_free * kb / (kb + k)
    assert r["u"][6 * ids[-1] + 2] == pytest.approx(w, rel=1e-6)


def test_inertia_relief_balanced_load_gives_zero_reactions():
    m, ids, fixed = _cantilever(1.0, n=10)
    m.add_point_mass(ids[-1], 3.0)
    F = np.zeros(m.ndof)
    F[6 * ids[3] + 2] = 100.0  # unbalanced: the body accelerates
    sup = np.r_[6 * ids[0] + np.array([0, 1, 2, 3]), 6 * ids[-1] + np.array([1, 2])]
    r = m.solve_static(F, inertia_relief=True, ir_supports=sup)
    assert np.abs(r["reactions"][sup]).max() < 1e-6
    K, M = m.assemble()
    a_field = m.rigid_body_modes() @ r["accel"]
    # the centre of mass accelerates at F / m_total (accel is about the origin, so use the mass-weighted field)
    a_cm = (M @ a_field)[2::6].sum() / m.total_mass(M)
    assert a_cm == pytest.approx(100.0 / m.total_mass(M), rel=1e-9)
