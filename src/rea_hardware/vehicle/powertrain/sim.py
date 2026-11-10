"""Fixed-step co-simulation: driver -> VCU torque request -> limits -> motor/inverter/gearbox -> pack -> thermal.

One step per dt (100 Hz by default for short events; the 6 h range run uses 10 Hz because the IDC trace is
piecewise linear at 1 s resolution). Every loss is integrated so the energy balance can be checked:

    battery terminal energy = aux + inverter + motor (Cu + Fe + mech) + gearbox + wheel work
    wheel work               = delta KE (incl. rotating) + rolling + aero + grade + friction brakes
    chemical (OCV * I)       = terminal + cell Joule (R0, R1, R2) + interconnect + delta RC-capacitor energy
"""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import dataclass, field

import numpy as np

from .drive import (
    GearboxParams,
    GearboxThermal,
    InverterParams,
    InverterThermal,
    inverter_losses,
    motor_torque_for_wheel,
    wheel_torque_for_motor,
)
from .motor import RPM, MotorParams, MotorThermal, operate
from .pack import Pack, PackParams
from .vehicle import VehicleParams, effective_mass, resist_forces


@dataclass(frozen=True)
class SimConfig:
    vehicle: VehicleParams = field(default_factory=VehicleParams)
    pack: PackParams = field(default_factory=PackParams)
    motor: MotorParams = field(default_factory=MotorParams)
    inverter: InverterParams = field(default_factory=InverterParams)
    gearbox: GearboxParams = field(default_factory=GearboxParams)
    aux_w: float = 35.0  # ASSUMED: VCU, BMS, 7" dash, LED headlamp (AHO is mandatory in India), DC-DC loss
    t_amb_c: float = 25.0
    soc0: float = 1.0
    grade_deg: float = 0.0
    dt: float = 0.01
    record_dt: float = 0.1
    kp_speed: float = 2.0  # 1/s, rider speed-tracking gain
    p_shaft_max_w: float = 4700.0  # [DES] ~4.7 kW peak motor power, enforced by the VCU torque map

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self), default=str)


ENERGY_KEYS = ("bat", "chem", "aux", "inv", "cu", "fe", "mech", "gear", "wheel", "brake", "roll", "aero",
               "grade", "cell_heat", "regen_bat")


