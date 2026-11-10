"""Phase-1 rider upper-body DOFs (lean, hunch), pillion and tyre band: the additions must not change the physics
they replace, and must behave like a seated rider.

(a) the split of the lumped rider preserves total mass, CoM and inertia exactly;
(b) at rest the rider-DOF model has the phase-0 wheel loads and sag (rigid rider = locked DOFs);
(c) the upper-body modes sit in the seated-human band (1.5-3.5 Hz);
(d) with active lean-in, the *system* CoM lean still satisfies the steady-turn balance, while the bike leans less;
(e) the tyre band overrides scale stiffness / grip as documented; the 2-up variant adds the pillion's weight.
"""

import math

import numpy as np
import pytest

from rea_hardware.vehicle import model as vm
from rea_hardware.vehicle.dynamics.multibody import IB, IX, NQ, Inputs, Vehicle
from rea_hardware.vehicle.dynamics.occupant import Occupant, two_link
from rea_hardware.vehicle.dynamics.tyre import band_overrides
from rea_hardware.vehicle.events import PILLION, load_variant
from rea_hardware.vehicle.events.common import simulate
from rea_hardware.vehicle.rider import Path, Rider, arc, line


@pytest.fixture(scope="module")
def m():
    return vm.load("rough_scooter")


def _lumped(mass, com, inertia):
    M = mass.sum()
    c = (mass[:, None] * com).sum(0) / M
    I = np.zeros((3, 3))  # noqa: E741
    for mi, ci, Ii in zip(mass, com, inertia, strict=True):
        d = ci - c
        I += Ii + mi * (d @ d * np.eye(3) - np.outer(d, d))
    return M, c, I


def test_split_preserves_mass_properties(m):
    veh = Vehicle(m)
    ic, ir = IB["chassis"], IB["rider"]
    a = _lumped(veh.mass[[ic, ir]], veh.com_ref[[ic, ir]], veh.I[[ic, ir]])
    assert a[0] == pytest.approx(m.mass[ic], rel=1e-12)
    assert np.allclose(a[1], m.com_ref[ic], atol=1e-12)
    assert np.allclose(a[2], m.inertia[ic], atol=1e-9)
    assert 0.48 < veh.mass[ir] / 75.0 < 0.50  # de Leva: head, upper + mid trunk, arms = 49.1 %
    assert np.linalg.eigvalsh(veh.I[ic]).min() > 0


def test_occupant_segments_scale_with_stature():
    o = Occupant(stature=1.75)
    assert sum(v["m"] for k, v in o.seg.items()) + sum(o.seg[k]["m"] for k in
                                                      ("upper_arm", "forearm", "hand", "thigh", "shank", "foot")) \
        == pytest.approx(75.0, rel=1e-3)
    lm = o.trunk_landmarks(np.zeros(3), o.trunk_axis())
    assert 0.80 < np.linalg.norm(lm["VERT"]) < 0.90  # seated height above the hip joint (~0.85 m)
    b = two_link(np.zeros(3), np.array([0.5, 0, 0]), 0.3, 0.3, np.array([0, 0, 1.0]))
    assert np.linalg.norm(b) == pytest.approx(0.3) and np.linalg.norm(b - [0.5, 0, 0]) == pytest.approx(0.3)


def test_static_loads_same_with_and_without_rider_dof(m):
    out = []
    for dof in (False, True):
        veh = Vehicle(m, rider_dof=dof)
        x = veh.static_equilibrium(0.0)
        o = {}
        xd = veh.deriv(x, Inputs(), o)
        assert np.abs(xd[NQ:2 * NQ]).max() < 1e-6
        out.append((o["front_Fz"], o["rear_Fz"], x[IX["fork"]], x[IX["swing"]], x[IX["hunch"]]))
    (f0, r0, k0, s0, _), (f1, r1, k1, s1, h1) = out
    assert f1 == pytest.approx(f0, rel=2e-3) and r1 == pytest.approx(r0, rel=2e-3)
    assert k1 == pytest.approx(k0, abs=3e-4) and s1 == pytest.approx(s0, abs=1e-3)
    assert abs(math.degrees(h1)) < 1.0  # the posture torque holds the trunk at the reference posture


def test_upper_body_mode_frequencies(m):
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(0.0)
    A = veh.linearize(x0)
    keep = [IX["lean"], IX["hunch"], NQ + IX["lean"], NQ + IX["hunch"]]
    # upper body against a held chassis: the 2-DOF sub-block (other states frozen)
    lam = np.linalg.eigvals(A[np.ix_(keep, keep)])
    f = sorted({round(abs(z.imag) / (2 * math.pi), 3) for z in lam if abs(z.imag) > 1e-6})
    assert len(f) == 2
    assert all(1.5 < fi < 3.5 for fi in f), f


@pytest.mark.slow
def test_lean_in_keeps_steady_turn_balance(m):
    v, R, T = 8.0, 15.0, 10.0
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(v, settle=1.0)
    pts = np.vstack([line((-5, 0), (5, 0)), arc((5, R), R, -math.pi / 2, 4 * math.pi)])
    res = {}
    for lean_in in (0.0, 0.25):
        rider = Rider(m, Path(pts), v_ref=v)
        rider.lean_in = lean_in
        rec, x, status, _ = simulate(veh, rider, x0, T, record_every=10)
        t, ch = rec.arrays()
        w = t > T - 3.0
        assert status == "completed"
        res[lean_in] = (abs(np.mean(ch["roll"][w])), abs(np.mean(ch["rider_lean"][w])),
                        abs(np.mean(ch["speed"][w] * ch["yaw_rate"][w])), ch, w)
    phi0, _, _, _, _ = res[0.0]
    phi1, rl1, ay1, ch, w = res[0.25]
    assert phi1 < phi0 - math.radians(0.5)  # leaning in, the bike itself leans less
    assert math.degrees(rl1) > 3.0  # and the rider visibly leans into the turn
    # system CoM lean about the contact line ~ atan(a_y / g) + crown term, same as the lean-with case
    dx = ch["com_x"][w] - 0.5 * (ch["front_P_x"][w] + ch["rear_P_x"][w])
    dy = ch["com_y"][w] - 0.5 * (ch["front_P_y"][w] + ch["rear_P_y"][w])
    yaw = ch["yaw"][w]
    com_y = -np.sin(yaw) * dx + np.cos(yaw) * dy  # lateral offset of the CoM from the contact line (heading frame)
    com_z = ch["com_z"][w]
    phi_sys = abs(np.mean(np.arctan2(com_y, com_z)))
    assert math.degrees(phi_sys) == pytest.approx(math.degrees(math.atan(ay1 / 9.81)), abs=1.5)


def test_tyre_band_and_pillion(m):
    o = band_overrides(m.raw, "soft_low", "dry")["tyres"]["front"]
    assert o["mux"] == pytest.approx(0.64) and o["Ky"] == pytest.approx(0.8 * m.raw["tyres"]["front"]["Ky"])
    assert band_overrides(m.raw, "nominal", "wet")["tyres"]["rear"]["muy"] == pytest.approx(0.45)
    assert m.raw["tyres"]["front"]["mux"] == pytest.approx(0.80)  # owner decision: dry peak friction 0.8
    m2, var = load_variant(pillion=True)
    veh1, veh2 = Vehicle(m), Vehicle(m2)
    assert veh2.total_mass - veh1.total_mass == pytest.approx(PILLION["mass"])
    assert var["pillion"] and m2.raw["tyres"]["rear"]["kz"] > m.raw["tyres"]["rear"]["kz"]
