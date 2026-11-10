"""Scooter frame model sanity: mass budget, free-body consistency, balanced load cases, S11 statics."""

import numpy as np
import pytest

from rea_hardware.vehicle.structure import fatigue as FT
from rea_hardware.vehicle.structure import frame as FR
from rea_hardware.vehicle.structure import loadcases as LC


@pytest.fixture(scope="module")
def models():
    spec = FR.load_spec()
    return spec, FR.build_vehicle(spec), FR.build_vehicle(spec, occupants=("rider",))


def test_mass_budget_and_geometry(models):
    spec, v2, _ = models
    kerb = FR.build_vehicle(spec, occupants=())
    assert FR.mass_properties(kerb)["mass"] == pytest.approx(spec["kerb_kg"], rel=1e-9)
    assert FR.mass_properties(v2)["mass"] == pytest.approx(spec["kerb_kg"] + 150.0, rel=1e-9)
    # wheelbase from the contact nodes; trail in the expected scooter range
    m = v2.model
    wb = m.nodes[v2.contact["front"]][0] - m.nodes[v2.contact["rear"]][0]
    assert wb * 1e3 == pytest.approx(spec["geometry"]["wheelbase"], abs=1e-6)
    assert 70 < v2.derived["trail_mm"] < 100
    # ground clearance: lowest frame tube bottom >= 160 mm (DESIGN.md S1)
    lowest = min(m.nodes[e.i][2] - e.sec.outer_radius for e in (m.elements[k] for k in v2.frame_elements))
    assert lowest * 1e3 >= 160


def test_rigid_body_modes_carry_no_strain_energy(models):
    """Every spring / link is rotation-invariant, so inertia relief is exact."""
    _, v2, _ = models
    K, _ = v2.model.assemble()
    Rb = v2.model.rigid_body_modes()
    E = Rb.T @ (K @ Rb)
    assert np.abs(E).max() < 1e-6 * abs(K).max()


def test_load_cases_balanced_and_accelerations(models):
    spec, v2, v1 = models
    cases = {c.name: c for c in LC.static_cases(v2, v1, spec)}
    for name, c in cases.items():
        if c.accel is None:
            continue
        v = v1 if name == "pillion_step_on" else v2
        assert np.abs(c.reactions[v.ir_supports()]).max() < 1e-3, name
    a = LC.cg_accel(v2, cases["braking_1g"].accel)
    assert a[0] / 9.80665 == pytest.approx(-1.0, abs=1e-6)
    a = LC.cg_accel(v2, cases["vertical_3g"].accel)
    assert a[2] / 9.80665 == pytest.approx(2.0, abs=1e-6)
    a = LC.cg_accel(v2, cases["cornering_1g"].accel)
    assert a[1] / 9.80665 == pytest.approx(1.0, abs=1e-6)


def test_s11_static_frame_passes(models):
    """The phase-0 rough frame (rev 3) meets stress <= fy / 1.5 in every S11 static case."""
    spec, v2, v1 = models
    for c in LC.static_cases(v2, v1, spec):
        v = v1 if c.name == "pillion_step_on" else v2
        rows = [r for r in LC.member_summary(v, c) if r["group"] == "frame"]
        assert rows[0]["SF_yield"] >= 1.5, (c.name, rows[0])


def test_bare_frame_first_mode_above_wheel_hop(models):
    spec, _, _ = models
    bare = FR.build_vehicle(spec, occupants=(), running_gear=False)
    f, _, rows = LC.modal(bare, n=3)
    assert rows[0]["f_Hz"] > 25.0  # well clear of wheel hop (~12-20 Hz)


def test_iiw_sn_curve_and_rainflow():
    # constant amplitude at the FAT stress range: exactly 2e6 cycles to failure
    assert FT.iiw_damage(np.array([71e6]), np.array([2e6]), 71) == pytest.approx(1.0)
    # below the knee the slope is 22
    s_knee = 71 * (2e6 / 1e7) ** (1 / 3)
    assert FT.iiw_damage(np.array([s_knee * 1e6]), np.array([1e7]), 71) == pytest.approx(1.0)
    assert FT.iiw_damage(np.array([0.5 * s_knee * 1e6]), np.array([1e7 * 2**22]), 71) == pytest.approx(1.0)
    rv = FT._reversals(np.array([0, 1, 1, 2, 1, 0, -1, 0, 3, 2]))
    assert rv.tolist() == [0, 2, -1, 3, 2]


def test_iso8608_profile_variance():
    """Displacement PSD integral matches ISO 8608 class C within sampling scatter."""
    x, z = FT.iso8608_profile(4000.0, "C", seed=3)
    n1, n2 = 0.011, 2.83
    var = 256e-6 * 0.1**2 * (1 / n1 - 1 / n2)
    assert np.var(z) == pytest.approx(var, rel=0.3)
