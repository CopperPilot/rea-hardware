"""QS 138-class PMSM: dq model with voltage/current limits (flux weakening), physics-based losses, 3-node thermal.

Sources:
  [QS3]  QS Motor 138 70H 3000 W V3 spec sheet (via AliExpress PDF ae01.alicdn.com/kf/S578a05de6aae402e88692
         75c063dd20bn.pdf and e-smartway.com listing): 5 pole pairs, 70 mm magnet stack, 162 mm OD, 3000 W rated,
         4000 rpm base / 6800 rpm with flux weakening at 72 V, internal 2.35:1 reduction on the V3.
  [QS1]  QS 138 V1 sheet / endless-sphere QS thread: 45-55 Nm max shaft torque on the 72 V winding.
  [DES]  docs/vehicle/DESIGN.md: 48-60 V bus, ~4-4.7 kW peak, ~16 Nm peak at the motor, 10:1 gearbox.

Important finding (see report): the stock 72 V QS138 70H winding (~4000 rpm base at 72 V, ~50 Nm) behind a
10:1 gearbox would top out near 30 km/h on a 57.6 V pack. DESIGN.md's "16 Nm at the motor, 10:1, 70 km/h"
implies a ~2.3x higher-Kv rewind of the same frame (same copper volume, so the same torque per copper-loss
watt). That rewind is what is modelled here; its electrical constants are ASSUMED, scaled from the frame.
70 km/h needs ~7700 rpm, above the 6800 rpm QS publish for the stock winding with flux weakening; the rotor
mechanical limit is not published (ASSUMED 8000 rpm here).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SQRT3 = math.sqrt(3.0)
RPM = 2 * math.pi / 60.0


@dataclass(frozen=True)
class MotorParams:
    pole_pairs: int = 5  # [QS3]
    flux_wb: float = 0.0107  # ASSUMED rewind: gives 16 Nm at 200 A peak and a ~5000 rpm no-load at 57.6 V
    ls_h: float = 45e-6  # ASSUMED synchronous inductance (SPM, Ld = Lq)
    rs_20_ohm: float = 0.0050  # ASSUMED phase resistance at 20 degC for the rewind
    alpha_cu: float = 0.00393
    i_phase_max_a: float = 275.0  # peak phase current (controller setting) -> 22.1 Nm (within 22.5 Nm gearbox rating)
    speed_max_rpm: float = 8000.0  # ASSUMED rotor limit (QS publish 6800 rpm FW on the 72 V winding)
    modulation_max: float = 0.95  # fraction of the SVPWM linear limit Vdc/sqrt(3)
    # Iron loss (Steinmetz split, at full magnet flux): P = (kh f + ke f^2) (psi/psi_m)^2. ASSUMED: ~180 W at
    # 583 Hz (7000 rpm) for ~2 kg of 0.35 mm laminations.
    k_hyst: float = 0.12  # W/Hz
    k_eddy: float = 2.5e-4  # W/Hz^2
    rotor_eddy_frac: float = 0.12  # share of iron loss that heats the magnets/rotor (ASSUMED)
    # Mechanical (bearings, seals, windage), ASSUMED.
    t_friction_nm: float = 0.04
    k_windage: float = 1.5e-9  # W/(rad/s)^3
    j_rotor_kgm2: float = 0.0025  # ASSUMED, ~1.8 kg rotor
    # Thermal: winding, stator/housing, rotor/magnets (ASSUMED until a test or a CAD-based model).
    c_winding: float = 1200.0  # J/K copper (~1 kg) + tooth iron
    c_housing: float = 4200.0  # J/K stator yoke + aluminium housing (~6 kg)
    c_rotor: float = 900.0  # J/K
    r_w_h: float = 0.12  # K/W winding to housing (potting/slot liner)
    r_r_h: float = 0.9  # K/W rotor to housing through bearings/shaft
    r_r_w: float = 0.8  # K/W rotor to stator across the air gap
    housing_area_m2: float = 0.20  # 162 mm x 231 mm can plus fins
    housing_length_m: float = 0.23
    h_natural: float = 7.0
    airflow_ratio: float = 0.35  # ASSUMED: motor sits behind the floor/side panels on the swingarm
    t_winding_limit_c: float = 150.0  # [DES] D5
    t_magnet_limit_c: float = 120.0  # [DES] D5
    t_winding_derate_c: float = 135.0  # ASSUMED controller policy: linear torque derate 135 -> 150 degC

    @property
    def kt(self) -> float:
        """Torque per peak phase amp (SPM)."""
        return 1.5 * self.pole_pairs * self.flux_wb


def rs_at(p: MotorParams, t_w: float) -> float:
    return p.rs_20_ohm * (1.0 + p.alpha_cu * (t_w - 20.0))


def iron_loss(p: MotorParams, w_m: float, psi: float) -> float:
    f = abs(w_m) * p.pole_pairs / (2 * math.pi)
    return (p.k_hyst * f + p.k_eddy * f * f) * (psi / p.flux_wb) ** 2


def mech_loss(p: MotorParams, w_m: float) -> float:
    w = abs(w_m)
    return p.t_friction_nm * w + p.k_windage * w ** 3


def _vquad(p: MotorParams, we: float, rs: float, iq: float):
    """Coefficients of |v|^2 = a id^2 + b id + c for the SPM steady-state dq equations."""
    lw = we * p.ls_h
    # vd = rs id - lw iq ; vq = rs iq + lw id + we psi
    # |v|^2 = (rs^2 + lw^2) id^2 + 2 id (-rs lw iq + lw (rs iq + we psi)) + (lw iq)^2 + (rs iq + we psi)^2
    # and the two rs*lw*iq terms cancel.
    a = rs * rs + lw * lw
    b = 2.0 * lw * we * p.flux_wb
    c = (lw * iq) ** 2 + (rs * iq + we * p.flux_wb) ** 2
    return a, b, c


def solve_id(p: MotorParams, we: float, rs: float, iq: float, vmax: float, imax: float):
    """Smallest |id| <= 0 meeting the voltage limit. Returns id or None if infeasible within imax."""
    a, b, c = _vquad(p, we, rs, iq)
    vm2 = vmax * vmax
    if c <= vm2:
        return 0.0
    disc = b * b - 4 * a * (c - vm2)
    if disc < 0:
        return None
    id_ = (-b + math.sqrt(disc)) / (2 * a)  # root closest to zero (largest)
    if id_ > 0:
        return 0.0
    if id_ * id_ + iq * iq > imax * imax:
        return None
    return id_


def max_iq(p: MotorParams, we: float, rs: float, vmax: float, imax: float, sign: float = 1.0) -> float:
    """Largest |iq| (with the given sign) that is reachable within voltage and current limits."""
    if solve_id(p, we, rs, sign * imax, vmax, imax) is not None:
        return sign * imax
    lo, hi = 0.0, imax
    if solve_id(p, we, rs, 0.0, vmax, imax) is None:
        return 0.0
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if solve_id(p, we, rs, sign * mid, vmax, imax) is None:
            hi = mid
        else:
            lo = mid
    return sign * lo


def operate(p: MotorParams, t_shaft: float, w_m: float, vdc: float, t_w: float, i_lim: float | None = None) -> dict:
    """Motor operating point for a requested shaft torque (+ motoring, - generating) at w_m >= 0 [rad/s].

    Torque is clipped to what the voltage and current limits allow. Returns torque achieved and the loss split.
    """
    imax = p.i_phase_max_a if i_lim is None else min(i_lim, p.i_phase_max_a)
    rs = rs_at(p, t_w)
    we = w_m * p.pole_pairs
    vmax = p.modulation_max * vdc / SQRT3
    w_abs = max(abs(w_m), 1e-6)
    p_mech = mech_loss(p, w_m)
    # First pass with full-flux iron loss, second with the flux-weakened one.
    psi = p.flux_wb
    for _ in range(2):
        p_fe = iron_loss(p, w_m, psi)
        t_loss = (p_fe + p_mech) / w_abs if w_m > 1e-3 else p.t_friction_nm * math.tanh(t_shaft / 0.05)
        t_em = t_shaft + t_loss
        iq = max(-imax, min(imax, t_em / p.kt))
        t_em = p.kt * iq
        sign = 1.0 if iq >= 0 else -1.0
        id_ = solve_id(p, we, rs, iq, vmax, imax)
        if id_ is None:
            iq = max_iq(p, we, rs, vmax, imax, sign)
            id_ = solve_id(p, we, rs, iq, vmax, imax) or 0.0
            t_em = p.kt * iq
        psi = math.hypot(p.flux_wb + p.ls_h * id_, p.ls_h * iq)
    p_fe = iron_loss(p, w_m, psi)
    t_loss = (p_fe + p_mech) / w_abs if w_m > 1e-3 else 0.0
    t_out = t_em - t_loss
    i_mag = math.hypot(id_, iq)
    p_cu = 1.5 * rs * i_mag * i_mag
    p_ac = t_em * w_m + p_cu  # electrical power into the motor terminals
    vd = rs * id_ - we * p.ls_h * iq
    vq = rs * iq + we * (p.ls_h * id_ + p.flux_wb)
    return {
        "t_shaft": t_out, "t_em": t_em, "id": id_, "iq": iq, "i_pk": i_mag, "i_rms": i_mag / math.sqrt(2),
        "p_cu": p_cu, "p_fe": p_fe, "p_mech": p_mech, "p_ac": p_ac, "v_pk": math.hypot(vd, vq),
        "f_e": we / (2 * math.pi), "mod": math.hypot(vd, vq) / max(vdc / SQRT3, 1e-6),
    }


def torque_envelope(p: MotorParams, w_m: float, vdc: float, t_w: float = 80.0, sign: float = 1.0) -> float:
    """Max shaft torque magnitude at speed (sign +1 motoring, -1 generating)."""
    if w_m >= p.speed_max_rpm * RPM and sign > 0:
        return 0.0
    out = operate(p, sign * 1e4, w_m, vdc, t_w)
    return abs(out["t_shaft"])


class MotorThermal:
    """Three nodes: winding, housing (stator yoke + can), rotor (magnets)."""

    def __init__(self, p: MotorParams, t0: float):
        self.p = p
        self.t_w = self.t_h = self.t_r = float(t0)

    def step(self, p_cu: float, p_fe: float, p_mech: float, dt: float, t_amb: float, v_vehicle: float):
        from .pack import flat_plate_h

        p = self.p
        h = p.h_natural + flat_plate_h(p.airflow_ratio * abs(v_vehicle), p.housing_length_m)
        g_amb = h * p.housing_area_m2
        q_rotor = p.rotor_eddy_frac * p_fe
        q_w = p_cu
        q_h = (1 - p.rotor_eddy_frac) * p_fe + p_mech
        f_wh = (self.t_w - self.t_h) / p.r_w_h
        f_rh = (self.t_r - self.t_h) / p.r_r_h
        f_rw = (self.t_r - self.t_w) / p.r_r_w
        f_ha = g_amb * (self.t_h - t_amb)
        self.t_w += (q_w - f_wh + f_rw) * dt / p.c_winding
        self.t_r += (q_rotor - f_rh - f_rw) * dt / p.c_rotor
        self.t_h += (q_h + f_wh + f_rh - f_ha) * dt / p.c_housing

    def derate(self) -> float:
        p = self.p
        return min(1.0, max(0.0, (p.t_winding_limit_c - self.t_w) / (p.t_winding_limit_c - p.t_winding_derate_c)))
