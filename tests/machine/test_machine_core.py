"""Shared machine core: mass roll-ups, actuator envelope, scorecard, run log and scenarios (fast, numpy only)."""

from __future__ import annotations

import numpy as np
import pytest

from rea_hardware.machine import mass as M
from rea_hardware.machine.actuator import ActuatorSpec
from rea_hardware.machine.runlog import ChannelSpec, LogRecorder, LogSchema, RunLog
from rea_hardware.machine.scenario import Scenario, load_dir
from rea_hardware.machine.scorecard import Criterion, Scorecard, TestResult, TrialStats


def test_vehicle_reexports_are_the_shared_objects():
    from rea_hardware.machine.gearing import iso281, iso6336
    from rea_hardware.vehicle.events import common
    from rea_hardware.vehicle.gearbox import iso281 as v281
    from rea_hardware.vehicle.gearbox import iso6336 as v6336
    from rea_hardware.vehicle.mass import budget
    from rea_hardware.vehicle.parity import scorecard

    assert v6336 is iso6336 and v281 is iso281
    assert budget.Item is M.Item and budget.combine is M.combine
    assert scorecard.SimRow.__name__ == "ScoreRow"
    assert common.write_metrics.__module__ == "rea_hardware.machine.metrics"


def test_combine_parallel_axis():
    a = M.Item("a", "s", "b", 1.0, 1.0, 1.0, np.array([0.0, 0, 0]))
    b = M.Item("b", "s", "b", 1.0, 1.0, 1.0, np.array([1000.0, 0, 0]))
    m, c, J = M.combine([a, b])
    assert m == 2.0 and np.allclose(c, [500, 0, 0])
    assert np.isclose(J[1, 1], 0.5) and np.isclose(J[0, 0], 0.0)


def test_capsule_inertia_limits():
    # zero length -> solid sphere; long thin -> slender rod about the transverse axis
    assert np.allclose(M.capsule_inertia(2.0, 50, [0, 0, 0], [0, 0, 0]), 0.4 * 2.0 * 0.05**2 * np.eye(3))
    J = M.capsule_inertia(1.0, 1, [0, 0, 0], [0, 0, 1000])
    assert np.isclose(J[0, 0], 1.0 / 12, rtol=0.01) and J[2, 2] < 1e-5
    Jc = M.cylinder_inertia(1.0, 50, 100, axis=(1, 0, 0))
    assert np.isclose(Jc[0, 0], 0.5 * 0.05**2)


def test_rollup_rows():
    items = [M.Item("x", "act", "leg", 1.0, 0.9, 1.1, np.array([0.0, 0, 0])),
             M.Item("y", "frame", "torso", 3.0, 2.0, 4.0, np.array([0.0, 0, 400]))]
    r = M.rollup(items)
    assert r["total_kg"] == 4.0 and r["range_kg"] == [2.9, 5.1]
    assert r["com_mm"][2] == 300.0
    assert [s["subsystem"] for s in r["subsystems"]] == ["frame", "act"]
    assert set(r["bodies"]) == {"leg", "torso"}


def test_actuator_envelope():
    a = ActuatorSpec("X", peak_torque=60, rated_torque=20, no_load_rpm=200, rated_voltage=48, mass_kg=0.9,
                     knee_fraction=0.5)
    w0 = a.no_load_speed(44.4)
    assert np.isclose(w0, 200 * 2 * np.pi / 60 * 44.4 / 48)  # 19.4 rad/s, SPEC section 3
    assert a.torque_limit(0.0, 44.4) == 60
    assert np.isclose(a.torque_limit(0.75 * w0, 44.4), 30)
    assert a.torque_limit(w0, 44.4) == 0
    assert a.torque_limit(-w0 * 0.9, 44.4, tau_sign=1.0) == 60  # braking
    assert a.clamp(100, 0.0, 36.0) == 60


def test_criteria_trials_and_scorecard(tmp_path):
    c = Criterion.parse("max_kg <= 31")
    assert c.evaluate({"max_kg": 30.0})["pass"] is True
    assert c.evaluate({"max_kg": 32.0})["pass"] is False
    assert c.evaluate({})["pass"] is None
    s = TrialStats.of([1.0, 2.0, 3.0])
    assert s.n == 3 and s.mean == 2.0 and s.worst == 1.0 and np.isclose(s.variance, 1.0)
    assert TrialStats.of([1.0, 3.0], higher_is_worse=True).worst == 3.0
    card = Scorecard("t")
    crit = [c.evaluate({"max_kg": 30.0})]
    card.add(TestResult("T0.1", "mass", 0, TestResult.status_from(crit), criteria=crit))
    card.add(TestResult("T0.3", "e-stop", 0, "STUB", needs=["hardware"]))
    assert card.passed and card.counts()["STUB"] == 1
    p = card.write_json(tmp_path / "card.json")
    assert p.exists() and "needs hardware" in card.markdown_table()


def test_runlog_roundtrip_and_validate(tmp_path):
    schema = LogSchema("demo", 1, [ChannelSpec("q", "rad", ["a", "b"]), ChannelSpec("p", "W"),
                                   ChannelSpec("opt", "-", required=False)])
    rec = LogRecorder(schema, {"source": "sim"})
    for k in range(5):
        rec.add(k * 0.1, {"q": [k, -k], "p": 2.0 * k})
    rec.event(0.3, "push", force=10.0)
    log = rec.to_log()
    assert log.validate(schema) == []
    assert np.allclose(log.column("q", "b"), [0, -1, -2, -3, -4])
    path = log.save(tmp_path / "run.npz")
    back = RunLog.load(path)
    assert back.meta["source"] == "sim" and back.events[0]["kind"] == "push"
    assert np.allclose(back["p"], log["p"]) and back.units["q"] == "rad"
    assert back.window(0.15, 0.35).t.tolist() == pytest.approx([0.2, 0.3])
    bad = RunLog(np.arange(3.0), {"q": np.zeros((3, 3))})
    probs = bad.validate(schema)
    assert any("missing channel p" in x for x in probs) and any("q:" in x for x in probs)


def test_scenarios_load_sorted(tmp_path):
    for i in (10, 2, 1):
        (tmp_path / f"t{i}.yaml").write_text(
            f"id: T0.{i}\nname: n{i}\ntier: 0\nkind: k\ncriteria: ['m >= 1']\n")
    ids = [s.id for s in load_dir(tmp_path)]
    assert ids == ["T0.1", "T0.2", "T0.10"]
    with pytest.raises(ValueError):
        Scenario.from_dict({"id": "x", "name": "n", "tier": 0, "kind": "k", "status": "maybe"})
