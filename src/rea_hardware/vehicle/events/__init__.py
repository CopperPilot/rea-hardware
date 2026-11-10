"""Dynamic events (DESIGN.md section 6): each run -> HDF5 replay + metrics.json with pass / fail.

    python -m rea_hardware.vehicle.events [d1 d3 d7 ...] [--out DIR] [--params rough_scooter]

Phase 0 implements D1 (acceleration), D3 (skidpad) and D7 (speed breakers, 1-up).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .. import model as vmodel
from ..dynamics.multibody import IX, Vehicle
from ..dynamics.road import Hump, Road
from ..rider import Path as RPath
from ..rider import Rider, arc, line
from .common import DEFAULT_OUT, first_time, iso2631_wk, longest_run, simulate, write_metrics, write_replay

KMH = 1 / 3.6


def _deg(x):
    return float(np.degrees(x))


# ---------------------------------------------------------------------------------------------- D1
def d1_acceleration(out: Path = DEFAULT_OUT, params="rough_scooter", distance=75.0, t_max=20.0):
    """D1: standing start, full throttle, 75 m.  Pass: 0-40 km/h <= 4.7 s; no wheelie; slip <= 10 %."""
    m = vmodel.load(params)
    veh = Vehicle(m)
    x0 = veh.static_equilibrium(0.0)
    path = RPath(line((-5.0, 0.0), (distance + 60.0, 0.0)))
    rider = Rider(m, path, v_ref=0.0, throttle_only=True)
    xs = x0[IX["x"]]

    def stop(t, x, r):
        return "finished" if x[IX["x"]] - xs >= distance else None

    rec, x, status, wall = simulate(veh, rider, x0, t_max, stop=stop)
    t, ch = rec.arrays()
    d = ch["x"] - xs
    t40 = first_time(t, ch["speed"] >= 40 * KMH)
    t75 = first_time(t, d >= distance)
    moving = ch["speed"] > 3.0
    kmax = float(np.max(np.abs(ch["rear_kappa"][moving]))) if moving.any() else 0.0
    lift = longest_run(t, ch["front_Fz"] <= 0.0)
    metrics = {
        "event": "D1 acceleration", "status": status, "wall_s": wall,
        "t_0_40kmh_s": t40, "t_75m_s": t75, "v_at_75m_kmh": float(ch["speed"][-1] / KMH),
        "peak_rear_slip": kmax, "front_lift_s": lift, "min_front_Fz_N": float(ch["front_Fz"].min()),
        "peak_rear_Fx_N": float(ch["rear_Fx"].max()), "peak_accel_g": float(ch["ax_cg"].max() / m.g),
        "max_abs_roll_deg": _deg(np.abs(ch["roll"]).max()),
        "pass_marks": {"t_0_40kmh_s": "<= 4.7", "peak_rear_slip": "<= 0.10", "front_lift_s": "== 0"},
    }
    checks = {
        "t_0_40": t40 is not None and t40 <= 4.7,
        "slip": kmax <= 0.10,
        "no_wheelie": lift == 0.0,
        "finished": status == "finished",
    }
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    scene = {"kind": "straight", "length": distance, "start_x": float(xs), "finish_x": float(xs + distance),
             "path": path.pts[::40].tolist()}
    d_out = Path(out) / "d1_acceleration"
    write_replay(d_out / "replay.h5", rec, "D1", scene, m)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D3
def skidpad_path(R=9.125, entry=15.0, exit_len=40.0):
    """FS-Rules 2024 D4.1.2 skidpad: inner circles 15.25 m dia, centres 18.25 m apart -> driving line radius
    9.125 m.  Enter at the crossing heading +x, two laps clockwise round the right circle (centre (0, -R)),
    two laps anticlockwise round the left circle (centre (0, +R)), exit along +x."""
    pts = [line((-entry, 0.0), (0.0, 0.0))]
    pts.append(arc((0.0, -R), R, math.pi / 2, math.pi / 2 - 4 * math.pi)[1:])
    pts.append(arc((0.0, R), R, -math.pi / 2, -math.pi / 2 + 4 * math.pi)[1:])
    pts.append(line((0.0, 0.0), (exit_len, 0.0))[1:])
    return np.vstack(pts)


def skidpad_cones(R_in=7.625, R_out=10.625, c=9.125):
    cones = []
    for cy in (-c, c):
        for a in np.linspace(0, 2 * math.pi, 16, endpoint=False):
            cones.append([R_in * math.cos(a), cy + R_in * math.sin(a)])
        for a in np.linspace(0, 2 * math.pi, 13, endpoint=False) + math.pi / 13:
            p = [R_out * math.cos(a), cy + R_out * math.sin(a)]
            if abs(p[1]) > 2.5:  # leave the crossing open
                cones.append(p)
    return cones


def configure(rider, cfg: dict | None):
    """Apply dotted overrides, e.g. {"roll.omega": 7, "spd.kp": 500, "pp.lookahead_time": 1.5}."""
    cfg = dict(cfg or {})
    if "follower" in cfg:
        from ..rider import PreviewFollower, PurePursuit

        rider.follower = cfg.pop("follower")
        rider.pp = PreviewFollower(rider.path) if rider.follower == "preview" else PurePursuit(rider.path)
    for k, v in cfg.items():
        obj = rider
        *head, last = k.split(".")
        for h in head:
            obj = getattr(obj, h)
        setattr(obj, last, v)
    return rider


def d3_skidpad(out: Path = DEFAULT_OUT, params="rough_scooter", a_lat_g=0.65, R=9.125, rider_cfg=None):
    """D3: figure eight, both directions.  Pass: completes, stays in the 3 m lane, lean <= 40 deg."""
    m = vmodel.load(params)
    veh = Vehicle(m)
    v = math.sqrt(a_lat_g * m.g * R)
    entry = 15.0
    pts = skidpad_path(R, entry=entry)
    path = RPath(pts)
    x0 = veh.static_equilibrium(v)
    x0[IX["x"]] = -entry
    rider = configure(Rider(m, path, v_ref=v), rider_cfg)
    lap = 2 * math.pi * R
    marks = [entry + lap, entry + 2 * lap, entry + 3 * lap, entry + 4 * lap]
    lat_err = []

    def stop(t, x, r):
        lat_err.append((t, r.path.lateral_error(np.array([x[IX["x"]], x[IX["y"]]])), r.progress))
        return "finished" if r.progress >= entry + 4 * lap + 10.0 else None

    t_max = (entry + 4 * lap + 15) / v + 5
    rec, x, status, wall = simulate(veh, rider, x0, t_max, stop=stop)
    t, ch = rec.arrays()
    le = np.array(lat_err)
    tl, el, sl = le[:, 0], le[:, 1], le[:, 2]

    def t_at(s):
        i = np.flatnonzero(sl >= s)
        return float(tl[i[0]]) if len(i) else None

    tm = [t_at(s) for s in marks]
    lap_r = tm[1] - tm[0] if None not in tm[:2] else None
    lap_l = tm[3] - tm[2] if None not in tm[2:] else None

    def window(a, b):
        if a is None or b is None:
            return np.zeros(len(t), bool)
        return (t >= a) & (t <= b)

    wr, wl = window(tm[0], tm[1]), window(tm[2], tm[3])
    ewr = (tl >= (tm[0] or 0)) & (tl <= (tm[1] or -1))
    ewl = (tl >= (tm[2] or 0)) & (tl <= (tm[3] or -1))
    lean_r = _deg(np.mean(np.abs(ch["roll"][wr]))) if wr.any() else None
    lean_l = _deg(np.mean(np.abs(ch["roll"][wl]))) if wl.any() else None
    lean_max = _deg(np.max(np.abs(ch["roll"])))
    dev = float(np.max(np.abs(el[ewr | ewl]))) if (ewr | ewl).any() else None
    a_y = float(np.mean(np.abs(ch["speed"][wr | wl] * ch["yaw_rate"][wr | wl]))) if (wr | wl).any() else None
    metrics = {
        "event": "D3 skidpad", "status": status, "wall_s": wall, "speed_kmh": v / KMH,
        "lap_time_right_s": lap_r, "lap_time_left_s": lap_l,
        "lap_time_mean_s": (lap_r + lap_l) / 2 if lap_r and lap_l else None,
        "lean_timed_right_deg": lean_r, "lean_timed_left_deg": lean_l, "lean_max_deg": lean_max,
        "lean_kinematic_deg": _deg(math.atan(a_y / m.g)) if a_y else None, "lateral_accel_g": a_y / m.g if a_y else None,
        "max_path_deviation_timed_m": dev, "max_path_deviation_all_m": float(np.max(np.abs(el))),
        "steer_torque_rms_Nm": float(np.sqrt(np.mean(ch["in_steer_torque"] ** 2))),
        "pass_marks": {"lean_max_deg": "<= 40", "max_path_deviation_timed_m": "<= 1.5 (3 m lane)",
                       "laps": "both directions completed"},
    }
    checks = {"completed": status == "finished" and lap_r is not None and lap_l is not None,
              "lean": lean_max <= 40.0, "in_lane": dev is not None and dev <= 1.5}
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    metrics["note"] = ("Lean-angle limit only; hard-part (footboard, stand) contact at lean is gate S3 and needs the "
                       "CAD.  Speed chosen for {:.2f} g on the driving line, not optimised.".format(a_lat_g))
    scene = {"kind": "skidpad", "path": pts[::20].tolist(), "cones": skidpad_cones(), "R": R}
    d_out = Path(out) / "d3_skidpad"
    write_replay(d_out / "replay.h5", rec, "D3", scene, m)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


# ---------------------------------------------------------------------------------------------- D7
def d7_speed_breaker(speed_kmh=30.0, out: Path = DEFAULT_OUT, params="rough_scooter", hump_x=12.0, height=0.10,
                     chord=3.7):
    """D7: IRC:99-1988 hump (circular, radius ~17 m, chord 3.7 m, height 100 mm) at constant speed, 1-up.
    Pass: no bottom-out (hard stop) on fork or shock; no wheel lift longer than 50 ms."""
    m = vmodel.load(params)
    hump = Hump(hump_x, chord=chord, height=height)
    road = Road([hump])
    veh = Vehicle(m, road=road)
    v = speed_kmh * KMH
    x0 = veh.static_equilibrium(v)
    path = RPath(line((-5.0, 0.0), (hump_x + chord + 40.0, 0.0)))
    rider = Rider(m, path, v_ref=v)
    x_end = hump_x + chord + 6.0

    def stop(t, x, r):
        return "finished" if x[IX["x"]] >= x_end else None

    rec, x, status, wall = simulate(veh, rider, x0, x_end / v + 5.0, stop=stop, record_every=1)
    t, ch = rec.arrays()
    sus = m.susp
    ff, rr = sus["front"], sus["rear"]
    fs = 1.0 / (t[1] - t[0])
    az = ch["seat_az"]
    azw = iso2631_wk(az, fs)
    lift_f = longest_run(t, ch["front_Fz"] <= 0.0)
    lift_r = longest_run(t, ch["rear_Fz"] <= 0.0)
    metrics = {
        "event": f"D7 speed breaker {speed_kmh:.0f} km/h", "status": status, "wall_s": wall,
        "speed_kmh": speed_kmh, "hump": {"standard": "IRC:99-1988", "height_m": height, "chord_m": chord,
                                          "radius_m": hump.radius},
        "fork_travel_max_mm": 1000 * float(ch["fork_travel"].max()),
        "fork_travel_min_mm": 1000 * float(ch["fork_travel"].min()),
        "fork_travel_static_mm": 1000 * float(ch["fork_travel"][0]),
        "fork_travel_available_mm": 1000 * ff["travel"],
        "rear_wheel_travel_max_mm": 1000 * float(ch["rear_travel"].max()),
        "rear_wheel_travel_min_mm": 1000 * float(ch["rear_travel"].min()),
        "rear_wheel_travel_static_mm": 1000 * float(ch["rear_travel"][0]),
        "rear_wheel_travel_available_mm": 1000 * rr["travel"],
        "shock_stroke_max_mm": 1000 * float(ch["shock_travel"].max()),
        "front_bumpstop_engaged": bool(ch["fork_travel"].max() > ff["travel"] - ff["bumpstop_gap"]),
        "rear_bumpstop_engaged": bool(ch["rear_travel"].max() > rr["travel"] - rr["bumpstop_gap"]),
        "front_wheel_lift_s": lift_f, "rear_wheel_lift_s": lift_r,
        "peak_front_Fz_N": float(ch["front_Fz"].max()), "peak_rear_Fz_N": float(ch["rear_Fz"].max()),
        "static_front_Fz_N": float(ch["front_Fz"][0]), "static_rear_Fz_N": float(ch["rear_Fz"][0]),
        "seat_az_peak_g": float(np.abs(az).max() / m.g),
        "seat_az_wk_peak_g": float(np.abs(azw).max() / m.g),
        "seat_az_wk_rms_ms2": float(np.sqrt(np.mean(azw**2))),
        "seat_vdv_ms175": float(np.sum(azw**4 / fs) ** 0.25),
        "pass_marks": {"bottom_out": "none (hard stop not reached)", "wheel_lift_s": "<= 0.050",
                       "seat": "ISO 2631 Wk peak reported"},
    }
    checks = {
        "no_fork_bottom_out": ch["fork_travel"].max() < ff["travel"],
        "no_shock_bottom_out": ch["rear_travel"].max() < rr["travel"],
        "wheel_lift_ok": max(lift_f, lift_r) <= 0.050,
        "finished": status == "finished",
    }
    metrics["checks"] = {k: bool(v) for k, v in checks.items()}
    metrics["pass"] = all(checks.values())
    xs = np.linspace(hump_x - 1, hump_x + chord + 1, 200)
    scene = {"kind": "hump", "path": path.pts[::40].tolist(),
             "hump": {"x0": hump_x, "chord": chord, "height": height},
             "profile": [xs.tolist(), road.height(xs).tolist()]}
    d_out = Path(out) / f"d7_speed_breaker_{speed_kmh:.0f}kmh"
    write_replay(d_out / "replay.h5", rec, "D7", scene, m)
    write_metrics(d_out / "metrics.json", metrics)
    return metrics


EVENTS = {"d1": d1_acceleration, "d3": d3_skidpad}


def run_all(names=("d1", "d3", "d7"), out=DEFAULT_OUT, params="rough_scooter", d7_speeds=(10, 20, 30, 40)):
    from concurrent.futures import ProcessPoolExecutor

    jobs = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for n in names:
            if n == "d7":
                for s in d7_speeds:
                    jobs.append((f"d7_{s}", ex.submit(d7_speed_breaker, float(s), out, params)))
            else:
                jobs.append((n, ex.submit(EVENTS[n], out, params)))
        results = {k: f.result() for k, f in jobs}
    summary = {k: {"pass": v["pass"], **{kk: vv for kk, vv in v.items() if kk not in ("pass_marks", "checks")}}
               for k, v in results.items()}
    write_metrics(Path(out) / "summary.json", summary)
    return results
