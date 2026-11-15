"""Pack thermal network and resistance budget: energy balance, steady state vs a hand calculation, budget sum."""

import dataclasses

import numpy as np
import pytest

from rea_hardware.vehicle.battery import layout as LY
from rea_hardware.vehicle.battery import resistance as RS
from rea_hardware.vehicle.battery import thermal as TH


@pytest.fixture(scope="module")
def L():
    return LY.build()


@pytest.fixture(scope="module")
def M(L):
    return TH.Model(L)


def test_conductance_matrix_conserves_heat(M):
    assert np.allclose(M.G0.sum(axis=1), 0.0, atol=1e-9)
    assert np.allclose(M.G0, M.G0.T)
    assert (M.C > 0).all()


def test_energy_balance_constant_power(M):
    t = np.array([0.0, 1800.0])
    r = M.run(t, np.array([2500.0, 2500.0]), np.array([8.0, 8.0]), 30.0, 30.0, 0.9, dt=2.0, record_dt=60.0)
    eb = r["energy_balance"]
    assert abs(eb["error"]) < 1e-6
    assert eb["heat_in_J"] > 0 and r["T_cells"].max() > 30.5


def test_steady_state_matches_hand_calc(L):
    """All the heat put on the enclosure floor leaves through the panels: at steady state (no flow, panels coupled
    by aluminium conduction) the panel mean rise must match Q / sum(G_amb) within 15 %."""
    tp = dataclasses.replace(TH.ThermalParams(), air_coil_w=0.0, bms_w=0.0)
    m = TH.Model(L, tp)
    q = np.zeros(m.n)
    q[m.idx["floor"]] = 20.0
    ga = m.g_ambient(0.0, 30.0)
    T = np.linalg.solve(m.G0 + np.diag(ga), q + ga * 25.0)
    rise_hand = 20.0 / ga.sum()
    pan = [m.idx[k] for k in ("floor", "wall+y", "wall-y", "front", "rear", "lid", "hv_bay")]
    rise_model = float(np.average(T[pan] - 25.0, weights=ga[pan]))
    assert abs(rise_model - rise_hand) / rise_hand < 0.15
    # and the heat out equals the heat in
    assert abs(float(ga @ (T - 25.0)) - 20.0) < 1e-6


def test_cell_heat_matches_i2r(M):
    """Uniform cells at 25 degC: total cell heat ~ I^2 x (16 x R_cell / 14) (+ entropic term, small)."""
    T = np.full(M.n, 25.0)
    i = 70.0
    q = M.heat(i, 0.5, T)
    r0, r1, r2 = M.tab.resistances(0.5, 25.0)
    q_hand = i ** 2 * 16 * (r0 + r1 + r2) / 14
    q_cells = q[:M.nc].sum() - 16 * 14 * (i / 14) ** 2 * M.r_tab_end
    assert abs(q_cells - q_hand) / q_hand < 0.08


def test_resistance_budget_sum(L):
    b = RS.budget(L, i_peak=100.0, i_idc_rms=15.0)
    tot = sum(it["ohm"] for it in [{"ohm": q["mohm"] / 1e3} for q in b["items"]])
    assert abs(tot * 1e3 - b["interconnect_mohm"]) < 0.01
    lo, hi = b["interconnect_range_mohm"]
    assert lo <= b["interconnect_mohm"] <= hi
    assert abs(b["pack_total_dc_mohm"] - b["cells_dcir_mohm"] - b["interconnect_mohm"]) < 0.02
    assert abs(b["loss_at_peak_w"]["interconnect"] - 100 ** 2 * b["interconnect_mohm"] / 1e3) < 0.2
    # fuse tab: Ni201 neck 0.2 x 2 x 3 mm = 0.638 mOhm
    assert abs(RS.tab_resistance()["neck"] - 8.5e-8 * 3e-3 / 0.4e-6) < 1e-9
    assert b["fuse_tab_fusing"]["selective"]