class Sim:
    def __init__(self, cfg: SimConfig):
        self.cfg = cfg
        c = cfg
        self.pack = Pack(c.pack, soc=c.soc0, t_c=c.t_amb_c)
        self.mth = MotorThermal(c.motor, c.t_amb_c)
        self.ith = InverterThermal(c.inverter, c.t_amb_c)
        self.gth = GearboxThermal(c.gearbox, c.t_amb_c)
        self.m_eff = effective_mass(c.vehicle, c.motor.j_rotor_kgm2, c.gearbox.j_intermediate_kgm2,
                                    c.gearbox.ratio, c.gearbox.ratios[0])
        self.grade = math.radians(c.grade_deg)
        self.t = 0.0
        self.v = 0.0
        self.x = 0.0
        self.v_bus = self.pack.terminal_voltage(0.0)
        self.e = {k: 0.0 for k in ENERGY_KEYS}
        self.rc0 = self.pack.stored_rc_energy
        self.rec: dict[str, list] = {}
        self._next_rec = 0.0
        self.last: dict = {}
        self.peak = {"i_phase_pk": 0.0, "t_motor_nm": 0.0, "i_bat": 0.0, "p_bat": 0.0}

    # ---------------------------------------------------------------------------------------------------
    def _evaluate(self, t_m: float, w_m: float, i_ph_lim: float) -> tuple[dict, dict, float, float]:
        c = self.cfg
        op = operate(c.motor, t_m, w_m, self.v_bus, self.mth.t_w, i_ph_lim)
        inv = inverter_losses(c.inverter, op["i_rms"], self.v_bus, op["f_e"], self.ith.t_j)
        p_bus = op["p_ac"] + inv["p_inv"] + c.aux_w
        i = self.pack.current_for_power(p_bus)
        return op, inv, p_bus, i

    def _limited(self, t_req: float, w_m: float, i_ph_lim: float, i_dis: float, i_chg: float):
        op, inv, p_bus, i = self._evaluate(t_req, w_m, i_ph_lim)
        if -i_chg - 1e-6 <= i <= i_dis + 1e-6:
            return op, inv, p_bus, i
        target = i_dis if i > i_dis else -i_chg
        # Bracketed regula falsi on motor torque between 0 and the request.
        lo_t, (lo_op, lo_inv, lo_p, lo_i) = 0.0, self._evaluate(0.0, w_m, i_ph_lim)
        if (lo_i - target) * (i - target) > 0:  # even zero torque violates (e.g. aux at empty pack)
            return lo_op, lo_inv, lo_p, lo_i
        hi_t, hi_i = op["t_shaft"], i
        best = (lo_op, lo_inv, lo_p, lo_i)
        for _ in range(12):
            tt = lo_t + (target - lo_i) * (hi_t - lo_t) / (hi_i - lo_i)
            o2, v2, p2, i2 = self._evaluate(tt, w_m, i_ph_lim)
            if (i2 - target) * (lo_i - target) > 0:
                lo_t, lo_i = tt, i2
                best = (o2, v2, p2, i2)
            else:
                hi_t, hi_i = tt, i2
            if abs(i2 - target) < 0.05:
                best = (o2, v2, p2, i2)
                break
        return best

    # ---------------------------------------------------------------------------------------------------
    def step(self, mode: str, value: float = 0.0, a_ff: float = 0.0, v_ref: float | None = None) -> dict:
        """mode: 'wot' | 'speed' (value = v_ref m/s, a_ff feed-forward) | 'decel' (value = m/s^2) | 'off'."""
        c = self.cfg
        vp, gb, mp = c.vehicle, c.gearbox, c.motor
        dt = c.dt
        v = self.v
        r = vp.r_rear
        f_roll, f_aero, f_grade = resist_forces(vp, v, c.t_amb_c, self.grade)
        f_res = (f_roll if v > 1e-3 else 0.0) + f_aero + f_grade
        if mode == "wot":
            f_req = 1e5
        elif mode == "speed":
            if value <= 0.0 and v < 0.3:
                f_req = 0.0
            else:
                f_req = self.m_eff * (a_ff + c.kp_speed * (value - v)) + f_res
        elif mode == "decel":
            f_req = f_res - self.m_eff * value if v > 0.05 else 0.0
        else:
            f_req = 0.0

        w_w = v / r
        w_m = w_w * gb.ratio
        i_dis, i_chg = self.pack.current_limits(c.inverter.i_bus_max_a, c.inverter.i_bus_regen_max_a)
        derate = min(self.mth.derate(), self.ith.derate())
        i_ph_lim = mp.i_phase_max_a * max(derate, 0.0)
        if f_req >= 0.0:
            t_m_req = motor_torque_for_wheel(gb, f_req * r, w_w) if f_req > 0 else 0.0
            # Speed limiter: taper to zero over the last 3 % of the rotor speed limit.
            w_max = mp.speed_max_rpm * RPM
            t_m_req = min(t_m_req, mp.kt * i_ph_lim)
            t_m_req *= min(1.0, max(0.0, (w_max - w_m) / (0.03 * w_max)))
            # VCU shaft-power cap (DESIGN.md peak power).
            if w_m > 1.0:
                t_m_req = min(t_m_req, c.p_shaft_max_w / w_m)
        else:
            lo, hi = vp.regen_fade_kmh
            fade = min(1.0, max(0.0, (v * 3.6 - lo) / (hi - lo)))
            t_m_req = max(motor_torque_for_wheel(gb, f_req * r, w_w), -vp.regen_motor_torque_max_nm * fade)
        if f_req == 0.0:
            t_m_req = 0.0
        op, inv, p_bus, i_bat = self._limited(t_m_req, w_m, i_ph_lim, i_dis, i_chg)
        t_m = op["t_shaft"]
        t_w = wheel_torque_for_motor(gb, t_m, w_w)
        f_motor = t_w / r
        f_brake = max(0.0, f_motor - f_req) if f_req < 0 else 0.0

        # Vehicle (no rollback: brake holds the vehicle when it cannot move forward).
        if v <= 1e-6 and f_motor - f_grade <= f_roll:
            a = 0.0
            v_new = 0.0
            f_roll_eff = 0.0 if f_motor - f_grade <= 0 else f_motor - f_grade
        else:
            f_roll_eff = f_roll
            a = (f_motor - f_brake - f_roll - f_aero - f_grade) / self.m_eff
            v_new = v + a * dt
            if v_new < 0.0:
                # Brake/roll stop within the step: shorten the decel to land exactly at rest.
                v_new = 0.0
        v_mid = 0.5 * (v + v_new)

        # Pack (uses this step's current), thermal nodes.
        pk = self.pack.step(i_bat, dt, c.t_amb_c, v)
        self.v_bus = pk["v"]
        p_gear = t_m * w_m - t_w * w_w
        self.mth.step(op["p_cu"], op["p_fe"], op["p_mech"], dt, c.t_amb_c, v)
        self.ith.step(inv["p_inv"], inv["p_dev"], dt, c.t_amb_c, v)
        self.gth.step(max(p_gear, 0.0), dt, c.t_amb_c, v)

        # Energy integrals [J].
        e = self.e
        p_bat = pk["v"] * i_bat
        e["bat"] += p_bat * dt
        e["chem"] += pk["p_chem"] * dt
        e["cell_heat"] += pk["q_joule"] * dt
        e["aux"] += c.aux_w * dt
        e["inv"] += inv["p_inv"] * dt
        e["cu"] += op["p_cu"] * dt
        e["fe"] += op["p_fe"] * dt
        e["mech"] += op["p_mech"] * dt
        e["gear"] += p_gear * dt
        e["wheel"] += t_w * w_w * dt
        # Road-side work uses the mid-step speed; the wheel side uses the start-of-step speed (the
        # drivetrain evaluates at v). The mismatch is O(dt) and is checked in the tests.
        e["brake"] += f_brake * v_mid * dt
        e["roll"] += f_roll_eff * v_mid * dt
        e["aero"] += f_aero * v_mid * dt
        e["grade"] += f_grade * v_mid * dt
        if i_bat < 0:
            e["regen_bat"] += -p_bat * dt

        self.x += v_mid * dt
        self.v = v_new
        self.t += dt
        pk_ = self.peak
        pk_["i_phase_pk"] = max(pk_["i_phase_pk"], op["i_pk"])
        pk_["t_motor_nm"] = max(pk_["t_motor_nm"], t_m)
        pk_["i_bat"] = max(pk_["i_bat"], i_bat)
        pk_["p_bat"] = max(pk_["p_bat"], p_bat)

        p_shaft = t_m * w_m
        if op["p_ac"] + inv["p_inv"] > 1.0 and p_shaft > 0:
            eta = p_shaft / (op["p_ac"] + inv["p_inv"])
        elif p_shaft < -1.0:
            eta = -(op["p_ac"] + inv["p_inv"]) / -p_shaft if op["p_ac"] + inv["p_inv"] < 0 else 0.0
        else:
            eta = float("nan")
        self.last = {
            "t": self.t, "v_kmh": v_new * 3.6, "v_ref_kmh": (v_ref if v_ref is not None else float("nan")) * 3.6,
            "x_km": self.x / 1000.0, "a": a, "f_req": min(f_req, 5e3), "f_motor": f_motor, "f_brake": f_brake,
            "grade_deg": c.grade_deg,
            "p_bat": p_bat, "v_pack": pk["v"], "i_pack": i_bat, "soc": pk["soc"], "soc_min": pk["soc_min"],
            "v_cell_min": pk["v_cell_min"], "v_cell_max": pk["v_cell_max"],
            "t_cells": pk["t_cells"], "t_cell_hot": pk["t_cell_hot"], "t_enc": pk["t_enc"],
            "q_cells": pk["q_cells"],
            "t_winding": self.mth.t_w, "t_magnet": self.mth.t_r, "t_housing": self.mth.t_h,
            "t_inv_hs": self.ith.t_hs, "t_junction": self.ith.t_j, "t_gearbox": self.gth.t,
            "motor_rpm": w_m / RPM, "t_motor": t_m, "id": op["id"], "iq": op["iq"], "i_phase_pk": op["i_pk"],
            "mod_index": op["mod"],
            "p_cu": op["p_cu"], "p_fe": op["p_fe"], "p_mech": op["p_mech"], "p_inv": inv["p_inv"],
            "p_gear": p_gear, "p_wheel": t_w * w_w, "p_shaft": p_shaft, "eta_motor_inv": eta,
            "i_dis_lim": i_dis, "i_chg_lim": i_chg, "derate": derate,
        }
        if self.t + 1e-9 >= self._next_rec:
            for k, val in self.last.items():
                self.rec.setdefault(k, []).append(val)
            self._next_rec += c.record_dt
        return self.last

    # ---------------------------------------------------------------------------------------------------
    def kinetic_energy(self) -> float:
        return 0.5 * self.m_eff * self.v ** 2

    def arrays(self) -> dict[str, np.ndarray]:
        return {k: np.asarray(v, dtype=float) for k, v in self.rec.items()}

    def energy_balance(self) -> dict:
        """Closure errors (fractions of battery terminal energy / wheel work)."""
        e = self.e
        drive_side = e["aux"] + e["inv"] + e["cu"] + e["fe"] + e["mech"] + e["gear"] + e["wheel"]
        road_side = self.kinetic_energy() + e["brake"] + e["roll"] + e["aero"] + e["grade"]
        chem_side = e["bat"] + e["cell_heat"] + (self.pack.stored_rc_energy - self.rc0)
        scale_b = max(abs(e["bat"]), 1.0)
        return {
            "battery_vs_losses_plus_wheel": (e["bat"] - drive_side) / scale_b,
            "wheel_vs_road": (e["wheel"] - road_side) / max(abs(e["wheel"]), 1.0),
            "battery_vs_road_plus_losses": (e["bat"] - (e["aux"] + e["inv"] + e["cu"] + e["fe"] + e["mech"]
                                                        + e["gear"] + road_side)) / scale_b,
            "chemical_vs_terminal_plus_heat": (e["chem"] - chem_side) / max(abs(e["chem"]), 1.0),
        }
