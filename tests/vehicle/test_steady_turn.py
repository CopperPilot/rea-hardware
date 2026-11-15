"""(c) Steady-state turn: lean ~= atan(a_y / g) plus the round-crown tyre-width correction.

With crown radius rho and CoM height h, the contact patch moves inboard by rho sin(phi), so the lean needed is
phi = phi0 + asin(rho sin(phi0) / (h - rho)), phi0 = atan(v^2 / (g R)) (Cossalter, "Motorcycle Dynamics",
sec. 2.2).  a_y is measured (v x yaw rate) so the path-follower's small radius error does not enter.
Residual differences come from wheel gyroscopics, sideslip and tyre camber/slip sharing (not in the formula).
"""

import math

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics.multibody import Vehicle
from rea_hardware.vehicle.events.common import simulate
from rea_hardware.vehicle.rider import Path, Rider, arc, line


def _turn(v, R, T=10.0):
    m = vm.load("rough_scooter")
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(v, settle=1.0)
    pts = np.vstack([line((-5, 0), (5, 0)), arc((5, R), R, -math.pi / 2, 4 * math.pi)])
    rider = Rider(m, Path(pts), v_ref=v)
    rec, x, status, _ = simulate(veh, rider, x0, T, record_every=10)
    t, ch = rec.arrays()
    w = t > T - 3.0
    phi = abs(np.mean(ch["roll"][w]) - rider._phi_trim)
    a_y = abs(np.mean(ch["speed"][w] * ch["yaw_rate"][w]))
    h = float((m.mass[:, None] * m.com_ref).sum(0)[2] / m.mass.sum()) - 0.03  # minus ~sag
    rho = 0.5 * (m.wheel("front")["crown_radius"] + m.wheel("rear")["crown_radius"])
    phi0 = math.atan(a_y / m.g)
    phi_hand = phi0 + math.asin(rho * math.sin(phi0) / (h - rho))
    r_mean = float(np.mean(np.hypot(ch["x"][w] - 5, ch["y"][w] - R)))
    return status, math.degrees(phi), math.degrees(phi0), math.degrees(phi_hand), r_mean


@pytest.mark.slow
@pytest.mark.parametrize("v,R", [(6.0, 20.0), (8.0, 15.0)])
def test_steady_turn_lean(v, R):
    status, phi, phi0, phi_hand, r_mean = _turn(v, R)
    print(f"v={v} R={R}: lean {phi:.2f} deg, atan(ay/g) {phi0:.2f}, with tyre width {phi_hand:.2f}, r={r_mean:.2f}")
    assert status == "completed"
    assert abs(r_mean - R) < 0.3
    assert phi == pytest.approx(phi_hand, abs=1.0)
    assert phi > phi0  # round tyres always need more lean than the thin-disc value
