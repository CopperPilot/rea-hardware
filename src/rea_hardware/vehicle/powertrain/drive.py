"""Inverter (Fardriver ND-series class) and two-stage 10:1 gearbox: losses and lumped thermal.

Inverter sources:
  [FD]  Fardriver NS72450 manual (manuals.plus listing, th.manuals.plus/ae/1005007827697652): 48/60/72 V
        (88 V max), 190 A max bus current, 450 A max phase current, 180 x 118 x 60 mm, for ~3 kW motors.
  The MOSFET count, Rds(on), switching times and thermal resistances are not published by Fardriver: they are
  ASSUMED for a 24 x 100 V TO-220/TOLL build (4 in parallel per switch), typical of the ND/NS 72xxx family.
Gearbox: mesh efficiency per spur stage 98.5 % (ASSUMED; ISO/TR 14179-2 style values for ground/shaved spur
  gears at moderate load are 98.5-99.5 %), plus speed-dependent churning/bearing/seal loss (ASSUMED).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .pack import flat_plate_h


@dataclass(frozen=True)
class InverterParams:
    n_parallel: int = 4  # MOSFETs per switch position (6 positions -> 24 devices), ASSUMED
    rds_on_25_ohm: float = 2.2e-3  # per device at 25 degC, 100 V class, ASSUMED
    rds_tc: float = 0.0065  # 1/K -> ~1.65x at 125 degC (typical 100 V trench MOSFET curve)
    t_sw_s: float = 70e-9  # effective V-I overlap time per transition (on or off), paralleled group, ASSUMED
    qrr_c: float = 0.25e-6  # body-diode reverse-recovery charge per device, ASSUMED
    f_sw_hz: float = 12_000.0  # ASSUMED
    v_diode: float = 0.8
    t_dead_s: float = 400e-9
    p_fixed_w: float = 6.0  # gate drive, logic, current sensors
    i_bus_max_a: float = 100.0  # configured battery-current limit (hardware max 190 A [FD])
    i_bus_regen_max_a: float = 35.0  # configured regen battery-current limit, ASSUMED
    # Thermal: per-device junction-to-heatsink (Rjc + insulating pad), heatsink = controller case.
    r_j_hs_per_dev: float = 1.0  # K/W, ASSUMED (0.4 Rjc + 0.6 pad)
    c_heatsink: float = 1600.0  # J/K, ~1.8 kg aluminium case
    hs_area_m2: float = 0.12
    hs_length_m: float = 0.18
    h_natural: float = 6.0
    airflow_ratio: float = 0.15  # ASSUMED: inside the body panels with the charger
    t_hs_derate_c: float = 85.0  # ASSUMED controller policy: linear derate 85 -> 100 degC heatsink
    t_hs_cut_c: float = 100.0
    t_junction_limit_c: float = 125.0  # [DES] D5


def inverter_losses(p: InverterParams, i_rms: float, vdc: float, f_e: float, t_j: float) -> dict:
    """Three-phase two-level inverter with synchronous rectification and sinusoidal phase current."""
    r_sw = p.rds_on_25_ohm * (1 + p.rds_tc * (t_j - 25.0)) / p.n_parallel
    p_cond = 3.0 * r_sw * i_rms * i_rms  # each leg always has one switch conducting
    i_avg_abs = 2.0 * math.sqrt(2.0) / math.pi * i_rms
    # Per leg and PWM period: turn-on + turn-off overlap 2 x (V I t_sw / 2), plus reverse recovery V Qrr
    # (Qrr taken to grow with current up to its rated value at ~20 A, ASSUMED).
    p_sw = 3.0 * (vdc * i_avg_abs * p.t_sw_s * p.f_sw_hz
                  + vdc * p.qrr_c * p.n_parallel * p.f_sw_hz * min(1.0, i_avg_abs / 20.0))
    p_dead = 3.0 * p.v_diode * i_avg_abs * 2.0 * p.t_dead_s * p.f_sw_hz
    p_total = p_cond + p_sw + p_dead + p.p_fixed_w
    # Worst device: at low electrical frequency one leg carries the peak current for a long time.
    # Concentration factor 1 (fast rotation) -> 2 (stall), ASSUMED shape with a 3 Hz corner.
    conc = 1.0 + 1.0 / (1.0 + (abs(f_e) / 3.0) ** 2)
    p_dev = (p_cond + p_sw + p_dead) / (6 * p.n_parallel) * conc
    return {"p_inv": p_total, "p_cond": p_cond, "p_sw": p_sw + p_dead, "p_dev": p_dev}


class InverterThermal:
    def __init__(self, p: InverterParams, t0: float):
        self.p = p
        self.t_hs = float(t0)
        self.t_j = float(t0)

    def step(self, p_loss: float, p_dev: float, dt: float, t_amb: float, v_vehicle: float):
        p = self.p
        h = p.h_natural + flat_plate_h(p.airflow_ratio * abs(v_vehicle), p.hs_length_m)
        self.t_hs += (p_loss - h * p.hs_area_m2 * (self.t_hs - t_amb)) * dt / p.c_heatsink
        self.t_j = self.t_hs + p_dev * p.r_j_hs_per_dev  # device time constant << dt-scale events

    def derate(self) -> float:
        p = self.p
        return min(1.0, max(0.0, (p.t_hs_cut_c - self.t_hs) / (p.t_hs_cut_c - p.t_hs_derate_c)))


@dataclass(frozen=True)
class GearboxParams:
    ratios: tuple = (10.0 / 3.0, 3.0)  # [DES] two stages, 10:1 overall
    eta_mesh: tuple = (0.985, 0.985)
    t_drag_in_nm: float = 0.03  # input-referred bearing/seal drag, ASSUMED
    k_churn: float = 2.0e-8  # W/(rad/s)^3 at the input shaft (splash lubrication), ASSUMED
    j_intermediate_kgm2: float = 0.002  # at the intermediate shaft, ASSUMED
    c_th: float = 3000.0  # J/K: ~2 kg Al housing, 1.5 kg steel gears, 0.25 kg oil (ASSUMED)
    area_m2: float = 0.09
    length_m: float = 0.20
    h_natural: float = 7.0
    airflow_ratio: float = 0.35
    t_oil_limit_c: float = 120.0  # ASSUMED upper limit for a synthetic gear oil

    @property
    def ratio(self) -> float:
        return self.ratios[0] * self.ratios[1]

    @property
    def eta(self) -> float:
        return self.eta_mesh[0] * self.eta_mesh[1]


def gear_drag(p: GearboxParams, w_in: float) -> float:
    w = abs(w_in)
    return p.t_drag_in_nm * w + p.k_churn * w ** 3


def motor_torque_for_wheel(p: GearboxParams, t_wheel: float, w_wheel: float) -> float:
    """Motor shaft torque needed for a wheel torque (signed); power-flow-direction-aware mesh losses."""
    w_in = w_wheel * p.ratio
    if w_in < 1e-3:
        return t_wheel / (p.ratio * p.eta) if t_wheel >= 0 else t_wheel * p.eta / p.ratio
    p_w = t_wheel * w_wheel
    p_in = (p_w / p.eta if p_w >= 0 else p_w * p.eta) + gear_drag(p, w_in)
    return p_in / w_in


def wheel_torque_for_motor(p: GearboxParams, t_motor: float, w_wheel: float) -> float:
    """Inverse of motor_torque_for_wheel."""
    w_in = w_wheel * p.ratio
    if w_in < 1e-3:
        return t_motor * p.ratio * p.eta if t_motor >= 0 else t_motor * p.ratio / p.eta
    p_net = t_motor * w_in - gear_drag(p, w_in)
    p_w = p_net * p.eta if p_net >= 0 else p_net / p.eta
    return p_w / w_wheel


class GearboxThermal:
    def __init__(self, p: GearboxParams, t0: float):
        self.p = p
        self.t = float(t0)

    def step(self, p_loss: float, dt: float, t_amb: float, v_vehicle: float):
        p = self.p
        h = p.h_natural + flat_plate_h(p.airflow_ratio * abs(v_vehicle), p.length_m)
        self.t += (p_loss - h * p.area_m2 * (self.t - t_amb)) * dt / p.c_th
