"""(b) Static equilibrium of the rough scooter: wheel loads and sag against hand calculations."""

import math

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics.codegen import BODY_NAMES
from rea_hardware.vehicle.dynamics.multibody import IX, NQ, Inputs, Vehicle


@pytest.fixture(scope="module")
def static():
    m = vm.load("rough_scooter")
    veh = Vehicle(m)
    x = veh.static_equilibrium(0.0)
    out = {}
    xd = veh.deriv(x, Inputs(), out)
    return m, veh, x, xd, out


def test_equilibrium_is_at_rest(static):
    m, veh, x, xd, out = static
    assert np.abs(xd[NQ:2 * NQ]).max() < 1e-6


def test_wheel_loads_match_moment_balance(static):
    m, veh, x, xd, out = static
    g = m.g
    W = m.mass.sum() * g
    # hand calc: moments about the rear contact with reference-geometry CoMs (sag moves them < 1 %)
    x_cg = (m.mass * m.com_ref[:, 0]).sum() / m.mass.sum()
    wb = m.raw["geometry"]["wheelbase"]
    Ff_hand = W * x_cg / wb
    Fr_hand = W - Ff_hand
    print(f"front {out['front_Fz']:.1f} N (hand {Ff_hand:.1f}), rear {out['rear_Fz']:.1f} N (hand {Fr_hand:.1f})")
    assert out["front_Fz"] + out["rear_Fz"] == pytest.approx(W, rel=1e-6)
    assert out["front_Fz"] == pytest.approx(Ff_hand, rel=0.015)
    assert out["rear_Fz"] == pytest.approx(Fr_hand, rel=0.015)


def test_sag_matches_spring_calc(static):
    m, veh, x, xd, out = static
    g = m.g
    sus = m.susp
    i = {b: k for k, b in enumerate(BODY_NAMES)}
    # front: the fork spring carries the axial component of (tyre load - unsprung weight)
    rake = math.radians(m.raw["geometry"]["rake_deg"]) + x[IX["pitch"]]
    W_uf = (m.mass[i["forklow"]] + m.mass[i["fwheel"]]) * g
    F_axial = (out["front_Fz"] - W_uf) * math.cos(rake)
    sag_f = (F_axial - sus["front"]["preload"]) / sus["front"]["rate"]
    # rear: moments about the swingarm pivot (wheel-rate spring at the axle)
    arm = sus["rear"]["arm"]
    lever_sa = abs(m.com_ref[i["swingarm"], 0] - m.hardpoints["pivot"][0])
    F_wheel = out["rear_Fz"] - m.mass[i["rwheel"]] * g - m.mass[i["swingarm"]] * g * lever_sa / arm
    sag_r = (F_wheel - sus["rear"]["preload"]) / sus["rear"]["rate"]
    got_f = x[IX["fork"]]
    got_r = arm * x[IX["swing"]]
    print(f"fork sag {1000 * got_f:.1f} mm (hand {1000 * sag_f:.1f}), rear {1000 * got_r:.1f} mm (hand {1000 * sag_r:.1f})")
    assert got_f == pytest.approx(sag_f, abs=1.5e-3)
    assert got_r == pytest.approx(sag_r, abs=1.5e-3)
    # and the sag is a sensible fraction of travel (rider sag target ~20-35 %)
    assert 0.15 < got_f / sus["front"]["travel"] < 0.40
    assert 0.15 < got_r / sus["rear"]["travel"] < 0.40


def test_tyre_deflection_matches_stiffness(static):
    m, veh, x, xd, out = static
    for w in ("front", "rear"):
        assert out[f"{w}_pen"] == pytest.approx(out[f"{w}_Fz"] / m.tyre(w)["kz"], rel=1e-6)
