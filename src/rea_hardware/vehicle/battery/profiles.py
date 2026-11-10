"""Battery-terminal power profiles for the pack thermal runs, from the powertrain co-simulation
(rea_hardware.vehicle.powertrain.sim.Sim: motor, inverter, gearbox, vehicle, 2-RC pack, BMS limits).

One period of each duty is simulated and then repeated by the thermal model (the pack model there recomputes the
current from its own EMF / resistance, so the slow SoC drift is kept).

  idc     Indian Driving Cycle (powertrain/cycles.py), 1-up (kerb 129 + 75 kg), one 108 s period
  launch  WOT 0 -> 60 km/h, brake 3.0 m/s^2 (regen within the BMS / controller limits, rest friction), 5 s stop
  climb   steady climb at GVW (280 kg) on a constant grade, rider asks for 45 km/h (power / torque limited)
"""

from __future__ import annotations

import dataclasses

import numpy as np

from ..powertrain.cycles import IDC_PERIOD_S, idc_accel, idc_speed
from ..powertrain.sim import Sim, SimConfig
from ..powertrain.vehicle import VehicleParams


def _arr(s: Sim) -> dict:
    a = s.arrays()
    return {"t": a["t"], "p_bat": a["p_bat"], "v": a["v_kmh"] / 3.6, "i": a["i_pack"], "v_pack": a["v_pack"]}


def idc(t_amb: float = 40.0, soc0: float = 0.8) -> dict:
    cfg = SimConfig(soc0=soc0, t_amb_c=t_amb, dt=0.05, record_dt=0.5)
    s = Sim(cfg)
    while s.t < IDC_PERIOD_S - 1e-9:
        vr = float(idc_speed(s.t + cfg.dt))
        s.step("speed", vr, idc_accel(s.t), v_ref=vr)
    out = _arr(s)
    out["period_s"] = IDC_PERIOD_S
    out["desc"] = "IDC (CMVR / AIS-040), 1-up 204 kg"
    return out


def launch(two_up: bool, t_amb: float = 40.0, soc0: float = 0.8, v_top_kmh: float = 60.0, decel: float = 3.0,
           stop_s: float = 5.0) -> dict:
    cfg = SimConfig(vehicle=VehicleParams(two_up=two_up), soc0=soc0, t_amb_c=t_amb, dt=0.01, record_dt=0.1)
    s = Sim(cfg)
    phase = "wot"
    t_stop = None
    while True:
        if phase == "wot":
            s.step("wot")
            if s.v * 3.6 >= v_top_kmh:
                phase = "brake"
        elif phase == "brake":
            s.step("decel", decel)
            if s.v <= 0.05:
                phase, t_stop = "stop", s.t
        else:
            s.step("off")
            if s.t - t_stop >= stop_s:
                break
    out = _arr(s)
    out["period_s"] = float(s.t)
    out["desc"] = (f"0-{v_top_kmh:.0f} km/h WOT, {decel} m/s2 braking, {stop_s:.0f} s stop, "
                   f"{'2-up 280' if two_up else '1-up 204'} kg")
    return out


def climb(grade_deg: float = 7.0, t_amb: float = 40.0, soc0: float = 0.95, minutes: float = 12.0,
          v_ref_kmh: float = 45.0) -> dict:
    cfg = SimConfig(vehicle=VehicleParams(two_up=True), soc0=soc0, t_amb_c=t_amb, grade_deg=grade_deg, dt=0.02,
                    record_dt=0.5)
    s = Sim(cfg)
    while s.t < minutes * 60.0:
        s.step("speed", v_ref_kmh / 3.6, 0.0, v_ref=v_ref_kmh / 3.6)
    out = _arr(s)
    out["period_s"] = float(s.t)
    out["v_mean_kmh"] = float(np.mean(out["v"][out["t"] > 30]) * 3.6)
    out["desc"] = (f"{grade_deg:.0f} deg climb at GVW 280 kg for {minutes:.0f} min, rider asks {v_ref_kmh:.0f} km/h "
                   f"(holds {out['v_mean_kmh']:.0f} km/h)")
    return out


def tile(prof: dict, total_s: float) -> dict:
    """Repeat one period up to total_s."""
    per = prof["period_s"]
    n = int(np.ceil(total_s / per))
    t = np.concatenate([prof["t"] + k * per for k in range(n)])
    keep = t <= total_s
    return {"t": t[keep], "p_bat": np.tile(prof["p_bat"], n)[keep], "v": np.tile(prof["v"], n)[keep]}


_ = dataclasses
