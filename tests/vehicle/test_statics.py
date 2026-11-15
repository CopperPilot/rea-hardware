"""(b) Static equilibrium of the rough scooter: wheel loads and sag against hand calculations."""

import math

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics.codegen import BODY_NAMES
from rea_hardware.vehicle.dynamics.multibody import IX, NQ, Inputs, Vehicle


@pytest.fixture(scope="module")
def static():
    # hand calculations below are for a left / right symmetric vehicle: the phase-1b bodies (motor + gear case on the
    # left, kerb CoM y ~ +30 mm) are moved onto the centre plane for this check only (the events keep the offset)
    m0 = vm.load("rough_scooter")
    ov = {"bodies": {b: {"com": [float(m0.raw["bodies"][b]["com"][0]), 0.0, float(m0.raw["bodies"][b]["com"][2])]}
                     for b in ("chassis", "steer", "forklow", "swingarm", "rider")}}
    m = vm.load("rough_scooter", ov)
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
    # rear: moments about the swingarm pivot in the deformed configuration (tyre load at the contact point,
    # wheel + swingarm weight) against the shock: F_shock(s) * ds/dswing (the shock line from the frame eyes)
    r = out["r"]
    piv = r[i["chassis"]] + out["R"][i["chassis"]] @ (m.hardpoints["pivot"] - veh.com_ref[i["chassis"]])
    M_hand = (out["rear_Fz"] * (piv[0] - out["rear_P"][0]) - m.mass[i["rwheel"]] * g * (piv[0] - r[i["rwheel"], 0])
              - m.mass[i["swingarm"]] * g * (piv[0] - r[i["swingarm"], 0]))
    sh = sus["rear"]["shock"]
    s, _, ds = veh.shock_state(x[IX["swing"]])
    M_shock = (sh["preload"] + sh["rate"] * s + sh.get("rate2", 0.0) * s * s) * ds  # progressive spring
    got_f = x[IX["fork"]]
    got_r = veh.rear_wheel_travel(x[IX["swing"]])
    print(f"fork sag {1000 * got_f:.1f} mm (hand {1000 * sag_f:.1f}), rear {1000 * got_r:.1f} mm, pivot moment "
          f"{M_shock:.1f} N m (hand {M_hand:.1f})")
    assert got_f == pytest.approx(sag_f, abs=1.5e-3)
    assert M_shock == pytest.approx(M_hand, rel=0.01)
    # and the sag is a sensible fraction of travel (rider sag target ~20-35 %)
    assert 0.15 < got_f / sus["front"]["travel"] < 0.40
    # rear: Öhlins HO 227 with the 60360-08 spring at the ASSUMED 3 mm solo preload sags ~31 % (the 60360-05
    # baseline sagged ~45 %, hence the spring change)
    assert 0.15 < got_r / sus["rear"]["travel"] < 0.40


def test_tyre_deflection_matches_stiffness(static):
    m, veh, x, xd, out = static
    for w in ("front", "rear"):
        assert out[f"{w}_pen"] == pytest.approx(out[f"{w}_Fz"] / m.tyre(w)["kz"], rel=1e-6)
