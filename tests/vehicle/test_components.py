"""Fast unit checks of the tyre, road and motor pieces."""

import math

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics.road import Hump, Road
from rea_hardware.vehicle.dynamics.tyre import MFTyre
from rea_hardware.vehicle.rider import Motor


@pytest.fixture(scope="module")
def m():
    return vm.load("rough_scooter")


def test_tyre_slopes_and_peak(m):
    p = m.tyre("front")
    t = MFTyre(p)
    Fz = p["Fz0"]
    e = 1e-5
    assert t.forces(Fz, e, 0, 0, 10)[0] / e == pytest.approx(p["Kx"] * Fz, rel=1e-3)
    assert t.forces(Fz, 0, e, 0, 10)[1] / e == pytest.approx(p["Ky"] * Fz, rel=1e-3)
    assert t.forces(Fz, 0, 0, e, 10)[1] / e == pytest.approx(p["Kg"] * Fz, rel=1e-3)
    peak = max(t.forces(Fz, k, 0, 0, 10)[0] for k in np.linspace(0, 1, 201))
    assert peak == pytest.approx(p["mux"] * Fz, rel=0.01)
    # combined slip reduces lateral force; camber and slip add
    assert abs(t.forces(Fz, 0.1, 0.05, 0, 10)[1]) < abs(t.forces(Fz, 0, 0.05, 0, 10)[1])
    assert t.forces(Fz, 0, 0.02, 0.3, 10)[1] > t.forces(Fz, 0, 0.0, 0.3, 10)[1] > 0


def test_irc99_hump_geometry():
    h = Hump(0.0)
    assert h.radius == pytest.approx(17.1625, abs=1e-3)  # IRC:99-1988: ~17 m radius
    assert float(h.h(np.array([1.85]))[0]) == pytest.approx(0.10, abs=1e-6)
    assert float(h.h(np.array([0.0]))[0]) == pytest.approx(0.0, abs=1e-6)


def test_enveloping_road_is_smooth_and_bounded():
    road = Road([Hump(0.0)])
    road.prepare("t", 0.25)
    xs = np.linspace(-1, 5, 3001)
    w = np.array([road.effective("t", x)[0] for x in xs])
    assert w.max() <= 0.1 + 1e-9 and w.max() > 0.09
    assert np.abs(np.diff(w)).max() < 0.001  # no step inputs at the hump edges


def test_motor_limits(m):
    mot = Motor.from_params(m.raw["motor"])
    assert mot.limits(100.0)[0] == pytest.approx(m.raw["motor"]["peak_torque"])
    assert m.raw["motor"]["peak_torque"] == pytest.approx(22.0)
    w = 600.0
    assert mot.limits(w)[0] * w == pytest.approx(4700.0)
    assert mot.limits(9000 * 2 * math.pi / 60)[0] == 0.0
