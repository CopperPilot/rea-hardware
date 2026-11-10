"""Phase-1 mass budget: roll-up arithmetic, totals and the dynamics proposal (rea_hardware.vehicle.mass)."""

from __future__ import annotations

import json

import numpy as np
import pytest
import yaml

from rea_hardware.vehicle.mass import budget as B


def test_combine_parallel_axis():
    a = B.Item("a", "s", "chassis", 2.0, 2.0, 2.0, np.array([0.0, 0.0, 0.0]))
    b = B.Item("b", "s", "chassis", 2.0, 2.0, 2.0, np.array([1000.0, 0.0, 0.0]))
    m, c, J = B.combine([a, b])
    assert m == 4.0
    assert np.allclose(c, [500.0, 0, 0])
    # two 2 kg points 0.5 m from the CoM: Iyy = Izz = 4 * 0.25 = 1.0, Ixx = 0
    assert np.allclose(np.diag(J), [0.0, 1.0, 1.0])


def test_box_and_rod_inertia():
    J = B.box_inertia(12.0, [1000, 2000, 3000])
    assert np.allclose(np.diag(J), [13.0, 10.0, 5.0])
    R = B.rod_inertia(3.0, [0, 0, 0], [0, 0, 2000])
    assert np.allclose(np.diag(R), [1.0, 1.0, 0.0])


@pytest.fixture(scope="module")
def items():
    return B.collect()[0]


def test_frame_matches_as_built(items):
    fr = [i for i in items if i.name.startswith(("frame tubes", "gusset plates"))]
    res = B.RUNS / "structure" / "results.json"
    target = json.loads(res.read_text())["fab_mass"]["total_kg"] if res.exists() else 18.96
    assert sum(i.kg for i in fr) == pytest.approx(target, abs=0.01)
    _, c, _ = B.combine(fr)
    assert 400 < c[0] < 800 and abs(c[1]) < 5 and 250 < c[2] < 600  # frame CoM in the floor / spine region


def test_catalogue_parts_all_counted(items):
    from rea_hardware.vehicle.parts import catalogue as C

    cad = sum(r["mass_kg"] for r in C.mass_properties().values())
    cat = [i for i in items if "CAD of catalogue part" in i.source]
    assert sum(i.kg for i in cat) == pytest.approx(cad, rel=1e-6)


def test_budget_totals_close(items):
    bud = B.budget(items)
    tot = sum(i.kg for i in items)
    assert bud["kerb_kg"] == pytest.approx(tot, abs=0.01)
    assert sum(r["kg"] for r in bud["subsystems"]) == pytest.approx(tot, abs=0.05)
    assert sum(b["mass"] for b in bud["bodies"].values()) == pytest.approx(tot, abs=0.05)
    assert bud["range_kg"][0] <= bud["kerb_kg"] <= bud["range_kg"][1]
    assert bud["front_kg"] + bud["rear_kg"] == pytest.approx(tot, abs=0.02)
    for i in items:
        assert i.lo <= i.kg + 1e-9 and i.kg <= i.hi + 1e-9, i.name
        assert i.body in B.BODIES, i.name
    assert all(i.source for i in items if i.basis == "estimate")  # every estimate states a source


def test_proposal_loads_into_dynamics(items):
    from rea_hardware.vehicle import model as M

    res = {"budget": B.budget(items), "subsystem_sources": {"x": {"source": "test"}}}
    doc = yaml.safe_load(B.proposal(res))
    vm = M.load("rough_scooter", overrides=doc["dynamics_overrides"])
    rider = yaml.safe_load((B.VEH / "data" / "rough_scooter.yaml").read_text())["bodies"]["rider"]["mass"]
    assert vm.total_mass == pytest.approx(res["budget"]["kerb_kg"] + rider, abs=0.1)
