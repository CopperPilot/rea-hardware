"""Powertrain events (DESIGN.md section 6): D1 0-40 km/h, D5 endurance at 45 degC, D6 IDC range, D11 hill
start at GVW on 16 deg, D12 top speed. Each writes replay.h5 (time series) and metrics.json (pass/fail)."""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

import numpy as np

from .cycles import IDC_PERIOD_S, EnduranceProfile, idc_accel, idc_distance_km, idc_speed
from .drive import InverterParams, inverter_losses
from .motor import RPM, MotorParams, operate, torque_envelope
from .pack import ChargerParams, simulate_charge
from .sim import Sim, SimConfig
from .vehicle import VehicleParams, resist_forces

DEFAULT_OUT = Path("/media/NG/rea-hardware/runs/mushak-phase0/powertrain")

UNITS = {
    "t": "s", "v_kmh": "km/h", "v_ref_kmh": "km/h", "x_km": "km", "a": "m/s^2", "f_req": "N", "f_motor": "N",
    "f_brake": "N", "grade_deg": "deg", "p_bat": "W", "v_pack": "V", "i_pack": "A (discharge +)", "soc": "-",
    "soc_min": "-", "v_cell_min": "V", "v_cell_max": "V", "t_cells": "degC", "t_cell_hot": "degC",
    "t_enc": "degC", "q_cells": "W", "t_winding": "degC", "t_magnet": "degC", "t_housing": "degC",
    "t_inv_hs": "degC", "t_junction": "degC", "t_gearbox": "degC", "motor_rpm": "rpm", "t_motor": "N m",
    "id": "A peak", "iq": "A peak", "i_phase_pk": "A peak", "mod_index": "-", "p_cu": "W", "p_fe": "W",
    "p_mech": "W", "p_inv": "W", "p_gear": "W", "p_wheel": "W", "p_shaft": "W", "eta_motor_inv": "-",
    "i_dis_lim": "A", "i_chg_lim": "A", "derate": "-",
}

LIMITS = {  # DESIGN.md D5 marks (gearbox oil limit ASSUMED)
    "t_cell_hot": 55.0, "t_winding": 150.0, "t_magnet": 120.0, "t_junction": 125.0, "t_gearbox": 120.0,
}
LIMIT_NAMES = {"t_cell_hot": "cell hot spot", "t_winding": "winding", "t_magnet": "magnets", "t_junction": "inverter junction",
               "t_gearbox": "gearbox oil"}


def mark(name: str, value, target, op: str, unit: str = "", note: str = "") -> dict:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        ok = False
    elif op == "<=":
        ok = bool(value <= target)
    elif op == ">=":
        ok = bool(value >= target)
    else:
        ok = None
    return {"name": name, "value": None if value is None else round(float(value), 4), "target": target, "op": op,
            "unit": unit, "pass": ok, "note": note}


def write_outputs(out_dir: Path, event: str, sim: Sim | None, arrays: dict, metrics: dict, extra: dict | None = None):
    import h5py

    out_dir.mkdir(parents=True, exist_ok=True)
    with h5py.File(out_dir / "replay.h5", "w") as f:
        f.attrs["event"] = event
        f.attrs["metrics"] = json.dumps(metrics)
        if sim is not None:
            f.attrs["config"] = sim.cfg.to_json()
        g = f.create_group("channels")
        for k, v in arrays.items():
            d = g.create_dataset(k, data=np.asarray(v, dtype=np.float32 if k != "t" else np.float64),
                                 compression="gzip", compression_opts=4)
            d.attrs["unit"] = UNITS.get(k, "")
        if extra:
            ge = f.create_group("extra")
            for k, v in extra.items():
                ge.create_dataset(k, data=np.asarray(v))
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))


def _finish(event: str, sim: Sim, marks: list, info: dict, assumptions: list) -> dict:
    eb = sim.energy_balance()
    e = {k: v / 3600.0 for k, v in sim.e.items()}
    return {
        "event": event,
        "pass": all(m["pass"] for m in marks if m["pass"] is not None),
        "marks": marks,
        "info": info,
        "energy_wh": {k: round(float(v), 3) for k, v in e.items()},
        "energy_balance_error": {k: float(v) for k, v in eb.items()},
        "peaks": {k: round(float(v), 3) for k, v in sim.peak.items()},
        "assumptions": assumptions,
    }


