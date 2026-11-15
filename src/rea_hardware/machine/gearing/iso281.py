"""Rolling-bearing basic rating life, ISO 281:2007 (single-row deep groove ball bearings).

    L10 = (C / P)^p  [10^6 revolutions], p = 3 for ball bearings
    P = X Fr + Y Fa, with e, X, Y from ISO 281 Table 3 (normal clearance) as a function of f0 Fa / C0
    L10h = 10^6 L10 / (60 n)
    variable load (ISO 281 / ISO 76-style cubic mean): P_eq = (sum P_i^3 N_i / sum N_i)^(1/3)

The Table 3 values below are the ISO 281 values reproduced in the SKF Rolling bearings catalogue (deep groove ball
bearings, "Equivalent dynamic bearing load", calculation factors for single-row bearings, normal clearance):
https://www.skf.com/group/products/rolling-bearings/ball-bearings/deep-groove-ball-bearings (product data pages).
The modified life a_ISO (contamination / viscosity) is not used: a1 (reliability) only, L10 at 90 %.
"""

from __future__ import annotations

import math

import numpy as np

# f0 Fa / C0, e, Y  (X = 0.56 when Fa / Fr > e; X = 1, Y = 0 otherwise)
TABLE3 = [
    (0.172, 0.19, 2.30), (0.345, 0.22, 1.99), (0.689, 0.26, 1.71), (1.03, 0.28, 1.55), (1.38, 0.30, 1.45),
    (2.07, 0.34, 1.31), (3.45, 0.38, 1.15), (5.17, 0.42, 1.04), (6.89, 0.44, 1.00),
]
# ISO 281 Table 12 life-adjustment factor a1 for reliability
A1 = {90: 1.0, 95: 0.64, 96: 0.55, 97: 0.47, 98: 0.37, 99: 0.25}


def e_xy(fa: float, fr: float, c0: float, f0: float) -> tuple[float, float, float]:
    """(e, X, Y) for a single-row deep groove ball bearing."""
    t = np.array(TABLE3)
    r = f0 * fa / c0
    e = float(np.interp(r, t[:, 0], t[:, 1]))
    y = float(np.interp(r, t[:, 0], t[:, 2]))
    if fr <= 0 or fa / fr <= e:
        return e, 1.0, 0.0
    return e, 0.56, y


def equivalent_load(fr: float, fa: float, c0: float, f0: float) -> float:
    _, x, y = e_xy(abs(fa), abs(fr), c0, f0)
    return x * abs(fr) + y * abs(fa)


def l10(c: float, p: float, exponent: float = 3.0) -> float:
    """Basic rating life in millions of revolutions."""
    return math.inf if p <= 0 else (c / p) ** exponent


def l10h(c: float, p: float, n_rpm: float, exponent: float = 3.0) -> float:
    return l10(c, p, exponent) * 1e6 / (60.0 * n_rpm)


def mean_load(p_i, n_i, exponent: float = 3.0) -> float:
    """Cubic-mean equivalent load over load bins P_i [N] with revolutions n_i."""
    p_i, n_i = np.asarray(p_i, float), np.asarray(n_i, float)
    return float((np.sum(p_i ** exponent * n_i) / np.sum(n_i)) ** (1 / exponent))


def life_spectrum(c: float, p_i, n_i, reliability: int = 90, exponent: float = 3.0) -> float:
    """Life in millions of revolutions for a load spectrum (Miner sum of (P/C)^p per revolution)."""
    return A1[reliability] * l10(c, mean_load(p_i, n_i, exponent), exponent)
