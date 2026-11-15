"""Actuator electro-thermal model: Kt saturation, copper loss, bus power and the winding temperature models against
the RobStride overload table (no MuJoCo needed)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from rea_hardware.machine.actuator import MotorBank, phase_current_rms, time_to_trip
from rea_hardware.robot.description import load


@pytest.fixture(scope="module")
def desc():
    return load(variant="rs03")


def test_every_actuator_has_electro_thermal_data(desc):
    for k in ("RS03", "RS04", "RS05", "RS06"):
        a = desc.actuators[k]
        th = a.thermal
        assert th is not None and a.phase_resistance_ohm == th.r_phase_ohm
        lo, hi = th.r_phase_band
        assert lo < th.r_phase_ohm < hi
        assert th.rth_band[0] < th.rth_k_per_w < th.rth_band[1]
        assert th.tau_th_band[0] < th.tau_th_s < th.tau_th_band[1]
        assert th.t_trip_c in (135, 145)


def test_kt_saturation_hits_vendor_peak(desc):
    rs03 = desc.actuators["RS03"]
    # RobStride currents are amplitudes: 43 A pk = 30.4 A rms
    assert rs03.current_rms("peak") == pytest.approx(43 / math.sqrt(2))
    # linear below rated current, vendor peak torque at vendor peak current
    assert rs03.phase_current(10.0) == pytest.approx(10.0 / 2.36)
    assert rs03.phase_current(60.0) == pytest.approx(rs03.current_rms("peak"), rel=0.02)
    i = phase_current_rms(np.array([5.0, 30.0, 59.0]), 2.36, rs03.current_rms("rated"), rs03._kt_curve()[2])
    assert np.all(np.diff(i) > 0)


def test_copper_loss_and_bus_power(desc):
    specs = [desc.actuators["RS03"]]
    bank = MotorBank(specs)
    pw = bank.power(np.array([20.0]), np.array([0.0]), 44.4)
    i = 20.0 / 2.36
    assert pw["p_cu"][0] == pytest.approx(3 * 0.195 * (1 + 0.00393 * 5) * i * i, rel=1e-6)  # 30 C ambient
    assert pw["bus_power"] > pw["p_cu"][0]  # + standby, through the driver efficiency
    regen = bank.power(np.array([20.0]), np.array([-10.0]), 44.4)
    assert regen["bus_power"] < 0  # braking returns power to the bus


def test_thermal_models_against_vendor_overload_table(desc):
    """RobStride rotating overload table (cold start to the 145 C trip, on an aluminium plate). The two-node model
    with the plate thermal resistance is within a factor 2 of it at the high-torque points; the first-order model
    with the nominal (no plate) values trips earlier at the low-torque points (conservative)."""
    for k in ("RS03", "RS04"):
        a = desc.actuators[k]
        tab = sorted(a.thermal.overload_s.items())
        for tq, s in tab[-2:]:
            t2 = time_to_trip(a, tq, model="two_node", band="best")
            assert s / 2 <= t2 <= 2 * s, (k, tq, s, t2)
        tq, s = tab[0]
        assert time_to_trip(a, tq, model="first_order") < s