COMMON_ASSUMPTIONS = [
    "Motor electrical constants (flux 10.7 mWb, Rs 5 mOhm, Ls 45 uH) are an ASSUMED higher-Kv rewind of the QS138 "
    "frame sized so 16 Nm and 70 km/h fit a 57.6 V pack behind 10:1; the stock 72 V winding cannot.",
    "Iron/mechanical/gear churning losses, all thermal resistances and capacities are ASSUMED (no test data).",
    "Inverter MOSFET count, Rds(on), switching times ASSUMED (Fardriver does not publish them).",
    "Aero CdA 0.65 m^2 ASSUMED; rolling resistance from Cossalter's tyre formula at 2.25 bar.",
    "Cell ECM fitted to batterydesign.net P45B rate tests (22 degC); RC time constants ASSUMED.",
    "Parallel cells share current equally; pack thermal is one lumped cell node + enclosure node.",
]


# ------------------------------------------------------------------------------------------------- D1 / D12
def run_accel(out_dir: Path | None = None) -> tuple[dict, dict, Sim]:
    cfg = SimConfig(soc0=0.9, t_amb_c=25.0, dt=0.005, record_dt=0.02)
    s = Sim(cfg)
    t40 = t60 = t75m = None
    while s.t < 14.0:
        o = s.step("wot")
        if t40 is None and o["v_kmh"] >= 40.0:
            t40 = s.t
        if t60 is None and o["v_kmh"] >= 60.0:
            t60 = s.t
        if t75m is None and s.x >= 75.0:
            t75m = s.t
    marks = [
        mark("0-40 km/h time", t40, 4.7, "<=", "s"),
        mark("75 m time", t75m, None, "report", "s"),
        mark("0-60 km/h time", t60, None, "report", "s"),
    ]
    info = {"soc0": cfg.soc0, "mass_kg": cfg.vehicle.mass, "m_eff_kg": s.m_eff,
            "note": "No tyre slip or wheelie in this model; D1 traction/wheelie checks belong to dynamics/."}
    m = _finish("D1_accel", s, marks, info, COMMON_ASSUMPTIONS)
    a = s.arrays()
    if out_dir:
        write_outputs(out_dir / "D1_accel", "D1_accel", s, a, m)
    return m, a, s


def top_speed_analytic(cfg: SimConfig, p_wheel_w: float) -> float:
    """Speed where wheel power p_wheel_w equals road load (flat), by bisection [m/s]."""
    lo, hi = 1.0, 60.0
    for _ in range(60):
        v = 0.5 * (lo + hi)
        fr, fa, _ = resist_forces(cfg.vehicle, v, cfg.t_amb_c)
        if (fr + fa) * v < p_wheel_w:
            lo = v
        else:
            hi = v
    return 0.5 * (lo + hi)


def run_top_speed(out_dir: Path | None = None) -> tuple[dict, dict, Sim]:
    cfg = SimConfig(soc0=0.9, t_amb_c=25.0, dt=0.01, record_dt=0.05)
    s = Sim(cfg)
    while s.t < 70.0:
        s.step("wot")
    a = s.arrays()
    sel = a["t"] > a["t"][-1] - 5.0
    vtop = float(np.mean(a["v_kmh"][sel]))
    # Same at 20 % SoC (sagging voltage reduces the flux-weakening headroom).
    s2 = Sim(dataclasses.replace(cfg, soc0=0.2))
    while s2.t < 70.0:
        s2.step("wot")
    vtop_low = s2.last["v_kmh"]
    r = cfg.vehicle.r_rear
    rpm70 = 70 / 3.6 / r * cfg.gearbox.ratio / RPM
    # Analytic check: speed at which the power-capped wheel power meets road load, ignoring the rpm limit.
    eta_gear_est = s.last["p_wheel"] / max(s.last["p_shaft"], 1.0)
    v_power = top_speed_analytic(cfg, cfg.p_shaft_max_w * eta_gear_est) * 3.6
    v_rpm = cfg.motor.speed_max_rpm * RPM / cfg.gearbox.ratio * r * 3.6
    marks = [
        mark("Top speed (flat, 1-up, 90 % SoC)", vtop, 70.0, ">=", "km/h"),
        mark("Top speed at 20 % SoC", vtop_low, 70.0, ">=", "km/h"),
        mark("Motor speed at 70 km/h (risk, not a D12 mark)", rpm70, 6800.0, "report", "rpm",
             "QS publish 6800 rpm with flux weakening on the stock winding; rotor limit unpublished. "
             "Above 6800 rpm needs a QS confirmation or a ratio <= 8.6:1"),
    ]
    info = {"v_power_limited_kmh": v_power, "v_rpm_limited_kmh": v_rpm, "rpm_limit": cfg.motor.speed_max_rpm,
            "p_wheel_at_top_w": s.last["p_wheel"], "p_bat_at_top_w": s.last["p_bat"],
            "road_load_at_70_w": float(sum(resist_forces(cfg.vehicle, 70 / 3.6, 25.0)[:2]) * 70 / 3.6)}
    m = _finish("D12_top_speed", s, marks, info, COMMON_ASSUMPTIONS)
    if out_dir:
        write_outputs(out_dir / "D12_top_speed", "D12_top_speed", s, a, m)
    return m, a, s


