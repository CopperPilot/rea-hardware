"""Powertrain / battery / thermal phase-0 checks: datasheet fit, energy closure, analytic top speed, sanity."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from rea_hardware.vehicle.powertrain.cell import BD_RATE_TABLE, P45B, constant_current_discharge
from rea_hardware.vehicle.powertrain.cycles import IDC_BREAKPOINTS, idc_accel, idc_distance_km, idc_speed
from rea_hardware.vehicle.powertrain.events import top_speed_analytic
from rea_hardware.vehicle.powertrain.motor import RPM, MotorParams, operate, torque_envelope
from rea_hardware.vehicle.powertrain.pack import ChargerParams, Pack, PackParams, simulate_charge
from rea_hardware.vehicle.powertrain.sim import Sim, SimConfig

ALLOWED_NAN = {"v_ref_kmh", "eta_motor_inv"}


# ---------------------------------------------------------------------------------------------- cell
@pytest.mark.parametrize("i_a,ah,wh,v_mean,h", BD_RATE_TABLE)
def test_cell_matches_bench_rate_table(i_a, ah, wh, v_mean, h):
    """batterydesign.net P45B tests at 22 degC: mean voltage within 1 %, capacity within 2.5 %."""
    r = constant_current_discharge(i_a, 22.0, h, dt=1.0 if i_a < 10 else 0.5)
    assert abs(r["v_mean"] - v_mean) / v_mean < 0.01
    assert abs(r["ah"] - ah) / ah < 0.025
    assert abs(r["wh"] - wh) / wh < 0.03


@pytest.mark.parametrize("i_a,ah_min", [(0.9, 4.35), (4.5, 4.20), (10.0, 4.15), (20.0, 4.10)])
def test_cell_meets_datasheet_minimum_capacity(i_a, ah_min):
    """Molicel spec 5.2: minimum discharge capacity to 2.5 V at 23 degC."""
    r = constant_current_discharge(i_a, 23.0, 15.0, dt=1.0)
    assert r["ah"] >= ah_min


def test_cell_ocv_end_points():
    assert P45B.ocv_bp[0] == pytest.approx(2.5)
    assert 4.15 < np.interp(1.0, P45B.soc_bp, P45B.ocv_bp) < 4.2
    assert np.all(np.diff(P45B.ocv_bp) > 0)


# ---------------------------------------------------------------------------------------------- pack
def test_pack_voltages_and_charger():
    pack = Pack(PackParams(), soc=1.0)
    assert 66.0 < pack.terminal_voltage(0.0) < 67.3  # 16 x ~4.175 V rest after full charge
    assert PackParams().energy_nominal_kwh == pytest.approx(3.63, abs=0.02)
    empty = Pack(PackParams(), soc=0.02)
    ch = simulate_charge(empty, ChargerParams(), dt=20.0)
    assert ch["v"].max() <= 16 * 4.2 + 1e-6
    assert 7.0 < ch["t_full_s"] / 3600 < 10.0  # 3.6 kWh through ~450 W
    assert ch["i"].max() <= 450.0 / 50.0


def test_bms_limits_derate_with_temperature():
    pack = Pack(PackParams(), soc=0.6, t_c=25.0)
    i_dis, i_chg = pack.current_limits(100.0, 35.0)
    assert i_dis == pytest.approx(100.0) and i_chg == pytest.approx(35.0)
    pack.t_cells = 56.0
    i_dis_hot, i_chg_hot = pack.current_limits(100.0, 35.0)
    assert i_dis_hot < 30.0 and i_chg_hot == 0.0
    pack.t_cells = 5.0  # datasheet fig 4.14: 4.5 A/cell between 0 and 10 degC
    assert pack.current_limits(100.0, 1e3)[1] == pytest.approx(4.5 * 14)


# ---------------------------------------------------------------------------------------------- motor
def test_motor_constant_torque_and_flux_weakening():
    mp = MotorParams()
    t_low = torque_envelope(mp, 500 * RPM, 57.6)
    # Electromagnetic torque kt * Imax, less the friction + iron loss torque (~0.2 Nm at 500 rpm).
    assert mp.kt * mp.i_phase_max_a - 0.4 < t_low < mp.kt * mp.i_phase_max_a
    # Above the no-load base speed the drive must flux-weaken (id < 0) and still respect the voltage limit.
    w = 7500 * RPM
    op = operate(mp, 4.0, w, 57.6, 80.0)
    assert op["id"] < -1.0
    assert op["mod"] <= mp.modulation_max + 1e-6
    assert op["t_shaft"] == pytest.approx(4.0, rel=1e-3)
    # Energy identity inside the motor model.
    assert op["p_ac"] == pytest.approx(op["t_shaft"] * w + op["p_cu"] + op["p_fe"] + op["p_mech"], rel=1e-9)


# ---------------------------------------------------------------------------------------------- cycles
def test_idc_definition():
    bp = np.array(IDC_BREAKPOINTS, float)
    assert bp[-1, 0] == 108 and bp[:, 1].max() == 42
    acc = [abs(idc_accel(t + 0.5)) for t in range(108)]
    assert max(acc) <= 0.66
    assert idc_distance_km() == pytest.approx(0.658, abs=0.005)
    assert float(idc_speed(108.0)) == 0.0


# ---------------------------------------------------------------------------------------------- sim
def _idc(n_cycles: int, dt: float = 0.1) -> Sim:
    s = Sim(SimConfig(dt=dt, record_dt=1.0))
    while s.t < 108 * n_cycles:
        v_ref = float(idc_speed(s.t + dt))
        s.step("speed", v_ref, idc_accel(s.t), v_ref=v_ref)
    return s


def test_energy_balance_closes_on_idc():
    s = _idc(4)
    eb = s.energy_balance()
    for k, err in eb.items():
        assert abs(err) < 0.01, (k, err)
    a = s.arrays()
    # Trace following and sanity.
    assert np.max(np.abs(a["v_kmh"] - a["v_ref_kmh"])) < 3.0
    assert 15.0 < s.e["bat"] / 3600 / (s.x / 1000) < 40.0  # Wh/km in the commuter-scooter band


def test_energy_balance_closes_on_wot_and_brake():
    s = Sim(SimConfig(dt=0.01, record_dt=0.1, t_amb_c=45.0, vehicle=dataclasses.replace(
        SimConfig().vehicle, two_up=True)))
    while s.t < 25:
        s.step("wot")
    while s.v > 0.05:
        s.step("decel", 4.0)
    eb = s.energy_balance()
    for k, err in eb.items():
        assert abs(err) < 0.01, (k, err)
    assert s.e["regen_bat"] > 0 and s.e["brake"] > 0


def test_no_nans_in_recorded_channels():
    s = _idc(1)
    while s.t < 140:
        s.step("wot")
    for k, v in s.arrays().items():
        if k in ALLOWED_NAN:
            continue
        assert np.all(np.isfinite(v)), k


def test_top_speed_matches_analytic_power_balance():
    """With the rpm limiter out of the way, steady top speed = where capped wheel power meets road load."""
    cfg = SimConfig(dt=0.02, record_dt=0.5, soc0=0.9,
                    motor=dataclasses.replace(MotorParams(), speed_max_rpm=20_000.0))
    s = Sim(cfg)
    while s.t < 120:
        s.step("wot")
    v_sim = s.v
    eta_gear = s.last["p_wheel"] / s.last["p_shaft"]
    v_an = top_speed_analytic(cfg, cfg.p_shaft_max_w * eta_gear)
    assert v_sim == pytest.approx(v_an, rel=0.01)
    assert v_sim * 3.6 > 70.0


def test_top_speed_rpm_limited():
    cfg = SimConfig(dt=0.02, record_dt=0.5, soc0=0.9)
    s = Sim(cfg)
    while s.t < 70:
        s.step("wot")
    v_rpm = cfg.motor.speed_max_rpm * RPM / cfg.gearbox.ratio * cfg.vehicle.r_rear
    assert v_rpm * 0.97 <= s.v <= v_rpm
    assert s.v * 3.6 >= 70.0


def test_hill_start_torque_check():
    """16 deg at 280 kg needs ~19.4 Nm at the motor: the 16 Nm baseline must stall, more current must climb."""
    vp = dataclasses.replace(SimConfig().vehicle, two_up=True)
    for i_ph, should_move in ((200.0, False), (280.0, True)):
        cfg = SimConfig(vehicle=vp, grade_deg=16.0, soc0=0.5, dt=0.01,
                        motor=dataclasses.replace(MotorParams(), i_phase_max_a=i_ph))
        s = Sim(cfg)
        while s.t < 8:
            s.step("wot")
        assert (s.x > 5.0) is should_move
        assert math.isfinite(s.mth.t_w)
