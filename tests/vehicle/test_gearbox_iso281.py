"""ISO 281 basic rating life (rea_hardware.vehicle.gearbox.iso281) with SKF catalogue ratings.

SKF 6205 (C 14.8 kN, C0 7.8 kN, f0 13.9) from the SKF data listed at
https://www.coolenbearings.com/skf/ball-bearings/deep-groove/6205-2rsh ; e / X / Y from ISO 281 Table 3 (normal
clearance) as reproduced in the SKF catalogue.
"""

from __future__ import annotations

import pytest

from rea_hardware.vehicle.gearbox import iso281 as B

C, C0, F0 = 14_800.0, 7_800.0, 13.9


def test_l10_closed_form():
    # P = C / 10 -> L10 = 1000 million revolutions; hours at 1500 rpm
    assert B.l10(C, C / 10) == pytest.approx(1000.0)
    assert B.l10h(C, C / 10, 1500.0) == pytest.approx(1000e6 / (60 * 1500))
    assert B.l10(C, 0.0) == float("inf")


def test_equivalent_load_table():
    # pure radial: X = 1, Y = 0
    assert B.equivalent_load(1000.0, 0.0, C0, F0) == pytest.approx(1000.0)
    # f0 Fa / C0 = 13.9 * 600 / 7800 = 1.069 -> e = 0.2823, Y = 1.539 (linear in Table 3 between 1.03 and 1.38)
    e, x, y = B.e_xy(600.0, 1000.0, C0, F0)
    r = F0 * 600 / C0
    assert e == pytest.approx(0.28 + (r - 1.03) / (1.38 - 1.03) * 0.02, abs=1e-6)
    assert x == 0.56
    assert y == pytest.approx(1.55 + (r - 1.03) / (1.38 - 1.03) * (1.45 - 1.55), abs=1e-6)
    assert B.equivalent_load(1000.0, 600.0, C0, F0) == pytest.approx(0.56 * 1000 + y * 600)
    # small axial load below e: radial only
    assert B.equivalent_load(1000.0, 100.0, C0, F0) == pytest.approx(1000.0)


def test_spectrum_cubic_mean():
    # two equal-revolution bins at P and 2P -> P_eq = P (9/2)^(1/3)
    p = 1000.0
    assert B.mean_load([p, 2 * p], [1.0, 1.0]) == pytest.approx(p * (4.5) ** (1 / 3))
    # Miner: life with the mean load equals the harmonic combination of the bin lives
    L1, L2 = B.l10(C, p), B.l10(C, 2 * p)
    assert B.life_spectrum(C, [p, 2 * p], [1, 1]) == pytest.approx(1 / (0.5 / L1 + 0.5 / L2))
    assert B.life_spectrum(C, [p], [1], reliability=99) == pytest.approx(0.25 * L1)