# ------------------------------------------------------------------------------------------------- D11
def gradeability_deg(cfg: SimConfig, t_motor_nm: float) -> float:
    """Static gradeability at walking pace for a motor torque (gear mesh losses only)."""
    vp, gb = cfg.vehicle, cfg.gearbox
    f = t_motor_nm * gb.ratio * gb.eta / vp.r_rear
    lo, hi = 0.0, math.radians(45)
    for _ in range(60):
        th = 0.5 * (lo + hi)
        fr, _, fg = resist_forces(vp, 0.5, cfg.t_amb_c, th)
        if f > fr + fg:
            lo = th
        else:
            hi = th
    return math.degrees(0.5 * (lo + hi))


def _hill_sim(cfg: SimConfig) -> tuple[Sim, float | None]:
    s = Sim(cfg)
    moved_t = None
    while s.t < 20.0:
        s.step("wot") if s.t >= 0.5 else s.step("off")
        if moved_t is None and s.x > 0.05:
            moved_t = s.t
    return s, moved_t


def run_hill(out_dir: Path | None = None, grade_deg: float = 16.0) -> tuple[dict, dict, Sim]:
    vp = VehicleParams(two_up=True)
    cfg = SimConfig(vehicle=vp, soc0=0.5, t_amb_c=25.0, grade_deg=grade_deg, dt=0.005, record_dt=0.02)
    s, moved_t = _hill_sim(cfg)
    a = s.arrays()
    vp_, gb = cfg.vehicle, cfg.gearbox
    # Candidate fix: raise the controller phase-current limit so peak torque covers 16 deg with 15 % margin.
    fr0, _, fg0 = resist_forces(vp_, 0.5, 25.0, math.radians(grade_deg))
    i_fix = math.ceil(1.15 * (fr0 + fg0) * vp_.r_rear / (gb.ratio * gb.eta) / cfg.motor.kt / 5.0) * 5.0
    s_fix, _ = _hill_sim(dataclasses.replace(cfg, motor=dataclasses.replace(cfg.motor, i_phase_max_a=i_fix)))
    a_fix = s_fix.arrays()
    fix = {"i_phase_max_a_pk": i_fix, "t_motor_peak_nm": cfg.motor.kt * i_fix, "distance_20s_m": s_fix.x,
           "v_end_kmh": s_fix.last["v_kmh"], "t_winding_peak_c": float(np.max(a_fix["t_winding"])),
           "t_junction_peak_c": float(np.max(a_fix["t_junction"])), "i_bat_peak_a": s_fix.peak["i_bat"],
           "note": "Needs a controller with >= this phase current (Fardriver ND/NS 72450 class rates 450 A) and "
                   "a QS confirmation that the frame takes the extra torque; gear ISO 6336 check at this torque."}
    fr, _, fg = resist_forces(vp_, 0.5, 25.0, math.radians(grade_deg))
    t_needed = (fr + fg) * vp_.r_rear / (gb.ratio * gb.eta)
    t_avail = cfg.motor.kt * cfg.motor.i_phase_max_a
    marks = [
        mark("Hill start 16° at GVW: distance in 20 s", s.x, 20.0, ">=", "m"),
        mark("Motor torque available / needed on 16°", t_avail / t_needed, 1.0, ">=", "x"),
        mark("Inverter junction peak", float(np.max(a["t_junction"])), 125.0, "<=", "°C"),
        mark("Winding peak", float(np.max(a["t_winding"])), 150.0, "<=", "°C"),
    ]
    info = {
        "mass_kg": vp_.mass, "t_motor_needed_nm": t_needed, "t_motor_available_nm": t_avail,
        "phase_current_needed_a_pk": t_needed / cfg.motor.kt,
        "gradeability_gvw_deg": gradeability_deg(cfg, t_avail),
        "gradeability_1up_deg": gradeability_deg(dataclasses.replace(cfg, vehicle=VehicleParams()), t_avail),
        "ratio_needed_at_16nm": t_needed * gb.ratio / t_avail,
        "moved_at_s": moved_t, "v_end_kmh": s.last["v_kmh"], "soc0": cfg.soc0, "candidate_fix": fix,
        "note": "Rider holds the brake until 0.5 s then full throttle; no rollback modelled (brake holds).",
    }
    m = _finish("D11_hill_start", s, marks, info, COMMON_ASSUMPTIONS)
    if out_dir:
        write_outputs(out_dir / "D11_hill_start", "D11_hill_start", s, a, m)
    return m, a, s


