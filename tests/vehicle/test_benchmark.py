"""(a) Meijaard et al. 2007 benchmark bicycle through the full multibody model.

Model: stiff (near-rigid) tyres with tiny relaxation lengths, knife-edge wheels, locked suspension.  Reference:
the benchmark's linearized M, C1, K0, K2 (Meijaard, Papadopoulos, Ruina & Schwab 2007, Proc. R. Soc. A 463:1955,
appendix values), whose eigenvalue crossings give the published weave speed 4.292382536 m/s and capsize speed
6.024262015 m/s.  The first test checks the matrices against those speeds, so a transcription error would show.
"""

import numpy as np
import pytest
from scipy.optimize import brentq

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics import linear
from rea_hardware.vehicle.dynamics.multibody import Vehicle

V_WEAVE = 4.292382536
V_CAPSIZE = 6.024262015

M = np.array([[80.81722, 2.31941332208709], [2.31941332208709, 0.29784188199686]])
C1 = np.array([[0.0, 33.86641391492494], [-0.85035641456978, 1.68540397397560]])
K0 = np.array([[-80.95, -2.59951685249872], [-2.59951685249872, -0.80329488458618]])
K2 = np.array([[0.0, 76.59734589573222], [0.0, 2.65431523794604]])


def ref_eigs(v, g=9.81):
    A = np.block([[np.zeros((2, 2)), np.eye(2)],
                  [-np.linalg.solve(M, g * K0 + v * v * K2), -np.linalg.solve(M, v * C1)]])
    return np.linalg.eigvals(A)


@pytest.fixture(scope="module")
def bike():
    return Vehicle(vm.load("benchmark_bicycle"), locked=("fork", "swing"))


def test_reference_matrices_give_published_speeds():
    vw = brentq(lambda v: max(z.real for z in ref_eigs(v) if abs(z.imag) > 1e-6), 3.5, 5.0, xtol=1e-12)
    vc = brentq(lambda v: [z.real for z in ref_eigs(v) if abs(z.imag) < 1e-9 and abs(z) < 3][0], 5, 7, xtol=1e-12)
    assert vw == pytest.approx(V_WEAVE, abs=1e-8)
    assert vc == pytest.approx(V_CAPSIZE, abs=1e-8)


def test_weave_and_capsize_speeds(bike):
    vw, vc = linear.weave_capsize_speeds(bike)
    print(f"weave {vw:.5f} (ref {V_WEAVE}), capsize {vc:.5f} (ref {V_CAPSIZE})")
    assert vw == pytest.approx(V_WEAVE, rel=0.01)
    assert vc == pytest.approx(V_CAPSIZE, rel=0.01)


@pytest.mark.parametrize("v", [3.0, 5.0, 7.0])
def test_eigenvalues_match(bike, v):
    modes, _ = linear.lateral_modes(bike, v)
    ours = np.array(sorted([z for z, _ in modes], key=lambda z: (z.real, z.imag)))
    ref = np.array(sorted(ref_eigs(v), key=lambda z: (z.real, z.imag)))
    assert len(ours) == 4
    assert np.allclose(ours, ref, atol=0.02 * np.abs(ref).max())
