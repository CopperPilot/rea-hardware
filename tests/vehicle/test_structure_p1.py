"""Phase-1 frame: bends, joint SCFs, mission road model, statics, fab definition and exports."""

import numpy as np
import pytest

from rea_hardware.vehicle.structure import beam as B
from rea_hardware.vehicle.structure import fab as FB
from rea_hardware.vehicle.structure import frame as FR
from rea_hardware.vehicle.structure import joints as JT
from rea_hardware.vehicle.structure import life as LF
from rea_hardware.vehicle.structure import loadcases as LC
from rea_hardware.vehicle.structure import mission as MS
from rea_hardware.vehicle.structure import run_phase1 as P1


@pytest.fixture(scope="module")
def spec():
    return P1.load(P1.P1_YAML)


@pytest.fixture(scope="module")
def models(spec):
    return FR.build_vehicle(spec), FR.build_vehicle(spec, occupants=("rider",))


def test_efthymiou_reference_values():
    """Hand-evaluated DNV-RP-C203 Table B-1 numbers (beta 0.6, gamma 8, tau 0.7, theta 60 deg, alpha 12)."""
    s = JT.efthymiou_ty(0.6, 8.0, 0.7, 60.0)
    sn = np.sin(np.radians(60))
    assert s["chord"]["ax_saddle"] == pytest.approx(8 * 0.7**1.1 * (1.11 - 3 * 0.08**2) * sn**1.6)
    assert s["chord"]["ax_crown"] == pytest.approx(8**0.2 * 0.7 * (2.65 + 5 * 0.05**2))
    assert s["chord"]["opb"] == pytest.approx(8 * 0.7 * 0.6 * (1.7 - 1.05 * 0.6**3) * sn**1.6)
    # clamping: gamma below 8 is raised to 8 (conservative), SCF floor 1.5
    assert JT.efthymiou_ty(0.6, 6.0, 0.7, 60.0)["params"]["gamma"] == 8.0
    assert min(v for d in ("chord", "brace") for v in JT.efthymiou_ty(0.3, 8, 0.3, 30)[d].values()) >= 1.5


def test_bend_geometry_and_flexibility():
    sec = B.circ_tube(0.034, 0.0023)
    path = [("a", np.array([0.0, 0, 0])), ("v", np.array([300.0, 0, 0])), ("b", np.array([300.0, 300, 0]))]
    pieces, bends = FR.expand_bends(path, 80.0, sec)
    b = bends[0]
    assert b["angle_deg"] == pytest.approx(90.0)
    assert b["tangent_mm"] == pytest.approx(80.0)
    arc = [p for p in pieces if p[2] > 1.0]
    for (_, x0), (_, x1), _ in arc:  # arc points on the CLR circle around (220, 80)
        for x in (x0, x1):
            assert np.linalg.norm(np.asarray(x)[:2] - [220.0, 80.0]) == pytest.approx(80.0, abs=1e-6)
    k, i = FR.bend_factors(sec, 0.080)
    h = 0.0023 * 0.080 / ((0.034 - 0.0023) / 2) ** 2
    assert k == pytest.approx(1.65 / h) and i == pytest.approx(0.9 / h ** (2 / 3))
    rows, last, dev = FB.bend_table(path, bends)
    assert dev == pytest.approx(220 + 220 + 80 * np.pi / 2, rel=1e-6)


def test_ring_envelope_and_quarter_car_static():
    x = np.arange(0, 4, 0.005)
    z = np.where((x > 2) & (x < 2.3), -0.1, 0.0)
    ze, phi = MS.ring_envelope(z, 0.005, 0.25)
    # a 250 mm rigid ring spanning a 300 mm hole drops by its sagitta: 0.25 - sqrt(0.25^2 - 0.15^2) = 50 mm
    assert ze.min() == pytest.approx(-0.05, abs=0.003)
    assert np.abs(phi).max() > 0.3  # edge contact well ahead of / behind the hub
    p = MS.AxleParams(ms=150, mu=12, k=16000, preload=450, c_bump=900, c_reb=2200, v_knee=0.3, knee_ratio=0.4,
                      travel=0.1, bs_gap=0.012, bs_k1=2.5e5, bs_k2=3e7, topout_k=2e6, hard_k=5e6, kt=125e3,
                      ct=150, tyre_defl_max=0.066, rim_k=3e6, R=0.242)
    Fs, Ft, xx = MS.quarter_car(np.zeros(2000), 1 / 2000, p)
    assert np.abs(Fs).max() < 1e-6 and Ft[-1] == pytest.approx(162 * 9.80665)


def test_s11_static_frame_passes(spec, models):
    v2, v1 = models
    for c in LC.static_cases(v2, v1, spec) + [P1.drive_case(v2, spec)]:
        v = v1 if c.name == "pillion_step_on" else v2
        rows = [r for r in LC.member_summary(v, c) if r["group"] == "frame"]
        assert rows[0]["SF_yield"] >= 1.5, (c.name, rows[0])


def test_joint_topology_and_gussets(models):
    v2, _ = models
    joints = JT.frame_joints(v2)
    kinds = {b.kind for j in joints for b in j.braces}
    assert {"tube", "gusset", "plate"} <= kinds
    hs = JT.build_hotspots(v2, joints)
    assert len(hs.labels) == len(hs.terms) > 100
    # no member attaches at a bend vertex and every bend respects CLR >= 2 OD
    for mem, meta in v2.member_meta.items():
        sec = v2.model.elements[v2.member_elems[mem][0]].sec
        for b in meta.get("bends", []):
            assert b["clr_mm"] >= 2 * sec.dims[0] * 1e3 - 1e-6, mem


def test_unit_channels_balanced(models):
    v2, _ = models
    uc = LF.unit_cases(v2)
    assert set(LF.CHANNELS) <= set(uc)
    m = v2.model
    for c in LF.CHANNELS:
        assert np.isfinite(uc[c][1]).all()
        assert np.abs(uc[c][0]).max() < 0.05  # mm-scale response to 1 N (no mechanism)
    del m


def test_fab_definition(spec):
    bare = FR.build_vehicle(spec, occupants=(), running_gear=False)
    fab = FB.build(bare)
    tubes = [r for r in fab["members"] if r["kind"] == "tube"]
    assert all(r["cut_length_mm"] > 50 for r in tubes)
    assert any(e["cut"] == "fish-mouth" for r in tubes for e in r["ends"])
    assert fab["plates"] and all(p["area_mm2"] > 0 for p in fab["plates"])
    assert all(c["stock_bars_6m"] >= 1 for c in fab["cut_list"])
    assert 12.0 < fab["mass"]["total_kg"] < 30.0  # rev 6 EL layout ~27 kg as built (rev 4 truss ~19)
    md = FB.markdown(fab, "t")
    assert "Bend tables" in md and "Weld map" in md and "Jig" in md