# ------------------------------------------------------------------------------------------------- D5
def run_endurance(out_dir: Path | None = None, distance_km: float = 22.0, t_amb_c: float = 45.0,
                  two_up: bool = True) -> tuple[dict, dict, Sim]:
    cfg = SimConfig(vehicle=VehicleParams(two_up=two_up), soc0=1.0, t_amb_c=t_amb_c, dt=0.02, record_dt=0.2)
    s = Sim(cfg)
    prof = EnduranceProfile(distance_km=distance_km)
    derated_s = 0.0
    stop_reason = "completed"
    while not prof.done:
        mode, val = prof.command(s.v, s.x, cfg.dt)
        o = s.step(mode, val, 0.0, v_ref=prof.v_top if mode != "decel" else None)
        if o["derate"] < 0.999 or o["i_dis_lim"] < cfg.inverter.i_bus_max_a - 0.5:
            derated_s += cfg.dt
        if o["soc_min"] <= 0.02 or s.t > 4 * 3600:
            stop_reason = "battery empty" if o["soc_min"] <= 0.02 else "timeout"
            break
    a = s.arrays()
    km = s.x / 1000.0
    marks = [mark(f"Peak {LIMIT_NAMES[k]}", float(np.max(a[k])), lim, "<=", "°C") for k, lim in LIMITS.items()
             if k != "t_gearbox"]
    marks.append(mark("Peak gearbox oil (ASSUMED limit)", float(np.max(a["t_gearbox"])), 120.0, "<=", "°C"))
    marks.append(mark("Distance completed", km, distance_km - 0.05, ">=", "km"))
    marks.append(mark("Wh/km (battery terminal)", s.e["bat"] / 3600 / km, None, "report", "Wh/km"))
    info = {
        "laps": prof.laps, "time_s": s.t, "avg_speed_kmh": km / (s.t / 3600), "soc_end": s.last["soc"],
        "derated_or_current_limited_s": derated_s, "stop_reason": stop_reason, "mass_kg": cfg.vehicle.mass,
        "t_amb_c": t_amb_c, "lumped_cell_peak_c": float(np.max(a["t_cells"])),
        "fs_efficiency_factor": "not computed: FS EF needs the field's minimum time/energy; Wh/km reported",
        "profile": "WOT 0->70 km/h, hold 10 s, brake 4 m/s^2 to rest, 3 s stop; repeated to 22 km (ASSUMED)",
    }
    m = _finish("D5_endurance", s, marks, info, COMMON_ASSUMPTIONS + [
        "Endurance is run 2-up (GVW 280 kg) from a 45 degC soak; cells start at ambient.",
        "Cell limit is checked on the hot-spot estimate (lumped + 3 K/W x per-cell heat), ASSUMED."])
    if out_dir:
        write_outputs(out_dir / "D5_endurance", "D5_endurance", s, a, m)
    return m, a, s


# ------------------------------------------------------------------------------------------------- D6
def _idc_run(cfg: SimConfig, max_hours: float = 12.0) -> tuple[Sim, str]:
    s = Sim(cfg)
    err_t = 0.0
    reason = "timeout"
    while s.t < max_hours * 3600:
        v_ref = float(idc_speed(s.t + cfg.dt))
        o = s.step("speed", v_ref, idc_accel(s.t), v_ref=v_ref)
        err = v_ref * 3.6 - o["v_kmh"]
        err_t = err_t + cfg.dt if err > 3.0 else 0.0
        if err_t > 2.0:
            reason = "cannot follow IDC (speed error > 3 km/h for > 2 s)"
            break
        if o["i_dis_lim"] <= 1.0 and o["soc_min"] < 0.1:
            reason = "BMS discharge stop"
            break
    return s, reason


def run_range(out_dir: Path | None = None, spread_sigma: float = 0.015) -> tuple[dict, dict, Sim]:
    cfg = SimConfig(soc0=1.0, t_amb_c=25.0, dt=0.1, record_dt=1.0)
    s, reason = _idc_run(cfg)
    a = s.arrays()
    km = s.x / 1000.0
    # Option: cell-group capacity spread (top-balanced, no active balancing).
    cfg_spread = dataclasses.replace(cfg, pack=dataclasses.replace(cfg.pack, capacity_sigma=spread_sigma, seed=7),
                                     record_dt=60.0)
    s2, reason2 = _idc_run(cfg_spread)
    # Recharge from where the range run ended.
    ch = simulate_charge(s.pack, ChargerParams(), t_amb_c=25.0)
    wh_km = s.e["bat"] / 3600 / km
    marks = [
        mark("IDC range at 25 °C", km, 130.0, ">=", "km"),
        mark(f"IDC range with {spread_sigma*100:.1f} % group capacity spread", s2.x / 1000.0, 130.0, ">=", "km"),
        mark("Wh/km (battery terminal)", wh_km, None, "report", "Wh/km"),
        mark("Wh/km (from the wall, 450 W charger)", ch["e_grid_kwh"] * 1000 / km, None, "report", "Wh/km"),
        mark("Charge time empty -> full (450 W)", ch["t_full_s"] / 3600, None, "report", "h"),
    ]
    info = {
        "end_reason": reason, "cycles": s.t / IDC_PERIOD_S, "idc_cycle_km": idc_distance_km(),
        "soc_end": s.last["soc"], "energy_out_kwh": s.e["bat"] / 3.6e6,
        "pack_nominal_kwh": cfg.pack.energy_nominal_kwh, "regen_kwh": s.e["regen_bat"] / 3.6e6,
        "peak_cell_c": float(np.max(a["t_cell_hot"])), "spread_end_reason": reason2,
        "charge_t80_h": None if ch["t_80_s"] is None else ch["t_80_s"] / 3600,
        "charge_peak_cell_c": float(np.max(ch["t_cells"])) if len(ch["t_cells"]) else None,
        "test_mass_kg": cfg.vehicle.mass,
        "loss_split_wh_per_km": {k: s.e[k] / 3600 / km for k in ("aux", "inv", "cu", "fe", "mech", "gear",
                                                                   "roll", "aero", "brake")},
    }
    m = _finish("D6_range", s, marks, info, COMMON_ASSUMPTIONS + [
        "AIS-040 test mass taken as kerb + 75 kg; aux load 35 W includes the always-on headlamp (AHO).",
        "Range ends when the IDC speed error exceeds 3 km/h for 2 s (ASSUMED tolerance) or the BMS stops."])
    if out_dir:
        write_outputs(out_dir / "D6_range", "D6_range", s, a, m,
                      extra={"charge_t": ch["t"], "charge_soc": ch["soc"], "charge_i": ch["i"],
                             "charge_v": ch["v"], "charge_t_cells": ch["t_cells"]})
    return m, a, s


# ------------------------------------------------------------------------------------------------- map
def efficiency_map(motor: MotorParams | None = None, inv: InverterParams | None = None, vdc: float = 57.6,
                   t_w: float = 80.0, t_j: float = 70.0, n_speed: int = 81, n_torque: int = 65) -> dict:
    """Motor + inverter efficiency over shaft torque x speed (motoring), NaN outside the envelope."""
    motor = motor or MotorParams()
    inv = inv or InverterParams()
    rpm = np.linspace(100, motor.speed_max_rpm, n_speed)
    tq = np.linspace(0.25, motor.kt * motor.i_phase_max_a, n_torque)
    eta = np.full((n_torque, n_speed), np.nan)
    env = np.zeros(n_speed)
    for j, n in enumerate(rpm):
        w = n * RPM
        env[j] = torque_envelope(motor, w, vdc, t_w)
        for i, t in enumerate(tq):
            if t > env[j] + 1e-6:
                continue
            op = operate(motor, t, w, vdc, t_w)
            il = inverter_losses(inv, op["i_rms"], vdc, op["f_e"], t_j)
            p_in = op["p_ac"] + il["p_inv"]
            eta[i, j] = op["t_shaft"] * w / p_in
    return {"rpm": rpm, "torque": tq, "eta": eta, "envelope": env, "vdc": vdc}


EVENTS = {
    "D1_accel": run_accel,
    "D12_top_speed": run_top_speed,
    "D11_hill_start": run_hill,
    "D5_endurance": run_endurance,
    "D6_range": run_range,
}
